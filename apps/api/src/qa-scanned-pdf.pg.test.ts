import assert from 'node:assert/strict';
import test from 'node:test';
import {randomUUID} from 'node:crypto';
import {Pool} from 'pg';
import {PDFDocument} from 'pdf-lib';
import {BlobServiceClient} from '@azure/storage-blob';
import {DIRECT_UPLOAD_TRANSPORT,UPLOAD_TRANSPORT_HEADER} from '@bondbuddy/contracts';
import {createServer} from './server.js';
import {azureBlobs,digest} from './data.js';
import {completeStoredUpload,prepareStoredUpload} from './complete-upload.js';
import {pngSample} from './upload-safety.samples.js';
import {isolatedTestDatabase} from './test-database.js';
const database=await isolatedTestDatabase(undefined,'qa-scanned-pdf'),storage=process.env.BB_TEST_AZURITE_CONNECTION_STRING;
test('QA supplementary scan upload: API transfer, direct completion, retry, owner isolation and unchanged bytes',{skip:!database||!storage},async()=>{
 const pool=new Pool({connectionString:database}),owner='qa-scan-'+randomUUID(),container='qa-scan-'+randomUUID();let actor=owner;
 const blobs=azureBlobs(storage!,container),origin='http://bondbuddy.test';
 const app=createServer({pool,blobs:{...blobs,createUploadUrl:async()=> 'https://synthetic-storage.invalid/not-requested'},directBlobUploads:true,allowedOrigin:origin,principal:async()=>({userId:actor,csrfVerified:true})});
 const send=(method:string,url:string,payload?:unknown,headers:Record<string,string>={})=>app.inject({method:method as any,url,payload:payload as any,headers:{origin,...(Buffer.isBuffer(payload)?{'content-type':'application/octet-stream'}:{}),...headers}});
 try{
  await pool.query('INSERT INTO bb_users(id,username) VALUES($1,$2)',[owner,'qs'+randomUUID().replaceAll('-','').slice(0,20)]);
  const project=await send('POST','/api/v1/projects',{name:'Synthetic scan QA',kind:'qa',issuer_name:null,market:null,offering:null});assert.equal(project.statusCode,201,project.body);
  const id=project.json().project_id,base=`/api/v1/projects/${id}/materials/uploads`;
  const document=await PDFDocument.create(),image=await document.embedPng(pngSample);document.addPage([612,792]).drawImage(image,{x:0,y:0,width:612,height:792});
  const bytes=Buffer.from(await document.save()),declaration={byte_size:bytes.length,sha256:digest(bytes)};
  const begin=async(headers:Record<string,string>={})=>{const r=await send('POST',base,{...declaration,filename:'synthetic-scan.pdf',role:'other',media_type:'application/pdf'},headers);assert.equal(r.statusCode,201,r.body);return r.json();};
  const session=await begin();actor='foreign-owner';assert.equal((await send('PUT',session.upload_url,bytes)).statusCode,404);actor=owner;
  const put=await send('PUT',session.upload_url,bytes);assert.equal(put.statusCode,204,put.body);
  const complete=()=>send('POST',`${base}/${session.upload_id}/complete`,declaration);
  const result=await complete();assert.equal(result.statusCode,200,result.body);assert.equal((await complete()).json().material_id,result.json().material_id);
  const saved=(await pool.query('SELECT * FROM bb_material_versions WHERE upload_id=$1',[session.upload_id])).rows[0];assert.deepEqual(await blobs.get(saved.object_key),bytes);
  // Direct object completion must apply the same trusted project/role policy.
  const direct=await begin({[UPLOAD_TRANSPORT_HEADER]:DIRECT_UPLOAD_TRANSPORT}),row=(await pool.query('SELECT * FROM bb_uploads WHERE id=$1',[direct.upload_id])).rows[0];
  assert.equal(row.upload_transport,DIRECT_UPLOAD_TRANSPORT);
  await blobs.put(row.object_key,bytes,'application/pdf');
  const prepared=await prepareStoredUpload(pool,blobs,owner,id,row.id,declaration);
  await pool.query("UPDATE bb_projects SET kind='generation' WHERE id=$1",[id]);
  await assert.rejects(completeStoredUpload(pool,blobs,owner,id,row.id,declaration,randomUUID(),{prepared}),(e:any)=>e.status===503&&e.message==='UPLOAD_REVERIFY_REQUIRED');
  await pool.query("UPDATE bb_projects SET kind='qa' WHERE id=$1",[id]);
  const reused=await completeStoredUpload(pool,blobs,owner,id,row.id,declaration,randomUUID());assert.equal(reused.material_id,saved.id);
  assert.equal(Number((await pool.query('SELECT count(*) n FROM bb_jobs WHERE project_id=$1',[id])).rows[0].n),0,'QA PDF upload waits for the explicit answer task, not the disabled legacy OCR queue');
  const bad=Buffer.from('malformed PDF'),badDeclaration={byte_size:bad.length,sha256:digest(bad)};
  const badSession=await send('POST',base,{...badDeclaration,filename:'bad.pdf',role:'other',media_type:'application/pdf'});
  assert.equal((await send('PUT',badSession.json().upload_url,bad)).statusCode,422);
 }finally{await app.close();await pool.end();await BlobServiceClient.fromConnectionString(storage!).getContainerClient(container).deleteIfExists();}
});
