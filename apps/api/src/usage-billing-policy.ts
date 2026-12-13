import {usageBillingOffer,type UsageBillingSnapshot} from '@bondbuddy/contracts';
import {isDeepStrictEqual} from 'node:util';
import {Problem} from './data.js';
import {validateUsageSnapshot} from './usage-billing.js';
/** Release configuration only. No tariff/K/default customer enrollment. */
export function usagePilotSnapshot(owner:string,points:string,env:NodeJS.ProcessEnv=process.env):UsageBillingSnapshot|undefined{
 if(env.BB_USAGE_BILLING_ENABLED!=='1'||!env.BB_USAGE_BILLING_OWNERS?.split(',').map(x=>x.trim()).includes(owner))return;
 const s=JSON.parse(env.BB_USAGE_BILLING_SNAPSHOT??'null') as UsageBillingSnapshot;
 validateUsageSnapshot(s);
 if(!s.acceptance_ref?.trim()||!s.request_limits?.verified_source_ref?.trim()||
 !Number.isSafeInteger(s.request_limits.context_tokens)||s.request_limits.context_tokens<1||
 !Number.isSafeInteger(s.request_limits.output_tokens)||s.request_limits.output_tokens<1||s.request_limits.output_tokens>s.request_limits.context_tokens)
 throw Error('USAGE_PILOT_ACCEPTANCE_AND_MODEL_LIMITS_REQUIRED');
 if(!/^[1-9][0-9]{0,79}$/.test(s.request_limits.prepay_cost_units??''))throw Error('USAGE_PILOT_PREPAY_LIMIT_REQUIRED');
 const cap=BigInt(s.cap_points)<BigInt(points)?BigInt(s.cap_points):BigInt(points);
 if(!cap)return;
 return {...s,cap_points:String(cap),budget_points:String(BigInt(s.budget_points)<cap?BigInt(s.budget_points):cap)};
}
export {usageBillingOffer};

export function assertUsagePolicyAcceptance(owner:string,s:UsageBillingSnapshot,version:string|undefined,env:NodeJS.ProcessEnv=process.env){
 const current=usagePilotSnapshot(owner,s.cap_points,env);
 if(!version||version!==s.version||!current||!isDeepStrictEqual(current,s))throw new Problem(409,'QUOTE_CHANGED','按量方案未确认、已变化或试点已暂停；本次未启动，请重新核对报价。');
}
