import assert from 'node:assert/strict';
import test from 'node:test';
import {Value} from '@sinclair/typebox/value';
import {DirectDocxChecksSchema,DirectPageCheckSchema} from '@bondbuddy/contracts';
import {parseDirectRenderReport,directFinancialWritebackEnabled} from './direct-docx-delivery.js';

const pages={version:'direct-docx-page-v1',status:'passed',baseline_pages:3,result_pages:3,
  ratio:1,minimum_ratio:0.7,libreoffice_version:'synthetic'};

test('financial writeback is explicitly disabled with 0; invalid settings cannot silently enable writes',()=>{
  assert.equal(directFinancialWritebackEnabled({}),true);
  assert.equal(directFinancialWritebackEnabled({BB_DIRECT_FINANCIAL_WRITEBACK:'0'}),false);
  assert.equal(directFinancialWritebackEnabled({BB_DIRECT_FINANCIAL_WRITEBACK:'1'}),true);
  assert.throws(()=>directFinancialWritebackEnabled({BB_DIRECT_FINANCIAL_WRITEBACK:'false'}),/DIRECT_FINANCIAL_WRITEBACK_INVALID/);
});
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


test('financial summary distinguishes restored content, source corrections and unresolved consistency',()=>{
  const financial={version:'direct-financial-v1',status:'mismatch',compared:1,corrected:1,restored:2,rolled_back:1,
    consistency:{version:'financial-consistency-v1',status:'mismatch',compared:3,source_conflicts:1,document_conflicts:0,balance_errors:0},
    issues:[{code:'FINANCIAL_SOURCE_CONFLICT',metric:'synthetic metric'}],unchecked:['baseline_content_restored_unverified']};
  const parsed=parseDirectRenderReport(JSON.stringify({...pages,financial_check:financial}),0.7);
  assert.equal(Value.Check(DirectDocxChecksSchema,{page_check:parsed.pages,financial_check:parsed.financialCheck}),true);
  assert.equal(Value.Check(DirectDocxChecksSchema,{page_check:pages,financial_check:{...financial,restored:-1}}),false);
});
