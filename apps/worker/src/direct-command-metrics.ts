import { randomUUID } from 'node:crypto';
import { lstat, realpath, rename, rm, writeFile } from 'node:fs/promises';
import { join, resolve } from 'node:path';
import { readFormatFile, FORMAT_JSON_MAX } from './file-authoring-format.js';

import type { DirectDocxCommandWindow as Window } from '@bondbuddy/contracts';
const selectors = ['next-batch','material','table','section','loc','item'];
const positionalOptions = new Set(['--root','--terms','--per-term','--plan','--plans','--post',
  '--item','--table','--section','--loc','--material','--sheet','--cursor','--max-items','--file','--rest','--reason']);

/** Strip heredoc bodies so command examples printed or written inside them never count as commits. */
export function directCommandCategory(command:unknown) {
  if(typeof command!=='string')return 'other';
  const body=command.replace(/^(?:\S*\/)?(?:bash|sh|zsh)\s+-[a-z]*c\s+(['"])([\s\S]*)\1$/, '$2');
  const lines:string[]=[];
  let end:string|undefined;
  for(const line of body.split('\n')){
    if(end){if(line.trim()===end)end=undefined;continue;}
    lines.push(line);
    end=line.match(/<<-?\s*['"]?([A-Za-z_]\w*)['"]?/)?.[1];
  }
  const shell=lines.join('\n');
  const call=/(?:^\s*|[;&|\n]\s*|\b(?:do|then)\s+)(?:[\w/.-]*\/)?python[\d.]*\s+(?:(?:-[BEsIuOSqv]+|-[XW]\s*[^\s;&|]+)\s+)*(?:(?:[\w/.-]*\/)?direct_batch\.py|-m\s+bondbuddy_file_authoring\.direct_batch)(?=\s|$)(?:\s+([^;&|\n]*))?/.exec(shell);
  if(call){
    const args=(call[1]??'').match(/(?:[^\s'"\\]+|\\.|'[^']*'|"(?:\\.|[^"\\])*")+/g)??[];
    const flags=new Set<string>();
    let action:string|undefined;
    for(let i=0;i<args.length;i++){
      const token=args[i]!.replace(/^(['"])([\s\S]*)\1$/, '$2');
      if(!token.startsWith('-')){action??=token;continue;}
      const name=token.split('=',1)[0]!;
      flags.add(name);
      if(positionalOptions.has(name)&&!token.includes('='))i++;
    }
    if(flags.has('--help')||flags.has('-h'))return 'bb_help';
    if(action==='read'){
      const selector=selectors.find(x=>flags.has('--'+x));
      return 'bb_read:'+(selector??'unknown').replace('-','_');
    }
    if(action==='apply'&&flags.has('--dry-run'))return 'bb_dry_run';
    if(['apply','decide','status','check','search','index'].includes(action??''))return 'bb_'+action;
  }
  if(/(?:^|[;&|\n]\s*|\b(?:do|then)\s+)(?:[\w/.-]*\/)?(?:sed|cat|head|tail|less|grep|rg|awk)(?=\s|$)/.test(shell) ||
     /\bpython[\d.]*\s+(?:-c\b|-?\s*<<)/.test(shell)&&/\.(?:docx|xlsx|json)\b/i.test(body)&&
     /\b(?:open|read_text|read_bytes|load_workbook|Document|ZipFile)\s*\(/.test(body))return 'raw_read';
  return 'other';
}

function openWindow(index:number,at:string):Window {
  return {index,started_at:at,ended_at:at,compaction_ms:0,counts:{},output_bytes:{},successful_commits:0,
    recovery_commands:0,recovery_bytes:0,resumed:false,commands:[]};
}

export class DirectCommandMetrics {
  readonly windows:Window[];
  private rawReads=0;
  private bbReads=0;
  private writing:Promise<void>=Promise.resolve();
  constructor(private readonly cwd?:string, at=new Date().toISOString()) {
    this.windows=[openWindow(1,at)];
    if(cwd)this.writing=this.restoreCounters(cwd).catch(()=>undefined);
  }
  private async restoreCounters(cwd:string) {
    const metrics=JSON.parse((await readFormatFile(cwd,'scratch/.metrics.json',1024)).toString('utf8'));
    const state=await readFormatFile(cwd,'scratch/worklist-state.json',FORMAT_JSON_MAX)
      .catch((e:NodeJS.ErrnoException)=>{if(e.code==='ENOENT')return null;throw e;});
    const last=state?JSON.parse(state.toString('utf8')).last_commit_at:null;
    const updated=Date.parse(metrics.updated_at);
    if(!Number.isFinite(updated) || last && Date.parse(last)>=updated)return;
    if(Number.isSafeInteger(metrics.raw_reads)&&metrics.raw_reads>=0)this.rawReads=metrics.raw_reads;
    if(Number.isSafeInteger(metrics.bb_reads)&&metrics.bb_reads>=0)this.bbReads=metrics.bb_reads;
  }
  private get current() {return this.windows[this.windows.length-1]!;}
  compact(duration:number, end=new Date().toISOString()) {
    this.current.ended_at=end;
    this.current.compaction_ms=duration;
    this.windows.push(openWindow(this.windows.length+1,end));
  }
  record(item:Record<string,unknown>,bytes:number,at=new Date().toISOString()) {
    const cmd=item.type==='command_execution';
    const mcp=item.type==='mcp_tool_call' && item.server==='bb_continuation' && item.tool==='status';
    if(!cmd&&!mcp)return;
    const category=mcp?'bb_status':directCommandCategory(item.command);
    const code=cmd&&typeof item.exit_code==='number'?item.exit_code:mcp&&!item.error?0:null;
    const w=this.current;
    w.commands.push({at,category,exit_code:code,output_bytes:bytes,window:w.index});
    w.counts[category]=(w.counts[category]??0)+1;
    w.output_bytes[category]=(w.output_bytes[category]??0)+bytes;
    const commit=(category==='bb_apply'||category==='bb_decide')&&code===0;
    const resuming=['bb_read:next_batch','bb_dry_run','bb_apply','bb_decide'].includes(category);
    if(!w.resumed && !resuming){w.recovery_commands++;w.recovery_bytes+=bytes;}
    if(resuming)w.resumed=true;
    if(commit)w.successful_commits++;
    const raw=category==='raw_read', batch=category.startsWith('bb_read:')||category==='bb_search';
    if(this.cwd && (commit||raw||batch)){
      const scratch=resolve(this.cwd,'scratch');
      this.writing=this.writing.then(async()=>{
        if(commit){this.rawReads=0;this.bbReads=0;}
        else if(raw)this.rawReads++;
        else this.bbReads++;
        if(await realpath(scratch)!==scratch || !(await lstat(scratch)).isDirectory())return;
        const value=JSON.stringify({raw_reads:this.rawReads,bb_reads:this.bbReads,updated_at:at});
        const tmp=join(scratch,'.metrics-'+randomUUID()+'.tmp');
        await writeFile(tmp,value,{flag:'wx',mode:0o600});
        try {await rename(tmp,join(scratch,'.metrics.json'));} finally {await rm(tmp,{force:true});}
      }).catch(()=>undefined);
    }
  }
  snapshot(at=new Date().toISOString()) {this.current.ended_at=at;return this.windows;}
  flushed() {return this.writing;}
}
