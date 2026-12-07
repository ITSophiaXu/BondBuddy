import assert from 'node:assert/strict';
import test from 'node:test';
import {classifyCodexResult,directBudgetUsage,normalizeCodexUsage,type CodexProcessResult} from './codex-adapter.js';
import type {ModelGatewayRecord} from './model-gateway.js';
import * as adapter from './codex-adapter.js';

test('a failed or incomplete stream with measured usage is not a completed generation',()=>{
  const completed=(adapter as unknown as {completedGenerationResponse:(record:ModelGatewayRecord)=>boolean}).completedGenerationResponse;
  for(const [event,expected] of [['response.failed',false],['response.incomplete',false],['response.completed',true]] as const){
    const record={method:'POST',path:'/responses',upstream_attempted:true,outcome:'completed',
      response:{status:200,parse:'ok',terminal_event:event,usage:{total_tokens:12}}} as ModelGatewayRecord;
    assert.equal(completed(record),expected);
  }
});

test('soft stop measures every finished request and only hands a collected document to delivery',()=>{
  const rec={outcome:'completed',response:{status:200,parse:'ok',usage:{input_tokens:17,cached_input_tokens:6,
    output_tokens:10,reasoning_tokens:3,total_tokens:27}}} as ModelGatewayRecord;
  const usage=directBudgetUsage([rec,rec],2);
  assert.deepEqual(usage,{status:'measured',input_tokens:34,cached_input_tokens:12,output_tokens:20,reasoning_tokens:6,total_tokens:54});
  const raw={stop:'budget_stop',turn_completed:false,usage} as CodexProcessResult;
  const result=classifyCodexResult(raw,()=>({ok:true,value:{document:'collected'}}));
  assert.equal(result.outcome,'completed');assert.equal(result.finish_reason,'direct_budget_stop');
  for(const unknown of [directBudgetUsage([rec],2),directBudgetUsage([{...rec,outcome:'client_closed'}],1),normalizeCodexUsage(null)]){
    const interrupted=classifyCodexResult({...raw,usage:unknown},()=>({ok:true,value:{}}));
    assert.equal(interrupted.outcome,'pending_reconcile');assert.equal(interrupted.error_code,'MODEL_USAGE_PENDING');
  }
});
