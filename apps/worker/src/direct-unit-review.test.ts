import assert from 'node:assert/strict';
import test from 'node:test';
import {withUnitReview, type UnitReview} from './direct-unit-review.js';

const row:UnitReview={unit_id:'docx/p/4#s2',loc:'docx/p/4',kind:'sentence',slot_idx:null,section:'s2',
  section_title:'财务会计信息',original:'原稿历史事实。',original_period:'2025年6月末',value:'',group:'unrestored',
  basis:null,basis_detail:null,restoration:null,period_check:null,priority:'H',position_uncertain:true,period_changed_column:false};

test('delivery note retains author text and groups all unit details by chapter',()=>{
  const rows:UnitReview[]=[row,
    {...row,unit_id:'docx/p/4#s2a2',kind:'audit_qualification',audit_status:'未审阅'},
    {...row,unit_id:'docx/p/5#s1n2',group:'restored',value:'2.10',restoration:'reinserted',period_check:'期间待核：该数为原稿六月的数'},
    {...row,unit_id:'docx/p/6#s1',group:'rewrite',priority:'M',basis:'rewrite',basis_detail:'本期授信12亿元。'},
    {...row,unit_id:'docx/t/7/r2',group:'verified',kind:'row',priority:'M',basis:'expired',basis_detail:'2025-08-31',
      section_title:'融资情况',original:'某贷款'}];
  const note='## 一轮自查\n\n已核对。\n\n## 待人工确认\n\n核验担保文件。\n\n## 附录\n\n保留注释。';
  const actual=withUnitReview(note,rows);
  assert.ok(actual.includes('原限定 未审阅'));
  for(const term of ['无据删除（未恢复，请核对）','已恢复无据删除','大幅改写，请核对','有依据的删除','财务会计信息',
    '融资情况','原稿历史事实。','2.10','补回','期间待核','位置不确定','本期授信12亿元。','2025-08-31','保留注释。']) {
    assert.ok(actual.includes(term),term);
  }
  assert.ok(actual.indexOf('有依据的删除')<actual.indexOf('## 附录'));
  assert.equal(withUnitReview(actual,rows),actual);
  assert.equal(withUnitReview(note,[]),note);
  const retry=withUnitReview(actual,[row]);
  assert.equal(retry.split(row.unit_id).length,2);
  assert.ok(!retry.includes('2025-08-31'));
  assert.ok(withUnitReview('模型提前停止。',[row]).includes('## 待人工确认'));
});
