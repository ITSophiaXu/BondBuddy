import {createHash} from 'node:crypto';
import type {ModelExecutionEvent} from '@bondbuddy/api/model-execution-events';
const hash=(v:string)=>createHash('sha256').update(v).digest('hex');
const object=(x:unknown):Record<string,unknown>|null=>x!==null&&typeof x==='object'&&!Array.isArray(x)?x as Record<string,unknown>:null;
const id=(x:unknown):x is string=>typeof x==='string'&&/^[A-Za-z0-9_-]{1,128}$/.test(x);
const progress=new Set(['read_materials','read_knowledge','analyze','write_document','check_document','prepare_download']);

/** Summary/fingerprints only. Never copies inline scripts, tool output, messages or reasoning text. */
export function projectExecutionEvent(event:Record<string,unknown>,seq:number,preceding:number|null,now=new Date().toISOString()):ModelExecutionEvent|null {
  const item=object(event.item);if(!item||!id(item.id))return null;
  if(!['item.started','item.completed'].includes(String(event.type)))return null;
  const payload:Record<string,unknown>={item_type:item.type};
  let type=event.type as ModelExecutionEvent['event_type'];
  if(item.type==='agent_message') {
    if(event.type!=='item.completed'||typeof item.text!=='string')return null;
    const m=/^BB_PROGRESS:([a-z_]+)(?:\s*\||$)/.exec(item.text.trim());if(!m||!progress.has(m[1]))return null;
    payload.stage=m[1];payload.stage_basis='model_reported';type='progress';
  } else if(item.type==='command_execution') {
    const c=typeof item.command==='string'?item.command:'';
    const normalized=c.replace(/[0-9a-f]{8}-[0-9a-f-]{27,}/g,'<UUID>').replace(/attempt-[A-Za-z0-9]+/g,'attempt-<ID>').replace(/\b[0-9a-f]{64}\b/g,'<HASH>').replace(/\s+/g,' ').trim();
    const exe=/(?:^|[\s'"])(python3?|cat|sed|head|tail|ls|find|rg|grep|node|wc|unzip|zip)(?:\s|$)/.exec(c)?.[1]??'shell';
    const targets=[...new Set(c.match(/(?:materials|knowledge|scratch|output|\/app\/python|\/opt\/bondbuddy)\/[A-Za-z0-9_\u4e00-\u9fff./-]{1,180}|\binput\.json\b|\btask\.md\b|\bfixed-edit\.md\b/g)??[])].slice(0,12);
    const ranges=[...c.matchAll(/(?:sed\s+-n\s+['"]?)([0-9]+,[0-9]+)p|\[([0-9]+:[0-9]+)\]/g)].map(m=>m[1]??m[2]).slice(0,8);
    Object.assign(payload,{command_sha256:hash(c),normalized_command_sha256:hash(normalized),command_summary:exe,
      targets,ranges,reference_tags:[...new Set(targets.map(p=>p==='input.json'?'input':p.startsWith('/app/python')||p.startsWith('/opt/bondbuddy')?'sourcecode':p.split('/')[0]))],exit_code:Number.isSafeInteger(item.exit_code)?item.exit_code:null});
    if(typeof item.aggregated_output==='string'){
      payload.output_bytes=Buffer.byteLength(item.aggregated_output);payload.output_sha256=hash(item.aggregated_output);payload.output_scope='retained_tool_output';
      payload.error_codes=[...new Set(item.aggregated_output.match(/(?:AUTHORING_)?CONTINUATION_[A-Z_]{1,50}|\bWORD_[A-Z_]{1,50}|\b(?:ModuleNotFoundError|FileNotFoundError|SyntaxError|NameError)\b/g)??[])].slice(0,8);
      if(/command not found|No such file or directory/.test(item.aggregated_output))payload.command_missing=true;
    }
  } else if(item.type==='mcp_tool_call') {
    if(!['bb_continuation','bb_images'].includes(String(item.server)))return null;
    payload.server=item.server;payload.tool=['status','checkpoint','view_image'].includes(String(item.tool))?item.tool:'other';
    const result=object(item.result);const content=Array.isArray(result?.content)?result.content:[];const statuses:string[]=[],errors:string[]=[];
    for(const part of content){const b=object(part);if(typeof b?.text!=='string')continue;
      errors.push(...(b.text.match(/(?:AUTHORING_)?CONTINUATION_[A-Z_]{1,50}|WORD_[A-Z_]{1,50}/g)??[]));
      try{const x=object(JSON.parse(b.text));if(x){
        if(['current','stale','missing','failed','invalid'].includes(String(x.status)))statuses.push(String(x.status));
        const p=object(x.progress);if(p){payload.checkpoint_progress_sha256=hash(JSON.stringify(p));
          if(typeof p.phase==='string'&&/^[a-z_]{1,32}$/.test(p.phase))payload.checkpoint_phase=p.phase;
          if(typeof p.next_action==='string')payload.checkpoint_next_action_sha256=hash(p.next_action);}
        if(typeof x.snapshot_current==='boolean')payload.checkpoint_snapshot_current=x.snapshot_current;
        if(typeof x.input_sha256==='string'&&/^[a-f0-9]{64}$/.test(x.input_sha256))payload.checkpoint_input_sha256=x.input_sha256;
      }}catch{/* no raw content */}}
    payload.checkpoint_statuses=[...new Set(statuses)];payload.error_codes=[...new Set(errors)].slice(0,8);
  } else if(item.type==='file_change') {
    payload.paths=(Array.isArray(item.changes)?item.changes:[]).flatMap(x=>{const c=object(x);return typeof c?.path==='string'&&/^(?:scratch|output)\/[A-Za-z0-9_\u4e00-\u9fff./-]{1,180}$/.test(c.path)?[c.path]:[];}).slice(0,12);
  } else return null;
  payload.status=['completed','failed','in_progress','error'].includes(String(item.status))?item.status:'unknown';
  return {event_seq:seq,observed_at:now,event_type:type,item_id:item.id,preceding_request_seq:preceding,payload};
}
