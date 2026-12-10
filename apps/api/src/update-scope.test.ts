import assert from 'node:assert/strict';
import test from 'node:test';
import type {SourceProspectus} from '@bondbuddy/contracts';
import {assertAuthoringUpdateScope} from './unified-authoring.js';
import {Problem} from './data.js';

test('server admission rejects unsupported or unconfirmed new updates, and permits same type across exchanges',()=>{
  const target={issuer_name:'合成发行人',market:'sse' as const,offering:'private' as const};
  const material={material_id:'source',material_version:1,sha256:'a'.repeat(64),role:'historical'};
  const source:SourceProspectus={...material,issuer_name:null,relation:'same_issuer',market:'szse',offering:'private',reporting_periods:[],status:'user_asserted',
    update_confirmation:{same_offering:true,target_issuer_name:target.issuer_name,target_market:target.market,target_offering:target.offering}};
  assert.doesNotThrow(()=>assertAuthoringUpdateScope([material],[source],target));
  for(const edit of [{relation:'parent' as const},{relation:'different_issuer' as const},{offering:'public' as const},{update_confirmation:undefined}])
    assert.throws(()=>assertAuthoringUpdateScope([material],[{...source,...edit}],target),(error:unknown)=>error instanceof Problem&&error.status===422&&error.code==='INPUT_REQUIRED');
  assert.doesNotThrow(()=>assertAuthoringUpdateScope([],[],target));
});
