import assert from 'node:assert/strict';
import test from 'node:test';
import {ActiveRouteRequests,finishRouteObservation} from './direct-route-profile.js';

const route = {route:'copilot/gpt-6-sol',reasoning_effort:'max'};
const cmd=(args:string, output:unknown)=>({type:'command_execution',exit_code:0,
  command:'python direct_batch.py '+args,aggregated_output:JSON.stringify(output)});

test('actual requests are counted once across mixed batches, failed reads, attempts and pending items',()=>{
  const counts=new ActiveRouteRequests(route);
  counts.request();
  counts.tool(cmd('read --next-batch',{items:[{item:'I00001'},{item:'I00002'},{item:'I00001'}]}));
  counts.request();counts.request();
  counts.tool(cmd('decide --file f',{ok:true,accepted:['I00001','I00002']}));
  counts.request();
  counts.tool(cmd('read --next-batch',{items:[{item:'I00003'}]}));counts.request();
  const prior=new ActiveRouteRequests(route);
  prior.tool(cmd('read --item I00001',{item:'I00001'}));prior.request();
  const unrelated=new ActiveRouteRequests({...route,reasoning_effort:'low'});unrelated.request();
  const state={'update-inventory.json':{items:[
    {id:'I00001',type:'period_text',priority:'H'},{id:'I00002',type:'stale_table',priority:'M'},
    {id:'I00003',type:'stale_table',priority:'H'},{id:'I00004',type:'stale_table',priority:null}]},
    'worklist-state.json':{items:{I00001:{disposition:'changed'},I00002:{disposition:'keep_no_material'},
      I00003:{disposition:'pending'},I00004:{disposition:'host_final'}}}};
  const observed=finishRouteObservation(route,'run-1',state,[counts.snapshot(),prior.snapshot(),unrelated.snapshot()]);
  assert.equal(observed.requests,6);
  assert.equal(observed.unattributed_requests,2);
  assert.deepEqual(observed.by_type.period_text,{requests:2,resolved_items:1,requests_per_resolved_item:2});
  assert.deepEqual(observed.by_type.stale_table,{requests:2,resolved_items:1,requests_per_resolved_item:2});
});

test('unknown identifiers and types with unobserved completions cannot calibrate later runs',()=>{
  const a=new ActiveRouteRequests(route);
  a.tool(cmd('read --next-batch',{items:[{item:'I88888'}]}));a.request();
  a.tool({...cmd('read --next-batch', {items:[{item:'I00003'}]}),exit_code:1});a.request();
  const recorded=finishRouteObservation(route,'run-x',{'update-inventory.json':{items:[
    {id:'I00003',type:'period_text',priority:'H'}]},'worklist-state.json':{items:{I00003:{disposition:'changed'}}}},[a.snapshot()]);
  assert.equal(recorded.unattributed_requests,2);
  assert.equal(recorded.by_type.period_text.requests_per_resolved_item,null);
});
