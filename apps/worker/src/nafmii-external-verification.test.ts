import assert from 'node:assert/strict';
import {test} from 'node:test';
import {emptyNafmiiUpdate,emptyUpdateDetails,resolveNafmiiUpdate} from '@bondbuddy/contracts';
import {inputManifestHash} from '@bondbuddy/api/production-rule-pin';
import {loadCodexAdapterConfig} from './codex-adapter.js';
import {nafmiiExternalScope,nafmiiExternalReport,collectNafmiiExternalVerification} from './nafmii-external-verification.js';
import type {UnifiedInput} from './unified-input.js';
import type {StageContext} from './run-pipeline.js';
const fixture=()=>{
 const v={...emptyNafmiiUpdate(),project_stage:'filing' as const,update_mode:'full' as const};v.agencies.lead_underwriter='合成证券';v.agencies.bookrunner='合成证券';
 const details={...emptyUpdateDetails(),nafmii_update:v};
 return {manifest:{issuer_name:'合成发行人',market:'nafmii',offering:'mtn',update_details:details,materials:[],authoring:{version:'unified_v1',nafmii_update:resolveNafmiiUpdate('nafmii',details).plan!,source_prospectuses:[],requirements:[],knowledge:[],knowledge_status:'authoring_reference_not_compliance_approval'}},materials:[],requirements:['不应发送给公开搜索的客户财务材料123']} as UnifiedInput;
};
const events=[{observed_at:'2026-12-17T00:00:00Z',item:{type:'web_search',id:'actual-search-1',action:{type:'search',query:'合成发行人 工商登记'},results:[{url:'https://www.gsxt.gov.cn/example',text:'合成发行人工商登记原文',title:'官方合成测试'}]}}];
test('full update triggers issuer categories and deduplicated agency names; simple only triggers selected changes',()=>{
 const i=fixture(),scope=nafmiiExternalScope(i)!;assert.equal(scope.tasks.length,4);assert.equal(scope.tasks.filter(t=>t.category==='agencies').length,1);
 const v=i.manifest.update_details.nafmii_update!;if(v.version!=='nafmii-update-v2')throw Error('fixture');v.update_mode='chapter_eight';v.latest_baseline_confirmed=true;i.manifest.authoring.nafmii_update=resolveNafmiiUpdate('nafmii',i.manifest.update_details).plan!;
 assert.equal(nafmiiExternalScope(i)!.tasks.length,0);v.external_checks=['governance'];assert.deepEqual(nafmiiExternalScope(i)!.tasks.map(t=>t.category),['governance']);
});
test('fabricated model URLs and quotes cannot establish real search or verified sources',()=>{
 const scope=nafmiiExternalScope(fixture())!,task=scope.tasks.find(t=>t.category==='registry')!;
 const proposal={checks:[{task_id:task.id,sources:[{url:'https://www.gsxt.gov.cn/example',quote:'合成发行人工商登记原文'}],notes:'模型自称核实'}]};
 const absent=nafmiiExternalReport('a'.repeat(64),scope,proposal,[],null);assert.equal(absent.checks[0].search_performed,false);assert.equal(absent.checks[0].sources.length,0);
 const good=nafmiiExternalReport('a'.repeat(64),scope,proposal,events,'2026-12-17T00:00:01Z');assert.equal(good.checks[0].sources[0].tool_call_id,'actual-search-1');assert.equal(good.status,'needs_confirmation','other categories were not queried');
 const bad=nafmiiExternalReport('a'.repeat(64),scope,{checks:[{...proposal.checks[0],sources:[{url:'https://www.gsxt.gov.cn/example',quote:'合成发行人不存在任何诉讼'}]}]},events,null);assert.equal(bad.checks[0].sources.length,0);
});
test('generation performs one bounded metadata-only call, pins actual evidence and replays without another call',async()=>{
 const input=fixture(),scope=nafmiiExternalScope(input)!,task=scope.tasks.find(t=>t.category==='registry')!;
 let calls=0,writes=0;const ctx={run:{id:'run',owner_user_id:'owner',project_id:'project',input_hash:'a'.repeat(64)},lease:{},checkpoint:{},pool:{query:async()=>({rows:[{events,content_sha256:inputManifestHash(events)}]})}} as unknown as StageContext;
 const options={config:loadCodexAdapterConfig({BB_CODEX_PATH:'codex'}),checkpoint:async()=>{writes++;}} as Parameters<typeof collectNafmiiExternalVerification>[2];
 const result=await collectNafmiiExternalVerification(ctx,input,{...options,model:op=>({name:op.name,run:async c=>{
  calls++;const prompt=await op.buildPrompt(c);assert.ok(prompt.includes('合成发行人'));assert.equal(prompt.includes('客户财务材料123'),false);assert.equal(prompt.includes('2024-03-31'),false,'public search receives no private reporting date');assert.equal(typeof op.config==='function'?op.config().web_search:op.config.web_search,'live');
  const value={checks:[{task_id:task.id,sources:[{url:'https://www.gsxt.gov.cn/example',quote:'合成发行人工商登记原文'}],notes:''}]};assert.equal(op.validate(value),true);return {kind:'done',value};
 }})});
 assert.ok('report' in result&&result.report?.checks[0].search_performed);assert.equal(writes,1);
 const replay=await collectNafmiiExternalVerification(ctx,input,{...options,model:()=>{throw Error('must not rerun');}});assert.deepEqual(replay,result);assert.equal(calls,1);
});
test('unknown provider outcomes stop the generation chain without pretending external verification completed',async()=>{
 const ctx={run:{input_hash:'a'.repeat(64)},checkpoint:{}} as unknown as StageContext;
 const result=await collectNafmiiExternalVerification(ctx,fixture(),{config:loadCodexAdapterConfig({BB_CODEX_PATH:'codex'}),model:op=>({name:op.name,run:async()=>({kind:'pause',stage:'provider_reconcile',reason:'provider_result_pending'})})});
 assert.deepEqual(result,{outcome:{kind:'pause',stage:'provider_reconcile',reason:'provider_result_pending'}});assert.deepEqual(ctx.checkpoint,{});
});


test('accountant candidates use only exact audit-report firm names after generation starts; absence remains pending',()=>{
 const input=fixture();
 assert.ok(nafmiiExternalScope(input)!.pending.some(p=>p.includes('会计师事务所')));
 input.materials=[{pin:{role:'audit'},records:[{literal_quote:'合成会计师事务所（特殊普通合伙）',uncertainty:[]},{literal_quote:'关于此前的其他会计师事务所的说明',uncertainty:[]}]}] as unknown as UnifiedInput['materials'];
 const scope=nafmiiExternalScope(input)!;
 assert.ok(scope.tasks.some(t=>t.category==='agencies'&&t.subject==='合成会计师事务所（特殊普通合伙）'));
 assert.equal(scope.tasks.some(t=>t.subject.includes('此前')),false);
 assert.equal(scope.pending.some(p=>p.includes('会计师事务所')),false);
});

test('a registry search cannot establish governance or litigation coverage for the same issuer',()=>{
 const scope=nafmiiExternalScope(fixture())!;
 const duplicated=[...events,...events];
 const report=nafmiiExternalReport('a'.repeat(64),scope,null,duplicated,null);
 const registry=report.checks.find(c=>c.category==='registry')!;
 assert.equal(registry.search_performed,true);assert.equal(registry.queries.length,1);
 for(const category of ['governance','litigation','agencies']){const check=report.checks.find(c=>c.category===category)!;assert.equal(check.search_performed,false);assert.deepEqual(check.queries,[]);assert.deepEqual(check.sources,[]);}
 const governance=[{observed_at:'2026-12-17T00:00:00Z',item:{type:'web_search',id:'governance-only',action:{type:'search',query:'合成发行人 高级管理人员任免公告'}}}];
 const second=nafmiiExternalReport('a'.repeat(64),scope,null,governance,null);
 assert.equal(second.checks.find(c=>c.category==='governance')!.search_performed,true);
 assert.equal(second.checks.find(c=>c.category==='registry')!.search_performed,false);
 assert.equal(second.checks.find(c=>c.category==='litigation')!.search_performed,false);
});
