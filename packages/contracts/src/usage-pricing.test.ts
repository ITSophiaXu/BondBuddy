import test from 'node:test';
import assert from 'node:assert/strict';
import {priceUsage,usagePoints,usageCostCny,type UsageRateCard} from './usage-pricing.js';
const card:UsageRateCard={version:'synthetic-v1',provider:'synthetic',model_id:'synthetic-model',currency:'CNY',effective_from:'2026-01-01T00:00:00Z',effective_until:'2027-01-01T00:00:00Z',verified_source_ref:'synthetic:NOT-a-live-supplier-price',calendar:{version:'synthetic-calendar',from:'2026-12-01',until:'2027-01-01',workdays:['2026-12-11','2026-12-12']},peak_windows:[[540,720],[840,1080]],off_peak:{input:'1',cached_input:'0.02',output:'4'},peak:{input:'2',cached_input:'0.04',output:'8'}};
const usage={input_tokens:1000000,cached_input_tokens:800000,output_tokens:100000,reasoning_tokens:50000};
const calc=(at:string,u:any=usage,c=card)=>priceUsage(c,{provider:'synthetic',model_id:'synthetic-model',dispatched_at:at},u);
test('synthetic tariff calculates exclusive cache/output and task-only rounding',()=>{
 const off=calc('2026-12-11T12:00:00+08:00'),peak=calc('2026-12-11T11:59:59+08:00');
 assert.equal(off.status,'priced');assert.equal(peak.status,'priced');
 if(off.status!=='priced'||peak.status!=='priced')throw Error('fixture');
 assert.equal(usageCostCny(off.cost_units),'0.616');assert.equal(usageCostCny(peak.cost_units),'1.232');
 assert.equal(usagePoints(off.cost_units,'30000','8864'),185n);assert.equal(usagePoints(peak.cost_units,'30000','8864'),370n);
 assert.equal(usagePoints(peak.cost_units,'30000','200'),200n);
 assert.equal(usagePoints('1000000000000','10000','100'),1n);assert.equal(usagePoints('2000000000000','10000','100'),1n);
});
test('request dispatch selects Beijing boundaries and explicit holidays/makeup workdays',()=>{
 for(const [at,expected] of [['08:59:59','off_peak'],['09:00:00','peak'],['11:59:59','peak'],['12:00:00','off_peak'],['14:00:00','peak'],['18:00:00','off_peak']]){const result=calc('2026-12-11T'+at+'+08:00');assert.equal(result.status==='priced'&&result.slot,expected);}
 assert.equal(calc('2026-12-11T01:00:00Z').status==='priced',true);
 const weekend=calc('2026-12-12T10:00:00+08:00');assert.equal(weekend.status==='priced'&&weekend.slot,'peak');
 const holiday=calc('2026-12-14T10:00:00+08:00');assert.equal(holiday.status==='priced'&&holiday.slot,'off_peak');
});
test('missing or contradictory usage, unverified cards and uncovered dates never become free measured usage',()=>{
 for(const u of [null,{...usage,cached_input_tokens:null},{...usage,cached_input_tokens:1000001},{...usage,output_tokens:null},{...usage,reasoning_tokens:100001},{...usage,input_tokens:0.1}])assert.equal(calc('2026-12-11T10:00:00+08:00',u).status,'unknown');
 assert.equal(calc('2026-11-30T10:00:00+08:00').status,'unknown');
 assert.equal(calc('2026-12-11T10:00:00+08:00',usage,{...card,verified_source_ref:''}).status,'unknown');
 assert.equal(calc('2026-12-11T10:00:00').status,'unknown');
 assert.throws(()=>usagePoints('1','0','100'));assert.throws(()=>usagePoints('1','30000','-1'));
});
test('exact int64 tokens and frozen cards are independent of later supplier prices',()=>{
 const input={input_tokens:'9007199254740993',cached_input_tokens:'9007199254740993',output_tokens:'0'};
 const result=calc('2026-12-11T20:00:00+08:00',input);assert.equal(result.status,'priced');
 if(result.status==='priced')assert.equal(result.cost_units,(9007199254740993n*200000000n).toString());
 const changed={...card,version:'synthetic-v2',off_peak:{input:'2',cached_input:'0.04',output:'8'}};
 assert.notDeepEqual(calc('2026-12-11T20:00:00+08:00'),calc('2026-12-11T20:00:00+08:00',usage,changed));
 assert.equal(calc('2026-12-11T20:00:00+08:00').status,'priced');
});
