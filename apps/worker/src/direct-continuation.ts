import {isDeepStrictEqual} from 'node:util';
import {fullDirectInventory} from './direct-host-stage.js';
import {mkdir,readFile,writeFile} from 'node:fs/promises';
import {join} from 'node:path';
import {digest} from '@bondbuddy/api/data';
import type {StageContext} from './run-pipeline.js';
import type {UnifiedInput} from './unified-input.js';
import {FORMAT_JSON_MAX,WORD_FILE_MAX,readFormatFile} from './file-authoring-format.js';

type Ref={key:string;sha256:string;byte_size:number};
type Material={path:string;sha256:string;editing_baseline?:boolean};
type Decision={disposition:string;reason?:string};
type PriorInput={baseline_path:string;baseline_sha256:string;revision_author:string;source_reporting_periods:unknown;
  materials:Material[];target:{issuer_name:string;market:string;offering:string;details:{target_reporting_periods:unknown}}};
type Snapshot={files:{'update-inventory.json':{items:{id:string;loc:string;group?:string}[]};
  'worklist-state.json':{items:Record<string,Decision>};'deletions.json':Record<string,unknown>}};
export type DirectContinuation={input:PriorInput;state:Snapshot;tracked:Buffer;baseline:Buffer;pending:Set<string>};

export async function previousDirectWork(ctx:StageContext,input:UnifiedInput):Promise<DirectContinuation|undefined>{
  const pin=input.manifest.authoring.previous_output;
  if(!pin || !input.requirements.some(text=>text.includes('继续补全')))return;
  const row=(await ctx.pool.query(`SELECT j.checkpoint#>'{stages,word_delivery_pair}' AS pair,
    a.object_key,a.sha256,a.byte_size FROM bb_jobs j JOIN bb_runs r ON r.id=j.run_id AND r.owner_user_id=j.owner_user_id
    JOIN bb_artifact_versions a ON a.id=j.checkpoint#>>'{stages,word_delivery_pair,revision_artifact_id}' AND a.run_id=r.id AND a.owner_user_id=r.owner_user_id
    JOIN bb_artifact_versions clean ON clean.id=$4 AND clean.run_id=r.id AND clean.owner_user_id=r.owner_user_id
    WHERE r.owner_user_id=$1 AND r.project_id=$2 AND r.id=$3 AND r.state='succeeded' AND r.channel='production'
    AND clean.id=j.checkpoint#>>'{stages,word_delivery_pair,clean_artifact_id}' AND clean.sha256=$5 AND clean.version=$6
    AND a.delivery_status='available' AND a.quality_status='passed' AND clean.delivery_status='available'
    AND j.job_type='update_direct'`,[ctx.run.owner_user_id,ctx.run.project_id,pin.run_id,pin.artifact_id,pin.sha256,pin.version])).rows[0];
  if(row?.pair?.completion!=='partial' || !row.pair.direct_continuation)return;
  const refs=row.pair.direct_continuation as {state:Ref;input:Ref;baseline:Ref};
  const prefix=`owners/${ctx.run.owner_user_id}/projects/${ctx.run.project_id}/runs/${pin.run_id}/file-authoring/`;
  async function bytes(f:Ref,limit:number,privateFile=true){
    if(!f || (privateFile && (!f.key.startsWith(prefix)||f.key.includes('..'))) || !/^[a-f0-9]{64}$/.test(f.sha256)
       || !Number.isSafeInteger(f.byte_size)||f.byte_size<1||f.byte_size>limit)throw Error('DIRECT_CONTINUATION_INVALID');
    const b=await ctx.blobs.getIfExistsBounded(f.key,limit);
    if(!b||b.length!==f.byte_size||digest(b)!==f.sha256)throw Error('DIRECT_CONTINUATION_INVALID');
    return b;
  }
  const prior:PriorInput=JSON.parse((await bytes(refs.input,FORMAT_JSON_MAX)).toString('utf8'));
  if(prior.target.issuer_name!==input.manifest.issuer_name || prior.target.market!==input.manifest.market ||
    prior.target.offering!==input.manifest.offering || !isDeepStrictEqual(prior.target.details.target_reporting_periods,
      input.manifest.update_details?.target_reporting_periods))return;
  const current=new Set(input.materials.filter(m=>m.pin.role!=='project_output').map(m=>m.pin.sha256));
  const old=new Set(prior.materials.filter(m=>!m.editing_baseline).map(m=>m.sha256));
  current.delete(prior.baseline_sha256);
  if(!isDeepStrictEqual(current,old))return;
  const baseline=await bytes(refs.baseline,WORD_FILE_MAX);
  if(digest(baseline)!==prior.baseline_sha256)throw Error('DIRECT_CONTINUATION_INVALID');
  const state:Snapshot=JSON.parse((await bytes(refs.state,FORMAT_JSON_MAX)).toString('utf8'));
  const inventory=state.files['update-inventory.json'].items;
  const pending=new Set<string>();
  for(const item of inventory){
    const decision=state.files['worklist-state.json'].items[item.id];
    if(!decision||decision.disposition==='pending'||row.pair.manual_review.some((h:{id:string|null;loc:string})=>
      h.id===item.id||h.loc===item.group||h.loc===item.loc||h.loc.startsWith(item.loc+'/')))pending.add(item.id);
  }
  const tracked=await bytes({key:row.object_key,sha256:String(row.sha256).trim(),byte_size:Number(row.byte_size)},WORD_FILE_MAX,false);
  return {input:prior,baseline,tracked,state,pending};
}

export async function continuationSources(cwd:string,prior:DirectContinuation,current:Material[],originals:Map<string,string>){
  await mkdir(join(cwd,'materials','continued'),{recursive:true});
  const materials=[];
  for(const m of prior.input.materials){
    const name=m.path.split('/').pop()!;
    if(!/^m\d+\.[a-z0-9]+$/.test(name))throw Error('DIRECT_CONTINUATION_INVALID');
    const match=current.find(c=>c.sha256===m.sha256);
    const b=m.editing_baseline?prior.baseline:match?await readFormatFile(cwd,match.path):null;
    if(!b || digest(b)!==m.sha256)throw Error('DIRECT_CONTINUATION_INVALID');
    const path='materials/continued/'+name;
    await writeFile(join(cwd,path),b,{mode:0o400});originals.set(path,m.sha256);materials.push({...m,path});
  }
  const source=materials.find(m=>m.editing_baseline);
  if(!source)throw Error('DIRECT_CONTINUATION_INVALID');
  return {materials,baseline_path:source.path,baseline_sha256:source.sha256,revision_author:prior.input.revision_author,
    source_reporting_periods:prior.input.source_reporting_periods};
}

export async function restorePending(cwd:string,prior:DirectContinuation){
  const active=(await fullDirectInventory(cwd)).items as {id:string;loc:string}[];
  const original=prior.state.files['update-inventory.json'].items;
  if(!isDeepStrictEqual(active.map(i=>[i.id,i.loc]),original.map(i=>[i.id,i.loc])))throw Error('DIRECT_CONTINUATION_INVENTORY_CHANGED');
  const items=Object.fromEntries(Object.entries(prior.state.files['worklist-state.json'].items).filter(([id])=>!prior.pending.has(id)));
  await writeFile(join(cwd,'output','tracked.docx'),prior.tracked);
  await writeFile(join(cwd,'scratch','worklist-state.json'),JSON.stringify({version:'direct-state-v1',items}));
  await writeFile(join(cwd,'scratch','deletions.json'),JSON.stringify(prior.state.files['deletions.json']));
  await writeFile(join(cwd,'scratch','apply-receipt.json'),JSON.stringify({digest:digest(prior.tracked),locations:[]}));
}
