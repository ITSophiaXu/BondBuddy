import type {Pool,PoolClient} from 'pg';
import {PDFDocument} from 'pdf-lib';
import {createHash} from 'node:crypto';
import {PDF_WORD_MAX_BYTES,PDF_WORD_UNIT_POINTS,PDF_WORD_PRICE_VERSION,type PdfWordQuote} from '@bondbuddy/contracts';
import {creditBalanceExact,lockCreditAccount,reserveCreditLots} from './billing.js';
import {Problem,uid,missing,transaction,type PrivateBlobs} from './data.js';

export async function pdfWordBilling(db:Pool|PoolClient,owner:string,id:string){
 const row=(await db.query(`SELECT j.billing_required,q.id quote_id,q.price_version,q.unit_points,q.points,r.id reservation_id,r.state,r.charged_points,
  COALESCE((SELECT sum(e.points) FROM bb_credit_events e WHERE e.owner_user_id=j.owner_user_id AND e.reservation_id=r.id AND e.kind='release'),0)::text released,
  COALESCE((SELECT sum(e.points) FROM bb_credit_events e WHERE e.owner_user_id=j.owner_user_id AND e.reservation_id=r.id AND e.kind='correction'),0)::text refunded
  FROM bb_pdf_word_jobs j LEFT JOIN bb_pdf_word_quotes q ON q.owner_user_id=j.owner_user_id AND q.conversion_id=j.id
  LEFT JOIN bb_credit_reservations r ON r.owner_user_id=j.owner_user_id AND r.pdf_word_id=j.id WHERE j.owner_user_id=$1 AND j.id=$2`,[owner,id])).rows[0];
 if(!row)throw missing();return {required:row.billing_required,quote_id:row.quote_id??null,price_version:row.price_version??null,unit_points:Number(row.unit_points??PDF_WORD_UNIT_POINTS),total_points:Number(row.points??0),state:row.state??(row.quote_id?'quoted':'unquoted'),held_points:row.state==='held'?Number(row.points):0,charged_points:Number(row.charged_points??0),released_points:Number(row.released),refunded_points:Number(row.refunded)};
}
export async function quotePdfWord(pool:Pool,blobs:PrivateBlobs,owner:string,id:string,maximum:number):Promise<PdfWordQuote>{
 const job=(await pool.query('SELECT * FROM bb_pdf_word_jobs WHERE owner_user_id=$1 AND id=$2',[owner,id])).rows[0];
 if(!job||new Date(job.expires_at).getTime()<=Date.now())throw missing();
 if(job.state!=='ready'||!job.billing_required)throw new Problem(409,'IDEMPOTENCY_CONFLICT','原任务状态已变化，请刷新转换记录。');
 const old=(await pool.query('SELECT * FROM bb_pdf_word_quotes WHERE owner_user_id=$1 AND conversion_id=$2',[owner,id])).rows[0];
 let pages=old?.page_count;
 if(!old){
  const bytes=await blobs.getIfExistsBounded(job.source_key,PDF_WORD_MAX_BYTES);
  if(!bytes||bytes.length!==Number(job.source_bytes)||createHash('sha256').update(bytes).digest('hex')!==job.source_sha256.trim())throw new Problem(503,'DATA_UNAVAILABLE','原PDF完整性尚未确认，请稍后重试。');
  try{const pdf=await PDFDocument.load(bytes,{updateMetadata:false});pages=pdf.getPageCount();}catch{throw new Problem(422,'VALIDATION_FAILED','无法读取PDF页数，请检查文件是否加密或损坏。');}
  if(!Number.isInteger(pages)||pages<1||pages>maximum)throw new Problem(422,'VALIDATION_FAILED',`PDF须为1至${maximum}页，当前文件不符合转换范围。`);
 }
 return transaction(pool,async c=>{
  await c.query('SELECT pg_advisory_xact_lock(hashtextextended($1,0))',[`pdf-word:${owner}`]);
  const current=(await c.query('SELECT * FROM bb_pdf_word_jobs WHERE owner_user_id=$1 AND id=$2 FOR UPDATE',[owner,id])).rows[0];
  if(!current||current.state!=='ready'||new Date(current.expires_at).getTime()<=Date.now())throw new Problem(409,'IDEMPOTENCY_CONFLICT','原任务状态已变化，请刷新转换记录。');
  await c.query(`INSERT INTO bb_pdf_word_quotes(id,owner_user_id,conversion_id,source_sha256,conversion_version,page_count,price_version,unit_points,points)
   VALUES($1,$2,$3,$4,$5,$6,$7,$8,$9) ON CONFLICT(owner_user_id,conversion_id) DO NOTHING`,[uid(),owner,id,current.source_sha256.trim(),current.version,pages,PDF_WORD_PRICE_VERSION,PDF_WORD_UNIT_POINTS,pages*PDF_WORD_UNIT_POINTS]);
  const q=(await c.query('SELECT * FROM bb_pdf_word_quotes WHERE owner_user_id=$1 AND conversion_id=$2',[owner,id])).rows[0];
  await c.query('UPDATE bb_pdf_word_jobs SET page_count=$3 WHERE owner_user_id=$1 AND id=$2',[owner,id,q.page_count]);
  const balance=await creditBalanceExact(c,owner),total=BigInt(q.points);
  return {quote_id:q.id,page_count:q.page_count,unit_points:q.unit_points,total_points:Number(q.points),price_version:q.price_version,available_points:String(balance.available),shortage_points:String(total>balance.available?total-balance.available:0n)};
 });
}
/** Caller holds the conversion lock; queue insertion and freeze commit together. */
export async function reservePdfWordCredits(c:PoolClient,owner:string,job:any,quoteId?:string){
 if(!job.billing_required)return;
 if(!quoteId)throw new Problem(409,'QUOTE_REQUIRED','请先查看本次全文转换报价。');
 const q=(await c.query('SELECT * FROM bb_pdf_word_quotes WHERE owner_user_id=$1 AND conversion_id=$2 AND id=$3',[owner,job.id,quoteId])).rows[0];
 if(!q||q.source_sha256.trim()!==job.source_sha256.trim()||q.conversion_version!==job.version||q.page_count!==job.page_count)throw new Problem(409,'QUOTE_CHANGED','原文件或报价已变化，请刷新后开始。');
 await lockCreditAccount(c,owner);const balance=await creditBalanceExact(c,owner),points=BigInt(q.points);
 if(balance.available<points)throw new Problem(402,'CREDITS_INSUFFICIENT',`全文转换需要${points}积分，当前可用${balance.available}积分，还差${points-balance.available}积分。文件已保留，请补足后重新点击开始。`);
 const id=uid();await c.query(`INSERT INTO bb_credit_reservations(id,owner_user_id,run_id,pdf_word_id,quote_id,points,billing_policy,charged_points)
  VALUES($1,$2,NULL,$3,$4,$5,'pdf_word_pages_v1',0)`,[id,owner,job.id,q.id,String(points)]);
 await reserveCreditLots(c,owner,id,points);
 await c.query(`INSERT INTO bb_credit_events(id,owner_user_id,event_key,kind,points,reservation_id,run_id,actor,reason)
  VALUES($1,$2,$3,'reserve',$4,$5,$6,$2,'user_confirmed_pdf_word_quote')`,[uid(),owner,'pdf-reserve:'+id,String(points),id,job.id]);
}
