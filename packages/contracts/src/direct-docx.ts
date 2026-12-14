import {Type,type Static} from '@sinclair/typebox';

export const DIRECT_DOCX_TIME_LIMIT_MS = 9_000_000;
export const STANDARD_AUTHORING_LIMIT_MS = 7_200_000;

/** Shared by the queue and the worker at startup, before a job can be claimed. */
export function directDocxTimeLimitMs(value?: string): number {
  if (value === undefined || value === '') return DIRECT_DOCX_TIME_LIMIT_MS;
  const ms = Number(value);
  if (!/^[1-9]\d*$/.test(value) || !Number.isSafeInteger(ms) || ms < 5_400_000 || ms > 10_800_000)
    throw new RangeError('BB_DIRECT_DOCX_TIME_LIMIT_MS must be an integer from 5400000 to 10800000');
  return ms;
}

export const DirectCheckStatusSchema=Type.Union([Type.Literal('passed'),Type.Literal('not_checked'),Type.Literal('mismatch')]);
export const DirectPageCheckSchema=Type.Object({version:Type.Literal('direct-docx-page-v1'),
  status:Type.Union([Type.Literal('passed'),Type.Literal('mismatch')]),baseline_pages:Type.Integer({minimum:1}),
  result_pages:Type.Integer({minimum:1}),ratio:Type.Number({minimum:0}),minimum_ratio:Type.Number({exclusiveMinimum:0,maximum:1}),
  libreoffice_version:Type.String({minLength:1,maxLength:128})},{additionalProperties:false});
export const DirectFinancialCheckSchema=Type.Object({version:Type.Literal('direct-financial-v1'),status:DirectCheckStatusSchema,
  compared:Type.Integer({minimum:0}),coverage:Type.Optional(Type.Object({
    total:Type.Integer({minimum:0}),covered:Type.Integer({minimum:0}),correct:Type.Integer({minimum:0}),
    missing:Type.Integer({minimum:0}),wrong:Type.Integer({minimum:0}),uncovered:Type.Integer({minimum:0}),unresolved:Type.Integer({minimum:0})
  },{additionalProperties:false})),corrected:Type.Optional(Type.Integer({minimum:0})),
  restored:Type.Optional(Type.Integer({minimum:0})),rolled_back:Type.Optional(Type.Integer({minimum:0})),
  consistency:Type.Optional(Type.Object({version:Type.Literal('financial-consistency-v1'),status:DirectCheckStatusSchema,
    compared:Type.Integer({minimum:0}),source_conflicts:Type.Integer({minimum:0}),document_conflicts:Type.Integer({minimum:0}),
    balance_errors:Type.Integer({minimum:0})},{additionalProperties:false})),issues:Type.Array(Type.Object({code:Type.String({minLength:1}),
    position_id:Type.Optional(Type.String({minLength:1,maxLength:1024})),scope:Type.Optional(Type.String()),period:Type.Optional(Type.String()),metric:Type.Optional(Type.String()),
    source:Type.Optional(Type.String()),document:Type.Optional(Type.String()),table:Type.Optional(Type.String()),body:Type.Optional(Type.String())},
    {additionalProperties:false}),{maxItems:100}),unchecked:Type.Array(Type.String(),{maxItems:100})},{additionalProperties:false});
export type DirectFinancialCheck=Static<typeof DirectFinancialCheckSchema>;
export const DirectDocxChecksSchema=Type.Object({page_check:DirectPageCheckSchema,financial_check:DirectFinancialCheckSchema},
  {additionalProperties:false});
export type DirectDocxChecks=Static<typeof DirectDocxChecksSchema>;

export const DIRECT_DOCX_BUDGET_THRESHOLDS = {
  model_requests: {warning:200, would_stop:400},
  tool_calls: {warning:200, would_stop:400},
  tool_output_bytes: {warning:1_500_000, would_stop:3_000_000},
  time_warning_fraction: 0.7,
} as const;
export type DirectDocxBudgetCounts = {model_requests:number; tool_calls:number; tool_output_bytes:number; compactions:number};
export type DirectDocxBudgetHistory = DirectDocxBudgetCounts & {time_warned:boolean};
export type DirectDocxBudgetRuntime = DirectDocxBudgetCounts & {
  mode:'measure'; time_limit_ms:number;
  time_limit_source:'active_execution'|'workspace'|'legacy_capture'|'remaining_window';
  average_step_ms:number|null;
  thresholds:typeof DIRECT_DOCX_BUDGET_THRESHOLDS;
  crossings:Record<string,{at:string; model_requests:number; compactions:number}>;
};
