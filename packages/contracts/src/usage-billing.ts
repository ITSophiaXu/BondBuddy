import {Type,type Static} from '@sinclair/typebox';
import type {UsageRateCard} from './usage-pricing.js';
export type UsageBillingSnapshot={version:string;rate:UsageRateCard;multiplier_bps:string;cap_points:string;budget_points:string;platform_budget_units:string;request_limits?:{context_tokens:number;output_tokens:number;prepay_cost_units?:string;verified_source_ref:string};acceptance_ref?:string};
export const UsageBillingOfferSchema=Type.Object({policy:Type.Literal('llm_usage_markup_v1'),version:Type.String(),cap_points:Type.String(),multiplier_bps:Type.String(),rate_version:Type.String()},{additionalProperties:false});
export const usageBillingOffer=(s:UsageBillingSnapshot)=>({policy:'llm_usage_markup_v1' as const,version:s.version,cap_points:s.cap_points,multiplier_bps:s.multiplier_bps,rate_version:s.rate.version});
const integer=Type.String({pattern:'^(0|[1-9][0-9]{0,18})$'});
export const UsageBillingSummarySchema=Type.Object({policy:Type.Literal('llm_usage_markup_v1'),state:Type.Union([Type.Literal('held'),Type.Literal('settled'),Type.Literal('released')]),charged_points:integer,refunded_points:integer,reserved_points:integer,cap_points:integer,budget_points:integer,unknown_requests:Type.Integer({minimum:0}),pending_requests:Type.Integer({minimum:0}),rate_version:Type.String(),multiplier_bps:integer,updated_at:Type.String(),finalization_pending:Type.Boolean()},{additionalProperties:false});
export type UsageBillingSummary=Static<typeof UsageBillingSummarySchema>;
