import test from 'node:test';
import assert from 'node:assert/strict';
import { createModelProcessPerformance, withModelStagePerformance } from './model-performance.js';
import { PerformanceTraceRuntime, type PerformanceSpanHandle, type PerformanceSpanRecord } from '@bondbuddy/api/performance-trace';

function fixture() {
  let clock = 0;
  const records: { key: string; attributes: Record<string, unknown>; status?: string }[] = [];
  const startSpan = (key: string, attributes: Readonly<Record<string, unknown>> = {}): PerformanceSpanHandle => {
    const record = { key, attributes: { ...attributes }, status: undefined as string | undefined };
    records.push(record);
    return { spanId: `span-${records.length}`, annotate: attrs => Object.assign(record.attributes, attrs),
      end: (status, attrs) => { assert.equal(record.status, undefined, 'a span is finalized once'); record.status = status; Object.assign(record.attributes, attrs); } };
  };
  const exec = startSpan('model.exec');
  const observer = createModelProcessPerformance(exec, { now: () => clock, startSpan });
  const at = (time: number) => { clock = time; };
  const event = (type: string, id: string, extra: Record<string, unknown> = {}) => observer.activity({ type, item: { id, type: 'command_execution', ...extra } });
  return { observer, records, at, event };
}

test('CLI observation metrics distinguish first output from unknown TTFT and parallel tool wall time', () => {
  const f = fixture();
  f.at(2); f.observer.stdout(); f.at(3); f.observer.jsonEvent();
  f.at(7); f.observer.activity({ type: 'item.completed', item: { type: 'agent_message', text: 'PRIVATE_ANSWER' } });
  f.at(10); f.event('item.started', 'one', { command: 'PRIVATE_COMMAND', aggregated_output: 'PRIVATE_OUTPUT' });
  f.at(12); f.event('item.started', 'two');
  f.at(20); f.event('item.completed', 'one', { status: 'completed', exit_code: 0 });
  f.at(25); f.event('item.completed', 'two', { status: 'failed', exit_code: 1 });
  f.at(30); f.observer.finish('succeeded');
  f.observer.finish('failed');
  const summary = f.records[0].attributes;
  assert.equal(summary.first_stdout_ms, 2); assert.equal(summary.first_event_ms, 3);
  assert.equal(summary.first_agent_message_observed_ms, 7);
  assert.equal(summary.ttft_ms, null); assert.equal(summary.ttft_availability, 'not_exposed');
  assert.equal(summary.tool_duration_sum_ms, 23); assert.equal(summary.tool_busy_union_ms, 15);
  assert.equal(summary.tool_timing_complete, true);
  assert.deepEqual(f.records.slice(1).map(r => r.status), ['succeeded', 'failed']);
  assert.equal(f.records[2].attributes.result_status,'exit_1');
  assert.equal(JSON.stringify(f.records).includes('PRIVATE_'), false);
});

test('missing tool boundaries stay incomplete and never become fabricated zero-duration tools', () => {
  const f = fixture();
  f.at(4); f.event('item.completed', 'missing-start');
  f.at(5); f.event('item.completed', 'missing-start');
  f.at(10); f.event('item.started', 'missing-end');
  f.at(11); f.event('item.started', 'missing-end');
  f.at(20); f.observer.finish('cancelled');
  assert.equal(f.records.length, 2);
  assert.equal(f.records[1].status, 'interrupted');
  assert.equal(f.records[1].attributes.timing_complete, false);
  assert.equal(f.records[1].attributes.end_missing, true);
  const summary = f.records[0].attributes;
  assert.equal(summary.tool_missing_start_count, 1); assert.equal(summary.tool_missing_end_count, 1);
  assert.equal(summary.tool_busy_union_ms, null); assert.equal(summary.tool_duration_sum_ms, null);
  assert.equal(summary.first_stdout_ms, null); assert.equal(summary.first_event_ms, null);
  assert.equal(summary.first_agent_message_observed_ms, null);
});

test('tool tracking is bounded and excludes text items and raw identifiers', () => {
  const f = fixture();
  for (let i = 0; i < 140; i++) { f.event('item.started', `private-${i}`); f.event('item.completed', `private-${i}`); }
  f.observer.activity({ type: 'item.started', item: { id: 'private-reason', type: 'reasoning', text: 'PRIVATE_REASONING' } });
  f.observer.finish('succeeded');
  assert.equal(f.records.length, 129);
  assert.ok(Number(f.records[0].attributes.tool_omitted_count) > 0);
  assert.equal(f.records[0].attributes.tool_timing_complete, false);
  assert.equal(f.records[0].attributes.tool_duration_sum_ms, null);
  assert.equal(JSON.stringify(f.records).includes('private-'), false);
  assert.equal(JSON.stringify(f.records).includes('PRIVATE_REASONING'), false);
});

test('one thousand tools keep bounded detail while measured aggregate continues after 128',()=>{
  const f=fixture();
  for(let i=0;i<1000;i++){
    f.at(i*3);f.event('item.started',`private-${i}`);
    f.at(i*3+2);f.event('item.completed',`private-${i}`);
  }
  f.at(3001);f.observer.finish('succeeded');
  const summary=f.records[0].attributes;
  assert.equal(f.records.length,129);
  assert.equal(summary.tool_observed_start_count,1000);
  assert.equal(summary.tool_measured_count,1000);
  assert.equal(summary.tool_measured_duration_sum_ms,2000);
  assert.equal(summary.tool_measured_busy_union_ms,2000);
  assert.equal(summary.tool_omitted_count,872);
  assert.equal(summary.tool_timing_complete,false);
  assert.equal(summary.tool_dedup_uncertain,true,'bounded recent IDs cannot promise perfect deduplication');
});

test('file authoring command categories retain durations and failures after detail overflows',()=>{
  const f=fixture();
  for(let i=0;i<200;i++){
    f.at(i*4);f.event('item.started',`private-${i}`,{command:i%2===0?'python -m bondbuddy_file_authoring.fixed_edit inspect --input input.json':'python -m bondbuddy_file_authoring.fixed_edit apply --input input.json'});
    f.at(i*4+3);f.event('item.completed',`private-${i}`,{exit_code:i===199?1:0});
  }
  f.at(801);f.observer.finish('succeeded');
  const summary=f.records[0].attributes;
  assert.equal(summary.document_inspect_count,100);
  assert.equal(summary.document_apply_count,100);
  assert.equal(summary.document_apply_failed_count,1);
  assert.equal(summary.document_apply_duration_ms,300);
  assert.equal(summary.document_inspect_duration_ms,300);
  assert.equal(JSON.stringify(f.records).includes('input.json'),false);
});

test('active long exec emits a bounded checkpoint before a hard termination can skip finish',async()=>{
  const snapshots:Record<string,unknown>[]=[];
  const exec:PerformanceSpanHandle={spanId:'synthetic-exec',annotate:attrs=>snapshots.push({...attrs}),end:()=>{}};
  const observer=createModelProcessPerformance(exec,{now:()=>10,sampleIntervalMs:5,
    resourceSampler:async()=>({resource_scope:'shared_worker_container',resource_availability:'cgroup_v2',
      cgroup_cpu_usage_usec:100,cgroup_cpu_throttled_usec:2,cgroup_memory_bytes:1024,cgroup_process_count:3}),
    startSpan:()=>({spanId:'synthetic-tool',annotate(){},end(){}})});
  observer.activity({type:'item.started',item:{id:'private-tool',type:'command_execution'}});
  await new Promise(resolve=>setTimeout(resolve,30));
  assert.ok(snapshots.some(s=>s.tool_active_count===1&&s.resource_sample_count===1&&s.cgroup_cpu_throttled_usec===2));
  assert.equal(JSON.stringify(snapshots).includes('private-tool'),false);
  observer.finish('interrupted');
});

test('no trace context avoids metric bookkeeping and preserves stage values', async () => {
  const observer = createModelProcessPerformance({ spanId: null, end() {}, annotate() {} }, {
    now: () => assert.fail('no-op observer must not read the clock'), startSpan: () => assert.fail('no-op observer must not allocate a span') });
  observer.stdout(); observer.jsonEvent(); observer.activity({ type: 'item.started', item: { id: 'x', type: 'command_execution' } }); observer.finish('succeeded');
  const failed = { kind: 'fail' as const, code: 'WORD_QUALITY_REJECTED' };
  assert.equal(await withModelStagePerformance('authoring.repair', {}, () => failed), failed);
});

test('business failures, pauses and stops retain their status while telemetry failure is isolated', async () => {
  const rows = new Map<string, PerformanceSpanRecord>();
  const runtime = new PerformanceTraceRuntime(async (_sessions, batch) => { for (const row of batch) rows.set(row.span_id, row); });
  await runtime.trace({ ownerUserId: 'owner', projectId: 'project', runId: 'run' }, async () => {
    await withModelStagePerformance('authoring.repair', { repair_round: 1 }, async () => ({ kind: 'fail', code: 'WORD_QUALITY_REJECTED' }));
    await withModelStagePerformance('authoring.repair', { repair_round: 2 }, async () => ({ kind: 'pause', stage: 'provider_reconcile', reason: 'provider_result_pending' }));
  });
  await runtime.drain();
  assert.deepEqual([...rows.values()].filter(r => r.step_key === 'authoring.repair').map(r => r.status), ['failed', 'paused']);
  const broken = new PerformanceTraceRuntime(async () => { throw Error('SYNTHETIC_LOG_STORE_FAILURE'); });
  const answer = { kind: 'done' as const, value: 17 };
  assert.equal(await broken.trace({ ownerUserId: 'owner', projectId: 'project', runId: 'run' }, () => withModelStagePerformance('authoring.repair', {}, () => answer)), answer);
  await broken.drain();
});
