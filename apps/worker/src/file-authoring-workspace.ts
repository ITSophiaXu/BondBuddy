/**
 * Run workspace for File Authoring model attempts. It exists for one claimed
 * lease (created on first use, normally removed when the lease ends) and is never
 * stored in a checkpoint. Explicit local tests may retain it for inspection.
 *
 *   <work_root>/file-authoring/runs/run-<run-id>-XXXXXX/
 *     .owner.lock            held (kernel lock) while the lease is alive
 *     shared/                prepared once per lease; agents may only read it
 *       materials/ knowledge/ data/          exactly SHARED_DIRECTORIES
 *     host/                  host-only files, never granted to the sandbox
 *       input.json financial-plan.json
 *     tasks/<task>/attempt-XXXXXX/           one model attempt (the Codex cwd)
 *       materials -> shared/materials        directory link per SHARED_DIRECTORIES
 *       input.json shared-inputs.json helper scripts scratch/ output/
 *
 * Agents keep using the same relative names as a flat workspace (materials/m0.pdf,
 * data/direct-material-index.jsonl), so prompts need no path mapping.
 *
 * Adding a shared directory: append it to SHARED_DIRECTORIES, write its files in
 * the stage's `prepare` callback, and update the whitelist test in
 * file-authoring-workspace.test.ts. Host-only files belong in host/ instead.
 * The Python side (bondbuddy_file_authoring/workspace.py) only reads through
 * these links; this module creates, checks and removes them.
 */
import {lstat, mkdir, mkdtemp, readFile, readdir, realpath, rm, statfs, symlink, unlink, writeFile} from 'node:fs/promises';
import {basename, join, resolve} from 'node:path';
import {createHash} from 'node:crypto';
import {lockFile} from './parse-staging.js';
import type {StageContext} from './run-pipeline.js';
import type {UnifiedInput} from './unified-input.js';

/** The only entries allowed in shared/; each is linked into every attempt. */
export const SHARED_DIRECTORIES=['materials','knowledge','data'] as const;
/** Per-attempt declaration of shared files and their hashes, read by workspace.py. */
export const SHARED_BINDING_FILE='shared-inputs.json';
const ownerFile='.owner.lock';
const MiB=1024*1024;
const managedRoot=/^run-(?:[a-zA-Z0-9_-]{1,128}-)?[A-Za-z0-9]{6}$/;

function safeSegment(value:string){
  return value.length>0 && value.length<=128 && !/[^a-zA-Z0-9_-]/.test(value);
}

/**
 * Capacity limits for concurrent run workspaces on one worker volume. Defaults
 * suit the m1 deployment; override with BB_AUTHORING_WORKSPACE_MAX_RUNS,
 * BB_AUTHORING_WORKSPACE_MIN_FREE_MB and BB_AUTHORING_WORKSPACE_HEADROOM_MB.
 */
export type WorkspaceLimits={
  /** Live run workspaces allowed at once; admission fails beyond this. */
  maxRuns:number;
  /** Free disk that must remain after all outstanding reservations. */
  minimumFreeBytes:number;
  /** Reserved per run on top of its originals, for scratch, index and outputs. */
  headroomBytes:number;
  /** A root whose owner lock is older than this and not held is treated as orphaned. */
  staleMs:number;
};

export function workspaceLimits(env:NodeJS.ProcessEnv=process.env):WorkspaceLimits{
  const positive=(name:string,fallback:number)=>{
    const raw=env[name];
    if(raw===undefined||raw==='')return fallback;
    const value=Number(raw);
    if(!Number.isSafeInteger(value)||value<=0)throw Error('AUTHORING_WORKSPACE_CONFIG_INVALID');
    return value;
  };
  return {maxRuns:positive('BB_AUTHORING_WORKSPACE_MAX_RUNS',64),
    minimumFreeBytes:positive('BB_AUTHORING_WORKSPACE_MIN_FREE_MB',384)*MiB,
    headroomBytes:positive('BB_AUTHORING_WORKSPACE_HEADROOM_MB',384)*MiB,
    staleMs:30*60*1000};
}

type Context=Pick<StageContext,'run'|'lease'|'signal'>;
export type AuthoringAttempt={cwd:string;shared:string;release:()=>Promise<void>};
/** An issued attempt. Its cwd starts empty; call link() while populating it. */
export type IssuedAttempt=AuthoringAttempt & {inputs:PreparedInputs;link:()=>Promise<void>};
/** Results of the one-time preparation, shared by every attempt of the lease. */
export type PreparedInputs={
  lockedInput:Buffer;
  /** Hash of every file the stage wrote under shared/, keyed by its relative name. */
  hashes:Map<string,string>;
  financialPlan?:Buffer;
};
export type OpenAttemptOptions={
  /** Parent of runs/ (work_root/file-authoring). */
  base:string;
  /** Logical call id; attempts of one task share tasks/<task>/. */
  task:string;
  /** Byte sizes of the originals that prepare() will download (unknown: undefined). */
  materialBytes:(number|undefined)[];
  /** Runs once per lease: write shared inputs to `shared`, host-only files to `host`. */
  prepare:(shared:string,host:string)=>Promise<PreparedInputs>;
};
/** The run's prepared root: shared/ (granted read-only to attempts) and host/ (host only). */
export type PreparedRoot={shared:string;host:string;inputs:PreparedInputs};

export async function writeSharedBinding(cwd:string,lockedInput:Buffer,hashes:Map<string,string>){
  const mapping=JSON.stringify({version:'authoring-shared-v1',
    input_sha256:createHash('sha256').update(lockedInput).digest('hex'),files:Object.fromEntries(hashes)});
  await writeFile(join(cwd,SHARED_BINDING_FILE),mapping,{mode:0o400,flag:'wx'});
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

/** Bytes to reserve for one run: its originals (unknown sizes count as `unknown`) plus headroom. */
export function reserveBytes(sizes:(number|undefined)[],unknown:number,limits:WorkspaceLimits){
  return sizes.reduce<number>((sum,size)=>sum+(size&&Number.isSafeInteger(size)&&size>0?size:unknown),limits.headroomBytes);
}

// Serialize admission and orphan collection only. A live root holds a separate
// kernel lock even during a long pause in the host process.
async function admit(base:string,runId:string,reserve:number,limits:WorkspaceLimits,keepForTest:boolean) {
  if(!safeSegment(runId))throw Error('AUTHORING_WORKSPACE_UNSAFE');
  await mkdir(base,{recursive:true,mode:0o700});
  await privateDirectory(base);
  const admission=await lockFile(join(base,'.admission.lock'),true,true);
  if(!admission)throw Error('AUTHORING_WORKSPACE_UNAVAILABLE');
  try {
    let count=0,outstanding=0;
    for(const name of await readdir(base)){
      if(managedRoot.exec(name)?.[0]!==name)continue;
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
      const lock=Date.now()-info.mtimeMs>=limits.staleMs ? await lockFile(marker,false) : null;
      try {
        const owner=JSON.parse(await readFile(marker,'utf8'));
        if(owner.name!==name||!Number.isSafeInteger(owner.reserve)||owner.reserve<0)throw Error('AUTHORING_WORKSPACE_UNSAFE');
        if(lock && owner.retained_for_test!==true)await rm(root,{recursive:true});
        else {count++;outstanding+=owner.reserve;}
      } finally {await lock?.release();}
    }
    const disk=await statfs(base);
    if(count>=limits.maxRuns || disk.bavail*disk.bsize-outstanding<limits.minimumFreeBytes+reserve)throw Error('AUTHORING_WORKSPACE_CAPACITY');
    const root=await mkdtemp(join(base,`run-${runId}-`));
    try {
      const marker=join(root,ownerFile);
      await writeFile(marker,JSON.stringify({name:basename(root),reserve,
        ...(keepForTest?{retained_for_test:true}:{})}),{flag:'wx',mode:0o600});
      const owner=await lockFile(marker,true);
      if(!owner)throw Error('AUTHORING_WORKSPACE_UNAVAILABLE');
      return {root,owner};
    } catch(error){await rm(root,{recursive:true,force:true});throw error;}
  } finally {await admission.release();}
}

/** Remove an attempt directory without following its links into shared/. */
async function removeAttempt(cwd:string){
  for(const name of SHARED_DIRECTORIES){
    await unlink(join(cwd,name)).catch((error:NodeJS.ErrnoException)=>{if(error.code!=='ENOENT')throw error;});
  }
  await rm(cwd,{recursive:true,force:true});
}

/** Exists only for one claimed job. No path or promise is stored in a checkpoint. */
export class FileAuthoringWorkspace {
  private readonly key:string;
  private readonly signal:AbortSignal;
  private readonly keepForTest:boolean;
  private allocation?:ReturnType<typeof admit>;
  private preparation?:Promise<PreparedInputs>;
  private readonly identities=new Map<string,string>();
  private input?:Promise<UnifiedInput>;
  private readonly pending=new Set<Promise<void>>();
  private closing?:Promise<void>;

  constructor(ctx:Context,private readonly limits?:WorkspaceLimits,env:NodeJS.ProcessEnv=process.env){
    this.key=binding(ctx);
    this.signal=ctx.signal;
    const keep=env.BB_TEST_KEEP_AUTHORING_WORKSPACE;
    if(keep!==undefined && keep!=='' && keep!=='0' && (keep!=='1' || env.NODE_ENV!=='test'))
      throw Error('AUTHORING_WORKSPACE_CONFIG_INVALID');
    this.keepForTest=keep==='1';
  }

  /** Reject use from another lease, a changed run input, or after close(). */
  check(ctx:Context){
    this.signal.throwIfAborted();
    if(this.closing || ctx.signal!==this.signal || binding(ctx)!==this.key || ctx.lease.runId!==ctx.run.id
        || ctx.lease.owner!==ctx.run.owner_user_id || !ctx.lease.token)throw Error('INPUT_REVISION_CONFLICT');
  }

  /** Load the unified input once per lease; repair rounds reuse it. */
  async load(ctx:Context,loader:()=>Promise<UnifiedInput>){
    this.check(ctx);
    const input=await (this.input??=loader());
    this.check(ctx);
    return input;
  }

  /** Admit the run and prepare shared/ and host/ once; later calls verify the shared files are unchanged. */
  private async prepared(ctx:Context,{base,materialBytes,prepare}:Omit<OpenAttemptOptions,'task'>){
    const limits=this.limits??workspaceLimits();
    const reserve=reserveBytes(materialBytes,100*MiB,limits);
    const {root}=await (this.allocation??=admit(join(base,'runs'),ctx.run.id,reserve,limits,this.keepForTest));
    this.check(ctx);
    const shared=join(root,'shared'),host=join(root,'host');
    const inputs=await (this.preparation??=(async()=>{
      for(const dir of ['shared','host','tasks',...SHARED_DIRECTORIES.map(d=>`shared/${d}`)])
        await mkdir(join(root,dir),{mode:0o700});
      const inputs=await prepare(shared,host);
      for(const name of inputs.hashes.keys()){
        const path=join(shared,name);
        this.identities.set(path,await identity(path));
      }
      return inputs;
    })());
    this.check(ctx);
    // shared/ is granted to the sandbox as a whole, so it may hold nothing else.
    if((await readdir(shared)).sort().join('/')!==[...SHARED_DIRECTORIES].sort().join('/'))
      throw Error('AUTHORING_WORKSPACE_UNSAFE');
    for(const [path,expected] of this.identities){
      if(await identity(path)!==expected)throw Error('INPUT_REVISION_CONFLICT');
    }
    return {root,shared,host,inputs};
  }

  /**
   * Prepare the run's root without issuing an attempt: a plan (the DocIR chapter engine) works on
   * the same shared/ and host/ before its first task opens. close() waits for it like an attempt.
   */
  async ready(ctx:Context,options:Omit<OpenAttemptOptions,'task'>):Promise<PreparedRoot>{
    this.check(ctx);
    let finish!:()=>void;
    const done=new Promise<void>(resolve=>{finish=resolve;});
    this.pending.add(done);
    try {
      const {shared,host,inputs}=await this.prepared(ctx,options);
      return {shared,host,inputs};
    } finally {this.pending.delete(done);finish();}
  }

  /**
   * Issue a fresh attempt cwd linked to shared/. The first call admits the run
   * and runs `prepare`; later calls verify the shared files are unchanged.
   */
  async open(ctx:Context,options:OpenAttemptOptions):Promise<IssuedAttempt>{
    this.check(ctx);
    const {task}=options;
    if(!safeSegment(task))throw Error('AUTHORING_WORKSPACE_UNSAFE');
    let finish!:()=>void;
    const done=new Promise<void>(resolve=>{finish=resolve;});
    this.pending.add(done);
    let cwd:string|undefined,cleanup:Promise<void>|undefined;
    const release=()=>cleanup??=(async()=>{
      try {if(cwd && !this.keepForTest)await removeAttempt(cwd);}
      finally {this.pending.delete(done);finish();}
    })();
    try {
      const {root,shared,inputs}=await this.prepared(ctx,options);
      const parent=join(root,'tasks',task);
      await mkdir(parent,{recursive:true,mode:0o700});
      await privateDirectory(parent);
      const attempt=cwd=await mkdtemp(join(parent,'attempt-'));
      this.check(ctx);
      // Windows has no unprivileged directory symlinks; a junction resolves the same way.
      const link=async()=>{
        this.check(ctx);
        for(const name of SHARED_DIRECTORIES)
          await symlink(join(shared,name),join(attempt,name),process.platform==='win32'?'junction':'dir');
      };
      return {cwd,shared,inputs,release,link};
    } catch(error){await release();throw error;}
  }

  /** Drain attempts and release locks; explicit local tests retain the run root. */
  close(){
    return this.closing??=(async()=>{
      await Promise.all(this.pending);
      if(!this.allocation)return;
      const allocation=await this.allocation.catch(()=>undefined); // failed admission already removed its own root
      if(!allocation)return;
      const {root,owner}=allocation;
      try {
        if(this.keepForTest){
          console.warn(JSON.stringify({event:'authoring_workspace_retained_for_test',path:root}));
          return;
        }
        const admission=await lockFile(join(root,'..','.admission.lock'),true);
        if(!admission)throw Error('AUTHORING_WORKSPACE_UNAVAILABLE');
        try {await rm(root,{recursive:true,force:true});} finally {await admission.release();}
      } finally {await owner.release();}
    })();
  }
}
