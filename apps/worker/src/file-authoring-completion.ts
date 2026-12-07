// Fixed read-only authoring hooks for the pinned Codex CLI. Stop checks
// required file availability, not content quality or layout. Never writes a
// journal, invents no_changes, executes model text, or starts another CLI.
import { createHash } from 'node:crypto';
import { lstat, readFile, realpath } from 'node:fs/promises';
import { join, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import { SESSION_START_COMMAND, SESSION_START_TIMEOUT } from './file-authoring-session-start.js';

import {fullDirectInventory} from './direct-host-stage.js';

export const COMPLETION_COMMAND = '/usr/local/bin/node /app/apps/worker/dist/file-authoring-completion.js';
export function fileCompletionArgs(direct = false): string[] {
  // Codex normalizes each event handler independently before hashing sorted JSON.
  // Both application-owned handlers must be trusted; never bypass hook trust.
  const trusted=(event:string,command:string,timeout:number)=>{
    const identity={event_name:event,hooks:[{async:false,command,timeout,type:'command'}]};
    const hash='sha256:'+createHash('sha256').update(JSON.stringify(identity)).digest('hex');
    const source=(process.platform==='win32'?'C:\\<session-flags>\\config.toml:':'/<session-flags>/config.toml:')+event+':0:0';
    return JSON.stringify(source)+'={trusted_hash='+JSON.stringify(hash)+'}';
  };
  const handler=(command:string,timeout:number)=>'{hooks=[{type="command",command='+JSON.stringify(command)+',timeout='+timeout+'}]}';
  const stop = direct ? COMPLETION_COMMAND + ' --mode=direct' : COMPLETION_COMMAND;
  return ['--enable','hooks','-c','hooks={Stop=['+handler(stop,10)+'],SessionStart=['+handler(SESSION_START_COMMAND,SESSION_START_TIMEOUT)+'],state={'
    +trusted('stop',stop,10)+','+trusted('session_start',SESSION_START_COMMAND,SESSION_START_TIMEOUT)+'}}'];
}

async function available(root: string, name: string, max: number) {
  const path = resolve(root, name);
  try {
    const s = await lstat(path);
    return s.isFile() && !s.isSymbolicLink() && s.nlink === 1 && s.size > 0 && s.size <= max && await realpath(path) === path;
  } catch { return false; }
}

export async function completionFeedback(root: string, continued: boolean, direct = false): Promise<Record<string, unknown>> {
  // One in-process correction only. A persistent failure stays a failure; do not
  // force an infinite completion loop or change the existing authoring deadline.
  if (continued) return {};
  if (!await available(root, 'input.json', 32 * 1024 * 1024)) return {};
  const input = JSON.parse(await readFile(join(root, 'input.json'), 'utf8'));
  if (input.version !== 'codex-file-input-v1') return {};
  const controlled = input.format_tools?.version === 'controlled-docx-v1';
  const missing = [];
  const required = direct ? ['tracked.docx', 'delivery.md'] : controlled ? ['operations.json'] : ['tracked.docx', 'clean.docx'];
  for (const name of required) {
    const maxBytes = name === 'delivery.md' ? 256 * 1024 : (controlled ? 32 : 100) * 1024 * 1024;
    if (!await available(root, `output/${name}`, maxBytes)) missing.push(name);
  }
  if (!missing.length && direct && await available(root,'scratch/update-inventory.json',32*1024*1024)
      && await available(root,'scratch/worklist-state.json',32*1024*1024)) {
    const inventory=await fullDirectInventory(root);
    const state=JSON.parse(await readFile(join(root,'scratch/worklist-state.json'),'utf8'));
    const unresolved=inventory.items.filter((i:{id:string;type:string})=>i.type!=='protected_section'&&!Object.hasOwn(state.items,i.id));
    if(unresolved.length){
      const clock=await available(root,'scratch/.clock',4096)?JSON.parse(await readFile(join(root,'scratch/.clock'),'utf8')):null;
      const wrapping=clock && Date.parse(clock.wrapup_at)<=Date.now();
      return {decision:'block',reason:'BB_DIRECT_WORKLIST_INCOMPLETE：'+unresolved.length+
        ' 项未给出去向。'+unresolved.slice(0,20).map((i:{id:string})=>i.id).join('、')+
        (wrapping?'。已到收尾时间，请完成已开始的组，用 decide --rest pending --reason 记录其余事项。':'。请按证据完成编辑，或用 decide 逐项记录尚缺的材料。')};
    }
  }
  if (!missing.length) return {};
  return { decision: 'block', reason: `BB_AUTHORING_OUTPUT_INCOMPLETE：必需交付文件 ${missing.join('、')} 尚未实际保存。本次执行尚未完成，请在当前工作目录继续已有工作，排查工具错误并保存实际成果。${direct ? '保存 output/tracked.docx 和 output/delivery.md。' : controlled ? '阅读 fixed-edit.md，使用固定编辑工具分批 apply 将有依据的修改写入 output/operations.json；不要以任意 Word 文件替代操作日志，不得用空日志或 no_changes 跳过应完成的更新。' : '实际写出 output/tracked.docx 和 output/clean.docx；不得以旧原稿或空模板冒充更新结果。'}保留 scratch/工作记录.md，准确记录仍无法完成的事项。不能完成时如实说明，不要声称交付成功。` };
}

if (process.argv[1] && resolve(process.argv[1]) === fileURLToPath(import.meta.url)) {
  let text = '';
  for await (const chunk of process.stdin) { text += chunk; if (Buffer.byteLength(text) > 1024 * 1024) process.exit(1); }
  try { console.log(JSON.stringify(await completionFeedback(process.cwd(), JSON.parse(text).stop_hook_active === true, process.argv.includes('--mode=direct')))); }
  catch { console.log('{}'); } // Collector remains authoritative even if the hook cannot inspect.
}
