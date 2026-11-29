import assert from 'node:assert/strict';
import test from 'node:test';
import {formatTemplateChoice,formatTemplateNotice,formatTemplateStartSummary,selectedFormatTemplate} from './source-format-template.js';

const material={material_id:'source-1',material_version:1,sha256:'a'.repeat(64),
  filename:'synthetic-source.docx',role:'historical',
  media_type:'application/vnd.openxmlformats-officedocument.wordprocessingml.document'} as any;
const pin={material_id:material.material_id,material_version:material.material_version,sha256:material.sha256};

test('automatic format recommendation is checked by default',()=>{
  const context={materials:[material],adoptedSource:pin};
  assert.equal(selectedFormatTemplate(context)?.material_id,material.material_id);
  const choice=formatTemplateChoice(material,context);
  assert.match(choice,/\schecked(?:\s|>)/);
  assert.match(choice,/沿用此稿格式（自动选择）/);
  assert.match(formatTemplateNotice(context),/自动采用格式/);
  assert.match(formatTemplateStartSummary(context),/默认勾选.*synthetic-source\.docx/);
});

test('explicit format choice is checked and no longer described as automatic',()=>{
  const context={materials:[material],adoptedSource:pin,template:pin};
  const choice=formatTemplateChoice(material,context);
  assert.match(choice,/\schecked(?:\s|>)/);
  assert.doesNotMatch(choice,/（自动选择）/);
  assert.doesNotMatch(formatTemplateNotice(context),/自动采用格式/);
  assert.match(formatTemplateStartSummary(context),/已选择.*synthetic-source\.docx/);
});
