import {execFile} from 'node:child_process';
import {readFile,writeFile,rename,lstat,realpath} from 'node:fs/promises';
import {randomUUID} from 'node:crypto';
import {join,resolve} from 'node:path';
import {fileURLToPath} from 'node:url';
import {promisify} from 'node:util';
import {withPerformanceSpan} from '@bondbuddy/api/performance-trace';

const helpers=resolve(fileURLToPath(import.meta.url),'../../../../python/bondbuddy_file_authoring');

/**
 * Replace the existing first model index call, rather than parse twice.
 * With `host` (run workspace), cwd is shared/: the index goes to shared/data/ for
 * every attempt, while the locked input and the financial plan stay in host/.
 */
export async function prepareDirectFinancialWorkspace(cwd:string,python:string,signal?:AbortSignal,host?:string):Promise<void>{
  const data=JSON.parse((await readFile(join(host??cwd,'input.json'))).toString('utf8'));
  try{
    await withPerformanceSpan('direct_financial.inventory',{},()=>promisify(execFile)(
      python,['-B',join(host?helpers:cwd,'direct_batch.py'),'index','--root',cwd,
        ...(host?['--input',join(host,'input.json'),'--host-plan',join(host,'financial-plan.json')]:[])],
      {cwd,env:{...process.env,PYTHONIOENCODING:'utf-8'},timeout:300000,maxBuffer:128*1024,signal}));
  }catch(error){
    if(signal?.aborted)throw error;
    if(host)throw Error('AUTHORING_SHARED_INDEX_UNAVAILABLE',{cause:error});
    console.warn(JSON.stringify({event:'direct_financial_inventory_unavailable',
      error_class:error instanceof Error?error.name:'unknown'}));
    await writeFile(join(cwd,'scratch','.host-financial-occurrences.json'),JSON.stringify({
      version:'financial-occurrences-v1',input_hash:data.input_hash,baseline_sha256:data.baseline_sha256,
      positions:[],tables:[],source_facts:[],unresolved:['financial_inventory_unavailable']}));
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
