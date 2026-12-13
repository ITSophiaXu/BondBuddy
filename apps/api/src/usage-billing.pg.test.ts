// Synthetic, real PostgreSQL ledger transactions. No model or production account.
import test from 'node:test';
import assert from 'node:assert/strict';
import {Pool} from 'pg';
import {auditCredits} from './billing-audit.js';
import {inspectAndIsolateBillingScope,scanAndIsolateBilling} from './billing-safety.js';
import {INITIAL_FIXED_PRICES,USAGE_COST_SCALE as S,type UsageBillingSnapshot} from '@bondbuddy/contracts';
import {isolatedTestDatabase} from './test-database.js';
import {grantCredits,publishPrices,creditBalanceExact} from './billing.js';
import {transaction,uid,digest,type PrivateBlobs} from './data.js';
import {claim,action,pauseAtCheckpoint,promoteWordArtifact,checkpointStage,finish,recordPotentialCall} from './queue.js';
import {saveSnapshotRef} from './observability.js';
import {recordProviderCallObservation,persistProviderResultObject,recordModelAttemptRuntime} from './provider-results.js';
import {inspectDocx} from './docx-inspector.js';
import {makeSyntheticDocxFixture} from './docx-fixtures.js';
import {createUsageReservation,reserveUsageRequest,settleUsageRequest,reconcilePendingUsageBilling,reconcileUsageBilling,usageBillingSummary} from './usage-billing.js';
const db=await isolatedTestDatabase(undefined,'usage-wallet');
let priceStamp=Date.now()-1000000;
const snapshot=(cap='1000',budget=cap):UsageBillingSnapshot=>({version:'synthetic-v1',multiplier_bps:'10000',cap_points:cap,budget_points:budget,platform_budget_units:String(1000n*S),rate:{version:'synthetic-rate',provider:'synthetic',model_id:'synthetic',currency:'CNY',effective_from:'2020-01-01T00:00:00Z',effective_until:'2100-01-01T00:00:00Z',verified_source_ref:'synthetic-not-an-official-price',calendar:{version:'synthetic-calendar',from:'2020-01-01',until:'2100-01-01',workdays:[]},peak_windows:[],off_peak:{input:'1',cached_input:'0.02',output:'4'},peak:{input:'2',cached_input:'0.04',output:'8'}}});
async function setup(pool:Pool,options:{owner?:string;points?:number;snapshot?:UsageBillingSnapshot;qa?:boolean;testChannel?:boolean}={}){
 const owner=options.owner??uid(),project=uid(),run=uid(),quote=uid(),version=uid(),hash='b'.repeat(64),s=options.snapshot??snapshot();
 if(!options.owner){await pool.query('INSERT INTO bb_users(id,username) VALUES($1,$2)',[owner,'usage_'+owner.replaceAll('-','').slice(0,20)]);await transaction(pool,c=>grantCredits(c,{owner,source:'existing_grant',key:uid(),points:options.points??1000,expiresAt:null,actor:'synthetic',reason:'Isolated test only'}));}
 await publishPrices(pool,{id:version,prices:INITIAL_FIXED_PRICES,effectiveAt:new Date(priceStamp++).toISOString(),actor:'synthetic',reason:'Isolated fixture'});
 await pool.query("INSERT INTO bb_projects(id,owner_user_id,name,kind) VALUES($1,$2,'synthetic usage task','generation')",[project,owner]);
 await pool.query("INSERT INTO bb_input_revisions(project_id,revision,owner_user_id,draft_revision,input_hash,manifest,material_versions,requirement_message_ids) VALUES($1,1,$2,1,$3,'{}','[]','[]')",[project,owner,hash]);
 const testGrant=options.testChannel?uid():null;
 if(testGrant)await pool.query("INSERT INTO bb_non_production_test_grants(grant_id,user_id,project_id,input_revision,input_hash,sample_manifest_sha256,taxonomy_hash,rule_pack_hash,granted_by,reason,expires_at) VALUES($1,$2,$3,1,$4,$4,$4,$4,'synthetic','Synthetic channel fixture',now()+interval '1 hour')",[testGrant,owner,project,hash]);
 await pool.query("INSERT INTO bb_runs(id,owner_user_id,project_id,input_revision,input_hash,execution_request_id,task_kind,request_hash,state,channel,test_grant_id) VALUES($1,$2,$3,1,$4,$1,'generation',$4,'queued',$5,$6)",[run,owner,project,hash,testGrant?'non_production_test':'production',testGrant]);
 if(options.qa)await pool.query("INSERT INTO bb_project_qa_runs(run_id,owner_user_id,project_id,sequence,operation,manifest,input_hash) VALUES($1,$2,$3,1,'answer',$5,$4)",[run,owner,project,hash,{questions:[{id:'q0',question:'Synthetic question',start:0,end:0}]}]);
 if(options.qa)await pool.query("INSERT INTO bb_project_qa_quotes(id,owner_user_id,run_id,input_hash,question_count,unit_points,points,price_version) VALUES($1,$2,$3,$4,1,60,60,'project-qa-question-60-v1')",[quote,owner,run,hash]);
 else await pool.query("INSERT INTO bb_credit_quotes(id,owner_user_id,project_id,input_revision,input_hash,price_version,task_type,points,reason) VALUES($1,$2,$3,1,$4,$5,'annual',1000,'synthetic source quote')",[quote,owner,project,hash,version]);
 const record={id:run,owner_user_id:owner};const reservation=await transaction(pool,c=>createUsageReservation(c,record,quote,s));
 assert.equal((await auditCredits(pool,owner)).consistent,true,'new cap reservation must audit without any request hold');
 assert.equal((await inspectAndIsolateBillingScope(pool,{kind:'wallet',owner})).status,'healthy');
 return {owner,run,quote,reservation,s};
}
const withPool=(work:(pool:Pool)=>Promise<void>)=>async()=>{const p=new Pool({connectionString:db});try{await work(p);const report=await auditCredits(p);assert.equal(report.consistent,true,JSON.stringify(report));const scan=await scanAndIsolateBilling(p);assert.ok(scan.results.every(r=>r.status==='healthy'));}finally{await p.end();}};
test('wallet cumulative rounding, unknown release, idempotency, immutable snapshot and source-preserving refund',{skip:!db},withPool(async pool=>{
 const h=await setup(pool),halfCent=String(S/200n);
 assert.equal(await transaction(pool,c=>createUsageReservation(c,{id:h.run,owner_user_id:h.owner},h.quote,{...h.s})),h.reservation);
 for(const key of ['a','b']){
  assert.equal((await transaction(pool,c=>reserveUsageRequest(c,h.owner,h.run,key,String(S)))).admitted,true);
  assert.equal((await transaction(pool,c=>reserveUsageRequest(c,h.owner,h.run,key,String(S)))).admitted,false);
  const receipt={cost_units:halfCent,fingerprint:digest(key)};
  await transaction(pool,c=>settleUsageRequest(c,h.owner,h.run,key,receipt));await transaction(pool,c=>settleUsageRequest(c,h.owner,h.run,key,receipt));
 }
 assert.equal((await usageBillingSummary(pool,h.owner,h.run))?.charged_points,'1');assert.equal((await creditBalanceExact(pool,h.owner)).available,999n);
 await assert.rejects(transaction(pool,c=>settleUsageRequest(c,h.owner,h.run,'a',{cost_units:'0',fingerprint:digest('different')})),/Conflicting/);
 await transaction(pool,c=>reserveUsageRequest(c,h.owner,h.run,'unknown',String(S)));
 await transaction(pool,c=>settleUsageRequest(c,h.owner,h.run,'unknown',{cost_units:null,fingerprint:digest('unknown')}));
 const state=await usageBillingSummary(pool,h.owner,h.run);assert.equal(state?.unknown_requests,1);assert.equal(state?.reserved_points,'0');assert.equal(state?.charged_points,'1');
 await assert.rejects(pool.query("UPDATE bb_credit_reservations SET usage_snapshot='{}' WHERE id=$1",[h.reservation]),/immutable/);
 await pool.query("UPDATE bb_runs SET state='cancelled' WHERE id=$1",[h.run]);assert.equal((await usageBillingSummary(pool,h.owner,h.run))?.finalization_pending,true);
 await reconcileUsageBilling(pool,h.owner,h.run);await reconcileUsageBilling(pool,h.owner,h.run);
 const done=await usageBillingSummary(pool,h.owner,h.run);assert.equal(done?.state,'released');assert.equal(done?.refunded_points,'1');assert.equal((await creditBalanceExact(pool,h.owner)).available,1000n);
 const events=(await pool.query("SELECT kind,sum(points)::text points FROM bb_credit_events WHERE reservation_id=$1 GROUP BY kind",[h.reservation])).rows;
 assert.equal(events.find(v=>v.kind==='settle').points,'1');assert.equal(events.find(v=>v.kind==='correction').points,'1');
 const refund=(await pool.query("SELECT cash_basis_fen::text,cash_basis_points::text FROM bb_credit_lots WHERE source_key LIKE $1",['dynamic-failure:'+h.reservation+':%'])).rows[0];assert.equal(refund.cash_basis_fen,'0');assert.equal(refund.cash_basis_points,'1');
}));
test('concurrent tasks cannot overdraw the last funded points',{skip:!db},withPool(async pool=>{
 const a=await setup(pool,{points:100}),b=await setup(pool,{owner:a.owner});
 const results=await Promise.all([a,b].map(h=>transaction(pool,c=>reserveUsageRequest(c,h.owner,h.run,'only',String(S)))));
 assert.equal(results.filter(r=>r.admitted).length,1);assert.equal((await creditBalanceExact(pool,a.owner)).available,0n);assert.equal((await creditBalanceExact(pool,a.owner)).frozen,100n);
 for(const h of [a,b]){await pool.query("UPDATE bb_runs SET state='cancelled' WHERE id=$1",[h.run]);await reconcileUsageBilling(pool,h.owner,h.run);}
 assert.equal((await creditBalanceExact(pool,a.owner)).available,100n);
}));
test('product cap continues on platform funds, while an explicit lower task budget stops',{skip:!db},withPool(async pool=>{
 const cap=await setup(pool,{points:20,snapshot:snapshot('20')});
 await transaction(pool,c=>reserveUsageRequest(c,cap.owner,cap.run,'first',String(S)));
 await transaction(pool,c=>settleUsageRequest(c,cap.owner,cap.run,'first',{cost_units:String(S),fingerprint:digest('first')}));
 assert.equal((await usageBillingSummary(pool,cap.owner,cap.run))?.charged_points,'20');assert.equal((await creditBalanceExact(pool,cap.owner)).available,0n);
 const next=await transaction(pool,c=>reserveUsageRequest(c,cap.owner,cap.run,'cap-platform',String(S)));assert.equal(next.admitted,true);
 await transaction(pool,c=>settleUsageRequest(c,cap.owner,cap.run,'cap-platform',{cost_units:String(S),fingerprint:digest('platform')}));
 assert.equal((await usageBillingSummary(pool,cap.owner,cap.run))?.charged_points,'20');
 const budget=await setup(pool,{snapshot:snapshot('100','20')});await transaction(pool,c=>reserveUsageRequest(c,budget.owner,budget.run,'budget',String(S)));
 await transaction(pool,c=>settleUsageRequest(c,budget.owner,budget.run,'budget',{cost_units:String(S),fingerprint:digest('budget')}));
 assert.equal((await transaction(pool,c=>reserveUsageRequest(c,budget.owner,budget.run,'more',String(S)))).reason,'task_budget');
 await assert.rejects(transaction(pool,c=>reserveUsageRequest(c,uid(),cap.run,'foreign',String(S))),(e:any)=>e.status===404);
}));

test('accounting retry failure cannot undo the independent task terminal state',{skip:!db},withPool(async pool=>{
 const h=await setup(pool);await transaction(pool,c=>reserveUsageRequest(c,h.owner,h.run,'paid',String(S)));
 await transaction(pool,c=>settleUsageRequest(c,h.owner,h.run,'paid',{cost_units:String(S/100n),fingerprint:digest('paid')}));
 await pool.query(`CREATE FUNCTION bb_synthetic_usage_refund_failure() RETURNS trigger LANGUAGE plpgsql AS $$ BEGIN IF NEW.kind='correction' THEN RAISE EXCEPTION 'synthetic_refund_failure';END IF; RETURN NEW;END $$; CREATE TRIGGER bb_synthetic_usage_refund_failure BEFORE INSERT ON bb_credit_events FOR EACH ROW EXECUTE FUNCTION bb_synthetic_usage_refund_failure()`);
 try{
  await pool.query("UPDATE bb_runs SET state='cancelled' WHERE id=$1",[h.run]);
  await assert.rejects(reconcileUsageBilling(pool,h.owner,h.run),/synthetic_refund_failure/);
  assert.equal((await pool.query('SELECT state FROM bb_runs WHERE id=$1',[h.run])).rows[0].state,'cancelled');
  assert.equal((await usageBillingSummary(pool,h.owner,h.run))?.finalization_pending,true);
 }finally{await pool.query('DROP TRIGGER bb_synthetic_usage_refund_failure ON bb_credit_events; DROP FUNCTION bb_synthetic_usage_refund_failure()');}
 await reconcileUsageBilling(pool,h.owner,h.run);assert.equal((await creditBalanceExact(pool,h.owner)).available,1000n);
}));

test('usage audit independently checks request holds, gross debits, source ownership and refunds without weakening quarantine',{skip:!db},withPool(async pool=>{
 const h=await setup(pool,{snapshot:snapshot('100')});
 const healthy=async()=>{const audit=await auditCredits(pool,h.owner);assert.equal(audit.consistent,true,JSON.stringify(audit));assert.equal((await inspectAndIsolateBillingScope(pool,{kind:'wallet',owner:h.owner})).status,'healthy');};
 await healthy();await transaction(pool,c=>reserveUsageRequest(c,h.owner,h.run,'known',String(S/10n)));await healthy();
 await transaction(pool,c=>settleUsageRequest(c,h.owner,h.run,'known',{cost_units:String(3n*S/100n),fingerprint:digest('known')}));await healthy();
 assert.equal((await creditBalanceExact(pool,h.owner)).frozen,0n);assert.equal((await usageBillingSummary(pool,h.owner,h.run))?.charged_points,'3');
 await transaction(pool,c=>reserveUsageRequest(c,h.owner,h.run,'unknown',String(S/10n)));await healthy();
 await pool.query("UPDATE bb_usage_request_billing SET held_points=held_points+1 WHERE reservation_id=$1 AND request_key='unknown'",[h.reservation]);
 assert.equal((await auditCredits(pool,h.owner)).consistent,false,'mismatched request hold is still a real fault');
 await pool.query("UPDATE bb_usage_request_billing SET held_points=held_points-1 WHERE reservation_id=$1 AND request_key='unknown'",[h.reservation]);
 await transaction(pool,c=>settleUsageRequest(c,h.owner,h.run,'unknown',{cost_units:null,fingerprint:digest('unknown')}));await healthy();
 await pool.query("UPDATE bb_runs SET state='cancelled' WHERE id=$1",[h.run]);await healthy();await reconcileUsageBilling(pool,h.owner,h.run);await healthy();
 const lot=(await pool.query('SELECT id FROM bb_credit_lots WHERE owner_user_id=$1 ORDER BY id LIMIT 1',[h.owner])).rows[0].id;
 await pool.query('UPDATE bb_credit_lots SET remaining=remaining-1 WHERE id=$1',[lot]);
 assert.equal((await inspectAndIsolateBillingScope(pool,{kind:'wallet',owner:h.owner})).status,'isolated');
 await assert.rejects(transaction(pool,c=>reserveUsageRequest(c,h.owner,h.run,'blocked',String(S))),{code:'BILLING_NOT_READY'});
 await pool.query('UPDATE bb_credit_lots SET remaining=remaining+1 WHERE id=$1',[lot]);
}));

test('user pause and credit pause followed by verified Word success retain normal charges; platform failures refund',{skip:!db},withPool(async pool=>{
 const objects=new Map<string,Buffer>(),blobs:PrivateBlobs={put:async(k,b)=>{objects.set(k,b);},get:async k=>objects.get(k)!,getIfExists:async k=>objects.get(k)??null,getIfExistsBounded:async k=>objects.get(k)??null,exists:async k=>objects.has(k),delete:async k=>{objects.delete(k);}};
 for(const code of ['MODEL_CANCELLED','MODEL_USAGE_ADMISSION_BLOCKED','MODEL_OUTPUT_SCHEMA_INVALID']){
  const h=await setup(pool),project=(await pool.query('SELECT project_id FROM bb_runs WHERE id=$1',[h.run])).rows[0].project_id;
  await pool.query("INSERT INTO bb_jobs(id,owner_user_id,run_id,job_type,subtype,state,stage) VALUES($1,$2,$3,'generation','synthetic','queued','queued')",[uid(),h.owner,h.run]);
  const lease=await claim(pool,60);assert.ok(lease);assert.equal(lease.runId,h.run);
  await transaction(pool,c=>reserveUsageRequest(c,h.owner,h.run,'before-pause',String(S/10n)));
  await transaction(pool,c=>settleUsageRequest(c,h.owner,h.run,'before-pause',{cost_units:String(S/100n),fingerprint:digest('before')}));
  if(code==='MODEL_USAGE_ADMISSION_BLOCKED')await pool.query('UPDATE bb_jobs SET credit_pause_requested=true WHERE id=$1',[lease.jobId]);
  else await action(pool,h.owner,h.run,'pause');
  assert.equal(await pauseAtCheckpoint(pool,lease),true);await action(pool,h.owner,h.run,'resume');
  const resumed=await claim(pool,60);assert.ok(resumed);assert.equal(resumed.runId,h.run);
  await transaction(pool,c=>reserveUsageRequest(c,h.owner,h.run,'new-work',String(S/10n)));
  await transaction(pool,c=>settleUsageRequest(c,h.owner,h.run,'new-work',{cost_units:String(S/100n),fingerprint:digest('after')}));
  // Synthetic retained runtime evidence isolates the billing classification from
  // provider behavior; pause/resume, Word promotion/readback and finalization are real.
  const prompt=Buffer.from('synthetic control evidence'),key=`users/${h.owner}/projects/${project}/snapshots/${h.run}`;
  await blobs.put(key,prompt,'text/plain');const ref=await saveSnapshotRef(pool,{owner:h.owner,projectId:project,runId:h.run,kind:'model_request',version:1,objectKey:key,sha256:digest(prompt),redactionVersion:'synthetic_control_v1',inputRevision:1,inputHash:'b'.repeat(64),blobs});
  const call=uid(),logical='synthetic-control';await recordPotentialCall(pool,resumed,logical,1,{callId:call,modelId:'synthetic',promptSnapshotId:ref});
  const intent={owner_user_id:h.owner,project_id:project,run_id:h.run,job_id:resumed.jobId,trace_id:h.run,call_id:call,logical_call_id:logical,attempt_no:1,model_id:'synthetic',model_config_version:'synthetic',prompt_snapshot_ref:ref};
  await recordModelAttemptRuntime(pool,resumed,intent,{adapter:'codex_exec',adapter_version:'synthetic',model_provider:'synthetic',model_config_version:'synthetic',provider_request_id_status:'unknown',framework_thread_id:null,started_at:new Date().toISOString(),duration_ms:1,exit_code:0,exit_signal:null,finish_reason:'synthetic_control',error_code:code,tool_attempts:0,pricing_status:'unknown'});
  const resultRef=await persistProviderResultObject({blobs,intent,bytes:Buffer.from('{"synthetic":true}'),resultSchemaVersion:'synthetic-v1',validate:()=>true});
  await recordProviderCallObservation(pool,blobs,{...intent,provider_request_id:null,outcome:'completed',finish_reason:'stop',error_code:null,usage:{status:'measured',input_tokens:100,cached_input_tokens:80,output_tokens:10,reasoning_tokens:0,total_tokens:110},...resultRef},()=>true,{lease:resumed,source:'provider'});
  const revision=await promoteWordArtifact(pool,resumed,makeSyntheticDocxFixture({text:'Synthetic revised'}),blobs,'generated_pair_v1');
  const clean=await promoteWordArtifact(pool,resumed,makeSyntheticDocxFixture({text:'Synthetic clean'}),blobs,'generated_pair_v1');
  await checkpointStage(pool,resumed,'word_delivery_pair',{revision_artifact_id:revision.artifactId,clean_artifact_id:clean.artifactId,delivery_policy:'generated_pair_v1'});
  const result=await finish(pool,resumed,'succeeded',{artifactId:revision.artifactId,artifactVersion:revision.artifactVersion,blobs});assert.equal(result.state,'succeeded');
  await reconcileUsageBilling(pool,h.owner,h.run);const bill=await usageBillingSummary(pool,h.owner,h.run);
  assert.equal(bill?.charged_points,'2');assert.equal(bill?.refunded_points,code==='MODEL_OUTPUT_SCHEMA_INVALID'?'2':'0');
  assert.equal(bill?.state,code==='MODEL_OUTPUT_SCHEMA_INVALID'?'released':'settled');
  assert.equal((await auditCredits(pool,h.owner)).consistent,true);
 }
}));

test('usage consumption uses promotional/expiry order and releases purchased rights first',{skip:!db},withPool(async pool=>{
 const h=await setup(pool,{points:30});const bought=await transaction(pool,c=>grantCredits(c,{owner:h.owner,source:'purchase',key:uid(),points:70,expiresAt:null,actor:'synthetic',reason:'Synthetic order fixture'}));
 await transaction(pool,c=>reserveUsageRequest(c,h.owner,h.run,'funded',String(S)));
 await transaction(pool,c=>settleUsageRequest(c,h.owner,h.run,'funded',{cost_units:String(S/2n),fingerprint:digest('funded')}));
 const purchase=(await pool.query('SELECT remaining::text,frozen::text FROM bb_credit_lots WHERE id=$1',[bought])).rows[0];
 assert.equal(purchase.remaining,'50');assert.equal(purchase.frozen,'0');
 assert.equal((await creditBalanceExact(pool,h.owner)).available,50n);
}));

test('twenty persistent finalization failures back off and cannot starve a later terminal task',{skip:!db},withPool(async pool=>{
 const failures:unknown[]=[];
 for(let n=0;n<20;n++){const h=await setup(pool);await transaction(pool,c=>reserveUsageRequest(c,h.owner,h.run,'paid',String(S/10n)));await transaction(pool,c=>settleUsageRequest(c,h.owner,h.run,'paid',{cost_units:String(S/100n),fingerprint:digest('paid')}));await pool.query("UPDATE bb_runs SET state='cancelled' WHERE id=$1",[h.run]);}
 const later=await setup(pool);await transaction(pool,c=>reserveUsageRequest(c,later.owner,later.run,'unconfirmed',String(S/10n)));await pool.query("UPDATE bb_runs SET state='cancelled' WHERE id=$1",[later.run]);
 await pool.query(`CREATE FUNCTION bb_retry_test_failure() RETURNS trigger LANGUAGE plpgsql AS $$ BEGIN IF NEW.kind='correction' THEN RAISE EXCEPTION 'private synthetic error';END IF; RETURN NEW;END $$; CREATE TRIGGER bb_retry_test_failure BEFORE INSERT ON bb_credit_events FOR EACH ROW EXECUTE FUNCTION bb_retry_test_failure()`);
 try{
  const first=await reconcilePendingUsageBilling(pool,f=>failures.push(f));assert.equal(first.attempted,20);assert.equal(first.pending,20);assert.equal(failures.length,20);assert.ok(!JSON.stringify(failures).includes('private synthetic error'));
  const second=await reconcilePendingUsageBilling(pool,f=>failures.push(f));assert.equal(second.attempted,1);assert.equal(second.pending,0);assert.equal((await usageBillingSummary(pool,later.owner,later.run))?.state,'released');
 }finally{await pool.query('DROP TRIGGER bb_retry_test_failure ON bb_credit_events; DROP FUNCTION bb_retry_test_failure()');}
 await pool.query("UPDATE bb_credit_reservations SET usage_finalize_next_at=now() WHERE billing_policy='llm_usage_markup_v1' AND state='held'");
 const done=await reconcilePendingUsageBilling(pool);assert.equal(done.pending,0);
}));

test('QA source quotes audit request freezes and cumulative debits against their own cap',{skip:!db},withPool(async pool=>{
 const h=await setup(pool,{qa:true,snapshot:snapshot('50')});await transaction(pool,c=>reserveUsageRequest(c,h.owner,h.run,'qa',String(S/10n)));
 assert.equal((await auditCredits(pool,h.owner)).consistent,true);await transaction(pool,c=>settleUsageRequest(c,h.owner,h.run,'qa',{cost_units:String(3n*S/100n),fingerprint:digest('qa')}));
 assert.equal((await creditBalanceExact(pool,h.owner)).frozen,0n);assert.equal((await usageBillingSummary(pool,h.owner,h.run))?.charged_points,'3');
 assert.equal((await inspectAndIsolateBillingScope(pool,{kind:'wallet',owner:h.owner})).status,'healthy');
 await pool.query("UPDATE bb_runs SET state='cancelled' WHERE id=$1",[h.run]);await reconcileUsageBilling(pool,h.owner,h.run);assert.equal((await auditCredits(pool,h.owner)).consistent,true);
}));

test('test-completed terminal releases unknown holds instead of leaving them frozen',{skip:!db},withPool(async pool=>{
 const h=await setup(pool,{testChannel:true});await transaction(pool,c=>reserveUsageRequest(c,h.owner,h.run,'unknown-test',String(S/10n)));
 const bytes=makeSyntheticDocxFixture({text:'Synthetic test only'}),inspection=await inspectDocx(bytes);assert.equal(inspection.quality_status,'passed');const artifact=uid(),evidence=uid(),sha=digest(bytes);
 await pool.query(`INSERT INTO bb_word_delivery_evidence(id,owner_user_id,run_id,artifact_id,artifact_version,candidate_sha256,byte_size,validator_version,quality_status,delivery_status,delivery_code,readback_sha256,readback_byte_size,quality_evidence) VALUES($1,$2,$3,$4,1,$5,$6,$7,'passed','available','readback_verified',$5,$6,$8)`,[evidence,h.owner,h.run,artifact,sha,bytes.length,inspection.validator_version,inspection]);
 await pool.query(`INSERT INTO bb_artifact_versions(id,version,owner_user_id,run_id,media_type,sha256,object_key,quality_status,delivery_status,word_delivery_evidence_id) VALUES($1,1,$2,$3,'application/vnd.openxmlformats-officedocument.wordprocessingml.document',$4,$5,'passed','test_only',$6)`,[artifact,h.owner,h.run,sha,'synthetic-test/'+artifact,evidence]);
 await pool.query("UPDATE bb_runs SET state='test_completed',artifact_id=$2,artifact_version=1 WHERE id=$1",[h.run,artifact]);
 assert.equal((await usageBillingSummary(pool,h.owner,h.run))?.finalization_pending,true);await reconcileUsageBilling(pool,h.owner,h.run);
 assert.equal((await creditBalanceExact(pool,h.owner)).frozen,0n);assert.equal((await usageBillingSummary(pool,h.owner,h.run))?.state,'released');
}));
