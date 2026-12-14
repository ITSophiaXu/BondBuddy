import assert from 'node:assert/strict';
import test from 'node:test';
import { lstat, mkdtemp, readFile, readdir, rm, stat } from 'node:fs/promises';
import { join, sep } from 'node:path';
import { tmpdir } from 'node:os';
import { digest } from '@bondbuddy/api/data';
import { emptyUpdateDetails } from '@bondbuddy/contracts';
import { loadCodexAdapterConfig } from './codex-adapter.js';
import { makeWorkerDocxFixture } from './docx-test-fixture.js';
import { fileAuthoringStage } from './file-authoring-stage.js';
import { RunWorkspace, runWorkspaceBase, WORKSPACE_MANIFEST } from './run-workspace.js';
import type { UnifiedInput } from './unified-input.js';
import type { StageContext } from './run-pipeline.js';

const python = !!(process.env.BONDBUDDY_TEST_PYTHON || process.env.BONDBUDDY_WORD_PYTHON);

function fixture(bytes: Buffer, runWorkspace?: RunWorkspace) {
  const pin = { material_id: 'synthetic-source', material_version: 1, sha256: digest(bytes), role: 'historical' };
  const input: UnifiedInput = { requirements: [], materials: [{ pin, filename: 'source.docx', mediaType: 'application/vnd.openxmlformats-officedocument.wordprocessingml.document', objectKey: 'source', records: [] }],
    manifest: { issuer_name: '合成发行人', market: 'sse', offering: 'private', materials: [pin], update_details: { ...emptyUpdateDetails(), authoring_mode: 'unified_v1' },
      authoring: { version: 'unified_v1', requirements: [], source_prospectuses: [], knowledge: [{ id: 'k1', title: 'rule', markdown: '# rule\n', sha256: digest(Buffer.from('# rule\n')) }] as never,
        knowledge_status: 'authoring_reference_not_compliance_approval',
        format_policy: { version: 'source-format-v1', mode: 'preserve_docx', selection: 'automatic', template: { kind: 'material', material_id: pin.material_id, material_version: 1, sha256: pin.sha256 } } } } };
  let reads = 0;
  const ctx = { run: { id: 'synthetic-run', owner_user_id: 'owner', project_id: 'project', input_hash: 'a'.repeat(64) }, lease: { checkpoint: {}, token: 'lease-1' },
    signal: new AbortController().signal, values: new Map(), runWorkspace,
    blobs: { getIfExistsBounded: async () => { reads++; return bytes; } } } as unknown as StageContext;
  return { input, ctx, reads: () => reads };
}

class Stop extends Error {}

test('retries and repair rounds of one lease read each input Blob once and share it read-only', { skip: !python }, async t => {
  const staging = await mkdtemp(join(tmpdir(), 'bb-stage-ws-'));
  const previous = process.env.BB_PARSE_STAGING_DIR;
  process.env.BB_PARSE_STAGING_DIR = staging;
  t.after(async () => { process.env.BB_PARSE_STAGING_DIR = previous; await rm(staging, { recursive: true, force: true }); });
  const workspace = new RunWorkspace();
  t.after(() => workspace.dispose());
  const { input, ctx, reads } = fixture(makeWorkerDocxFixture({ externalLink: false }), workspace);
  const seen: { cwd: string; roots: readonly string[]; workRoot: string }[] = [];
  const stage = () => fileAuthoringStage({ load: async () => input, config: loadCodexAdapterConfig({}), model: options => ({ name: 'model_generation', run: async () => {
    const cwd = await mkdtemp(join(staging, 'cwd-'));
    await options.fileWorkspace!.prepare(cwd);
    seen.push({ cwd, roots: options.fileWorkspace!.readRoots!(), workRoot: (options as { config: { work_root: string } }).config.work_root });
    throw new Stop();
  } }) });
  for (let round = 0; round < 2; round++) await assert.rejects(stage().run(ctx), e => e instanceof Stop);
  assert.equal(reads(), 1, 'the second stage call (repair / retry) did not download the source again');
  assert.equal(seen.length, 2);
  const shared = workspace.shared!;
  assert.deepEqual(seen[0].roots, [shared]);
  assert.deepEqual(seen[1].roots, [shared]);
  assert.ok(seen[0].workRoot.startsWith(join(runWorkspaceBase(staging), 'run-')) && seen[0].workRoot.endsWith(`${sep}tasks`));
  for (const { cwd } of seen) {
    assert.ok((await lstat(join(cwd, 'materials'))).isSymbolicLink());
    assert.deepEqual(await readFile(join(cwd, 'materials', 'm0.docx')), await readFile(join(shared, 'materials', 'm0.docx')));
    assert.equal(await readFile(join(cwd, 'knowledge', 'k0.md'), 'utf8'), '# rule\n');
    const manifest = JSON.parse(await readFile(join(cwd, WORKSPACE_MANIFEST), 'utf8'));
    assert.deepEqual(manifest.read_roots, [shared]);
    assert.ok((await readdir(join(cwd))).includes('workspace_paths.py'));
  }
  // the pipeline owns the lease workspace: it survives the stage and is removed with the lease
  assert.ok((await stat(shared)).isDirectory());
});

test('a stage called without a pipeline workspace owns one and removes it afterwards', { skip: !python }, async t => {
  const staging = await mkdtemp(join(tmpdir(), 'bb-stage-own-'));
  const previous = process.env.BB_PARSE_STAGING_DIR;
  process.env.BB_PARSE_STAGING_DIR = staging;
  t.after(async () => { process.env.BB_PARSE_STAGING_DIR = previous; await rm(staging, { recursive: true, force: true }); });
  const { input, ctx } = fixture(makeWorkerDocxFixture({ externalLink: false }));
  let shared = '';
  const stage = fileAuthoringStage({ load: async () => input, config: loadCodexAdapterConfig({}), model: options => ({ name: 'model_generation', run: async () => {
    const cwd = await mkdtemp(join(staging, 'cwd-'));
    await options.fileWorkspace!.prepare(cwd);
    shared = options.fileWorkspace!.readRoots!()[0];
    throw new Stop();
  } }) });
  await assert.rejects(stage.run(ctx), e => e instanceof Stop);
  assert.ok(shared);
  await assert.rejects(stat(shared));
  assert.deepEqual(await readdir(runWorkspaceBase(staging)), []);
});
