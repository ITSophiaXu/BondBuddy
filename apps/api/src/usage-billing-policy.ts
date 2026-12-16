import {usageBillingOffer,type UsageBillingSnapshot} from '@bondbuddy/contracts';
import {isDeepStrictEqual} from 'node:util';
import {Problem} from './data.js';
import {validateUsageSnapshot} from './usage-billing.js';
/** Approved shared K; supplier prices and enrollment still need release configuration. */
export const USAGE_BILLING_MULTIPLIER_BPS='600000';
export function usagePilotSnapshot(owner:string,_points:string|null,env:NodeJS.ProcessEnv=process.env):UsageBillingSnapshot|undefined{
 if(env.BB_USAGE_BILLING_ENABLED!=='1'||!env.BB_USAGE_BILLING_OWNERS?.split(',').map(x=>x.trim()).includes(owner))return;
 const configured=JSON.parse(env.BB_USAGE_BILLING_SNAPSHOT??'null');
 if(!configured||typeof configured!=='object'||Array.isArray(configured))throw Error('USAGE_PILOT_SNAPSHOT_REQUIRED');
 if(configured.multiplier_bps!==undefined&&configured.multiplier_bps!==USAGE_BILLING_MULTIPLIER_BPS)throw Error('USAGE_PILOT_MULTIPLIER_NOT_APPROVED');
 if(configured.cap_points!=null||configured.budget_points!=null)throw Error('USAGE_PILOT_PRICE_CAP_NOT_ALLOWED');
 const s={...configured,multiplier_bps:USAGE_BILLING_MULTIPLIER_BPS,cap_points:null,budget_points:null} as UsageBillingSnapshot;
 validateUsageSnapshot(s);
 if(!s.acceptance_ref?.trim()||!s.request_limits?.verified_source_ref?.trim()||
 !Number.isSafeInteger(s.request_limits.context_tokens)||s.request_limits.context_tokens<1||
 !Number.isSafeInteger(s.request_limits.output_tokens)||s.request_limits.output_tokens<1||s.request_limits.output_tokens>s.request_limits.context_tokens)
 throw Error('USAGE_PILOT_ACCEPTANCE_AND_MODEL_LIMITS_REQUIRED');
 if(!/^[1-9][0-9]{0,79}$/.test(s.request_limits.prepay_cost_units??''))throw Error('USAGE_PILOT_PREPAY_LIMIT_REQUIRED');
 return s;
}
export {usageBillingOffer};

export function assertUsagePolicyAcceptance(owner:string,s:UsageBillingSnapshot,version:string|undefined,env:NodeJS.ProcessEnv=process.env){
 const current=usagePilotSnapshot(owner,s.cap_points,env);
 if(!version||version!==s.version||!current||!isDeepStrictEqual(current,s))throw new Problem(409,'QUOTE_CHANGED','按量方案未确认、已变化或试点已暂停；本次未启动，请重新核对报价。');
}
