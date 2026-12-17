import assert from 'node:assert/strict';
import {test} from 'node:test';
import {randomUUID} from 'node:crypto';
import {execFile} from 'node:child_process';
import {promisify} from 'node:util';
import {mkdtemp,readFile,writeFile,rm} from 'node:fs/promises';
import {tmpdir} from 'node:os';
import {join} from 'node:path';
import {Pool} from 'pg';
import {BlobServiceClient} from '@azure/storage-blob';
import {materialUploadReceiptMatches,DIRECT_UPLOAD_TRANSPORT,UPLOAD_TRANSPORT_HEADER} from '@bondbuddy/contracts';
import {createServer} from './server.js';
import {azureBlobs,digest} from './data.js';
import {runUploadConfirmationOnce,claimUploadConfirmation,processUploadConfirmation} from './upload-confirmation.js';
import {runStorageLifecycle} from './storage-lifecycle.js';
import {isolatedTestDatabase} from './test-database.js';
import {reservedSpoolBytes} from './upload-spool.js';
import {forwardLogs,type LogRecord} from './log-ops.js';
import {gateState} from './evidence-gate.js';
const connection=await isolatedTestDatabase(undefined,'legacy-doc-conversion'),storage=process.env.BB_TEST_AZURITE_CONNECTION_STRING;
const options={skip:!connection||!storage},execute=promisify(execFile),DOC='application/msword',DOCX='application/vnd.openxmlformats-officedocument.wordprocessingml.document',XLS='application/vnd.ms-excel',XLSX='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet';
const python=process.env.BB_LEGACY_DOC_PYTHON??'python3';let sample:Promise<Buffer>|undefined;
async function docSample(){return sample??=(async()=>{
 const dir=await mkdtemp(join(tmpdir(),'bb-synthetic-word-'));
 try{
  const script="from docx import Document\nfrom pathlib import Path\nimport subprocess,sys\np=Path(sys.argv[1]);d=Document();d.add_paragraph('Synthetic issuer financial notes 2026');t=d.add_table(rows=2, cols=2);t.cell(0,0).text='Period';t.cell(0,1).text='Amount';t.cell(1,0).text='2026';t.cell(1,1).text='12345.67';d.sections[0].header.paragraphs[0].text='Synthetic header';d.sections[0].footer.paragraphs[0].text='Synthetic footer';d.save(p/'source.docx');subprocess.run(['libreoffice','-env:UserInstallation='+(p/'profile').as_uri(),'--headless','--convert-to','doc:MS Word 97','--outdir',str(p),str(p/'source.docx')],check=True,capture_output=True,timeout=60)";
  await execute(python,['-c',script,dir],{timeout:70000,maxBuffer:16384});return await readFile(join(dir,'source.doc'));
 }finally{await rm(dir,{recursive:true,force:true});}
 })();}
async function fixture(kind='update'){
 const pool=new Pool({connectionString:await isolatedTestDatabase(undefined,'doc-'+randomUUID()),options:'-c jit=off'}),owner='doc-'+randomUUID(),container='bb-doc-'+randomUUID().replaceAll('-',''),blobs=azureBlobs(storage!,container);let actor=owner;
 const settings={pool,blobs,allowedOrigin:'http://doc.test',directBlobUploads:true,principal:async()=>({userId:actor,csrfVerified:true})};let app=createServer(settings);
 const send=(method:string,path:string,body?:unknown,headers:Record<string,string>={})=>app.inject({method:method as any,url:path,payload:body as any,headers:{origin:'http://doc.test',...(Buffer.isBuffer(body)?{'content-type':'application/octet-stream'}:{}),...headers}});
 const project=await send('POST','/api/v1/projects',{name:'Synthetic DOC conversion',kind,issuer_name:null,market:null,offering:null});assert.equal(project.statusCode,201,project.body);const id=project.json().project_id,base='/api/v1/projects/'+id;
 if(kind==='update')await pool.query("UPDATE bb_projects SET update_details=jsonb_build_object('authoring_mode','unified_v1') WHERE id=$1",[id]);
 const upload=async(bytes:Buffer,filename='original.doc',role='historical',direct=false)=>{
  if(direct)blobs.createUploadUrl=async()=> 'https://storage.example.test/scoped-ticket';
  const media=/\.xls$/i.test(filename)?XLS:DOC;
  const declaration={...(kind==='generation'?{conversion_target:(media===XLS?'xlsx':'docx') as 'docx'|'xlsx'}:{}),filename,media_type:media,byte_size:bytes.length,sha256:digest(bytes),role};
  const created=await send('POST',base+'/materials/uploads',declaration,direct?{[UPLOAD_TRANSPORT_HEADER]:DIRECT_UPLOAD_TRANSPORT}:{});assert.equal(created.statusCode,201,created.body);const ticket=created.json(),row=(await pool.query('SELECT * FROM bb_uploads WHERE id=$1',[ticket.upload_id])).rows[0];
  if(direct)await blobs.put(row.object_key,bytes,media);else{const put=await send('PUT',ticket.upload_url,bytes);assert.equal(put.statusCode,204,put.body);}
  return {declaration,completion:{sha256:declaration.sha256,byte_size:bytes.length},path:base+'/materials/uploads/'+ticket.upload_id+'/complete',ticket,key:row.object_key};
 };
 return {pool,owner,blobs,id,base,send,upload,foreign:()=>actor='foreign-doc-owner',reopen:async()=>{const old=app;app=createServer(settings);await old.close();},close:async()=>{await app.close();await pool.end();await BlobServiceClient.fromConnectionString(storage!).getContainerClient(container).deleteIfExists();}};
}
type Fixture=Awaited<ReturnType<typeof fixture>>;type Upload=Awaited<ReturnType<Fixture['upload']>>;
async function finish(f:Fixture,u:Upload){
 assert.equal((await f.send('POST',u.path,u.completion)).statusCode,202);
 const outcome=await runUploadConfirmationOnce(f.pool,f.blobs);assert.equal(outcome,'completed',JSON.stringify((await f.pool.query('SELECT error,last_error FROM bb_upload_confirmations WHERE upload_id=$1',[u.ticket.upload_id])).rows));
 const completed=await f.send('POST',u.path,u.completion);assert.equal(completed.statusCode,200,completed.body);return completed.json();
}
for(const direct of [false,true])test('real DOC conversion keeps originals and adopts only validated DOCX '+(direct?'direct':'same-origin'),options,async()=>{
 const f=await fixture();try{
  const bytes=await docSample(),u=await f.upload(bytes,'financial-notes.DOC','historical',direct);
  const pending=await f.send('POST',u.path,u.completion);assert.equal(pending.statusCode,202);assert.equal(pending.json().processing_stage,'converting');
  assert.equal((await f.pool.query('SELECT count(*)::int n FROM bb_material_versions WHERE owner_user_id=$1',[f.owner])).rows[0].n,0);assert.equal((await f.send('GET',f.base+'/prospectus-versions')).json().current_version_id,null);
  await f.reopen();const m=await finish(f,u);assert.equal(m.media_type,DOCX);assert.equal(m.filename,'financial-notes.docx');assert.notEqual(m.sha256,u.declaration.sha256);assert.equal(m.source_document.sha256,u.declaration.sha256);assert.equal(Object.hasOwn(m.source_document,'object_key'),false);assert.equal(materialUploadReceiptMatches(u.declaration,m),true);
  const original=await f.send('GET',f.base+'/materials/'+m.material_id+'/original');assert.equal(original.statusCode,200);assert.equal(digest(original.rawPayload),u.declaration.sha256);
  const canonical=await f.send('GET',f.base+'/materials/'+m.material_id+'/download');assert.equal(canonical.statusCode,200);assert.equal(digest(canonical.rawPayload),m.sha256);
  const dir=await mkdtemp(join(tmpdir(),'bb-read-converted-'));try{const path=join(dir,'converted.docx');await writeFile(path,canonical.rawPayload);const {stdout}=await execute(python,['-c',"from docx import Document;import sys,json;d=Document(sys.argv[1]);print(json.dumps({'text':'\\n'.join(p.text for p in d.paragraphs),'amount':d.tables[0].cell(1,1).text,'header':d.sections[0].header.paragraphs[0].text,'footer':d.sections[0].footer.paragraphs[0].text}))",path]);const read=JSON.parse(stdout);assert.match(read.text,/Synthetic issuer/);assert.equal(read.amount,'12345.67');assert.equal(read.header,'Synthetic header');assert.equal(read.footer,'Synthetic footer');}finally{await rm(dir,{recursive:true,force:true});}
  const versions=(await f.send('GET',f.base+'/prospectus-versions')).json();assert.ok(versions.current_version_id,JSON.stringify({versions,project:(await f.pool.query('SELECT kind,update_details FROM bb_projects WHERE id=$1',[f.id])).rows}));assert.equal(versions.versions[0].sha256,m.sha256);assert.equal(versions.versions[0].source_document.sha256,u.declaration.sha256);assert.deepEqual((await f.send('POST',u.path,u.completion)).json(),m);
  f.foreign();assert.equal((await f.send('GET',f.base+'/materials/'+m.material_id+'/original')).statusCode,404);
 }finally{await f.close();}
});
test('identical DOC with a different name reuses material and resolves original receipt',options,async()=>{const f=await fixture();try{const bytes=await docSample();const a=await f.upload(bytes),first=await finish(f,a);const b=await f.upload(bytes,'renamed.doc'),second=await finish(f,b);assert.equal(first.material_id,second.material_id);assert.equal(materialUploadReceiptMatches(b.declaration,second),true);assert.equal((await f.pool.query('SELECT count(*)::int n FROM bb_material_versions WHERE owner_user_id=$1',[f.owner])).rows[0].n,1);}finally{await f.close();}});
test('stored conversion survives failed final proof and retry without writing it again',options,async()=>{const f=await fixture();try{const u=await f.upload(await docSample());assert.equal((await f.send('POST',u.path,u.completion)).statusCode,202);let writes=0,miss=true;const put=f.blobs.putFile!,head=f.blobs.headVersion!;f.blobs.putFile=async(...args)=>{if(args[0].includes('/converted-'))writes++;return put(...args);};f.blobs.headVersion=async key=>{if(key.includes('/converted-')&&miss){miss=false;return null;}return head(key);};assert.equal(await runUploadConfirmationOnce(f.pool,f.blobs),'retry');f.blobs.headVersion=head;await f.pool.query('UPDATE bb_outbox SET next_attempt_at=now() WHERE owner_user_id=$1',[f.owner]);assert.equal(await runUploadConfirmationOnce(f.pool,f.blobs),'completed');assert.equal(writes,1);assert.equal((await f.send('POST',u.path,u.completion)).statusCode,200);}finally{await f.close();}});
test('invalid DOC has manual-conversion error and never registers or adopts a material',options,async()=>{const f=await fixture();try{const u=await f.upload(Buffer.from('not a Word compound file'));assert.equal((await f.send('POST',u.path,u.completion)).statusCode,202);assert.equal(await runUploadConfirmationOnce(f.pool,f.blobs),'failed');const r=await f.send('POST',u.path,u.completion);assert.equal(r.statusCode,422);assert.equal(r.json().code,'MATERIAL_CONVERSION_FAILED');assert.equal((await f.pool.query('SELECT count(*)::int n FROM bb_material_versions WHERE owner_user_id=$1',[f.owner])).rows[0].n,0);assert.equal((await f.send('GET',f.base+'/prospectus-versions')).json().current_version_id,null);}finally{await f.close();}});
test('deleting converted material queues both identities and purges both after retention',options,async()=>{const f=await fixture();try{const u=await f.upload(await docSample(),'audit.doc','audit'),m=await finish(f,u);assert.equal((await f.send('DELETE',f.base+'/materials/'+m.material_id)).statusCode,204);const t=await f.pool.query('SELECT object_kind FROM bb_storage_tombstones WHERE owner_user_id=$1',[f.owner]);assert.deepEqual(t.rows.map(x=>x.object_kind).sort(),['material','material_source']);const result=await runStorageLifecycle(f.pool,f.blobs,{materialRetentionDays:0,orphanUploadGraceHours:0,ownerScope:f.owner});assert.equal(result.purged,2);assert.equal(await f.blobs.getIfExists(u.key),null);}finally{await f.close();}});
for(const [kind,direct] of [['qa',false],['qa',true],['generation',false]] as const)test('project QA converts DOC before saving question source and prospectus, kind='+kind+' direct='+direct,options,async()=>{
 const f=await fixture(kind);try{
  const bytes=await docSample(),question=await f.upload(bytes,'questions.doc','other',direct),source=await finish(f,question);
  if(kind==='generation'){await assert.rejects(f.pool.query('UPDATE bb_uploads SET conversion_target=NULL WHERE id=$1',[question.ticket.upload_id]),/immutable/);const mismatch=await f.send('POST',f.base+'/materials/uploads',{filename:'not-doc.docx',media_type:DOCX,byte_size:16,sha256:'a'.repeat(64),role:'other',conversion_target:'docx'});assert.equal(mismatch.statusCode,422);}
  assert.equal(source.media_type,DOCX);assert.equal(source.filename,'questions.docx');assert.equal(materialUploadReceiptMatches(question.declaration,source),true);
  const historical=await finish(f,await f.upload(bytes,'prospectus.doc','historical',direct));
  const versions=(await f.send('GET',f.base+'/prospectus-versions')).json();
  const selected=await f.send('POST',f.base+'/prospectus-versions/current',{request_id:randomUUID(),expected_selection_revision:versions.selection_revision,version_id:versions.versions.find((v:any)=>v.material_id===historical.material_id).version_id});assert.equal(selected.statusCode,200,selected.body);
  const asset=(m:any)=>({kind:'material',pin:{source_project_id:f.id,material_id:m.material_id,material_version:m.material_version,sha256:m.sha256}});
  const draft={source:asset(source),preparation_id:null,questions:[],materials:[asset(historical)],requirements:'Synthetic QA conversion, no answer',use_knowledge:false};
  const saved=await f.send('POST',f.base+'/qa/draft',{expected_revision:0,draft});assert.equal(saved.statusCode,200,saved.body);assert.deepEqual(saved.json().draft,draft);
  for(const material of [source,historical]){
   const meta=saved.json().materials.find((m:any)=>m.asset.pin.material_id===material.material_id);assert.equal(meta.source_document.sha256,digest(bytes));assert.equal('object_key' in meta.source_document,false);
   const original=await f.send('GET',f.base+'/materials/'+material.material_id+'/original');assert.equal(digest(original.rawPayload),digest(bytes));
   const converted=await f.send('GET',f.base+'/materials/'+material.material_id+'/download');assert.equal(digest(converted.rawPayload),material.sha256);
  }
  await f.reopen();assert.deepEqual((await f.send('GET',f.base+'/qa')).json().draft,draft);
  const repeated=await finish(f,await f.upload(bytes,'same-questions.doc','other',direct));assert.equal(repeated.material_id,source.material_id);
  for(const table of ['bb_runs','bb_model_call_attempts','bb_credit_reservations'])assert.equal((await f.pool.query('SELECT count(*)::int n FROM '+table+' WHERE owner_user_id=$1',[f.owner])).rows[0].n,0);
 }finally{await f.close();}
});
test('project QA conversion failure leaves draft and materials unchanged',options,async()=>{
 const f=await fixture('qa');try{const before=(await f.send('GET',f.base+'/qa')).json().draft,u=await f.upload(Buffer.from('not a DOC'),'broken.doc','other');assert.equal((await f.send('POST',u.path,u.completion)).statusCode,202);assert.equal(await runUploadConfirmationOnce(f.pool,f.blobs),'failed');const result=await f.send('POST',u.path,u.completion);assert.equal(result.json().code,'MATERIAL_CONVERSION_FAILED');assert.match(result.json().message,/docx/);assert.deepEqual((await f.send('GET',f.base+'/qa')).json().draft,before);assert.equal((await f.pool.query('SELECT count(*)::int n FROM bb_material_versions WHERE project_id=$1',[f.id])).rows[0].n,0);}finally{await f.close();}
});

test('encrypted DOC fails before import, with no material, run or model call',options,async()=>{
 const f=await fixture(),dir=await mkdtemp(join(tmpdir(),'bb-encrypted-doc-'));try{
  const path=join(dir,'encrypted.doc');await writeFile(path,await docSample());
  await execute(python,['-c',"import olefile,struct,sys;o=olefile.OleFileIO(sys.argv[1],write_mode=True);b=bytearray(o.openstream('WordDocument').read());struct.pack_into('<H',b,10,struct.unpack_from('<H',b,10)[0]|0x100);o.write_stream('WordDocument',bytes(b));o.close()",path]);
  const u=await f.upload(await readFile(path));assert.equal((await f.send('POST',u.path,u.completion)).statusCode,202);assert.equal(await runUploadConfirmationOnce(f.pool,f.blobs),'failed');assert.equal((await f.send('POST',u.path,u.completion)).json().code,'MATERIAL_ENCRYPTED');
  for(const table of ['bb_material_versions','bb_runs','bb_model_call_attempts','bb_credit_reservations'])assert.equal((await f.pool.query('SELECT count(*)::int n FROM '+table+' WHERE owner_user_id=$1',[f.owner])).rows[0].n,0);
  assert.equal(reservedSpoolBytes(),0);
 }finally{await rm(dir,{recursive:true,force:true});await f.close();}
});

test('busy converter returns to durable retry and releases spool capacity',options,async()=>{
 const f=await fixture(),lock=await f.pool.connect();try{
  await lock.query("SELECT pg_advisory_lock(hashtextextended('bb-legacy-doc-conversion-v1',0))");const u=await f.upload(await docSample());assert.equal((await f.send('POST',u.path,u.completion)).statusCode,202);assert.equal(await runUploadConfirmationOnce(f.pool,f.blobs),'retry');assert.equal(reservedSpoolBytes(),0);
  await lock.query("SELECT pg_advisory_unlock(hashtextextended('bb-legacy-doc-conversion-v1',0))");await f.pool.query('UPDATE bb_outbox SET next_attempt_at=now() WHERE owner_user_id=$1',[f.owner]);assert.equal(await runUploadConfirmationOnce(f.pool,f.blobs),'completed');assert.equal(reservedSpoolBytes(),0);
 }finally{await lock.query('SELECT pg_advisory_unlock_all()');lock.release();await f.close();}
});

test('role copy retains original until the final live reference is deleted',options,async()=>{
 const f=await fixture();try{
  const u=await f.upload(await docSample(),'reference.doc','reference'),m=await finish(f,u);
  const copied=await f.send('POST',f.base+'/materials/role-copies',{request_key:randomUUID(),source_material_id:m.material_id,source_material_version:1,source_sha256:m.sha256,source_media_type:DOCX,target_role:'historical'});assert.equal(copied.statusCode,201,copied.body);const copy=copied.json().material;
  assert.equal(copy.source_document.sha256,m.source_document.sha256);assert.equal((await f.send('DELETE',f.base+'/materials/'+m.material_id)).statusCode,204);
  await runStorageLifecycle(f.pool,f.blobs,{materialRetentionDays:0,orphanUploadGraceHours:0,ownerScope:f.owner});assert.ok(await f.blobs.getIfExists(u.key));assert.equal((await f.send('GET',f.base+'/materials/'+copy.material_id+'/original')).statusCode,200);
  assert.equal((await f.send('DELETE',f.base+'/materials/'+copy.material_id)).statusCode,204);await runStorageLifecycle(f.pool,f.blobs,{materialRetentionDays:0,orphanUploadGraceHours:0,ownerScope:f.owner});assert.equal(await f.blobs.getIfExists(u.key),null);
 }finally{await f.close();}
});

test('a failed post-conversion confirmation cleans up raw and orphan derivative after grace',options,async()=>{
 const f=await fixture();try{
  const u=await f.upload(await docSample());assert.equal((await f.send('POST',u.path,u.completion)).statusCode,202);const head=f.blobs.headVersion!;f.blobs.headVersion=async key=>key.includes('/converted-')?null:head(key);
  await f.pool.query("UPDATE bb_outbox SET delivery_attempts=36 WHERE owner_user_id=$1 AND event_type='upload.complete_requested'",[f.owner]);assert.equal(await runUploadConfirmationOnce(f.pool,f.blobs),'failed');f.blobs.headVersion=head;
  const output=(await f.pool.query('SELECT conversion_result FROM bb_upload_confirmations WHERE upload_id=$1',[u.ticket.upload_id])).rows[0].conversion_result;assert.ok(output);
  const result=await runStorageLifecycle(f.pool,f.blobs,{materialRetentionDays:0,orphanUploadGraceHours:0,ownerScope:f.owner,now:()=>new Date(Date.now()+2*3600000)});assert.equal(result.purged,2,JSON.stringify(result));assert.equal(await f.blobs.getIfExists(u.key),null);assert.equal(await f.blobs.getIfExists(output.object_key),null);
 }finally{await f.close();}
});

test('reupload after deletion creates a fresh derivative instead of reviving a retired key',options,async()=>{
 const f=await fixture();try{const bytes=await docSample(),u=await f.upload(bytes,'audit.doc','audit'),m=await finish(f,u),oldKey=(await f.pool.query('SELECT object_key FROM bb_material_versions WHERE id=$1',[m.material_id])).rows[0].object_key;
  assert.equal((await f.send('DELETE',f.base+'/materials/'+m.material_id)).statusCode,204);await runStorageLifecycle(f.pool,f.blobs,{materialRetentionDays:0,orphanUploadGraceHours:0,ownerScope:f.owner});const next=await finish(f,await f.upload(bytes,'new.doc','audit'));assert.notEqual(next.material_id,m.material_id);assert.notEqual((await f.pool.query('SELECT object_key FROM bb_material_versions WHERE id=$1',[next.material_id])).rows[0].object_key,oldKey);
 }finally{await f.close();}
});

test('changed derivative cannot pass the stored conversion identity or be silently overwritten',options,async()=>{
 const f=await fixture();try{
  const u=await f.upload(await docSample());await f.send('POST',u.path,u.completion);const head=f.blobs.headVersion!;f.blobs.headVersion=async key=>key.includes('/converted-')?null:head(key);assert.equal(await runUploadConfirmationOnce(f.pool,f.blobs),'retry');f.blobs.headVersion=head;
  const saved=(await f.pool.query('SELECT conversion_result FROM bb_upload_confirmations WHERE upload_id=$1',[u.ticket.upload_id])).rows[0].conversion_result;const corrupt=Buffer.alloc(Number(saved.byte_size),65);await f.blobs.put(saved.object_key,corrupt,DOCX);
  await f.pool.query('UPDATE bb_outbox SET next_attempt_at=now() WHERE owner_user_id=$1',[f.owner]);assert.equal(await runUploadConfirmationOnce(f.pool,f.blobs),'retry');assert.equal(digest((await f.blobs.getIfExists(saved.object_key))!),digest(corrupt));assert.equal((await f.pool.query('SELECT count(*)::int n FROM bb_material_versions WHERE owner_user_id=$1',[f.owner])).rows[0].n,0);
 }finally{await f.close();}
});

test('expired conversion lease cannot adopt; the replacement lease safely resumes persisted work',options,async()=>{
 const f=await fixture();try{
  const u=await f.upload(await docSample());await f.send('POST',u.path,u.completion);const lease=await claimUploadConfirmation(f.pool,1);assert.ok(lease);const read=f.blobs.readToFile!;let delayed=false;
  f.blobs.readToFile=async(...args)=>{if(!delayed){delayed=true;await new Promise(r=>setTimeout(r,1200));}return read(...args);};assert.equal(await processUploadConfirmation(f.pool,f.blobs,lease),'lease_lost');f.blobs.readToFile=read;
  assert.equal((await f.pool.query('SELECT count(*)::int n FROM bb_material_versions WHERE owner_user_id=$1',[f.owner])).rows[0].n,0);assert.equal(await runUploadConfirmationOnce(f.pool,f.blobs),'completed');assert.equal((await f.send('POST',u.path,u.completion)).statusCode,200);
 }finally{await f.close();}
});

let xlsFixture:Promise<Buffer>|undefined;
async function xlsSample(){return xlsFixture??=(async()=>{const dir=await mkdtemp(join(tmpdir(),'bb-xls-fixture-'));try{const file=join(dir,'source.xls');await execute(python,['-c',"import xlwt,sys;w=xlwt.Workbook();s=w.add_sheet('Financials');s.write_merge(0,0,0,1,'Synthetic 2026 financials');s.write(1,0,'Cash');s.write(1,1,12345.67);s.write(2,1,-0.01);d=w.add_sheet('Details');d.visibility=1;d.write(0,0,'00123');w.save(sys.argv[1])",file]);return await readFile(file);}finally{await rm(dir,{recursive:true,force:true});}})();}
for(const kind of ['update','qa','generation'])for(const direct of [false,true])test('XLS becomes verified XLSX with original receipt and download '+kind+' '+direct,options,async()=>{
 const f=await fixture(kind);try{const bytes=await xlsSample(),u=await f.upload(bytes,'financials.XLS','other',direct);const pending=await f.send('POST',u.path,u.completion);assert.equal(pending.statusCode,202);assert.equal(pending.json().processing_stage,'converting');assert.equal((await f.pool.query('SELECT count(*)::int n FROM bb_material_versions')).rows[0].n,0);await f.reopen();const m=await finish(f,u);assert.equal(m.filename,'financials.xlsx');assert.equal(m.media_type,XLSX);assert.equal(m.source_document.media_type,XLS);assert.equal(m.source_document.converter_version,'legacy-xlsx-v1');assert.equal(m.source_document.sha256,digest(bytes));assert.equal(Object.hasOwn(m.source_document,'object_key'),false);assert.equal(materialUploadReceiptMatches(u.declaration,m),true);assert.equal(digest((await f.send('GET',f.base+'/materials/'+m.material_id+'/original')).rawPayload),digest(bytes));const download=await f.send('GET',f.base+'/materials/'+m.material_id+'/download');assert.equal(digest(download.rawPayload),m.sha256);const dir=await mkdtemp(join(tmpdir(),'bb-read-xlsx-'));try{const path=join(dir,'output.xlsx');await writeFile(path,download.rawPayload);await execute(python,['-c',"from openpyxl import load_workbook;import sys;w=load_workbook(sys.argv[1],data_only=True);assert w['Financials']['B2'].value==12345.67;assert w['Financials']['B3'].value==-0.01;assert w['Details']['A1'].value=='00123';assert w['Details'].sheet_state=='hidden'",path]);}finally{await rm(dir,{recursive:true,force:true});}assert.equal((await f.pool.query('SELECT count(*)::int n FROM bb_runs')).rows[0].n,0);assert.equal((await f.pool.query('SELECT count(*)::int n FROM bb_model_call_attempts')).rows[0].n,0);
 }finally{await f.close();}
});
test('renamed duplicate XLS reuses canonical bytes and source pins survive until final live copy is deleted',options,async()=>{const f=await fixture();try{const bytes=await xlsSample(),a=await f.upload(bytes,'first.xls','other'),first=await finish(f,a),b=await f.upload(bytes,'renamed.xls','other'),again=await finish(f,b);assert.equal(first.material_id,again.material_id);assert.equal(materialUploadReceiptMatches(b.declaration,again),true);const row=(await f.pool.query('SELECT source_document FROM bb_material_versions WHERE id=$1',[first.material_id])).rows[0];assert.equal((await f.pool.query('SELECT bb_material_source_bytes_pinned($1,$2) pinned',[f.owner,row.source_document.object_key])).rows[0].pinned,true);await f.pool.query('UPDATE bb_material_versions SET deleted_at=now() WHERE id=$1',[first.material_id]);assert.equal((await f.pool.query("SELECT count(*)::int n FROM bb_storage_tombstones WHERE object_kind='material_source' AND object_key=$1",[row.source_document.object_key])).rows[0].n,1);}finally{await f.close();}});
test('invalid XLS fails durably with Excel guidance without adopting any material or changing a QA draft',options,async()=>{const f=await fixture('qa');try{const before=(await f.send('GET',f.base+'/qa')).json(),u=await f.upload(Buffer.from('not a workbook'),'invalid.xls','other');assert.equal((await f.send('POST',u.path,u.completion)).statusCode,202);assert.equal(await runUploadConfirmationOnce(f.pool,f.blobs),'failed');await f.reopen();const error=await f.send('POST',u.path,u.completion);assert.equal(error.statusCode,422);assert.equal(error.json().code,'MATERIAL_XLS_CONVERSION_FAILED');assert.match(error.json().message,/Excel.*\.xlsx/);assert.deepEqual((await f.send('GET',f.base+'/qa')).json().draft,before.draft);assert.equal((await f.pool.query('SELECT count(*)::int n FROM bb_material_versions')).rows[0].n,0);}finally{await f.close();}});

test('XLS rejection events pass the strict ops log consumer without pausing the evidence gate',options,async()=>{
 const f=await fixture('qa');try{
  const u=await f.upload(Buffer.from('synthetic invalid workbook'),'invalid.xls','other');
  assert.equal((await f.send('POST',u.path,u.completion)).statusCode,202);
  assert.equal(await runUploadConfirmationOnce(f.pool,f.blobs),'failed');
  const rejected=await f.send('POST',u.path,u.completion);assert.equal(rejected.statusCode,422);assert.equal(rejected.json().code,'MATERIAL_XLS_CONVERSION_FAILED');
  const events:LogRecord[]=[];
  for(let i=0;i<10;i++){
   const forwarded=await forwardLogs(f.pool,{name:'synthetic_xls_ops',deliver:async rows=>{events.push(...rows);}},{batchSize:500});
   assert.equal(forwarded.failed,0);if(!forwarded.claimed)break;
  }
  assert.ok(events.some(r=>(r.event.error as {code?:string}|null)?.code==='MATERIAL_XLS_CONVERSION_FAILED'));
  assert.equal((await f.pool.query("SELECT count(*)::int n FROM bb_outbox WHERE aggregate_type='observability' AND delivered_at IS NULL")).rows[0].n,0);
  assert.equal((await gateState(f.pool)).state,'open');
 }finally{await f.close();}
});
