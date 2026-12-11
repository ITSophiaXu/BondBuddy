import { spawn } from 'node:child_process';
import { copyFile, mkdir, mkdtemp, readFile, rename, rm } from 'node:fs/promises';
import { basename, dirname, join, resolve } from 'node:path';
import { fileURLToPath, pathToFileURL } from 'node:url';
import { isDeepStrictEqual, parseArgs } from 'node:util';
import { atomicWriteJson, caseDirectory, evalPython } from './lib/case-store.mjs';
import { hashFile, sha256, verifySeal } from './lib/hash.mjs';
import { evalHome, resolvePrivate, safeId } from './lib/paths.mjs';
import { assertValid, loadSchema } from './lib/schema.mjs';

const root = fileURLToPath(new URL('../../', import.meta.url));
const details = ['changes.jsonl', 'core.jsonl', 'evidence.json', 'text-audit.jsonl'];
const validate = (version, value) => assertValid(loadSchema(version), value);

async function optional(path) {
  try { return await readFile(path); }
  catch (error) { if (error.code === 'ENOENT') return null; throw error; }
}

async function frozen(record, version, caseId, home) {
  const path = resolvePrivate(record.ref, home);
  const raw = await readFile(path);
  if (sha256(raw) !== record.sha256) throw new Error('SCORE_RULER_TAMPERED');
  const doc = validate(version, JSON.parse(raw));
  if (doc.case_id !== caseId) throw new Error('SCORE_RULER_MISMATCH');
  return { path, sha256: record.sha256, sources: doc.sources };
}

async function materialReview(descriptor, sources, prefix, home) {
  const path = resolvePrivate('private://' + prefix + 'source-evidence/' + descriptor.case_id + '/material-review.json', home);
  let raw;
  try { raw = await optional(path); }
  catch { throw new Error('SCORE_MATERIAL_REVIEW_UNREADABLE'); }
  if (raw === null) return { material_review: null, material_review_sha256: null };
  let review;
  try {
    review = validate('eval-material-review-v1', JSON.parse(new TextDecoder('utf-8', { fatal: true }).decode(raw)));
  } catch {
    throw new Error('SCORE_MATERIAL_REVIEW_INVALID');
  }
  const manifestRef = 'private://' + prefix + 'manifests/' + descriptor.case_id + '.json';
  if (descriptor.materials_manifest !== manifestRef) throw new Error('SCORE_MATERIAL_REVIEW_MISMATCH');
  let registration;
  try { registration = JSON.parse(await readFile(resolvePrivate(manifestRef, home), 'utf8')); }
  catch { throw new Error('SCORE_MATERIAL_REGISTRATION_UNREADABLE'); }
  const materialKeys = entries => Array.isArray(entries)
    ? entries.map(row => JSON.stringify([row?.role, row?.sha256])).sort() : null;
  const actual = materialKeys(descriptor.materials);
  const historical = descriptor.materials.find(row => row.role === 'historical');
  const financial = descriptor.materials.filter(row => row.role !== 'historical').map(row => row.sha256).sort();
  const gold = descriptor.gold?.sha256 ?? null;
  const matchesRegistration = registration?.case_id === descriptor.case_id && registration.split === descriptor.split &&
    (registration.gold?.sha256 ?? null) === gold && isDeepStrictEqual(materialKeys(registration.materials), actual);
  const matchesRuler = sources.gold_sha256 === gold && sources.historical_sha256 === historical.sha256 &&
    Array.isArray(sources.financial_sha256) && isDeepStrictEqual(financial, [...sources.financial_sha256].sort());
  if (review.case_id !== descriptor.case_id || review.expected_sha256 !== descriptor.expected_changes.sha256 ||
      !matchesRegistration || !matchesRuler || !isDeepStrictEqual(materialKeys(review.materials), actual)) {
    throw new Error('SCORE_MATERIAL_REVIEW_MISMATCH');
  }
  const selectorsByItem = new Map();
  for (const { item_id, selector } of review.items) {
    const key = selector ? JSON.stringify([selector.prefix, selector.suffix]) : null;
    const keys = selectorsByItem.get(item_id) || new Set();
    if ((selector && !/^B-[0-9a-f]{64}$/u.test(item_id)) || keys.has(key) || keys.has(null) ||
        (key === null && keys.size > 0)) throw new Error('SCORE_MATERIAL_REVIEW_INVALID');
    keys.add(key);
    selectorsByItem.set(item_id, keys);
  }
  for (const digest of new Set(descriptor.materials.map(material => material.sha256))) {
    const materialPath = resolvePrivate('private://' + prefix + 'materials/' + digest, home);
    let actualDigest;
    try { actualDigest = await hashFile(materialPath); }
    catch { throw new Error('SCORE_MATERIAL_SOURCE_TAMPERED'); }
    if (actualDigest !== digest) throw new Error('SCORE_MATERIAL_SOURCE_TAMPERED');
  }
  return { material_review: review, material_review_sha256: sha256(raw) };
}

async function scorePython(job) {
  const child = spawn(evalPython(), ['-B', '-m', 'scripts.eval.scorers.update.score'], {
    cwd: root, env: { ...process.env, PYTHONUTF8: '1' }, windowsHide: true, stdio: ['pipe', 'pipe', 'pipe'],
  });
  let output = '', diagnostic = '';
  child.stdout.setEncoding('utf8').on('data', chunk => { output += chunk; });
  child.stderr.setEncoding('utf8').on('data', chunk => { diagnostic = (diagnostic + chunk).slice(-4096); });
  return new Promise((ok, fail) => {
    child.on('error', () => fail(new Error('EVAL_PYTHON_UNAVAILABLE')));
    child.stdin.on('error', () => {}); // The process error or exit status identifies the failure.
    child.on('close', code => {
      if (code !== 0) return fail(new Error(/^(?:SCORE|EVAL|RUN|EXPECT)_[A-Z_]+$/u.test(diagnostic.trim())
        ? diagnostic.trim() : 'SCORE_EVALUATION_FAILED'));
      try { ok(JSON.parse(output)); } catch { fail(new Error('SCORE_EVALUATION_FAILED')); }
    });
    child.stdin.end(JSON.stringify(job));
  });
}

async function publish(stage, target, card, generation) {
  if (!/^[0-9a-f]{64}$/u.test(generation)) throw new Error('SCORE_EVALUATION_FAILED');
  const destination = join(target, generation);
  try { await rename(stage, destination); }
  catch (error) {
    if (!['EEXIST', 'ENOTEMPTY', 'EPERM', 'EACCES'].includes(error.code)) throw error;
    for (const name of details) {
      if (await hashFile(join(stage, name)) !== await hashFile(join(destination, name))) {
        throw new Error('SCORE_DETAILS_CONFLICT');
      }
    }
  }
  // The card is the only mutable pointer. Readers always reach one complete generation.
  await atomicWriteJson(join(target, 'scorecard.json'), card);
}

export async function scoreCase(options) {
  const home = evalHome(options.home);
  const runId = options.run ? safeId(options.run) : null;
  if (runId ? options.docx || options.label : !options.case || !options.docx || !options.label) {
    throw new Error('SCORE_ARGUMENTS_INVALID');
  }
  const registry = caseDirectory(options['case-dir']);
  const caseFor = async id => validate('eval-case-v1', JSON.parse(await readFile(join(registry, safeId(id) + '.json'))));
  const selected = options.case ? await caseFor(options.case) : null;
  const split = options.split || selected?.split || 'dev';
  if (!['dev', 'holdout'].includes(split) || (selected && selected.split !== split)) {
    throw new Error('SCORE_RUN_MISMATCH');
  }
  const prefix = split === 'holdout' ? 'holdout/' : '';
  const run = runId ? JSON.parse(await readFile(resolvePrivate('private://' + prefix + 'runs/' + runId + '/run.json', home))) : null;
  if (run && (run.run_id !== runId || (options.case && options.case !== run.case_id))) {
    throw new Error('SCORE_RUN_MISMATCH');
  }
  const id = safeId(options.case || run.case_id);
  const label = run ? '' : safeId(options.label);
  const descriptor = selected || await caseFor(id);
  if (descriptor.case_id !== id || descriptor.split !== split) throw new Error('SCORE_RULER_MISMATCH');
  const scoresRef = 'private://' + prefix + 'scores/' + (runId || ('debug/' + id + '/' + label));
  const directory = resolvePrivate(scoresRef, home);
  const declared = run ? Object.fromEntries(Object.entries(run.outputs).map(([role, entry]) => {
    if (!entry.ref.startsWith('private://' + prefix + 'runs/' + runId + '/')) throw new Error('RUN_OUTPUT_TAMPERED');
    return [role, resolvePrivate(entry.ref, home)];
  })) : { clean: resolve(options.docx) };
  if (run) {
    const sealed = Object.fromEntries(Object.entries(declared).map(([role, path]) => [basename(run.outputs[role].ref), path]));
    if (Object.keys(sealed).length !== Object.keys(declared).length) throw new Error('RUN_OUTPUT_TAMPERED');
    await verifySeal(sealed, run.outputs_seal?.files);
  }
  if (!declared.clean) throw new Error('SCORE_CLEAN_REQUIRED');
  if (!descriptor.expected_changes) throw new Error('SCORE_EXPECTED_NOT_FROZEN');
  const { sources, ...expected } = await frozen(descriptor.expected_changes, 'expected-changes-v1', id, home);
  const core = descriptor.core_metrics?.status === 'frozen'
    ? await frozen(descriptor.core_metrics, 'core-metrics-v1', id, home) : null;
  const historical = descriptor.materials.filter(m => m.role === 'historical');
  if (historical.length !== 1 || historical[0].ext !== '.docx') throw new Error('SCORE_HISTORICAL_DOCX_REQUIRED');
  const base = resolvePrivate('private://' + prefix + 'materials/' + historical[0].sha256, home);
  const materialEvidence = await materialReview(descriptor, sources, prefix, home);
  const rawDecisions = await optional(resolvePrivate('private://' + prefix + 'ignore/' + id + '.jsonl', home)) || Buffer.alloc(0);
  const decisions = rawDecisions.toString('utf8').split(/\r?\n/u).filter(Boolean).map(line => validate('ignore-v1', JSON.parse(line)));
  const review = options.review ? JSON.parse(await readFile(resolvePrivate(options.review, home))) : null;
  await mkdir(directory, { recursive: true, mode: 0o700 });
  const temp = await mkdtemp(join(directory, '.score-'));
  try {
    const stage = join(temp, 'details');
    await mkdir(stage, { mode: 0o700 });
    const outputPaths = {};
    for (const [role, path] of Object.entries(declared)) {
      if (!['clean', 'tracked', 'note'].includes(role)) throw new Error('SCORE_OUTPUT_ROLE_INVALID');
      outputPaths[role] = join(temp, role + '.docx');
      await copyFile(path, outputPaths[role]);
    }
    const outputHash = await hashFile(outputPaths.clean);
    const receipts = [];
    for (const role of new Set(['base', 'gold', outputHash])) {
      const path = resolvePrivate('private://' + prefix + 'source-evidence/' + id + '/pages-' + role + '.json', home);
      const data = await optional(path);
      if (data) {
        const receipt = JSON.parse(data);
        const digest = role === 'base' ? historical[0].sha256 : role === 'gold' ? descriptor.gold?.sha256 : outputHash;
        if (receipt.case_id === id && receipt.role === (role === outputHash ? 'output' : role) && receipt.sha256 === digest) {
          receipts.push(receipt);
        }
      }
    }
    const qualityRun = run ? Object.fromEntries(['run_id', 'arm', 'purpose', 'outputs', 'outputs_seal', 'first_pass']
      .map(key => [key, run[key]])) : null;
    const result = await scorePython({ case: descriptor, debug_id: run ? null : 'debug-' + id + '-' + label,
      run: qualityRun, base_path: base, base_sha256: historical[0].sha256, output_paths: outputPaths,
      core, expected, review, decisions, ...materialEvidence, ignore_sha256: sha256(rawDecisions), page_receipts: receipts,
      gold_path: descriptor.gold ? resolvePrivate('private://' + prefix + 'cases/' + id + '/gold/updated.docx', home) : null,
      fact_source_directories: {
        materials: dirname(base),
        disclosure: resolvePrivate('private://' + prefix + 'source-evidence/' + id + '/disclosure-sources', home),
      },
      stage, scores_ref: scoresRef });
    const card = validate('eval-scorecard-v1', result.scorecard);
    if (card.case_id !== id || !card.changes_ref.startsWith(scoresRef + '/' + result.generation + '/')) {
      throw new Error('SCORE_EVALUATION_FAILED');
    }
    await publish(stage, directory, card, result.generation);
    return { case_id: id, verdict: card.verdict, material_verdict: card.material_acceptance.verdict,
      scorecard_ref: scoresRef + '/scorecard.json' };
  } finally { await rm(temp, { recursive: true, force: true }); }
}

if (process.argv[1] && pathToFileURL(resolve(process.argv[1])).href === import.meta.url) {
  try {
    const names = ['case', 'docx', 'label', 'run', 'case-dir', 'review', 'split'];
    const { values } = parseArgs({ options: Object.fromEntries(names.map(name => [name, { type: 'string' }])) });
    process.stdout.write(JSON.stringify(await scoreCase(values)) + '\n');
  } catch (error) {
    const code = error.message.split(' ')[0];
    process.stderr.write((/^(?:EVAL|RUN|SCORE|PRIVATE|EXPECT)_[A-Z_]+$/u.test(code) ? code : 'SCORE_COMMAND_FAILED') + '\n');
    process.exitCode = 1;
  }
}
