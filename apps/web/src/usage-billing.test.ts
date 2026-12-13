import test from 'node:test';
import assert from 'node:assert/strict';
import {usageBillingReceipt} from './usage-billing.js';
import type {UsageBillingSummary} from '@bondbuddy/contracts';
test('usage receipt displays exact confirmed/held/cap/refund independently and keeps downloads available on accounting retry',()=>{
 const s:UsageBillingSummary={policy:'llm_usage_markup_v1',state:'held',charged_points:'12',refunded_points:'4',reserved_points:'2',cap_points:'8864',budget_points:'8864',unknown_requests:1,pending_requests:1,rate_version:'<script>',multiplier_bps:'30000',updated_at:'2026-12-12T00:00:00Z',finalization_pending:true};
 const html=usageBillingReceipt(s);assert.match(html,/8 积分/);assert.match(html,/当前净消耗/);assert.match(html,/待确认 2 积分/);assert.match(html,/封顶 8,864 积分/);assert.match(html,/已退回 4 积分/);assert.match(html,/成果可正常查看和下载/);assert.ok(!html.includes('<script>'));
});
