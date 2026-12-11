import type { Pool } from 'pg';
import type { ProviderCallIntent } from './provider-results.js';
import type { Lease } from './queue.js';
import { transaction, Problem, digest } from './data.js';
import { assertExecutionEvidenceLease } from './execution-evidence-lease.js';
export type ModelExecutionEvent = {event_seq:number;observed_at:string;event_type:'item.started'|'item.completed'|'progress'|'trace.summary';
  item_id:string;preceding_request_seq:number|null;payload:Record<string,unknown>};

/** Private diagnostic stream only; task state, results and billing are never updated. */
export async function recordModelExecutionEvent(pool:Pool,lease:Lease,intent:ProviderCallIntent,e:ModelExecutionEvent) {
  const allowed=new Set(['checkpoint_progress_sha256','checkpoint_phase','checkpoint_next_action_sha256','checkpoint_snapshot_current','checkpoint_input_sha256','item_type','stage','stage_basis','command_sha256','normalized_command_sha256','command_summary','targets','ranges','reference_tags',
    'duration_ms','expected_events','failed_request_writes','failed_operation_writes','last_request_seq','trace_complete','exit_code','output_bytes','output_sha256','output_scope','error_codes','command_missing','server','tool','checkpoint_statuses','paths','status']);
  if(Object.keys(e.payload).some(k=>!allowed.has(k)))throw Error('MODEL_EXECUTION_EVENT_FIELD_INVALID');
  for(const key of ['command_sha256','normalized_command_sha256','output_sha256','checkpoint_progress_sha256','checkpoint_next_action_sha256','checkpoint_input_sha256'])if(e.payload[key]!==undefined&&!/^[a-f0-9]{64}$/.test(String(e.payload[key])))throw Error('MODEL_EXECUTION_EVENT_HASH_INVALID');
  if(e.payload.command_summary!==undefined&&!['python','python3','cat','sed','head','tail','ls','find','rg','grep','node','wc','unzip','zip','shell'].includes(String(e.payload.command_summary)))throw Error('MODEL_EXECUTION_EVENT_SUMMARY_INVALID');
  const enums:Record<string,string[]>={item_type:['command_execution','file_change','mcp_tool_call','agent_message'],
    stage:['read_materials','read_knowledge','analyze','write_document','check_document','prepare_download'],stage_basis:['model_reported'],
    output_scope:['retained_tool_output'],server:['bb_continuation','bb_images'],tool:['status','checkpoint','view_image','other'],
    status:['completed','failed','in_progress','error','unknown']};
  for(const [key,values] of Object.entries(enums))if(e.payload[key]!==undefined&&!values.includes(String(e.payload[key])))throw Error('MODEL_EXECUTION_EVENT_VALUE_INVALID');
  for(const key of ['duration_ms','expected_events','failed_request_writes','failed_operation_writes','last_request_seq','output_bytes']){
    const v=e.payload[key];if(v!==undefined&&v!==null&&(typeof v!=='number'||!Number.isFinite(v)||v<0||v>Number.MAX_SAFE_INTEGER))throw Error('MODEL_EXECUTION_EVENT_NUMBER_INVALID');}
  if(e.payload.exit_code!==undefined&&e.payload.exit_code!==null&&!Number.isSafeInteger(e.payload.exit_code))throw Error('MODEL_EXECUTION_EVENT_NUMBER_INVALID');
  for(const key of ['trace_complete','command_missing','checkpoint_snapshot_current'])if(e.payload[key]!==undefined&&typeof e.payload[key]!=='boolean')throw Error('MODEL_EXECUTION_EVENT_VALUE_INVALID');
  const arrays:Record<string,{max:number;pattern:RegExp}>={
    targets:{max:12,pattern:/^(?:(?:materials|knowledge|scratch|output|\/app\/python|\/opt\/bondbuddy)\/[A-Za-z0-9_\u4e00-\u9fff./-]{1,180}|input\.json|task\.md|fixed-edit\.md)$/},
    paths:{max:12,pattern:/^(?:scratch|output)\/[A-Za-z0-9_\u4e00-\u9fff./-]{1,180}$/},ranges:{max:8,pattern:/^\d+[,:]\d+$/},
    reference_tags:{max:12,pattern:/^(?:input|sourcecode|materials|knowledge|scratch|output|task\.md|fixed-edit\.md)$/},
    error_codes:{max:8,pattern:/^(?:(?:AUTHORING_)?CONTINUATION_[A-Z_]{1,50}|WORD_[A-Z_]{1,50}|ModuleNotFoundError|FileNotFoundError|SyntaxError|NameError)$/},
    checkpoint_statuses:{max:8,pattern:/^(?:current|stale|missing|failed|invalid)$/}};
  for(const [key,{max,pattern}] of Object.entries(arrays)){const v=e.payload[key];
    if(v!==undefined&&(!Array.isArray(v)||v.length>max||v.some(x=>typeof x!=='string'||!pattern.test(x))))throw Error('MODEL_EXECUTION_EVENT_VALUE_INVALID');}
  if(e.payload.checkpoint_phase!==undefined&&(typeof e.payload.checkpoint_phase!=='string'||!/^[a-z_]{1,32}$/.test(e.payload.checkpoint_phase)))throw Error('MODEL_EXECUTION_EVENT_VALUE_INVALID');
  const payload=JSON.stringify(e.payload);
  if(!Number.isSafeInteger(e.event_seq)||e.event_seq<1||!['item.started','item.completed','progress','trace.summary'].includes(e.event_type)||
    !/^[A-Za-z0-9_-]{1,128}$/.test(e.item_id)||!Number.isFinite(Date.parse(e.observed_at))||Buffer.byteLength(payload)>7000||
    e.preceding_request_seq!==null&&(!Number.isSafeInteger(e.preceding_request_seq)||e.preceding_request_seq<1))throw Error('MODEL_EXECUTION_EVENT_INVALID');
  return transaction(pool,async c=>{
    await assertExecutionEvidenceLease(c,lease,intent,true);
    const inserted=await c.query(`INSERT INTO bb_model_execution_events(attempt_id,event_seq,owner_user_id,project_id,run_id,job_id,
      observed_at,event_type,item_id,preceding_request_seq,payload) VALUES($1,$2,$3,$4,$5,$6,$7,$8,$9,$10,$11::jsonb)
      ON CONFLICT(attempt_id,event_seq) DO NOTHING`,[intent.call_id,e.event_seq,intent.owner_user_id,intent.project_id,intent.run_id,intent.job_id,
      e.observed_at,e.event_type,e.item_id,e.preceding_request_seq,payload]);
    if(inserted.rowCount)return;
    const old=(await c.query('SELECT observed_at,event_type,item_id,preceding_request_seq,payload FROM bb_model_execution_events WHERE attempt_id=$1 AND event_seq=$2',[intent.call_id,e.event_seq])).rows[0];
    const stable=(v:unknown):string=>JSON.stringify(v,(_k,x)=>x&&typeof x==='object'&&!Array.isArray(x)?Object.fromEntries(Object.entries(x).sort(([a],[b])=>a.localeCompare(b))):x);
    if(!old||new Date(old.observed_at).getTime()!==Date.parse(e.observed_at)||old.event_type!==e.event_type||old.item_id!==e.item_id||
      old.preceding_request_seq!==e.preceding_request_seq||digest(stable(old.payload))!==digest(stable(e.payload)))
      throw new Problem(409,'IDEMPOTENCY_CONFLICT','Execution event already contains different evidence');
  });
}
