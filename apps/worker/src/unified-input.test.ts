import assert from 'node:assert/strict';
import { test } from 'node:test';
import type { Pool } from 'pg';
import { emptyUpdateDetails, reportingWindow } from '@bondbuddy/contracts';
import { digest } from '@bondbuddy/api/data';
import { inputManifestHash } from '@bondbuddy/api/production-rule-pin';
import { unifiedInputGate, type UnifiedManifest } from './unified-input.js';
import type { RunRow, InputRevisionRow } from './run-pipeline.js';

test('optional absent and partial source context does not gate an uploaded-source-only run; ownership/hash checks remain', async () => {
  for (const role of ['historical','reference']) for (const partial of [false,true]) {
    const pin={material_id:'source',material_version:1,role,sha256:digest('synthetic source')};
    const m:UnifiedManifest={issuer_name:'合成目标',market:'sse',offering:'private',materials:[pin],
      update_details:{...emptyUpdateDetails(),authoring_mode:'unified_v1',target_reporting_periods:reportingWindow('sse','private','2025-06-30')},
      authoring:{version:'unified_v1',source_prospectuses:partial?[{...pin,issuer_name:null,relation:null,market:null,offering:null,reporting_periods:[],status:'user_asserted'}]:[],
        requirements:[],knowledge:[{path:'synthetic.md',markdown:'合成知识',sha256:digest('合成知识')}],knowledge_status:'authoring_reference_not_compliance_approval'}};
    const hash=inputManifestHash(m),input={manifest:m,input_hash:hash,draft_revision:1,material_versions:[pin],rule_pack_version:null,template_version:null} as InputRevisionRow;
    const run={input_hash:hash,owner_user_id:'owner',project_id:'project'} as RunRow;
    const pool={query:async(_sql:string,values:unknown[])=>{assert.deepEqual(values,['owner','project','source',1]);return {rows:[pin]};}} as unknown as Pool;
    assert.equal(await unifiedInputGate(pool,run,input),null);
    assert.deepEqual(await unifiedInputGate({query:async()=>({rows:[]})} as unknown as Pool,run,input),{kind:'fail',code:'INPUT_REVISION_CONFLICT'});
    assert.deepEqual(await unifiedInputGate(pool,run,{...input,input_hash:'0'.repeat(64)}),{kind:'fail',code:'INPUT_REVISION_CONFLICT'});
  }
});

test('direct DOCX v2 requires pinned knowledge while v1 snapshots remain readable',async()=>{
  const pin={material_id:'source',material_version:1,role:'historical',sha256:digest('synthetic source')};
  const template={kind:'material' as const,material_id:pin.material_id,material_version:pin.material_version,sha256:pin.sha256};
  const m:UnifiedManifest={issuer_name:'合成目标',market:'sse',offering:'private',materials:[pin],
    update_details:{...emptyUpdateDetails(),authoring_mode:'unified_v1',format_template:{material_id:pin.material_id,material_version:pin.material_version,sha256:pin.sha256},
      target_reporting_periods:reportingWindow('sse','private','2025-06-30')},
    authoring:{version:'unified_v1',source_prospectuses:[{...pin,issuer_name:null,relation:'same_issuer',market:'sse',offering:'private',reporting_periods:[],status:'user_asserted'}],
      requirements:[],knowledge:[{path:'synthetic.md',markdown:'合成私募知识',sha256:digest('合成私募知识')}],knowledge_status:'authoring_reference_not_compliance_approval',direct_rule_list_version:'direct-docx-rules-v2',
      format_policy:{version:'direct-docx-v1',mode:'preserve_docx',selection:'explicit',template}}};
  const hash=inputManifestHash(m),input={manifest:m,input_hash:hash,draft_revision:1,material_versions:[pin],rule_pack_version:null,template_version:null} as InputRevisionRow;
  const run={input_hash:hash,owner_user_id:'owner',project_id:'project'} as RunRow;
  const pool={query:async()=>({rows:[{...pin,media_type:'application/vnd.openxmlformats-officedocument.wordprocessingml.document'}]})} as unknown as Pool;
  assert.equal(await unifiedInputGate(pool,run,input),null);
  const automatic=structuredClone(m);
  automatic.update_details.format_template=null;
  automatic.authoring.format_policy={version:'direct-docx-v1',mode:'preserve_docx',selection:'automatic',template};
  const automaticHash=inputManifestHash(automatic);
  assert.equal(await unifiedInputGate(pool,{...run,input_hash:automaticHash},{...input,manifest:automatic,input_hash:automaticHash}),null);
  const missing=structuredClone(m);missing.authoring.knowledge=[];
  const missingHash=inputManifestHash(missing);
  assert.deepEqual(await unifiedInputGate(pool,{...run,input_hash:missingHash},{...input,manifest:missing,input_hash:missingHash}),{kind:'fail',code:'INPUT_REVISION_CONFLICT'});
  const legacy=structuredClone(m);legacy.authoring.knowledge=[];legacy.authoring.direct_rule_list_version='direct-docx-rules-v1';
  const legacyHash=inputManifestHash(legacy);
  assert.equal(await unifiedInputGate(pool,{...run,input_hash:legacyHash},{...input,manifest:legacy,input_hash:legacyHash}),null);
  const old=structuredClone(m);old.authoring.format_policy={version:'source-format-v1',mode:'preserve_docx',selection:'explicit',template};
  delete old.authoring.direct_rule_list_version;
  old.authoring.knowledge=[];
  const oldHash=inputManifestHash(old);
  assert.deepEqual(await unifiedInputGate(pool,{...run,input_hash:oldHash},{...input,manifest:old,input_hash:oldHash}),
    {kind:'pause',stage:'capability_not_ready',reason:'authoring_knowledge_required'});
});
