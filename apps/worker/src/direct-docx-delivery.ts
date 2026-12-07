import {execFile} from 'node:child_process';
import {mkdtemp,readFile,rm,writeFile} from 'node:fs/promises';
import {tmpdir} from 'node:os';
import {join,resolve} from 'node:path';
import {fileURLToPath} from 'node:url';
import {promisify} from 'node:util';
import {createHash} from 'node:crypto';
import {withPerformanceSpan} from '@bondbuddy/api/performance-trace';
import type {DirectFinancialReport,OriginalFinancialSources} from './direct-financial-check.js';

const repo=resolve(fileURLToPath(import.meta.url),'../../../..');
export type DirectPageReport={version:'direct-docx-page-v1';status:'passed'|'mismatch';baseline_pages:number;result_pages:number;
  ratio:number;minimum_ratio:number;libreoffice_version:string};

type DirectInput={tracked:Buffer;baseline:Buffer;author:string;signal?:AbortSignal;financialPlan?:Buffer;financialSources?:OriginalFinancialSources};
type RenderResult={clean?:Buffer;pages:DirectPageReport;tracked?:Buffer;financialCheck?:DirectFinancialReport;financialAudit?:Buffer};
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
    if(input.financialSources){
      const materials=[];
      for(const [i,source] of input.financialSources.materials.entries()){
        const suffix=source.name.endsWith('.xlsx')?'.xlsx':'.docx',path=`original-${i}${suffix}`;
        await writeFile(join(root,path),source.content,{flag:'wx',mode:0o600});
        materials.push({path,sha256:createHash('sha256').update(source.content).digest('hex')});
      }
      await writeFile(join(root,'financial-sources.json'),JSON.stringify({issuer_name:input.financialSources.issuer_name,
        baseline_periods:input.financialSources.baseline_periods,unchecked:input.financialSources.unchecked,materials}));
    }
    const {stdout}=await withPerformanceSpan('document.direct.render',{minimum_ratio:minimum},()=>promisify(execFile)(
      process.env.BONDBUDDY_WORD_PYTHON??process.env.BONDBUDDY_TEST_PYTHON??'python3',
      ['-B','-s','-m','bondbuddy_file_authoring.direct_delivery','--tracked',tracked,'--baseline',baseline,...(single?['--revision-only']:['--clean',clean]),
        '--author',input.author,'--minimum-ratio',String(minimum),...(input.financialPlan?['--financial-plan',join(root,'financial-plan.json'),'--financial-audit',join(root,'financial-audit.json')]:[]),
        ...(input.financialSources?['--financial-sources',join(root,'financial-sources.json')]:[])],
      {cwd:repo,env:{...process.env,PYTHONPATH:join(repo,'python'),PYTHONIOENCODING:'utf-8'},timeout:660000,maxBuffer:64*1024*1024,signal:input.signal}));
    const {pages,financialCheck}=parseDirectRenderReport(stdout,minimum);
    return {...(single?{}:{clean:await readFile(clean)}),pages,...(input.financialPlan?{tracked:await readFile(tracked),financialCheck,financialAudit:await readFile(join(root,'financial-audit.json'))}:{})};
  }finally{await rm(root,{recursive:true,force:true});}
}

export function parseDirectRenderReport(stdout:string,minimum:number):{pages:DirectPageReport;financialCheck?:DirectFinancialReport}{
  const raw=JSON.parse(stdout.trim());
  const {financial_check:financialCheck,...legacy}=raw as DirectPageReport & {financial_check?:DirectFinancialReport};
  const pages=raw.version==='direct-docx-delivery-v2'?raw.page_check as DirectPageReport:legacy;
    if(pages.version!=='direct-docx-page-v1'||!['passed','mismatch'].includes(pages.status)||
      !Number.isInteger(pages.baseline_pages)||pages.baseline_pages<1||!Number.isInteger(pages.result_pages)||pages.result_pages<1||
      !Number.isFinite(pages.ratio)||pages.minimum_ratio!==minimum||typeof pages.libreoffice_version!=='string')
      throw Error('WORD_PAGE_REPORT_INVALID');
  return {pages,financialCheck};
}
