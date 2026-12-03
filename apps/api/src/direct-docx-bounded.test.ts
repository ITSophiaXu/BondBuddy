import assert from 'node:assert/strict';
import test from 'node:test';
import { directDocxJobKind,enableDirectDocx,directDocxWorkerAvailable } from './direct-docx-admission.js';
import { checkedRunKinds } from './queue.js';
import type { PoolClient } from 'pg';
import {emptyUpdateDetails,type BoundedDirectProject,type SourceProspectus,type UnifiedAuthoringInput,type UpdateDetails} from '@bondbuddy/contracts';

const pin={material_id:'base',material_version:1,sha256:'a'.repeat(64)};
const docx='application/vnd.openxmlformats-officedocument.wordprocessingml.document';
const xlsx='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet';
const materials=[{...pin,role:'historical',media_type:docx},{...pin,material_id:'book',role:'interimFinancial',media_type:xlsx}];
const project:BoundedDirectProject={market:'sse',offering:'private',update_details:emptyUpdateDetails()};
function authoringInput(relation:'same_issuer'|'parent',requirements:UnifiedAuthoringInput['requirements']=[],source:Partial<SourceProspectus>={}) {
  const authoring:UnifiedAuthoringInput={version:'unified_v1',format_policy:{version:'source-format-v1',mode:'preserve_docx',
    template:{kind:'material',...pin},selection:'explicit'},requirements,knowledge:[],knowledge_status:'authoring_reference_not_compliance_approval',
    source_prospectuses:[{...pin,relation,issuer_name:'合成发行人',market:'sse',offering:'private',reporting_periods:[],status:'user_asserted',...source}]};
  return authoring;
}
function lock(relation:'same_issuer'|'parent', enabled:boolean, files=materials,requirements:UnifiedAuthoringInput['requirements']=[],
  details:Partial<UpdateDetails>={},source:Partial<SourceProspectus>={}) {
  const authoring=authoringInput(relation,requirements,source);
  enableDirectDocx(authoring,{...project,enabled,materials:files,update_details:{...emptyUpdateDetails(),...details}});
  return authoring.direct_authoring_version;
}
test('only a supported same-issuer input gets the bounded execution version when locked',()=>{
  assert.equal(lock('same_issuer',true),'bounded-v1');
  assert.equal(lock('parent',true),undefined);
  assert.equal(lock('same_issuer',false),undefined);
  assert.equal(lock('same_issuer',true,[...materials,{...pin,material_id:'pdf',role:'audit',media_type:'application/pdf'}]),undefined);
  assert.equal(lock('same_issuer',true,materials,[{message_id:'custom',message_version:1,submission_id:'input',content_sha256:'e'.repeat(64)}]),undefined);
});

test('project assistant and handoff supplementary notes retain ordinary direct authoring',()=>{
  assert.equal(lock('same_issuer',true,materials,[],{supplementary_notes:'保留指定章节中的附注'}),undefined);
  assert.equal(lock('same_issuer',true,materials,[],{supplementary_notes:'  \n '}),'bounded-v1');
});

test('unsupported issuance terms and cross-market or cross-offering migrations stay with direct file authoring',()=>{
  const zero={value:'0',unit:'yuan' as const};
  const blankUse={purpose:null,amount:null,details:null,target:null};
  const populated:Partial<UpdateDetails>[]=[
    {issuance_amount:zero},{registration_amount:zero},{bond_terms:'合成条款'},{underwriting:'合成主承销商'},
    {other_agencies:'合成受托人'},{rating_enhancement:'合成增信'},{other_information:'合成附加事项'},
    ...[{...blankUse,purpose:'working_capital' as const},{...blankUse,amount:zero},{...blankUse,details:'合成用途'},{...blankUse,target:'合成标的'}]
      .map(use=>({funding_uses:[use]}))];
  for(const field of populated)assert.equal(lock('same_issuer',true,materials,[],field),undefined,JSON.stringify(field));
  assert.equal(lock('same_issuer',true,materials,[],{funding_uses:[blankUse],bond_terms:' \t'}),'bounded-v1');
  assert.equal(lock('same_issuer',true,materials,[],{},{market:'szse'}),undefined);
  assert.equal(lock('same_issuer',true,materials,[],{},{offering:'public'}),undefined);
  assert.equal(lock('same_issuer',true,materials,[],{},{market:null}),undefined);
});

test('execute accepts default browser input and rejects added requirements on a pinned bounded revision',()=>{
  const pinned=authoringInput('same_issuer');
  enableDirectDocx(pinned,{...project,enabled:true,materials});
  assert.equal(directDocxJobKind(pinned,project),'update_direct_bounded');
  assert.equal(directDocxJobKind(pinned,project,' \t '),'update_direct_bounded');
  const problem={status:422,code:'INPUT_REQUIRED',message:/保存补充要求.*输入版本/};
  assert.throws(()=>directDocxJobKind(pinned,project,'额外核对一项债券条款'),problem);
  assert.throws(()=>directDocxJobKind(pinned,{...project,update_details:{...project.update_details,supplementary_notes:'旧输入中已经有补充要求'}}),problem);
  assert.equal(directDocxJobKind(authoringInput('same_issuer'),project,'兼容旧任务'),'update_direct');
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
