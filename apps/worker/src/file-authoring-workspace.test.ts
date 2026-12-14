import test from 'node:test';
import assert from 'node:assert/strict';
import {mkdir,mkdtemp,readFile,readdir,rm,stat,utimes,writeFile} from 'node:fs/promises';
import {tmpdir} from 'node:os';
import {join} from 'node:path';
import {execFile} from 'node:child_process';
import {promisify} from 'node:util';
import {FileAuthoringWorkspace} from './file-authoring-workspace.js';
import {filePermissionArgs} from './codex-file-permissions.js';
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

test('admission removes an abandoned root but a changed original cannot be lent to a retry',{skip:process.platform!=='linux'},async()=>{
  const {ctx,workspace}=lease();
  const base=await mkdtemp(join(tmpdir(),'bb-workspace-'));
  const orphan=join(base,'runs/run-old123');
  try{
    await mkdir(orphan,{mode:0o700,recursive:true});
    const marker=join(orphan,'.owner.lock');
    await writeFile(marker,JSON.stringify({name:'run-old123',reserve:1024}),{mode:0o600});
    await utimes(marker,0,0);
    const prepare=async(shared:string)=>{
      await writeFile(join(shared,'materials/m0.txt'),'synthetic');
      return {lockedInput:Buffer.from('{}'),hashes:new Map([['materials/m0.txt','synthetic']])};
    };
    const task=await workspace.open(ctx,base,'test',1024,prepare);
    await task.release();
    await assert.rejects(stat(orphan),{code:'ENOENT'});
    await writeFile(join(task.shared,'materials/m0.txt'),'changed');
    await assert.rejects(workspace.open(ctx,base,'test',1024,prepare),/INPUT_REVISION_CONFLICT/);
  }finally{await workspace.close();await rm(base,{recursive:true,force:true});}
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

const sandbox=process.env.BONDBUDDY_TEST_CODEX_SANDBOX;
test('real Linux sandbox reads one inode concurrently but cannot open host or peer files',
  {skip:process.platform!=='linux'||!sandbox},async()=>{
  const base=await mkdtemp(join(tmpdir(),'bb-workspace-'));
  const {ctx,workspace}=lease();
  const prepare=async(shared:string,host:string)=>{
    await writeFile(join(shared,'materials/m0.txt'),'synthetic');
    await writeFile(join(host,'financial-plan.json'),'host');
    return {lockedInput:Buffer.from('{}'),hashes:new Map<string,string>()};
  };
  const [a,b]=await Promise.all(['first','second'].map(task=>workspace.open(ctx,base,task,1024,prepare)));
  try{
    const source=join(a.shared,'materials/m0.txt');
    for(const {cwd} of [a,b]){
      for(const dir of ['scratch','output'])await mkdir(join(cwd,dir));
      await writeFile(join(cwd,'input.json'),'{}');
      await writeFile(join(cwd,'output/same.txt'),'initial');
    }
    const code=`import hashlib,sys,time
from pathlib import Path
source,peer,host=map(Path,sys.argv[1:4])
with source.open('rb') as original:
 start=time.monotonic_ns()
 for path in [peer,host]:
  for mode in ['rb','r+b']:
   try: path.open(mode)
   except OSError: pass
   else: raise AssertionError(path)
 for path in [source,Path('input.json'),Path('not-writable')]:
  try: path.open('ab')
  except OSError: pass
  else: raise AssertionError(path)
 Path('output/same.txt').write_text(sys.argv[4])
 Path('scratch/local').write_text('local')
 time.sleep(0.5)
 print(source.stat().st_ino,hashlib.sha256(original.read()).hexdigest(),start,time.monotonic_ns())`;
    const run=async(task:typeof a,peer:typeof b,label:string)=>{
      const result=await promisify(execFile)(sandbox!,[...filePermissionArgs(task.cwd,task.shared),'sandbox','--','/usr/bin/python3','-B',
        '-c',code,source,join(peer.cwd,'output/same.txt'),join(task.shared,'../host/financial-plan.json'),label],
        {cwd:task.cwd,env:{PATH:'/usr/bin:/bin',HOME:base,CODEX_HOME:base},timeout:30000});
      return result.stdout.trim().split(' ');
    };
    const [one,two]=await Promise.all([run(a,b,'first'),run(b,a,'second')]);
    assert.deepEqual(one.slice(0,2),two.slice(0,2));
    assert.equal(one[0],String((await stat(source)).ino));
    assert.ok(BigInt(one[2])<BigInt(two[3])&&BigInt(two[2])<BigInt(one[3]));
    assert.equal(await readFile(join(a.cwd,'output/same.txt'),'utf8'),'first');
    await a.release();
    assert.equal(await readFile(join(b.cwd,'output/same.txt'),'utf8'),'second');
    assert.equal(await readFile(source,'utf8'),'synthetic');
  }finally{await Promise.all([a.release(),b.release()]);await workspace.close();await rm(base,{recursive:true,force:true});}
});
