import { readFileSync } from 'node:fs';
import { createHash } from 'node:crypto';
import { pathToFileURL } from 'node:url';
const hash = text => createHash('sha256').update(text).digest('hex');

// Reads existing private traces only. No provider, storage or production connection.
export function summarizeCodexExecution(text) {
  const completed=new Map(),types={},tools={},commandGroups=new Map(),requests=new Map();
  let turns=0,errors=0,summary=null;
  for(const line of text.split(/\r?\n/)) {
    let e;try{e=JSON.parse(line);}catch{continue;}
    if(!e || typeof e!=='object')continue;
    if(e.type==='turn.completed')turns++;
    if(['turn.failed','error'].includes(e.type))errors++;
    if(e.type==='item.completed' && e.item && typeof e.item.id==='string')completed.set(e.item.id,e.item);
    if(e.event==='request' && Number.isSafeInteger(e.seq))requests.set(e.seq,e);
    if(e.event==='summary' && e.kind==='model_gateway')summary=e;
  }
  for(const item of completed.values()) {
    const type=typeof item.type==='string'?item.type:'unknown';types[type]=(types[type]??0)+1;
    if(type==='mcp_tool_call') {
      const key=[item.server,item.tool,item.status].join('/');tools[key]=(tools[key]??0)+1;
    }
    if(type==='command_execution' && typeof item.command==='string') {
      const key=hash(item.command),group=commandGroups.get(key)??{command_sha256:key,items:[],failures:0};
      group.items.push(item.id);if(item.status==='failed'||(Number.isInteger(item.exit_code)&&item.exit_code!==0))group.failures++;commandGroups.set(key,group);
    }
  }
  return {version:'codex-execution-comparison-v1',log_sha256:hash(text),completed_turns:turns,error_events:errors,
    completed_items:completed.size,item_types:types,mcp_tools:tools,
    repeated_exact_commands:[...commandGroups.values()].filter(g=>g.items.length>1).sort((a,b)=>b.items.length-a.items.length),
    model_http_requests:summary?.requests??requests.size,
    recorded_request_durations_ms:[...requests.values()].reduce((s,e)=>s+(Number(e.duration_ms)||0),0),
    evidence_scope:'Counts reflect retained events only. A capped or incomplete log undercounts. Exact-command repeats do not alone prove a loop. Command text, material output and model reasoning are not copied into this summary.'};
}
if(process.argv[1] && import.meta.url===pathToFileURL(process.argv[1]).href) {
  if(process.argv.length!==4)throw Error('Usage: node scripts/diagnostics/compare-codex-execution.mjs left.exec.log right.exec.log');
  const [left,right]=process.argv.slice(2).map(p=>summarizeCodexExecution(readFileSync(p,'utf8')));
  process.stdout.write(JSON.stringify({left,right},null,2)+'\n');
}
