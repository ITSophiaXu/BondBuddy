import assert from 'node:assert/strict';
import test from 'node:test';
import type {SourceMaterialPin,UnifiedAuthoringInput} from '@bondbuddy/contracts';
import {checkedRunKinds} from './queue.js';
import {directDocxEligible,enableDirectDocx} from './direct-docx-admission.js';

const sha='a'.repeat(64),pin={material_id:'source-1',material_version:1,sha256:sha};
const source={...pin,issuer_name:'任丘市建设投资集团有限公司',relation:'same_issuer',market:'sse',offering:'private',reporting_periods:[],status:'user_asserted'};
const authoring=():UnifiedAuthoringInput=>({version:'unified_v1',source_prospectuses:[source] as UnifiedAuthoringInput['source_prospectuses'],
  requirements:[],knowledge:[],knowledge_status:'authoring_reference_not_compliance_approval',
  format_policy:{version:'source-format-v1',mode:'preserve_docx',selection:'explicit',template:{kind:'material',...pin}}});
const candidate=(value=authoring())=>({kind:'update',market:'sse' as const,offering:'private' as const,
  issuerName:'任丘市建设投资集团有限公司',authoring:value,
  materials:[{...pin,role:'historical',media_type:'application/vnd.openxmlformats-officedocument.wordprocessingml.document'}] as (SourceMaterialPin&{media_type:string})[]});

test('direct edit follows the adopted DOCX relationship; similar business uses ordinary update',()=>{
  assert.equal(directDocxEligible(candidate()),true);
  const selectedInWeb=authoring();selectedInWeb.source_prospectuses=[{...source,issuer_name:null}] as UnifiedAuthoringInput['source_prospectuses'];
  assert.equal(directDocxEligible(candidate(selectedInWeb)),true);
  for(const relation of ['same_issuer','parent','subsidiary'] as const){
    const declared=authoring();declared.source_prospectuses=[{...source,relation}] as UnifiedAuthoringInput['source_prospectuses'];
    assert.equal(directDocxEligible(candidate(declared)),true,relation);
  }
  const similar=authoring();similar.source_prospectuses=[{...source,relation:'similar_business'}] as UnifiedAuthoringInput['source_prospectuses'];
  assert.equal(directDocxEligible(candidate(similar)),false);
  assert.equal(directDocxEligible({...candidate(),market:'nafmii'}),false);
  assert.equal(directDocxEligible({...candidate(),materials:[{...candidate().materials[0],media_type:'application/pdf'}]}),false);
  const automatic=authoring();automatic.format_policy={version:'source-format-v1',mode:'preserve_docx',selection:'automatic',template:{kind:'material',...pin}};
  assert.equal(directDocxEligible(candidate(automatic)),true);
  enableDirectDocx(automatic);
  assert.equal(automatic.format_policy?.version,'direct-docx-v1');
  assert.match(JSON.stringify(automatic.format_policy),/"selection":"automatic"/);
});

test('eligible input creates a new immutable policy value',()=>{
  const input=authoring();input.knowledge=[{path:'knowledge/exchange-bonds/drafts/sse-private/README.md',markdown:'合成私募知识',sha256:sha}];
  enableDirectDocx(input);
  assert.equal(input.format_policy?.version,'direct-docx-v1');
  assert.equal(input.direct_rule_list_version,'direct-docx-rules-v2');
  assert.equal(input.knowledge.length,1);
  assert.equal(directDocxEligible(candidate(input)),false);
});

test('old claim capability excludes the new queue',()=>{
  assert.deepEqual(checkedRunKinds(),['update','review','generation','qa']);
  assert.deepEqual(checkedRunKinds(['update_direct']),['update_direct']);
});
