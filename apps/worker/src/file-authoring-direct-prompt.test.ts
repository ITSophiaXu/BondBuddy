import assert from 'node:assert/strict';
import {mkdtemp,readFile,rm} from 'node:fs/promises';
import {tmpdir} from 'node:os';
import {join} from 'node:path';
import test from 'node:test';
import {digest} from '@bondbuddy/api/data';
import {emptyUpdateDetails} from '@bondbuddy/contracts';
import {loadCodexAdapterConfig} from './codex-adapter.js';
import {directDocxRuleList,DIRECT_DOCX_RULE_LIST_VERSION} from './direct-docx-rules.js';
import {makeWorkerDocxFixture} from './docx-test-fixture.js';
import {fileAuthoringStage} from './file-authoring-stage.js';
import type {StageContext} from './run-pipeline.js';
import type {UnifiedInput} from './unified-input.js';

test('only successful host preparation dispatches the prepared template',async()=>{
  const keys=['BB_DIRECT_HOST_PREP','BB_DIRECT_DOCX_V2_TOOLS','BB_DIRECT_PROMPT_V3'] as const;
  const previous=keys.map(key=>process.env[key]);
  const source=makeWorkerDocxFixture({externalLink:false,text:'合成发行人'});
  const broken=Buffer.from('synthetic invalid spreadsheet');
  const pin={material_id:'source',material_version:1,sha256:digest(source),role:'historical'};
  const sheet={material_id:'audit',material_version:1,sha256:digest(broken),role:'audit'};
  const ctx={run:{id:'probe',owner_user_id:'owner',project_id:'project',input_hash:'a'.repeat(64)},
    lease:{checkpoint:{}},checkpoint:{},signal:new AbortController().signal,values:new Map(),
    blobs:{getIfExistsBounded:async(key:string)=>key==='original'?source:broken}} as unknown as StageContext;
  const rule=directDocxRuleList('sse','private',DIRECT_DOCX_RULE_LIST_VERSION);
  assert.ok(rule);
  let savedPrompt:string|undefined;
  try{
    process.env.BB_DIRECT_DOCX_V2_TOOLS='1';
    for(const [enabled,badSheet,replay] of [[true,false,false],[false,false,false],[true,true,false],[true,false,true]] as const){
      process.env.BB_DIRECT_HOST_PREP=replay?'0':'1';
      process.env.BB_DIRECT_PROMPT_V3=enabled?'1':'0';
      const input:UnifiedInput={requirements:[],materials:[{pin,filename:'source.docx',
        mediaType:'application/vnd.openxmlformats-officedocument.wordprocessingml.document',objectKey:'original',records:[]}],
        manifest:{issuer_name:'合成发行人',market:'sse',offering:'private',materials:[pin],
          update_details:{...emptyUpdateDetails(),authoring_mode:'unified_v1'},
          authoring:{version:'unified_v1',requirements:[],source_prospectuses:[],knowledge:[],
            knowledge_status:'authoring_reference_not_compliance_approval',direct_rule_list_version:DIRECT_DOCX_RULE_LIST_VERSION,
            format_policy:{version:'direct-docx-v1',mode:'preserve_docx',selection:'automatic',
              template:{kind:'material',material_id:pin.material_id,material_version:1,sha256:pin.sha256}}}}};
      if(badSheet){
        input.materials.push({pin:sheet,filename:'broken.xlsx',mediaType:'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',objectKey:'sheet',records:[]});
        input.manifest.materials.push(sheet);
      }
      const prepared=enabled&&!badSheet&&!replay;
      const template=prepared?'direct-task-v3.md':'direct-task.md';
      const file=await readFile(new URL('../../../python/bondbuddy_file_authoring/'+template,import.meta.url),'utf8');
      const expected=prepared?file.replace(/\r\n/g,'\n'):file+'\n\n'+rule;
      let dispatched=0;
      const result=await fileAuthoringStage({load:async()=>input,config:loadCodexAdapterConfig({}),
        model:options=>({name:'model_generation',run:async context=>{
          const dir=await mkdtemp(join(tmpdir(),'bb-direct-prompt-test-'));
          try{
            const prompt=replay&&!options.name.endsWith('_host_unavailable')?savedPrompt!:await options.buildPrompt(context);
            await options.fileWorkspace!.prepare(dir,prompt);
            dispatched++;
            assert.equal(await readFile(join(dir,'task.md'),'utf8'),expected);
            assert.ok(prompt.includes('----- BEGIN TRUSTED task.md -----\n'+expected+'\n----- END TRUSTED task.md -----'));
            assert.ok(prompt.includes(rule.split('\n').slice(0,3).join('\n')));
            if(prepared){
              assert.doesNotMatch(prompt,/不得直接写作本期事实|未证实的结论不得写成肯定事实|不能保留旧主体的肯定性表述|保留有明确历史时点/);
              savedPrompt=prompt;
            }
            return {kind:'done',value:'synthetic'};
          }finally{await rm(dir,{recursive:true,force:true});}
        }})}).run(ctx);
      assert.equal(result.kind,'done');
      assert.equal(dispatched,1);
    }
  }finally{
    keys.forEach((key,i)=>{if(previous[i]===undefined)delete process.env[key];else process.env[key]=previous[i];});
  }
});
