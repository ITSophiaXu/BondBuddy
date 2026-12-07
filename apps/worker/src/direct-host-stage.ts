import {execFile} from 'node:child_process';
import {mkdir,mkdtemp,readFile,readdir,rm,writeFile} from 'node:fs/promises';
import {tmpdir} from 'node:os';
import {join,resolve} from 'node:path';
import {fileURLToPath} from 'node:url';
import {promisify} from 'node:util';
import {digest} from '@bondbuddy/api/data';
import {FORMAT_JSON_MAX,readFormatFile} from './file-authoring-format.js';
import type {UnitReview} from './direct-unit-review.js';

const repo=resolve(fileURLToPath(import.meta.url),'../../../..');
const snapshotNames=['direct-profile.json','direct-content.json','ledger.json','update-inventory.json','host-plan.json',
  'worklist-state.json','apply-receipt.json','deletions.json','host-plan-report.json','shadow-rules.json'] as const;
export type HostPreparation={ok:boolean;host_ops?:number;inventory?:number;complexity?:{tier:string;minutes:number;tier_basis?:'measured'|'fallback_slowest';route?:string;reasoning_effort?:string};
  verification?:string[];soft_stop_at?:string;error?:string;started_at?:string;first_apply_at?:string;elapsed_ms?:number};
export async function fullDirectInventory(cwd:string) {
  const file=async(name:string)=>JSON.parse((await readFormatFile(cwd,'scratch/'+name,FORMAT_JSON_MAX)).toString('utf8'));
  const inventory=await file('update-inventory.json');
  return inventory.version==='direct-inventory-summary-v1'?await file('.inventory-full.json'):inventory;
}
export type GuardReport={completion:'partial'|'complete';invariants:{ok:boolean;failed:string[]};
  b4?:{candidates:number;states:{model_changed:number;explicitized:number;unprocessed:number;
    excluded:Record<string,number>;refused:Record<string,number>}};
  unit_deletions?:{mode:'off'|'list_only'|'revert'; detected:Record<'sentence'|'number'|'cell'|'cell_number'|'row',number> & {audit_qualification?:number};
    justified:Record<'period_window'|'expired'|'v16_reason',number>;treated_as_rewrite:number;unjustified:number;
    repair:{restored_in_place:number;reinserted:number;not_restored:{period_changed_column:number;position_uncertain:number};period_check:number};
    keep:{model_keep_no_material:number}};
  unit_deletion_review?:UnitReview[];
  manual_review:{id:string|null;loc:string;reason:string;priority:string}[];worklist:{total:number;resolved:number;pending:number};
  reverted_deletions:string[];reverted_edits:string[];host_corrections:string[];explicitized:string[]};

async function python(module:string,args:string[],signal:AbortSignal,timeout:number) {
  const {stdout}=await promisify(execFile)(process.env.BONDBUDDY_WORD_PYTHON??process.env.BONDBUDDY_TEST_PYTHON??'python3',
    ['-B','-s','-m','bondbuddy_file_authoring.'+module,...args],
    {cwd:repo,env:{...process.env,PYTHONPATH:join(repo,'python'),PYTHONIOENCODING:'utf-8'},signal,timeout,maxBuffer:FORMAT_JSON_MAX});
  return JSON.parse(stdout);
}

export async function prepareDirectHost(cwd:string, originals:Map<string,string>, signal:AbortSignal, t0:string, deadline:string, continuation=false,
  routeContext?:{route:string;reasoning_effort:string;history:unknown[]}) {
  const started=Date.now();
  const p:HostPreparation=await python('direct_prepare',['--root',cwd,'--started',t0,...(routeContext?['--route-context',JSON.stringify(routeContext)]:[])],signal,180_000);
  if(p.ok!==true||!p.complexity||!p.soft_stop_at)throw Error('DIRECT_HOST_PREP_INVALID');
  const configured=Number(process.env.BB_DIRECT_DOCX_MODEL_BUDGET_MS??3_000_000);
  if(!Number.isSafeInteger(configured)||configured<1||configured>7_200_000)throw Error('DIRECT_SOFT_BUDGET_INVALID');
  const ms=continuation?30*60_000:p.complexity.tier==='T1'?configured:p.complexity.minutes*60_000;
  const soft=new Date(Date.parse(t0)+ms).toISOString();
  const clock=process.env.BB_DIRECT_DEADLINE_DELIVERY==='1'?soft:deadline;
  await writeFile(join(cwd,'scratch','.clock'),JSON.stringify({tier:p.complexity.tier,t0,model_deadline:clock,
    wrapup_at:new Date(Date.parse(clock)-12*60_000).toISOString(),resume_card:process.env.BB_DIRECT_RESUME_CARD==='1'}));
  const immutable=['.clock','direct-profile.json','direct-content.json','ledger.json','update-inventory.json','host-plan.json',
    'host-plan-report.json','groups.json','ordered.json','shadow-rules.json'];
  if(process.env.BB_DIRECT_READ_GUARD==='1')immutable.push('.inventory-full.json');
  for(const name of ['evidence','prefill']){
    const dir=join(cwd,'scratch',name);
    const files=await readdir(dir,{withFileTypes:true}).catch((e:NodeJS.ErrnoException)=>{if(e.code==='ENOENT')return [];throw e;});
    for(const f of files){if(!f.isFile()||!/^([IG]\d+)\.json$/.test(f.name))throw Error('DIRECT_PREP_UNSAFE');immutable.push(name+'/'+f.name);}
  }
  for(const name of immutable) originals.set('scratch/'+name,digest(await readFormatFile(cwd,'scratch/'+name,FORMAT_JSON_MAX)));
  const applied=await python('direct_batch',['apply','--root',cwd,'--plans','scratch/host-plan.json'],signal,120_000);
  if(applied.ok!==true)throw Error('DIRECT_HOST_APPLY_FAILED');
  const appliedAt=Date.now();
  return {...p,soft_stop_at:soft,started_at:new Date(started).toISOString(),
    first_apply_at:new Date(appliedAt).toISOString(),elapsed_ms:appliedAt-started};
}

export async function directState(cwd:string){
  const files:Record<string,unknown>={};
  for(const name of snapshotNames){
    if(name==='update-inventory.json'){files[name]=await fullDirectInventory(cwd);continue;}
    let b:Buffer;
    try {b=await readFormatFile(cwd,'scratch/'+name,FORMAT_JSON_MAX);}
    catch(e){if((name==='deletions.json'||name==='apply-receipt.json')&&(e as NodeJS.ErrnoException).code==='ENOENT'){files[name]={};continue;}throw e;}
    files[name]=JSON.parse(b.toString('utf8'));
  }
  // A soft stop can follow the Word rename and precede the receipt rename.
  const txn=await readFormatFile(cwd,'scratch/.apply-transaction.json',FORMAT_JSON_MAX)
    .catch((e:NodeJS.ErrnoException)=>{if(e.code==='ENOENT')return null;throw e;});
  if(txn){
    const journal=JSON.parse(txn.toString('utf8'));
    if(journal.receipt?.digest===digest(await readFormatFile(cwd,'output/tracked.docx'))){
      files['apply-receipt.json']=journal.receipt;files['deletions.json']=journal.deletions;
      if(journal.worklist_state)files['worklist-state.json']=journal.worklist_state;
    }
  }
  const bytes=Buffer.from(JSON.stringify({version:'direct-state-snapshot-v1',files}));
  if(bytes.length>FORMAT_JSON_MAX)throw Error('DIRECT_STATE_TOO_LARGE');
  return bytes;
}

export async function guardDirectDocx(tracked:Buffer,baseline:Buffer,lockedInput:Record<string,unknown>,snapshot:Buffer,signal:AbortSignal){
  const root=await mkdtemp(join(tmpdir(),'bb-direct-guard-'));
  try{
    for(const name of ['materials','output','scratch'])await mkdir(join(root,name));
    const state=JSON.parse(snapshot.toString('utf8'));
    if(state.version!=='direct-state-snapshot-v1'||state.files['direct-profile.json']?.baseline_sha256!==digest(baseline))
      throw Error('DIRECT_STATE_BINDING_FAILED');
    await writeFile(join(root,'input.json'),JSON.stringify({...lockedInput,baseline_path:'materials/source.docx'}));
    await writeFile(join(root,'materials/source.docx'),baseline);
    await writeFile(join(root,'output/tracked.docx'),tracked);
    for(const name of snapshotNames)await writeFile(join(root,'scratch',name),JSON.stringify(state.files[name]??{}));
    await python('direct_guard',['repair','--root',root],signal,180_000);
    const report:GuardReport=JSON.parse((await readFormatFile(root,'scratch/guard.json',FORMAT_JSON_MAX)).toString('utf8'));
    return {tracked:await readFormatFile(root,'output/tracked.docx'),report};
  }finally{await rm(root,{recursive:true,force:true});}
}
