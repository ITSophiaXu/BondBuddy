// Real isolated PostgreSQL/API, synthetic metadata; no worker/model/storage or settlement calls.
import test from 'node:test';import assert from 'node:assert/strict';import {randomUUID} from 'node:crypto';import {Pool} from 'pg';
import {PROJECT_QA_LIST_PRICE,type QaDraft,type ProjectFileAsset} from '@bondbuddy/contracts';
import {createServer} from './server.js';import {isolatedTestDatabase} from './test-database.js';import {digest} from './data.js';
const connection=await isolatedTestDatabase(undefined,'qa-staged-materials');
test('QA accepts materials-only drafts, keeps exact pins and rejects starting or foreign/stale inputs',{skip:!connection},async()=>{
 const pool=new Pool({connectionString:connection}),origin='http://bondbuddy.test',owner='qa-staged-'+randomUUID();
 const app=createServer({pool,allowedOrigin:origin,principal:async()=>({userId:owner,csrfVerified:true})});
 const send=(method:string,url:string,payload?:unknown)=>app.inject({method:method as any,url,payload:payload as any,headers:{origin}});
 const create=async()=>{const r=await send('POST','/api/v1/projects',{name:'Synthetic materials first QA',kind:'qa',issuer_name:null,market:null,offering:null});assert.equal(r.statusCode,201,r.body);return r.json().project_id as string;};
 const seed=async(project:string):Promise<Extract<ProjectFileAsset,{kind:'material'}>>=>{const id=randomUUID(),sha=digest(id),key='synthetic/'+id;
  await pool.query(`INSERT INTO bb_uploads(id,owner_user_id,project_id,filename,declared_media_type,byte_size,sha256,role,object_key,expires_at,state) VALUES($1,$2,$3,'synthetic.docx',$4,32,$5,'other',$6,now()+interval '1 hour','completed')`,[id,owner,project,'application/vnd.openxmlformats-officedocument.wordprocessingml.document',sha,key]);
  await pool.query(`INSERT INTO bb_material_versions(id,version,owner_user_id,project_id,upload_id,role,filename,media_type,byte_size,sha256,object_key,state) VALUES($1,1,$2,$3,$1,'other','synthetic.docx',$4,32,$5,$6,'persisted')`,[id,owner,project,'application/vnd.openxmlformats-officedocument.wordprocessingml.document',sha,key]);
  return {kind:'material',pin:{source_project_id:project,material_id:id,material_version:1,sha256:sha}};
 };
 try{
  await pool.query('INSERT INTO bb_users(id,username) VALUES($1,$2)',[owner,'qs'+randomUUID().replaceAll('-','').slice(0,20)]);
  const id=await create(),other=await create(),asset=await seed(id),foreign=await seed(other),source=await seed(id),base=`/api/v1/projects/${id}/qa`;
  const draft:QaDraft={preparation_id:null,questions:[],materials:[asset],requirements:'先上传财务材料，后上传问题清单',use_knowledge:false};
  const saved=await send('POST',base+'/draft',{expected_revision:0,draft});assert.equal(saved.statusCode,200,saved.body);assert.deepEqual(saved.json().draft,draft);assert.equal(saved.json().revision,1);
  const read=await send('GET',base);assert.equal(read.statusCode,200);assert.deepEqual(read.json().draft,draft);assert.deepEqual(read.json().runs,[]);
  for(const [suffix,body] of [['/runs',{request_id:randomUUID(),expected_revision:1,expected_points:String(PROJECT_QA_LIST_PRICE.points),price_version:PROJECT_QA_LIST_PRICE.version}],['/quote',{expected_revision:1}]] as const){const r=await send('POST',base+suffix,body);assert.equal(r.statusCode,422,r.body);assert.equal(r.json().code,'INPUT_REQUIRED',r.body);}
  assert.equal((await send('POST',base+'/draft',{expected_revision:0,draft})).statusCode,409);
  for(const change of [{materials:[foreign]},{materials:[{...asset,pin:{...asset.pin,sha256:'f'.repeat(64)}}]},{materials:[{...asset,pin:{...asset.pin,material_version:2}}]},{questions:[{id:'q0',start:0,end:0,question:'不得无清单伪造问题'}]},{included_followup_of:'unknown-run'}]){
   const r=await send('POST',base+'/draft',{expected_revision:1,draft:{...draft,...change}});assert.equal(r.statusCode,422,r.body);
  }
  const ready={...draft,source},withSource=await send('POST',base+'/draft',{expected_revision:1,draft:ready});assert.equal(withSource.statusCode,200,withSource.body);assert.deepEqual(withSource.json().draft,ready);
  const noProspectus=await send('POST',base+'/runs',{request_id:randomUUID(),expected_revision:2,expected_points:String(PROJECT_QA_LIST_PRICE.points),price_version:PROJECT_QA_LIST_PRICE.version});assert.equal(noProspectus.statusCode,422,noProspectus.body);assert.equal(noProspectus.json().code,'INPUT_REQUIRED');

  // Bypassing the picker cannot submit a PDF/legacy source, nor reserve credits.
  for(const [filename,media] of [['old.pdf','application/pdf'],['old.doc','application/msword'],['renamed.docx','application/pdf']]){
   await pool.query('UPDATE bb_material_versions SET filename=$2,media_type=$3 WHERE id=$1',[source.pin.material_id,filename,media]);
   for(const [suffix,body] of [['/draft',{expected_revision:2,draft:ready}],['/prepare',{request_id:randomUUID(),source}],['/quote',{expected_revision:2}],['/runs',{request_id:randomUUID(),expected_revision:2,expected_points:String(PROJECT_QA_LIST_PRICE.points),price_version:PROJECT_QA_LIST_PRICE.version}]]){
    const r=await send('POST',base+suffix,body);assert.equal(r.statusCode,422,r.body);assert.equal(r.json().code,'MATERIAL_FORMAT_UNSUPPORTED',r.body);assert.match(r.json().message,/问题清单仅支持 Word/);
   }
  }
  await pool.query('UPDATE bb_material_versions SET filename=$2,media_type=$3 WHERE id=$1',[source.pin.material_id,'synthetic.docx','application/vnd.openxmlformats-officedocument.wordprocessingml.document']);
  const version=randomUUID();
  await pool.query("INSERT INTO bb_prospectus_versions(id,owner_user_id,project_id,sequence,origin,filename,sha256,material_id,material_version) VALUES($1,$2,$3,1,'upload','old.pdf',$4,$5,1)",[version,owner,id,asset.pin.sha256,asset.pin.material_id]);
  await pool.query('INSERT INTO bb_prospectus_selection(owner_user_id,project_id,version_id,revision) VALUES($1,$2,$3,1)',[owner,id,version]);
  await pool.query("UPDATE bb_material_versions SET filename='old.pdf',media_type='application/pdf' WHERE id=$1",[asset.pin.material_id]);
  for(const [suffix,body] of [['/quote',{expected_revision:2}],['/runs',{request_id:randomUUID(),expected_revision:2,expected_points:String(PROJECT_QA_LIST_PRICE.points),price_version:PROJECT_QA_LIST_PRICE.version}]]){
   const r=await send('POST',base+suffix,body);assert.equal(r.statusCode,422,r.body);assert.equal(r.json().code,'MATERIAL_FORMAT_UNSUPPORTED',r.body);assert.match(r.json().message,/募集说明书仅支持 Word/);
  }
  // A PDF is still valid as a supplement; a DOCX current prospectus restores readiness.
  const word=await seed(id),wordVersion=randomUUID();
  await pool.query("INSERT INTO bb_prospectus_versions(id,owner_user_id,project_id,sequence,origin,filename,sha256,material_id,material_version) VALUES($1,$2,$3,2,'upload','new.docx',$4,$5,1)",[wordVersion,owner,id,word.pin.sha256,word.pin.material_id]);
  await pool.query('UPDATE bb_prospectus_selection SET version_id=$2,revision=2 WHERE project_id=$1',[id,wordVersion]);
  assert.equal((await send('POST',base+'/draft',{expected_revision:2,draft:{...ready,materials:[asset,word]}})).statusCode,200);
  assert.equal((await send('POST',base+'/quote',{expected_revision:3})).statusCode,200);
  assert.equal(Number((await pool.query('SELECT count(*) n FROM bb_runs WHERE project_id=$1',[id])).rows[0].n),0);
  assert.equal(Number((await pool.query('SELECT count(*) n FROM bb_credit_reservations WHERE owner_user_id=$1',[owner])).rows[0].n),0);

 }finally{await app.close();await pool.end();}
});
