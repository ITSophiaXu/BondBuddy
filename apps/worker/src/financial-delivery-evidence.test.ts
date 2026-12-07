import assert from 'node:assert/strict';
import test from 'node:test';
import {createHash} from 'node:crypto';
import {Value} from '@sinclair/typebox/value';
import {FinancialDeliveryEvidenceSchema,type DirectFinancialCheck} from '@bondbuddy/contracts';
import {financialDeliveryEvidence} from './financial-delivery-evidence.js';

const bytes=Buffer.from('synthetic final bytes');
const report:DirectFinancialCheck={version:'direct-financial-v1',status:'passed',compared:1,issues:[],unchecked:[]};
test('a passed intermediate audit is not passed evidence for different final bytes',()=>{
  for(const artifact_sha256 of [undefined,'a'.repeat(64)]){
    const result=financialDeliveryEvidence({...report,artifact_sha256},bytes);
    assert.equal(result.financial_status,'not_checked');assert.equal(result.audit_bound,false);
    assert.equal(result.file_availability,'available');assert.equal(result.user_acceptance,'not_recorded');
    assert.equal(Value.Check(FinancialDeliveryEvidenceSchema,result),true);
  }
});
test('a final-byte binding preserves passed, mismatch and not_checked separately',()=>{
  for(const status of ['passed','mismatch','not_checked'] as const){
    const result=financialDeliveryEvidence({...report,status,artifact_sha256:createHash('sha256').update(bytes).digest('hex')},bytes);
    assert.equal(result.financial_status,status);assert.equal(result.audit_bound,true);
    assert.equal(result.user_acceptance,'not_recorded');
  }
});
test('legacy clean checks bind only to the actual paired clean bytes',()=>{
  const clean=Buffer.from('synthetic accepted view');
  const value={...report,artifact_sha256:createHash('sha256').update(clean).digest('hex')};
  assert.equal(financialDeliveryEvidence(value,bytes,clean).audit_bound,true);
  assert.equal(financialDeliveryEvidence(value,bytes,Buffer.from('different')).audit_bound,false);
});
