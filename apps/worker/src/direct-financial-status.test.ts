import assert from 'node:assert/strict';
import test from 'node:test';
import {financialDeliveryStatus,financialPendingReview} from './direct-financial-status.js';
import {directFinancialStatusText,DirectFinancialCheckSchema} from '@bondbuddy/contracts';
import {Value} from '@sinclair/typebox/value';
import type {DirectFinancialReport} from './direct-financial-check.js';

test('all financial states survive the public contract and nonpassed states use work-draft wording',()=>{
  for(const status of ['passed','mismatch','not_checked','rolled_back'] as const){
    const report:DirectFinancialReport={version:'direct-financial-v1',status,compared:1,issues:[],unchecked:[]};
    assert.equal(Value.Check(DirectFinancialCheckSchema,report),true);
    assert.equal(financialDeliveryStatus(report),status);
    if(status!=='passed')assert.doesNotMatch(directFinancialStatusText(status),/所列财务位置一致|已核对且一致|核验通过/);
  }
});

test('reported success cannot hide missing, unresolved or unchecked evidence',()=>{
  const report:DirectFinancialReport={version:'direct-financial-v1',status:'passed',compared:1,issues:[],unchecked:[],
    coverage:{total:1,covered:1,correct:1,missing:0,wrong:0,uncovered:0,unresolved:0}};
  assert.equal(financialDeliveryStatus(report),'passed');
  assert.equal(financialDeliveryStatus({...report,coverage:{...report.coverage!,missing:1}}),'mismatch');
  assert.equal(financialDeliveryStatus({...report,coverage:{...report.coverage!,unresolved:1}}),'not_checked');
  assert.equal(financialDeliveryStatus({...report,unchecked:['source_unavailable']}),'not_checked');
  assert.equal(financialDeliveryStatus({...report,compared:0}),'not_checked');
});

test('every missing or wrong position is retained in pending review with identity and period',()=>{
  const issues=Array.from({length:247},(_,i)=>({code:i%2?'FINANCIAL_WRONG':'FINANCIAL_MISSING',position_id:'position-'+i,
    metric:'资产总计',period:'synthetic-period'}));
  const report:DirectFinancialReport={version:'direct-financial-v1',status:'mismatch',compared:issues.length,issues,unchecked:[]};
  const pending=financialPendingReview(report,'summary');
  assert.equal(pending.length,issues.length);
  for(let i=0;i<issues.length;i++){
    assert.ok(pending[i]!.message.includes(issues[i]!.position_id));
    assert.match(pending[i]!.message,/资产总计.*synthetic-period/);
  }
  assert.equal(Value.Check(DirectFinancialCheckSchema,report),true);
});
