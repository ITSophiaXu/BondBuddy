import {lstat, mkdir, mkdtemp, readFile, readdir, realpath, rm, statfs, writeFile} from 'node:fs/promises';
import {basename, join, resolve} from 'node:path';
import {createHash} from 'node:crypto';
import {lockFile} from './parse-staging.js';
import type {StageContext} from './run-pipeline.js';
import type {UnifiedInput} from './unified-input.js';

const directories=['materials','knowledge','data','tools'] as const;
const minimumFree=384*1024*1024;
const staleMs=30*60*1000;
const ownerFile='.owner.lock';
type Context=Pick<StageContext,'run'|'lease'|'signal'>;
type LegacySources={json:string;count:number};
export type AuthoringAttempt={cwd:string;shared:string;release:()=>Promise<void>};
export type PreparedInputs={
  lockedInput:Buffer;
  hashes:Map<string,string>;
  financialPlan?:Buffer;
};
export type PreparedWorkspace={root:string;shared:string;inputs:PreparedInputs};

export async function writeSharedBinding(cwd:string,lockedInput:Buffer,hashes:Map<string,string>){
  const mapping=JSON.stringify({version:'authoring-shared-v1',
    input_sha256:createHash('sha256').update(lockedInput).digest('hex'),files:Object.fromEntries(hashes)});
  await writeFile(join(cwd,'shared-inputs.json'),mapping,{mode:0o400,flag:'wx'});
  return mapping;
}

function binding({run,lease}:Context){
  return JSON.stringify([run.owner_user_id,run.project_id,run.id,run.input_revision,run.input_hash.trim(),
    lease.owner,lease.runId,lease.jobId,lease.token]);
}

async function privateDirectory(path:string) {
  const info=await lstat(path);
  if(!info.isDirectory() || info.uid!==process.getuid?.() || (info.mode&0o077) || await realpath(path)!==resolve(path))
    throw Error('AUTHORING_WORKSPACE_UNSAFE');
}

async function identity(path:string){
  const info=await lstat(path,{bigint:true});
  if(!info.isFile()||info.nlink!==1n||await realpath(path)!==path)throw Error('INPUT_REVISION_CONFLICT');
  return `${info.dev}:${info.ino}:${info.size}:${info.ctimeNs}`;
}

// Serialize admission and orphan collection only. A live root holds a separate
// kernel lock even during a long pause in the host process.
async function admit(base:string,reserve:number) {
  await mkdir(base,{recursive:true,mode:0o700});
  await privateDirectory(base);
  const admission=await lockFile(join(base,'.admission.lock'),true,true);
  if(!admission)throw Error('AUTHORING_WORKSPACE_UNAVAILABLE');
  try {
    let count=0,outstanding=0;
    for(const name of await readdir(base)){
      if(!/^run-[A-Za-z0-9]{6}$/.test(name))continue;
      const root=join(base,name);
      await privateDirectory(root);
      const marker=join(root,ownerFile);
      const info=await lstat(marker).catch((error:NodeJS.ErrnoException)=>{
        if(error.code==='ENOENT')return null;
        throw error;
      });
      // Never guess ownership after an interrupted mkdir or removal.
      if(!info){count++;continue;}
      if(!info.isFile()||info.nlink!==1||info.size>1024)throw Error('AUTHORING_WORKSPACE_UNSAFE');
      const lock=Date.now()-info.mtimeMs>=staleMs ? await lockFile(marker,false) : null;
      try {
        const owner=JSON.parse(await readFile(marker,'utf8'));
        if(owner.name!==name||!Number.isSafeInteger(owner.reserve)||owner.reserve<0)throw Error('AUTHORING_WORKSPACE_UNSAFE');
        if(lock)await rm(root,{recursive:true});
        else {count++;outstanding+=owner.reserve;}
      } finally {await lock?.release();}
    }
    const disk=await statfs(base);
    if(count>=64 || disk.bavail*disk.bsize-outstanding<minimumFree+reserve)throw Error('AUTHORING_WORKSPACE_CAPACITY');
    const root=await mkdtemp(join(base,'run-'));
    try {
      const marker=join(root,ownerFile);
      await writeFile(marker,JSON.stringify({name:basename(root),reserve}),{flag:'wx',mode:0o600});
      const owner=await lockFile(marker,true);
      if(!owner)throw Error('AUTHORING_WORKSPACE_UNAVAILABLE');
      return {root,owner};
    } catch(error){await rm(root,{recursive:true,force:true});throw error;}
  } finally {await admission.release();}
}

/** Exists only for one claimed job. No path or promise is stored in a checkpoint. */
export class FileAuthoringWorkspace {
  private readonly key:string;
  private readonly signal:AbortSignal;
  private allocation?:ReturnType<typeof admit>;
  private preparation?:Promise<PreparedInputs>;
  private readonly identities=new Map<string,string>();
  private input?:Promise<UnifiedInput>;
  private financialSources?:Promise<LegacySources>;
  private readonly pending=new Set<Promise<void>>();
  private closing?:Promise<void>;

  constructor(ctx:Context){
    this.key=binding(ctx);
    this.signal=ctx.signal;
  }

  check(ctx:Context){
    this.signal.throwIfAborted();
    if(this.closing || ctx.signal!==this.signal || binding(ctx)!==this.key || ctx.lease.runId!==ctx.run.id
        || ctx.lease.owner!==ctx.run.owner_user_id || !ctx.lease.token)throw Error('INPUT_REVISION_CONFLICT');
  }

  async load(ctx:Context,loader:()=>Promise<UnifiedInput>){
    this.check(ctx);
    const input=await (this.input??=loader());
    this.check(ctx);
    return input;
  }

  async legacyFinancialSources(ctx:Context,read:()=>Promise<LegacySources>){
    this.check(ctx);
    const data=await (this.financialSources??=read());
    this.check(ctx);
    return data;
  }

  async open(ctx:Context,base:string,task:string,reserve:number,
    prepare:(shared:string,host:string)=>Promise<PreparedInputs>):Promise<AuthoringAttempt & {inputs:PreparedInputs}>{
    this.check(ctx);
    if(!/^[a-zA-Z0-9_-]{1,128}$/.test(task)||!Number.isSafeInteger(reserve)||reserve<0)throw Error('AUTHORING_WORKSPACE_UNSAFE');
    let finish!:()=>void;
    const done=new Promise<void>(resolve=>{finish=resolve;});
    this.pending.add(done);
    let cwd:string|undefined,cleanup:Promise<void>|undefined;
    const release=()=>cleanup??=(async()=>{
      try {if(cwd)await rm(cwd,{recursive:true,force:true});}
      finally {this.pending.delete(done);finish();}
    })();
    try {
      const {root}=await (this.allocation??=admit(join(base,'runs'),reserve));
      this.check(ctx);
      const shared=join(root,'shared'),host=join(root,'host');
      const inputs=await (this.preparation??=(async()=>{
        for(const dir of ['shared','tasks','host','output',...directories.map(d=>`shared/${d}`),'shared/docir',
          'host/validation','host/committed','host/merge'])await mkdir(join(root,dir),{mode:0o700});
        const inputs=await prepare(shared,host);
        for(const name of inputs.hashes.keys()){
          const path=join(shared,name);
          this.identities.set(path,await identity(path));
        }
        return inputs;
      })());
      this.check(ctx);
      for(const [path,expected] of this.identities){
        if(await identity(path)!==expected)throw Error('INPUT_REVISION_CONFLICT');
      }
      const parent=join(root,'tasks',task);
      await mkdir(parent,{recursive:true,mode:0o700});
      await privateDirectory(parent);
      cwd=await mkdtemp(join(parent,'attempt-'));
      this.check(ctx);
      return {cwd,shared,inputs,release};
    } catch(error){await release();throw error;}
  }

  async prepared(ctx:Context):Promise<PreparedWorkspace|undefined>{
    this.check(ctx);
    if(!this.allocation||!this.preparation)return;
    const {root}=await this.allocation,inputs=await this.preparation;
    this.check(ctx);
    return {root,shared:join(root,'shared'),inputs};
  }

  close(){
    return this.closing??=(async()=>{
      await Promise.all(this.pending);
      if(!this.allocation)return;
      const allocation=await this.allocation.catch(()=>undefined); // failed admission already removed its own root
      if(!allocation)return;
      const {root,owner}=allocation;
      try {
        const admission=await lockFile(join(root,'..','.admission.lock'),true);
        if(!admission)throw Error('AUTHORING_WORKSPACE_UNAVAILABLE');
        try {await rm(root,{recursive:true,force:true});} finally {await admission.release();}
      } finally {await owner.release();}
    })();
  }
}

export function sharedReadPaths(cwd:string,shared:string){
  if(resolve(cwd,'../../..','shared')!==shared || basename(resolve(cwd,'../..'))!=='tasks')
    throw Error('AUTHORING_WORKSPACE_UNSAFE');
  return directories.map(dir=>join(shared,dir));
}
