import assert from 'node:assert/strict';
import test from 'node:test';
import {financialStatusMarkup} from './financial-status.js';

test('pending requirements are grouped by explicit evidence reason',()=>{
  const html=financialStatusMarkup({version:'direct-financial-v1',status:'not_checked',compared:1,issues:[],unchecked:[],
    reason_counts:{source_missing:3,source_conflict:2,calculation_pending:0}});
  assert.match(html,/来源缺失：3 项/);assert.match(html,/来源冲突：2 项/);assert.doesNotMatch(html,/派生计算待核/);
});

test('financial result markup identifies each work-draft state and reserves consistency wording for passed',()=>{
  for(const status of ['passed','mismatch','not_checked','rolled_back'] as const){
    const html=financialStatusMarkup({version:'direct-financial-v1',status,compared:1,issues:[],unchecked:[]});
    if(status==='passed'){
      assert.match(html,/所列财务位置一致/);assert.doesNotMatch(html,/role="alert"/);
    }else{
      assert.match(html,/role="alert"/);assert.doesNotMatch(html,/所列财务位置一致|已核对且一致|核验通过/);
      assert.match(html,/工作稿|已回滚/);
    }
  }
});
