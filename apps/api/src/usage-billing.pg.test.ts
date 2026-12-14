// Synthetic, real PostgreSQL ledger transactions. No model or production account.
import test from 'node:test';
import assert from 'node:assert/strict';
import {Pool} from 'pg';
import {INITIAL_FIXED_PRICES,USAGE_COST_SCALE as S,type UsageBillingSnapshot} from '@bondbuddy/contracts';
import {isolatedTestDatabase} from './test-database.js';
import {grantCredits,publishPrices,creditBalanceExact} from './billing.js';
import {transaction,uid,digest} from './data.js';
import {createUsageReservation,reserveUsageRequest,settleUsageRequest,reconcileUsageBilling,usageBillingSummary} from './usage-billing.js';
const db=await isolatedTestDatabase(undefined,'usage-wallet');
let priceStamp=Date.now()-1000000;
const snapshot=(cap='1000',budget=cap):UsageBillingSnapshot=>({version:'synthetic-v1',multiplier_bps:'10000',cap_points:cap,budget_points:budget,platform_budget_units:String(1000n*S),rate:{version:'synthetic-rate',provider:'synthetic',model_id:'synthetic',currency:'CNY',effective_from:'2020-01-01T00:00:00Z',effective_until:'2100-01-01T00:00:00Z',verified_source_ref:'synthetic-not-an-official-price',calendar:{version:'synthetic-calendar',from:'2020-01-01',until:'2100-01-01',workdays:[]},peak_windows:[],off_peak:{input:'1',cached_input:'0.02',output:'4'},peak:{input:'2',cached_input:'0.04',output:'8'}}});
async function setup(pool:Pool,options:{owner?:string;points?:number;snapshot?:UsageBillingSnapshot}={}){
 const owner=options.owner??uid(),project=uid(),run=uid(),quote=uid(),version=uid(),hash='b'.repeat(64),s=options.snapshot??snapshot();
 if(!options.owner){await pool.query('INSERT INTO bb_users(id,username) VALUES($1,$2)',[owner,'usage_'+owner.replaceAll('-','').slice(0,20)]);await transaction(pool,c=>grantCredits(c,{owner,source:'existing_grant',key:uid(),points:options.points??1000,expiresAt:null,actor:'synthetic',reason:'Isolated test only'}));}
 await publishPrices(pool,{id:version,prices:INITIAL_FIXED_PRICES,effectiveAt:new Date(priceStamp++).toISOString(),actor:'synthetic',reason:'Isolated fixture'});
 await pool.query("INSERT INTO bb_projects(id,owner_user_id,name,kind) VALUES($1,$2,'synthetic usage task','generation')",[project,owner]);
 await pool.query("INSERT INTO bb_input_revisions(project_id,revision,owner_user_id,draft_revision,input_hash,manifest,material_versions,requirement_message_ids) VALUES($1,1,$2,1,$3,'{}','[]','[]')",[project,owner,hash]);
 await pool.query("INSERT INTO bb_runs(id,owner_user_id,project_id,input_revision,input_hash,execution_request_id,task_kind,request_hash,state) VALUES($1,$2,$3,1,$4,$1,'generation',$4,'queued')",[run,owner,project,hash]);
 await pool.query("INSERT INTO bb_credit_quotes(id,owner_user_id,project_id,input_revision,input_hash,price_version,task_type,points,reason) VALUES($1,$2,$3,1,$4,$5,'annual',1000,'synthetic source quote')",[quote,owner,project,hash,version]);
 const record={id:run,owner_user_id:owner};const reservation=await transaction(pool,c=>createUsageReservation(c,record,quote,s));
 return {owner,run,quote,reservation,s};
}
const withPool=(work:(pool:Pool)=>Promise<void>)=>async()=>{const p=new Pool({connectionString:db});try{await work(p);}finally{await p.end();}};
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
test('legacy frozen product cap continues on platform funds, while its lower task budget stops',{skip:!db},withPool(async pool=>{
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

test('legacy pilot prepayment retains its frozen platform-excess allowance',{skip:!db},withPool(async pool=>{
 const h=await setup(pool,{points:20});
 const hold=await transaction(pool,c=>reserveUsageRequest(c,h.owner,h.run,'p99',String(10n*S),true,String(S/10n)));
 assert.equal(hold.admitted,true);assert.equal((await usageBillingSummary(pool,h.owner,h.run))?.reserved_points,'10');
 await transaction(pool,c=>settleUsageRequest(c,h.owner,h.run,'p99',{cost_units:String(S),fingerprint:digest('p99')}));
 assert.equal((await usageBillingSummary(pool,h.owner,h.run))?.charged_points,'10');
 await transaction(pool,c=>reserveUsageRequest(c,h.owner,h.run,'later',String(S/10n)));
 await transaction(pool,c=>settleUsageRequest(c,h.owner,h.run,'later',{cost_units:'0',fingerprint:digest('later')}));
 assert.equal((await usageBillingSummary(pool,h.owner,h.run))?.charged_points,'10');
}));

test('uncapped K60 settles actual usage above prepay and original quote, with audit and source refunds', {skip:!db}, withPool(async pool=>{
 const s={...snapshot(),version:'synthetic-k60',multiplier_bps:'600000',cap_points:null,budget_points:null};
 const h=await setup(pool,{points:100000,snapshot:s});
 const {auditCredits}=await import('./billing-audit.js');
 assert.equal((await pool.query('SELECT points::text FROM bb_credit_reservations WHERE id=$1',[h.reservation])).rows[0].points,'0');
 assert.equal((await auditCredits(pool,h.owner)).consistent,true);
 const prepay=String(S/100n);
 for(const [key,amount] of [['large',5n*S],['next',S]] as const){
  assert.equal((await transaction(pool,c=>reserveUsageRequest(c,h.owner,h.run,key,String(10n*S),true,prepay))).admitted,true);
  const receipt={cost_units:String(amount),fingerprint:digest(key)};
  await transaction(pool,c=>settleUsageRequest(c,h.owner,h.run,key,receipt));
  await transaction(pool,c=>settleUsageRequest(c,h.owner,h.run,key,receipt));
  assert.equal((await auditCredits(pool,h.owner)).consistent,true);
 }
 const bill=await usageBillingSummary(pool,h.owner,h.run);
 assert.equal(bill?.charged_points,'36000');assert.equal(bill?.cap_points,null);assert.equal(bill?.reserved_points,'0');
 assert.equal((await creditBalanceExact(pool,h.owner)).available,64000n);
 await pool.query("UPDATE bb_runs SET state='cancelled' WHERE id=$1",[h.run]);
 await reconcileUsageBilling(pool,h.owner,h.run);await reconcileUsageBilling(pool,h.owner,h.run);
 assert.equal((await creditBalanceExact(pool,h.owner)).available,100000n);
 assert.equal((await usageBillingSummary(pool,h.owner,h.run))?.refunded_points,'36000');
 assert.equal((await auditCredits(pool,h.owner)).consistent,true);
}));

test('uncapped prepay overrun uses only available funds, pauses and never later pursues the platform shortfall', {skip:!db}, withPool(async pool=>{
 const s={...snapshot(),version:'synthetic-k60-shortfall',multiplier_bps:'600000',cap_points:null,budget_points:null};
 const h=await setup(pool,{points:1000,snapshot:s});
 const {enqueue}=await import('./queue.js'),{auditCredits}=await import('./billing-audit.js');
 await transaction(pool,async c=>{await enqueue(c,(await c.query('SELECT * FROM bb_runs WHERE id=$1',[h.run])).rows[0]);});
 await transaction(pool,c=>reserveUsageRequest(c,h.owner,h.run,'overrun',String(S),true,String(S/100n)));
 await transaction(pool,c=>settleUsageRequest(c,h.owner,h.run,'overrun',{cost_units:String(S),fingerprint:digest('overrun')}));
 assert.equal((await creditBalanceExact(pool,h.owner)).available,0n);
 assert.equal((await usageBillingSummary(pool,h.owner,h.run))?.charged_points,'1000');
 assert.equal((await pool.query('SELECT credit_pause_requested FROM bb_jobs WHERE run_id=$1',[h.run])).rows[0].credit_pause_requested,true);
 assert.equal((await auditCredits(pool,h.owner)).consistent,true);
 await transaction(pool,c=>grantCredits(c,{owner:h.owner,source:'existing_grant',key:uid(),points:10000,expiresAt:null,actor:'synthetic',reason:'Synthetic recharge'}));
 await transaction(pool,c=>reserveUsageRequest(c,h.owner,h.run,'new-work',String(S/100n)));
 await transaction(pool,c=>settleUsageRequest(c,h.owner,h.run,'new-work',{cost_units:String(S/100n),fingerprint:digest('new-work')}));
 assert.equal((await usageBillingSummary(pool,h.owner,h.run))?.charged_points,'1060');
 assert.equal((await creditBalanceExact(pool,h.owner)).available,9940n);
 assert.equal((await auditCredits(pool,h.owner)).consistent,true);
}));

test('unknown receipts release holds and do not consume platform request budget', {skip:!db}, withPool(async pool=>{
 const h=await setup(pool,{snapshot:{...snapshot(),platform_budget_units:String(S),cap_points:null,budget_points:null}});
 for(let n=0;n<5;n++){
  const key='unknown-budget-'+n;
  assert.equal((await transaction(pool,c=>reserveUsageRequest(c,h.owner,h.run,key,String(S)))).admitted,true);
  await transaction(pool,c=>settleUsageRequest(c,h.owner,h.run,key,{cost_units:null,fingerprint:digest(key)}));
 }
 assert.equal((await usageBillingSummary(pool,h.owner,h.run))?.unknown_requests,5);
 assert.equal((await creditBalanceExact(pool,h.owner)).frozen,0n);
}));
test('uncapped QA preserves owned question/input guards and can charge above its original per-question quote', {skip:!db}, withPool(async pool=>{
 const s={...snapshot(),version:'synthetic-qa-k60',multiplier_bps:'600000',cap_points:null,budget_points:null};
 const h=await setup(pool,{points:10000,snapshot:s}),project=uid(),run=uid(),quote=uid(),hash='c'.repeat(64);
 const {auditCredits}=await import('./billing-audit.js');
 await pool.query("INSERT INTO bb_projects(id,owner_user_id,name,kind) VALUES($1,$2,'synthetic uncapped QA','generation')",[project,h.owner]);
 await pool.query("INSERT INTO bb_input_revisions(project_id,revision,owner_user_id,draft_revision,input_hash,manifest,material_versions,requirement_message_ids) VALUES($1,1,$2,1,$3,'{}','[]','[]')",[project,h.owner,hash]);
 await pool.query("INSERT INTO bb_runs(id,owner_user_id,project_id,input_revision,input_hash,execution_request_id,task_kind,request_hash,state) VALUES($1,$2,$3,1,$4,$1,'generation',$4,'queued')",[run,h.owner,project,hash]);
 await pool.query("INSERT INTO bb_project_qa_runs(run_id,owner_user_id,project_id,sequence,operation,manifest,input_hash) VALUES($1,$2,$3,1,'answer',$5,$4)",[run,h.owner,project,hash,{questions:[{id:'q0',question:'Synthetic question'}]}]);
 await pool.query("INSERT INTO bb_project_qa_quotes(id,owner_user_id,run_id,input_hash,question_count,unit_points,points,price_version) VALUES($1,$2,$3,$4,1,60,60,'project-qa-question-60-v1')",[quote,h.owner,run,hash]);
 await transaction(pool,c=>createUsageReservation(c,{id:run,owner_user_id:h.owner},quote,s));
 await transaction(pool,c=>reserveUsageRequest(c,h.owner,run,'qa-request',String(S),true,String(S/100n)));
 await transaction(pool,c=>settleUsageRequest(c,h.owner,run,'qa-request',{cost_units:String(S/10n),fingerprint:digest('qa-request')}));
 assert.equal((await usageBillingSummary(pool,h.owner,run))?.charged_points,'600');
 assert.equal((await auditCredits(pool,h.owner)).consistent,true);
 await assert.rejects(pool.query("INSERT INTO bb_credit_reservations(id,owner_user_id,run_id,quote_id,points,billing_policy,charged_points,usage_snapshot) VALUES($1,$2,$3,$4,0,'llm_usage_markup_v1',0,$5)",[uid(),h.owner,h.run,quote,s]),{code:'23514'});
}));