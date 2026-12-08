// Synthetic authoring outcome; real PostgreSQL, Word promotion, API download and continuation.
import assert from 'node:assert/strict';
import test from 'node:test';
import {randomUUID} from 'node:crypto';
import {readFile} from 'node:fs/promises';
import {grantCredits,reserveCreditLots} from '../../api/dist/billing.js';
import {Pool} from 'pg';
import {createServer} from '@bondbuddy/api';
import {digest,type PrivateBlobs} from '@bondbuddy/api/data';
import {inputManifestHash} from '@bondbuddy/api/production-rule-pin';
import {emptyUpdateDetails} from '@bondbuddy/contracts';
import {isolatedTestDatabase} from './test-database.js';
import {makeWorkerDocxFixture} from './docx-test-fixture.js';
import {runPipelineOnce} from './run-pipeline.js';

const database=await isolatedTestDatabase(undefined,'revision-only-delivery');
test('single revision -> one stored artifact -> current manuscript -> next locked update and owner isolation',{skip:!database,timeout:60000},async()=>{
  const pool=new Pool({connectionString:database}),objects=new Map<string,Buffer>();
  const blobs:PrivateBlobs={put:async(k,b)=>{objects.set(k,b);},get:async k=>{const b=objects.get(k);if(!b)throw Error('missing');return b;},
    getIfExists:async k=>objects.get(k)??null,getIfExistsBounded:async(k,max)=>{const b=objects.get(k);return b&&b.length<=max?b:null;},
    exists:async k=>objects.has(k),delete:async k=>{objects.delete(k);}};
  const owner=randomUUID(),project=randomUUID(),run=randomUUID(),job=randomUUID(),origin='http://bondbuddy.test';
  let active=owner;
  const app=createServer({pool,blobs,allowedOrigin:origin,principal:async()=>({userId:active,csrfVerified:true})});
  const send=(method:string,url:string,payload?:unknown)=>app.inject({method:method as never,url,payload:payload as never,headers:{origin}});
  const details={...emptyUpdateDetails(),authoring_mode:'unified_v1' as const,target_reporting_periods:[{start:'2025-01-01',end:'2025-12-31',period_kind:'annual',scope:'consolidated',status:'user_asserted',evidence_refs:[]}]};
  const manifest={issuer_name:'合成发行人',market:'sse',offering:'private',materials:[],update_details:details,
    prospectus_selection:{revision:0,version_id:null},authoring:{version:'unified_v1',word_delivery_policy:'revision_only_v1',source_prospectuses:[],requirements:[],knowledge:[],knowledge_status:'authoring_reference_not_compliance_approval'}};
  const hash=inputManifestHash(manifest),bytes=makeWorkerDocxFixture({externalLink:false,text:'合成发行人：2025年度净资产120万元。'});
  try{
    const migration=await readFile(new URL('../../../db/migrations/0176_update_revision_only_delivery.sql',import.meta.url),'utf8');
    await pool.query(migration);await pool.query(migration);
    await pool.query('INSERT INTO bb_users(id,username) VALUES($1,$2)',[owner,'single_'+owner.slice(0,8)]);
    await pool.query("INSERT INTO bb_projects(id,owner_user_id,name,issuer_name,kind,market,offering,update_details) VALUES($1,$2,'Synthetic revision only','合成发行人','update','sse','private',$3)",[project,owner,details]);
    await pool.query("INSERT INTO bb_input_revisions(project_id,revision,owner_user_id,draft_revision,input_hash,manifest,material_versions,requirement_message_ids) VALUES($1,1,$2,1,$3,$4,'[]','[]')",[project,owner,hash,manifest]);
    await pool.query('UPDATE bb_projects SET latest_input_revision=1 WHERE id=$1',[project]);
    await pool.query("INSERT INTO bb_runs(id,owner_user_id,project_id,input_revision,input_hash,execution_request_id,task_kind,request_hash,state,channel,billing_mode) VALUES($1,$2,$3,1,$4,$1,'update',$4,'queued','production','platform_trial')",[run,owner,project,hash]);
    const price=randomUUID(),quote=randomUUID(),reservation=randomUUID();
    const c=await pool.connect();
    try{
      await c.query('BEGIN');
      await grantCredits(c,{owner,source:'existing_grant',key:'single-test-'+owner,points:100,expiresAt:null,actor:'synthetic-test',reason:'Isolated single-revision regression'});
      await c.query("INSERT INTO bb_credit_price_versions(id,prices,effective_at,actor,reason) VALUES($1,$2,now(),'synthetic-test','Synthetic price')",[price,{annual:10}]);
      await c.query("INSERT INTO bb_credit_quotes(id,owner_user_id,project_id,input_revision,input_hash,price_version,task_type,points,reason) VALUES($1,$2,$3,1,$4,$5,'annual',10,'Synthetic quote')",[quote,owner,project,hash,price]);
      await c.query("INSERT INTO bb_credit_reservations(id,owner_user_id,run_id,quote_id,points,billing_policy) VALUES($1,$2,$3,$4,10,'on_delivery')",[reservation,owner,run,quote]);
      await reserveCreditLots(c,owner,reservation,10n);
      await c.query("UPDATE bb_runs SET billing_mode='fixed_credits',reservation_id=$2 WHERE id=$1",[run,reservation]);
      await c.query('COMMIT');
    }catch(error){await c.query('ROLLBACK');throw error;}finally{c.release();}
    await pool.query("INSERT INTO bb_jobs(id,owner_user_id,run_id,job_type,subtype,state,stage) VALUES($1,$2,$3,'update','default','queued','queued')",[job,owner,run]);
    let authoringCalls=0;
    assert.equal(await runPipelineOnce({pool,blobs,runKinds:['update'],stages:[{name:'word_delivery',run:async()=>{authoringCalls++;return {kind:'deliver',bytes,deliveryPolicy:'generated_revision_v1',wordSummary:{delivery_policy:'generated_revision_v1',writer_version:'bondbuddy-file-word-1.0.0',content_review:'not_performed',baseline_kind:'project_output',source_sha256:null,baseline_hash:null,effective_baseline_sha256:null,plan_hash:null,replacements:null,columns:null,pending:null,pending_review:[]}};}}],onUnexpectedError:e=>assert.fail(JSON.stringify(e))}),'succeeded');
    assert.equal(authoringCalls,1);
    const credit=(await pool.query('SELECT state,charged_points FROM bb_credit_reservations WHERE id=$1',[reservation])).rows[0];
    assert.equal(credit.state,'settled');assert.equal(Number(credit.charged_points),10);
    assert.equal((await pool.query("SELECT count(*)::int n FROM bb_credit_events WHERE run_id=$1 AND kind='settle'",[run])).rows[0].n,1);
    const ready=(await pool.query('SELECT bb_update_word_delivery_ready(r) ready FROM bb_runs r WHERE id=$1',[run])).rows[0];assert.equal(ready.ready,true);

    const stored=(await pool.query('SELECT * FROM bb_artifact_versions WHERE run_id=$1',[run])).rows;
    assert.equal(stored.length,1);
    const pair=(await pool.query("SELECT checkpoint#>'{stages,word_delivery_pair}' value FROM bb_jobs WHERE id=$1",[job])).rows[0].value;
    assert.equal(pair.revision_artifact_id,stored[0].id);assert.equal(pair.clean_artifact_id,undefined);
    const result=await send('GET',`/api/v1/artifacts/${stored[0].id}`);assert.equal(result.statusCode,200,result.body);
    assert.equal(result.json().word_delivery.delivery_policy,'generated_revision_v1');assert.equal(result.json().word_delivery.clean_artifact_id,undefined);
    const downloaded=await send('GET',result.json().download_url);assert.equal(downloaded.statusCode,200,downloaded.body);assert.equal(digest(downloaded.rawPayload),digest(bytes));
    const versions=await send('GET',`/api/v1/projects/${project}/prospectus-versions`);assert.equal(versions.statusCode,200,versions.body);
    const v=versions.json().versions[0];assert.equal(v.artifact_id,stored[0].id);assert.equal(v.revision_artifact_id,v.artifact_id);assert.equal(versions.json().current_version_id,v.version_id);
    const history=await send('GET',`/api/v1/projects/${project}/artifacts`);assert.equal(history.statusCode,200,history.body);assert.equal(history.json().items.length,1);
    const assistant=await send('GET',`/api/v1/assistant/projects/${project}`);assert.equal(assistant.statusCode,200,assistant.body);assert.equal(assistant.json().results[0].pin.artifact_id,v.artifact_id);
    const current=await send('GET',`/api/v1/projects/${project}`),messages=await send('GET',`/api/v1/projects/${project}/messages`);
    const pin=messages.json().project_message_set_ref;
    const missingReport=await send('POST',`/api/v1/projects/${project}/input-revisions`,{draft_revision:current.json().draft_revision,material_versions:[],requirement_message_ids:pin.message_ids,project_message_set_ref:pin});
    assert.equal(missingReport.statusCode,422,missingReport.body);
    assert.equal(missingReport.json().field_errors[0].code,'UPDATE_FINANCIAL_MATERIALS_REQUIRED');
    const report=randomUUID(),upload=randomUUID(),reportKey=`users/${owner}/projects/${project}/materials/${report}`;
    objects.set(reportKey,bytes);
    await pool.query(`INSERT INTO bb_uploads(id,owner_user_id,project_id,filename,declared_media_type,byte_size,sha256,role,object_key,expires_at,state)
      VALUES($1,$2,$3,'synthetic-audit.docx','application/vnd.openxmlformats-officedocument.wordprocessingml.document',$4,$5,'audit',$6,now()+interval '1 hour','completed')`,[upload,owner,project,bytes.length,digest(bytes),reportKey]);
    await pool.query(`INSERT INTO bb_material_versions(id,version,owner_user_id,project_id,upload_id,role,filename,media_type,byte_size,sha256,object_key,state)
      VALUES($1,1,$2,$3,$4,'audit','synthetic-audit.docx','application/vnd.openxmlformats-officedocument.wordprocessingml.document',$5,$6,$7,'persisted')`,[report,owner,project,upload,bytes.length,digest(bytes),reportKey]);
    const next=await send('POST',`/api/v1/projects/${project}/input-revisions`,{draft_revision:current.json().draft_revision,material_versions:[{material_id:report,material_version:1}],requirement_message_ids:pin.message_ids,project_message_set_ref:pin});
    assert.equal(next.statusCode,201,next.body);
    const locked=(await pool.query('SELECT manifest FROM bb_input_revisions WHERE project_id=$1 AND revision=$2',[project,next.json().input_revision])).rows[0].manifest;
    assert.equal(locked.authoring.word_delivery_policy,'revision_only_v1');assert.equal(locked.authoring.previous_output.artifact_id,v.artifact_id);
    const legacyManifest={...manifest,authoring:{...manifest.authoring,word_delivery_policy:undefined}};
    await pool.query("INSERT INTO bb_input_revisions(project_id,revision,owner_user_id,draft_revision,input_hash,manifest,material_versions,requirement_message_ids) VALUES($1,99,$2,1,$3,$4,'[]','[]')",[project,owner,inputManifestHash(legacyManifest),legacyManifest]);
    const legacy=(await pool.query('SELECT bb_update_word_delivery_ready(jsonb_populate_record(r,$2::jsonb)) ready FROM bb_runs r WHERE id=$1',[run,JSON.stringify({input_revision:99})])).rows[0];assert.equal(legacy.ready,false,'legacy input cannot settle without its clean artifact');

    active=randomUUID();assert.equal((await send('GET',`/api/v1/artifacts/${stored[0].id}`)).statusCode,404);
  }finally{await app.close();await pool.end();}
});
