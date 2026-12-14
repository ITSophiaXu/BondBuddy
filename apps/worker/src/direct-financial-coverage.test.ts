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
  const plan=Buffer.from(JSON.stringify({version:'financial-occurrences-v1',input_hash:hash,baseline_sha256:digest(base),positions:[]}));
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

test('read-only financial delivery preserves exact model bytes and coverage without another model round',async()=>{
  const f=fixture();f.value.summary.delivery_policy='generated_revision_v1';let renders=0;
  const outcome=await fileAuthoringDeliveryStage({financialWriteback:false,
    renderDirectRevision:async input=>{
      renders++;assert.equal(input.financialWriteback,false);assert.deepEqual(input.financialPlan,f.plan);
      return {tracked:f.tracked,pages:{version:'direct-docx-page-v1',status:'passed',baseline_pages:10,result_pages:10,ratio:1,minimum_ratio:0.7,libreoffice_version:'synthetic'},
        financialCheck:{version:'direct-financial-v1',status:'mismatch',compared:1,corrected:0,
          coverage:{total:1,covered:1,correct:0,wrong:1,missing:0,uncovered:0,unresolved:0},issues:[],unchecked:[]},
        financialAudit:Buffer.from('{"writeback_enabled":false}')};
    },auditTables:async()=>({version:'direct-table-audit-v1',source_tables:0,retained_source_tables:0,deleted_source_tables:[],inserted_tables:0,accepted_tables:0,ledger_version:null,reviewed_deletions:0,issues:[]})
  }).run(f.ctx);
  assert.equal(outcome.kind,'deliver');if(outcome.kind!=='deliver')throw Error('expected delivery');
  assert.deepEqual(outcome.bytes,f.tracked);assert.equal(renders,1);assert.equal(outcome.wordSummary!.pending,1);
});

test('read-only financial delivery rejects a renderer that changes model bytes',async()=>{
  const f=fixture();f.value.summary.delivery_policy='generated_revision_v1';
  const outcome=await fileAuthoringDeliveryStage({financialWriteback:false,
    renderDirectRevision:async()=>({tracked:Buffer.from('unexpected mutation'),pages:{version:'direct-docx-page-v1',status:'passed',baseline_pages:10,result_pages:10,ratio:1,minimum_ratio:0.7,libreoffice_version:'synthetic'}})
  }).run(f.ctx);
  assert.equal(outcome.kind,'fail');if(outcome.kind!=='fail')throw Error('expected fail');
  assert.equal(outcome.code,'WORD_QUALITY_REJECTED');
});

test('new financial coverage preserves delivery on unresolved findings without another render or financial model round',async()=>{
  const f=fixture();let renders=0,legacyChecks=0;
  const repaired=Buffer.from('synthetic corrected tracked'),clean=Buffer.from('synthetic accepted corrected');
  const coverage={total:4,covered:2,correct:1,missing:1,wrong:0,uncovered:1,unresolved:1};
  const outcome=await fileAuthoringDeliveryStage({
    auditTables:async()=>({version:'direct-table-audit-v1',source_tables:0,retained_source_tables:0,
      deleted_source_tables:[],inserted_tables:0,accepted_tables:0,ledger_version:null,reviewed_deletions:0,issues:[]}),
    renderDirect:async input=>{renders++;assert.deepEqual(input.financialPlan,f.plan);return {tracked:repaired,clean,
      pages:{version:'direct-docx-page-v1',status:'passed',baseline_pages:10,result_pages:10,ratio:1,minimum_ratio:0.7,libreoffice_version:'synthetic'},
      financialCheck:{version:'direct-financial-v1',status:'mismatch',compared:2,coverage,corrected:1,restored:2,rolled_back:1,issues:[],unchecked:['uncovered']},
      financialAudit:Buffer.from('{"synthetic":true}')};},
    financialCheck:async()=>{legacyChecks++;throw Error('No legacy source reparse expected');}
  }).run(f.ctx);
  assert.equal(outcome.kind,'deliver');if(outcome.kind!=='deliver')throw Error('expected delivery');
  assert.equal(renders,1);assert.equal(legacyChecks,0);
  assert.deepEqual(outcome.bytes,repaired);assert.deepEqual(outcome.cleanBytes,clean);
  assert.equal(outcome.wordSummary!.content_review,'not_performed');
  assert.equal((outcome.wordSummary!.pending_review as unknown[]).length,1);
  assert.match((outcome.wordSummary!.authoring_summary as string[])[0],/固定 4 个位置/);
  assert.match((outcome.wordSummary!.authoring_summary as string[])[0],/原稿恢复 2 项，补改回滚 1 处/);
  assert.doesNotMatch((outcome.wordSummary!.authoring_summary as string[])[0],/需人工/);
  const publicChecks=outcome.wordSummary!.direct_checks as {page_check:unknown;financial_check:unknown};
  assert.equal(Value.Check(DirectDocxChecksSchema,{page_check:publicChecks.page_check,financial_check:publicChecks.financial_check}),true);
  assert.equal((outcome.wordSummary!.pending_review as {record_id:string}[])[0].record_id,'financial-coverage');
  const checks=outcome.wordSummary!.direct_checks as {tracked:{key:string};financial_audit:{key:string}};
  assert.deepEqual(f.objects.get(checks.tracked.key),repaired);
  assert.equal(f.objects.get(checks.financial_audit.key)!.toString(),'{"synthetic":true}');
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
