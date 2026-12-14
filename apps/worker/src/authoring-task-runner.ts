import { constants } from 'node:fs';
import { copyFile, mkdir, writeFile } from 'node:fs/promises';
import { join } from 'node:path';
import { fileURLToPath } from 'node:url';
import { digest } from '@bondbuddy/api/data';
import { beginRunStage, type checkpointStage, type recordFileAuthoringCaptureOutcome } from '@bondbuddy/api/queue';
import { isFileAuthoringRecoveryCallId, type FileAuthoringCapture } from '@bondbuddy/contracts';
import { fileAuthoringTimeoutMs, loadCodexAdapterConfig, type CodexAdapterConfig, type ContainedCallInput } from './codex-adapter.js';
import { restoredDirectDocxTimeBudget, type DirectDocxTimeBudget } from './direct-docx-budget.js';
import { FORMAT_JSON_MAX, readFormatFile, WORD_FILE_MAX, type FormatFileRef } from './file-authoring-format.js';
import { buildFileAuthoringInstructions, type FileAuthoringInstructionSources } from './file-authoring-instructions.js';
import { FILE_AUTHORING_RECOVERY_STAGE, recordFileAuthoringCaptureFailure, saveFileAuthoringRecovery } from './file-authoring-recovery.js';
import { codexModelStage, type StageContext, type StageOutcome } from './run-pipeline.js';

export type AuthoringOutput = { name: string; required: boolean; source?: 'host' };
export type AuthoringCandidate = {
  version: string; input_hash: string; files: Record<string, FormatFileRef>; summary: Record<string, unknown>; error?: string;
};
type AuthoringFiles = Pick<AuthoringCandidate, 'files'> & { missing: string[] };
type FileWorkspace = NonNullable<ContainedCallInput['fileWorkspace']>;
type ModelOptions = Parameters<typeof codexModelStage>[0];
const tools = ['read_material.py', 'word_patch.py', 'pdf_pages.py', 'direct_batch.py', 'financial_occurrences.py'] as const;
export const authoringHelpers = fileURLToPath(new URL('../../../python/bondbuddy_file_authoring/', import.meta.url));

type PreparedInput = {
  originals: Map<string, string>;
  hostFiles: ReadonlyMap<string, Buffer | string>;
  beforeCapture?: () => Promise<void>;
};

type TaskIdentity = {
  taskId: string; runId: string; inputHash: string; logicalCallId: string;
  scope: { type: 'whole' } | { type: 'chapter'; chapterId: string };
};

export type AuthoringTask = TaskIdentity & Pick<ModelOptions, 'name' | 'templateVersion' | 'resultSchemaVersion'> & {
  instructions: FileAuthoringInstructionSources;
  tools: readonly (typeof tools[number])[];
  input: {
    // Omit the loan for small, self-contained inputs in an adapter-owned cwd.
    openAttempt?: (root: string) => ReturnType<NonNullable<FileWorkspace['openAttempt']>>;
    prepareFiles: (cwd: string) => Promise<PreparedInput>;
  };
  expectedOutputs: readonly AuthoringOutput[];
  finish: (artifacts: AuthoringFiles, ...args: Parameters<FileWorkspace['collect']>) => Promise<AuthoringCandidate>;
  validate: (value: unknown) => value is AuthoringCandidate;
  directDocx?: boolean;
  recovery: boolean;
  deadlineAt?: string;
};

// Keep the original journal value and checkpoint together, including non-done outcomes.
export type AuthoringTaskResult = TaskIdentity & { outcome: StageOutcome; candidate?: AuthoringCandidate };
export type AuthoringRuntime = {
  config?: CodexAdapterConfig; model?: typeof codexModelStage;
  checkpoint?: typeof checkpointStage; capture?: typeof recordFileAuthoringCaptureOutcome; beginStage?: typeof beginRunStage;
};

export function authoringPrefix(ctx: StageContext) {
  return `owners/${ctx.run.owner_user_id}/projects/${ctx.run.project_id}/runs/${ctx.run.id}/file-authoring/`;
}

export async function storeAuthoringFile(ctx: StageContext, callId: string, name: string, bytes: Buffer, limit = WORD_FILE_MAX) {
  const sha256 = digest(bytes), key = `${authoringPrefix(ctx)}${callId}/${sha256}/${name}`;
  const mediaType = name.endsWith('.docx') ? 'application/vnd.openxmlformats-officedocument.wordprocessingml.document'
    : name.endsWith('.pdf') ? 'application/pdf' : name.endsWith('.json') ? 'application/json' : 'text/markdown';
  await ctx.blobs.put(key, bytes, mediaType);
  const stored = await ctx.blobs.getIfExistsBounded(key, limit);
  if (!stored || digest(stored) !== sha256) throw Error('AUTHORING_OUTPUT_STORE_FAILED');
  return { key, sha256, byte_size: bytes.length };
}

/** A missing host input must never fall back to a model-authored file of the same name. */
async function collectAuthoringFiles(ctx: StageContext, cwd: string, callId: string,
  outputs: readonly AuthoringOutput[], hostFiles: ReadonlyMap<string, Buffer | string>): Promise<AuthoringFiles> {
  const files: Record<string, FormatFileRef> = {}, missing: string[] = [];
  for (const { name, required, source } of outputs) {
    let bytes: Buffer | undefined;
    try {
      if (source === 'host') {
        const file = hostFiles.get(name);
        bytes = typeof file === 'string' ? await readFormatFile(cwd, file, name.endsWith('.json') ? FORMAT_JSON_MAX : WORD_FILE_MAX) : file;
      } else {
        const limit = name.endsWith('.md') ? 256 * 1024 : name.endsWith('.json') ? FORMAT_JSON_MAX : WORD_FILE_MAX;
        bytes = await readFormatFile(join(cwd, 'output'), name, limit);
      }
    } catch (error) {
      // Retain partial work and report absent/unsafe outputs through the durable result.
      if (!(error instanceof Error && (error.message === 'WORD_OUTPUT_UNSAFE' ||
        'code' in error && (error.code === 'ENOENT' || error.code === 'ENOTDIR')))) throw error;
    }
    if (bytes) files[name] = await storeAuthoringFile(ctx, callId, name, bytes);
    else if (required) missing.push(name);
  }
  return { files, missing };
}

function taskWorkspace(ctx: StageContext, task: AuthoringTask, config: CodexAdapterConfig, runtime: AuthoringRuntime): FileWorkspace {
  let deadlineAt = task.deadlineAt;
  const direct = task.directDocx === true;
  const timeBudget: DirectDocxTimeBudget | undefined = !direct ? undefined : deadlineAt
    ? restoredDirectDocxTimeBudget((ctx.lease.checkpoint.file_authoring_recovery_captures ?? {}) as Record<string, FileAuthoringCapture>,
      task.logicalCallId, deadlineAt, Date.now())
    : { limitMs: fileAuthoringTimeoutMs(config, true), source: 'workspace' };
  let prepared: (PreparedInput & { cwd: string }) | undefined;
  async function verifiedInput(cwd: string) {
    if (!prepared || prepared.cwd !== cwd) throw Error('INPUT_REVISION_CONFLICT');
    for (const [path, hash] of prepared.originals)
      if (digest(await readFormatFile(cwd, path)) !== hash) throw Error('INPUT_REVISION_CONFLICT');
    return prepared;
  }
  async function progress(stage: string) {
    try { await (runtime.beginStage ?? beginRunStage)(ctx.pool, ctx.lease, stage); }
    catch (error) { console.warn(JSON.stringify({ event: 'file_authoring_recovery_stage_failed', run_id: ctx.run.id, stage,
      error_class: error instanceof Error ? error.name : 'unknown' })); }
  }
  const openAttempt = task.input.openAttempt;
  return {
    openAttempt: openAttempt && (() => openAttempt(config.work_root)),
    directDocx: direct, timeBudget, completionCheck: task.scope.type === 'whole', recovery: task.recovery,
    get deadlineAt() { return deadlineAt; },
    async prepare(cwd) {
      prepared = undefined;
      // Capacity is held here; durable replay must not start or check a new attempt clock.
      if (deadlineAt === undefined && !task.recovery) deadlineAt = new Date(Date.now() + fileAuthoringTimeoutMs(config, direct)).toISOString();
      if (deadlineAt !== undefined && Date.parse(deadlineAt) <= Date.now()) throw Error('AUTHORING_CONTEXT_DEADLINE_EXCEEDED');
      for (const dir of ['scratch', 'output']) await mkdir(join(cwd, dir), { mode: 0o700 });
      const { taskInstructions, fixedEditInstructions } = task.instructions;
      const instructions = new Map([['task.md', taskInstructions]]);
      if (fixedEditInstructions !== undefined) instructions.set('fixed-edit.md', fixedEditInstructions);
      for (const [name, body] of instructions) await writeFile(join(cwd, name), body, { mode: 0o400, flag: 'wx' });
      for (const tool of task.tools) {
        await copyFile(join(authoringHelpers, tool), join(cwd, tool), constants.COPYFILE_EXCL);
      }
      const input = await task.input.prepareFiles(cwd);
      for (const file of input.hostFiles.values())
        if (typeof file === 'string' && !input.originals.has(file)) throw Error('INPUT_REVISION_CONFLICT');
      for (const [name, body] of instructions) input.originals.set(name, digest(body));
      prepared = { cwd, ...input };
    },
    async collect(cwd, intent, response) {
      const { hostFiles } = await verifiedInput(cwd);
      const artifacts = await collectAuthoringFiles(ctx, cwd, intent.call_id, task.expectedOutputs, hostFiles);
      return task.finish(artifacts, cwd, intent, response);
    },
    onFailure: !isFileAuthoringRecoveryCallId(task.logicalCallId) ? undefined : async (cwd, intent) => {
      try {
        await progress('recovery_capture');
        const input = await verifiedInput(cwd);
        await input.beforeCapture?.();
        await saveFileAuthoringRecovery(ctx, cwd, intent, { checkpoint: runtime.checkpoint, capture: runtime.capture, deadlineAt });
        await progress('recovery_finalize');
      } catch (error) {
        if (!ctx.signal.aborted && ctx.checkpoint[FILE_AUTHORING_RECOVERY_STAGE]?.attempt_id !== intent.call_id)
          await recordFileAuthoringCaptureFailure(ctx, intent, error, runtime.capture);
        throw error;
      }
    },
  };
}

export async function executeAuthoringTask(ctx: StageContext, task: AuthoringTask, runtime: AuthoringRuntime = {}): Promise<AuthoringTaskResult> {
  const { taskId, runId, inputHash, logicalCallId, scope, name, validate, resultSchemaVersion, templateVersion } = task;
  if (runId !== ctx.run.id || inputHash !== ctx.run.input_hash.trim()) throw Error('INPUT_REVISION_CONFLICT');
  const names = task.expectedOutputs.map(output => output.name);
  if (new Set(names).size !== names.length || names.some(file => !/^[a-zA-Z0-9_-]+\.(docx|pdf|json|md)$/.test(file))
    || task.tools.some(tool => !tools.includes(tool))) throw Error('WORD_OUTPUT_UNSAFE');
  const base = runtime.config ?? loadCodexAdapterConfig();
  const config: CodexAdapterConfig = { ...base, work_root: join(process.env.BB_PARSE_STAGING_DIR ?? base.work_root, 'file-authoring'),
    model_gateway: 'enforce', model_max_request_bytes: base.model_max_request_bytes ?? 2 * 1024 * 1024 };
  const outcome = await (runtime.model ?? codexModelStage)({
    name, logicalCallId, config, schema: {}, validate, resultSchemaVersion, templateVersion,
    buildPrompt: async () => buildFileAuthoringInstructions(task.instructions),
    fileWorkspace: taskWorkspace(ctx, task, config, runtime),
  }).run(ctx);
  const candidate = outcome.kind === 'done' && validate(outcome.value) ? outcome.value : undefined;
  return { taskId, runId, inputHash, logicalCallId, scope, outcome, candidate };
}

export async function runAuthoringTasks(ctx: StageContext, tasks: readonly AuthoringTask[], runtime: AuthoringRuntime = {}) {
  // Reject aliasing of task identities, prompt checkpoints or durable calls before any send.
  for (const key of ['taskId', 'name', 'logicalCallId'] as const)
    if (new Set(tasks.map(task => task[key])).size !== tasks.length) throw Error('INPUT_REVISION_CONFLICT');
  const results: AuthoringTaskResult[] = [];
  for (const task of tasks) {
    const result = await executeAuthoringTask(ctx, task, runtime);
    results.push(result);
    if (!result.candidate || result.candidate.error || ctx.signal.aborted) break;
  }
  return results;
}
