import assert from 'node:assert/strict';
import { mkdtemp, mkdir, writeFile } from 'node:fs/promises';
import { join } from 'node:path';
import { tmpdir } from 'node:os';
import test from 'node:test';
import { checkNoPrivateData } from '../check-no-private-data.mjs';
import { hashFile, sealOutputs, verifySeal } from '../lib/hash.mjs';
import { resolvePrivate } from '../lib/paths.mjs';
import { planRuns, printPlan } from '../lib/plan.mjs';

test('budget is enforced before running any attempts', () => {
  const inputs = {arm:'bondbuddy',profile:'local',environment:'local-copilot',cases:['case-a','case-b'],repeats:2,slots:2,budgetRuns:4};
  let output;
  printPlan(inputs, {write(text) { output = JSON.parse(text); }});
  assert.equal(output.attempts, 4);
  assert.throws(() => planRuns({...inputs, budgetRuns:3}), /RUN_BUDGET_EXCEEDED/);
  assert.throws(() => planRuns({...inputs, repeats:-1}), /RUN_PLAN_INVALID/);
});

test('private references stay inside the evaluation home', async t => {
  const home = await mkdtemp(join(tmpdir(), 'bb-paths-'));
  t.after(() => import('node:fs/promises').then(fs => fs.rm(home,{recursive:true,force:true})));
  assert.equal(resolvePrivate('private://cases/case-a/gold.docx',home),join(home,'cases','case-a','gold.docx'));
  for (const ref of ['private:///x','private://x/../y','private://x/%2e%2e/y','private://x/C:','private://x\\y','http://x']) {
    assert.throws(() => resolvePrivate(ref,home), /PRIVATE_REF_INVALID/);
  }
});

test('seals detect missing, altered and extra role files', async t => {
  const dir = await mkdtemp(join(tmpdir(), 'bb-seal-'));
  t.after(() => import('node:fs/promises').then(fs => fs.rm(dir,{recursive:true,force:true})));
  const path = join(dir,'result');
  await writeFile(path,'synthetic');
  const files = {clean:path}, seal = await sealOutputs(files);
  await verifySeal(files,seal);
  await assert.rejects(verifySeal({...files,extra:path}, seal),/RUN_OUTPUT_TAMPERED/);
  await writeFile(path,'changed');
  await assert.rejects(verifySeal(files,seal),/RUN_OUTPUT_TAMPERED/);
});

test('private guard rejects a binary, an unregistered case field and a renamed private file', async t => {
  const dir = await mkdtemp(join(tmpdir(), 'bb-guard-'));
  const fs = await import('node:fs/promises');
  t.after(() => fs.rm(dir,{recursive:true, force:true}));
  const tree = join(dir,'tree'), privateDir = join(dir,'home');
  await mkdir(join(tree,'cases','update'),{recursive:true});
  await mkdir(join(privateDir,'manifests'),{recursive:true});
  await writeFile(join(tree,'example.docx'),'synthetic');
  await assert.rejects(checkNoPrivateData(tree,privateDir),/EVAL_PRIVATE_BINARY/);
  await fs.unlink(join(tree,'example.docx'));
  const caseFile = join(tree,'cases','update','x.json');
  const valid = JSON.parse(await fs.readFile(new URL('../schemas/examples/eval-case-v1.json',import.meta.url), 'utf8'));
  await writeFile(caseFile,JSON.stringify(valid));
  assert.equal(await checkNoPrivateData(tree,privateDir),1);
  await writeFile(caseFile,JSON.stringify({...valid,issuer:'Synthetic Co.'}));
  await assert.rejects(checkNoPrivateData(tree,privateDir),/EVAL_PRIVATE_CASE/);
  await fs.unlink(caseFile);
  const raw = join(tree,'renamed.txt');
  await writeFile(raw,'fake test data');
  await writeFile(join(privateDir,'manifests','x.json'),JSON.stringify({files:[{sha256:await hashFile(raw)}]}));
  await assert.rejects(checkNoPrivateData(tree,privateDir),/EVAL_PRIVATE_HASH/);
  await fs.unlink(raw);
  assert.equal(await checkNoPrivateData(tree,privateDir),0);
});
