import test from 'node:test';
import assert from 'node:assert/strict';
import { mkdir, mkdtemp, readFile, readdir, rm, stat, symlink, utimes, writeFile } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { join, sep } from 'node:path';
import { digest } from '@bondbuddy/api/data';
import { filePermissionArgs } from './codex-file-permissions.js';
import { RunWorkspace, sweepRunWorkspaces, WORKSPACE_MANIFEST } from './run-workspace.js';
import type { StageContext } from './run-pipeline.js';
import { workspaceInputPath } from './workspace-paths.js';

const posix = process.platform !== 'win32';

function context(objects: Record<string, Buffer>, token = 'lease-1', revision = 1) {
  const counter = { reads: 0 };
  const blobs = {
    async getIfExistsBounded(key: string) {
      counter.reads++;
      await new Promise(r => setTimeout(r, 5));          // widen the race window for concurrent tasks
      return objects[key] ?? null;
    },
  };
  const ctx = { blobs, lease: { token }, signal: new AbortController().signal,
    run: { id: 'run-1', owner_user_id: 'u1', project_id: 'p1', input_revision: revision, input_hash: 'h1' } } as unknown as StageContext;
  return { ctx, counter };
}

async function fixture(t: { after: (fn: () => Promise<void>) => void }) {
  const base = await mkdtemp(join(tmpdir(), 'bb-run-ws-'));
  const tasks = await mkdtemp(join(tmpdir(), 'bb-run-tasks-'));
  t.after(async () => { await rm(base, { recursive: true, force: true }); await rm(tasks, { recursive: true, force: true }); });
  const newCwd = async () => { const cwd = await mkdtemp(join(tasks, 'cwd-')); await mkdir(join(cwd, 'scratch')); return cwd; };
  return { base, newCwd };
}

test('inputs are downloaded once per run and read by concurrent tasks without copies', async t => {
  const { base, newCwd } = await fixture(t);
  const source = Buffer.from('source-docx-bytes'), sha = digest(source);
  const { ctx, counter } = context({ src: source });
  const ws = new RunWorkspace(base);
  t.after(() => ws.dispose());
  const [a, b] = await Promise.all([newCwd(), newCwd()]);
  const placed = await Promise.all([
    ws.putBlob(ctx, 'materials/m0.docx', 'src', sha, 1024),
    ws.putBlob(ctx, 'materials/m0.docx', 'src', sha, 1024),
  ]);
  assert.equal(counter.reads, 1, 'one Blob read for two concurrent tasks');
  assert.deepEqual(placed.sort(), [false, true]);
  await Promise.all([ws.attach(a), ws.attach(b)]);
  const [pa, pb] = await Promise.all([workspaceInputPath(a, 'materials/m0.docx'), workspaceInputPath(b, 'materials/m0.docx')]);
  assert.equal(pa, pb, 'both tasks resolve to the same shared file');
  assert.ok(pa.startsWith(ws.shared! + sep));
  assert.deepEqual(await readFile(join(a, 'materials', 'm0.docx')), source);
  // a later repair round of the same lease: no download at all
  assert.equal(await ws.putBlob(ctx, 'materials/m0.docx', 'src', sha, 1024), false);
  assert.equal(counter.reads, 1);
  assert.deepEqual(ws.readRoots(), [ws.shared]);
});

test('shared inputs are immutable: read-only bytes, sealed directories, no second meaning for a name', async t => {
  const { base } = await fixture(t);
  const one = Buffer.from('one'), two = Buffer.from('two');
  const { ctx } = context({ one, two });
  const ws = new RunWorkspace(base);
  t.after(() => ws.dispose());
  await ws.putBlob(ctx, 'materials/m0.pdf', 'one', digest(one), 1024);
  await assert.rejects(ws.putBlob(ctx, 'materials/m0.pdf', 'two', digest(two), 1024), /INPUT_REVISION_CONFLICT/);
  await assert.rejects(ws.putBlob(ctx, 'materials/m1.pdf', 'one', digest(two), 1024), /INPUT_REVISION_CONFLICT/);
  await assert.rejects(ws.putBlob(ctx, '../escape.pdf', 'one', digest(one), 1024), /INPUT_PATH_INVALID/);
  await assert.rejects(ws.putBlob(ctx, 'scratch/x.pdf', 'one', digest(one), 1024), /INPUT_PATH_INVALID/);
  if (posix) {
    assert.equal((await stat(join(ws.shared!, 'materials', 'm0.pdf'))).mode & 0o777, 0o400);
    assert.equal((await stat(join(ws.shared!, 'materials'))).mode & 0o777, 0o500);
    assert.equal((await stat(ws.shared!)).mode & 0o777, 0o500);
    await assert.rejects(writeFile(join(ws.shared!, 'materials', 'planted.pdf'), 'x'));
  }
});

test('input paths accept shared files only through host-declared links', async t => {
  const { base, newCwd } = await fixture(t);
  const bytes = Buffer.from('k');
  const { ctx } = context({ m: bytes });
  const ws = new RunWorkspace(base);
  t.after(() => ws.dispose());
  await ws.putBlob(ctx, 'materials/m0.txt', 'm', digest(bytes), 1024);
  await ws.putBytes(ctx, 'knowledge/k0.md', Buffer.from('# rule'));
  const cwd = await newCwd();
  await ws.attach(cwd);
  assert.ok((await workspaceInputPath(cwd, 'knowledge/k0.md')).startsWith(ws.shared! + sep));
  await writeFile(join(cwd, 'scratch', 'note.txt'), 'own');
  assert.equal(await workspaceInputPath(cwd, 'scratch/note.txt'), join(cwd, 'scratch', 'note.txt'));
  for (const bad of ['../x', 'materials/../input.json', '/etc/passwd', 'materials\\m0.txt', 'materials//m0.txt'])
    await assert.rejects(workspaceInputPath(cwd, bad), /WORD_OUTPUT_UNSAFE/, bad);
  // an undeclared link in cwd keeps the old rule (rejected)
  const elsewhere = await mkdtemp(join(tmpdir(), 'bb-elsewhere-'));
  t.after(() => rm(elsewhere, { recursive: true, force: true }));
  await writeFile(join(elsewhere, 'secret.txt'), 'secret');
  await symlink(elsewhere, join(cwd, 'scratch', 'other'), posix ? 'dir' : 'junction');
  await assert.rejects(workspaceInputPath(cwd, 'scratch/other/secret.txt'), /WORD_OUTPUT_UNSAFE/);
  // a redirected declared link is rejected
  const cwd2 = await newCwd();
  await ws.attach(cwd2);
  await rm(join(cwd2, 'materials'), { recursive: false, force: true }).catch(() => undefined);
  await rm(join(cwd2, 'materials'), { force: true }).catch(() => undefined);
  await symlink(elsewhere, join(cwd2, 'materials'), posix ? 'dir' : 'junction');
  await assert.rejects(workspaceInputPath(cwd2, 'materials/secret.txt'), /WORD_OUTPUT_UNSAFE/);
  // without a manifest the cwd is a legacy workspace: real files inside cwd only
  const legacy = await newCwd();
  await mkdir(join(legacy, 'materials'));
  await writeFile(join(legacy, 'materials', 'm0.txt'), 'legacy');
  assert.equal(await workspaceInputPath(legacy, 'materials/m0.txt'), join(legacy, 'materials', 'm0.txt'));
  assert.equal((await readdir(cwd)).includes(WORKSPACE_MANIFEST), true);
});

test('another lease or input revision never reuses a run workspace', async t => {
  const { base } = await fixture(t);
  const ws = new RunWorkspace(base);
  t.after(() => ws.dispose());
  await ws.open(context({}).ctx);
  await assert.rejects(ws.open(context({}, 'lease-2').ctx), /INPUT_REVISION_CONFLICT/);
  await assert.rejects(ws.open(context({}, 'lease-1', 2).ctx), /INPUT_REVISION_CONFLICT/);
  await assert.rejects(ws.open(context({}).ctx, join(base, 'other')), /AUTHORING_WORKSPACE_CONFLICT/);
  await ws.dispose();
  await assert.rejects(ws.open(context({}).ctx), /AUTHORING_WORKSPACE_CLOSED/);
});

test('the financial index is built once per run and published read-only', async t => {
  const { base, newCwd } = await fixture(t);
  const { ctx } = context({});
  const ws = new RunWorkspace(base);
  t.after(() => ws.dispose());
  await ws.open(ctx);
  let builds = 0;
  const first = await newCwd();
  const build = async () => {
    builds++;
    const index = join(first, 'scratch', 'direct-material-index.jsonl');
    await writeFile(index, '{"record":1}\n');
    return { plan: Buffer.from('{"plan":1}'), index };
  };
  const [a, b] = await Promise.all([ws.financialOnce(build), ws.financialOnce(build)]);
  assert.equal(builds, 1);
  assert.equal([a.built, b.built].filter(Boolean).length, 1);
  assert.equal(a.index, b.index);
  assert.ok(a.index!.startsWith(ws.shared! + sep));
  assert.equal(await readFile(a.index!, 'utf8'), '{"record":1}\n');
  assert.deepEqual(await readFile(join(ws.host!, 'financial-plan.json')), Buffer.from('{"plan":1}'));
  const later = await newCwd();
  await ws.attach(later);
  const manifest = JSON.parse(await readFile(join(later, WORKSPACE_MANIFEST), 'utf8'));
  assert.equal(manifest.material_index, a.index);
});

test('dispose removes sealed trees; worker start sweeps only stale foreign run directories', async t => {
  const { base } = await fixture(t);
  const bytes = Buffer.from('x');
  const { ctx } = context({ x: bytes });
  const ws = new RunWorkspace(base);
  await ws.putBlob(ctx, 'materials/m0.txt', 'x', digest(bytes), 1024);
  const root = ws.rootPath!;
  await ws.dispose();
  await assert.rejects(stat(root));
  const stale = join(base, 'run-stale1'), fresh = join(base, 'run-fresh1'), other = join(base, 'keep-me');
  for (const dir of [stale, fresh, other]) await mkdir(join(dir, 'shared', 'materials'), { recursive: true });
  await writeFile(join(stale, 'shared', 'materials', 'm0.txt'), 'old', { mode: 0o400 });
  const old = new Date(Date.now() - 48 * 3600_000);
  await utimes(stale, old, old);
  const live = new RunWorkspace(base);
  t.after(() => live.dispose());
  await live.open(ctx);
  await utimes(live.rootPath!, old, old);                 // old but owned by this process: kept
  const removed = await sweepRunWorkspaces(base);
  assert.deepEqual(removed, ['run-stale1']);
  assert.deepEqual((await readdir(base)).sort(), ['keep-me', 'run-fresh1', live.rootPath!.split(sep).pop()!].sort());
});

test('the Codex profile grants shared inputs read-only and never a root inside cwd', () => {
  const cwd = join(tmpdir(), 'cwd'), shared = join(tmpdir(), 'run-x', 'shared');
  const args = filePermissionArgs(cwd, [shared]).join(' ');
  assert.match(args, new RegExp(`${JSON.stringify(shared).slice(1, -1).replace(/[\\^$.*+?()[\]{}|]/g, '\\$&')}"?\\s*=\\s*"read"`));
  assert.doesNotMatch(args, new RegExp(`${JSON.stringify(shared).slice(1, -1).replace(/[\\^$.*+?()[\]{}|]/g, '\\$&')}"?\\s*=\\s*"write"`));
  assert.throws(() => filePermissionArgs(cwd, [join(cwd, 'materials')]), /AUTHORING_FILE_SANDBOX_UNAVAILABLE/);
  assert.throws(() => filePermissionArgs(cwd, [cwd]), /AUTHORING_FILE_SANDBOX_UNAVAILABLE/);
  assert.equal(filePermissionArgs(cwd).join(' '), filePermissionArgs(cwd, []).join(' '));
});
