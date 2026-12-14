import {execFile} from 'node:child_process';
import {mkdtemp,rm,writeFile} from 'node:fs/promises';
import {tmpdir} from 'node:os';
import {join,resolve} from 'node:path';
import {fileURLToPath} from 'node:url';
import {promisify} from 'node:util';
import {withPerformanceSpan} from '@bondbuddy/api/performance-trace';

const repo=resolve(fileURLToPath(import.meta.url),'../../../..');
export type DeletedSourceTable={source_table_id:string;source_table_index:number;section:string;rows:number;header:string[];sample:string[]};
export type DirectTableCoverage={version:'direct-table-audit-v1';source_tables:number;retained_source_tables:number;
  deleted_source_tables:DeletedSourceTable[];inserted_tables:number;accepted_tables:number;ledger_version:string|null;
  reviewed_deletions:number;issues:{source_table_id:string;reason:string}[]};

export async function auditDirectTables(input:{baseline:Buffer;tracked:Buffer;author:string;ledger?:Buffer;signal?:AbortSignal;validationRoot?:string;baselinePath?:string}):Promise<DirectTableCoverage>{
  const root=await mkdtemp(join(input.validationRoot??tmpdir(),'bb-table-audit-'));
  try{
    const baseline=input.baselinePath??join(root,'baseline.docx'),tracked=join(root,'tracked.docx'),ledger=join(root,'ledger.json');
    let checkedLedger:Buffer|undefined;
    try {if(input.ledger){const parsed=JSON.parse(input.ledger.toString('utf8'));if(parsed&&typeof parsed==='object')checkedLedger=input.ledger;}} catch { /* malformed assertions are treated as missing */ }
    await Promise.all([...(input.baselinePath?[]:[writeFile(baseline,input.baseline)]),writeFile(tracked,input.tracked),...(checkedLedger?[writeFile(ledger,checkedLedger)]:[])]);
    const {stdout}=await withPerformanceSpan('document.direct.table_audit',{},()=>promisify(execFile)(
      process.env.BONDBUDDY_WORD_PYTHON??process.env.BONDBUDDY_TEST_PYTHON??'python3',
      ['-B','-s','-m','bondbuddy_file_authoring.direct_table_audit','--baseline',baseline,'--tracked',tracked,
        '--author',input.author,...(checkedLedger?['--ledger',ledger]:[])],
      {cwd:repo,env:{...process.env,PYTHONPATH:join(repo,'python'),PYTHONIOENCODING:'utf-8'},timeout:120000,maxBuffer:4*1024*1024,signal:input.signal}));
    const result=JSON.parse(stdout.trim()) as DirectTableCoverage;
    if(result.version!=='direct-table-audit-v1'||!Number.isInteger(result.source_tables)||
      !Array.isArray(result.deleted_source_tables)||!Array.isArray(result.issues)||
      result.retained_source_tables+result.deleted_source_tables.length!==result.source_tables)
      throw Error('WORD_TABLE_AUDIT_INVALID');
    return result;
  }finally{await rm(root,{recursive:true,force:true});}
}
