import assert from 'node:assert/strict';
import {execFileSync} from 'node:child_process';
import {delimiter,resolve,dirname} from 'node:path';
import {fileURLToPath} from 'node:url';
import test from 'node:test';
import type {SemanticFactExtractionRequest,SemanticFactExtractionResult} from './fact-candidate-producer.js';
import {createNativeFinancialFactExtractor,type NativeFinancialParseCompletion} from './native-financial-fact-extractor.js';
import {NATIVE_FINANCIAL_RULES} from './native-financial-rules.js';

type Fixture={request:SemanticFactExtractionRequest;completion:NativeFinancialParseCompletion;
  expected:{metric:string;period:{start:string;end:string};unit:string;value:string}[]};
const root=resolve(dirname(fileURLToPath(import.meta.url)),'../../..');
const fixtures=JSON.parse(execFileSync(process.env.BONDBUDDY_TEST_PYTHON??'python3',['-m','financial_checker.native_sources'],
  {cwd:root,env:{...process.env,PYTHONPATH:[resolve(root,'python'),resolve(root,'python/tests')].join(delimiter),PYTHONIOENCODING:'utf-8'},maxBuffer:4*1024*1024,encoding:'utf8'})) as Record<string,Fixture>;
const fresh=(name='identity')=>structuredClone(fixtures[name]!);
async function extract(fixture:Fixture){return createNativeFinancialFactExtractor(async()=>fixture.completion).extract(fixture.request);}
function normalized(result:SemanticFactExtractionResult){return result.facts.map(f=>({metric:f.identity.metric,period:f.identity.period,
  unit:f.identity.unit,value:f.value.kind==='known'?f.value.decimalOrText:null})).sort((a,b)=>a.metric.localeCompare(b.metric));}

test('PR0-generated real XLSX values survive entity amount period unit row column and coordinate transformations',async()=>{
  for(const name of Object.keys(fixtures)){
    const fixture=fresh(name);const result=await extract(fixture);
    assert.deepEqual(normalized(result),fixture.expected.sort((a,b)=>a.metric.localeCompare(b.metric)),name);
    assert.equal(result.needs_review.length,0,name);
    assert.ok(result.facts.every(f=>f.evidence_refs.every(id=>fixture.request.records.some(r=>r.record_id===id))));
    fixture.request={...fixture.request,records:[...fixture.request.records].reverse().map(r=>({...r,locator:{...r.locator,sheet:'任意重命名表页'}}))};
    assert.deepEqual(normalized(await extract(fixture)),normalized(result));
  }
});

test('missing units periods and values stay pending without using adjacent cells',async()=>{
  for(const kind of ['unit','period','value'] as const){
    const fixture=fresh();const revenue=fixture.expected.find(x=>x.metric==='operating_revenue')!;
    fixture.request={...fixture.request,records:fixture.request.records.filter(r=>kind==='unit'?!/金额单位/.test(r.literal_quote):
      kind==='period'?!/\d{4}年/.test(r.literal_quote):r.literal_quote!==revenue.value)};
    const result=await extract(fixture);assert.ok(result.needs_review.length);
    assert.equal(result.facts.some(f=>f.identity.metric==='operating_revenue'),false);
  }
});

test('duplicate metric identities retain conflicting evidence instead of selecting the first row',async()=>{
  const fixture=fresh();const label=fixture.request.records.find(r=>r.literal_quote==='营业收入')!;
  fixture.request={...fixture.request,records:[...fixture.request.records,{...label,record_id:'synthetic-duplicate'}]};
  const result=await extract(fixture);assert.equal(result.facts.some(f=>f.identity.metric==='operating_revenue'),false);
  assert.ok(result.needs_review.some(r=>r.reason_code==='FINANCIAL_METRIC_LABEL_DUPLICATE'&&r.evidence_refs.includes('synthetic-duplicate')));
  assert.equal(result.facts.length,2);
});

test('a period note without a declared header axis cannot select a column by proximity',async()=>{
  const fixture=fresh();fixture.request={...fixture.request,records:fixture.request.records.filter(r=>r.literal_quote!=='项目')};
  const result=await extract(fixture);assert.equal(result.facts.length,0);
  assert.ok(result.needs_review.some(r=>r.reason_code==='FINANCIAL_HEADER_ROLE_UNPROVEN'));
});

test('explicit pro forma report purpose cannot be certified as reported actual financial data',async()=>{
  const fixture=fresh();const anchor=fixture.request.records.find(r=>r.literal_quote==='项目')!;
  fixture.request={...fixture.request,records:[...fixture.request.records,{...anchor,record_id:'synthetic-report-role',literal_quote:'备考财务报表'}]};
  const result=await extract(fixture);assert.equal(result.facts.length,0);
  assert.ok(result.needs_review.some(r=>r.reason_code==='FINANCIAL_REPORT_ROLE_UNSUPPORTED'));
});

test('parent-only or hidden statements do not provide consolidated values',async()=>{
  for(const mode of ['parent','hidden']){
    const fixture=fresh();fixture.request={...fixture.request,records:fixture.request.records.map(r=>({...r,
      literal_quote:mode==='parent'&&r.literal_quote==='合并利润表'?'母公司利润表':r.literal_quote,
      formatting:{...r.formatting,...(mode==='hidden'?{sheet_state:'hidden'}:{})}}))};
    const result=await extract(fixture);assert.equal(result.facts.length,0);assert.ok(result.needs_review.length);
  }
});

test('formula uncertainty is never replaced with an available cached number',async()=>{
  const fixture=fresh();const value=fixture.expected.find(x=>x.metric==='operating_revenue')!.value;
  fixture.request={...fixture.request,records:fixture.request.records.map(r=>r.literal_quote===value?{...r,literal_quote:'=SUM(A1:A2)',
    uncertainty:['formula_cache_unverified'],formatting:{...r.formatting,cached_formula_result:value}}:r)};
  const result=await extract(fixture);assert.equal(result.facts.some(f=>f.identity.metric==='operating_revenue'),false);
  assert.ok(result.needs_review.some(r=>r.reason_code==='PARSER_EVIDENCE_NEEDS_CONFIRMATION'));
});

test('supported parser provenance is explicit and unsupported or empty snapshots fail closed',async()=>{
  for(const version of ['1.0.3','1.0.5','1.0.6','1.0.7','1.0.8']){
    const fixture=fresh();fixture.request={...fixture.request,parser_version:'bondbuddy-document-parser-'+version};
    assert.equal((await extract(fixture)).facts.length,fixture.expected.length);
  }
  const fixture=fresh();fixture.request={...fixture.request,parser_version:'unrecognized-parser'};
  assert.equal((await extract(fixture)).facts.length,0);
  fixture.request={...fixture.request,records:[]};await assert.rejects(extract(fixture),/NATIVE_FINANCIAL_NO_PARSE_EVIDENCE/);
});

test('review evidence remains bounded with deterministic fallback order',async()=>{
  const fixture=fresh();const record=fixture.request.records[0]!;
  fixture.request={...fixture.request,records:Array.from({length:80},(_,i)=>({...record,record_id:'synthetic-'+String(i).padStart(3,'0')})).reverse()};
  fixture.completion={status:'failed',warnings:[]};const result=await extract(fixture);
  const ids=result.needs_review[0]!.evidence_refs;assert.equal(ids.length,32);assert.deepEqual(ids,[...ids].sort());
});

test('each versioned native vocabulary rule has a generic basis and counterexample',()=>{
  for(const rule of [NATIVE_FINANCIAL_RULES.title,NATIVE_FINANCIAL_RULES.unit,NATIVE_FINANCIAL_RULES.header,NATIVE_FINANCIAL_RULES.non_actual,...NATIVE_FINANCIAL_RULES.metrics])assert.ok(rule.basis&&rule.counterexample);
});
