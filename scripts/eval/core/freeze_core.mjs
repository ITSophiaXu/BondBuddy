import { execFile } from 'node:child_process';
import { randomUUID } from 'node:crypto';
import { link, mkdir, readFile, realpath, rm, writeFile } from 'node:fs/promises';
import { dirname, join, resolve } from 'node:path';
import { fileURLToPath, pathToFileURL } from 'node:url';
import { parseArgs, promisify } from 'node:util';
import { caseDirectory, evalPython, updateCaseField, withCaseLock } from '../lib/case-store.mjs';
import { sha256 } from '../lib/hash.mjs';
import { evalHome, resolvePrivate, safeId } from '../lib/paths.mjs';
import { assertValid, loadSchema } from '../lib/schema.mjs';

const run = promisify(execFile);
const here = dirname(fileURLToPath(import.meta.url));
const catalog = JSON.parse(await readFile(join(here, 'metric-set-core-27-v1.json'), 'utf8'));
const keys = catalog.metrics.map(row => row.key);
const fail = code => { throw new Error(code); };
const nonempty = text => typeof text === 'string' && text.trim().length > 0;
const sourceComplete = source => Boolean(source && /^[a-f0-9]{64}$/u.test(source.material_sha256) &&
  nonempty(source.locator) && nonempty(source.value) && nonempty(source.unit));

function sortedObject(value) {
  if (Array.isArray(value)) return value.map(sortedObject);
  if (!value || typeof value !== 'object') return value;
  return Object.fromEntries(Object.keys(value).sort().map(key => [key, sortedObject(value[key])]));
}

function applyDecision(row, action) {
  if (!action) return;
  if (!nonempty(action.reason)) fail('CORE_UNCONFIRMED_ROWS');
  const reason = action.reason.trim();
  if (action.decision === 'unresolved') {
    row.verification_status = 'unresolved';
    row.reason = reason;
  } else if (['not_derivable', 'source_wins'].includes(action.decision)) {
    if (action.decision === 'not_derivable') {
      row.applicability = 'not_derivable';
      row.expected_behavior = 'pending_marker';
      delete row.expected;
    } else {
      row.applicability = 'applicable';
    }
    row.verification_status = 'verified';
    row.reason = reason;
    row.gold_check = { ...row.gold_check, decision: action.decision, reason };
  } else fail('CORE_REVIEW_DECISION_INVALID');
}

export function freezeDocument(draft, decisions = {}) {
  const frozen = structuredClone(draft);
  if (frozen.status !== 'draft' || frozen.verification_mode !== 'automated' || !Array.isArray(frozen.metrics)) {
    fail('CORE_UNCONFIRMED_ROWS');
  }
  const byKey = new Map(frozen.metrics.map(row => [row.key, row]));
  if (frozen.metrics.length !== keys.length || keys.some(k => !byKey.has(k)) ||
      Object.keys(decisions).some(k => !byKey.has(k))) fail('CORE_METRIC_SET_INVALID');
  frozen.metrics = keys.map(key => byKey.get(key));
  const positionIds = new Set();
  for (const row of frozen.metrics) {
    applyDecision(row, decisions[row.key]);
    if (!Array.isArray(row.positions)) fail('CORE_SOURCE_MISSING');
    for (const position of row.positions) {
      if (!nonempty(position.pos_id) || positionIds.has(position.pos_id)) fail('CORE_POSITION_INVALID');
      positionIds.add(position.pos_id);
    }
    const status = row.verification_status;
    if (status === 'unresolved') {
      if (!nonempty(row.reason)) fail('CORE_UNCONFIRMED_ROWS');
      continue;
    }
    if (status === 'not_applicable' && row.applicability === 'not_applicable') {
      if (!nonempty(row.reason) || row.positions.length) fail('CORE_UNCONFIRMED_ROWS');
      continue;
    }
    if (status !== 'verified' || !['applicable', 'not_derivable'].includes(row.applicability)) {
      fail('CORE_UNCONFIRMED_ROWS');
    }
    if (row.applicability === 'applicable') {
      const components = Object.values(row.components || {});
      const formula = nonempty(row.formula?.expr) && components.length > 0 && components.every(sourceComplete);
      if ((!sourceComplete(row.source) && !formula) || !row.expected || !row.positions.length) fail('CORE_SOURCE_MISSING');
    } else if (!nonempty(row.reason) || !row.expected_behavior || !row.positions.length) fail('CORE_SOURCE_MISSING');
    if (row.gold_check?.result === 'differs' && (!['source_wins', 'not_derivable'].includes(row.gold_check.decision) ||
        !nonempty(row.gold_check.reason))) fail('CORE_GOLD_DISAGREES');
    if (['unlocated', 'unresolved'].includes(row.gold_check?.result)) fail('CORE_UNCONFIRMED_ROWS');
  }
  frozen.status = 'frozen';
  return assertValid(loadSchema('core-metrics-v1'), frozen);
}

async function writeOnce(path, bytes) {
  const temporary = join(dirname(path), '.tmp-' + randomUUID());
  try {
    await writeFile(temporary, bytes, { flag: 'wx', mode: 0o600 });
    try { await link(temporary, path); }
    catch (error) {
      if (error.code !== 'EEXIST') throw error;
      if (!(await readFile(path)).equals(Buffer.from(bytes))) fail('CORE_REVISION_CONFLICT');
    }
  } finally { await rm(temporary, { force: true }); }
}

export async function freezeCore({ id, sheet, caseDir, home, changeNote }) {
  safeId(id);
  home = evalHome(home);
  const directory = caseDirectory(caseDir);
  if (!sheet) fail('CORE_SHEET_MISMATCH');
  const sheetPath = await realpath(resolve(sheet));
  const filename = /(?:^|[/\\])core-review-v([1-9]\d*)\.xlsx$/u.exec(sheetPath);
  if (!filename) fail('CORE_SHEET_MISMATCH');
  const revision = Number(filename[1]);
  // A separate lock serializes versions of the ruler; updateCaseField holds the common case lock.
  const lockRegistry = resolvePrivate('private://locks/core-freeze', home);
  return withCaseLock(lockRegistry, id, async () => {
    const descriptor = JSON.parse(await readFile(join(directory, id + '.json'), 'utf8'));
    if (descriptor.case_id !== id) fail('EVAL_CASE_ID_MISMATCH');
    const prefix = descriptor.split === 'holdout' ? 'holdout/' : '';
    const base = 'private://' + prefix + 'core/' + id + '/';
    const wantedSheet = resolvePrivate(base + 'core-review-v' + revision + '.xlsx', home);
    if (await realpath(wantedSheet) !== sheetPath) fail('CORE_SHEET_MISMATCH');
    const ref = base + 'core-metrics-v' + revision + '.json';
    const output = resolvePrivate(ref, home);
    const previous = descriptor.core_metrics;
    const oldVersion = Number(previous?.ref?.match(/core-metrics-v(\d+)\.json$/u)?.[1] || 0);
    if (oldVersion > revision) fail('CORE_REVISION_CONFLICT');
    if (oldVersion && revision > oldVersion && !nonempty(changeNote)) fail('CORE_CHANGE_NOTE_REQUIRED');
    const draftPath = resolvePrivate(base + 'core-draft-v' + revision + '.json', home);
    const draftBytes = await readFile(draftPath);
    let response;
    try {
      response = await run(evalPython(), ['-B', join(here, 'draft_core.py'), '--case', id, '--version', String(revision),
        '--verify-sheet', sheetPath], { windowsHide: true, encoding: 'utf8', maxBuffer: 8 * 1024 * 1024 });
    } catch (error) {
      const code = error.stderr?.trim();
      fail(/^CORE_[A-Z_]+$/u.test(code) ? code : 'CORE_SHEET_MISMATCH');
    }
    if (!(await readFile(draftPath)).equals(draftBytes)) fail('CORE_SHEET_MISMATCH');
    const frozen = freezeDocument(JSON.parse(draftBytes), JSON.parse(response.stdout));
    if (frozen.case_id !== id) fail('CORE_SHEET_MISMATCH');
    const materialHashes = new Set(descriptor.materials.filter(m =>
      ['financial', 'interimFinancial', 'notes', 'audit'].includes(m.role)).map(m => m.sha256));
    for (const row of frozen.metrics) {
      if (row.verification_status !== 'verified' || row.applicability !== 'applicable') continue;
      const evidence = [row.source, ...Object.values(row.components || {})].filter(Boolean);
      if (evidence.some(source => !materialHashes.has(source.material_sha256))) fail('CORE_SOURCE_MISSING');
      if (descriptor.gold && row.gold_check?.result === 'unavailable') fail('CORE_UNCONFIRMED_ROWS');
    }
    const bytes = JSON.stringify(sortedObject(frozen), null, 2) + '\n';
    const digest = sha256(bytes);
    await mkdir(dirname(output), { recursive: true, mode: 0o700 });
    if (previous?.ref === ref && previous.sha256 !== digest) fail('CORE_REVISION_CONFLICT');
    await writeOnce(output, bytes);
    await writeOnce(output.replace(/\.json$/u, '.sha256'), digest + '\n');
    if (nonempty(changeNote)) await writeOnce(output.replace(/\.json$/u, '.change.txt'), changeNote.trim() + '\n');
    const field = { ref, sha256: digest, metric_set: frozen.metric_set, status: 'frozen', verification_mode: 'automated',
      frozen_at: previous?.ref === ref ? previous.frozen_at : new Date().toISOString() };
    await updateCaseField(directory, id, 'core_metrics', field, home);
    return field;
  }, home);
}

if (process.argv[1] && pathToFileURL(resolve(process.argv[1])).href === import.meta.url) {
  try {
    const { values } = parseArgs({ options: {
      case: { type: 'string' }, sheet: { type: 'string' }, home: { type: 'string' },
      'case-dir': { type: 'string' }, 'change-note': { type: 'string' },
    } });
    const field = await freezeCore({ id: values.case, sheet: values.sheet, home: values.home,
      caseDir: values['case-dir'], changeNote: values['change-note'] });
    process.stdout.write(JSON.stringify({ case_id: values.case, sha256: field.sha256 }) + '\n');
  } catch (error) {
    process.stderr.write((/^(?:EVAL|PRIVATE|CORE)_[A-Z_]+$/u.test(error.message) ? error.message : 'CORE_FREEZE_FAILED') + '\n');
    process.exitCode = 1;
  }
}
