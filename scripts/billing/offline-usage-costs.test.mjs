import test from 'node:test';
import assert from 'node:assert/strict';
import {summarizeUsage} from './offline-usage-costs.mjs';
const card={version:'synthetic',provider:'synthetic',model_id:'s',currency:'CNY',effective_from:'2026-01-01T00:00:00Z',effective_until:'2027-01-01T00:00:00Z',verified_source_ref:'synthetic',calendar:{version:'s',from:'2026-12-01',until:'2027-01-01',workdays:[]},peak_windows:[],off_peak:{input:'1',cached_input:'0.02',output:'4'},peak:{input:'2',cached_input:'0.04',output:'8'}};
const row={attempt_id:'s',seq:1,run_id:'r',provider:'synthetic',model_id:'s',dispatched_at:'2026-12-12T12:00:00Z',upstream_attempted:true,usage_parse:'ok',input_tokens:1000000,cached_input_tokens:800000,output_tokens:100000};
test('offline report deduplicates exact rows and explicitly reports incomplete history',()=>{
 const report=summarizeUsage([row,row,{...row,seq:2,dispatched_at:null}],card);
 assert.equal(report.known_cost_cny,'0.616');assert.equal(report.unique_requests,2);assert.equal(report.duplicate_rows,1);assert.equal(report.unknown_requests,1);assert.equal(report.cost_complete,false);
 assert.throws(()=>summarizeUsage([row,{...row,input_tokens:0}],card),/Conflicting/);
});
