import assert from 'node:assert/strict';
import test from 'node:test';
import { DirectDocxBudget, restoredDirectDocxTimeBudget } from './direct-docx-budget.js';
import { analyzeModelRequest } from './model-gateway.js';

test('workspace warnings use 70% of the first pinned window across deployments', () => {
  const start = Date.UTC(2026,0,1), minute = 60_000, now = start + 50*minute;
  const deadlineAt = new Date(start + 90*minute).toISOString();
  const first = {logical_call_id:'file-authoring-v1',deadline_at:deadlineAt,prepared_at:new Date(start).toISOString()};
  const later = {...first,prepared_at:new Date(now).toISOString()};
  const legacy = restoredDirectDocxTimeBudget({later,first},first.logical_call_id,deadlineAt,now);
  assert.deepEqual(legacy,{limitMs:90*minute,source:'legacy_capture'});
  const meter = new DirectDocxBudget(legacy,()=>{});
  assert.equal(meter.warningAt(Date.parse(deadlineAt)),start + 63*minute);
  const modern = {...first,time_limit_ms:90*minute,prepared_at:new Date(start + minute).toISOString()};
  assert.deepEqual(restoredDirectDocxTimeBudget({later,modern},first.logical_call_id,deadlineAt,now),
    {limitMs:90*minute,source:'workspace'});
  assert.deepEqual(restoredDirectDocxTimeBudget({},first.logical_call_id,deadlineAt,now),
    {limitMs:40*minute,source:'remaining_window'});
});

test('direct measure counts UTF-8 bytes and gateway compactions, crosses thresholds once and continues', () => {
  const events: Record<string,unknown>[] = [];
  const meter = new DirectDocxBudget({limitMs:9_000_000,source:'active_execution'}, e => events.push(e), {
    model_requests:198,compactions:1,tool_calls:199,tool_output_bytes:1_499_999,time_warned:false,
  });
  const request = analyzeModelRequest(Buffer.from('{"tools":[{"type":"function"}]}'));
  meter.request({path:'/responses', request});
  meter.request({path:'/responses', request:analyzeModelRequest(Buffer.from('{"tools":[]}'))});
  meter.request({path:'/responses/compact', request:null});
  const result={content:[{type:'text',text:'回执'}]};
  meter.toolStarted();
  meter.toolCompleted({type:'command_execution',aggregated_output:'中文'});
  meter.toolCompleted({type:'mcp_tool_call',result});
  meter.timeWarning();
  meter.timeWarning();
  for(let i=0;i<401;i++){meter.request({path:'/responses',request});meter.toolStarted();}
  meter.toolCompleted({type:'command_execution',aggregated_output:'x'.repeat(1_500_001)});
  const data = meter.snapshot(4040);
  assert.equal(data.model_requests,404);
  assert.equal(data.tool_calls,402);
  assert.equal(data.compactions,2);
  assert.equal(data.tool_output_bytes,6+Buffer.byteLength(JSON.stringify(result))+1_500_001);
  assert.equal(data.average_step_ms,10);
  assert.deepEqual(Object.keys(data.crossings).sort(),[
    'model_requests_warning','model_requests_would_stop','time_warning','tool_calls_warning',
    'tool_calls_would_stop','tool_output_bytes_warning','tool_output_bytes_would_stop',
  ]);
  assert.equal(events.length,7);
  assert.equal(data.crossings.time_warning.model_requests,201);
  assert.equal(data.crossings.time_warning.compactions,3);
  assert.ok(!JSON.stringify(data).includes('回执'));
  const empty = new DirectDocxBudget({limitMs:9_000_000,source:'active_execution'},()=>{},{
    model_requests:0,tool_calls:0,tool_output_bytes:0,compactions:0,time_warned:true,
  });
  empty.timeWarning();
  assert.equal(empty.snapshot(10).average_step_ms,null);
  assert.deepEqual(empty.snapshot(10).crossings,{});
});
