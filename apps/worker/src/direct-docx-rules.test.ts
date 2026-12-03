import assert from 'node:assert/strict';
import test from 'node:test';
import {directDocxRuleList,DIRECT_DOCX_RULE_LIST_VERSION,DIRECT_DOCX_LEGACY_RULE_LIST_VERSION} from './direct-docx-rules.js';

test('new direct DOCX instructions select private-bond knowledge and keep review notes out of the body',()=>{
  const rules=directDocxRuleList('sse','private');
  assert.equal(DIRECT_DOCX_RULE_LIST_VERSION,'direct-docx-rules-v2');
  assert.match(rules??'',/上交所.*普通私募/);
  assert.match(rules??'',/锁定的对应市场、发行方式知识文件/);
  assert.match(rules??'',/待人工确认事项集中写入 output\/delivery\.md/);
  assert.match(rules??'',/不新增逐处核查批注/);
  assert.match(rules??'',/不要将笼统的.*编制过程提示成批写进募集说明书正文/);
  const legacy=directDocxRuleList('sse','private',DIRECT_DOCX_LEGACY_RULE_LIST_VERSION);
  assert.match(legacy??'',/direct-docx-rules-v1/);
  assert.doesNotMatch(legacy??'',/原生 Word 批注/);
});
