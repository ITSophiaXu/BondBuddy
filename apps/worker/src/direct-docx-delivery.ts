import {execFile} from 'node:child_process';
import {mkdtemp,readFile,rm,writeFile} from 'node:fs/promises';
import {tmpdir} from 'node:os';
import {join,resolve} from 'node:path';
import {fileURLToPath} from 'node:url';
import {promisify} from 'node:util';
import {withPerformanceSpan} from '@bondbuddy/api/performance-trace';
import type {DirectFinancialReport} from './direct-financial-check.js';

export type DirectScopeReport={version:'direct-update-scope-v1';status:'passed'|'needs_confirmation';changed:number;problems:{code:string;message:string}[];pending:string[]};
export class DirectScopeRejected extends Error{constructor(readonly report:DirectScopeReport){super('WORD_SCOPE_REJECTED');}}
const repo=resolve(fileURLToPath(import.meta.url),'../../../..');
export type DirectPageReport={version:'direct-docx-page-v1';status:'passed'|'mismatch';baseline_pages:number;result_pages:number;
  ratio:number;minimum_ratio:number;libreoffice_version:string};

type DirectInput={tracked:Buffer;baseline:Buffer;author:string;signal?:AbortSignal;financialPlan?:Buffer;scopeInput?:Buffer;scopeRecords?:Buffer;scopeLedger?:Buffer};
type RenderResult={clean?:Buffer;pages:DirectPageReport;tracked?:Buffer;financialCheck?:DirectFinancialReport;financialAudit?:Buffer;scopeCheck?:DirectScopeReport};
export async function acceptAndRenderDirectDocx(input:DirectInput):Promise<RenderResult & {clean:Buffer}>{
  const result=await renderDirect(input,false);return {...result,clean:result.clean!};
}
export async function checkAndRenderDirectRevision(input:DirectInput):Promise<Omit<RenderResult,'clean'> & {clean?:never}>{
  const {clean,...result}=await renderDirect(input,true);return result;
}
async function renderDirect(input:DirectInput,single:boolean):Promise<RenderResult>{
  const minimum=Number(process.env.BB_DIRECT_DOCX_MIN_PAGE_RATIO??'0.7');
  if(!Number.isFinite(minimum)||minimum<=0||minimum>1)throw Error('WORD_PAGE_THRESHOLD_INVALID');
  const root=await mkdtemp(join(tmpdir(),'bb-direct-docx-'));
  try{
    const tracked=join(root,'tracked.docx'),baseline=join(root,'baseline.docx'),clean=join(root,'clean.docx');
    await Promise.all([writeFile(tracked,input.tracked),writeFile(baseline,input.baseline),...(input.financialPlan?[writeFile(join(root,'financial-plan.json'),input.financialPlan)]:[])]);
    if(input.scopeInput){await writeFile(join(root,'scope-input.json'),input.scopeInput);await writeFile(join(root,'scope-records.jsonl'),input.scopeRecords??Buffer.alloc(0));await writeFile(join(root,'scope-ledger.json'),input.scopeLedger??Buffer.from('{}'));}
    let stdout:string;
    try{({stdout}=await withPerformanceSpan('document.direct.render',{minimum_ratio:minimum},()=>promisify(execFile)(
      process.env.BONDBUDDY_WORD_PYTHON??process.env.BONDBUDDY_TEST_PYTHON??'python3',
      ['-B','-s','-m','bondbuddy_file_authoring.direct_delivery','--tracked',tracked,'--baseline',baseline,...(single?['--revision-only']:['--clean',clean]),
        '--author',input.author,'--minimum-ratio',String(minimum),...(input.scopeInput?['--scope-input',join(root,'scope-input.json'),'--scope-records',join(root,'scope-records.jsonl'),'--scope-ledger',join(root,'scope-ledger.json'),'--scope-audit',join(root,'scope-audit.json')]:[]),...(input.financialPlan?['--financial-plan',join(root,'financial-plan.json'),'--financial-audit',join(root,'financial-audit.json')]:[])],
      {cwd:repo,env:{...process.env,PYTHONPATH:join(repo,'python'),PYTHONIOENCODING:'utf-8'},timeout:660000,maxBuffer:1024*1024,signal:input.signal})));}
    catch(error){if(input.scopeInput){try{const report=JSON.parse((await readFile(join(root,'scope-audit.json'))).toString('utf8')) as DirectScopeReport;if(report.version==='direct-update-scope-v1'&&report.status==='needs_confirmation')throw new DirectScopeRejected(report);}catch(scopeError){if(scopeError instanceof DirectScopeRejected)throw scopeError;}}throw error;}
    const {pages,financialCheck,scopeCheck}=parseDirectRenderReport(stdout,minimum);
    return {...(single?{}:{clean:await readFile(clean)}),pages,scopeCheck,...(input.financialPlan?{tracked:await readFile(tracked),financialCheck,financialAudit:await readFile(join(root,'financial-audit.json'))}:{})};
  }finally{await rm(root,{recursive:true,force:true});}
}

export function parseDirectRenderReport(stdout:string,minimum:number):{pages:DirectPageReport;financialCheck?:DirectFinancialReport;scopeCheck?:DirectScopeReport}{
  const {financial_check:financialCheck,scope_check:scopeCheck,...pages}=JSON.parse(stdout.trim()) as DirectPageReport & {financial_check?:DirectFinancialReport;scope_check?:DirectScopeReport};
    if(pages.version!=='direct-docx-page-v1'||!['passed','mismatch'].includes(pages.status)||
      !Number.isInteger(pages.baseline_pages)||pages.baseline_pages<1||!Number.isInteger(pages.result_pages)||pages.result_pages<1||
      !Number.isFinite(pages.ratio)||pages.minimum_ratio!==minimum||typeof pages.libreoffice_version!=='string')
      throw Error('WORD_PAGE_REPORT_INVALID');
  if(scopeCheck&&(scopeCheck.version!=='direct-update-scope-v1'||scopeCheck.status!=='passed'||!Array.isArray(scopeCheck.pending)))throw Error('WORD_SCOPE_REPORT_INVALID');
  return {pages,financialCheck,scopeCheck};
}
