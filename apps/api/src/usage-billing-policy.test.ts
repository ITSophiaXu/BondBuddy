import test from 'node:test';
import assert from 'node:assert/strict';
import {USAGE_COST_SCALE as S} from '@bondbuddy/contracts';
import {assertUsagePolicyAcceptance,usagePilotSnapshot} from './usage-billing-policy.js';
test('usage enrollment defaults off and requires explicit owner, limits, prepayment, price and acceptance',()=>{
 assert.equal(usagePilotSnapshot('owner','100',{}),undefined);
 assert.equal(usagePilotSnapshot('owner','100',{BB_USAGE_BILLING_ENABLED:'1',BB_USAGE_BILLING_OWNERS:'other'}),undefined);
 const s={version:'synthetic',multiplier_bps:'30000',cap_points:'200',budget_points:'200',platform_budget_units:String(S),acceptance_ref:'synthetic-only',request_limits:{context_tokens:1000,output_tokens:32,verified_source_ref:'synthetic-model-limit',prepay_cost_units:String(S/100n)},rate:{version:'synthetic',provider:'synthetic',model_id:'synthetic',currency:'CNY',effective_from:'2020-01-01T00:00:00Z',effective_until:'2100-01-01T00:00:00Z',verified_source_ref:'synthetic',calendar:{version:'synthetic',from:'2020-01-01',until:'2100-01-01',workdays:[]},peak_windows:[],off_peak:{input:'1',cached_input:'0.02',output:'4'},peak:{input:'2',cached_input:'0.04',output:'8'}}};
 const env={BB_USAGE_BILLING_ENABLED:'1',BB_USAGE_BILLING_OWNERS:'owner',BB_USAGE_BILLING_SNAPSHOT:JSON.stringify(s)};
 const offered=usagePilotSnapshot('owner','100',env)!;assert.equal(offered.cap_points,'100');
 assert.doesNotThrow(()=>assertUsagePolicyAcceptance('owner',offered,offered.version,env));
 assert.throws(()=>assertUsagePolicyAcceptance('owner',offered,undefined,env),/未确认/);
 assert.throws(()=>assertUsagePolicyAcceptance('owner',offered,offered.version,{...env,BB_USAGE_BILLING_ENABLED:'0'}),/试点已暂停/);
 assert.throws(()=>assertUsagePolicyAcceptance('other',offered,offered.version,env));
 assert.throws(()=>usagePilotSnapshot('owner','100',{...env,BB_USAGE_BILLING_SNAPSHOT:JSON.stringify({...s,acceptance_ref:''})}),/ACCEPTANCE/);
 assert.throws(()=>usagePilotSnapshot('owner','100',{...env,BB_USAGE_BILLING_SNAPSHOT:JSON.stringify({...s,multiplier_bps:'0'})}));
});
