import assert from 'node:assert/strict';
import test from 'node:test';
import {mkdtemp,mkdir,readFile,writeFile,rm} from 'node:fs/promises';
import {join} from 'node:path';
import {tmpdir} from 'node:os';
import {digest} from '@bondbuddy/api/data';
import {Value} from '@sinclair/typebox/value';
import {DirectDocxChecksSchema} from '@bondbuddy/contracts';
import {fileAuthoringDeliveryStage,type FileAuthoringResult} from './file-authoring-stage.js';
import {freezeFinancialPlanForRecovery} from './direct-financial-workspace.js';
import {DIRECT_DOCX_RULE_LIST_VERSION} from './direct-docx-rules.js';
import type {StageContext} from './run-pipeline.js';

function fixture(){
  const hash='a'.repeat(64),base=Buffer.from('synthetic baseline'),tracked=Buffer.from('synthetic model tracked');
  const prefix='owners/owner/projects/project/runs/run/file-authoring/';
  const objects=new Map<string,Buffer>();
  const file=(name:string,bytes:Buffer)=>{const key=prefix+digest(bytes)+'/'+name;objects.set(key,bytes);return {key,sha256:digest(bytes),byte_size:bytes.length};};
  const plan=Buffer.from(JSON.stringify({version:'financial-occurrences-v2',input_hash:hash,baseline_sha256:digest(base),positions:[]}));
  const value:FileAuthoringResult={version:'codex-file-word-v1',input_hash:hash,
    files:{'baseline.docx':file('baseline.docx',base),'tracked.docx':file('tracked.docx',tracked),
      'input.json':file('input.json',Buffer.from(JSON.stringify({input_hash:hash,baseline_sha256:digest(base),revision_author:'BondBuddy-test'}))),
      'financial-plan.json':file('financial-plan.json',plan)},
    summary:{format_execution:'direct-docx-v1',rule_list_version:DIRECT_DOCX_RULE_LIST_VERSION}};
  const ctx={run:{id:'run',owner_user_id:'owner',project_id:'project',input_hash:hash},
    values:new Map([['model_generation',value]]),checkpoint:{},lease:{checkpoint:{}},signal:new AbortController().signal,
    blobs:{getIfExistsBounded:async(key:string)=>objects.get(key)??null,put:async(key:string,bytes:Buffer)=>{objects.set(key,bytes);}}} as unknown as StageContext;
  return {ctx,value,objects,file,plan,tracked};
}

test('original source integrity failures stop before rendering',async()=>{
  const f=fixture();let rendered=false;
  const outcome=await fileAuthoringDeliveryStage({
    loadFinancialSources:async()=>{throw Error('INPUT_REVISION_CONFLICT');},
    renderDirect:async()=>{rendered=true;throw Error('must not render');}
  }).run(f.ctx);
  assert.equal(outcome.kind,'fail');assert.equal(rendered,false);
});

test('new financial coverage preserves delivery on unresolved findings without another render or financial model round',async()=>{
  const f=fixture();let renders=0,legacyChecks=0;
  const repaired=Buffer.from('synthetic corrected tracked'),clean=Buffer.from('synthetic accepted corrected');
  const coverage={total:4,covered:2,correct:1,missing:1,wrong:0,uncovered:1,unresolved:1};
  const outcome=await fileAuthoringDeliveryStage({
    loadFinancialSources:async()=>({issuer_name:'synthetic',materials:[]}),
    auditTables:async()=>({version:'direct-table-audit-v1',source_tables:0,retained_source_tables:0,
      deleted_source_tables:[],inserted_tables:0,accepted_tables:0,ledger_version:null,reviewed_deletions:0,issues:[]}),
    renderDirect:async input=>{renders++;assert.deepEqual(input.financialPlan,f.plan);return {tracked:repaired,clean,
      pages:{version:'direct-docx-page-v1',status:'passed',baseline_pages:10,result_pages:10,ratio:1,minimum_ratio:0.7,libreoffice_version:'synthetic'},
      financialCheck:{version:'direct-financial-v1',status:'mismatch',compared:2,coverage,issues:[],unchecked:['uncovered']},
      financialAudit:Buffer.from('{"synthetic":true}')};},
    financialCheck:async()=>{legacyChecks++;throw Error('No legacy source reparse expected');}
  }).run(f.ctx);
  assert.equal(outcome.kind,'deliver');if(outcome.kind!=='deliver')throw Error('expected delivery');
  assert.equal(renders,1);assert.equal(legacyChecks,0);
  assert.deepEqual(outcome.bytes,repaired);assert.deepEqual(outcome.cleanBytes,clean);
  assert.equal(outcome.wordSummary!.content_review,'not_performed');
  assert.equal((outcome.wordSummary!.pending_review as unknown[]).length,1);
  assert.match((outcome.wordSummary!.authoring_summary as string[])[0],/固定 4 个位置/);
  const publicChecks=outcome.wordSummary!.direct_checks as {page_check:unknown;financial_check:unknown};
  assert.equal(Value.Check(DirectDocxChecksSchema,{page_check:publicChecks.page_check,financial_check:publicChecks.financial_check}),true);
  assert.equal((outcome.wordSummary!.pending_review as {record_id:string}[])[0].record_id,'financial-coverage');
  const checks=outcome.wordSummary!.direct_checks as {tracked:{key:string};financial_audit:{key:string}};
  assert.deepEqual(f.objects.get(checks.tracked.key),repaired);
  const audit=JSON.parse(f.objects.get(checks.financial_audit.key)!.toString());
  assert.equal(audit.synthetic,true);
  assert.deepEqual(audit.delivered_sha256,{tracked:digest(repaired),clean:digest(clean)});
  assert.equal(outcome.wordSummary!.financial_delivery_state,'work_draft');
  assert.deepEqual(f.ctx.checkpoint,{});
});

test('foreign or input-conflicting financial plans are rejected before render',async()=>{
  for(const mode of ['foreign','hash'] as const){
    const f=fixture();let renders=0;
    if(mode==='foreign')f.value.files['financial-plan.json']!.key='owners/other/plan';
    else f.value.files['financial-plan.json']=f.file('financial-plan.json',Buffer.from(JSON.stringify({
      version:'financial-occurrences-v1',input_hash:'other',baseline_sha256:'bad'})));
    const outcome=await fileAuthoringDeliveryStage({renderDirect:async()=>{renders++;throw Error('not called');}}).run(f.ctx);
    assert.equal(outcome.kind,'fail');assert.equal(renders,0);
  }
});

test('a model-modified scratch plan cannot change the trusted recovery denominator',async()=>{
  const root=await mkdtemp(join(tmpdir(),'bb-financial-freeze-'));
  try{
    await mkdir(join(root,'scratch'));
    const trusted=Buffer.from('{"positions":[1,2,3],"total":3}');
    await writeFile(join(root,'scratch','.host-financial-occurrences.json'),'{"positions":[],"total":0}');
    await freezeFinancialPlanForRecovery(root,trusted);
    assert.deepEqual(await readFile(join(root,'scratch','.host-financial-occurrences.json')),trusted);
  }finally{await rm(root,{recursive:true,force:true});}
});


test('single-revision financial corrections and table findings survive together in the delivered artifact',async()=>{
  const f=fixture();f.value.summary.delivery_policy='generated_revision_v1';
  const repaired=Buffer.from('synthetic single corrected tracked');let renderCalls=0,tableCalls=0;
  const outcome=await fileAuthoringDeliveryStage({
    loadFinancialSources:async()=>({issuer_name:'synthetic',materials:[]}),
    renderDirect:async()=>{throw Error('Pair renderer must not run');},
    renderDirectRevision:async input=>{
      renderCalls++;assert.deepEqual(input.financialPlan,f.plan);
      return {tracked:repaired,pages:{version:'direct-docx-page-v1',status:'passed',baseline_pages:10,result_pages:10,
        ratio:1,minimum_ratio:0.7,libreoffice_version:'synthetic'},
        financialCheck:{version:'direct-financial-v1',status:'not_checked',compared:1,
          coverage:{total:2,covered:1,correct:1,missing:0,wrong:0,uncovered:1,unresolved:0},issues:[],unchecked:['uncovered']},
        financialAudit:Buffer.from('{"synthetic":true}')};
    },
    auditTables:async input=>{
      tableCalls++;assert.deepEqual(input.tracked,repaired);
      return {version:'direct-table-audit-v1',source_tables:0,retained_source_tables:0,deleted_source_tables:[],
        inserted_tables:0,accepted_tables:0,ledger_version:null,reviewed_deletions:0,
        issues:[{source_table_id:'unknown',reason:'audit_unavailable'}]};
    },
    financialCheck:async()=>{throw Error('Legacy checker must not run');}
  }).run(f.ctx);
  assert.equal(outcome.kind,'deliver');if(outcome.kind!=='deliver')throw Error('expected delivery');
  assert.equal(outcome.deliveryPolicy,'generated_revision_v1');assert.equal(outcome.cleanBytes,undefined);
  assert.deepEqual(outcome.bytes,repaired);assert.equal(renderCalls,1);assert.equal(tableCalls,1);
  assert.equal(outcome.wordSummary!.pending,2);
  const checks=outcome.wordSummary!.direct_checks as {tracked:{key:string};table_coverage:{issues:unknown[]};financial_audit:{key:string}};
  assert.deepEqual(f.objects.get(checks.tracked.key),repaired);
  assert.equal(checks.table_coverage.issues.length,1);assert.ok(f.objects.has(checks.financial_audit.key));
});


test('mismatch without a frozen plan remains downloadable and lists every missing and wrong position',async()=>{
  const f=fixture();delete f.value.files['financial-plan.json'];
  const issues=[{code:'FINANCIAL_MISSING',position_id:'position-a',metric:'资产总计',period:'synthetic-a'},
    {code:'FINANCIAL_WRONG',position_id:'position-b',metric:'负债合计',period:'synthetic-b'}];
  const outcome=await fileAuthoringDeliveryStage({
    loadFinancialSources:async()=>({issuer_name:'synthetic',materials:[]}),
    renderDirect:async()=>({clean:Buffer.from('synthetic clean'),pages:{version:'direct-docx-page-v1',status:'passed',
      baseline_pages:3,result_pages:3,ratio:1,minimum_ratio:0.7,libreoffice_version:'synthetic'}}),
    financialCheck:async()=>({version:'direct-financial-v1',status:'mismatch',compared:2,issues,unchecked:[]}),
    auditTables:async()=>({version:'direct-table-audit-v1',source_tables:0,retained_source_tables:0,deleted_source_tables:[],
      inserted_tables:0,accepted_tables:0,ledger_version:null,reviewed_deletions:0,issues:[]})
  }).run(f.ctx);
  assert.equal(outcome.kind,'deliver');if(outcome.kind!=='deliver')throw Error('expected work draft');
  assert.equal(outcome.wordSummary!.financial_delivery_state,'work_draft');
  const pending=outcome.wordSummary!.pending_review as {message:string}[];
  assert.equal(pending.length,2);assert.match(pending[0]!.message,/position-a.*资产总计.*synthetic-a/);
  assert.match(pending[1]!.message,/position-b.*负债合计.*synthetic-b/);
});

test('stale financial audit hashes cannot accompany a passed financial status',async()=>{
  const f=fixture();
  const outcome=await fileAuthoringDeliveryStage({
    loadFinancialSources:async()=>({issuer_name:'synthetic',materials:[]}),
    renderDirect:async()=>({tracked:f.tracked,clean:Buffer.from('synthetic clean'),pages:{version:'direct-docx-page-v1',status:'passed',
      baseline_pages:3,result_pages:3,ratio:1,minimum_ratio:0.7,libreoffice_version:'synthetic'},
      financialCheck:{version:'direct-financial-v1',status:'passed',compared:1,issues:[],unchecked:[]},
      financialAudit:Buffer.from(JSON.stringify({delivered_sha256:{tracked:'f'.repeat(64)}}))}),
    auditTables:async()=>({version:'direct-table-audit-v1',source_tables:0,retained_source_tables:0,deleted_source_tables:[],
      inserted_tables:0,accepted_tables:0,ledger_version:null,reviewed_deletions:0,issues:[]})
  }).run(f.ctx);
  assert.equal(outcome.kind,'deliver');if(outcome.kind!=='deliver')throw Error('expected work draft');
  const check=(outcome.wordSummary!.direct_checks as {financial_check:{status:string;unchecked:string[]}}).financial_check;
  assert.equal(check.status,'not_checked');assert.ok(check.unchecked.includes('financial_audit_hash_mismatch'));
  assert.equal(outcome.wordSummary!.financial_delivery_state,'work_draft');
});
