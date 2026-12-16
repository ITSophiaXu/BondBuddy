// Existing real wallet functions; synthetic manifests, no worker or model.
import test from 'node:test';
import assert from 'node:assert/strict';
import {Pool} from 'pg';
import {PROJECT_QA_PRICE,LEGACY_PROJECT_QA_PRICE,type QaInput} from '@bondbuddy/contracts';
import {transaction,uid,digest} from './data.js';
import {grantCredits,creditBalanceExact} from './billing.js';
import {auditCredits} from './billing-audit.js';
import {reserveQaCredits} from './project-qa.js';
import {createServer} from './server.js';
import {isolatedTestDatabase} from './test-database.js';
const database=await isolatedTestDatabase(undefined,'qa-fixed-task');
test('prepared QA has one 12000 reservation for multiple questions and no metered offer, even with old pilot flags',{skip:!database},async()=>{
 const pool=new Pool({connectionString:database}),owner=uid(),project=uid(),run=uid(),preparation=uid();
 const previous=process.env.BB_USAGE_BILLING_QA_ENABLED;process.env.BB_USAGE_BILLING_QA_ENABLED='1';
 const app=createServer({pool,enableOutcomePricing:true,paymentProviders:[],principal:async()=>({userId:owner,csrfVerified:true}),allowedOrigin:'http://fixed.test'});
 try{
  await pool.query('INSERT INTO bb_users(id,username) VALUES($1,$2)',[owner,'qa_fixed_'+owner.replaceAll('-','').slice(0,20)]);
  await transaction(pool,c=>grantCredits(c,{owner,source:'existing_grant',key:uid(),points:50000,expiresAt:null,actor:'synthetic',reason:'Isolated test only'}));
  await pool.query("INSERT INTO bb_projects(id,owner_user_id,name,kind) VALUES($1,$2,'Synthetic QA','generation')",[project,owner]);
  const manifest:QaInput={version:'project-qa-v1',operation:'answer',project_name:'Synthetic QA',source:{filename:'synthetic.docx',asset:{kind:'material',pin:{source_project_id:project,material_id:uid(),material_version:1,sha256:digest('synthetic')}}},preparation_id:preparation,questions:[{id:'q0',start:0,end:0,question:'Question one'},{id:'q1',start:1,end:1,question:'Question two'}],materials:[],requirements:'',cases:[],price_version:PROJECT_QA_PRICE.version,points:12000};
  const hash=digest(JSON.stringify(manifest));
  await pool.query("INSERT INTO bb_input_revisions(project_id,revision,owner_user_id,draft_revision,input_hash,manifest,material_versions,requirement_message_ids) VALUES($1,1,$2,1,$3,$4,'[]','[]')",[project,owner,hash,manifest]);
  await pool.query("INSERT INTO bb_runs(id,owner_user_id,project_id,input_revision,input_hash,execution_request_id,task_kind,request_hash,state) VALUES($1,$2,$3,1,$4,$1,'generation',$4,'queued')",[run,owner,project,hash]);
  await pool.query("INSERT INTO bb_project_qa_runs(run_id,owner_user_id,project_id,sequence,operation,manifest,input_hash) VALUES($1,$2,$3,1,'answer',$4,$5)",[run,owner,project,manifest,hash]);
  await pool.query('INSERT INTO bb_project_qa_drafts(owner_user_id,project_id,revision,draft) VALUES($1,$2,1,$3)',[owner,project,{preparation_id:preparation,questions:manifest.questions,materials:[],requirements:'',use_knowledge:false}]);
  const workspace=await app.inject({method:'GET',url:`/api/v1/projects/${project}/qa`});assert.equal(workspace.statusCode,200,workspace.body);
  assert.deepEqual(workspace.json().price,{points:'12000',version:PROJECT_QA_PRICE.version});assert.equal(workspace.json().usage_billing_available,undefined);
  await transaction(pool,c=>reserveQaCredits(c,owner,{id:run,owner_user_id:owner,input_hash:hash},manifest));
  assert.deepEqual(await creditBalanceExact(pool,owner),{available:38000n,frozen:12000n});assert.equal((await auditCredits(pool,owner)).consistent,true);
  const quote=(await pool.query('SELECT points,unit_points,question_count,price_version FROM bb_project_qa_quotes WHERE run_id=$1',[run])).rows[0];assert.equal(quote.points,'12000');assert.equal(quote.question_count,2);assert.equal(quote.price_version,PROJECT_QA_PRICE.version);
  await pool.query("UPDATE bb_runs SET state='failed' WHERE id=$1",[run]);assert.deepEqual(await creditBalanceExact(pool,owner),{available:50000n,frozen:0n});
  assert.equal(LEGACY_PROJECT_QA_PRICE.points,60);assert.equal((await auditCredits(pool,owner)).consistent,true);
 }finally{if(previous===undefined)delete process.env.BB_USAGE_BILLING_QA_ENABLED;else process.env.BB_USAGE_BILLING_QA_ENABLED=previous;await app.close();await pool.end();}
});
