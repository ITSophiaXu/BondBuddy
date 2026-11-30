import assert from 'node:assert/strict';
import { execFile } from 'node:child_process';
import { mkdtemp, mkdir, readFile, rm, writeFile } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { fileURLToPath } from 'node:url';
import test from 'node:test';
import { promisify } from 'node:util';
import { freezeDocument, freezeCore } from '../core/freeze_core.mjs';
import { evalPython } from '../lib/case-store.mjs';
import { hashFile } from '../lib/hash.mjs';
import { assertValid, loadSchema } from '../lib/schema.mjs';

const exec = promisify(execFile);
const root = fileURLToPath(new URL('../../../', import.meta.url));
const example = JSON.parse(await readFile(new URL('../schemas/examples/core-metrics-v1.json', import.meta.url), 'utf8'));
const descriptor = JSON.parse(await readFile(new URL('../schemas/examples/eval-case-v1.json', import.meta.url), 'utf8'));

function draft() {
  const document = structuredClone(example);
  document.status = 'draft';
  return document;
}

test('real metric dictionary validates and exposes 27 distinct local keys', async () => {
  const set = JSON.parse(await readFile(new URL('../core/metric-set-core-27-v1.json', import.meta.url), 'utf8'));
  assertValid(loadSchema('metric-set-v1'), set);
  assert.equal(new Set(set.metrics.map(k => k.key)).size, 27);
});

test('unclassified decisions fail, explicit evidence gaps remain unresolved without a person', () => {
  const doc = draft();
  const open = doc.metrics[1];
  assert.equal(freezeDocument(doc).metrics[1].verification_status, 'unresolved');
  delete open.reason;
  assert.throws(() => freezeDocument(doc), /CORE_UNCONFIRMED_ROWS/u);
  open.reason = '合成证据不全';
  delete open.verification_status;
  assert.throws(() => freezeDocument(doc), /CORE_UNCONFIRMED_ROWS/u);
});

test('a frozen ruler accepts original and versioned entity evidence from dev and holdout', () => {
  const doc = draft();
  for (const prefix of ['', 'holdout/']) {
    for (const file of ['entities.json', 'entities-v2.json', 'entities-v10.json']) {
      doc.entity_coverage = {
        status: 'verified', sha256: 'a'.repeat(64),
        ref: `private://${prefix}source-evidence/${doc.case_id}/${file}`,
      };
      assert.deepEqual(freezeDocument(doc).entity_coverage, doc.entity_coverage);
    }
  }
  for (const file of ['entities-v0.json', 'entities-v1.json', 'entities-v02.json', '../entities.json']) {
    doc.entity_coverage.ref = `private://source-evidence/${doc.case_id}/${file}`;
    assert.throws(() => freezeDocument(doc), /EVAL_SCHEMA_INVALID/u);
  }
});

test('verified applicable rows require source, expected number, position and complete raw components', () => {
  for (const field of ['source', 'expected', 'positions']) {
    const doc = draft();
    delete doc.metrics[0][field];
    assert.throws(() => freezeDocument(doc), /CORE_SOURCE_MISSING/u);
  }
  const doc = draft();
  delete doc.metrics[0].source;
  doc.metrics[0].formula = { from: 'default', expr: '总资产/总负债' };
  doc.metrics[0].components = { 'consolidated.total_assets': { locator: 'Invented!C3', value: '100' } };
  assert.throws(() => freezeDocument(doc), /CORE_SOURCE_MISSING/u);
});

test('standard draft disagreement must have a reasoned decision before asserting verified', () => {
  const doc = draft();
  const row = doc.metrics[0];
  row.gold_check = { result: 'differs' };
  assert.throws(() => freezeDocument(doc), /CORE_GOLD_DISAGREES/u);
  const unresolved = freezeDocument(doc, { [row.key]: { decision: 'unresolved', reason: '合成冲突待核' } });
  assert.equal(unresolved.metrics[0].verification_status, 'unresolved');
  const sourced = freezeDocument(doc, { [row.key]: { decision: 'source_wins', reason: '合成目标稿笔误' } });
  assert.equal(sourced.metrics[0].gold_check.decision, 'source_wins');
  assert.equal(sourced.confirmed_by, undefined);
});

test('private workbook seals deterministically, preserves the case and detects changes', async t => {
  const temporary = await mkdtemp(join(tmpdir(), 'bb-core-freeze-'));
  t.after(() => rm(temporary, { recursive: true, force: true }));
  const id = example.case_id;
  const directory = join(temporary, 'public');
  const folder = join(temporary, 'core', id);
  await Promise.all([mkdir(directory), mkdir(folder, { recursive: true })]);
  const json = draft();
  const input = join(temporary, 'invented.json');
  const casePath = join(directory, id + '.json');
  await Promise.all([writeFile(input, JSON.stringify(json)), writeFile(casePath, JSON.stringify(descriptor))]);
  const create = [
    'import json,sys',
    'from pathlib import Path',
    'from scripts.eval.core import draft_core as c',
    'c.write_draft(json.loads(Path(sys.argv[1]).read_text(encoding="utf-8")),Path(sys.argv[2]),1)',
  ].join('\n');
  await exec(evalPython(), ['-B', '-c', create, input, folder], { cwd: root, windowsHide: true });
  const options = { id, caseDir: directory, home: temporary, sheet: join(folder, 'core-review-v1.xlsx') };
  const [first, second] = await Promise.all([freezeCore(options), freezeCore(options)]);
  assert.deepEqual(first, second);
  const output = join(folder, 'core-metrics-v1.json');
  assert.equal(await hashFile(output), first.sha256);
  assert.equal((await readFile(join(folder, 'core-metrics-v1.sha256'), 'utf8')).trim(), first.sha256);
  const registered = JSON.parse(await readFile(casePath, 'utf8'));
  assert.deepEqual(registered.core_metrics, first);
  assert.deepEqual(registered.materials, descriptor.materials);
  assert.equal(registered.core_metrics.confirmed_by, undefined);
  const edit = [
    'import sys',
    'from openpyxl import load_workbook',
    'b=load_workbook(sys.argv[1])',
    'b["指标"]["G2"]="123400000"',
    'b.save(sys.argv[1])',
    'b.close()',
  ].join('\n');
  await exec(evalPython(), ['-B', '-c', edit, options.sheet], { cwd: root, windowsHide: true });
  await assert.rejects(() => freezeCore(options), /CORE_SHEET_MISMATCH/u);
  assert.equal(await hashFile(output), first.sha256);
});
