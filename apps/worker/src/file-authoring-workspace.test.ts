import test from 'node:test';
import assert from 'node:assert/strict';
import {mkdir,mkdtemp,readFile,readdir,rm,stat,utimes,writeFile} from 'node:fs/promises';
import {tmpdir} from 'node:os';
import {join,resolve} from 'node:path';
import {execFile} from 'node:child_process';
import {promisify} from 'node:util';
import {FileAuthoringWorkspace,SHARED_DIRECTORIES,workspaceLimits,type OpenAttemptOptions,type WorkspaceLimits} from './file-authoring-workspace.js';
import {filePermissionArgs} from './codex-file-permissions.js';
import type {StageContext} from './run-pipeline.js';

const limits:WorkspaceLimits={maxRuns:64,minimumFreeBytes:1024*1024,headroomBytes:1024,staleMs:30*60*1000};

function lease(overrides:Partial<WorkspaceLimits>={}){
  const controller=new AbortController();
  const ctx={run:{id:'run',owner_user_id:'owner',project_id:'project',input_revision:1,input_hash:'a'.repeat(64)},
    lease:{owner:'owner',runId:'run',jobId:'job',token:'lease'},signal:controller.signal} as StageContext;
  const workspace=new FileAuthoringWorkspace(ctx,{...limits,...overrides});
  const open=(base:string,task:string,prepare:OpenAttemptOptions['prepare'],materialBytes:(number|undefined)[]=[])=>
    workspace.open(ctx,{base,task,materialBytes,prepare});
  return {ctx,controller,workspace,open};
}

test('capacity limits default to 64 runs and 384 MiB, and reject invalid overrides',()=>{
  assert.deepEqual(workspaceLimits({}),{maxRuns:64,minimumFreeBytes:384*1024*1024,headroomBytes:384*1024*1024,staleMs:30*60*1000});
  const custom=workspaceLimits({BB_AUTHORING_WORKSPACE_MAX_RUNS:'8',BB_AUTHORING_WORKSPACE_MIN_FREE_MB:'1024',BB_AUTHORING_WORKSPACE_HEADROOM_MB:'16'});
  assert.deepEqual([custom.maxRuns,custom.minimumFreeBytes,custom.headroomBytes],[8,1024*1024*1024,16*1024*1024]);
  for(const value of ['0','-1','1.5','many'])
    assert.throws(()=>workspaceLimits({BB_AUTHORING_WORKSPACE_MAX_RUNS:value}),/AUTHORING_WORKSPACE_CONFIG_INVALID/);
});

test('the sandbox may read only the shared/ of the run that owns the attempt',()=>{
  const run=resolve('/work/runs/run-abc123');
  const cwd=join(run,'tasks/file-authoring-v1/attempt-xyz789');
  const grant=filePermissionArgs(cwd,join(run,'shared')).join(' ');
  assert.ok(grant.includes(`${JSON.stringify(join(run,'shared'))}="read"`));
  assert.ok(!grant.includes(JSON.stringify(join(run,'host'))));
  for(const other of [join(run,'host'),run,resolve('/work/runs/run-other1/shared')])
    assert.throws(()=>filePermissionArgs(cwd,other),/AUTHORING_WORKSPACE_UNSAFE/);
});

test('single-flight inputs, linked attempts, stale sweep and draining close',{skip:process.platform!=='linux'},async()=>{
  const base=await mkdtemp(join(tmpdir(),'bb-workspace-'));
  const {ctx,workspace,open}=lease();
  const other=lease();
  let builds=0;
  const prepare=async(shared:string)=>{
    builds++;
    await writeFile(join(shared,'materials/m0.txt'),'synthetic',{flag:'wx'});
    return {lockedInput:Buffer.from('{}'),hashes:new Map<string,string>()};
  };
  try{
    const [a,b]=await Promise.all(['first','second'].map(task=>open(base,task,prepare)));
    const original=join(a.shared,'materials/m0.txt'),before=await stat(original);
    assert.equal(builds,1);
    assert.notEqual(a.cwd,b.cwd);
    assert.equal(a.shared,b.shared);
    assert.deepEqual(await readdir(a.cwd),[]);
    await a.link();
    assert.deepEqual((await readdir(a.cwd)).sort(),[...SHARED_DIRECTORIES].sort());
    assert.equal(await readFile(join(a.cwd,'materials/m0.txt'),'utf8'),'synthetic');
    await utimes(join(a.shared,'../.owner.lock'),0,0);
    await assert.rejects(other.open(base,'other',prepare,[Number.MAX_SAFE_INTEGER]),/CAPACITY/);
    await a.release();
    await assert.rejects(stat(a.cwd),{code:'ENOENT'});
    assert.equal((await stat(original)).ino,before.ino);
    const retry=await open(base,'first',prepare);
    assert.notEqual(retry.cwd,a.cwd);
    assert.equal(builds,1);
    await retry.release();
    ctx.lease.token='replaced';
    await assert.rejects(workspace.open(ctx,{base,task:'stale',materialBytes:[],prepare}),/CONFLICT/);
    const closing=workspace.close();
    assert.equal(await readFile(join(b.shared,'materials/m0.txt'),'utf8'),'synthetic');
    await b.release();
    await closing;
    assert.deepEqual(await readdir(join(base,'runs')),['.admission.lock']);
  }finally{await other.workspace.close();await rm(base,{recursive:true,force:true});}
});

test('shared/ holds only the declared directories; host files go to host/',{skip:process.platform!=='linux'},async()=>{
  for(const extra of ['input.json','tools']){
    const base=await mkdtemp(join(tmpdir(),'bb-workspace-'));
    const {workspace,open}=lease();
    try{
      await assert.rejects(open(base,'test',async(shared,host)=>{
        await writeFile(join(host,'input.json'),'{}');
        if(extra==='tools')await mkdir(join(shared,extra));
        else await writeFile(join(shared,extra),'{}');
        return {lockedInput:Buffer.from('{}'),hashes:new Map<string,string>()};
      }),/AUTHORING_WORKSPACE_UNSAFE/);
    }finally{await workspace.close();await rm(base,{recursive:true,force:true});}
  }
  const base=await mkdtemp(join(tmpdir(),'bb-workspace-'));
  const {workspace,open}=lease();
  try{
    const attempt=await open(base,'test',async(_shared,host)=>{
      await writeFile(join(host,'input.json'),'{}');
      return {lockedInput:Buffer.from('{}'),hashes:new Map<string,string>()};
    });
    assert.deepEqual((await readdir(attempt.shared)).sort(),[...SHARED_DIRECTORIES].sort());
    assert.equal(await readFile(join(attempt.shared,'../host/input.json'),'utf8'),'{}');
    await attempt.release();
  }finally{await workspace.close();await rm(base,{recursive:true,force:true});}
});

test('admission honours the configured run limit',{skip:process.platform!=='linux'},async()=>{
  const base=await mkdtemp(join(tmpdir(),'bb-workspace-'));
  const first=lease({maxRuns:1}),second=lease({maxRuns:1});
  const prepare=async()=>({lockedInput:Buffer.from('{}'),hashes:new Map<string,string>()});
  try{
    const attempt=await first.open(base,'test',prepare);
    await assert.rejects(second.open(base,'test',prepare),/AUTHORING_WORKSPACE_CAPACITY/);
    await attempt.release();
  }finally{await first.workspace.close();await second.workspace.close();await rm(base,{recursive:true,force:true});}
});

test('admission removes an abandoned root but a changed original cannot be lent to a retry',{skip:process.platform!=='linux'},async()=>{
  const {workspace,open}=lease();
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
    const task=await open(base,'test',prepare);
    await task.release();
    await assert.rejects(stat(orphan),{code:'ENOENT'});
    await writeFile(join(task.shared,'materials/m0.txt'),'changed');
    await assert.rejects(open(base,'test',prepare),/INPUT_REVISION_CONFLICT/);
  }finally{await workspace.close();await rm(base,{recursive:true,force:true});}
});

test('failed or cancelled preparation never publishes a partial attempt',{skip:process.platform!=='linux'},async()=>{
  for(const cancel of [false,true]){
    const {controller,workspace,open}=lease();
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
      await Promise.all(['a','b'].map(task=>assert.rejects(open(base,task,prepare),cancel?/abort/i:/DATA_UNAVAILABLE/)));
      assert.equal(builds,1);
      await workspace.close();
      assert.deepEqual(await readdir(join(base,'runs')),['.admission.lock']);
    }finally{await rm(base,{recursive:true,force:true});}
  }
});

const sandbox=process.env.BONDBUDDY_TEST_CODEX_SANDBOX;
test('real Linux sandbox reads one inode through the links but cannot open host or peer files',
  {skip:process.platform!=='linux'||!sandbox},async()=>{
  const base=await mkdtemp(join(tmpdir(),'bb-workspace-'));
  const {workspace,open}=lease();
  const prepare=async(shared:string,host:string)=>{
    await writeFile(join(shared,'materials/m0.txt'),'synthetic');
    await writeFile(join(host,'financial-plan.json'),'host');
    return {lockedInput:Buffer.from('{}'),hashes:new Map<string,string>()};
  };
  const [a,b]=await Promise.all(['first','second'].map(task=>open(base,task,prepare)));
  try{
    const source=join(a.shared,'materials/m0.txt');
    for(const attempt of [a,b]){
      await attempt.link();
      for(const dir of ['scratch','output'])await mkdir(join(attempt.cwd,dir));
      await writeFile(join(attempt.cwd,'input.json'),'{}');
      await writeFile(join(attempt.cwd,'output/same.txt'),'initial');
    }
    const code=`import hashlib,sys,time
from pathlib import Path
peer,host=map(Path,sys.argv[1:3])
source=Path('materials/m0.txt')
with source.open('rb') as original:
 start=time.monotonic_ns()
 for path in [peer,host]:
  for mode in ['rb','r+b']:
   try: path.open(mode)
   except OSError: pass
   else: raise AssertionError(path)
 for path in [source,Path('materials/new'),Path('input.json'),Path('not-writable')]:
  try: path.open('ab')
  except OSError: pass
  else: raise AssertionError(path)
 Path('output/same.txt').write_text(sys.argv[3])
 Path('scratch/local').write_text('local')
 time.sleep(0.5)
 print(source.stat().st_ino,hashlib.sha256(original.read()).hexdigest(),start,time.monotonic_ns())`;
    const run=async(task:typeof a,peer:typeof b,label:string)=>{
      const result=await promisify(execFile)(sandbox!,[...filePermissionArgs(task.cwd,task.shared),'sandbox','--','/usr/bin/python3','-B',
        '-c',code,join(peer.cwd,'output/same.txt'),join(task.shared,'../host/financial-plan.json'),label],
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
