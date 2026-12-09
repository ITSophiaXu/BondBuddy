import test from 'node:test';
import assert from 'node:assert/strict';
import {mkdtemp,readFile,writeFile,mkdir,rm} from 'node:fs/promises';
import {tmpdir} from 'node:os';
import {join} from 'node:path';
import {emptyUpdateDetails} from '@bondbuddy/contracts';
import {digest,type PrivateBlobs} from '@bondbuddy/api/data';
import {fileAuthoringStage} from './file-authoring-stage.js';
import {makeWorkerDocxFixture} from './docx-test-fixture.js';
import type {UnifiedInput} from './unified-input.js';
import type {StageContext} from './run-pipeline.js';

test('new scope reaches actual locked input and host-collected provenance, without a model call',
 {skip:!process.env.BONDBUDDY_TEST_PYTHON&&!process.env.BONDBUDDY_WORD_PYTHON},async()=>{
 const cwd=await mkdtemp(join(tmpdir(),'scope-worker-test-'));
 try{
  const baseline=makeWorkerDocxFixture({externalLink:false,text:'合成发行人2024年资产100万元。'});
  const audit=makeWorkerDocxFixture({externalLink:false,text:'合成发行人2025年资产120万元。'});
  const mime='application/vnd.openxmlformats-officedocument.wordprocessingml.document';
  const basePin={material_id:'base',material_version:1,sha256:digest(baseline),role:'historical'};
  const auditPin={material_id:'audit',material_version:1,sha256:digest(audit),role:'audit'};
  const source={...basePin,issuer_name:'合成发行人',market:'sse' as const,offering:'private' as const,relation:'same_issuer' as const,status:'user_asserted' as const,reporting_periods:[]};
  const input:UnifiedInput={
   materials:[{pin:basePin,filename:'base.docx',mediaType:mime,objectKey:'base',records:[]},
    {pin:auditPin,filename:'audit.docx',mediaType:mime,objectKey:'audit',records:[]}],requirements:[],
   manifest:{issuer_name:'合成发行人',market:'sse',offering:'private',update_details:{...emptyUpdateDetails(),authoring_mode:'unified_v1'},
    materials:[basePin,auditPin],authoring:{version:'unified_v1',requirements:[],source_prospectuses:[source],
     knowledge:[{path:'synthetic.md',markdown:'知识不提供事实权限',sha256:digest('知识不提供事实权限')}],knowledge_status:'authoring_reference_not_compliance_approval',
     direct_rule_list_version:'direct-docx-rules-v3',format_policy:{version:'direct-docx-v1',mode:'preserve_docx',selection:'automatic',template:{kind:'material',...basePin}}}}
  };
  const objects=new Map<string,Buffer>([['base',baseline],['audit',audit]]);
  const blobs={getIfExistsBounded:async(k:string)=>objects.get(k)??null,put:async(k:string,b:Buffer)=>{objects.set(k,b);}} as unknown as PrivateBlobs;
  const ctx={run:{id:'run',task_kind:'update',owner_user_id:'owner',project_id:'project',input_hash:'a'.repeat(64)},
    lease:{checkpoint:{}},checkpoint:{},signal:new AbortController().signal,values:new Map(),blobs} as unknown as StageContext;
  let inspected=false;
  const result=await fileAuthoringStage({load:async()=>input,config:{work_root:cwd} as never,model:options=>({
   name:options.name,run:async(context)=>{
    const prompt=await options.buildPrompt(context);
    assert.ok(!prompt.includes('再自主使用本次原始材料和知识文件完成整份募集书'));
    await options.fileWorkspace!.prepare(cwd);
    const locked=JSON.parse((await readFile(join(cwd,'input.json'))).toString('utf8'));
    assert.equal(locked.scope_version,'direct-update-scope-v1');
    assert.deepEqual(locked.materials.map((m:{role:string})=>m.role),['historical','audit']);
    assert.equal(locked.scope_form_labels.funding_purposes.working_capital,'补充流动资金');
    assert.equal(locked.instruction_provenance.model_prompt_sha256,null);
    assert.match(locked.scope_policy_sha256,/^[a-f0-9]{64}$/);
    await mkdir(join(cwd,'output'),{recursive:true});
    await writeFile(join(cwd,'output','tracked.docx'),baseline);
    await writeFile(join(cwd,'output','scope-ledger.json'),JSON.stringify({version:'direct-batch-v2',operations:[]}));
    await writeFile(join(cwd,'output','delivery.md'),'## 一轮自查\n合成测试，未调用模型。\n## 待人工确认\n');
    const value=await options.fileWorkspace!.collect(cwd,{call_id:'synthetic-call'} as never) as {version:string;files:Record<string,{key:string}>};
    assert.equal(value.version,'codex-file-word-v1');
    const refs=value.files as Record<string,{key:string}>;
    const report=JSON.parse(objects.get(refs['delivery.json'].key)!.toString());
    assert.equal(report.rule_list_version,'direct-docx-rules-v3');
    assert.equal(report.prompt_version,'direct-task-scope-v1');
    assert.equal(report.model_prompt_sha256,digest(Buffer.from(prompt)));
    assert.match(report.rule_list_text_sha256,/^[a-f0-9]{64}$/);
    assert.match(report.scope_records_sha256,/^[a-f0-9]{64}$/);
    assert.ok(refs['scope-ledger.json']);assert.ok(refs['scope-records.jsonl']);
    inspected=true;return {kind:'done',value};
   }
  })}).run(ctx);
  assert.equal(result.kind,'done',JSON.stringify(result));assert.ok(inspected);
 }finally{await rm(cwd,{recursive:true,force:true});}
});