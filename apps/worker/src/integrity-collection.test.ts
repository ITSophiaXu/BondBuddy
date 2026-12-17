import test from 'node:test';
import assert from 'node:assert/strict';
import {Value} from '@sinclair/typebox/value';
import {INTEGRITY_SELECTABLE_SITES,INTEGRITY_SITES,IntegrityRecordSchema,isManualOnlyIntegritySite,type IntegritySubject} from '@bondbuddy/contracts';
import {collectIntegritySite,officialIntegrityRecord} from './integrity-browser-stage.js';
import type {StageContext} from './run-pipeline.js';
const site=INTEGRITY_SITES.find(s=>s.id==='emergency')!;
const subject={name:'合成企业',kind:'company' as const,province:'河南',city:''};
const fullSubject:IntegritySubject={id:'subject-1',name:'合成企业',kind:'company',identifier:'',role:'发行人',province:'河南',city:'郑州市'};
test('site-local browser failure becomes an incomplete record; cancellation still stops collection',async()=>{
 const r=await collectIntegritySite(async()=>{throw Error('INTEGRITY_NATIVE_PANEL_UNAVAILABLE');},site,subject,new AbortController().signal);
 assert.equal(r.outcome,'failed');assert.equal(r.search_performed,false);assert.deepEqual(r.captures,[]);assert.equal(r.diagnostic?.detail,'INTEGRITY_NATIVE_PANEL_UNAVAILABLE');
 const privateError=await collectIntegritySite(async()=>{throw Error('browser failed: secret/path?token=private');},site,subject,new AbortController().signal);
 assert.equal(privateError.diagnostic?.detail,'INTEGRITY_BROWSER_RUNTIME_FAILED');assert.doesNotMatch(JSON.stringify(privateError),/secret|token|private/);
 const c=new AbortController();c.abort();await assert.rejects(collectIntegritySite(async()=>{throw Error('closed');},site,subject,c.signal),{name:'AbortError'});
});

test('manual-assisted customer sites settle immediately as needs_manual without invoking headless Chromium',async()=>{
 const manualIds=['baidu-negative','shcpe','industry-credit','execution','judgments'];
 let collectorCalls=0;
 const neverCollector=async()=>{collectorCalls++;throw Error('HEADLESS_COLLECTOR_MUST_NOT_RUN');};
 const unusedCtx={signal:new AbortController().signal,pool:{query:async()=>{throw Error('DB_MUST_NOT_BE_QUERIED');}},blobs:{put:async()=>{throw Error('BLOB_MUST_NOT_BE_WRITTEN');}}} as unknown as StageContext;
 for(const id of manualIds){
  const target=INTEGRITY_SELECTABLE_SITES.find(s=>s.id===id);
  assert.ok(target,`expected ${id} in INTEGRITY_SELECTABLE_SITES`);
  assert.equal(isManualOnlyIntegritySite(target),true);
  const started=Date.now();
  const result=await officialIntegrityRecord(unusedCtx,target,fullSubject,{collector:neverCollector});
  assert.ok(Date.now()-started<1000);
  assert.ok(!('kind' in result));
  assert.equal(Value.Check(IntegrityRecordSchema,result),true);
  assert.equal(result.site_id,id);
  assert.equal(result.status,'needs_manual');
  assert.equal(result.search_performed,false);
  assert.match(result.reason,/本机浏览器/);
  assert.equal(result.query,id==='baidu-negative'?`${fullSubject.name} 负面`:fullSubject.name);
 }
 // Company-only manual-assisted site still returns not_applicable for natural persons.
 const industry=INTEGRITY_SELECTABLE_SITES.find(s=>s.id==='industry-credit')!;
 const personResult=await officialIntegrityRecord(unusedCtx,industry,{...fullSubject,kind:'person'},{collector:neverCollector});
 assert.ok(!('kind' in personResult));
 assert.equal(personResult.status,'not_applicable');
 assert.equal(collectorCalls,0);
});
