import assert from 'node:assert/strict';
import test from 'node:test';
import {financialStatusMarkup} from './financial-status.js';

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
