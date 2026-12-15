import test from 'node:test';
import assert from 'node:assert/strict';
import {mkdir,mkdtemp,readFile,readdir,rm,stat,utimes,writeFile} from 'node:fs/promises';
import {tmpdir} from 'node:os';
import {basename,join,resolve} from 'node:path';
import {execFile} from 'node:child_process';
import {promisify} from 'node:util';
import {fileURLToPath} from 'node:url';
import {FileAuthoringWorkspace,SHARED_DIRECTORIES,workspaceLimits,type IssuedAttempt,type OpenAttemptOptions,type WorkspaceLimits} from './file-authoring-workspace.js';
import {filePermissionArgs} from './codex-file-permissions.js';
import {lockFile} from './parse-staging.js';
import {loadCodexAdapterConfig,runContainedModelCall} from './codex-adapter.js';
import {MemoryCodexJournal} from './codex-memory-journal.js';
import type {StageContext} from './run-pipeline.js';

const limits:WorkspaceLimits={maxRuns:64,minimumFreeBytes:1024*1024,headroomBytes:1024,staleMs:30*60*1000};
const runId='11111111-1111-4111-8111-111111111111';

function lease(overrides:Partial<WorkspaceLimits>={},env:NodeJS.ProcessEnv={},id=runId){
  const controller=new AbortController();
  const ctx={run:{id,owner_user_id:'owner',project_id:'project',input_revision:1,input_hash:'a'.repeat(64)},
    lease:{owner:'owner',runId:id,jobId:'job',token:'lease'},signal:controller.signal} as StageContext;
  const workspace=new FileAuthoringWorkspace(ctx,{...limits,...overrides},env);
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

test('workspace retention requires an explicit test environment and a valid switch',()=>{
  for(const env of [
    {BB_TEST_KEEP_AUTHORING_WORKSPACE:'1'},
    {NODE_ENV:'production',BB_TEST_KEEP_AUTHORING_WORKSPACE:'1'},
    {NODE_ENV:'test',BB_TEST_KEEP_AUTHORING_WORKSPACE:'true'}
  ])assert.throws(()=>lease({},env),/AUTHORING_WORKSPACE_CONFIG_INVALID/);
});

test('workspace names expose the real Run ID without sharing roots between leases',
  {skip:process.platform!=='linux'},async()=>{
  const base=await mkdtemp(join(tmpdir(),'bb-workspace-'));
  const first=lease(),second=lease();
  const attempts:IssuedAttempt[]=[];
  const prepare=async()=>({lockedInput:Buffer.from('{}'),hashes:new Map<string,string>()});
  try{
    const a=await first.open(base,'test',prepare);attempts.push(a);
    const b=await second.open(base,'test',prepare);attempts.push(b);
    for(const attempt of [a,b]){
      const name=basename(resolve(attempt.shared,'..'));
      assert.equal(name.slice(0,-6),`run-${runId}-`);
      assert.match(name.slice(-6),/^[A-Za-z0-9]{6}$/);
      assert.equal(JSON.parse(await readFile(join(attempt.shared,'../.owner.lock'),'utf8')).name,name);
    }
    assert.notEqual(a.shared,b.shared);
  }finally{
    await Promise.all(attempts.map(attempt=>attempt.release()));
    await Promise.all([first.workspace.close(),second.workspace.close()]);
    await rm(base,{recursive:true,force:true});
  }
});

test('unsafe Run IDs cannot create workspace paths',{skip:process.platform!=='linux'},async()=>{
  const base=await mkdtemp(join(tmpdir(),'bb-workspace-'));
  try{
    for(const id of ['', '../outside', '..\\outside', '/absolute', 'x/y', 'x\\y', 'x\n', 'x\r', 'x'.repeat(129)]){
      const {workspace,open}=lease({},{},id);
      try{
        await assert.rejects(open(base,'test',
          async()=>({lockedInput:Buffer.from('{}'),hashes:new Map<string,string>()})),/AUTHORING_WORKSPACE_UNSAFE/);
      }finally{await workspace.close();}
    }
    assert.deepEqual(await readdir(base),[]);
  }finally{await rm(base,{recursive:true,force:true});}
});

test('test retention preserves attempts and links, releases locks and prevents stale collection',
  {skip:process.platform!=='linux'},async()=>{
  const base=await mkdtemp(join(tmpdir(),'bb-workspace-'));
  const {workspace,open}=lease({},{NODE_ENV:'test',BB_TEST_KEEP_AUTHORING_WORKSPACE:'1'});
  const capped=lease({maxRuns:1}),next=lease();
  const attempts:Awaited<ReturnType<typeof open>>[]=[];
  let builds=0;
  const prepare=async(shared:string)=>{
    builds++;
    await writeFile(join(shared,'materials/m0.txt'),'synthetic',{mode:0o400});
    return {lockedInput:Buffer.from('{}'),hashes:new Map<string,string>()};
  };
  try{
    const a=await open(base,'test',prepare);attempts.push(a);
    await a.link();
    await mkdir(join(a.cwd,'scratch'));
    await writeFile(join(a.cwd,'scratch/progress.txt'),'kept');
    await a.release();
    assert.equal(await readFile(join(a.cwd,'scratch/progress.txt'),'utf8'),'kept');
    const b=await open(base,'test',prepare);attempts.push(b);
    await b.link();
    assert.notEqual(a.cwd,b.cwd);
    assert.equal(builds,1);
    await b.release();
    await workspace.close();
    const marker=join(a.shared,'../.owner.lock');
    assert.equal(JSON.parse(await readFile(marker,'utf8')).retained_for_test,true);
    const owner=await lockFile(marker,false);
    assert.ok(owner);
    await owner.release();
    await utimes(marker,0,0);
    await assert.rejects(capped.open(base,'test',prepare),/AUTHORING_WORKSPACE_CAPACITY/);
    const ordinary=await next.open(base,'test',prepare);attempts.push(ordinary);
    assert.equal(await readFile(join(a.cwd,'materials/m0.txt'),'utf8'),'synthetic');
    assert.equal((await stat(join(a.shared,'materials/m0.txt'))).mode&0o777,0o400);
    assert.equal(await readFile(join(b.cwd,'materials/m0.txt'),'utf8'),'synthetic');
    await ordinary.release();
    await next.workspace.close();
    await assert.rejects(stat(ordinary.shared),{code:'ENOENT'});
  }finally{
    await Promise.all(attempts.map(attempt=>attempt.release()));
    await Promise.all([workspace.close(),capped.workspace.close(),next.workspace.close()]);
    await rm(base,{recursive:true,force:true});
  }
});

test('test retention also preserves failed and cancelled preparation for inspection',
  {skip:process.platform!=='linux'},async()=>{
  for(const cancel of [false,true]){
    const base=await mkdtemp(join(tmpdir(),'bb-workspace-'));
    const {controller,workspace,open}=lease({},{NODE_ENV:'test',BB_TEST_KEEP_AUTHORING_WORKSPACE:'1'});
    try{
      await assert.rejects(open(base,'test',async shared=>{
        await writeFile(join(shared,'materials/incomplete'),'partial');
        if(!cancel)throw Error('DATA_UNAVAILABLE');
        controller.abort();
        return {lockedInput:Buffer.from('{}'),hashes:new Map<string,string>()};
      }),cancel?/abort/i:/DATA_UNAVAILABLE/);
      await workspace.close();
      const name=(await readdir(join(base,'runs'))).find(name=>name.startsWith('run-'));
      assert.ok(name);
      assert.equal(await readFile(join(base,'runs',name,'shared/materials/incomplete'),'utf8'),'partial');
    }finally{await workspace.close();await rm(base,{recursive:true,force:true});}
  }
});

test('the adapter removes private homes and its auth link while retaining the document workspace',
  {skip:process.platform!=='linux'},async()=>{
  const base=await mkdtemp(join(tmpdir(),'bb-workspace-'));
  const {workspace,open}=lease({},{NODE_ENV:'test',BB_TEST_KEEP_AUTHORING_WORKSPACE:'1'});
  const issued:{attempt?:IssuedAttempt}={};
  const auth=join(base,'synthetic-auth.json');
  try{
    await writeFile(auth,'{"synthetic":true}',{mode:0o600});
    const config={...loadCodexAdapterConfig({BB_CODEX_AUTH_FILE:auth}),
      command:[process.execPath,fileURLToPath(new URL('../test-fixtures/codex/fake-file-authoring.mjs',import.meta.url))],
      work_root:base,authoring_timeout_ms:5000};
    const result=await runContainedModelCall({
      owner_user_id:'owner',project_id:'project',job_id:'job',run_id:runId,trace_id:runId,
      logical_call_id:'file-authoring-v1',prompt_snapshot_ref:'synthetic-prompt',
      prompt:'SCENARIO:file_done',output:{kind:'text'},result_schema_version:'synthetic-file-v1',
      fileWorkspace:{
        openAttempt:async()=>issued.attempt=await open(base,'test',
          async()=>({lockedInput:Buffer.from('{}'),hashes:new Map<string,string>()})),
        prepare:async cwd=>{
          assert.ok(issued.attempt);
          await issued.attempt.link();
          for(const dir of ['scratch','output'])await mkdir(join(cwd,dir));
          await writeFile(join(cwd,'input.json'),'{}');
          const privateRoot=(await readdir(base)).find(name=>name.startsWith('attempt-'));
          assert.ok(privateRoot);
          assert.ok((await stat(join(base,privateRoot,'home'))).isDirectory());
          assert.equal(await readFile(join(base,privateRoot,'codex-home/auth.json'),'utf8'),'{"synthetic":true}');
        },
        collect:async cwd=>({file:await readFile(join(cwd,'output/fixture.txt'),'utf8')})
      }
    },new MemoryCodexJournal(),config);
    assert.equal(result.status,'completed');
    await workspace.close();
    assert.ok(issued.attempt);
    assert.equal(await readFile(join(issued.attempt.cwd,'output/fixture.txt'),'utf8'),'synthetic file');
    assert.deepEqual((await readdir(base)).sort(),['runs','synthetic-auth.json']);
  }finally{await issued.attempt?.release();await workspace.close();await rm(base,{recursive:true,force:true});}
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
  const orphans=['run-old123',`run-${runId}-old456`].map(name=>join(base,'runs',name));
  try{
    for(const orphan of orphans){
      await mkdir(orphan,{mode:0o700,recursive:true});
      const marker=join(orphan,'.owner.lock');
      await writeFile(marker,JSON.stringify({name:basename(orphan),reserve:1024}),{mode:0o600});
      await utimes(marker,0,0);
    }
    const prepare=async(shared:string)=>{
      await writeFile(join(shared,'materials/m0.txt'),'synthetic');
      return {lockedInput:Buffer.from('{}'),hashes:new Map([['materials/m0.txt','synthetic']])};
    };
    const task=await open(base,'test',prepare);
    await task.release();
    for(const orphan of orphans)await assert.rejects(stat(orphan),{code:'ENOENT'});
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
for(const keep of [false,true])
test(`real Linux sandbox reads shared inputs but denies host/peer access (retention ${keep?'on':'off'})`,
  {skip:process.platform!=='linux'||!sandbox},async()=>{
  const base=await mkdtemp(join(tmpdir(),'bb-workspace-'));
  const {workspace,open}=lease({},keep?{NODE_ENV:'test',BB_TEST_KEEP_AUTHORING_WORKSPACE:'1'}:{});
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
