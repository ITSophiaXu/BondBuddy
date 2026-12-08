import assert from 'node:assert/strict';
import test from 'node:test';
import { Value } from '@sinclair/typebox/value';
import { SourceProspectusSchema, sourceProspectusUpdateScopeIssues, sourceUpdateScopeMessage, type SourceProspectus } from './update-project.js';

const target = { issuer_name: '合成目标发行人', market: 'sse' as const, offering: 'private' as const };
const material = { material_id: 'history', material_version: 1, sha256: 'a'.repeat(64), role: 'historical' };
const source = (): SourceProspectus => ({material_id:material.material_id,material_version:material.material_version,sha256:material.sha256, issuer_name:null, relation:'same_issuer',market:'sse',offering:'private',reporting_periods:[],status:'user_asserted',
  update_confirmation:{same_offering:true,target_issuer_name:target.issuer_name,target_market:target.market,target_offering:target.offering}});

test('same issuer and offering permit a different exchange; missing or changed confirmations block new updates', () => {
  assert.equal(sourceUpdateScopeMessage(source(),target),'');
  assert.equal(sourceUpdateScopeMessage({...source(),market:'szse'},target),'');
  assert.match(sourceUpdateScopeMessage({...source(),update_confirmation:undefined},target),/是否为同一个企业/);
  assert.match(sourceUpdateScopeMessage(source(),{...target,issuer_name:'另一发行人'}),/是否为同一个企业/);
  assert.match(sourceUpdateScopeMessage(source(),{...target,market:'szse'}),/是否为同一品种/);
  assert.match(sourceUpdateScopeMessage({...source(),update_confirmation:{...source().update_confirmation!,same_offering:null}},target),/是否为同一品种/);
});

test('all different issuers and cross offerings are unavailable even if a client asserts same offering', () => {
  for (const relation of ['different_issuer','parent','subsidiary','similar_business'] as const)
    assert.match(sourceUpdateScopeMessage({...source(),relation},target),/即将上线.*同企业/);
  assert.match(sourceUpdateScopeMessage({...source(),update_confirmation:{...source().update_confirmation!,same_offering:false}},target),/即将上线.*同品种/);
  assert.match(sourceUpdateScopeMessage({...source(),offering:'public'},target),/即将上线.*同品种/);
  assert.match(sourceUpdateScopeMessage({...source(),market:'nafmii',offering:'ppn'},target),/即将上线.*同品种/);
});

test('confirmations are bound to exact selected material versions; old snapshots remain readable', () => {
  assert.deepEqual(sourceProspectusUpdateScopeIssues([material],[source()],target),[]);
  for(const changed of [{...material,material_version:2},{...material,sha256:'b'.repeat(64)}])
    assert.equal(sourceProspectusUpdateScopeIssues([changed],[source()],target).length,1);
  assert.deepEqual(sourceProspectusUpdateScopeIssues([{...material,role:'audit'}],[],target),[]);
  assert.deepEqual(sourceProspectusUpdateScopeIssues([],[],target),[]);
  assert.ok(Value.Check(SourceProspectusSchema,source()));
  assert.ok(Value.Check(SourceProspectusSchema,{...source(),update_confirmation:undefined,relation:'parent'}));
});
