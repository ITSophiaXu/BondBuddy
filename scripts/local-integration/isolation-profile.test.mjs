import assert from 'node:assert/strict';
import test from 'node:test';
import {isolationProfile} from './isolation-profile.mjs';
test('new validation instances cannot silently reuse existing service ports',()=>{
  for(const [name,port] of [['typo',16280],['validation-test',undefined],['validation-test',3018],['validation-test',5204]])
    assert.throws(()=>isolationProfile(name,port));
  const p=isolationProfile('validation-checker',16280);
  assert.deepEqual(p.ports,{web:16280,api:16281,postgres:16282,blob:16283});
  assert.equal(p.database,'bb_integration_validation_checker');assert.equal(p.direct,true);
});
test('legacy profile ports remain stable',()=>{
  assert.deepEqual(isolationProfile('batch-20261130').ports,{web:5204,api:3034,postgres:15454,blob:10034});
});
