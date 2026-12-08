import assert from 'node:assert/strict';
import test from 'node:test';
import {directDocxRuleList,DIRECT_DOCX_RULE_LIST_VERSION,DIRECT_DOCX_LEGACY_RULE_LIST_VERSION} from './direct-docx-rules.js';

test('new direct DOCX instructions select private-bond knowledge and keep review notes out of the body',()=>{
  const rules=directDocxRuleList('sse','private');
  assert.equal(DIRECT_DOCX_RULE_LIST_VERSION,'direct-docx-rules-v3');
  assert.match(rules??'',/上交所.*普通私募/);
  assert.match(rules??'',/知识文件.*不是对应材料/);
  assert.match(rules??'',/output\/delivery\.md.*待人工确认/);
  assert.match(rules??'',/不新增逐处核查批注/);
  assert.match(rules??'',/不把内部待核话语批量写入正文/);
  const legacy=directDocxRuleList('sse','private',DIRECT_DOCX_LEGACY_RULE_LIST_VERSION);
  assert.match(legacy??'',/direct-docx-rules-v1/);
  assert.doesNotMatch(legacy??'',/原生 Word 批注/);
});


test('missing-material rules cannot clear an existing historical field',()=>{
  for(const [market,offering] of [['sse','private'],['sse','public'],['nafmii','ppn']] as const){
    const rules=directDocxRuleList(market,offering)??'';
    assert.match(rules,/不清空已有内容/);
    assert.doesNotMatch(rules,/仅在正文必需的本期字段保留必要空位/);
  }
});
