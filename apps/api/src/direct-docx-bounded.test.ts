import assert from 'node:assert/strict';
import test from 'node:test';
import { enableDirectDocx,directDocxWorkerAvailable } from './direct-docx-admission.js';
import { checkedRunKinds } from './queue.js';
import type { PoolClient } from 'pg';
import type { UnifiedAuthoringInput } from '@bondbuddy/contracts';

const pin={material_id:'base',material_version:1,sha256:'a'.repeat(64)};
const docx='application/vnd.openxmlformats-officedocument.wordprocessingml.document';
const xlsx='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet';
const materials=[{...pin,role:'historical',media_type:docx},{...pin,material_id:'book',role:'interimFinancial',media_type:xlsx}];
function lock(relation:'same_issuer'|'parent', enabled:boolean, files=materials,requirements:UnifiedAuthoringInput['requirements']=[]) {
  const authoring:UnifiedAuthoringInput={version:'unified_v1',format_policy:{version:'source-format-v1',mode:'preserve_docx',
    template:{kind:'material',...pin},selection:'explicit'},requirements,knowledge:[],knowledge_status:'authoring_reference_not_compliance_approval',
    source_prospectuses:[{...pin,relation,issuer_name:'合成发行人',market:'sse',offering:'private',reporting_periods:[],status:'user_asserted'}]};
  enableDirectDocx(authoring,{enabled,market:'sse',offering:'private',materials:files});
  return authoring.direct_authoring_version;
}
test('only a supported same-issuer input gets the bounded execution version when locked',()=>{
  assert.equal(lock('same_issuer',true),'bounded-v1');
  assert.equal(lock('parent',true),undefined);
  assert.equal(lock('same_issuer',false),undefined);
  assert.equal(lock('same_issuer',true,[...materials,{...pin,material_id:'pdf',role:'audit',media_type:'application/pdf'}]),undefined);
  assert.equal(lock('same_issuer',true,materials,[{message_id:'custom',message_version:1,submission_id:'input',content_sha256:'e'.repeat(64)}]),undefined);
});

test('bounded admission requires an independently advertised run kind',async()=>{
  assert.deepEqual(checkedRunKinds(['update_direct']),['update_direct']);
  assert.deepEqual(checkedRunKinds(['update_direct_bounded']),['update_direct_bounded']);
  let advertised=['update_direct'];
  const db={query:async(sql:string,params:unknown[])=>{
    assert.match(sql,/\$3\s*=\s*ANY\(run_kinds\)/);
    return {rowCount:advertised.includes(String(params[2]))?1:0};
  }} as unknown as PoolClient;
  const env={BB_DIRECT_DOCX_WORKER_GROUP:'direct'};
  assert.equal(await directDocxWorkerAvailable(db,env,'update_direct_bounded'),false);
  assert.equal(await directDocxWorkerAvailable(db,env,'update_direct'),true);
  advertised.push('update_direct_bounded');
  assert.equal(await directDocxWorkerAvailable(db,env,'update_direct_bounded'),true);
});
