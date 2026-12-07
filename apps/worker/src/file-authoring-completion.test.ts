import assert from 'node:assert/strict';
import test from 'node:test';
import { mkdtemp, mkdir, writeFile, rm, symlink } from 'node:fs/promises';
import { join } from 'node:path';
import { tmpdir } from 'node:os';
import { completionFeedback } from './file-authoring-completion.js';
import { buildCodexArgs, loadCodexAdapterConfig } from './codex-adapter.js';
import { spawnSync } from 'node:child_process';
import { fileURLToPath } from 'node:url';

test('phase one direct Stop accepts tracked and delivery and reports either missing file', async () => {
  const root = await mkdtemp(join(tmpdir(), 'bb-direct-stop-'));
  const hook = fileURLToPath(new URL('./file-authoring-completion.js', import.meta.url));
  const feedback = () => {
    const result = spawnSync(process.execPath, [hook, '--mode=direct'], {cwd:root, input:'{}', encoding:'utf8'});
    assert.equal(result.status, 0, result.stderr);
    return JSON.parse(result.stdout);
  };
  try {
    await mkdir(join(root, 'output'));
    await writeFile(join(root, 'input.json'), JSON.stringify({version:'codex-file-input-v1'}));
    for (const name of ['tracked.docx','delivery.md']) await writeFile(join(root,'output',name),'present');
    assert.deepEqual(feedback(), {});
    for (const name of ['tracked.docx','delivery.md']) {
      await rm(join(root,'output',name));
      const {decision,reason} = feedback();
      assert.equal(decision, 'block');
      assert.ok(reason.includes(name));
      assert.ok(!reason.includes('clean.docx'));
      await writeFile(join(root,'output',name),'present');
    }
  } finally { await rm(root,{recursive:true,force:true}); }
});

test('only opted-in prospectus authoring enables the fixed trusted hook', () => {
  const c=loadCodexAdapterConfig({}),o={cwd:'/tmp/job',schemaFile:null,ephemeral:true,resumeThreadId:null};
  for(const args of [buildCodexArgs(c,o),buildCodexArgs(c,{...o,fileAuthoring:true})]){
    assert.ok(args.join(' ').includes('--disable hooks'));assert.equal(args.some(a=>a.startsWith('hooks=')),false);
  }
  const args=buildCodexArgs(c,{...o,fileAuthoring:true,fileCompletion:true}).join(' ');
  assert.match(args,/--enable hooks/);assert.doesNotMatch(args,/--disable hooks|bypass|dangerously/);
  assert.match(args,/trusted_hash=/);assert.match(args,/network=\{enabled=false\}/);
});

test('missing operations continues once without fabricating a journal or accepting arbitrary Word', async () => {
  const root=await mkdtemp(join(tmpdir(),'bb-completion-'));
  try{
    await mkdir(join(root,'output'));
    await writeFile(join(root,'input.json'),JSON.stringify({version:'codex-file-input-v1',format_tools:{version:'controlled-docx-v1'}}));
    await writeFile(join(root,'output/tracked.docx'),'arbitrary');await writeFile(join(root,'output/clean.docx'),'arbitrary');
    assert.equal((await completionFeedback(root,false)).decision,'block');
    assert.deepEqual(await completionFeedback(root,true),{});
    await writeFile(join(root,'output/operations.json'),'');
    assert.equal((await completionFeedback(root,false)).decision,'block');
    await writeFile(join(root,'output/operations.json'),'availability only; replay validates data later');
    assert.deepEqual(await completionFeedback(root,false),{});
    await rm(join(root,'output/operations.json'));
    await symlink(join(root,'input.json'),join(root,'output/operations.json'));
    assert.equal((await completionFeedback(root,false)).decision,'block');
  }finally{await rm(root,{recursive:true,force:true});}
});

test('direct-file route requires both files and unrelated input contracts are unaffected',async()=>{
  const root=await mkdtemp(join(tmpdir(),'bb-completion-pair-'));
  try{
    await mkdir(join(root,'output'));await writeFile(join(root,'input.json'),JSON.stringify({version:'codex-file-input-v1'}));
    await writeFile(join(root,'output/tracked.docx'),'tracked');
    assert.match(String((await completionFeedback(root,false)).reason),/clean.docx/);
    await writeFile(join(root,'output/clean.docx'),'clean');assert.deepEqual(await completionFeedback(root,false),{});
    await rm(join(root,'output/clean.docx'));await writeFile(join(root,'input.json'),JSON.stringify({version:'other-tool-v1'}));
    assert.deepEqual(await completionFeedback(root,false),{});
  }finally{await rm(root,{recursive:true,force:true});}
});

test('revision-only completion never requests a clean manuscript; legacy pairs still do',async()=>{
  const root=await mkdtemp(join(tmpdir(),'bb-single-completion-'));
  try{
    await mkdir(join(root,'output'));
    await writeFile(join(root,'input.json'),JSON.stringify({version:'codex-file-input-v1',delivery_policy:'generated_revision_v1'}));
    const missing=await completionFeedback(root,false);
    assert.match(String(missing.reason),/tracked.docx/);assert.doesNotMatch(String(missing.reason),/tracked.docx 和 output\/clean/);
    await writeFile(join(root,'output/tracked.docx'),'available; semantic validation remains on host');
    assert.deepEqual(await completionFeedback(root,false),{});
  }finally{await rm(root,{recursive:true,force:true});}
});
