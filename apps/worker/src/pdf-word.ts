import { PDF_WORD_ELECTRONIC_ONLY } from '@bondbuddy/contracts';
import {execFile} from 'node:child_process';
import {promisify} from 'node:util';
import {mkdtemp,readFile,writeFile,rm,stat} from 'node:fs/promises';
import {tmpdir} from 'node:os';
import {join} from 'node:path';
import {fileURLToPath} from 'node:url';
import {createHash,randomUUID} from 'node:crypto';
import type {Pool} from 'pg';
import {PDF_WORD_VERSION,PDF_WORD_MAX_BYTES} from '@bondbuddy/contracts';
import {readBlobToFile,putBlobFile,type PrivateBlobs} from '@bondbuddy/api/data';
import {pdfWordMaxPages} from '@bondbuddy/api/pdf-word';
import {recognizePdfPage} from './deepseek-ocr-client.js';

const execute=promisify(execFile),script=fileURLToPath(new URL('../../../python/bondbuddy_pdf_word.py',import.meta.url));
const hash=(b:Buffer|string)=>createHash('sha256').update(b).digest('hex');
const MAX_JSON=16*1024*1024;
type Options={pool:Pool;blobs:PrivateBlobs;signal?:AbortSignal;env?:NodeJS.ProcessEnv;fetcher?:typeof fetch;python?:(args:string[])=>Promise<void>};
/** Injectable only for offline tests. Production Python receives no model credentials. */
function runner(o:Options){return o.python??(async(args:string[])=>{const env=o.env??process.env;await execute(env.BB_PDF_WORD_PYTHON??env.BONDBUDDY_WORD_PYTHON??'python3',[script,...args],{timeout:180000,maxBuffer:16384,windowsHide:true,signal:o.signal,env:{PATH:env.PATH,SystemRoot:env.SystemRoot,TEMP:env.TEMP,TMP:env.TMP,PYTHONIOENCODING:'utf-8'}});});}
async function json(path:string){const s=await stat(path);if(s.size>MAX_JSON)throw Error('PDF_WORD_LAYOUT_LIMIT');return JSON.parse(await readFile(path,'utf8'));}
async function saveJson(blobs:PrivateBlobs,key:string,value:unknown){const bytes=Buffer.from(JSON.stringify(value));if(bytes.length>MAX_JSON)throw Error('PDF_WORD_LAYOUT_LIMIT');await blobs.put(key,bytes,'application/json');const check=await blobs.getIfExistsBounded(key,MAX_JSON);if(!check?.equals(bytes))throw Error('PDF_WORD_STORAGE_UNCONFIRMED');return hash(bytes);}

export async function runPdfWordOnce(o:Options):Promise<'idle'|'completed'|'partial'|'failed'|'uncertain'|'cancelled'|'stopped'>{
 const env=o.env??process.env;if(env.BB_PDF_WORD_ENABLED!=='1')return 'idle';
 const token=randomUUID();
 const j=(await o.pool.query(`UPDATE bb_pdf_word_jobs SET state='processing',lease_token=$1,lease_until=now()+interval '60 seconds',updated_at=now()
 WHERE id=(SELECT id FROM bb_pdf_word_jobs WHERE expires_at>now() AND version=$2 AND (NOT billing_required OR EXISTS(SELECT 1 FROM bb_credit_reservations res WHERE res.owner_user_id=bb_pdf_word_jobs.owner_user_id AND res.pdf_word_id=bb_pdf_word_jobs.id AND res.state='held' AND res.billing_policy='pdf_word_pages_v1')) AND EXISTS(SELECT 1 FROM bb_users u WHERE u.id=owner_user_id AND u.status='active') AND (state='queued' OR state='processing' AND lease_until<now()) ORDER BY created_at,id FOR UPDATE SKIP LOCKED LIMIT 1) RETURNING *`,[token,PDF_WORD_VERSION])).rows[0];
 if(!j)return 'idle';
 let lost=false,directory:string|undefined;
 const active=async()=>{o.signal?.throwIfAborted();if(lost)throw Error('PDF_WORD_LEASE_LOST');const ok=await o.pool.query("UPDATE bb_pdf_word_jobs SET lease_until=now()+interval '60 seconds' WHERE owner_user_id=$1 AND id=$2 AND state='processing' AND lease_token=$3 AND lease_until>now() AND expires_at>now()",[j.owner_user_id,j.id,token]);if(!ok.rowCount){lost=true;throw Error('PDF_WORD_LEASE_LOST');}};
 const heartbeat=setInterval(()=>{void active().catch(()=>{lost=true;});},15000);
 const finish=async(state:string,error:string|null,failed:number[]=[])=>{
  const updated=await o.pool.query("UPDATE bb_pdf_word_jobs SET state=$4,error_code=$5,failed_pages=$6,lease_token=NULL,lease_until=NULL,updated_at=now() WHERE owner_user_id=$1 AND id=$2 AND state='processing' AND lease_token=$3 AND lease_until>now()",[j.owner_user_id,j.id,token,state,error,failed]);
  if(!updated.rowCount)throw Error('PDF_WORD_LEASE_LOST');
 };
 try{
  directory=await mkdtemp(join(tmpdir(),'bb-pdf-word-'));const source=join(directory,'source.pdf'),python=runner(o);
  const proof=await readBlobToFile(o.blobs,j.source_key,source,PDF_WORD_MAX_BYTES);
  if(!proof||proof.sha256!==j.source_sha256.trim()||proof.byteSize!==Number(j.source_bytes))throw Error('PDF_WORD_SOURCE_CHANGED');
  const index=join(directory,'index.json');await python(['inspect',source,index,String(pdfWordMaxPages())]);
  const info=await json(index);if(info.version!==PDF_WORD_VERSION||!Number.isInteger(info.page_count)||info.page_count<1||info.page_count>pdfWordMaxPages())throw Error('PDF_WORD_PAGE_LIMIT');
  if(j.billing_required&&j.page_count!==info.page_count)throw Error('PDF_WORD_QUOTE_PAGE_MISMATCH');
  await active();await o.pool.query('UPDATE bb_pdf_word_jobs SET page_count=$4 WHERE owner_user_id=$1 AND id=$2 AND lease_token=$3',[j.owner_user_id,j.id,token,info.page_count]);
  const manifest:{pages:Array<{page:number;path?:string}>}={pages:[]};let completed=0,uncertain=false,layoutBytes=0;const failed:number[]=[];
  for(let page=1;page<=info.page_count;page++){
   await active();
   const cancelled=(await o.pool.query('SELECT cancel_requested FROM bb_pdf_word_jobs WHERE id=$1',[j.id])).rows[0]?.cancel_requested;
   if(cancelled){for(let remaining=page;remaining<=info.page_count;remaining++){failed.push(remaining);manifest.pages.push({page:remaining});}break;}
   const prefix=`users/${j.owner_user_id}/pdf-word/${j.id}/page-${page}`,path=join(directory,`page-${page}.json`);
   let record=(await o.pool.query('SELECT * FROM bb_pdf_word_pages WHERE owner_user_id=$1 AND conversion_id=$2 AND page=$3',[j.owner_user_id,j.id,page])).rows[0];
   try{
    if(record?.state==='completed'){
     const bytes=await o.blobs.getIfExistsBounded(record.result_key,MAX_JSON);
     if(!bytes||hash(bytes)!==record.result_sha256?.trim())throw Error('PDF_WORD_RESULT_CHANGED');
     await writeFile(path,bytes);
    }else if(record){
     // Durable submission without a receipt can have incurred a charge. Never resend.
     if(record.state==='submitted'||record.state==='uncertain'){
      if(!record.receipt_key){uncertain=true;throw Error('PDF_WORD_RESULT_UNCERTAIN');}
      const bytes=await o.blobs.getIfExistsBounded(record.receipt_key,MAX_JSON);if(!bytes||hash(bytes)!==record.receipt_sha256?.trim())throw Error('PDF_WORD_RECEIPT_CHANGED');
      const receipt=join(directory,'receipt.json');await writeFile(receipt,bytes);await python(['remote',source,String(page),receipt,path]);
      const value=await json(path),resultKey=prefix+'-result.json',sha=await saveJson(o.blobs,resultKey,value);
      await o.pool.query("UPDATE bb_pdf_word_pages SET state='completed',result_key=$4,result_sha256=$5,updated_at=now() WHERE owner_user_id=$1 AND conversion_id=$2 AND page=$3 AND request_sha256=$6",[j.owner_user_id,j.id,page,resultKey,sha,record.request_sha256.trim()]);
     }else throw Error(record.error_code??'PDF_WORD_PAGE_FAILED');
    }else{
     await python(['page',source,String(page),path]);const local=await json(path);
     if(local.version!==PDF_WORD_VERSION||local.page!==page||!Array.isArray(local.blocks)||typeof local.needs_ocr!=='boolean')throw Error('PDF_WORD_LAYOUT_INVALID');
     if(local.needs_ocr){
      if(PDF_WORD_ELECTRONIC_ONLY)throw Error('PDF_WORD_OCR_UNAVAILABLE');
      const key=env[env.BB_CODEX_CREDENTIAL_ENV||'DEEPSEEK_API_KEY'];let official=false;
      try{official=(env.BB_CODEX_PROVIDER??'deepseek')==='deepseek'&&new URL(env.BB_CODEX_BASE_URL??'https://api.deepseek.com').origin==='https://api.deepseek.com';}catch{}
      if(env.BB_PDF_WORD_OCR_ENABLED!=='1'||!key||!official)throw Error('PDF_WORD_OCR_UNAVAILABLE');
      const bytes=await readFile(path.replace(/\.json$/,'.pdf'));if(!bytes.length||bytes.length>PDF_WORD_MAX_BYTES)throw Error('PDF_WORD_PAGE_LIMIT');
      const requestHash=hash(bytes);await active();
      // Fenced, committed intent before the only side effect that can incur a charge.
      const reserved=await o.pool.query(`INSERT INTO bb_pdf_word_pages(owner_user_id,conversion_id,page,state,request_sha256)
       SELECT $1,$2,$3,'submitted',$4 FROM bb_pdf_word_jobs WHERE owner_user_id=$1 AND id=$2 AND state='processing' AND lease_token=$5 AND lease_until>now() AND expires_at>now()
       ON CONFLICT DO NOTHING RETURNING page`,[j.owner_user_id,j.id,page,requestHash,token]);
      if(!reserved.rowCount)throw Error('PDF_WORD_LEASE_LOST');
      record={state:'submitted',request_sha256:requestHash};
      // No automatic transport retries. Persist even truncated receipts before interpretation.
      const receipt=await recognizePdfPage(bytes,key,o.signal,o.fetcher);
      const receiptKey=prefix+'-receipt.json',receiptHash=await saveJson(o.blobs,receiptKey,receipt);
      await o.pool.query("UPDATE bb_pdf_word_pages SET receipt_key=$4,receipt_sha256=$5,updated_at=now() WHERE owner_user_id=$1 AND conversion_id=$2 AND page=$3 AND request_sha256=$6",[j.owner_user_id,j.id,page,receiptKey,receiptHash,requestHash]);
      record.receipt_key=receiptKey;
      await active();const receiptPath=join(directory,'receipt.json');await writeFile(receiptPath,JSON.stringify(receipt));await python(['remote',source,String(page),receiptPath,path]);
     }
     const value=await json(path);if(value.version!==PDF_WORD_VERSION||value.page!==page||value.needs_ocr||!Array.isArray(value.blocks))throw Error('PDF_WORD_LAYOUT_INVALID');
     const resultKey=prefix+'-result.json',resultHash=await saveJson(o.blobs,resultKey,value);await active();
     await o.pool.query(`INSERT INTO bb_pdf_word_pages(owner_user_id,conversion_id,page,state,request_sha256,result_key,result_sha256)
      VALUES($1,$2,$3,'completed',$4,$5,$6) ON CONFLICT(owner_user_id,conversion_id,page) DO UPDATE SET state='completed',result_key=$5,result_sha256=$6,error_code=NULL,updated_at=now()`,[j.owner_user_id,j.id,page,record?.request_sha256??hash(`${j.source_sha256}:${PDF_WORD_VERSION}:${page}`),resultKey,resultHash]);
    }
    completed++;manifest.pages.push({page,path});
   }catch(error){
    await active();
    const pending=['submitted','uncertain'].includes(record?.state)&&!record?.receipt_key;
    uncertain ||= pending;
    const code=pending?'PDF_WORD_RESULT_UNCERTAIN':error instanceof Error&&/^PDF_WORD_[A-Z_]+$/.test(error.message)?error.message:'PDF_WORD_PAGE_FAILED';
    failed.push(page);manifest.pages.push({page});
    await o.pool.query(`INSERT INTO bb_pdf_word_pages(owner_user_id,conversion_id,page,state,request_sha256,error_code)
     VALUES($1,$2,$3,$4,$5,$6) ON CONFLICT(owner_user_id,conversion_id,page) DO UPDATE SET state=$4,error_code=$6,updated_at=now()`,[j.owner_user_id,j.id,page,pending?'uncertain':'failed',record?.request_sha256??hash(`${j.source_sha256}:${PDF_WORD_VERSION}:${page}`),code]);
   }
   await rm(path.replace(/\.json$/,'.pdf'),{force:true});
   if(manifest.pages.at(-1)?.path)layoutBytes+=(await stat(path)).size;
   // Bound one job's scratch use. Stop before any further paid requests.
   if(layoutBytes>128*1024*1024){for(let remaining=page+1;remaining<=info.page_count;remaining++){failed.push(remaining);manifest.pages.push({page:remaining});}page=info.page_count;}
   await active();await o.pool.query('UPDATE bb_pdf_word_jobs SET completed_pages=$4,failed_pages=$5,updated_at=now() WHERE owner_user_id=$1 AND id=$2 AND lease_token=$3',[j.owner_user_id,j.id,token,completed,failed]);
  }
  const cancelled=Boolean((await o.pool.query('SELECT cancel_requested FROM bb_pdf_word_jobs WHERE id=$1',[j.id])).rows[0]?.cancel_requested);
  if(!completed){const state=cancelled?'cancelled':uncertain?'uncertain':'failed';await finish(state,uncertain?'PDF_WORD_RESULT_UNCERTAIN':cancelled?null:'PDF_WORD_NO_PAGES',failed);return state;}
  const manifestPath=join(directory,'manifest.json'),output=join(directory,'result.docx');await writeFile(manifestPath,JSON.stringify(manifest));await python(['compose',manifestPath,output]);await active();
  const size=(await stat(output)).size;if(size<1||size>PDF_WORD_MAX_BYTES)throw Error('PDF_WORD_OUTPUT_LIMIT');
  const localHash=hash(await readFile(output)),outputKey=`users/${j.owner_user_id}/pdf-word/${j.id}/result-${localHash}.docx`;
  await active();
  const intent=await o.pool.query("UPDATE bb_pdf_word_jobs SET output_keys=CASE WHEN $4=ANY(output_keys) THEN output_keys ELSE array_append(output_keys,$4) END WHERE owner_user_id=$1 AND id=$2 AND lease_token=$3 AND state='processing' AND lease_until>now()",[j.owner_user_id,j.id,token,outputKey]);
  if(!intent.rowCount)throw Error('PDF_WORD_LEASE_LOST');
  await putBlobFile(o.blobs,outputKey,output,'application/vnd.openxmlformats-officedocument.wordprocessingml.document');const stored=await readBlobToFile(o.blobs,outputKey,null,PDF_WORD_MAX_BYTES);
  if(!stored||stored.sha256!==localHash||stored.byteSize!==size)throw Error('PDF_WORD_STORAGE_UNCONFIRMED');
  await active();await o.pool.query('UPDATE bb_pdf_word_jobs SET output_key=$4,output_sha256=$5,output_bytes=$6,output_verified_at=now() WHERE owner_user_id=$1 AND id=$2 AND lease_token=$3',[j.owner_user_id,j.id,token,outputKey,localHash,size]);
  const state=cancelled?'cancelled':uncertain?'uncertain':failed.length?'partial':'completed';await finish(state,uncertain?'PDF_WORD_RESULT_UNCERTAIN':failed.length?'PDF_WORD_PARTIAL':null,failed);return state;
 }catch(error){
  if(lost||o.signal?.aborted)return 'stopped';
  await finish('failed',error instanceof Error&&/^PDF_WORD_[A-Z_]+$/.test(error.message)?error.message:'PDF_WORD_CONVERSION_FAILED');return 'failed';
 }finally{clearInterval(heartbeat);if(directory)await rm(directory,{recursive:true,force:true});}
}
