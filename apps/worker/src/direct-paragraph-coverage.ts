import {execFile} from 'node:child_process';
import {mkdtemp,rm,writeFile} from 'node:fs/promises';
import {tmpdir} from 'node:os';
import {join,resolve} from 'node:path';
import {fileURLToPath} from 'node:url';
import {promisify} from 'node:util';
import {withPerformanceSpan} from '@bondbuddy/api/performance-trace';

const repo=resolve(fileURLToPath(import.meta.url),'../../../..');
export type DataOnlyEditPolicy={mode:'data_only';dropped_period_ends:string[];added_period_ends:string[];target_period_ends:string[]};
export type DirectParagraphIssue={paragraph_id:string;kind:string;excerpt?:string;violations?:{kind:string;text:string}[]};
export type DirectParagraphCoverage={version:'direct-paragraph-audit-v1';source_paragraphs:number;modified:number;
  deleted:number;inserted:number;issue_total:number;removed_narrative_chars:number;issues:DirectParagraphIssue[]};

export function isDataOnlyEditPolicy(value:unknown):value is DataOnlyEditPolicy{
  const p=value as DataOnlyEditPolicy;
  return !!p&&typeof p==='object'&&p.mode==='data_only'&&
    [p.dropped_period_ends,p.added_period_ends,p.target_period_ends].every(list=>
      Array.isArray(list)&&list.every(item=>typeof item==='string'&&/^\d{4}-\d{2}(-\d{2})?$/.test(item)));
}

export async function auditDirectParagraphs(input:{baseline:Buffer;tracked:Buffer;author:string;policy:DataOnlyEditPolicy;signal?:AbortSignal}):Promise<DirectParagraphCoverage>{
  if(!isDataOnlyEditPolicy(input.policy))throw Error('WORD_PARAGRAPH_POLICY_INVALID');
  const root=await mkdtemp(join(tmpdir(),'bb-paragraph-audit-'));
  try{
    const baseline=join(root,'baseline.docx'),tracked=join(root,'tracked.docx'),policy=join(root,'policy.json');
    await Promise.all([writeFile(baseline,input.baseline),writeFile(tracked,input.tracked),
      writeFile(policy,JSON.stringify(input.policy))]);
    const {stdout}=await withPerformanceSpan('document.direct.paragraph_audit',{},()=>promisify(execFile)(
      process.env.BONDBUDDY_WORD_PYTHON??process.env.BONDBUDDY_TEST_PYTHON??'python3',
      ['-B','-s','-m','bondbuddy_file_authoring.direct_paragraph_audit','--baseline',baseline,'--tracked',tracked,
        '--author',input.author,'--policy',policy],
      {cwd:repo,env:{...process.env,PYTHONPATH:join(repo,'python'),PYTHONIOENCODING:'utf-8'},timeout:120000,maxBuffer:4*1024*1024,signal:input.signal}));
    const result=JSON.parse(stdout.trim()) as DirectParagraphCoverage;
    if(result.version!=='direct-paragraph-audit-v1'||!Number.isInteger(result.source_paragraphs)||
      !Number.isInteger(result.issue_total)||!Array.isArray(result.issues)||result.issues.length>result.issue_total)
      throw Error('WORD_PARAGRAPH_AUDIT_INVALID');
    return result;
  }finally{await rm(root,{recursive:true,force:true});}
}
