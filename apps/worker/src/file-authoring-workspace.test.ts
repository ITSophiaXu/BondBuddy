import test from 'node:test';
import assert from 'node:assert/strict';
import {mkdtemp,readFile,readdir,rm,stat,utimes,writeFile} from 'node:fs/promises';
import {tmpdir} from 'node:os';
import {join} from 'node:path';
import {FileAuthoringWorkspace} from './file-authoring-workspace.js';
import type {StageContext} from './run-pipeline.js';

function lease(){
  const controller=new AbortController();
  const ctx={run:{id:'run',owner_user_id:'owner',project_id:'project',input_revision:1,input_hash:'a'.repeat(64)},
    lease:{owner:'owner',runId:'run',jobId:'job',token:'lease'},signal:controller.signal} as StageContext;
  return {ctx,controller,workspace:new FileAuthoringWorkspace(ctx)};
}

test('single-flight inputs, independent live attempts, stale sweep and draining close',{skip:process.platform!=='linux'},async()=>{
  const base=await mkdtemp(join(tmpdir(),'bb-workspace-'));
  const {ctx,workspace}=lease();
  const other=lease();
  let builds=0;
  const prepare=async(shared:string)=>{
    builds++;
    await writeFile(join(shared,'materials/m0.txt'),'synthetic',{flag:'wx'});
    return {lockedInput:Buffer.from('{}'),hashes:new Map<string,string>()};
  };
  try{
    const [a,b]=await Promise.all(['first','second'].map(task=>workspace.open(ctx,base,task,1024,prepare)));
    const original=join(a.shared,'materials/m0.txt'),before=await stat(original);
    assert.equal(builds,1);
    assert.notEqual(a.cwd,b.cwd);
    assert.equal(a.shared,b.shared);
    await utimes(join(a.shared,'../.owner.lock'),0,0);
    await assert.rejects(other.workspace.open(other.ctx,base,'other',Number.MAX_SAFE_INTEGER,prepare),/CAPACITY/);
    await a.release();
    const retry=await workspace.open(ctx,base,'first',1024,prepare);
    assert.notEqual(retry.cwd,a.cwd);
    assert.equal(builds,1);
    await retry.release();
    ctx.lease.token='replaced';
    await assert.rejects(workspace.open(ctx,base,'stale',1024,prepare),/CONFLICT/);
    const closing=workspace.close();
    assert.equal(await readFile(join(b.shared,'materials/m0.txt'),'utf8'),'synthetic');
    assert.equal((await stat(original)).ino,before.ino);
    await b.release();
    await closing;
    assert.deepEqual(await readdir(join(base,'runs')),['.admission.lock']);
  }finally{await other.workspace.close();await rm(base,{recursive:true,force:true});}
});

test('failed or cancelled preparation never publishes a partial attempt',{skip:process.platform!=='linux'},async()=>{
  for(const cancel of [false,true]){
    const {ctx,controller,workspace}=lease();
    const base=await mkdtemp(join(tmpdir(),'bb-workspace-'));
    let builds=0;
    try{
      const prepare=async(shared:string)=>{
        builds++;
        await writeFile(join(shared,'materials/incomplete'),'partial');
        if(!cancel)throw Error('DATA_UNAVAILABLE');
        controller.abort();
        return {lockedInput:Buffer.from('{}'),hashes:new Map<string,string>()};
      };
      await Promise.all(['a','b'].map(task=>assert.rejects(workspace.open(ctx,base,task,1024,prepare),cancel?/abort/i:/DATA_UNAVAILABLE/)));
      assert.equal(builds,1);
      await workspace.close();
      assert.deepEqual(await readdir(join(base,'runs')),['.admission.lock']);
    }finally{await rm(base,{recursive:true,force:true});}
  }
});
