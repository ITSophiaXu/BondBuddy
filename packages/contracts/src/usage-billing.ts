import {Type,type Static} from '@sinclair/typebox';
import type {UsageRateCard} from './usage-pricing.js';
export type UsageBillingSnapshot={version:string;rate:UsageRateCard;multiplier_bps:string;cap_points:string;budget_points:string;platform_budget_units:string};
const integer=Type.String({pattern:'^(0|[1-9][0-9]{0,18})$'});
export const UsageBillingSummarySchema=Type.Object({policy:Type.Literal('llm_usage_markup_v1'),state:Type.Union([Type.Literal('held'),Type.Literal('settled'),Type.Literal('released')]),charged_points:integer,refunded_points:integer,reserved_points:integer,cap_points:integer,budget_points:integer,unknown_requests:Type.Integer({minimum:0}),pending_requests:Type.Integer({minimum:0}),rate_version:Type.String(),multiplier_bps:integer,updated_at:Type.String(),finalization_pending:Type.Boolean()},{additionalProperties:false});
export type UsageBillingSummary=Static<typeof UsageBillingSummarySchema>;
