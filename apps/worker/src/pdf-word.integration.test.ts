import assert from 'node:assert/strict';
import test from 'node:test';
import {Pool,type PoolClient} from 'pg';
import {PDFDocument} from 'pdf-lib';
import {randomUUID,createHash} from 'node:crypto';
import {execFile} from 'node:child_process';
import {promisify} from 'node:util';
import {mkdtemp,readFile,writeFile,rm} from 'node:fs/promises';
import {join} from 'node:path';
import {fileURLToPath} from 'node:url';
import {tmpdir} from 'node:os';
import type {PrivateBlobs} from '@bondbuddy/api/data';
import {runPdfWordOnce} from './pdf-word.js';
import {DIRECT_UPLOAD_TRANSPORT,UPLOAD_TRANSPORT_HEADER,PDF_WORD_VERSION} from '@bondbuddy/contracts';

const {createServer}=await import(new URL('../../api/dist/server.js',import.meta.url).href);
const {isolatedTestDatabase}=await import(new URL('../../api/dist/test-database.js',import.meta.url).href);
const {runUploadConfirmationOnce}=await import(new URL('../../api/dist/upload-confirmation.js',import.meta.url).href);
const {grantCredits,creditBalanceExact}=await import(new URL('../../api/dist/billing.js',import.meta.url).href);
const {transaction}=await import(new URL('../../api/dist/data.js',import.meta.url).href);
const {taskRefundEligibility,createTaskRefund,decideTaskRefund}=await import(new URL('../../api/dist/task-refunds.js',import.meta.url).href);
const {grantBillingPermission}=await import(new URL('../../api/dist/billing-permissions.js',import.meta.url).href);
const {auditCredits}=await import(new URL('../../api/dist/billing-audit.js',import.meta.url).href);
const {purgePdfWord}=await import(new URL('../../api/dist/pdf-word.js',import.meta.url).href);
const connection=await isolatedTestDatabase(undefined,'pdf-word');
const options={skip:!connection||!process.env.BONDBUDDY_TEST_PYTHON,timeout:180000};
const repo=fileURLToPath(new URL('../../../',import.meta.url)),execute=promisify(execFile),python=process.env.BONDBUDDY_TEST_PYTHON!;
const sha=(b:Buffer|string)=>createHash('sha256').update(b).digest('hex');
const origin='http://pdf-word.test',base='/api/v1/document-conversions';
const env={...process.env,BB_PDF_WORD_ENABLED:'1',BB_PDF_WORD_OCR_ENABLED:'1',BB_CODEX_PROVIDER:'deepseek',BB_CODEX_BASE_URL:'https://api.deepseek.com',BB_CODEX_CREDENTIAL_ENV:'PDF_WORD_SYNTHETIC_KEY',PDF_WORD_SYNTHETIC_KEY:'synthetic-only',BB_PDF_WORD_PYTHON:python};
const receipt={object:'ocr.result',id:'synthetic-ocr',page_count:1,pages:[{index:0,finish_reason:'stop',text:'<｜ref｜>table<｜/ref｜><table><tr><th>Item</th><th colspan="2">2025</th></tr><tr><td>Operating</td><td>-74,475,101.53</td><td></td></tr><tr><td>Other</td><td>0</td><td>—</td></tr></table>'}],usage:{synthetic:true}};
let samples:Promise<{mixed:Buffer;scan:Buffer}>|undefined;
async function sample(){return samples??=(async()=>{const dir=await mkdtemp(join(tmpdir(),'bb-word-samples-'));try{await execute(python,['-B','-c',"import sys;from pathlib import Path;sys.path.insert(0,'python/tests');from test_pdf_word import sample;sample(Path(sys.argv[1]))",dir],{cwd:repo,env:{...process.env,PYTHONPATH:join(repo,'python')},windowsHide:true});return {mixed:await readFile(join(dir,'mixed.pdf')),scan:await readFile(join(dir,'scan.pdf'))};}finally{await rm(dir,{recursive:true,force:true});}})();}
async function fixture(points=1000){
 process.env.BB_PDF_WORD_ENABLED='1';
 const pool=new Pool({connectionString:connection}),owner='pdf-'+randomUUID(),objects=new Map<string,Buffer>();let actor=owner;
 await pool.query('INSERT INTO bb_users(id,phone_e164,username) VALUES($1,$2,$3)',[owner,'+8613'+String(BigInt('0x'+randomUUID().replaceAll('-','').slice(0,12))).slice(0,9), 'pdf_'+randomUUID().replaceAll('-','').slice(0,12)]);
 if(points)await transaction(pool,(c:PoolClient)=>grantCredits(c,{owner,source:'existing_grant',key:randomUUID(),points,expiresAt:null,actor:'synthetic-test',reason:'synthetic conversion test'}));
 const blobs:PrivateBlobs={put:async(k,b)=>{objects.set(k,Buffer.from(b));},get:async k=>{if(!objects.has(k))throw Error('missing');return Buffer.from(objects.get(k)!);},getIfExists:async k=>objects.get(k)??null,getIfExistsBounded:async(k,n)=>{const b=objects.get(k);if(b&&b.length>n)throw Error('bounded');return b??null;},exists:async k=>objects.has(k),delete:async k=>{objects.delete(k);},headVersion:async k=>{const b=objects.get(k);return b?{etag:sha(b),byteSize:b.length}:null;},deleteIfMatch:async(k,e)=>{if(objects.has(k)&&sha(objects.get(k)!)===e){objects.delete(k);return true;}return false;},createUploadUrl:async()=> 'https://storage.invalid.test/scoped-upload'};
 blobs.readToFile=async(k,path,n)=>{const bytes=objects.get(k);if(!bytes)return null;if(bytes.length>n)throw Error('bounded');if(path)await writeFile(path,bytes,{flag:'wx'});return {sha256:sha(bytes),byteSize:bytes.length,etag:sha(bytes)};};
 const app=createServer({pool,blobs,allowedOrigin:origin,directBlobUploads:true,principal:async()=>({userId:actor,csrfVerified:true})});
 const inject=(method:string,path:string,body?:unknown,headers:Record<string,string>={})=>app.inject({method:method as any,url:path,payload:body as any,headers:{origin,...(Buffer.isBuffer(body)?{'content-type':'application/octet-stream'}:{}),...headers}});
 const send=async(method:string,path:string,body?:unknown,headers:Record<string,string>={})=>{if(method==='POST'&&path.endsWith('/start')&&body===undefined){const q=await inject('POST',path.replace(/\/start$/,'/quote'));body=q.statusCode===200?{quote_id:q.json().quote_id}:{};}return inject(method,path,body,headers);};
 const create=async(bytes:Buffer,request_id=randomUUID())=>{const body={request_id,filename:'synthetic-audit.pdf',byte_size:bytes.length,sha256:sha(bytes)};const r=await send('POST',base,body);assert.equal(r.statusCode,201,r.body);const job=r.json();if(job.state==='completed')return {job,body};const put=await send('PUT',`${base}/${job.conversion_id}/bytes`,bytes);assert.equal(put.statusCode,204,put.body);return {job,body};};
 const run=(fetcher?:typeof fetch,signal?:AbortSignal)=>runPdfWordOnce({pool,blobs,env,fetcher:fetcher??(async()=>{throw Error('External OCR is forbidden in offline tests');}),signal});
 return {pool,owner,objects,blobs,app,send,create,run,foreign:()=>actor='foreign-owner',own:()=>actor=owner,close:async()=>{await app.close();await pool.query('DELETE FROM bb_pdf_word_jobs WHERE owner_user_id=$1',[owner]);await pool.end();}};
}
test('real mixed PDF -> durable queue -> synthetic OCR -> editable DOCX -> private download',options,async()=>{
 const f=await fixture();try{
  const {mixed}=await sample(),{job,body}=await f.create(mixed),id=job.conversion_id;
  assert.equal((await f.send('POST',base,body)).json().conversion_id,id);
  const started=await Promise.all([f.send('POST',`${base}/${id}/start`),f.send('POST',`${base}/${id}/start`)]);assert.ok(started.every(r=>r.statusCode===200));
  assert.equal((await f.pool.query("SELECT count(*)::int n FROM bb_outbox WHERE aggregate_id=$1 AND event_type='document_conversion.started'",[id])).rows[0].n,1);
  let calls=0;assert.equal(await f.run(async(url,init)=>{calls++;assert.equal(url,'https://api.deepseek.com/v1/tools/ocr');assert.equal((init!.body as FormData).get('purpose'),'rich_layout_recognition');return new Response(JSON.stringify(receipt));}),'completed');assert.equal(calls,1);
  const saved=(await f.send('GET',`${base}/${id}`)).json();assert.equal(saved.completed_pages,2);assert.equal(saved.downloadable,true);assert.equal(saved.state,'completed');
  const download=await f.send('GET',`${base}/${id}/download`);assert.equal(download.statusCode,200);assert.match(download.headers['content-disposition'],/attachment/);
  const dir=await mkdtemp(join(tmpdir(),'bb-word-read-'));try{const path=join(dir,'result.docx');await writeFile(path,download.rawPayload);const {stdout}=await execute(python,['-c',"import sys,json;from docx import Document;d=Document(sys.argv[1]);print(json.dumps([[c.text for r in t.rows for c in r.cells] for t in d.tables]))",path],{windowsHide:true});const text=JSON.parse(stdout);assert.equal(text.length,2);assert.ok(text.flat().includes('-125,600.00'));assert.ok(text.flat().includes('-74,475,101.53'));assert.ok(text.flat().includes(''));}finally{await rm(dir,{recursive:true,force:true});}
  assert.equal(sha((await f.send('GET',`${base}/${id}/source`)).rawPayload),sha(mixed));
  assert.equal(await f.run(async()=>{throw Error('must not recall');}),'idle');
  assert.equal((await f.pool.query('SELECT count(*)::int n FROM bb_material_versions WHERE owner_user_id=$1',[f.owner])).rows[0].n,0);
  f.foreign();assert.equal((await f.send('GET',`${base}/${id}/download`)).statusCode,404);assert.equal((await f.send('POST',`${base}/${id}/start`)).statusCode,404);assert.equal((await f.send('GET',base)).json().items.length,0);
  f.own();assert.equal((await f.send('POST',`${base}/${id}/cancel`,undefined,{origin:'http://evil.test'})).statusCode,403);
 }finally{await f.close();}
});
for(const direct of [false,true])test(`scanned project upload is carried to the tool, never a business material (${direct?'direct async':'same-origin'})`,options,async()=>{
 const f=await fixture();try{
  const bytes=(await sample()).scan;
  const project=await f.send('POST','/api/v1/projects',{name:'Synthetic scan project',kind:'update',issuer_name:null,market:null,offering:null});assert.equal(project.statusCode,201,project.body);const pid=project.json().project_id;
  const declaration={filename:'audit.pdf',role:'audit',media_type:'application/pdf',byte_size:bytes.length,sha256:sha(bytes)};
  const upload=await f.send('POST',`/api/v1/projects/${pid}/materials/uploads`,declaration,direct?{[UPLOAD_TRANSPORT_HEADER]:DIRECT_UPLOAD_TRANSPORT}:{});assert.equal(upload.statusCode,201,upload.body);const ticket=upload.json();
  if(direct){const row=(await f.pool.query('SELECT * FROM bb_uploads WHERE id=$1',[ticket.upload_id])).rows[0];await f.blobs.put(row.object_key,bytes,'application/pdf');const request=await f.send('POST',`/api/v1/projects/${pid}/materials/uploads/${ticket.upload_id}/complete`,{byte_size:bytes.length,sha256:sha(bytes)},{prefer:'respond-async'});assert.equal(request.statusCode,202,request.body);assert.equal(await runUploadConfirmationOnce(f.pool,f.blobs),'failed');}
  else{const put=await f.send('PUT',ticket.upload_url,bytes);assert.equal(put.statusCode,422,put.body);assert.equal(put.json().field_errors[0].code,'scanned_pdf');}
  const jobs=(await f.send('GET',`${base}?project_id=${pid}&upload_id=${ticket.upload_id}`)).json().items;assert.equal(jobs.length,1);assert.equal(jobs[0].state,'ready');
  const source=await f.send('GET',`${base}/${jobs[0].conversion_id}/source`);assert.equal(source.statusCode,200);assert.equal(sha(source.rawPayload),sha(bytes));
  assert.equal((await f.pool.query('SELECT count(*)::int n FROM bb_material_versions WHERE owner_user_id=$1',[f.owner])).rows[0].n,0);
 }finally{await f.close();}
});
test('a crashed submitted OCR request is never automatically repeated',options,async()=>{
 const f=await fixture();try{const {job}=await f.create((await sample()).scan),id=job.conversion_id;await f.send('POST',`${base}/${id}/start`);
  await f.pool.query("UPDATE bb_pdf_word_jobs SET state='processing',lease_token=$2,lease_until=now()-interval '1 minute' WHERE id=$1",[id,randomUUID()]);
  await f.pool.query("INSERT INTO bb_pdf_word_pages(owner_user_id,conversion_id,page,state,request_sha256) VALUES($1,$2,1,'submitted',$3)",[f.owner,id,'a'.repeat(64)]);
  let calls=0;assert.equal(await f.run(async()=>{calls++;throw Error('must not call');}),'uncertain');assert.equal(calls,0);
  assert.equal((await f.send('POST',`${base}/${id}/start`)).json().state,'uncertain');assert.equal(await f.run(),'idle');
 }finally{await f.close();}
});
test('truncated supplier output produces a marked partial draft, never complete',options,async()=>{
 const f=await fixture();try{const {job}=await f.create((await sample()).mixed),id=job.conversion_id;await f.send('POST',`${base}/${id}/start`);
  const raw={...receipt,pages:[{...receipt.pages[0],finish_reason:'length'}]};assert.equal(await f.run(async()=>new Response(JSON.stringify(raw))),'partial');
  const result=(await f.send('GET',`${base}/${id}`)).json();assert.deepEqual(result.failed_pages,[2]);assert.equal(result.completed_pages,1);assert.equal(result.downloadable,true);assert.equal((await f.send('GET',`${base}/${id}/download`)).statusCode,200);
  assert.equal((await f.pool.query('SELECT count(*)::int n FROM bb_pdf_word_pages WHERE conversion_id=$1 AND receipt_key IS NOT NULL',[id])).rows[0].n,1);
 }finally{await f.close();}
});
test('cancel retains completed in-flight pages for a downloadable settled draft',options,async()=>{
 const f=await fixture();try{const {job}=await f.create((await sample()).scan),id=job.conversion_id;await f.send('POST',`${base}/${id}/start`);
  let calls=0;assert.equal(await f.run(async()=>{calls++;assert.equal((await f.send('POST',`${base}/${id}/cancel`)).statusCode,200);return new Response(JSON.stringify(receipt));}),'cancelled');assert.equal(calls,1);
  assert.equal((await f.send('GET',`${base}/${id}`)).json().state,'cancelled');assert.equal((await f.send('GET',`${base}/${id}/download`)).statusCode,200);assert.equal((await creditBalanceExact(f.pool,f.owner)).available,990n);assert.equal(await f.run(),'idle');
 }finally{await f.close();}
});
test('expired conversion objects and unlinked deterministic crash outputs are purged',options,async()=>{
 const f=await fixture();try{const {job}=await f.create((await sample()).scan),id=job.conversion_id;
  const prefix=`users/${f.owner}/pdf-word/${id}/`;await f.blobs.put(prefix+'page-1-receipt.json',Buffer.from('{}'),'application/json');await f.pool.query("UPDATE bb_pdf_word_jobs SET expires_at=now()-interval '1 day',updated_at=now()-interval '1 hour',page_count=1 WHERE id=$1",[id]);
  assert.equal((await f.send('GET',`${base}/${id}/source`)).statusCode,404);assert.equal(await purgePdfWord(f.pool,f.blobs,new Date(),f.owner),1);assert.equal([...f.objects.keys()].filter(k=>k.startsWith(prefix)).length,0);
 }finally{await f.close();}
});


test('quote is server-counted, immutable, owner-scoped and required before any freeze',options,async()=>{
 const f=await fixture();try{
  const {job}=await f.create((await sample()).mixed),id=job.conversion_id;
  assert.equal((await f.send('POST',`${base}/${id}/start`,{})).statusCode,409);
  assert.equal((await f.send('POST',`${base}/${id}/start`,{points:1})).statusCode,422);
  assert.equal((await creditBalanceExact(f.pool,f.owner)).frozen,0n);
  const q=(await f.send('POST',`${base}/${id}/quote`)).json();assert.equal(q.page_count,2);assert.equal(q.unit_points,10);assert.equal(q.total_points,20);
  assert.equal((await f.send('POST',`${base}/${id}/quote`)).json().quote_id,q.quote_id);
  await assert.rejects(f.pool.query('UPDATE bb_pdf_word_quotes SET points=1 WHERE id=$1',[q.quote_id]));
  f.foreign();assert.equal((await f.send('POST',`${base}/${id}/quote`)).statusCode,404);f.own();
  assert.equal((await f.send('POST',`${base}/${id}/start`,{quote_id:randomUUID()})).statusCode,409);
  assert.equal((await f.pool.query('SELECT count(*)::int n FROM bb_credit_reservations WHERE owner_user_id=$1',[f.owner])).rows[0].n,0);
 }finally{await f.close();}
});
test('insufficient balance leaves the source ready and makes no queue; top-up uses the same quote',options,async()=>{
 const f=await fixture(0);try{const {job}=await f.create((await sample()).scan),id=job.conversion_id;
  const q=(await f.send('POST',`${base}/${id}/quote`)).json();assert.equal(q.shortage_points,'10');
  const denied=await f.send('POST',`${base}/${id}/start`,{quote_id:q.quote_id});assert.equal(denied.statusCode,402,denied.body);assert.equal(await f.run(),'idle');
  assert.equal((await f.send('GET',`${base}/${id}`)).json().state,'ready');
  await transaction(f.pool,(c:PoolClient)=>grantCredits(c,{owner:f.owner,source:'existing_grant',key:randomUUID(),points:10,expiresAt:null,actor:'synthetic-test',reason:'synthetic topup'}));
  assert.equal((await f.send('POST',`${base}/${id}/start`,{quote_id:q.quote_id})).statusCode,200);assert.equal((await creditBalanceExact(f.pool,f.owner)).frozen,10n);
  await f.send('POST',`${base}/${id}/cancel`);const balance=await creditBalanceExact(f.pool,f.owner);assert.equal(balance.available,10n);assert.equal(balance.frozen,0n);assert.equal((await auditCredits(f.pool,f.owner)).consistent,true);
 }finally{await f.close();}
});
test('partial delivery settles source pages only; repeated download and identical-file reuse do not charge again',options,async()=>{
 const f=await fixture();try{const {job}=await f.create((await sample()).mixed),id=job.conversion_id;await f.send('POST',`${base}/${id}/start`);
  assert.equal(await f.run(async()=>new Response(JSON.stringify({...receipt,pages:[{...receipt.pages[0],finish_reason:'length'}]}))),'partial');
  const b=(await f.send('GET',`${base}/${id}`)).json().billing;assert.equal(b.charged_points,10);assert.equal(b.released_points,10);assert.equal(b.held_points,0);
  for(let i=0;i<2;i++)assert.equal((await f.send('GET',`${base}/${id}/download`)).statusCode,200);
  const history=await f.send('GET','/api/v1/credits/consumption-history');assert.equal(history.statusCode,200,history.body);assert.equal(history.json().items[0].task_name,'PDF 转 Word');assert.equal(history.json().items[0].run_id,id);
  assert.equal((await auditCredits(f.pool,f.owner)).consistent,true);
 }finally{await f.close();}
 const g=await fixture();try{const bytes=(await sample()).scan,{job}=await g.create(bytes),id=job.conversion_id;await g.send('POST',`${base}/${id}/start`);assert.equal(await g.run(async()=>new Response(JSON.stringify(receipt))),'completed');
  const reused=await g.create(bytes);assert.equal(reused.job.conversion_id,id);assert.equal(reused.job.state,'completed');assert.equal((await g.pool.query('SELECT count(*)::int n FROM bb_credit_reservations WHERE owner_user_id=$1',[g.owner])).rows[0].n,1);assert.equal((await creditBalanceExact(g.pool,g.owner)).available,990n);
 }finally{await g.close();}
});
test('cancel during the first OCR of a multi-page document stops later OCR and bills only the delivered page',options,async()=>{
 const f=await fixture();try{const src=await PDFDocument.load((await sample()).scan),doc=await PDFDocument.create();for(let i=0;i<3;i++){const [p]=await doc.copyPages(src,[0]);doc.addPage(p);}const {job}=await f.create(Buffer.from(await doc.save())),id=job.conversion_id;
  await f.send('POST',`${base}/${id}/start`);let calls=0;
  assert.equal(await f.run(async()=>{calls++;await f.send('POST',`${base}/${id}/cancel`);return new Response(JSON.stringify(receipt));}),'cancelled');assert.equal(calls,1);
  const saved=(await f.send('GET',`${base}/${id}`)).json();assert.equal(saved.downloadable,true);assert.equal(saved.billing.charged_points,10);assert.equal(saved.billing.released_points,20);assert.deepEqual(saved.failed_pages,[2,3]);assert.equal((await auditCredits(f.pool,f.owner)).consistent,true);
 }finally{await f.close();}
});
test('crash after a durable OCR receipt resumes without a second paid request or duplicate settlement',options,async()=>{
 const f=await fixture();try{const {job}=await f.create((await sample()).scan),id=job.conversion_id;await f.send('POST',`${base}/${id}/start`);const controller=new AbortController();let calls=0;
  assert.equal(await f.run(async()=>{calls++;controller.abort();return new Response(JSON.stringify(receipt));},controller.signal),'stopped');
  const pending=(await f.pool.query('SELECT receipt_key FROM bb_pdf_word_pages WHERE conversion_id=$1',[id])).rows[0];assert.ok(pending.receipt_key);
  await f.pool.query("UPDATE bb_pdf_word_jobs SET lease_until=now()-interval '1 minute' WHERE id=$1",[id]);
  assert.equal(await f.run(async()=>{calls++;throw Error('must not recall');}),'completed');assert.equal(calls,1);
  assert.equal((await f.pool.query("SELECT count(*)::int n FROM bb_credit_events WHERE run_id=$1 AND kind='settle'",[id])).rows[0].n,1);assert.equal((await auditCredits(f.pool,f.owner)).consistent,true);
 }finally{await f.close();}
});
test('expired queued task releases its hold before purging bytes while financial history survives',options,async()=>{
 const f=await fixture();try{const {job}=await f.create((await sample()).scan),id=job.conversion_id;await f.send('POST',`${base}/${id}/start`);
  await f.pool.query("UPDATE bb_pdf_word_jobs SET expires_at=now()-interval '1 day',updated_at=now()-interval '1 hour' WHERE id=$1",[id]);assert.equal(await purgePdfWord(f.pool,f.blobs,new Date(),f.owner),1);
  assert.equal((await creditBalanceExact(f.pool,f.owner)).available,1000n);assert.equal((await creditBalanceExact(f.pool,f.owner)).frozen,0n);
  const history=(await f.send('GET','/api/v1/credits/consumption-history')).json();assert.equal(history.items.length,1);assert.equal(history.items[0].state,'released');assert.equal((await auditCredits(f.pool,f.owner)).consistent,true);
 }finally{await f.close();}
});
test('historical free conversion is not retroactively charged',options,async()=>{
 const f=await fixture(0);try{const {job}=await f.create((await sample()).scan),id=job.conversion_id;await f.pool.query('UPDATE bb_pdf_word_jobs SET billing_required=false WHERE id=$1',[id]);
  assert.equal((await f.send('POST',`${base}/${id}/start`,{})).statusCode,200);assert.equal(await f.run(async()=>new Response(JSON.stringify(receipt))),'completed');assert.equal((await f.send('GET',`${base}/${id}`)).json().billing.required,false);
  assert.equal((await f.pool.query('SELECT count(*)::int n FROM bb_credit_reservations WHERE owner_user_id=$1',[f.owner])).rows[0].n,0);
 }finally{await f.close();}
});


test('quality refund uses delivered page units and original lots, including an expired partial release',options,async()=>{
 const f=await fixture(0);try{
  await transaction(f.pool,(c:PoolClient)=>grantCredits(c,{owner:f.owner,source:'existing_grant',key:randomUUID(),points:20,expiresAt:new Date(Date.now()+3600000).toISOString(),actor:'synthetic',reason:'synthetic expiring credit'}));
  const {job}=await f.create((await sample()).mixed),id=job.conversion_id;const start=await f.send('POST',`${base}/${id}/start`);assert.equal(start.statusCode,200,start.body);
  await f.pool.query("UPDATE bb_credit_lots SET expires_at=now()-interval '1 second' WHERE owner_user_id=$1",[f.owner]);
  assert.equal(await f.run(async()=>new Response(JSON.stringify({...receipt,pages:[{...receipt.pages[0],finish_reason:'length'}]}))),'partial');
  assert.equal((await creditBalanceExact(f.pool,f.owner)).available,10n);assert.equal((await auditCredits(f.pool,f.owner)).consistent,true);
  const eligibility=await taskRefundEligibility(f.pool,f.owner,id);assert.equal(eligibility.units.length,1);assert.equal(eligibility.units[0].label,'原PDF第1页');assert.equal(eligibility.units[0].charged_points,'10');assert.equal(eligibility.enabled,true);
  const reviewer=randomUUID();await f.pool.query('INSERT INTO bb_users(id,username) VALUES($1,$2)',[reviewer,'review_'+reviewer.slice(0,8)]);
  await grantBillingPermission(f.pool,{requestId:randomUUID(),userId:reviewer,permission:'task_refund_approve',actor:'synthetic-authority',reason:'Synthetic isolated quality test'});
  const request=await createTaskRefund(f.pool,f.owner,id,{request_id:randomUUID(),item_ids:[eligibility.units[0].item_id],reason:'Synthetic verified text recognition defect'});
  const decision={request_id:randomUUID(),item_ids:[eligibility.units[0].item_id],reason:'Synthetic independent approval'};
  const approved=await decideTaskRefund(f.pool,reviewer,request.refund_request_id,decision);assert.equal(approved.refunded_points,'10');assert.equal(approved.run_id,id);
  assert.equal((await decideTaskRefund(f.pool,reviewer,request.refund_request_id,decision)).refunded_points,'10');
  assert.equal((await creditBalanceExact(f.pool,f.owner)).available,20n);assert.equal((await auditCredits(f.pool,f.owner)).consistent,true);
  assert.equal((await f.send('GET',`${base}/${id}`)).json().billing.refunded_points,10);
 }finally{await f.close();}
});


test('user cancellation releases a hold without extending expired credit validity',options,async()=>{
 const f=await fixture(0);try{await transaction(f.pool,(c:PoolClient)=>grantCredits(c,{owner:f.owner,source:'existing_grant',key:randomUUID(),points:20,expiresAt:new Date(Date.now()+3600000).toISOString(),actor:'synthetic',reason:'Synthetic original-expiry cancellation case'}));
  const {job}=await f.create((await sample()).mixed),id=job.conversion_id;assert.equal((await f.send('POST',`${base}/${id}/start`)).statusCode,200);await f.pool.query("UPDATE bb_credit_lots SET expires_at=now()-interval '1 second' WHERE owner_user_id=$1",[f.owner]);
  assert.equal((await f.send('POST',`${base}/${id}/cancel`)).statusCode,200);assert.equal((await creditBalanceExact(f.pool,f.owner)).frozen,0n);assert.equal((await creditBalanceExact(f.pool,f.owner)).available,0n);
  assert.equal((await f.pool.query("SELECT count(*)::int n FROM bb_credit_lots WHERE owner_user_id=$1 AND source_key LIKE 'failure:%'",[f.owner])).rows[0].n,0);assert.equal((await auditCredits(f.pool,f.owner)).consistent,true);
 }finally{await f.close();}
});
