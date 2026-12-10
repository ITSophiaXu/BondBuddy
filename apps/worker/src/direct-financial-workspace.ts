import {execFile} from 'node:child_process';
import {readFile,writeFile,rename,lstat,realpath} from 'node:fs/promises';
import {randomUUID} from 'node:crypto';
import {join,resolve} from 'node:path';
import {promisify} from 'node:util';
import {withPerformanceSpan} from '@bondbuddy/api/performance-trace';

/** A technical failure must never become a valid, empty denominator. A genuinely
 * nonfinancial original may still produce an explicitly valid empty inventory. */
export function validFrozenFinancialPlan(value:unknown,input:{input_hash?:unknown;baseline_sha256?:unknown}):boolean{
  if(!value||typeof value!=='object')return false;
  const plan=value as Record<string,unknown>;
  return ['financial-occurrences-v1','financial-occurrences-v2'].includes(String(plan.version))
    &&plan.input_hash===input.input_hash&&plan.baseline_sha256===input.baseline_sha256
    &&Array.isArray(plan.positions)&&Array.isArray(plan.tables)&&Array.isArray(plan.source_facts)
    &&Array.isArray(plan.unresolved)&&!plan.unresolved.includes('financial_inventory_unavailable');
}

/** Replace the existing first model index call, rather than parse twice. */
export async function prepareDirectFinancialWorkspace(cwd:string,python:string,signal?:AbortSignal):Promise<void>{
  const data=JSON.parse((await readFile(join(cwd,'input.json'))).toString('utf8'));
  try{
    await withPerformanceSpan('direct_financial.inventory',{},()=>promisify(execFile)(
      python,[join(cwd,'direct_batch.py'),'index','--root',cwd],
      {cwd,env:{...process.env,PYTHONIOENCODING:'utf-8'},timeout:300000,maxBuffer:128*1024,signal}));
    const path=join(cwd,'scratch/.host-financial-occurrences.json'),stat=await lstat(path);
    if(!stat.isFile()||stat.isSymbolicLink()||stat.nlink!==1||stat.size<1||stat.size>64*1024*1024
      ||await realpath(path)!==resolve(path))throw Error('WORD_OUTPUT_UNSAFE');
    if(!validFrozenFinancialPlan(JSON.parse(await readFile(path,'utf8')),data))throw Error('INPUT_REVISION_CONFLICT');
  }catch(error){
    if(!signal?.aborted)console.warn(JSON.stringify({event:'direct_financial_inventory_unavailable',
      error_class:error instanceof Error?error.name:'unknown'}));
    // Preserve the host error and abort preparation before any provider send.
    throw error;
  }
}

// The model may edit scratch files. Keep the trusted pre-generation bytes in
// host memory and restore them before the host hashes a recovery snapshot.
export async function freezeFinancialPlanForRecovery(cwd:string,plan:Buffer):Promise<void>{
  const dir=join(cwd,'scratch'),stat=await lstat(dir);
  if(!stat.isDirectory()||stat.isSymbolicLink()||await realpath(dir)!==resolve(dir))throw Error('AUTHORING_RECOVERY_UNSAFE');
  const temporary=join(dir,'financial-plan-'+randomUUID()+'.tmp');
  await writeFile(temporary,plan,{flag:'wx',mode:0o600});
  await rename(temporary,join(dir,'.host-financial-occurrences.json'));
}
