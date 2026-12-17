import assert from 'node:assert/strict';
import {randomUUID} from 'node:crypto';
import {test} from 'node:test';
import {Pool} from 'pg';
import {BlobServiceClient} from '@azure/storage-blob';
import {legacyOfficeUploadFieldError} from '@bondbuddy/contracts';
import {createServer} from './server.js';
import {runUploadConfirmationOnce} from './upload-confirmation.js';
import {azureBlobs,digest} from './data.js';
import {DOCX,PDF,XLSX,docxSample,pdfSample,xlsxSample} from './upload-safety.samples.js';
import {isolatedTestDatabase} from './test-database.js';

const connection=await isolatedTestDatabase();
const blobConnection=process.env.BB_TEST_AZURITE_CONNECTION_STRING;
test('QA Office uploads reject mismatched declarations, convert legacy XLS and preserve completed receipts',
 {skip:!connection||!blobConnection},async()=>{
 const pool=new Pool({connectionString:connection}),owner=`qa-upload-${randomUUID()}`,container=`qa-office-${randomUUID()}`;
 const blobs=azureBlobs(blobConnection!,container),origin='http://bondbuddy.test';
 const app=createServer({pool,blobs,allowedOrigin:origin,principal:async()=>({userId:owner,csrfVerified:true})});
 const send=(method:string,url:string,payload?:unknown)=>app.inject({method:method as any,url,payload:payload as any,headers:{origin,...(Buffer.isBuffer(payload)?{'content-type':'application/octet-stream'}:{})}});
 const rejects=(r:Awaited<ReturnType<typeof send>>,format:'doc'|'xls')=>{assert.equal(r.statusCode,422,r.body);assert.equal(r.json().code,'MATERIAL_FORMAT_UNSUPPORTED');assert.deepEqual(r.json().field_errors,[legacyOfficeUploadFieldError(format)]);assert.equal(r.json().retryable,false);};
 try{
  await pool.query('INSERT INTO bb_users(id,username) VALUES($1,$2)',[owner,'q'+randomUUID().replaceAll('-','').slice(0,20)]);
  const created=await send('POST','/api/v1/projects',{name:'Synthetic QA Office policy',kind:'qa',issuer_name:null,market:null,offering:null});
  assert.equal(created.statusCode,201,created.body);const projectId=created.json().project_id,base=`/api/v1/projects/${projectId}/materials/uploads`;
  const declaration={role:'other',byte_size:32,sha256:'a'.repeat(64)};
  for(const [filename,media_type,format] of [

   ['OLD.XLS',XLSX,'xls'],['renamed.docx','application/msword','doc'],
  ] as const)rejects(await send('POST',base,{...declaration,filename,media_type}),format);
  assert.equal(Number((await pool.query('SELECT count(*) n FROM bb_uploads WHERE project_id=$1',[projectId])).rows[0].n),0);
  for(const [filename,media_type,bytes] of [['valid.DOCX',DOCX,await docxSample()],['valid.xlsx',XLSX,await xlsxSample()],['valid.pdf',PDF,pdfSample()]] as const){
   const identity={byte_size:bytes.length,sha256:digest(bytes)},start=await send('POST',base,{...identity,role:'other',filename,media_type});
   assert.equal(start.statusCode,201,start.body);const uploaded=await send('PUT',start.json().upload_url,bytes);assert.equal(uploaded.statusCode,204,uploaded.body);
   const complete=await send('POST',`${base}/${start.json().upload_id}/complete`,identity);assert.equal(complete.statusCode,200,complete.body);
  }
  // Old pending XLS uploads enter conversion on renewal/PUT/completion; invalid bytes fail durably.
  const seed=async(format:'doc'|'xls',state:string)=>{
   const id=randomUUID(),bytes=Buffer.alloc(32,7),key=`users/${owner}/projects/${projectId}/uploads/${id}`;
   await pool.query(`INSERT INTO bb_uploads(id,owner_user_id,project_id,filename,declared_media_type,byte_size,sha256,role,object_key,expires_at,state)
    VALUES($1,$2,$3,$4,$5,$6,$7,'other',$8,now()+interval '15 minutes',$9)`,[id,owner,projectId,'legacy.'+format,format==='doc'?'application/msword':'application/vnd.ms-excel',bytes.length,digest(bytes),key,state]);
   return {id,bytes,key,identity:{byte_size:bytes.length,sha256:digest(bytes)}};
  };
  for(const format of ['xls'] as const){const u=await seed(format,'uploading');
   assert.equal((await send('POST',`${base}/${u.id}/session`,u.identity)).statusCode,200);
   assert.equal((await send('PUT',`${base}/${u.id}/bytes`,u.bytes)).statusCode,204);
   assert.equal((await send('POST',`${base}/${u.id}/complete`,u.identity)).statusCode,202);
   assert.equal(await runUploadConfirmationOnce(pool,blobs),'failed');
   const failed=await send('POST',`${base}/${u.id}/complete`,u.identity);assert.equal(failed.statusCode,422);assert.equal(failed.json().code,'MATERIAL_XLS_CONVERSION_FAILED');
  }
  // Completed historical receipts are immutable and can still be confirmed/read after upgrade.
  const old=await seed('doc','completed');await blobs.put(old.key,old.bytes,'application/msword');
  await pool.query(`INSERT INTO bb_material_versions(id,version,owner_user_id,project_id,upload_id,role,filename,media_type,byte_size,sha256,object_key,state)
   VALUES($1,1,$2,$3,$1,'other','legacy.doc','application/msword',$4,$5,$6,'persisted')`,[old.id,owner,projectId,old.bytes.length,digest(old.bytes),old.key]);
  let replay=await send('POST',`${base}/${old.id}/complete`,old.identity);if(replay.statusCode===202){assert.equal(await runUploadConfirmationOnce(pool,blobs),'completed');replay=await send('POST',`${base}/${old.id}/complete`,old.identity);}assert.equal(replay.statusCode,200,replay.body);assert.equal(replay.json().material_id,old.id);
  assert.equal(Number((await pool.query('SELECT count(*) n FROM bb_runs WHERE project_id=$1',[projectId])).rows[0].n),0);
 }finally{await app.close();await pool.end();await BlobServiceClient.fromConnectionString(blobConnection!).getContainerClient(container).deleteIfExists();}
});
