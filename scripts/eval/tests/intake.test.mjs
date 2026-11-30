import assert from 'node:assert/strict';
import { execFileSync, spawn } from 'node:child_process';
import { once } from 'node:events';
import { chmod, copyFile, mkdir, mkdtemp, readFile, readdir, rm, stat, writeFile } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { basename, join } from 'node:path';
import { fileURLToPath } from 'node:url';
import { after, before, test } from 'node:test';
import { registerCase } from '../intake.mjs';
import { listCases } from '../list.mjs';
import { checkNoPrivateData } from '../check-no-private-data.mjs';
import { evalPython, updateCaseField, withCaseLock } from '../lib/case-store.mjs';
import { hashFile, sha256 } from '../lib/hash.mjs';
import { resolvePrivate } from '../lib/paths.mjs';
import { assertValid, loadSchema } from '../lib/schema.mjs';

const fixtureScript = fileURLToPath(new URL('../fixtures/synthetic/make_fixture.py', import.meta.url));
const intakeScript = fileURLToPath(new URL('../intake.mjs', import.meta.url));
const caseStore = new URL('../lib/case-store.mjs', import.meta.url).href;
let workspace, fixture;

before(async () => {
  workspace = await mkdtemp(join(tmpdir(), 'bb-eval-intake-'));
  fixture = join(workspace, 'fixture');
  execFileSync(evalPython(), ['-B', fixtureScript, '--out', fixture], { windowsHide: true });
});
after(async () => { if (workspace) await rm(workspace, { recursive: true, force: true }); });

function options(label) {
  return {
    id: 'upd-synthetic', home: join(workspace, label, 'private'), caseDir: join(workspace, label, 'registry'),
    materials: [{ role: 'historical', path: join(fixture, 'historical.docx') },
      { role: 'financial', path: join(fixture, 'financial.xlsx') }],
    gold: join(fixture, 'gold.docx'), market: 'sse', offering: 'private', targetCutoff: '2026-06-30',
    sourceCutoff: '2025-12-31', pendingPolicy: 'other', requirements: join(fixture, 'requirements.txt'),
    authorization: join(fixture, 'authorization.md'), providedBy: 'synthetic-operator',
  };
}

test('stores immutable content, isolates gold, validates a public-only descriptor and preserves the canary', async () => {
  const opt = options('storage');
  const one = await registerCase(opt);
  assertValid(loadSchema('eval-case-v1'), one);
  const manifestPath = resolvePrivate(one.materials_manifest, opt.home);
  const manifest = JSON.parse(await readFile(manifestPath));
  const canary = resolvePrivate(one.gold.canary_ref, opt.home);
  const canaryText = await readFile(canary, 'utf8');
  const publicJson = await readFile(join(opt.caseDir, opt.id + '.json'), 'utf8');
  assert.equal(sha256(canaryText), manifest.canary_sha256);
  assert.equal(manifest.cutoff.basis, 'glossary_recent');
  assert.ok(!publicJson.includes(canaryText.trim()));
  assert.ok(!publicJson.includes(manifest.canary_sha256));
  assert.ok(!publicJson.includes('historical.docx'));
  assert.ok(!publicJson.includes(fixture));
  assert.equal(manifest.materials[0].original_name, 'historical.docx');
  assert.equal(await hashFile(resolvePrivate(one.gold.ref, opt.home)), one.gold.sha256);
  const materials = (await readdir(join(opt.home, 'materials'))).sort();
  assert.deepEqual(materials, one.materials.map(f => f.sha256).sort());
  assert.ok(!materials.includes(one.gold.sha256));
  for (const asset of manifest.materials) {
    const stored = resolvePrivate(asset.ref, opt.home);
    assert.equal(await hashFile(stored), asset.sha256);
    if (process.platform !== 'win32') assert.equal((await stat(stored)).mode & 0o777, 0o400);
  }
  if (process.platform !== 'win32') assert.equal((await stat(canary)).mode & 0o777, 0o400);
  assert.deepEqual(await registerCase(opt), one);
  assert.equal(await readFile(canary, 'utf8'), canaryText);
  assert.equal(await readFile(join(opt.caseDir, opt.id + '.json'), 'utf8'), publicJson);
  assert.equal(await checkNoPrivateData(opt.caseDir, opt.home), 1);
  assert.deepEqual((await listCases(opt.caseDir)).map(row => row.case_id), [opt.id]);
  assert.deepEqual(await listCases(opt.caseDir, 'holdout'), []);
});

test('rejects all five specified intake errors before publishing a case', async () => {
  const opt = options('invalid');
  await assert.rejects(registerCase({ ...opt, materials: [{ role: 'fake', path: opt.gold }] }), /INTAKE_ROLE_INVALID/);
  await assert.rejects(registerCase({ ...opt, materials: [...opt.materials, opt.materials[1]] }), /INTAKE_DUPLICATE_FILE/);
  await assert.rejects(registerCase({ ...opt, market: 'nafmii' }), /INTAKE_TARGET_INVALID/);
  await assert.rejects(registerCase({ ...opt, targetCutoff: '2026-02-31' }), /INTAKE_TARGET_INVALID/);
  await assert.rejects(registerCase({ ...opt, targetCutoff: '2026-03-31', cutoffEvidence: 'synthetic' }), /INTAKE_CUTOFF_MISMATCH/);
  const disguised = join(workspace, 'notes-renamed.docx');
  await copyFile(opt.gold, disguised);
  await assert.rejects(registerCase({ ...opt, materials: [...opt.materials, { role: 'notes', path: disguised }] }), /INTAKE_GOLD_IN_INPUTS/);
  const mimics = join(workspace, 'mimics');
  await mkdir(mimics);
  await copyFile(opt.materials[0].path, join(mimics, 'gold.docx'));
  await assert.rejects(registerCase({ ...opt, materials: [...opt.materials, { role: 'notes', path: join(mimics, 'gold.docx') }] }), /INTAKE_GOLD_IN_INPUTS/);
  const archive = join(workspace, 'sources.zip');
  execFileSync(evalPython(), ['-c', "from zipfile import ZipFile; import sys; z=ZipFile(sys.argv[1],'w'); z.write(sys.argv[2],'renamed.docx'); z.close()", archive, opt.gold]);
  await assert.rejects(registerCase({ ...opt, materials: [...opt.materials, { role: 'notes', path: archive }] }), /INTAKE_GOLD_IN_INPUTS/);
  assert.deepEqual(await listCases(opt.caseDir), []);
});

test('repairs interrupted publication, detects changed files and preserves previously frozen references', async () => {
  const opt = options('retry');
  const all = await Promise.all([registerCase(opt), registerCase(opt), registerCase(opt)]);
  assert.deepEqual(all[0], all[1]);
  assert.deepEqual(all[0], all[2]);
  const entry = all[0], canary = await readFile(resolvePrivate(entry.gold.canary_ref, opt.home));
  await rm(join(opt.caseDir, opt.id + '.json'));
  await rm(resolvePrivate(entry.materials_manifest, opt.home));
  assert.deepEqual(await registerCase(opt), entry);
  assert.deepEqual(await readFile(resolvePrivate(entry.gold.canary_ref, opt.home)), canary);
  const expected = { ref: 'private://expect/synthetic/expected-v1.json', sha256: 'a'.repeat(64),
    extractor_version: 'eval-expect-1', alignment_rate: 1, frozen_at: '2026-06-30T12:00:00Z' };
  await Promise.all([updateCaseField(opt.caseDir, opt.id, 'expected_changes', expected, opt.home), registerCase(opt)]);
  assert.deepEqual((await registerCase(opt)).expected_changes, expected);
  await assert.rejects(registerCase({ ...opt, requirementsText: 'a different task' }), /INTAKE_CASE_CONFLICT/);
  const stored = resolvePrivate('private://materials/' + entry.materials[0].sha256, opt.home);
  await chmod(stored, 0o600);
  await writeFile(stored, 'changed');
  await assert.rejects(registerCase(opt), /INTAKE_SOURCE_CHANGED/);
});

test('separate cases may share legal source hashes and retain their own case metadata', async () => {
  const opt = options('separate');
  await registerCase(opt);
  const second = await registerCase({ ...opt, id: 'upd-independent', materials: [
    { role: 'historical', path: opt.gold }, opt.materials[1]], gold: null,
    market: 'szse', offering: 'private', sourceMarket: 'nafmii', sourceOffering: 'ppn', relation: 'cross_product' });
  assert.equal(second.tags.relation, 'cross_product');
  assert.equal(second.materials[0].sha256, await hashFile(opt.gold));
  assert.equal(second.gold, null);
  assert.deepEqual((await listCases(opt.caseDir)).map(row => row.case_id), ['upd-independent', 'upd-synthetic']);
});

test('from-sample verifies private hash-addressed archive files and uses an independent no-gold case', async () => {
  const opt = options('archive'), root = join(workspace, 'sample-manifest'), assets = join(workspace, 'sample-assets');
  await mkdir(root);
  await mkdir(assets);
  const files = [];
  for (const input of opt.materials) {
    const hash = await hashFile(input.path);
    await copyFile(input.path, join(assets, hash));
    files.push({ upload_role: input.role, path: 'rq-202509/' + basename(input.path), original_filename: basename(input.path),
      sha256: hash, bytes: (await stat(input.path)).size });
  }
  const archive = { batch_id: 'invented', provided_by: 'fixture', authorization: { offline_only: true }, cases: [{
    case_id: 'rq-202509', title: '虚构更新', market: 'sse', offering: 'private', source_latest_cutoff: '2025-12-31',
    requested_target_cutoff: '2026-06-30', target_confirmation: { status: 'confirmed', record_path: 'invented.md' }, files,
  }] };
  await writeFile(join(root, 'manifest.json'), JSON.stringify(archive));
  const args = [intakeScript, '--from-sample', 'rq-202509', '--sample-root', root, '--sample-assets', assets, '--case-dir', opt.caseDir];
  const env = { ...process.env, BB_EVAL_HOME: opt.home };
  const output = execFileSync(process.execPath, args, { env, encoding: 'utf8', windowsHide: true });
  assert.deepEqual(JSON.parse(output), { case_id: 'upd-rq-202509', split: 'dev', materials: 2, has_gold: false });
  const view = JSON.parse(await readFile(join(opt.caseDir, 'upd-rq-202509.json')));
  assert.equal(view.inputs.source_cutoff, archive.cases[0].source_latest_cutoff);
  await writeFile(join(assets, files[1].sha256), 'incorrect source');
  assert.throws(() => execFileSync(process.execPath, args, { env, stdio: 'pipe', windowsHide: true }), error =>
    error.status === 1 && error.stderr.toString().trim() === 'INTAKE_TARGET_INVALID');
});

test('the kernel releases a case lock after the writer exits unexpectedly', { timeout: 20_000 }, async () => {
  const opt = options('lock-owner');
  const script = "import {withCaseLock} from " + JSON.stringify(caseStore) +
    "; await withCaseLock(process.argv[1], 'upd-synthetic', async () => { process.stdout.write('ready\\n'); await new Promise(() => {}); });";
  const child = spawn(process.execPath, ['--input-type=module', '-e', script, opt.caseDir], {
    stdio: ['ignore', 'pipe', 'pipe'], env: { ...process.env, BB_EVAL_HOME: opt.home }, windowsHide: true,
  });
  const closed = once(child, 'close');
  try {
    const [message] = await once(child.stdout, 'data');
    assert.equal(message.toString().trim(), 'ready');
    child.kill();
    await closed;
    assert.equal(await withCaseLock(opt.caseDir, opt.id, () => 42, opt.home), 42);
  } finally { child.kill(); }
});
