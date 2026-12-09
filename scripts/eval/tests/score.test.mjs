import assert from 'node:assert/strict';
import { execFileSync } from 'node:child_process';
import { appendFile, chmod, copyFile, mkdir, mkdtemp, readFile, rm, writeFile } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';
import { after, before, test } from 'node:test';
import { registerCase } from '../intake.mjs';
import { atomicWriteJson, evalPython } from '../lib/case-store.mjs';
import { hashFile, sha256 } from '../lib/hash.mjs';
import { resolvePrivate } from '../lib/paths.mjs';
import { scoreCase } from '../score.mjs';
import { loadSchema, validate } from '../lib/schema.mjs';

const root = fileURLToPath(new URL('../../../', import.meta.url));
const evalDir = join(root, 'scripts', 'eval');
const id = 'upd-synthetic-score';
let area, home, fixtures, registry, env, gold, base, expectedSha, coreSha, directory;

function command(program, args) {
  return execFileSync(program, args, { cwd: root, env, encoding: 'utf8', windowsHide: true });
}
async function json(path) { return JSON.parse(await readFile(path)); }
async function lines(path) {
  return (await readFile(path, 'utf8')).split('\n').filter(Boolean).map(line => JSON.parse(line));
}
function score(path, label, extra = []) {
  return JSON.parse(command(process.execPath, [join(evalDir, 'score.mjs'), '--case', id, '--docx', path,
    '--label', label, ...extra]));
}

before(async () => {
  area = await mkdtemp(join(tmpdir(), 'bb-score-fixture-'));
  home = join(area, 'private');
  registry = join(area, 'index');
  fixtures = join(area, 'fixture');
  env = { ...process.env, BB_EVAL_HOME: home, BB_EVAL_CASES_DIR: registry, BB_EVAL_PYTHON: evalPython() };
  command(evalPython(), ['-B', join(evalDir, 'fixtures', 'synthetic', 'make_fixture.py'), '--out', fixtures]);
  base = join(fixtures, 'historical.docx');
  gold = join(fixtures, 'gold.docx');
  const descriptor = await registerCase({ id, caseDir: registry, home,
    materials: [{ role: 'historical', path: base }, { role: 'financial', path: join(fixtures, 'financial.xlsx') }],
    gold, market: 'sse', offering: 'private', targetCutoff: '2026-06-30', sourceCutoff: '2025-12-31',
    pendingPolicy: 'other', requirements: join(fixtures, 'requirements.txt'),
    authorization: join(fixtures, 'authorization.md'), providedBy: 'synthetic-operator' });
  const evidence = join(home, 'source-evidence', id);
  const baseSha = await hashFile(base);
  await atomicWriteJson(join(evidence, 'entities.json'), { version: 'eval-entity-evidence-v1', case_id: id,
    historical_sha256: baseSha, gold_sha256: descriptor.gold.sha256, issuer: '虚构星桥样本有限公司',
    issuer_aliases: [], related_allowed: [], foreign_entities: ['虚构外部样本公司'] });
  const renderer = process.platform === 'win32' && env.BB_EVAL_RENDER_WSL
    ? command('wsl.exe', ['-d', env.BB_EVAL_RENDER_WSL, '--', 'libreoffice', '--version']).trim()
    : command('libreoffice', ['--version']).trim();
  const pages = Number(command(evalPython(), ['-B', '-c', [
    'from pathlib import Path', 'import sys', 'from scripts.eval.scorers.update.score import _render_pages',
    'print(_render_pages(Path(sys.argv[1]), Path(sys.argv[2])))',
  ].join('\n'), base, area]).trim());
  assert.ok(Number.isInteger(pages) && pages > 0);
  await atomicWriteJson(join(evidence, 'pages-base.json'), { case_id: id, role: 'base',
    sha256: baseSha, renderer, pages });
  // Use the two actual freeze entry points. Both consumers share exactly one comparison algorithm.
  command(evalPython(), ['-B', join(evalDir, 'core', 'draft_core.py'), '--case', id]);
  coreSha = JSON.parse(command(process.execPath, [join(evalDir, 'core', 'freeze_core.mjs'), '--case', id,
    '--sheet', join(home, 'core', id, 'core-review-v1.xlsx')])).sha256;
  expectedSha = JSON.parse(command(evalPython(), ['-B', join(evalDir, 'expect', 'build_expected.py'),
    '--case', id, '--freeze'])).sha256;
  directory = join(home, 'scores', 'debug', id);
});
after(async () => { if (area) await rm(area, { recursive: true, force: true }); });

test('new frozen rulers and published scorecards identify the executing scoring code', async () => {
  const descriptor = await json(join(registry, id + '.json'));
  const ruler = await json(resolvePrivate(descriptor.expected_changes.ref, home));
  const card = await json(resolvePrivate(score(gold, 'code-provenance').scorecard_ref, home));
  const head = command('git', ['rev-parse', 'HEAD']).trim();
  const clean = command('git', ['status', '--porcelain=v1', '--untracked-files=normal']).trim() === '';
  for (const artifact of [ruler, card]) {
    assert.equal(artifact.scorer_version, 'eval-update-scorer-12-dev');
    assert.match(artifact.code_fingerprint, /^[0-9a-f]{64}$/u);
    assert.equal(artifact.git_commit, head);
    assert.equal(artifact.worktree_clean, clean);
  }
  assert.equal(ruler.extractor_version, 'eval-expect-6-dev');
  assert.equal(card.code_fingerprint, ruler.code_fingerprint);
  for (const [artifact, schemaName] of [[card, 'eval-scorecard-v1'], [ruler, 'expected-changes-v1']]) {
    const schema = loadSchema(schemaName);
    for (const field of ['code_fingerprint', 'git_commit', 'worktree_clean']) {
      const partial = { ...artifact };
      delete partial[field];
      assert.ok(validate(schema, partial).length > 0);
    }
    const legacy = { ...artifact };
    for (const field of ['code_fingerprint', 'git_commit', 'worktree_clean']) delete legacy[field];
    if (artifact === card) legacy.scorer_version = 'eval-update-scorer-11';
    else delete legacy.scorer_version;
    assert.deepEqual(validate(schema, legacy), []);
  }
});

test('a frozen synthetic ruler scores gold and the historical manuscript through the debug CLI', async () => {
  const descriptor = await json(join(registry, id + '.json'));
  const ruler = await json(resolvePrivate(descriptor.expected_changes.ref, home));
  const metrics = await json(resolvePrivate(descriptor.core_metrics.ref, home));
  const items = new Map(ruler.items.map(item => [item.id, item]));
  const positions = metrics.metrics.flatMap(metric => metric.positions.map(p => [metric.key, p.pos_id]));
  assert.ok(items.size > 200 && metrics.metrics.length === 27 && positions.length >= 27);
  for (const [label, path] of [['gold', gold], ['base', base]]) {
    const first = score(path, label);
    const cardPath = resolvePrivate(first.scorecard_ref, home);
    const card = await json(cardPath);
    const changes = await lines(resolvePrivate(card.changes_ref, home));
    const core = await lines(resolvePrivate(card.core_verdicts_ref, home));
    const audit = await lines(resolvePrivate(card.text_audit_ref, home));
    assert.ok(audit.length > 0);
    assert.equal(audit.length, Object.values(card.text_review).reduce((a, b) => a + b, 0));
    assert.equal(card.text_review.verified + card.text_review.incorrect, 0);
    assert.equal(card.states.text.extra_change + card.states.text.covered, 0);
    assert.equal(card.hard_gates.disclosure_facts, card.text_review.pending_review ? 'pending_human' : 'pass');
    assert.equal(card.arm, 'debug');
    assert.equal(card.purpose, 'debug');
    assert.equal(card.scorer_version, 'eval-update-scorer-12-dev');
    assert.equal(card.material_acceptance.review_sha256, null);
    assert.equal(card.expected_sha256, expectedSha);
    assert.equal(card.core_metrics_sha256, coreSha);
    assert.equal(card.hard_gates.dual_docx_consistency, 'n/a');
    assert.equal(card.hard_gates.no_open_major_findings, 'pending_human');
    assert.deepEqual(changes.map(r => r.id).sort(), [...items.keys()].sort());
    assert.deepEqual(core.map(r => JSON.stringify([r.key, r.pos_id])).sort(), positions.map(p => JSON.stringify(p)).sort());
    for (const row of changes) {
      const item = items.get(row.id);
      assert.deepEqual([row.strength, row.expect, row.dimension, row.kind], [item.strength, item.expect, item.dimension, item.kind]);
      const state = item.strength === 'soft' ? (label === 'gold' ? 'covered' : 'not_covered') :
        item.expect === 'retain' ? 'retained' : label === 'gold' ? 'changed_ok' : 'missed';
      assert.equal(row.state, state, JSON.stringify([row.id, row.kind]));
    }
    if (label === 'gold') {
      assert.ok(core.every(v => v.correct === true), JSON.stringify(core.filter(v => !v.correct).map(v => [v.key, v.verdict])));
      assert.equal(card.scores.core_metric_accuracy, 1);
      assert.equal(card.scores.extra_addition_count + card.scores.extra_change_count, 0);
      assert.equal(card.hard_gates.no_cross_entity_facts, 'pass');
      const snapshots = [await readFile(cardPath)];
      const files = [card.changes_ref, card.core_verdicts_ref, card.text_audit_ref].map(ref => resolvePrivate(ref, home));
      const details = await Promise.all(files.map(file => hashFile(file)));
      for (let i = 0; i < 2; i++) {
        score(path, label);
        snapshots.push(await readFile(cardPath));
        assert.deepEqual(await Promise.all(files.map(file => hashFile(file))), details);
      }
      assert.deepEqual(snapshots[0], snapshots[1]);
      assert.deepEqual(snapshots[1], snapshots[2]);
      await atomicWriteJson(join(home, 'reviews', 'synthetic.json'), { reviewer_id: 'fixture-reviewer',
        generated_by_model: false, reviewed_at: '2000-01-01T00:00:00Z', clean_sha256: await hashFile(gold), findings: [] });
      score(path, 'with-review', ['--review', 'private://reviews/synthetic.json']);
      assert.equal((await json(join(directory, 'with-review', 'scorecard.json'))).verdict,
        card.text_review.pending_review ? 'pending_human' : 'pass');
    }
  }
});

test('a sealed run refuses changed artifacts before scoring and preserves the published generation', async () => {
  const runId = 'synthetic-score-run';
  const runDir = join(home, 'runs', runId);
  await mkdir(runDir, { recursive: true });
  const path = join(runDir, 'clean.docx');
  await copyFile(gold, path);
  const digest = await hashFile(path);
  const run = { run_id: runId, case_id: id, purpose: 'target', arm: 'codex-ref',
    outputs: { clean: { ref: 'private://runs/' + runId + '/clean.docx', sha256: digest } },
    outputs_seal: { files: { 'clean.docx': digest } } };
  await atomicWriteJson(join(runDir, 'run.json'), run);
  const opt = { home, 'case-dir': registry, run: runId };
  const first = await scoreCase(opt);
  const card = resolvePrivate(first.scorecard_ref, home);
  const hash = sha256(await readFile(card));
  await writeFile(path, 'synthetic alteration');
  await assert.rejects(() => scoreCase(opt), /RUN_OUTPUT_TAMPERED/u);
  assert.equal(sha256(await readFile(card)), hash);
  assert.equal((await json(card)).purpose, 'target');
});

async function materialFixture(t) {
  const descriptor = await json(join(registry, id + '.json'));
  const rulerPath = resolvePrivate(descriptor.expected_changes.ref, home);
  const ruler = await json(rulerPath);
  const path = join(home, 'source-evidence', id, 'material-review.json');
  t.after(() => rm(path, { force: true }));
  const materials = descriptor.materials.map(({ role, sha256 }) => ({ role, sha256 })).reverse();
  const review = { version: 'eval-material-review-v1', case_id: id, expected_sha256: expectedSha,
    materials, reviewer: 'synthetic-evidence-reviewer', items: [] };
  const replacement = ruler.text_changes.find(row => row.old === '发行人依托经营活动安排偿债资金。');
  const addition = ruler.text_changes.find(row => row.old === null && row.new?.startsWith('本次补充说明'));
  const removal = ruler.text_changes.find(row => row.old?.startsWith('原合作安排') && row.new === null);
  assert.ok(replacement && addition && removal);
  return { path, review, replacement, addition, removal, rulerPath };
}

test('the material review selects the original for missing replacements, insertions and deletions in both CLI modes', async t => {
  const { path, review, replacement, addition, removal, rulerPath } = await materialFixture(t);
  review.items = [replacement, addition, removal].map(row => ({
    item_id: row.id, status: 'missing', reason: '该项需要本次未提供的专项补充材料。',
  }));
  await atomicWriteJson(path, review);
  const requested = new Set(review.items.map(item => item.item_id));
  const runId = 'synthetic-material-run';
  const runDir = join(home, 'runs', runId);
  await mkdir(runDir, { recursive: true });
  await copyFile(gold, join(runDir, 'clean.docx'));
  const digest = await hashFile(gold);
  await atomicWriteJson(join(runDir, 'run.json'), { run_id: runId, case_id: id, purpose: 'target', arm: 'codex-ref',
    outputs: { clean: { ref: 'private://runs/' + runId + '/clean.docx', sha256: digest } },
    outputs_seal: { files: { 'clean.docx': digest } } });
  const runReceipt = JSON.parse(command(process.execPath, [join(evalDir, 'score.mjs'), '--run', runId]));
  const baseReceipt = score(base, 'material-base');
  const goldReceipt = score(gold, 'material-gold');
  const reviewHash = await hashFile(path);
  const ruler = await json(rulerPath);
  // The added disclosure contains 本期, also recorded by the reader as a reporting period.
  const addedPeriods = ruler.items.filter(item => item.kind === 'period_expr' && item.expect === 'insert' &&
    item.anchor.after_old_paragraph === 16 && item.anchor.insertion_ordinal === 1 && item.anchor.ordinal === 1);
  assert.equal(addedPeriods.length, 1);
  for (const [receipt, correct] of [[runReceipt, 0], [goldReceipt, 0], [baseReceipt, 3]]) {
    const card = await json(resolvePrivate(receipt.scorecard_ref, home));
    const finding = card.material_acceptance;
    assert.equal(receipt.material_verdict, finding.verdict);
    assert.equal(card.scorer_version, 'eval-update-scorer-12-dev');
    assert.equal(finding.review_sha256, reviewHash);
    assert.equal(receipt.verdict, card.verdict);
    const evidence = await json(join(dirname(resolvePrivate(card.changes_ref, home)), 'evidence.json'));
    const results = evidence.material_acceptance_items.filter(row => row.policy === 'missing');
    assert.deepEqual(finding.missing, { correct, total: 3 }, JSON.stringify(results));
    const scored = results.filter(row => row.counted !== false);
    assert.equal(scored.length, requested.size);
    assert.deepEqual(new Set(scored.map(row => row.id)), requested);
    assert.equal(scored.filter(row => row.result === 'pass').length, correct);
    const witnesses = results.filter(row => row.counted === false);
    const changes = await lines(resolvePrivate(card.changes_ref, home));
    const formats = changes.filter(row => row.kind === 'paragraph_format' &&
      row.old_locator?.part === replacement.old_locator.part && row.old_locator?.paragraph === replacement.old_locator.paragraph);
    assert.equal(formats.length, 1);
    const formatId = formats[0].id;
    assert.ok(ruler.items.some(item => item.kind === 'paragraph_format' && item.id === formatId));
    assert.deepEqual(witnesses.map(row => row.id).sort(), [addedPeriods[0].id, formatId].sort());
    const format = witnesses.find(row => row.id === formatId);
    assert.equal(format.review_inherited_from, replacement.id);
    assert.equal(format.review_reason, scored.find(row => row.id === replacement.id).review_reason);
    assert.deepEqual(format.old_locator, replacement.old_locator);
    assert.equal(format.result, 'pass');
    assert.equal(format.reason, 'unchanged_at_historical_position');
    assert.equal(format.required_change, false);
    assert.equal(format.extra_change, false);
    const witness = witnesses.find(row => row.id === addedPeriods[0].id);
    const owner = scored.find(row => row.id === addition.id);
    assert.equal(witness.block_id, owner.id);
    assert.equal(witness.review_inherited_from, owner.id);
    assert.equal(witness.reason, 'same_reviewed_text_field');
    assert.equal(witness.review_reason, owner.review_reason);
    assert.equal(witness.result, owner.result);
    assert.equal(witness.required_change, false);
    assert.equal(witness.extra_change, false);
    assert.ok(scored.every(row => row.result === (correct === 3 ? 'pass' : 'fail')));
    assert.equal(card.expected_sha256, expectedSha);
  }
  const goldCardPath = resolvePrivate(goldReceipt.scorecard_ref, home);
  const published = await readFile(goldCardPath);
  score(gold, 'material-gold');
  assert.deepEqual(await readFile(goldCardPath), published);
  assert.equal(await hashFile(rulerPath), expectedSha);
  assert.equal(await hashFile(base), review.materials.find(entry => entry.role === 'historical').sha256);
});

test('a selector keeps only the unsupported field in a mixed paragraph at its old value', async t => {
  const { path, review, replacement } = await materialFixture(t);
  const selector = { prefix: '发行人依托', suffix: '经营活动' };
  review.items = [{ item_id: replacement.id, status: 'missing', reason: '持续性需要补充凭证。', selector }];
  await atomicWriteJson(path, review);
  const hybrid = join(fixtures, 'hybrid.docx');
  command(evalPython(), ['-B', '-c', [
    'from zipfile import ZipFile', 'import sys',
    'with ZipFile(sys.argv[1]) as source, ZipFile(sys.argv[2], "w") as target:',
    '    for member in source.infolist():',
    '        data = source.read(member)',
    '        if member.filename == "word/document.xml":',
    '            old, new = (s.encode() for s in sys.argv[3:5])',
    '            assert data.count(old) == 1',
    '            data = data.replace(old, new)',
    '        target.writestr(member, data)',
  ].join('\n'), gold, hybrid, replacement.new, replacement.new.replace('持续经营活动', '经营活动')]);
  const receipt = score(hybrid, 'material-hybrid');
  const card = await json(resolvePrivate(receipt.scorecard_ref, home));
  const evidence = await json(join(dirname(resolvePrivate(card.changes_ref, home)), 'evidence.json'));
  const findings = evidence.material_acceptance_items.filter(row => row.result !== 'pass');
  assert.deepEqual(card.material_acceptance.missing, { correct: 1, total: 1 });
  assert.equal(card.material_acceptance.baseline.correct, card.material_acceptance.baseline.total, JSON.stringify(findings));
  assert.equal(receipt.material_verdict, 'pass', JSON.stringify(findings));
  const original = score(base, 'material-mixed-original');
  const missed = (await json(resolvePrivate(original.scorecard_ref, home))).material_acceptance;
  assert.deepEqual(missed.missing, { correct: 1, total: 1 });
  assert.ok(missed.required_changes.correct < missed.required_changes.total);
  assert.equal(original.material_verdict, 'fail');
});

test('invalid evidence never replaces a published score, including case, material and selector conflicts', async t => {
  const { path, review, replacement } = await materialFixture(t);
  const label = 'material-input-guard';
  const target = { case: id, home, 'case-dir': registry, docx: gold, label };
  await atomicWriteJson(path, review);
  const receipt = await scoreCase(target);
  const cardPath = resolvePrivate(receipt.scorecard_ref, home);
  const published = await readFile(cardPath);
  const missing = { item_id: replacement.id, status: 'missing', reason: '合成缺件' };
  const field = { ...missing, selector: { prefix: '发行人依托', suffix: '经营活动' } };
  const mismatch = /SCORE_MATERIAL_REVIEW_MISMATCH/u;
  const invalid = /SCORE_MATERIAL_REVIEW_(?:INVALID|OVERLAP)/u;
  for (const [changes, error] of [
    [{ case_id: 'another-synthetic-case' }, mismatch], [{ expected_sha256: '0'.repeat(64) }, mismatch],
    [{ materials: review.materials.slice(1) }, mismatch], [{ materials: [...review.materials, review.materials[0]] }, mismatch],
    [{ materials: review.materials.map(row => ({ ...row, role: 'audit' })) }, mismatch],
    [{ reviewer: '  ' }, invalid], [{ items: [missing, { ...missing, status: 'unresolved' }] }, invalid],
    [{ items: [field, { ...field }] }, invalid], [{ items: [field, missing] }, invalid],
    [{ items: [field, { ...field, selector: { prefix: '依托', suffix: '经营活动' } }] }, invalid],
  ]) {
    await atomicWriteJson(path, { ...review, ...changes });
    await assert.rejects(() => scoreCase(target), error);
    assert.deepEqual(await readFile(cardPath), published);
  }
  await atomicWriteJson(path, review);
  const financial = review.materials.find(entry => entry.role === 'financial');
  const storedPath = join(home, 'materials', financial.sha256);
  const bytes = await readFile(storedPath);
  await chmod(storedPath, 0o600);
  try {
    await appendFile(storedPath, 'synthetic drift');
    await assert.rejects(() => scoreCase(target), /SCORE_MATERIAL_SOURCE_TAMPERED/u);
    assert.deepEqual(await readFile(cardPath), published);
  } finally {
    await writeFile(storedPath, bytes);
    await chmod(storedPath, 0o400);
  }
});

test('coordinated material substitutions cannot replace a score bound to the intake and frozen ruler', async t => {
  const { path, review } = await materialFixture(t);
  const registryPath = join(registry, id + '.json');
  const descriptor = await json(registryPath);
  const manifestPath = resolvePrivate(descriptor.materials_manifest, home);
  const registration = await json(manifestPath);
  const target = { case: id, home, 'case-dir': registry, docx: gold, label: 'bound-material-registration' };
  await atomicWriteJson(path, review);
  const cardPath = resolvePrivate((await scoreCase(target)).scorecard_ref, home);
  const published = await readFile(cardPath);
  const alternate = join(fixtures, 'alternate-financial.xlsx');
  await copyFile(join(fixtures, 'financial.xlsx'), alternate);
  command(evalPython(), ['-B', '-c', [
    'from zipfile import ZipFile', 'import sys',
    'with ZipFile(sys.argv[1], "a") as workbook: workbook.comment = b"alternate synthetic source"',
  ].join('\n'), alternate]);
  const hash = await hashFile(alternate);
  const alternateBytes = (await readFile(alternate)).length;
  await copyFile(alternate, join(home, 'materials', hash));
  const substitute = entries => entries.map(row => row.role === 'financial' ? { ...row, sha256: hash,
    ...('bytes' in row ? { bytes: alternateBytes } : {}), ...('ref' in row ? { ref: 'private://materials/' + hash } : {}),
  } : row);
  const rejected = async () => {
    await assert.rejects(() => scoreCase(target), /SCORE_MATERIAL_REVIEW_MISMATCH/u);
    assert.deepEqual(await readFile(cardPath), published);
  };
  try {
    await atomicWriteJson(registryPath, { ...descriptor, materials: substitute(descriptor.materials) });
    await atomicWriteJson(path, { ...review, materials: substitute(review.materials) });
    await rejected();
    // Even a changed manifest with the right case and split cannot change the sources bound by the ruler.
    await atomicWriteJson(manifestPath, { ...registration, materials: substitute(registration.materials) });
    await rejected();
    await atomicWriteJson(path, review);
    await atomicWriteJson(registryPath, { ...descriptor, gold: { ...descriptor.gold, sha256: hash } });
    await atomicWriteJson(manifestPath, { ...registration, gold: { ...registration.gold, sha256: hash } });
    await rejected();
    await atomicWriteJson(registryPath, descriptor);
    for (const change of [{ split: 'holdout' }, { case_id: 'another-synthetic-case' }, { materials: [] },
      { gold: { ...registration.gold, sha256: hash } }]) {
      await atomicWriteJson(manifestPath, { ...registration, ...change });
      await rejected();
    }
    await atomicWriteJson(manifestPath, registration);
    const alias = 'private://manifests/alternate-synthetic-case.json';
    await atomicWriteJson(resolvePrivate(alias, home), registration);
    await atomicWriteJson(registryPath, { ...descriptor, materials_manifest: alias });
    await rejected();
  } finally {
    await atomicWriteJson(registryPath, descriptor);
    await atomicWriteJson(manifestPath, registration);
  }
});

test('D.2 #33 a gold erratum changes the scorecard ruler hash and the frozen position state on replay', async () => {
  const descriptor = await json(join(registry, id + '.json'));
  const frozenPath = resolvePrivate(descriptor.expected_changes.ref, home);
  const frozen = await json(frozenPath);
  const target = frozen.items.find(item => item.kind === 'period_expr' && item.strength === 'strict' &&
    item.expect === 'change' && item.old?.period && item.new?.period);
  assert.ok(target, 'the fixture must contain a strict period change');
  async function replay() {
    const receipt = score(base, 'erratum-replay');
    const card = await json(resolvePrivate(receipt.scorecard_ref, home));
    const rows = await lines(resolvePrivate(card.changes_ref, home));
    const row = rows.find(item => item.id === target.id);
    assert.ok(row);
    return { hash: card.expected_sha256, state: row.state };
  }
  assert.deepEqual(await replay(), { hash: expectedSha, state: 'missed' });
  const correctedHash = command(evalPython(), ['-B', '-c', [
    'import hashlib, json, pathlib, sys',
    'ruler = json.loads(pathlib.Path(sys.argv[1]).read_bytes())',
    'item = next(row for row in ruler["items"] if row["id"] == sys.argv[2])',
    'item["expect"] = "retain"',
    'del item["new"]',
    'ruler["counts"]["change"] -= 1',
    'ruler["counts"]["retain"] += 1',
    'canonical = json.dumps(ruler, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")',
    'print(hashlib.sha256(canonical).hexdigest())',
  ].join('\n'), frozenPath, target.id]).trim();
  assert.notEqual(correctedHash, expectedSha);
  const ignorePath = join(home, 'ignore', id + '.jsonl');
  await mkdir(dirname(ignorePath), { recursive: true });
  const common = { version: 'ignore-v1', case_id: id, item_id: target.id, output_form_sha256: null,
    reviewer: 'fixture-reviewer', reviewed_at: '2000-01-01T00:00:00Z', compare_id: 'synthetic-erratum',
    note: '合成期间项勘误回归' };
  await appendFile(ignorePath, JSON.stringify({ ...common, decision: 'gold_erratum', corrected_expect: { expect: 'retain' } }) + '\n');
  try {
    assert.deepEqual(await replay(), { hash: correctedHash, state: 'retained' });
    assert.equal(await hashFile(frozenPath), expectedSha);
  } finally {
    await appendFile(ignorePath, JSON.stringify({ ...common, decision: 'revoked' }) + '\n');
  }
  assert.deepEqual(await replay(), { hash: expectedSha, state: 'missed' });
});

test('parallel reruns retain a matching complete set of private details', async () => {
  const options = { home, 'case-dir': registry, case: id, label: 'concurrent' };
  await Promise.all([scoreCase({ ...options, docx: gold }), scoreCase({ ...options, docx: base })]);
  const card = await json(join(directory, options.label, 'scorecard.json'));
  const changes = resolvePrivate(card.changes_ref, home);
  const core = resolvePrivate(card.core_verdicts_ref, home);
  assert.equal(dirname(changes), dirname(core));
  const evidence = await json(join(dirname(core), 'evidence.json'));
  assert.equal(card.scores.change_accuracy, evidence.output_sha256 === await hashFile(gold) ? 1 : 0);
  assert.ok((await lines(core)).length > 0 && (await lines(changes)).length > 0);
});

test('a case-specific source and reviewer decide a fact through the score CLI', async () => {
  const first = score(gold, 'source-bound');
  const cardPath = resolvePrivate(first.scorecard_ref, home);
  const original = await json(cardPath);
  const audit = await lines(resolvePrivate(original.text_audit_ref, home));
  const disclosure = audit.find(row => row.old?.startsWith('发行人依托经营活动安排偿债资金。'));
  assert.ok(disclosure?.new && disclosure.reference === disclosure.new);
  const proof = Buffer.from('虚构发行人同期偿债安排决议，正文第一条。');
  const sourceSha = sha256(proof);
  const proofs = join(home, 'source-evidence', id, 'disclosure-sources');
  const ledger = join(home, 'ignore', id + '.jsonl');
  await mkdir(proofs, { recursive: true });
  await mkdir(dirname(ledger), { recursive: true });
  await writeFile(join(proofs, sourceSha), proof);
  const common = { version: 'ignore-v1', case_id: id, item_id: 'D-synthetic-arrangement', output_form_sha256: null,
    reviewer: 'synthetic-reviewer', reviewed_at: '2026-06-30T12:00:00Z', compare_id: null, note: '合成证据' };
  const fact = { block_id: disclosure.id, ruler_sha256: expectedSha, context_sha256: disclosure.context_sha256,
    source_sha256: sourceSha, source_locator: '第一条', role: '发行人偿债安排', report_date: '2026-06-30',
    reviewed_reasons: ['other'], accepted_forms: [disclosure.new], rejected_forms: [disclosure.old] };
  await appendFile(ledger, JSON.stringify({ ...common, decision: 'fact_requirement', fact }) + '\n');
  try {
    for (const [file, state] of [[gold, 'changed_ok'], [base, 'missed']]) {
      score(file, 'source-bound');
      const card = await json(cardPath);
      const facts = (await lines(resolvePrivate(card.changes_ref, home))).filter(row => row.kind === 'disclosure_fact');
      assert.deepEqual(facts.map(row => [row.id, row.state]), [[common.item_id, state]]);
      if (state === 'missed') assert.equal(card.hard_gates.disclosure_facts, 'fail');
    }
    await writeFile(join(proofs, sourceSha), 'synthetic changed source');
    score(gold, 'source-bound');
    const changed = await json(cardPath);
    const waiting = (await lines(resolvePrivate(changed.text_audit_ref, home))).find(row => row.id === disclosure.id);
    assert.equal(waiting.status, 'pending_review');
    assert.equal(waiting.decisions[0].reason, 'source_or_period_unverified');
  } finally {
    await appendFile(ledger, JSON.stringify({ ...common, decision: 'revoked' }) + '\n');
  }
});

test('a legacy ruler reconstructs traceable text only from its bound reference bytes', async () => {
  const registryPath = join(registry, id + '.json');
  const descriptor = await json(registryPath);
  const current = await json(resolvePrivate(descriptor.expected_changes.ref, home));
  const { text_changes, text_locations, ...legacy } = current;
  assert.ok(text_changes.length);
  legacy.extractor_version = 'eval-expect-4';
  const ref = 'private://expect/' + id + '/expected-v90.json';
  await atomicWriteJson(resolvePrivate(ref, home), legacy);
  const sha = await hashFile(resolvePrivate(ref, home));
  try {
    await atomicWriteJson(registryPath, { ...descriptor, expected_changes: { ...descriptor.expected_changes,
      ref, sha256: sha, extractor_version: 'eval-expect-4' } });
    const receipt = score(base, 'legacy-source');
    const card = await json(resolvePrivate(receipt.scorecard_ref, home));
    assert.equal(card.expected_sha256, sha);
    const audit = await lines(resolvePrivate(card.text_audit_ref, home));
    assert.deepEqual(audit.map(row => row.id).sort(), text_changes.map(row => row.id).sort());
    const invalidRef = 'private://expect/' + id + '/expected-v91.json';
    const invalidPath = resolvePrivate(invalidRef, home);
    await atomicWriteJson(invalidPath, { ...legacy, sources: { ...legacy.sources, gold_sha256: '0'.repeat(64) } });
    await atomicWriteJson(registryPath, { ...descriptor, expected_changes: { ...descriptor.expected_changes,
      ref: invalidRef, sha256: await hashFile(invalidPath), extractor_version: 'eval-expect-4' } });
    await assert.rejects(() => scoreCase({ case: id, home, 'case-dir': registry, docx: base, label: 'legacy-source' }),
      /SCORE_TEXT_REFERENCE_TAMPERED/u);
  } finally {
    await atomicWriteJson(registryPath, descriptor);
  }
});

test('a holdout run reads its own seal in the explicitly selected partition', async () => {
  const runId = 'synthetic-shared-id';
  const holds = join(home, 'holdout', 'runs', runId);
  const dev = join(home, 'runs', runId);
  const bad = { run_id: runId, case_id: id, arm: 'codex-ref', purpose: 'target', outputs: {},
    outputs_seal: { files: {} } };
  await atomicWriteJson(join(dev, 'run.json'), { ...bad, run_id: 'wrong-split' });
  await atomicWriteJson(join(holds, 'run.json'), bad);
  const desc = await json(join(registry, id + '.json'));
  const holdIndex = join(area, 'hold-index');
  await atomicWriteJson(join(holdIndex, id + '.json'), { ...desc, split: 'holdout' });
  await assert.rejects(() => scoreCase({ home, 'case-dir': holdIndex, case: id, run: runId }), /RUN_OUTPUT_TAMPERED/u);
  await assert.rejects(() => scoreCase({ home, 'case-dir': holdIndex, split: 'holdout', run: runId }), /RUN_OUTPUT_TAMPERED/u);
});
