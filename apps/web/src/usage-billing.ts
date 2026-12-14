import type {UsageBillingSummary} from '@bondbuddy/contracts';
import {USAGE_ADMISSION_MESSAGES,formatPoints} from '@bondbuddy/contracts';
import {esc} from './ui.js';
export function usageLimitText(cap:string|null){return cap===null?'不设价格封顶':'本次封顶 '+formatPoints(cap)+' 积分';}
export function usageBillingReceipt(s:UsageBillingSummary){
 const net=BigInt(s.charged_points)-BigInt(s.refunded_points);
 return `<section class="authoring-credit-meter" aria-label="实际用量费用">${s.failure_code?`<p role="alert">${esc(USAGE_ADMISSION_MESSAGES[s.failure_code]??'本轮计费需要核对。')}</p>`:''}<div><span>${s.refunded_points==='0'?'已确认消耗':'当前净消耗'}</span><strong role="status">${formatPoints(net<0n?0n:net)} 积分</strong></div><p>预留待确认 ${formatPoints(s.reserved_points)} 积分 · ${usageLimitText(s.cap_points)}${s.refunded_points!=='0'?' · 已退回 '+formatPoints(s.refunded_points)+' 积分':''}</p><p>${s.finalization_pending?'正在核对最终账单，成果可正常查看和下载。':s.state==='held'?'按已返回的实际用量更新；尚未确认的用量不估扣。':'结算已完成。'} 更新于 ${esc(s.updated_at)}</p><details><summary>计费说明</summary><p>输入、缓存与输出分别按冻结费率计算，任务累计取整。未完成交付及平台故障退款，平台重试和恢复重读不额外收费。费率 ${esc(s.rate_version)}，系数 ${esc(String(Number(s.multiplier_bps)/10000))}。</p></details></section>`;
}
