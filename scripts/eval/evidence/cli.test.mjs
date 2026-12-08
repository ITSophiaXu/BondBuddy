import assert from 'node:assert/strict';
import { execFileSync } from 'node:child_process';
import { mkdtemp, readFile, rm } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import test from 'node:test';
import { fileURLToPath } from 'node:url';
import { registerCase } from '../intake.mjs';
import { evalPython } from '../lib/case-store.mjs';
import { hashFile } from '../lib/hash.mjs';

const root = fileURLToPath(new URL('../../../', import.meta.url));

test('registered evidence CLI publishes a reproducible ledger with the frozen numeric denominator', async t => {
  const temp = await mkdtemp(join(tmpdir(), 'evidence-fixture-'));
  t.after(() => rm(temp, {recursive: true, force: true}));
  const home = join(temp, 'private'), registry = join(temp, 'index'), fixture = join(temp, 'fixture');
  const id = 'synthetic-evidence';
  const env = {...process.env, BB_EVAL_HOME:home, BB_EVAL_CASES_DIR:registry, PYTHONUTF8:'1'};
  const run = (bin, args) => execFileSync(bin, args, {cwd:root, env, encoding:'utf8', windowsHide:true});
  const python = evalPython();
  run(python, ['-B','scripts/eval/fixtures/synthetic/make_fixture.py','--out',fixture]);
  await registerCase({id, caseDir:registry, home,
    materials:[{role:'historical',path:join(fixture,'historical.docx')},{role:'financial',path:join(fixture,'financial.xlsx')}],
    gold:join(fixture,'gold.docx'), market:'sse', offering:'private', targetCutoff:'2026-06-30', sourceCutoff:'2025-12-31',
    pendingPolicy:'other', requirements:join(fixture,'requirements.txt'), authorization:join(fixture,'authorization.md'),
    providedBy:'synthetic-operator'});
  run(python, ['-B','scripts/eval/expect/build_expected.py','--case',id,'--freeze']);
  const descriptor = JSON.parse(await readFile(join(registry, id+'.json')));
  const ruler = JSON.parse(await readFile(join(home,descriptor.expected_changes.ref.slice('private://'.length))));
  const required = ruler.items.filter(i=>i.dimension==='number' && ['change','insert','delete'].includes(i.expect));
  const command = ['scripts/eval/evidence.mjs','--case',id];
  const receipt = JSON.parse(run(process.execPath,command));
  assert.deepEqual(JSON.parse(run(process.execPath,command)),receipt);
  const ledger = join(home,'evidence',id+'.jsonl');
  const rows = (await readFile(ledger,'utf8')).trim().split('\n').map(line=>JSON.parse(line));
  assert.deepEqual(rows.map(r=>r.item_id),required.map(r=>r.id));
  assert.equal(receipt.ledger_sha256,await hashFile(ledger));
  assert.ok(rows.every(r=>r.recommended_status && r.evidence));
});
