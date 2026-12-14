import assert from 'node:assert/strict';
import test from 'node:test';
import { mkdtemp, mkdir, writeFile, readFile, readdir, rm, symlink, link } from 'node:fs/promises';
import { join } from 'node:path';
import { tmpdir } from 'node:os';
import { digest } from '@bondbuddy/api/data';
import { validFileAuthoringRecovery } from '@bondbuddy/api/queue';
import { emptyUpdateDetails } from '@bondbuddy/contracts';
import type { StageContext } from './run-pipeline.js';
import type { UnifiedInput } from './unified-input.js';
import { fileAuthoringStage } from './file-authoring-stage.js';
import { loadCodexAdapterConfig } from './codex-adapter.js';
import { runAuthoringTasks, type AuthoringTask, type AuthoringRuntime } from './authoring-task-runner.js';
import type { ProviderCallIntent } from '@bondbuddy/api/provider-results';
import { authorizedFileAuthoringRecovery, fileAuthoringContextDeadline, recoverFileAuthoringInput, restoreFileAuthoringWork,
  saveFileAuthoringRecovery, FILE_AUTHORING_RECOVERY_STAGE, FILE_AUTHORING_RECOVERY_LIMITS, type FileAuthoringRecovery } from './file-authoring-recovery.js';

const intent = { call_id: 'call-one', logical_call_id: 'file-authoring-v1' };
function fixture() {
  const objects = new Map<string, Buffer>();
  const ctx = { run: { id: 'run', owner_user_id: 'owner', project_id: 'project', input_hash: 'a'.repeat(64) },
    lease: { checkpoint: {} }, checkpoint: {}, signal: new AbortController().signal, values: new Map(),
    blobs: { put: async (key: string, bytes: Buffer) => { objects.set(key, Buffer.from(bytes)); },
      getIfExistsBounded: async (key: string, max: number) => { const b = objects.get(key); return b && b.length <= max ? b : null; } } } as unknown as StageContext;
  let writes = 0;
  const checkpoint: NonNullable<Parameters<typeof saveFileAuthoringRecovery>[3]>['checkpoint'] = async (_pool, lease, stage, value, completed) => {
    assert.equal(stage, FILE_AUTHORING_RECOVERY_STAGE); assert.equal(completed, false); writes++;
    lease.checkpoint = structuredClone({ ...lease.checkpoint, stages: { ...lease.checkpoint.stages as object, [stage]: value } });
  };
  const authorize = (snapshot: FileAuthoringRecovery, reason = 'file_authoring_payload_auto_retry') => {
    ctx.lease.checkpoint.operator_reconciliations = { [snapshot.attempt_id]: { attempt_id: snapshot.attempt_id,
      logical_call_id: snapshot.logical_call_id, reason_code: reason, decision: 'retry_unknown_usage', ...(snapshot.deadline_at?{deadline_at:snapshot.deadline_at}:{}) } };
  };
  return { ctx, objects, checkpoint, authorize, writes: () => writes };
}

function syntheticTask(ctx: StageContext, id: string): AuthoringTask {
  return {
    taskId: id, scope: { type: 'chapter', chapterId: id }, runId: ctx.run.id, inputHash: ctx.run.input_hash,
    name: `synthetic_${id}`, logicalCallId: `synthetic-${id}`, resultSchemaVersion: 'synthetic-v1', recovery: false,
    instructions: { controlled: false, taskInstructions: `instructions for ${id}` }, tools: ['read_material.py'],
    input: { prepareFiles: async cwd => {
      const bytes = Buffer.from(JSON.stringify({ id }));
      await writeFile(join(cwd, 'input.json'), bytes);
      return { originals: new Map([['input.json', digest(bytes)]]), hostFiles: new Map([['input.json', bytes]]) };
    } },
    expectedOutputs: [{ name: 'result.md', required: true }, { name: 'input.json', required: true, source: 'host' }],
    finish: async ({ files, missing }) => ({ version: 'synthetic-v1', input_hash: ctx.run.input_hash, files, summary: { missing },
      ...(missing.length ? { error: 'MISSING_OUTPUT' } : {}) }),
    validate: (value): value is Awaited<ReturnType<AuthoringTask['finish']>> =>
      !!value && typeof value === 'object' && 'version' in value && value.version === 'synthetic-v1',
  };
}

function syntheticIntent(logicalCallId: string): ProviderCallIntent {
  return { ...intent, logical_call_id: logicalCallId, call_id: `call-${logicalCallId}`, attempt_no: 1,
    owner_user_id: 'owner', project_id: 'project', job_id: 'job', run_id: 'run', trace_id: 'run',
    model_id: 'synthetic', model_config_version: 'test', prompt_snapshot_ref: `prompt-${logicalCallId}` };
}

test('task runner isolates small inputs and collects only declared files, stopping on missing output', async t => {
  const { ctx, objects } = fixture(), root = await mkdtemp(join(tmpdir(), 'bb-task-list-'));
  t.after(() => rm(root, { recursive: true, force: true }));
  const calls: string[] = [];
  let active = false;
  const model: AuthoringRuntime['model'] = options => ({ name: options.name, run: async () => {
    assert.equal(active, false);
    active = true;
    const id = options.logicalCallId.slice('synthetic-'.length), cwd = await mkdtemp(join(root, 'attempt-'));
    const files = options.fileWorkspace!;
    assert.equal(files.openAttempt, undefined);
    assert.equal(files.onFailure, undefined);
    await files.prepare(cwd);
    calls.push(id);
    assert.equal(await readFile(join(cwd, 'task.md'), 'utf8'), `instructions for ${id}`);
    assert.ok((await options.buildPrompt(ctx)).includes(`instructions for ${id}`));
    assert.deepEqual((await readdir(cwd)).sort(), ['input.json', 'output', 'read_material.py', 'scratch', 'task.md']);
    await writeFile(join(cwd, 'output', 'input.json'), 'untrusted');
    await writeFile(join(cwd, 'output', 'extra.md'), 'not declared');
    if (id !== 'c') await writeFile(join(cwd, 'output', 'result.md'), id);
    const value = await files.collect(cwd, syntheticIntent(options.logicalCallId));
    active = false;
    return { kind: 'done', value, checkpoint: { logical_call_id: options.logicalCallId } };
  } });
  const results = await runAuthoringTasks(ctx, ['a','b','c','d'].map(id => syntheticTask(ctx, id)), { model, config: loadCodexAdapterConfig({}) });
  assert.deepEqual(calls, ['a','b','c']);
  assert.deepEqual(results.map(r => r.taskId), calls);
  for (const { taskId, logicalCallId, candidate, outcome } of results) {
    assert.ok(candidate && outcome.kind === 'done');
    assert.equal(candidate, outcome.value);
    assert.deepEqual(outcome.checkpoint, { logical_call_id: logicalCallId });
    assert.equal(objects.get(candidate.files['input.json'].key)?.toString(), JSON.stringify({ id: taskId }));
    if (taskId !== 'c') assert.equal(objects.get(candidate.files['result.md'].key)?.toString(), taskId);
    else assert.deepEqual(candidate.summary.missing, ['result.md']);
  }
  assert.equal(objects.size, 5);
});

test('task runner rejects aliased checkpoints and foreign bindings, and never resends a pending call', async () => {
  const { ctx } = fixture(), first = syntheticTask(ctx, 'a'), second = syntheticTask(ctx, 'b');
  const pending = { kind: 'pause', stage: 'provider_reconcile', reason: 'provider_result_pending' } as const;
  let calls = 0;
  const runtime: AuthoringRuntime = { config: loadCodexAdapterConfig({}), model: options => ({ name: options.name,
    run: async () => { calls++; return pending; } }) };
  for (const key of ['taskId','name','logicalCallId'] as const)
    await assert.rejects(runAuthoringTasks(ctx, [first, { ...second, [key]: first[key] }], runtime), /INPUT_REVISION_CONFLICT/);
  await assert.rejects(runAuthoringTasks(ctx, [{ ...first, inputHash: 'b'.repeat(64) }], runtime), /INPUT_REVISION_CONFLICT/);
  assert.equal(calls, 0);
  const results = await runAuthoringTasks(ctx, [first, second], runtime);
  assert.equal(calls, 1);
  assert.equal(results[0].outcome, pending);
});

test('task runner refuses to collect or capture another attempt or modified input', async t => {
  const f = fixture(), root = await mkdtemp(join(tmpdir(), 'bb-task-failure-'));
  t.after(() => rm(root, { recursive: true, force: true }));
  const task: AuthoringTask = { ...syntheticTask(f.ctx, 'whole'), scope: { type: 'whole' }, logicalCallId: intent.logical_call_id };
  const call = syntheticIntent(task.logicalCallId);
  f.ctx.lease.checkpoint.file_authoring_recovery_captures = { [call.call_id]: {} };
  const captures: unknown[] = [];
  await runAuthoringTasks(f.ctx, [task], { config: loadCodexAdapterConfig({}), checkpoint: f.checkpoint,
    beginStage: async () => {}, capture: async (_pool, _lease, _id, _logical, outcome) => { captures.push(outcome); },
    model: options => ({ name: options.name, run: async () => {
      const files = options.fileWorkspace!;
      const first = await mkdtemp(join(root, 'first-')), retry = await mkdtemp(join(root, 'retry-'));
      await files.prepare(first);
      const deadline = files.deadlineAt;
      await files.prepare(retry);
      assert.equal(files.deadlineAt, deadline);
      await assert.rejects(files.collect(first, call), /INPUT_REVISION_CONFLICT/);
      await writeFile(join(retry, 'input.json'), 'modified');
      await assert.rejects(files.collect(retry, call), /INPUT_REVISION_CONFLICT/);
      await assert.rejects(files.onFailure!(retry, call), /INPUT_REVISION_CONFLICT/);
      return { kind: 'stopped' };
    } }) });
  assert.deepEqual(captures, [{ state: 'failed', failure_code: 'input_conflict' }]);
  assert.equal(f.writes(), 0);
  assert.equal(f.objects.size, 0);
});

async function workspace(root: string) {
  await mkdir(join(root, 'scratch/ocr'), { recursive: true }); await mkdir(join(root, 'output'));
  const input = Buffer.from(JSON.stringify({ version: 'test', input_hash: 'a'.repeat(64), format_tools: {}, revision_date: '2026-11-13T01:00:00.000Z' }));
  await writeFile(join(root, 'input.json'), input);
  await writeFile(join(root, 'scratch/工作记录.md'), '已完成主表逐行提取，下一步核对正文。');
  await writeFile(join(root, 'scratch/ocr/page-1.png'), Buffer.from([0, 1, 2, 255]));
  await writeFile(join(root, 'scratch/empty.txt'), '');
  await writeFile(join(root, 'output/operations.json'), '{"operations":[{"id":"done-1"}]}');
  return input;
}

test('table repair saves and restores a scoped workspace with its original deadline',async()=>{
  const f=fixture(),root=await mkdtemp(join(tmpdir(),'bb-table-recovery-'));
  const target=await mkdtemp(join(tmpdir(),'bb-table-restored-'));
  const tableIntent={call_id:'table-attempt',logical_call_id:'file-authoring-direct-table-repair-v1'};
  const deadlineAt=new Date(Date.now()+60_000).toISOString();
  try{
    await workspace(root);
    await writeFile(join(root,'output/tracked.docx'),'synthetic table repair draft');
    const saved=await saveFileAuthoringRecovery(f.ctx,root,tableIntent,{checkpoint:f.checkpoint,deadlineAt});
    f.authorize(saved,'file_authoring_context_rotation');
    assert.equal(saved.deadline_at,deadlineAt);
    assert.equal(validFileAuthoringRecovery(saved,{owner:'owner',project:'project',run:'run',inputHash:f.ctx.run.input_hash,
      attempt:tableIntent.call_id,logical:tableIntent.logical_call_id}),true);
    assert.deepEqual(authorizedFileAuthoringRecovery(f.ctx,tableIntent.logical_call_id),saved);
    await restoreFileAuthoringWork(f.ctx,target,saved);
    assert.equal(await readFile(join(target,'output/tracked.docx'),'utf8'),await readFile(join(root,'output/tracked.docx'),'utf8'));
  }finally{await rm(root,{recursive:true,force:true});await rm(target,{recursive:true,force:true});}
});

test('large recovery captures files concurrently and publishes only the complete ordered snapshot', async () => {
  const f = fixture(), root = await mkdtemp(join(tmpdir(), 'bb-file-recovery-concurrent-'));
  try {
    await workspace(root);
    for (let i = 0; i < 80; i++) await writeFile(join(root, 'scratch', `part-${String(i).padStart(3, '0')}.txt`), String(i));
    const put = f.ctx.blobs.put;
    let active = 0, peak = 0;
    f.ctx.blobs.put = async (...args) => {
      active++; peak = Math.max(peak, active);
      try { await new Promise(resolve => setTimeout(resolve, 5)); return await put(...args); }
      finally { active--; }
    };
    const snapshot = await saveFileAuthoringRecovery(f.ctx, root, intent, { checkpoint: f.checkpoint });
    assert.ok(peak > 1 && peak <= 8, `bounded capture concurrency: ${peak}`);
    assert.equal(f.writes(), 1);
    assert.equal(snapshot.files.length, 85);
    const savedPaths=snapshot.files.map(file=>file.path);
    assert.equal(savedPaths[0],'input.json');
    assert.equal(savedPaths.at(-1),'output/operations.json');
    assert.deepEqual(savedPaths.slice(1,-1),[...savedPaths.slice(1,-1)].sort());
    assert.equal(validFileAuthoringRecovery(snapshot, { owner: 'owner', project: 'project', run: 'run',
      inputHash: f.ctx.run.input_hash, attempt: intent.call_id, logical: intent.logical_call_id }), true);
  } finally { await rm(root, { recursive: true, force: true }); }
});

test('a stalled Blob upload ends capture without publishing a partial recovery point', async () => {
  const f = fixture(), root = await mkdtemp(join(tmpdir(), 'bb-file-recovery-stalled-'));
  try {
    await workspace(root);
    f.ctx.blobs.put = async () => new Promise<void>(() => {});
    await assert.rejects(saveFileAuthoringRecovery(f.ctx, root, intent, {
      checkpoint: f.checkpoint, captureTimeoutMs: 20 }), /AUTHORING_RECOVERY_TIMEOUT/);
    assert.equal(f.writes(), 0);
    assert.equal(f.ctx.checkpoint[FILE_AUTHORING_RECOVERY_STAGE], undefined);
  } finally { await rm(root, { recursive: true, force: true }); }
});

test('one failed upload stops sibling workers before more files start', async () => {
  const f=fixture(),root=await mkdtemp(join(tmpdir(),'bb-file-recovery-stop-siblings-'));
  try {
    await workspace(root);
    for(let i=0;i<30;i++)await writeFile(join(root,'scratch',`part-${i}.txt`),String(i));
    let started=0,readbacks=0;
    f.ctx.blobs.put=async()=>{
      const ordinal=++started;
      await new Promise(resolve=>setTimeout(resolve,ordinal===1?10:50));
      if(ordinal===1)throw Error('synthetic storage failure');
    };
    f.ctx.blobs.getIfExistsBounded=async()=>{readbacks++;return null;};
    await assert.rejects(saveFileAuthoringRecovery(f.ctx,root,intent,{checkpoint:f.checkpoint}),/AUTHORING_OUTPUT_STORE_FAILED/);
    await new Promise(resolve=>setTimeout(resolve,70));
    assert.ok(started<=8,`started ${started} uploads after failure`);
    assert.equal(readbacks,0);
    assert.equal(f.writes(),0);
  }finally{await rm(root,{recursive:true,force:true});}
});

test('a process restart restores all work bytes and the original revision timestamp only after durable authorization', async () => {
  const f = fixture(), root = await mkdtemp(join(tmpdir(), 'bb-file-recovery-'));
  try {
    const source = join(root, 'source'), target = join(root, 'target'); await mkdir(source); await mkdir(target);
    const original = await workspace(source);
    const snapshot = await saveFileAuthoringRecovery(f.ctx, source, intent, { checkpoint: f.checkpoint });
    assert.equal(f.writes(), 1); assert.equal(snapshot.files.length, 5);
    assert.equal(authorizedFileAuthoringRecovery(f.ctx, intent.logical_call_id), null, 'snapshot is not a retry authorization');
    f.authorize(snapshot, 'file_authoring_timeout_auto_retry');
    const restarted: StageContext = { ...f.ctx, lease: { ...f.ctx.lease, checkpoint: structuredClone(f.ctx.lease.checkpoint) }, checkpoint: {}, values: new Map() };
    const approved = authorizedFileAuthoringRecovery(restarted, intent.logical_call_id)!;
    const current = Buffer.from(JSON.stringify({ ...JSON.parse(original.toString()), revision_date: '2026-11-14T01:00:00.000Z' }));
    assert.deepEqual(await recoverFileAuthoringInput(restarted, approved, current), original);
    await writeFile(join(target, 'task.md'), 'trusted current helper');
    await restoreFileAuthoringWork(restarted, target, approved);
    for (const ref of snapshot.files.filter(f => f.path !== 'input.json'))
      assert.deepEqual(await readFile(join(target, ref.path)), await readFile(join(source, ref.path)));
    assert.equal(await readFile(join(target, 'task.md'), 'utf8'), 'trusted current helper');
    assert.equal((await readFile(join(target, 'scratch/empty.txt'))).length, 0);
    assert.equal(restarted.checkpoint.model_generation, undefined);
  } finally { await rm(root, { recursive: true, force: true }); }
});

test('changed inputs, corrupt objects, foreign task keys and injected helper paths cannot be restored', async () => {
  const f = fixture(), root = await mkdtemp(join(tmpdir(), 'bb-file-recovery-corrupt-'));
  try {
    const input = await workspace(root), snapshot = await saveFileAuthoringRecovery(f.ctx, root, intent, { checkpoint: f.checkpoint });
    await assert.rejects(recoverFileAuthoringInput(f.ctx, snapshot, Buffer.from(JSON.stringify({ ...JSON.parse(input.toString()), input_hash: 'b'.repeat(64) }))), /INPUT_REVISION_CONFLICT/);
    for (const mutate of [
      (s: FileAuthoringRecovery) => { s.input_hash = 'b'.repeat(64); },
      (s: FileAuthoringRecovery) => { s.attempt_id = 'foreign-attempt'; },
      (s: FileAuthoringRecovery) => { s.files[0]!.key = s.files[0]!.key.replace('/owner/', '/other/'); },
      (s: FileAuthoringRecovery) => { s.files[1]!.path = 'task.md'; },
      (s: FileAuthoringRecovery) => { s.files[1]!.path = 'scratch/../task.md'; },
      (s: FileAuthoringRecovery) => { s.files[1]!.path = 'scratch\\escape'; },
      (s: FileAuthoringRecovery) => { s.files.push({ ...s.files[0]! }); },
      (s: FileAuthoringRecovery) => { s.files = s.files.filter(f => f.path !== 'input.json'); },
    ]) {
      const bad = structuredClone(snapshot); mutate(bad);
      await assert.rejects(recoverFileAuthoringInput(f.ctx, bad, input), /AUTHORING_RECOVERY_UNSAFE/);
    }
    const ref = snapshot.files.find(f => f.path === 'input.json')!; f.objects.set(ref.key, Buffer.from('tampered'));
    await assert.rejects(recoverFileAuthoringInput(f.ctx, snapshot, input), /WORD_OUTPUT_BLOB_MISMATCH/);
  } finally { await rm(root, { recursive: true, force: true }); }
});

test('output-limit restore requires its exact audited reason and current attempt identity', async () => {
  const f = fixture(), root = await mkdtemp(join(tmpdir(), 'bb-file-recovery-output-'));
  try {
    await workspace(root); const snapshot = await saveFileAuthoringRecovery(f.ctx, root, intent, { checkpoint: f.checkpoint });
    for (const reason of ['MODEL_OUTPUT_TOO_LARGE', 'retry_unknown_usage', 'file_authoring_manual_restart']) {
      f.authorize(snapshot, reason); assert.equal(authorizedFileAuthoringRecovery(f.ctx, intent.logical_call_id), null);
    }
    f.authorize(snapshot, 'file_authoring_output_limit_auto_retry');
    assert.deepEqual(authorizedFileAuthoringRecovery(f.ctx, intent.logical_call_id), snapshot);
    assert.equal(authorizedFileAuthoringRecovery(f.ctx, 'file-authoring-size-repair-1'), null);
    const audit = f.ctx.lease.checkpoint.operator_reconciliations as Record<string, Record<string, unknown>>;
    audit[intent.call_id].attempt_id = 'other';
    assert.equal(authorizedFileAuthoringRecovery(f.ctx, intent.logical_call_id), null);
  } finally { await rm(root, { recursive: true, force: true }); }
});

test('failed readback, file count and byte limits do not publish partial recovery checkpoints', async () => {
  for (const mode of ['file', 'count', 'total', 'readback', 'cancel'] as const) {
    const f = fixture(), root = await mkdtemp(join(tmpdir(), 'bb-file-recovery-bounds-'));
    try {
      await workspace(root);
      if (mode === 'readback') f.ctx.blobs.getIfExistsBounded = async () => Buffer.from('corrupt');
      if (mode === 'cancel') { const controller = new AbortController(); controller.abort(); f.ctx.signal = controller.signal; }
      const limits = { files: mode === 'count' ? 2 : 10, fileBytes: mode === 'file' ? 3 : 4096, totalBytes: mode === 'total' ? 3 : 8192 };
      await assert.rejects(saveFileAuthoringRecovery(f.ctx, root, intent, { checkpoint: f.checkpoint, limits }));
      assert.equal(f.writes(), 0); assert.equal(f.ctx.lease.checkpoint.stages, undefined);
      if(['file','count','total'].includes(mode))assert.equal(f.objects.size,0,'known capacity failures do not upload orphan fragments');
    } finally { await rm(root, { recursive: true, force: true }); }
  }
});

test('identical prepared files are reused, while changed files and links cannot be overwritten', async () => {
  const f = fixture(), root = await mkdtemp(join(tmpdir(), 'bb-file-recovery-links-'));
  try {
    const source = join(root, 'source'), outside = join(root, 'outside'); await mkdir(source); await mkdir(outside);
    await workspace(source); await writeFile(join(outside, 'secret.txt'), 'outside');
    await symlink(outside, join(source, 'scratch', 'linked'), process.platform === 'win32' ? 'junction' : 'dir');
    await assert.rejects(saveFileAuthoringRecovery(f.ctx, source, intent, { checkpoint: f.checkpoint }), /AUTHORING_RECOVERY_UNSAFE/);
    await rm(join(source, 'scratch', 'linked')); await link(join(outside, 'secret.txt'), join(source, 'scratch/hardlink'));
    await assert.rejects(saveFileAuthoringRecovery(f.ctx, source, intent, { checkpoint: f.checkpoint }), /AUTHORING_RECOVERY_UNSAFE/);
    await rm(join(source, 'scratch/hardlink'));
    const snapshot = await saveFileAuthoringRecovery(f.ctx, source, intent, { checkpoint: f.checkpoint });
    const prepared = join(root, 'prepared'); await mkdir(join(prepared, 'scratch'), { recursive: true });
    await writeFile(join(prepared, 'scratch/工作记录.md'), await readFile(join(source, 'scratch/工作记录.md')));
    await restoreFileAuthoringWork(f.ctx, prepared, snapshot);
    assert.deepEqual(await readFile(join(prepared, 'scratch/工作记录.md')), await readFile(join(source, 'scratch/工作记录.md')));
    const target = join(root, 'target'); await mkdir(target); await mkdir(join(target, 'scratch'));
    await symlink(outside, join(target, 'scratch/ocr'), process.platform === 'win32' ? 'junction' : 'dir');
    await assert.rejects(restoreFileAuthoringWork(f.ctx, target, snapshot), /AUTHORING_RECOVERY_UNSAFE/);
    assert.equal(await readFile(join(outside, 'secret.txt'), 'utf8'), 'outside');
    const target2 = join(root, 'target2'); await mkdir(target2); await mkdir(join(target2, 'output'));
    await writeFile(join(target2, 'output/operations.json'), 'newer work');
    await assert.rejects(restoreFileAuthoringWork(f.ctx, target2, snapshot), /AUTHORING_RECOVERY_UNSAFE/);
    assert.equal(await readFile(join(target2, 'output/operations.json'), 'utf8'), 'newer work');
    const target3 = join(root, 'target3'); await mkdir(join(target3, 'scratch'), { recursive: true });
    await symlink(join(source, 'scratch/工作记录.md'), join(target3, 'scratch/工作记录.md'));
    await assert.rejects(restoreFileAuthoringWork(f.ctx, target3, snapshot), /AUTHORING_RECOVERY_UNSAFE/);
    const target4 = join(root, 'target4'); await mkdir(join(target4, 'scratch'), { recursive: true });
    await link(join(source, 'scratch/工作记录.md'), join(target4, 'scratch/工作记录.md'));
    await assert.rejects(restoreFileAuthoringWork(f.ctx, target4, snapshot), /AUTHORING_RECOVERY_UNSAFE/);
  } finally { await rm(root, { recursive: true, force: true }); }
});

for (const direct of [false, true, 'legacy'] as const) test(direct==='legacy'
  ? 'legacy direct stage restores the old scratch index without inventing a financial plan'
  : direct
  ? 'phase one direct stage locks 150 minutes on preparation and restores the original workspace deadline'
  : 'authoring failure checkpoints work and the next authorized stage prepares a fresh context with the saved edits', async () => {
  const f = fixture(), root = await mkdtemp(join(tmpdir(), 'bb-file-recovery-stage-'));
  try {
    const source = Buffer.from('synthetic pinned original'); f.objects.set('source', source);
    const pin = { material_id: 'source', material_version: 1, sha256: digest(source), role: 'historical' };
    const input: UnifiedInput = { requirements: [], materials: [{ pin, filename: 'source.docx', mediaType: 'application/vnd.openxmlformats-officedocument.wordprocessingml.document', objectKey: 'source', records: [], pending: [] }],
      manifest: { issuer_name: 'Synthetic issuer', market: 'sse', offering: 'private', materials: [pin], update_details: { ...emptyUpdateDetails(), authoring_mode: 'unified_v1' },
        authoring: { version: 'unified_v1', requirements: [], source_prospectuses: [], knowledge: [], knowledge_status: 'authoring_reference_not_compliance_approval' } } };
    if(!direct){
      const duplicate={...pin,material_id:'second',role:'audit'};
      input.materials.push({...input.materials[0]!,pin:duplicate,objectKey:'duplicate'});
      input.manifest.materials.push(duplicate);
    }
    if (direct) {
      input.manifest.authoring.direct_rule_list_version = 'direct-docx-rules-v2';
      input.manifest.authoring.format_policy = {version:'direct-docx-v1',mode:'preserve_docx',selection:'explicit',
        template:{kind:'material',material_id:pin.material_id,material_version:pin.material_version,sha256:pin.sha256}};
    }
    const config = { command: [process.execPath], model_id: 'synthetic', model_provider: 'synthetic', base_url: 'http://localhost', wire_api: 'responses' as const,
      model_config_version: 'test', reasoning_effort: null, credential: { kind: 'env' as const, name: 'SYNTHETIC_TOKEN' }, work_root: root,
      timeout_ms: 10000, kill_grace_ms: 100, max_output_bytes: 4096, max_schema_reasks: 0, disabled_features: [], path_env: '' };
    let turns = 0;
    const progressStages:string[]=[];
    const stage = () => fileAuthoringStage({ load: async () => input, config, checkpoint: f.checkpoint,
      beginStage:async(_pool,_lease,stage)=>{if(stage==='recovery_capture')throw Error('synthetic stage outage');progressStages.push(stage);},
      model: options => ({ name: 'model_generation', run: async () => {
      turns++; const cwd = join(root, `attempt-${turns}`); await mkdir(cwd);
      const beforePrepare = Date.now();
      await options.fileWorkspace!.prepare(cwd);
      if (direct && turns === 1) {
        const deadline = Date.parse(options.fileWorkspace!.deadlineAt!);
        assert.ok(deadline >= beforePrepare + 9_000_000 && deadline <= Date.now() + 9_000_000,
          'first direct workspace must lock the 150-minute deadline');
        assert.ok('directDocx' in options.fileWorkspace! && options.fileWorkspace.directDocx);
      }
      assert.equal(typeof options.config,'object');
      const guarded=options.config as typeof config & {model_gateway:string;model_max_request_bytes:number};
      assert.equal(guarded.model_gateway,'enforce');assert.equal(guarded.model_max_request_bytes,2*1024*1024);
      assert.equal(options.logicalCallId, intent.logical_call_id, 'recovery does not create another billed logical call');
      if (turns === 1) {
        assert.equal(options.name, 'file_authoring_v1');
        assert.equal(options.fileWorkspace!.recovery, false);
        await writeFile(join(cwd, 'scratch/工作记录.md'), 'already extracted data');
        if(direct==='legacy')await writeFile(join(cwd,'scratch/direct-material-index.jsonl'),'legacy index');
        await writeFile(join(cwd, 'output/operations.json'), '{"saved":true}');
        await options.fileWorkspace!.onFailure!(cwd, intent as Parameters<NonNullable<NonNullable<typeof options.fileWorkspace>['onFailure']>>[1]);
      } else {
        assert.match(options.name, /^file_authoring_v1_resume_[a-f0-9]{12}$/);
        assert.equal(options.fileWorkspace!.recovery, true);
        assert.equal(options.fileWorkspace!.deadlineAt,(f.ctx.lease.checkpoint.stages as Record<string,FileAuthoringRecovery>)[FILE_AUTHORING_RECOVERY_STAGE].deadline_at);
        if (direct) {
          assert.ok('directDocx' in options.fileWorkspace! && options.fileWorkspace.directDocx);
          if(direct==='legacy'){
            assert.equal(await readFile(join(cwd,'scratch/direct-material-index.jsonl'),'utf8'),'legacy index');
            await assert.rejects(readFile(join(cwd,'scratch/.host-financial-occurrences.json')),{code:'ENOENT'});
            assert.match(await readFile(join(cwd,'task.md'),'utf8'),/旧任务恢复/);
          }else assert.equal(JSON.parse(await readFile(join(cwd,'scratch/.host-financial-occurrences.json'),'utf8')).baseline_sha256,pin.sha256);
          assert.deepEqual('timeBudget' in options.fileWorkspace! && options.fileWorkspace.timeBudget,
            {limitMs:90*60_000,source:'legacy_capture'});
        }
        assert.equal(await readFile(join(cwd, 'output/operations.json'), 'utf8'), '{"saved":true}');
        assert.equal(await readFile(join(cwd, 'scratch/工作记录.md'), 'utf8'), 'already extracted data');
        assert.deepEqual(await readFile(join(cwd, 'materials/m0.docx')), source);
        if(!direct)assert.deepEqual(await readFile(join(cwd,'materials/m1.docx')),source);
        assert.match(await options.buildPrompt(f.ctx), /已授权续跑/);
        assert.match(await readFile(join(cwd, 'task.md'), 'utf8'), /募集说明书/);
      }
      return { kind: 'stopped' };
    } }) });
    assert.equal((await stage().run(f.ctx)).kind, 'stopped');
    assert.deepEqual(progressStages,['recovery_finalize'],'a stage update outage does not block the durable snapshot');
    const snapshot = (f.ctx.lease.checkpoint.stages as Record<string, unknown>)[FILE_AUTHORING_RECOVERY_STAGE] as FileAuthoringRecovery;
    if(!direct){
      // Simulate a pre-deduplication host checkpoint, including its original Blob binding.
      const ref=snapshot.files.find(file=>file.path==='input.json')!;
      const data=JSON.parse(f.objects.get(ref.key)!.toString());
      data.materials[1].path='materials/m1.docx';
      const bytes=Buffer.from(JSON.stringify(data,null,2));
      ref.key=ref.key.replace(ref.sha256,digest(bytes));ref.sha256=digest(bytes);ref.byte_size=bytes.length;
      f.objects.set(ref.key,bytes);
    }
    assert.ok(snapshot.deadline_at);
    if (direct) {
      // The original job used a 90-minute cap. Its capture predates storage of the cap itself.
      if(direct==='legacy')snapshot.files=snapshot.files.filter(file=>file.path!=='scratch/.host-financial-occurrences.json');
      const firstIntent = Date.now() - 50 * 60_000;
      snapshot.deadline_at = new Date(firstIntent + 90 * 60_000).toISOString();
      f.ctx.lease.checkpoint.file_authoring_recovery_captures = {first:{
        logical_call_id:intent.logical_call_id,prepared_at:new Date(firstIntent).toISOString(),deadline_at:snapshot.deadline_at}};
    }
    f.authorize(snapshot); f.ctx.checkpoint = {};
    assert.equal((await stage().run(f.ctx)).kind, 'stopped'); assert.equal(turns, 2); assert.equal(f.writes(), 1);
    const expired={...snapshot,deadline_at:new Date(Date.now()-1000).toISOString()};
    if (direct) f.ctx.lease.checkpoint.file_authoring_recovery_captures = {};
    (f.ctx.lease.checkpoint.stages as Record<string,FileAuthoringRecovery>)[FILE_AUTHORING_RECOVERY_STAGE]=expired;f.authorize(expired,'file_authoring_context_rotation');
    assert.deepEqual(await stage().run(f.ctx),{kind:'fail',code:'MODEL_TIMEOUT'});
    assert.equal(turns,3,'the expired deadline is checked during preparation before any new provider call');
    const reuse=fileAuthoringStage({load:async()=>input,config,model:()=>({name:'model_generation',run:async()=>({kind:'done',value:'already-completed'})})});
    assert.deepEqual(await reuse.run(f.ctx),{kind:'done',value:'already-completed'},'deadline expiry cannot block reuse of a completed result');
  } finally { await rm(root, { recursive: true, force: true }); }
});


test('1271-file workspaces save and restore completely while 4097 files cannot publish a checkpoint', async () => {
  const f=fixture(),root=await mkdtemp(join(tmpdir(),'bb-recovery-many-files-'));
  try{
    const source=join(root,'source'),target=join(root,'target');
    await mkdir(join(source,'scratch'),{recursive:true});await mkdir(join(source,'output'));await mkdir(target);
    const input=Buffer.from(JSON.stringify({version:'synthetic',input_hash:f.ctx.run.input_hash}));
    await writeFile(join(source,'input.json'),input);
    const add=async(from:number,to:number)=>{for(let start=from;start<to;start+=64)await Promise.all(Array.from({length:Math.min(64,to-start)},(_,offset)=>{
      const i=start+offset;return writeFile(join(source,'scratch','file-'+i+'.bin'),Buffer.from([i%256,0,255]));
    }));};
    await add(0,1270);
    const snapshot=await saveFileAuthoringRecovery(f.ctx,source,intent,{checkpoint:f.checkpoint});
    assert.equal(snapshot.files.length,1271);assert.equal(f.writes(),1);
    assert.equal(validFileAuthoringRecovery(snapshot,{owner:'owner',project:'project',run:'run',inputHash:f.ctx.run.input_hash,attempt:intent.call_id,logical:intent.logical_call_id}),true);
    f.authorize(snapshot,'file_authoring_timeout_auto_retry');
    const approved=authorizedFileAuthoringRecovery(f.ctx,intent.logical_call_id)!;
    await writeFile(join(target,'input.json'),await recoverFileAuthoringInput(f.ctx,approved,input));
    await restoreFileAuthoringWork(f.ctx,target,approved);
    for(const file of snapshot.files)assert.deepEqual(await readFile(join(target,file.path)),await readFile(join(source,file.path)));
    assert.equal(FILE_AUTHORING_RECOVERY_LIMITS.files,4096);
    await add(1270,FILE_AUTHORING_RECOVERY_LIMITS.files-1);
    const boundary=await saveFileAuthoringRecovery(f.ctx,source,intent,{checkpoint:f.checkpoint});
    assert.equal(boundary.files.length,4096);assert.equal(f.writes(),2);
    assert.equal(validFileAuthoringRecovery(boundary,{owner:'owner',project:'project',run:'run',inputHash:f.ctx.run.input_hash,attempt:intent.call_id,logical:intent.logical_call_id}),true);
    const boundaryTarget=join(root,'boundary-target');await mkdir(boundaryTarget);
    f.authorize(boundary,'file_authoring_timeout_auto_retry');
    const boundaryApproved=authorizedFileAuthoringRecovery(f.ctx,intent.logical_call_id)!;
    await writeFile(join(boundaryTarget,'input.json'),await recoverFileAuthoringInput(f.ctx,boundaryApproved,input));
    await restoreFileAuthoringWork(f.ctx,boundaryTarget,boundaryApproved);
    for(const file of boundary.files)assert.deepEqual(await readFile(join(boundaryTarget,file.path)),await readFile(join(source,file.path)));
    const last=boundary.files.at(-1)!,extraPath='scratch/extra.bin';
    const oversized={...boundary,files:[...boundary.files,{...last,path:extraPath,key:last.key.slice(0,-last.path.length)+extraPath}]};
    const rejectedTarget=join(root,'rejected-target');await mkdir(rejectedTarget);
    const read=f.ctx.blobs.getIfExistsBounded;let reads=0;
    f.ctx.blobs.getIfExistsBounded=async(...args)=>{reads++;return read(...args);};
    await assert.rejects(recoverFileAuthoringInput(f.ctx,oversized,input),/AUTHORING_RECOVERY_UNSAFE/);
    await assert.rejects(restoreFileAuthoringWork(f.ctx,rejectedTarget,oversized),/AUTHORING_RECOVERY_UNSAFE/);
    assert.equal(reads,0,'oversized metadata is rejected before reading recovery objects');
    assert.deepEqual(await readdir(rejectedTarget),[]);
    await add(FILE_AUTHORING_RECOVERY_LIMITS.files-1,FILE_AUTHORING_RECOVERY_LIMITS.files);
    const objectsBefore=f.objects.size;
    await assert.rejects(saveFileAuthoringRecovery(f.ctx,source,intent,{checkpoint:f.checkpoint}),/AUTHORING_RECOVERY_UNSAFE/);
    assert.equal(f.writes(),2,'excess files must not publish a partial checkpoint');
    assert.equal(f.objects.size,objectsBefore,'file count is rejected before any additional Blob writes');
  }finally{await rm(root,{recursive:true,force:true});}
});


test('context rotation retains the first intent deadline across snapshots and rejects missing or extended bindings',async()=>{
  const f=fixture(),root=await mkdtemp(join(tmpdir(),'bb-context-deadline-'));
  try{
    await workspace(root);
    const deadline=new Date(Date.now()+60000).toISOString();
    f.ctx.lease.checkpoint.file_authoring_recovery_captures={first:{logical_call_id:intent.logical_call_id,deadline_at:deadline}};
    assert.equal(fileAuthoringContextDeadline(f.ctx,intent.logical_call_id),deadline);
    const snapshot=await saveFileAuthoringRecovery(f.ctx,root,intent,{checkpoint:f.checkpoint});
    assert.equal(snapshot.deadline_at,deadline);
    f.authorize(snapshot,'file_authoring_context_rotation');
    assert.deepEqual(authorizedFileAuthoringRecovery(f.ctx,intent.logical_call_id),snapshot);
    const extended=new Date(Date.parse(deadline)+1000).toISOString();
    await assert.rejects(saveFileAuthoringRecovery(f.ctx,root,intent,{checkpoint:f.checkpoint,deadlineAt:extended}),/AUTHORING_RECOVERY_UNSAFE/);
    const audit=f.ctx.lease.checkpoint.operator_reconciliations as Record<string,Record<string,unknown>>;
    audit[intent.call_id].deadline_at=extended;
    assert.throws(()=>authorizedFileAuthoringRecovery(f.ctx,intent.logical_call_id),/AUTHORING_RECOVERY_UNSAFE/);
    audit[intent.call_id].deadline_at=deadline;
    const stages=f.ctx.lease.checkpoint.stages as Record<string,FileAuthoringRecovery>;
    delete stages[FILE_AUTHORING_RECOVERY_STAGE].deadline_at;
    assert.throws(()=>authorizedFileAuthoringRecovery(f.ctx,intent.logical_call_id),/AUTHORING_RECOVERY_UNSAFE/);
    const legacy={...snapshot};delete legacy.deadline_at;
    f.ctx.lease.checkpoint.file_authoring_recovery_captures={};stages[FILE_AUTHORING_RECOVERY_STAGE]=legacy;f.authorize(legacy,'file_authoring_context_rotation');
    assert.throws(()=>authorizedFileAuthoringRecovery(f.ctx,intent.logical_call_id),/AUTHORING_RECOVERY_UNSAFE/);
    f.authorize(legacy,'file_authoring_payload_auto_retry');
    assert.deepEqual(authorizedFileAuthoringRecovery(f.ctx,intent.logical_call_id),legacy,'historical faults keep their prior restore contract');
  }finally{await rm(root,{recursive:true,force:true});}
});
