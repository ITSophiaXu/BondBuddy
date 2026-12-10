import assert from 'node:assert/strict';
import test from 'node:test';
import {Value} from '@sinclair/typebox/value';
import {DirectFinancialCheckSchema} from './direct-docx.js';

test('typed requirements and reason counts are accepted while unknown reason codes are rejected',()=>{
  const report={version:'direct-financial-v1',status:'not_checked',compared:0,unchecked:[],
    reason_counts:{source_missing:1},issues:[{code:'FINANCIAL_UNRESOLVED',position_id:'synthetic-position',
      value_type:'rate',reason_code:'source_missing',reason:'comparison source missing'}]};
  assert.equal(Value.Check(DirectFinancialCheckSchema,report),true);
  assert.equal(Value.Check(DirectFinancialCheckSchema,{...report,reason_counts:{unknown_reason:1}}),false);
  assert.equal(Value.Check(DirectFinancialCheckSchema,{...report,reason_counts:{source_missing:-1}}),false);
  assert.equal(Value.Check(DirectFinancialCheckSchema,{...report,issues:[{...report.issues[0],value_type:'unknown'}]}),false);
});
