import assert from 'node:assert/strict';
import test from 'node:test';
import {Value} from '@sinclair/typebox/value';
import {DirectDocxChecksSchema,DirectPageCheckSchema} from '@bondbuddy/contracts';
import {parseDirectRenderReport} from './direct-docx-delivery.js';

const pages={version:'direct-docx-page-v1',status:'passed',baseline_pages:3,result_pages:3,
  ratio:1,minimum_ratio:0.7,libreoffice_version:'synthetic'};
test('real combined Python output stays valid in the public page and financial contract',()=>{
  const financial={version:'direct-financial-v1',status:'not_checked',compared:1,
    coverage:{total:3,covered:1,correct:1,missing:0,wrong:0,uncovered:1,unresolved:1},
    issues:[],unchecked:['uncovered']};
  const parsed=parseDirectRenderReport(JSON.stringify({...pages,financial_check:financial}),0.7);
  assert.equal(Value.Check(DirectDocxChecksSchema,{page_check:parsed.pages,financial_check:parsed.financialCheck}),true);
  assert.equal('financial_check' in parsed.pages,false);
});
test('legacy render output remains valid and invalid page counts still fail',()=>{
  const parsed=parseDirectRenderReport(JSON.stringify(pages),0.7);
  assert.equal(Value.Check(DirectPageCheckSchema,parsed.pages),true);
  assert.equal(parsed.financialCheck,undefined);
  assert.throws(()=>parseDirectRenderReport(JSON.stringify({...pages,result_pages:0}),0.7),/WORD_PAGE_REPORT_INVALID/);
});

test('separate page and financial fields accept rollback without implying page failure',()=>{
  const financial={version:'direct-financial-v1',status:'rolled_back',compared:0,issues:[],unchecked:['rollback'],
    delivered_sha256:{tracked:'a'.repeat(64),clean:'b'.repeat(64)}};
  const parsed=parseDirectRenderReport(JSON.stringify({version:'direct-docx-delivery-v2',status:'work_draft',
    page_check:pages,financial_status:'rolled_back',financial_check:financial}),0.7);
  assert.equal(parsed.pages.status,'passed');
  assert.equal(parsed.financialCheck?.status,'rolled_back');
  assert.equal(Value.Check(DirectDocxChecksSchema,{page_check:parsed.pages,financial_check:parsed.financialCheck}),true);
});
