import assert from 'node:assert/strict';
import { test } from 'node:test';
import { summarizeCodexExecution } from './compare-codex-execution.mjs';
test('private command evidence is compared without reproducing material text or reasoning',()=>{
  const ev=i=>JSON.stringify({type:'item.completed',item:{id:'cmd-'+i,type:'command_execution',command:'read private-material.docx',exit_code:i===1?1:0,status:i===1?'failed':'completed',aggregated_output:'private-body'}});
  const log=['[stdout]',ev(1),ev(1),ev(2),JSON.stringify({type:'item.completed',item:{id:'mcp-1',type:'mcp_tool_call',server:'bb_continuation',tool:'checkpoint',status:'failed'}}),JSON.stringify({type:'item.completed',item:{id:'message-1',type:'agent_message',text:'private-reasoning'}}),'[stderr]','not JSON',JSON.stringify({kind:'model_gateway',event:'summary',requests:10})].join('\n');
  const s=summarizeCodexExecution(log);assert.equal(s.completed_items,4);assert.equal(s.model_http_requests,10);
  assert.equal(s.repeated_exact_commands[0].items.length,2);assert.equal(s.repeated_exact_commands[0].failures,1);
  assert.equal(s.mcp_tools['bb_continuation/checkpoint/failed'],1);
  assert.doesNotMatch(JSON.stringify(s),/private-material|private-body|private-reasoning/);
});
test('a partial malformed trace remains explicitly partial',()=>{
  const s=summarizeCodexExecution('[stdout]\n{"type":"item.completed","item":');
  assert.equal(s.completed_turns,0);assert.equal(s.completed_items,0);assert.match(s.evidence_scope,/incomplete/);
});
