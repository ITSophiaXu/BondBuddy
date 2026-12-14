import {Type,type Static} from '@sinclair/typebox';
import type {UsageRateCard} from './usage-pricing.js';
export type UsageBillingSnapshot={version:string;rate:UsageRateCard;multiplier_bps:string;cap_points:string|null;budget_points:string|null;platform_budget_units:string;request_limits?:{context_tokens:number;output_tokens:number;prepay_cost_units?:string;verified_source_ref:string};acceptance_ref?:string};
export const UsageBillingOfferSchema=Type.Object({policy:Type.Literal('llm_usage_markup_v1'),version:Type.String(),cap_points:Type.Union([Type.String(),Type.Null()]),multiplier_bps:Type.String(),rate_version:Type.String()},{additionalProperties:false});
export const usageBillingOffer=(s:UsageBillingSnapshot)=>({policy:'llm_usage_markup_v1' as const,version:s.version,cap_points:s.cap_points,multiplier_bps:s.multiplier_bps,rate_version:s.rate.version});
const integer=Type.String({pattern:'^(0|[1-9][0-9]{0,18})$'});
export const UsageBillingSummarySchema=Type.Object({failure_code:Type.Optional(Type.String({maxLength:64})),policy:Type.Literal('llm_usage_markup_v1'),state:Type.Union([Type.Literal('held'),Type.Literal('settled'),Type.Literal('released')]),charged_points:integer,refunded_points:integer,reserved_points:integer,cap_points:Type.Union([integer,Type.Null()]),budget_points:Type.Union([integer,Type.Null()]),unknown_requests:Type.Integer({minimum:0}),pending_requests:Type.Integer({minimum:0}),rate_version:Type.String(),multiplier_bps:integer,updated_at:Type.String(),finalization_pending:Type.Boolean()},{additionalProperties:false});
export type UsageBillingSummary=Static<typeof UsageBillingSummarySchema>;

/** Explicit platform failures only. A local user/credit pause is a control event. */
export const USAGE_PLATFORM_FAULT_CODES=[
 'MODEL_ADAPTER_CONFIG_INVALID','MODEL_SPAWN_FAILED','MODEL_TOOL_ATTEMPT_BLOCKED',
 'MODEL_OUTPUT_SCHEMA_INVALID','MODEL_TIMEOUT','MODEL_STREAM_BROKEN','MODEL_TURN_FAILED',
 'MODEL_PROVIDER_REQUEST_REJECTED','MODEL_PROVIDER_PAYLOAD_TOO_LARGE','MODEL_PROVIDER_OUTPUT_LIMIT',
 'MODEL_CONTEXT_ROTATION_REQUIRED','MODEL_PROVIDER_BALANCE_EXHAUSTED','MODEL_PROVIDER_AUTH_FAILED',
 'MODEL_PROVIDER_RATE_LIMITED','MODEL_PROCESS_EXIT_NONZERO','MODEL_OUTPUT_TOO_LARGE',
 'MODEL_RESULT_STORE_FAILED','MODEL_PRIOR_ATTEMPT_UNRESOLVED',
 'MODEL_USAGE_PLATFORM_BUDGET_EXHAUSTED','MODEL_USAGE_TASK_BUDGET_EXHAUSTED','MODEL_USAGE_PRICING_UNAVAILABLE','MODEL_USAGE_RECORDING_UNAVAILABLE','MODEL_USAGE_REQUEST_UNVERIFIABLE','MODEL_USAGE_LEASE_LOST'
] as const;
export const isUsagePlatformFault=(code:string|null|undefined):boolean=>
 USAGE_PLATFORM_FAULT_CODES.some(platform=>platform===code);
/** One conservative recovery reread is platform-paid; new requests remain billable. */
export function usageRequestBillable(platformFault:boolean,attempt:number,requestSeq:number):boolean{
 return !platformFault&&Number.isSafeInteger(attempt)&&attempt>0&&Number.isSafeInteger(requestSeq)&&requestSeq>0&&(attempt===1||requestSeq>1);
}

export type UsageAdmissionReason='credits'|'user_pause'|'platform_budget'|'task_budget'|'pricing_unavailable'|'recording_unavailable'|'request_unverifiable'|'lease_lost';
export class UsageAdmissionFailure extends Error {constructor(readonly reason:UsageAdmissionReason){super('MODEL_USAGE_ADMISSION_BLOCKED');}}
export function usageAdmissionCode(reason:UsageAdmissionReason){return {
 credits:'MODEL_USAGE_ADMISSION_BLOCKED',user_pause:'MODEL_USAGE_ADMISSION_BLOCKED',
 platform_budget:'MODEL_USAGE_PLATFORM_BUDGET_EXHAUSTED',task_budget:'MODEL_USAGE_TASK_BUDGET_EXHAUSTED',
 pricing_unavailable:'MODEL_USAGE_PRICING_UNAVAILABLE',recording_unavailable:'MODEL_USAGE_RECORDING_UNAVAILABLE',
 request_unverifiable:'MODEL_USAGE_REQUEST_UNVERIFIABLE',lease_lost:'MODEL_USAGE_LEASE_LOST'
}[reason];}
export const USAGE_ADMISSION_MESSAGES:Record<string,string>={
 MODEL_USAGE_PLATFORM_BUDGET_EXHAUSTED:'平台费用预算已用完，本轮已停止，已扣积分将退回。',
 MODEL_USAGE_TASK_BUDGET_EXHAUSTED:'本轮任务预算已用完，本轮已停止，已扣积分将退回。',
 MODEL_USAGE_PRICING_UNAVAILABLE:'计费费率或日历覆盖不足，本轮已停止，已扣积分将退回。',
 MODEL_USAGE_RECORDING_UNAVAILABLE:'用量回执暂时无法可靠保存，本轮已停止，已扣积分将退回。',
 MODEL_USAGE_REQUEST_UNVERIFIABLE:'请求用量上限无法核验，本轮已停止，已扣积分将退回。',
 MODEL_USAGE_LEASE_LOST:'执行连接已失效，已有进度保留，请核对任务状态。'
};
