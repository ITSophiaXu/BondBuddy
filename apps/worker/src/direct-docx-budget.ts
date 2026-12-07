import { DIRECT_DOCX_BUDGET_THRESHOLDS as thresholds, type DirectDocxBudgetCounts,
  type DirectDocxBudgetHistory, type DirectDocxBudgetRuntime, type FileAuthoringCapture } from '@bondbuddy/contracts';
import type { ModelGatewayRecord } from './model-gateway.js';

import { DirectCommandMetrics } from './direct-command-metrics.js';

export function directCompaction(record: Pick<ModelGatewayRecord,'path'|'request'>) {
  const path = record.path.split('?')[0];
  return path.endsWith('/responses/compact') || path.endsWith('/responses') &&
    record.request?.analysis === 'parsed' && record.request.tool_count === 0;
}

export function directToolOutputBytes(item:Record<string,unknown>) {
  const output = item.type === 'command_execution' ? item.aggregated_output
    : item.type === 'mcp_tool_call' ? item.result ?? item.error : undefined;
  return output == null ? 0 : Buffer.byteLength(typeof output === 'string' ? output : JSON.stringify(output));
}

type Metric = 'model_requests' | 'tool_calls' | 'tool_output_bytes';
const zero: DirectDocxBudgetCounts = {model_requests:0, tool_calls:0, tool_output_bytes:0, compactions:0};

export type DirectDocxTimeBudget = {limitMs:number; source:DirectDocxBudgetRuntime['time_limit_source']};

type CapturedClock = Pick<FileAuthoringCapture,'logical_call_id'|'deadline_at'|'prepared_at'|'time_limit_ms'>;
/** Before the cap itself was persisted, the first durable intent was the earliest recorded start. */
export function restoredDirectDocxTimeBudget(captures:Record<string,CapturedClock>, logicalCallId:string,
  deadlineAt:string, now:number):DirectDocxTimeBudget {
  const first = Object.values(captures).filter(c => c.logical_call_id === logicalCallId && c.deadline_at === deadlineAt
    && Number.isFinite(Date.parse(c.prepared_at))).sort((a,b) => a.prepared_at.localeCompare(b.prepared_at))[0];
  if (first?.time_limit_ms && Number.isSafeInteger(first.time_limit_ms) && first.time_limit_ms > 0)
    return {limitMs:first.time_limit_ms,source:'workspace'};
  const deadline = Date.parse(deadlineAt);
  if (first && Date.parse(first.prepared_at) < deadline)
    return {limitMs:deadline-Date.parse(first.prepared_at),source:'legacy_capture'};
  return {limitMs:Math.max(1,deadline-now),source:'remaining_window'};
}

/** Counts for this attempt are persisted once. Thresholds use the run's prior completed attempts too. */
export class DirectDocxBudget {
  private counts = {...zero};
  private crossings: DirectDocxBudgetRuntime['crossings'] = {};
  constructor(private time: DirectDocxTimeBudget, private emit: (fields: Record<string,unknown>) => void,
    private prior: DirectDocxBudgetHistory = {...zero, time_warned:false}, readonly commands = new DirectCommandMetrics()) {}

  private mark(key: string) {
    if (this.crossings[key]) return;
    const state = {at:new Date().toISOString(), model_requests:this.prior.model_requests + this.counts.model_requests,
      compactions:this.prior.compactions + this.counts.compactions};
    this.crossings[key] = state;
    this.emit({event:'direct_docx_budget_threshold', crossing:key, mode:'measure',
      time_limit_ms:this.time.limitMs, time_limit_source:this.time.source, ...state});
  }

  private add(metric: Metric, increment: number) {
    const before = this.prior[metric] + this.counts[metric];
    this.counts[metric] += increment;
    for (const [level, threshold] of Object.entries(thresholds[metric])) {
      if (before < threshold && before + increment >= threshold) this.mark(`${metric}_${level}`);
    }
  }

  request(record: Pick<ModelGatewayRecord,'path'|'request'> & {duration_ms?:number}) {
    if (directCompaction(record)) {
      this.counts.compactions++;
      this.commands.compact(record.duration_ms ?? 0);
    }
    this.add('model_requests', 1);
  }

  toolStarted() { this.add('tool_calls', 1); }

  toolCompleted(item: Record<string,unknown>) {
    const bytes = directToolOutputBytes(item);
    this.commands.record(item,bytes);
    this.add('tool_output_bytes', bytes);
  }

  warningAt(deadlineMs:number) { return deadlineMs - Math.round(this.time.limitMs * (1 - thresholds.time_warning_fraction)); }
  timeWarning() { if (!this.prior.time_warned) this.mark('time_warning'); }

  snapshot(durationMs: number): DirectDocxBudgetRuntime & {windows:ReturnType<DirectCommandMetrics['snapshot']>} {
    return {...this.counts, windows:this.commands.snapshot(), mode:'measure', time_limit_ms:this.time.limitMs, time_limit_source:this.time.source,
      thresholds, crossings:{...this.crossings},
      average_step_ms:this.counts.model_requests ? Math.round(durationMs / this.counts.model_requests) : null};
  }
}
