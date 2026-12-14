import test from 'node:test';
import assert from 'node:assert/strict';
import {USAGE_COST_SCALE as S,usagePoints,usageBillingOffer} from '@bondbuddy/contracts';
import {validateUsageSnapshot} from './usage-billing.js';
import {assertUsagePolicyAcceptance,usagePilotSnapshot,USAGE_BILLING_MULTIPLIER_BPS} from './usage-billing-policy.js';
const snapshot=()=>({version:'synthetic-k60-uncapped',multiplier_bps:USAGE_BILLING_MULTIPLIER_BPS,cap_points:null,budget_points:null,platform_budget_units:String(S*1000n),acceptance_ref:'synthetic-only',request_limits:{context_tokens:1000,output_tokens:32,verified_source_ref:'synthetic-model-limit',prepay_cost_units:String(S/100n)},rate:{version:'synthetic',provider:'synthetic',model_id:'synthetic',currency:'CNY' as const,effective_from:'2020-01-01T00:00:00Z',effective_until:'2100-01-01T00:00:00Z',verified_source_ref:'synthetic',calendar:{version:'synthetic',from:'2020-01-01',until:'2100-01-01',workdays:[]},peak_windows:[] as [number,number][],off_peak:{input:'1',cached_input:'0.02',output:'4'},peak:{input:'2',cached_input:'0.04',output:'8'}}});
const environment=(s:unknown=snapshot())=>({BB_USAGE_BILLING_ENABLED:'1',BB_USAGE_BILLING_OWNERS:'owner',BB_USAGE_BILLING_SNAPSHOT:JSON.stringify(s)});
test('usage enrollment stays off without switch or owner and requires acceptance/limits',()=>{
 assert.equal(usagePilotSnapshot('owner','100',{}),undefined);
 assert.equal(usagePilotSnapshot('other','100',environment()),undefined);
 const s=snapshot(),env=environment(),offered=usagePilotSnapshot('owner','100',env)!;
 assert.equal(offered.cap_points,null);assert.equal(offered.budget_points,null);
 assert.doesNotThrow(()=>assertUsagePolicyAcceptance('owner',offered,offered.version,env));
 assert.throws(()=>assertUsagePolicyAcceptance('owner',offered,undefined,env),/未确认/);
 assert.throws(()=>assertUsagePolicyAcceptance('owner',offered,offered.version,{...env,BB_USAGE_BILLING_ENABLED:'0'}),/试点已暂停/);
 assert.throws(()=>usagePilotSnapshot('owner','100',environment({...s,acceptance_ref:''})),/ACCEPTANCE/);
 assert.throws(()=>usagePilotSnapshot('owner','100',environment({...s,request_limits:{...s.request_limits,prepay_cost_units:'0'}})),/PREPAY/);
});
test('new quotes use the approved K60 without source-price ceilings and reject capped or other-K configuration',()=>{
 const {multiplier_bps,cap_points,budget_points,...withoutCommercialValues}=snapshot();
 const offered=usagePilotSnapshot('owner','1',environment(withoutCommercialValues))!;
 assert.equal(offered.multiplier_bps,'600000');assert.equal(offered.cap_points,null);
 assert.equal(usageBillingOffer(offered).cap_points,null);
 assert.equal(usagePoints(String(5n*S),offered.multiplier_bps,offered.cap_points),30000n);
 for(const bad of ['0','350000','900000',600000])assert.throws(()=>usagePilotSnapshot('owner','1',environment({...snapshot(),multiplier_bps:bad})),/MULTIPLIER_NOT_APPROVED/);
 assert.throws(()=>usagePilotSnapshot('owner','1',environment({...snapshot(),cap_points:'8864',budget_points:'8864'})),/PRICE_CAP_NOT_ALLOWED/);
 assert.throws(()=>usagePilotSnapshot('owner','1',environment(null)),/SNAPSHOT_REQUIRED/);
});
test('already frozen legacy snapshots keep their coefficient and cap; they cannot be silently reused as a new offer',()=>{
 const old={...snapshot(),version:'synthetic-legacy',multiplier_bps:'30000',cap_points:'8864',budget_points:'8864'};
 const copy=structuredClone(old);
 assert.doesNotThrow(()=>validateUsageSnapshot(old));
 assert.equal(usagePoints(String(S),old.multiplier_bps,old.cap_points),300n);
 assert.throws(()=>assertUsagePolicyAcceptance('owner',old,old.version,environment()),/已变化/);
 assert.deepEqual(old,copy);
});