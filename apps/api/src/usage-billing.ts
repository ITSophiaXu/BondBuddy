import {isDeepStrictEqual} from 'node:util';
import type {Pool,PoolClient} from 'pg';
import {USAGE_ADMISSION_MESSAGES,USAGE_PLATFORM_FAULT_CODES,USAGE_BILLING_POLICY,USAGE_COST_SCALE,usageInteger,usagePoints,validateUsageRate,priceUsage,type UsageBillingSnapshot,type UsageBillingSummary,type UsageCounts} from '@bondbuddy/contracts';
import {creditBalanceExact,lockCreditAccount,assertCreditIssuanceFits} from './billing.js';
import {transaction,uid,digest,Problem,missing} from './data.js';
const cost=(v:string):bigint=>{if(typeof v!=='string'||!/^(0|[1-9][0-9]{0,79})$/.test(v))throw new Problem(422,'VALIDATION_FAILED','Invalid exact usage cost');return BigInt(v);};
const min=(...n:bigint[])=>n.reduce((a,b)=>a<b?a:b);
const terminal=(s:string)=>['succeeded','failed','rejected','cancelled','test_completed'].includes(s);
export function validateUsageSnapshot(s:UsageBillingSnapshot){
 validateUsageRate(s.rate);
 if(!s.version||usageInteger(s.multiplier_bps)===0n||cost(s.platform_budget_units)===0n||
  (s.cap_points===null?s.budget_points!==null:s.budget_points===null||usageInteger(s.cap_points)===0n||usageInteger(s.budget_points)===0n||usageInteger(s.budget_points)>usageInteger(s.cap_points)))
  throw new Problem(422,'VALIDATION_FAILED','Explicit usage pricing and valid optional legacy caps required');
}
async function locked(c:PoolClient,owner:string,runId:string){
 const run=(await c.query('SELECT * FROM bb_runs WHERE owner_user_id=$1 AND id=$2 FOR UPDATE',[owner,runId])).rows[0];if(!run)throw missing();
 await lockCreditAccount(c,owner);
 const row=(await c.query('SELECT * FROM bb_credit_reservations WHERE owner_user_id=$1 AND id=$2 FOR UPDATE',[owner,run.reservation_id])).rows[0];
 if(!row||row.billing_policy!==USAGE_BILLING_POLICY)throw new Problem(409,'BILLING_NOT_READY','Task has no usage-billing snapshot');
 return {run,row,s:row.usage_snapshot as UsageBillingSnapshot};
}
export async function createUsageReservation(c:PoolClient,run:any,quoteId:string,s:UsageBillingSnapshot){
 validateUsageSnapshot(s);const at=Date.now();if(at<Date.parse(s.rate.effective_from)||at>=Date.parse(s.rate.effective_until))throw new Problem(409,'BILLING_NOT_READY','Verified rate is not active');
 const record=(await c.query('SELECT * FROM bb_runs WHERE id=$1 AND owner_user_id=$2 FOR UPDATE',[run.id,run.owner_user_id])).rows[0];if(!record||!['update','generation'].includes(record.task_kind)||record.state!=='queued')throw missing();
 const quotes=(await c.query(`SELECT points::text FROM bb_credit_quotes WHERE id=$1 AND owner_user_id=$2 AND project_id=$3 AND input_revision=$4
 UNION ALL SELECT points::text FROM bb_project_qa_quotes WHERE id=$1 AND owner_user_id=$2 AND run_id=$5`,[quoteId,run.owner_user_id,record.project_id,record.input_revision,run.id])).rows;
 if(quotes.length!==1||s.cap_points!==null&&usageInteger(s.cap_points)>BigInt(quotes[0].points))throw new Problem(409,'QUOTE_CHANGED','Usage cap must preserve the accepted source price');
 await lockCreditAccount(c,run.owner_user_id);
 const previous=(await c.query('SELECT * FROM bb_credit_reservations WHERE run_id=$1',[run.id])).rows[0];
 if(previous){if(previous.quote_id!==quoteId||!isDeepStrictEqual(previous.usage_snapshot,s))throw new Problem(409,'IDEMPOTENCY_CONFLICT','Usage reservation already exists');return previous.id as string;}
 if((await creditBalanceExact(c,run.owner_user_id)).available<1n)throw new Problem(402,'CREDITS_INSUFFICIENT','请充值后从原任务继续。');
 const id=uid();await c.query(`INSERT INTO bb_credit_reservations(id,owner_user_id,run_id,quote_id,points,billing_policy,charged_points,usage_snapshot) VALUES($1,$2,$3,$4,$5,$6,0,$7)`,[id,run.owner_user_id,run.id,quoteId,s.cap_points??'0',USAGE_BILLING_POLICY,s]);
 await c.query("UPDATE bb_runs SET billing_mode='fixed_credits',reservation_id=$2 WHERE id=$1",[run.id,id]);run.billing_mode='fixed_credits';run.reservation_id=id;return id;
}
async function hold(c:PoolClient,row:any,amount:bigint){
 let left=amount;
 const lots=(await c.query(`SELECT * FROM bb_credit_lots WHERE owner_user_id=$1 AND remaining>frozen AND (expires_at IS NULL OR expires_at>now()) ORDER BY CASE WHEN source='purchase' THEN 1 ELSE 0 END,expires_at ASC NULLS LAST,created_at,id FOR UPDATE`,[row.owner_user_id])).rows;
 for(const lot of lots){const take=min(left,BigInt(lot.remaining)-BigInt(lot.frozen));if(take===0n)continue;
  await c.query('UPDATE bb_credit_lots SET frozen=frozen+$2 WHERE id=$1',[lot.id,String(take)]);
  await c.query(`INSERT INTO bb_credit_allocations(reservation_id,lot_id,points,charged_points) VALUES($1,$2,$3,0) ON CONFLICT(reservation_id,lot_id) DO UPDATE SET points=bb_credit_allocations.points+EXCLUDED.points`,[row.id,lot.id,String(take)]);
  left-=take;if(left===0n)break;
 }if(left)throw new Problem(402,'CREDITS_INSUFFICIENT','请充值后从原任务继续。');
}
async function useHeld(c:PoolClient,row:any,amount:bigint,charge:boolean){
 let left=amount;
 const allocations=(await c.query(`SELECT a.*,l.remaining,l.frozen FROM bb_credit_allocations a JOIN bb_credit_lots l ON l.id=a.lot_id AND l.owner_user_id=$2 WHERE a.reservation_id=$1 ORDER BY CASE WHEN l.source='purchase' THEN 1 ELSE 0 END ${charge?'ASC':'DESC'},l.expires_at ${charge?'ASC NULLS LAST':'DESC NULLS FIRST'},l.created_at ${charge?'ASC':'DESC'},l.id ${charge?'ASC':'DESC'} FOR UPDATE OF a,l`,[row.id,row.owner_user_id])).rows;
 for(const a of allocations){const take=min(left,BigInt(a.points)-BigInt(a.charged_points??0));if(take===0n)continue;
  await c.query('UPDATE bb_credit_lots SET frozen=frozen-$2,remaining=remaining-$3 WHERE id=$1',[a.lot_id,String(take),charge?String(take):'0']);
  if(charge)await c.query('UPDATE bb_credit_allocations SET charged_points=charged_points+$3 WHERE reservation_id=$1 AND lot_id=$2',[row.id,a.lot_id,String(take)]);
  else if(BigInt(a.points)===take)await c.query('DELETE FROM bb_credit_allocations WHERE reservation_id=$1 AND lot_id=$2',[row.id,a.lot_id]);
  else await c.query('UPDATE bb_credit_allocations SET points=points-$3 WHERE reservation_id=$1 AND lot_id=$2',[row.id,a.lot_id,String(take)]);
  left-=take;if(left===0n)break;
 }if(left)throw Error('Usage credit allocation mismatch');
}
async function event(c:PoolClient,row:any,key:string,kind:'reserve'|'settle'|'release'|'correction',points:bigint,lot?:string){
 if(points===0n)return;
 await c.query(`INSERT INTO bb_credit_events(id,owner_user_id,event_key,kind,points,reservation_id,run_id,lot_id,actor,reason) VALUES($1,$2,$3,$4,$5,$6,$7,$8,'system','measured_model_usage')`,[uid(),row.owner_user_id,key,kind,String(points),row.id,row.run_id,lot??null]);
}
export async function reserveUsageRequest(c:PoolClient,owner:string,runId:string,key:string,maxCostUnits:string,eligible=true,prepayCostUnits=maxCostUnits){
 const {run,row,s}=await locked(c,owner,runId);if(!/^[A-Za-z0-9._:-]{1,200}$/.test(key))throw new Problem(422,'VALIDATION_FAILED','Invalid metering identity');
 if(row.state!=='held'||terminal(run.state))return {admitted:false,reason:'terminal'};
 const old=(await c.query('SELECT 1 FROM bb_usage_request_billing WHERE reservation_id=$1 AND request_key=$2',[row.id,key])).rowCount;
 if(old)return {admitted:false,reason:'already_admitted'};
 const maxCost=cost(maxCostUnits),sum=(await c.query(`SELECT COALESCE(sum(CASE WHEN state='priced' THEN cost_units WHEN state='prepared' THEN max_cost_units ELSE 0 END),0)::text amount,COALESCE(sum(held_points) FILTER(WHERE state='prepared'),0)::text held FROM bb_usage_request_billing WHERE reservation_id=$1`,[row.id])).rows[0];
 if(cost(sum.amount)+maxCost>cost(s.platform_budget_units))return {admitted:false,reason:'platform_budget'};
 const ceiling=s.cap_points===null?null:min(usageInteger(s.cap_points),usageInteger(s.budget_points!)),charged=BigInt(row.charged_points??0),pending=BigInt(sum.held);
 if(ceiling!==null&&charged+pending>=ceiling&&ceiling<usageInteger(s.cap_points!))return {admitted:false,reason:'task_budget'};
 const wanted=eligible?usagePoints(String(min(cost(maxCostUnits),cost(prepayCostUnits))),s.multiplier_bps,s.cap_points):0n;
 const points=ceiling===null?wanted:min(wanted,ceiling>charged+pending?ceiling-charged-pending:0n);
 if((await creditBalanceExact(c,owner)).available<points)return {admitted:false,reason:'credits'};
 await hold(c,row,points);
 await c.query(`INSERT INTO bb_usage_request_billing(reservation_id,request_key,max_cost_units,held_points,eligible,state) VALUES($1,$2,$3,$4,$5,'prepared')`,[row.id,key,maxCostUnits,String(points),eligible]);
 await event(c,row,'usage-hold:'+row.id+':'+key,'reserve',points);return {admitted:true,held_points:String(points)};
}
export async function settleUsageRequest(c:PoolClient,owner:string,runId:string,key:string,receipt:{cost_units:string|null;fingerprint:string}){
 const {run,row,s}=await locked(c,owner,runId),request=(await c.query('SELECT * FROM bb_usage_request_billing WHERE reservation_id=$1 AND request_key=$2 FOR UPDATE',[row.id,key])).rows[0];
 if(!request)return; // Locally rejected before admission, no funds were reserved.
 if(!/^[a-f0-9]{64}$/.test(receipt.fingerprint))throw new Problem(422,'VALIDATION_FAILED','Receipt fingerprint required');
 if(request.receipt_hash){if(request.receipt_hash!==receipt.fingerprint)throw new Problem(409,'IDEMPOTENCY_CONFLICT','Conflicting usage receipt');return;}
 const raw=receipt.cost_units===null?null:cost(receipt.cost_units),initialHeld=BigInt(request.held_points),prior=BigInt(row.usage_cost_units),charged=BigInt(row.charged_points??0);
 let held=initialHeld;
 const billable=raw!==null&&request.eligible&&request.state==='prepared'&&row.state==='held'&&!terminal(run.state);
 if(s.cap_points===null&&billable){
  const wanted=usagePoints(String(prior+raw!),s.multiplier_bps,null)-charged;
  if(wanted>held){
   const extra=min(wanted-held,(await creditBalanceExact(c,owner)).available);
   if(extra)await hold(c,row,extra);held+=extra;
   await event(c,row,'usage-topup:'+row.id+':'+key,'reserve',extra);
   if(wanted>held)await c.query("UPDATE bb_jobs SET credit_pause_requested=true WHERE owner_user_id=$1 AND run_id=$2 AND state IN ('queued','running','paused')",[owner,runId]);
  }
 }
 const limit=s.cap_points===null?charged+held:min(usageInteger(s.cap_points),usageInteger(s.budget_points!),charged+held),maxTotalUnits=limit*USAGE_COST_SCALE*10000n/(usageInteger(s.multiplier_bps)*100n);
 const capacity=maxTotalUnits>prior?maxTotalUnits-prior:0n;
 const billed=raw!==null&&request.eligible&&request.state==='prepared'&&row.state==='held'&&!terminal(run.state)?min(raw,capacity):0n;
 const total=prior+billed,target=usagePoints(String(total),s.multiplier_bps,String(limit)),delta=target>charged?target-charged:0n;
 if(delta>held)throw Error('Usage charge exceeds its prepaid limit');
 await useHeld(c,row,delta,true);await useHeld(c,row,held-delta,false);
 await event(c,row,'usage-settle:'+row.id+':'+key,'settle',delta);await event(c,row,'usage-release:'+row.id+':'+key,'release',held-delta);
 await c.query('UPDATE bb_credit_reservations SET usage_cost_units=$2,charged_points=$3 WHERE id=$1',[row.id,String(total),String(charged+delta)]);
 await c.query(`UPDATE bb_usage_request_billing SET state=$3,cost_units=$4,billed_cost_units=$5,receipt_hash=$6,held_points=0,updated_at=now() WHERE reservation_id=$1 AND request_key=$2`,[row.id,key,raw===null?'unknown':'priced',raw===null?null:String(raw),String(billed),receipt.fingerprint]);
}
export function frozenUsageCost(s:UsageBillingSnapshot,modelId:string,dispatchedAt:string,usage:UsageCounts|null){
 const card={...s.rate,effective_from:s.rate.calendar.from+'T00:00:00+08:00',effective_until:s.rate.calendar.until+'T00:00:00+08:00'};
 return priceUsage(card,{provider:s.rate.provider,model_id:modelId,dispatched_at:dispatchedAt},usage);
}
export async function hasUsagePlatformFault(db:Pool|PoolClient,owner:string,runId:string):Promise<boolean>{
 const row=await db.query(`SELECT 1 FROM bb_model_call_attempt_runtime t
   JOIN bb_model_call_attempts a ON a.id=t.attempt_id AND a.owner_user_id=t.owner_user_id
   JOIN bb_jobs j ON j.id=a.job_id AND j.owner_user_id=a.owner_user_id
   WHERE j.owner_user_id=$1 AND j.run_id=$2 AND t.error_code=ANY($3::text[]) LIMIT 1`,[owner,runId,USAGE_PLATFORM_FAULT_CODES]);
 return !!row.rowCount;
}
export async function finalizeUsageBilling(c:PoolClient,owner:string,runId:string){
 const {run,row}=await locked(c,owner,runId);if(!terminal(run.state)||row.state!=='held')return;
 const held=(await c.query(`SELECT COALESCE(sum(points-COALESCE(charged_points,0)),0)::text amount FROM bb_credit_allocations WHERE reservation_id=$1`,[row.id])).rows[0];
 await useHeld(c,row,BigInt(held.amount),false);await event(c,row,'usage-final-release:'+row.id,'release',BigInt(held.amount));
 await c.query("UPDATE bb_usage_request_billing SET state='unknown',held_points=0,updated_at=now() WHERE reservation_id=$1 AND state='prepared'",[row.id]);
 // Conservatively refund unsuccessful/cancelled tasks; a partial deliverable may be
 // retained only through a separately verified successful task, never guessed here.
 const refund=run.state!=='succeeded'||await hasUsagePlatformFault(c,owner,runId),charged=BigInt(row.charged_points??0);
 if(refund&&charged){await assertCreditIssuanceFits(c,owner,charged);
  const slices=(await c.query('SELECT a.*,l.source,l.expires_at FROM bb_credit_allocations a JOIN bb_credit_lots l ON l.id=a.lot_id WHERE a.reservation_id=$1 AND a.charged_points>0 ORDER BY l.id',[row.id])).rows;
  for(const a of slices){const points=BigInt(a.charged_points),id=uid(),source=a.source==='purchase'?'purchase':a.source==='subscription'?'subscription':'correction';
   const expires=a.expires_at?new Date(Math.max(Date.parse(a.expires_at),Date.now()+7*86400000)).toISOString():null;
   // Existing cash-basis/funding guards derive original consideration from this key.
   await c.query('INSERT INTO bb_credit_lots(id,owner_user_id,source,source_key,original_points,remaining,expires_at) VALUES($1,$2,$3,$4,$5,$5,$6)',[id,owner,source,'dynamic-failure:'+row.id+':'+a.lot_id,String(points),expires]);
   await event(c,row,'usage-refund:'+row.id+':'+a.lot_id,'correction',points,id);
  }
 }
 await c.query("UPDATE bb_credit_reservations SET state=$2,usage_refunded_points=$3,finalized_at=now() WHERE id=$1",[row.id,refund||charged===0n?'released':'settled',refund?String(charged):'0']);
}
export async function reconcileUsageBilling(pool:Pool,owner:string,runId:string){return transaction(pool,c=>finalizeUsageBilling(c,owner,runId));}
export async function usageBillingSummary(db:Pool|PoolClient,owner:string,runId:string):Promise<UsageBillingSummary|null>{
 const row=(await db.query(`SELECT c.*,r.state run_state,q.unknown,q.pending,q.held,q.updated_at,(SELECT error_code FROM bb_jobs WHERE run_id=r.id AND owner_user_id=r.owner_user_id ORDER BY updated_at DESC LIMIT 1) failure_code FROM bb_credit_reservations c JOIN bb_runs r ON r.id=c.run_id AND r.owner_user_id=c.owner_user_id
 CROSS JOIN LATERAL (SELECT count(*) FILTER(WHERE state='unknown')::int unknown,count(*) FILTER(WHERE state='prepared')::int pending,COALESCE(sum(held_points),0)::text held,COALESCE(max(updated_at),c.created_at) updated_at FROM bb_usage_request_billing WHERE reservation_id=c.id) q
 WHERE c.owner_user_id=$1 AND c.run_id=$2 AND c.billing_policy=$3`,[owner,runId,USAGE_BILLING_POLICY])).rows[0];if(!row)return null;
 const request=row;
 const s=row.usage_snapshot as UsageBillingSnapshot;
 return {...(USAGE_ADMISSION_MESSAGES[row.failure_code]?{failure_code:row.failure_code}:{}),policy:USAGE_BILLING_POLICY,state:row.state,charged_points:String(row.charged_points??0),refunded_points:String(row.usage_refunded_points),reserved_points:request.held,cap_points:s.cap_points,budget_points:s.budget_points,rate_version:s.rate.version,multiplier_bps:s.multiplier_bps,unknown_requests:request.unknown,pending_requests:request.pending,updated_at:new Date(request.updated_at).toISOString(),finalization_pending:terminal(row.run_state)&&row.state==='held'};
}

type FinalizationFailure={run_id:string;reservation_id:string;code:string;attempts:number;next_at:string};
const failureCode=(error:unknown)=>{const code=(error as {code?:unknown})?.code;return typeof code==='string'&&/^[A-Z0-9_]{1,64}$/.test(code)?code:'USAGE_FINALIZATION_FAILED';};
/** Existing API maintenance; due-time ordering/backoff prevents a failed head from starving later tasks. */
export async function reconcilePendingUsageBilling(pool:Pool,onFailure:(failure:FinalizationFailure)=>void=failure=>console.error(JSON.stringify({kind:'usage_billing_finalization_failed',...failure}))){
 const rows=await transaction(pool,async c=>{
  const due=(await c.query(`SELECT c.id,c.owner_user_id,c.run_id FROM bb_credit_reservations c JOIN bb_runs r ON r.id=c.run_id AND r.owner_user_id=c.owner_user_id
   WHERE c.billing_policy=$1 AND c.state='held' AND c.usage_finalize_next_at<=clock_timestamp()
   AND r.state IN ('succeeded','failed','rejected','cancelled','test_completed')
   ORDER BY c.usage_finalize_next_at,c.created_at,c.id LIMIT 20 FOR UPDATE OF c SKIP LOCKED`,[USAGE_BILLING_POLICY])).rows;
  if(due.length)await c.query("UPDATE bb_credit_reservations SET usage_finalize_next_at=clock_timestamp()+interval '30 seconds' WHERE id=ANY($1::text[])",[due.map(r=>r.id)]);
  return due;
 });
 let pending=0;for(const row of rows){try{await reconcileUsageBilling(pool,row.owner_user_id,row.run_id);}catch(error){
  pending++;const code=failureCode(error);
  const saved=(await pool.query(`UPDATE bb_credit_reservations SET usage_finalize_attempts=usage_finalize_attempts+1,
   usage_finalize_last_error=$2,usage_finalize_next_at=clock_timestamp()+LEAST(300,5*power(2,LEAST(usage_finalize_attempts,6)))*interval '1 second'
   WHERE id=$1 AND state='held' RETURNING usage_finalize_attempts,usage_finalize_next_at`,[row.id,code])).rows[0];
  if(saved)onFailure({run_id:row.run_id,reservation_id:row.id,code,attempts:saved.usage_finalize_attempts,next_at:new Date(saved.usage_finalize_next_at).toISOString()});
 }}
 return {attempted:rows.length,pending};
}
