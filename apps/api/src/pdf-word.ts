import { PDF_WORD_ELECTRONIC_ONLY } from '@bondbuddy/contracts';
import type {FastifyInstance,FastifyRequest} from 'fastify';
import type {Pool,PoolClient} from 'pg';
import type {Readable} from 'node:stream';
import {PDF_WORD_MAX_BYTES,PdfWordCreateSchema,PdfWordListQuerySchema,PdfWordParamsSchema,type PdfWordJob} from '@bondbuddy/contracts';
import {Problem,uid,missing,conflict,project,transaction,putBlobFile,readBlobToFile,verifiedMediaFileDetailed,type PrivateBlobs} from './data.js';
import {spoolStream,reserveSpool,discardSpool} from './upload-spool.js';
import {Value} from '@sinclair/typebox/value';
import {PdfWordStartSchema} from '@bondbuddy/contracts';
import {pdfWordBilling,quotePdfWord,reservePdfWordCredits} from './pdf-word-billing.js';
import {verifyingStream,contentDisposition} from './material-download.js';

export const pdfWordEnabled=()=>process.env.BB_PDF_WORD_ENABLED==='1';
export function pdfWordMaxPages(){const n=Number(process.env.BB_PDF_WORD_MAX_PAGES??500);if(!Number.isInteger(n)||n<1||n>1000)throw Error('PDF_WORD_CONFIG_INVALID');return n;}
const live=(j:any)=>new Date(j.expires_at).getTime()>Date.now();
export function pdfWordDto(j:any):PdfWordJob{return {cancel_requested:Boolean(j.cancel_requested),conversion_id:j.id,filename:j.filename,state:j.state,project_id:j.project_id??null,role:j.role??null,page_count:j.page_count??null,
 completed_pages:j.completed_pages,failed_pages:j.failed_pages,error_code:j.error_code??null,downloadable:live(j)&&Boolean(j.output_key)&&['completed','partial','uncertain','cancelled'].includes(j.state),created_at:new Date(j.created_at).toISOString(),expires_at:new Date(j.expires_at).toISOString()};}
async function lockOwner(c:PoolClient,owner:string){
 await c.query('SELECT pg_advisory_xact_lock(hashtextextended($1,0))',[`pdf-word:${owner}`]);
}
async function reserve(c:PoolClient,owner:string,requestId:string,filename:string,size:number,sha:string,context?:{projectId:string;uploadId:string;role:string}){
 if(!(await c.query("SELECT id FROM bb_users WHERE id=$1 AND status='active' FOR SHARE",[owner])).rowCount)throw missing();
 await lockOwner(c,owner);
 const old=(await c.query(`SELECT j.*,m.source_sha256 request_sha,m.source_bytes request_bytes,m.filename request_filename FROM bb_pdf_word_creation_requests m
  JOIN bb_pdf_word_jobs j ON j.owner_user_id=m.owner_user_id AND j.id=m.conversion_id WHERE m.owner_user_id=$1 AND m.request_id=$2`,[owner,requestId])).rows[0];
 if(old){if(old.request_sha.trim()!==sha||Number(old.request_bytes)!==size||old.request_filename!==filename)throw conflict('IDEMPOTENCY_CONFLICT','Conversion request changed');return old;}
 const reused=(await c.query(`SELECT j.* FROM bb_pdf_word_jobs j WHERE j.owner_user_id=$1 AND j.source_sha256=$2 AND j.source_bytes=$3
  AND j.state='completed' AND j.version='pdf-word-v1' AND j.expires_at>now() AND j.output_key IS NOT NULL
  AND NOT EXISTS(SELECT 1 FROM bb_credit_reservations r JOIN bb_credit_events e ON e.reservation_id=r.id AND e.owner_user_id=r.owner_user_id WHERE r.pdf_word_id=j.id AND e.kind='correction')
  ORDER BY j.created_at DESC LIMIT 1`,[owner,sha,size])).rows[0];
 if(reused){await c.query(`INSERT INTO bb_pdf_word_creation_requests(owner_user_id,request_id,conversion_id,source_sha256,source_bytes,filename,project_id,source_upload_id,role)
  VALUES($1,$2,$3,$4,$5,$6,$7,$8,$9)`,[owner,requestId,reused.id,sha,size,filename,context?.projectId??null,context?.uploadId??null,context?.role??null]);return reused;}
 const id=uid();const created=(await c.query(`INSERT INTO bb_pdf_word_jobs(id,owner_user_id,request_id,filename,source_bytes,source_sha256,source_key,project_id,source_upload_id,role)
 VALUES($1,$2,$3,$4,$5,$6,$7,$8,$9,$10) RETURNING *`,[id,owner,requestId,filename,size,sha,`users/${owner}/pdf-word/${id}/source.pdf`,context?.projectId??null,context?.uploadId??null,context?.role??null])).rows[0];
 await c.query(`INSERT INTO bb_pdf_word_creation_requests(owner_user_id,request_id,conversion_id,source_sha256,source_bytes,filename,project_id,source_upload_id,role)
  VALUES($1,$2,$3,$4,$5,$6,$7,$8,$9)`,[owner,requestId,id,sha,size,filename,context?.projectId??null,context?.uploadId??null,context?.role??null]);return created;
}
async function store(pool:Pool,blobs:PrivateBlobs,j:any,path:string){
 await putBlobFile(blobs,j.source_key,path,'application/pdf');
 const proof=await readBlobToFile(blobs,j.source_key,null,PDF_WORD_MAX_BYTES);
 if(!proof||proof.sha256!==j.source_sha256.trim()||proof.byteSize!==Number(j.source_bytes))throw new Problem(503,'DATA_UNAVAILABLE','Conversion source was not stored intact');
 await pool.query("UPDATE bb_pdf_word_jobs SET state='ready',updated_at=now() WHERE owner_user_id=$1 AND id=$2 AND state='uploading'",[j.owner_user_id,j.id]);
}
/** Called only after the trusted scanner rejects a hash-verified PDF. No OCR is started. */
export async function stageScannedPdf(pool:Pool,blobs:PrivateBlobs,owner:string,projectId:string,uploadId:string,path:string){
 if(PDF_WORD_ELECTRONIC_ONLY || !pdfWordEnabled())return;
 const j=await transaction(pool,async c=>{
  await project(c,owner,projectId);
  const u=(await c.query("SELECT * FROM bb_uploads WHERE owner_user_id=$1 AND project_id=$2 AND id=$3 AND state IN ('uploading','received') AND declared_media_type='application/pdf'",[owner,projectId,uploadId])).rows[0];
  if(!u)throw missing();
  return reserve(c,owner,'upload:'+uploadId,u.filename,Number(u.byte_size),u.sha256.trim(),{projectId,uploadId,role:u.role});
 });
 if(j.state==='uploading')await store(pool,blobs,j,path);
}
export function registerPdfWord(app:FastifyInstance,db:()=>Pool,blobs:()=>PrivateBlobs,owner:(r:FastifyRequest)=>Promise<string>){
 const enabled=()=>{if(!pdfWordEnabled())throw new Problem(503,'DATA_UNAVAILABLE','PDF转换工具暂未开放。');};
 const owned=async(user:string,id:string)=>{const j=(await db().query('SELECT * FROM bb_pdf_word_jobs WHERE owner_user_id=$1 AND id=$2',[user,id])).rows[0];if(!j||!live(j))throw missing();return j;};
 const dto=async(j:any)=>({...pdfWordDto(j),billing:await pdfWordBilling(db(),j.owner_user_id,j.id)});
 const id=(r:FastifyRequest)=>(r.params as {conversion_id:string}).conversion_id;
 app.get('/api/v1/document-conversions/capability',async(r,reply)=>{await owner(r);return reply.header('Cache-Control','private,no-store').send({enabled:pdfWordEnabled(),max_bytes:PDF_WORD_MAX_BYTES,max_pages:pdfWordMaxPages()});});
 app.get('/api/v1/document-conversions',{schema:{querystring:PdfWordListQuerySchema}},async(r,reply)=>{
  const user=await owner(r);enabled();const q=r.query as {project_id?:string;upload_id?:string};
  const rows=await db().query('SELECT * FROM bb_pdf_word_jobs WHERE owner_user_id=$1 AND expires_at>now() AND ($2::text IS NULL OR project_id=$2 OR EXISTS(SELECT 1 FROM bb_pdf_word_creation_requests m WHERE m.owner_user_id=$1 AND m.conversion_id=bb_pdf_word_jobs.id AND m.project_id=$2)) AND ($3::text IS NULL OR source_upload_id=$3 OR EXISTS(SELECT 1 FROM bb_pdf_word_creation_requests m WHERE m.owner_user_id=$1 AND m.conversion_id=bb_pdf_word_jobs.id AND m.source_upload_id=$3)) ORDER BY created_at DESC,id LIMIT 50',[user,q.project_id??null,q.upload_id??null]);
  const context=q.upload_id?(await db().query('SELECT project_id,role FROM bb_pdf_word_creation_requests WHERE owner_user_id=$1 AND source_upload_id=$2',[user,q.upload_id])).rows[0]:null;
  const items=await Promise.all(rows.rows.map(async j=>{const d=await dto(j);if(context&&context.project_id===q.project_id){d.project_id=context.project_id;d.role=context.role;}return d;}));
  return reply.header('Cache-Control','private,no-store').send({items});
 });
 app.get('/api/v1/document-conversions/:conversion_id',{schema:{params:PdfWordParamsSchema}},async(r,reply)=>{const user=await owner(r);enabled();return reply.header('Cache-Control','private,no-store').send(await dto(await owned(user,id(r))));});
 app.post('/api/v1/document-conversions',{schema:{body:PdfWordCreateSchema}},async(r,reply)=>{
  const user=await owner(r);enabled();const b=r.body as {request_id:string;filename:string;byte_size:number;sha256:string};
  if(!/\.pdf$/i.test(b.filename)||/[\x00-\x1f\x7f/\\]/.test(b.filename))throw new Problem(422,'VALIDATION_FAILED','请选择PDF文件。');
  const j=await transaction(db(),c=>reserve(c,user,b.request_id,b.filename,b.byte_size,b.sha256));
  if(!live(j))throw missing();return reply.header('Cache-Control','no-store').code(201).send(await dto(j));
 });
 app.put('/api/v1/document-conversions/:conversion_id/bytes',async(r,reply)=>{
  const user=await owner(r);enabled();const j=await owned(user,id(r));
  if(!['uploading','ready'].includes(j.state))throw conflict('IDEMPOTENCY_CONFLICT','Conversion already started');
  const stream=r.body as Readable;if(!stream||typeof stream.pipe!=='function')throw new Problem(422,'VALIDATION_FAILED','Binary PDF required');
  const release=reserveSpool(Number(j.source_bytes));let copy:string|undefined;
  try{
   const bytes=await spoolStream(stream,Number(j.source_bytes),()=>new Problem(422,'MATERIAL_CONTENT_MISMATCH','PDF bytes differ'));copy=bytes.path;
   if(bytes.byteSize!==Number(j.source_bytes)||bytes.sha256!==j.source_sha256.trim())throw new Problem(422,'MATERIAL_CONTENT_MISMATCH','PDF bytes differ');
   await verifiedMediaFileDetailed(copy,bytes.byteSize,'application/pdf',{projectKind:'qa',role:'other'});
   // Serialize a replacement of the same immutable bytes with start/cancel.
   await transaction(db(),async c=>{const locked=(await c.query('SELECT * FROM bb_pdf_word_jobs WHERE owner_user_id=$1 AND id=$2 FOR UPDATE',[user,j.id])).rows[0];if(!locked||!live(locked)||!['uploading','ready'].includes(locked.state))throw conflict('IDEMPOTENCY_CONFLICT','Conversion already started');await putBlobFile(blobs(),j.source_key,copy!,'application/pdf');const proof=await readBlobToFile(blobs(),j.source_key,null,PDF_WORD_MAX_BYTES);if(!proof||proof.sha256!==j.source_sha256.trim()||proof.byteSize!==Number(j.source_bytes))throw new Problem(503,'DATA_UNAVAILABLE','PDF storage unconfirmed');await c.query("UPDATE bb_pdf_word_jobs SET state='ready',updated_at=now() WHERE id=$1",[j.id]);});
   return reply.code(204).send();
  }finally{await discardSpool(copy);release();}
 });
 app.post('/api/v1/document-conversions/:conversion_id/quote',async(r,reply)=>{const user=await owner(r);enabled();return reply.header('Cache-Control','private,no-store').send(await quotePdfWord(db(),blobs(),user,id(r),pdfWordMaxPages()));});
 app.post('/api/v1/document-conversions/:conversion_id/start',async(r,reply)=>{
  const user=await owner(r);enabled();const body=r.body??{};if(!Value.Check(PdfWordStartSchema,body))throw new Problem(422,'VALIDATION_FAILED','请使用服务端全文报价开始转换。');const j=await transaction(db(),async c=>{
   if(!(await c.query("SELECT id FROM bb_users WHERE id=$1 AND status='active' FOR SHARE",[user])).rowCount)throw missing();
   await c.query('SELECT pg_advisory_xact_lock(hashtextextended($1,0))',[`pdf-word:${user}`]);
   const current=(await c.query('SELECT * FROM bb_pdf_word_jobs WHERE owner_user_id=$1 AND id=$2 FOR UPDATE',[user,id(r)])).rows[0];
   if(!current||!live(current))throw missing();if(current.state!=='ready'){if(['queued','processing','completed','partial','uncertain'].includes(current.state))return current;throw conflict('IDEMPOTENCY_CONFLICT','PDF is not ready');}
   if((await c.query("SELECT 1 FROM bb_pdf_word_jobs WHERE owner_user_id=$1 AND state IN ('queued','processing') AND expires_at>now()",[user])).rowCount)throw conflict('IDEMPOTENCY_CONFLICT','已有转换正在处理，请完成后再开始。');
   await reservePdfWordCredits(c,user,current,body.quote_id);
   await c.query("INSERT INTO bb_outbox(id,owner_user_id,aggregate_type,aggregate_id,event_type,payload) VALUES($1,$2,'document_conversion',$3,'document_conversion.started',$4)",[uid(),user,current.id,{conversion_id:current.id}]);
   return (await c.query("UPDATE bb_pdf_word_jobs SET state='queued',started_at=now(),updated_at=now() WHERE id=$1 RETURNING *",[current.id])).rows[0];
  });return reply.header('Cache-Control','no-store').send(await dto(j));
 });
 app.post('/api/v1/document-conversions/:conversion_id/cancel',async(r,reply)=>{const user=await owner(r);enabled();await owned(user,id(r));await db().query("UPDATE bb_pdf_word_jobs SET state=CASE WHEN state='processing' THEN state ELSE 'cancelled' END,cancel_requested=true,updated_at=now() WHERE owner_user_id=$1 AND id=$2 AND state IN ('uploading','ready','queued','processing')",[user,id(r)]);return reply.send(await dto(await owned(user,id(r))));});
 for(const source of [false,true])app.get('/api/v1/document-conversions/:conversion_id/'+(source?'source':'download'),async(r,reply)=>{
  const user=await owner(r);enabled();const j=await owned(user,id(r));if(source?j.state==='uploading':!pdfWordDto(j).downloadable)throw missing();
  const name=source?j.filename:j.filename.replace(/\.pdf$/i,'')+(j.state==='completed'?'_转换稿':'_部分工作稿')+'.docx';
  const key=source?j.source_key:j.output_key,size=Number(source?j.source_bytes:j.output_bytes),sha=(source?j.source_sha256:j.output_sha256)?.trim();
  if(!Number.isSafeInteger(size)||size<1||size>PDF_WORD_MAX_BYTES||!/^[a-f0-9]{64}$/.test(sha??''))throw new Problem(503,'DATA_UNAVAILABLE','Download identity unavailable');
  reply.header('Cache-Control','private,no-store').header('X-Content-Type-Options','nosniff').header('Content-Disposition',contentDisposition(name)).type(source?'application/pdf':'application/vnd.openxmlformats-officedocument.wordprocessingml.document');
  const storage=blobs();
  if(storage.openRead){
   const opened=await storage.openRead(key);if(!opened||opened.contentLength!==undefined&&opened.contentLength!==size){opened?.body.destroy();throw new Problem(503,'DATA_UNAVAILABLE','Download size unavailable');}
   const verified=verifyingStream(sha,size,async()=>{await db().query("INSERT INTO bb_outbox(id,owner_user_id,aggregate_type,aggregate_id,event_type,payload) VALUES($1,$2,'document_conversion',$3,'document_conversion.download_integrity_failed',$4)",[uid(),user,j.id,{conversion_id:j.id}]).catch(()=>{});});
   opened.body.once('error',e=>verified.destroy(e));verified.once('close',()=>opened.body.destroy());
   return reply.header('Content-Length',String(size)).send(opened.body.pipe(verified));
  }
  const bytes=await storage.getIfExistsBounded(key,PDF_WORD_MAX_BYTES);const {createHash}=await import('node:crypto');
  if(!bytes||bytes.length!==size||createHash('sha256').update(bytes).digest('hex')!==sha)throw new Problem(503,'DATA_UNAVAILABLE','Download integrity unavailable');
  return reply.send(bytes);
 });
}

/** Fixed, owned keys include crash leftovers not yet linked by a page receipt. */
export async function purgePdfWord(pool:Pool,blobs:PrivateBlobs,now=new Date(),ownerScope?:string){
 return transaction(pool,async c=>{
  const rows=(await c.query("SELECT * FROM bb_pdf_word_jobs WHERE expires_at<=$1 AND updated_at<=$1::timestamptz-interval '10 minutes' AND ($2::text IS NULL OR owner_user_id=$2) AND (state<>'processing' OR lease_until<now()) ORDER BY expires_at,id FOR UPDATE SKIP LOCKED LIMIT 5",[now,ownerScope??null])).rows;
  for(const j of rows){
   await c.query("UPDATE bb_pdf_word_jobs SET state='cancelled',lease_token=NULL,lease_until=NULL,updated_at=now() WHERE id=$1 AND state IN ('queued','processing')",[j.id]);
   const prefix=`users/${j.owner_user_id}/pdf-word/${j.id}/`,keys=['source.pdf','result.docx'];
   for(let p=1;p<=(j.page_count??0);p++)keys.push(`page-${p}-receipt.json`,`page-${p}-result.json`);
   for(const name of keys)await blobs.delete(prefix+name);
   for(const key of j.output_keys??[]){if(!key.startsWith(prefix)||!/^result-[a-f0-9]{64}\.docx$/.test(key.slice(prefix.length)))throw Error('PDF_WORD_PURGE_SCOPE_INVALID');await blobs.delete(key);}
   await c.query('DELETE FROM bb_pdf_word_jobs WHERE owner_user_id=$1 AND id=$2',[j.owner_user_id,j.id]);
  }
  return rows.length;
 });
}
