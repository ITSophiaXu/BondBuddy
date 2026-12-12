import assert from 'node:assert/strict';
import test from 'node:test';
import { checkDeliveryNote, deliveryNoteNotice } from './authoring-delivery-check.js';
import { directAuthoringSummary } from './file-authoring-stage.js';

test('delivery note check requires both sections and accepts the legacy unresolved heading', () => {
  assert.deepEqual(checkDeliveryNote(null), { status: 'missing', missing_sections: ['一轮自查', '待人工确认'] });
  assert.deepEqual(checkDeliveryNote('  \n'), { status: 'missing', missing_sections: ['一轮自查', '待人工确认'] });
  assert.deepEqual(checkDeliveryNote('## 一轮自查\n已核对。'), { status: 'incomplete', missing_sections: ['待人工确认'] });
  assert.deepEqual(checkDeliveryNote('## 一轮自查\n- a\n## 待人工确认\n- b'), { status: 'complete', missing_sections: [] });
  assert.equal(checkDeliveryNote('## 一轮自查\n- a\n## 签发前须核实和补齐\n- b').status, 'complete');
  // A heading word inside body text is not a section.
  assert.equal(checkDeliveryNote('## 一轮自查\n正文提到待人工确认事项').status, 'incomplete');
});

test('direct summary never claims a saved self-check when the note is missing or incomplete', () => {
  const missing = directAuthoringSummary('');
  assert.equal(missing.length, 1);
  assert.match(missing[0], /宿主检查：模型未提交交付说明/);
  assert.doesNotMatch(missing.join('\n'), /自查记录已保存/);
  const partial = directAuthoringSummary('## 一轮自查\n已核对主体。');
  assert.match(partial[0], /缺少“待人工确认”小节/);
  assert.match(partial.join('\n'), /已核对主体/);
  assert.equal(deliveryNoteNotice(checkDeliveryNote('## 一轮自查\na\n## 待人工确认\nb')), null);
  const complete = directAuthoringSummary('## 一轮自查\na\n## 待人工确认\nb');
  assert.equal(complete.length, 1);
  assert.match(complete[0], /^## 一轮自查\na\n+## 待人工确认\nb$/);
});
