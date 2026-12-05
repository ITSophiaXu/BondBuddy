"""Synthetic, independently located asset-note rollforwards."""
import hashlib
import json
import tempfile
import unittest
from pathlib import Path

from docx import Document

from bondbuddy_file_authoring.direct_obligations import prepare, reviewed_value


ISSUER = '合成晨谷产业有限公司'
OLD = ['项目', '2036年6月末']
SOURCE = ['项目', '年初余额', '本期增加', '本期减少', '期末余额']


def grid(doc, rows):
    table = doc.add_table(rows=0, cols=len(rows[0]))
    for row in rows:
        for cell, value in zip(table.add_row().cells, row):
            cell.text = value
    return list(doc.element.body).index(table._tbl)


def new_note(issuer=ISSUER, scope='合并', unit='元'):
    doc = Document()
    for text in (issuer, '2036年9月末财务报表附注', '五、'+scope+'财务报表项目附注',
                 '除特别说明外，金额单位为人民币'+unit, '（一）无形资产'):
        doc.add_paragraph(text)
    return doc


def detail(label, opening, closing):
    return [label, opening, '', '', closing]


class MeasureSections(unittest.TestCase):
    def setUp(self):
        area = tempfile.TemporaryDirectory()
        self.addCleanup(area.cleanup)
        self.root = Path(area.name)
        self.baseline = Document()
        for text in (ISSUER, '合并无形资产明细', '单位：万元'):
            self.baseline.add_paragraph(text)
        self.first = grid(self.baseline, [OLD, ['一、账面原值合计','11.00'], ['项目甲','3.00']])
        self.baseline.add_paragraph('（续表）')
        self.second = grid(self.baseline, [OLD, ['项目乙','8.00'], ['二、累计摊销额合计','1.00'],
                       ['项目甲','1.00'], ['三、减值准备金额合计','0.50'], ['项目甲','0.50'],
                       ['四、账面价值合计','9.50'], ['项目甲','1.50']])
        self.notes = new_note()
        self.src1 = grid(self.notes, [SOURCE, detail('一、原价合计','90000','110000'),
                                      detail('项目甲','10000','30000.49')])
        self.notes.add_paragraph('续上表')
        self.src2 = grid(self.notes, [SOURCE, detail('项目乙','70000','80000'),
                                      detail('二、累计摊销额合计','10000','20000'), detail('项目甲','10000','20000'),
                                      detail('三、减值准备金额合计','',''), detail('项目乙','','2500'),
                                      detail('四、账面价值合计','99000','87500'), detail('项目甲','10000','10000')])
        self.notes.add_paragraph('（二）投资性房地产')
        grid(self.notes, [SOURCE, detail('原价合计','900','950'), detail('项目甲','900','950')])

    def run_prepare(self, additional=()):
        entries = [('base.docx','historical',self.baseline), ('notes.docx','notes',self.notes), *additional]
        materials = []
        for name, role, doc in entries:
            path = self.root/name
            doc.save(path)
            materials.append(dict(path=name,role=role,sha256=hashlib.sha256(path.read_bytes()).hexdigest()))
        original = [dict(end='2036-06-30',scope='consolidated')]
        target = [dict(end='2036-09-30',scope='consolidated')]
        materials[0].update(editing_baseline=True,source_information=dict(issuer_name=ISSUER,relation='same_issuer',
                                                                         reporting_periods=original))
        payload = dict(input_hash='1'*64,baseline_path='base.docx',baseline_sha256=materials[0]['sha256'],
                       materials=materials,knowledge=[],source_reporting_periods=original,
                       target=dict(issuer_name=ISSUER,details=dict(target_reporting_periods=target)))
        (self.root/'input.json').write_text(json.dumps(payload),encoding='utf-8')
        result = prepare(self.root)
        self.ledger, self.plan, self.groups = [json.loads((self.root/result[k]).read_text(encoding='utf-8'))[v]
                                      for k,v in [('ledger','obligations'),('plan','operations'),('groups','groups')]]

    def cell(self, block, row):
        return next(i for i in self.ledger if i['location']==f'docx/t/{block}/{row}/1' and i['kind']=='table_cell')

    def test_sections_period_units_scope_subject_and_physical_witnesses(self):
        extras = []
        for name,issuer,scope,unit in [('parent',ISSUER,'母公司','元'),('other','合成其他主体有限公司','合并','元'),
                                       ('currency',ISSUER,'合并','美元')]:
            doc = new_note(issuer,scope,unit)
            grid(doc,[SOURCE,detail('一、原值合计','1','777777'),detail('项目甲','1','888888')])
            extras.append((name+'.docx','notes',doc))
        self.run_prepare(extras)
        same = self.cell(self.first,2)
        self.assertEqual((same['status'],same.get('expected')),('unchanged','3.00'))
        self.assertFalse(any(op['location']==same['location'] for op in self.plan))
        self.assertEqual({e for e in same['evidence'] if e.startswith('notes.docx#')},
                         {f'notes.docx#docx/t/{self.src1}/{r}/{c}' for r,c in [(2,4),(1,0),(0,4)]})
        self.assertIn(f'base.docx#docx/t/{self.first}/1/0',same['evidence'])
        self.assertIn(f'base.docx#docx/t/{self.first}/0/1',same['evidence'])
        continued = self.cell(self.second,1)
        self.assertEqual((continued['status'],continued.get('expected')),('unchanged','8.00'))
        self.assertIn(f'notes.docx#docx/t/{self.src1}/1/0',continued['evidence'])
        self.assertIn(f'notes.docx#docx/t/{self.src2}/1/4',continued['evidence'])
        self.assertIn(f'base.docx#docx/t/{self.first}/1/0',continued['evidence'])
        self.assertEqual(self.cell(self.second,3)['expected'],'2.00')
        self.assertEqual(self.cell(self.second,7)['expected'],'1.00')
        gap = self.cell(self.second,5)
        self.assertTrue(gap.get('disclosed_gap'))
        self.assertIn('本期未核实',gap['expected'])
        self.assertIn('2036-06-30',gap['expected'])
        self.assertIn('0.50',gap['expected'])
        from bondbuddy_file_authoring.direct_obligations import verify
        from bondbuddy_file_authoring.direct_protection import apply_protected_edits
        apply_protected_edits(self.root/'base.docx',self.root/'tracked.docx',self.root/'clean.docx','Synthetic QA',self.plan)
        checked=verify(self.root,'clean.docx')
        self.assertTrue(checked['ok'],checked['issues'])
        self.assertTrue(any(g['id']==gap['id'] and g['action']=='disclosed_source_gap' for g in checked['pending']))
        tampered=Document(self.root/'clean.docx')
        tampered.tables[0].cell(2,1).text='9.00'
        tampered.save(self.root/'tampered.docx')
        self.assertTrue(any(i.get('id')==same['id'] for i in verify(self.root,'tampered.docx')['issues']))

    def test_conflicting_same_axis_keeps_review_and_blocks_other_dimensions(self):
        other = new_note()
        grid(other,[SOURCE,detail('一、原值合计','0','90000'),detail('项目甲','0','99999')])
        self.run_prepare([('conflict.docx','notes',other)])
        g = next(g for g in self.groups if g['location']==f'docx/t/{self.first}/2/1')
        self.assertEqual(len(g['facts']),2)
        self.assertEqual({x['topic'] for x in g['facts']},{'无形资产'})
        self.assertEqual({x['period'] for x in g['facts']},{'2036-09-30'})
        self.assertFalse(reviewed_value(g,dict(kind='replace',new='10.00',evidence=g['evidence']),'10.00'))
        self.assertFalse(any(op['location']==g['location'] for op in self.plan))

    def test_unrelated_table_does_not_inherit_the_last_section(self):
        self.notes = new_note()
        grid(self.notes,[SOURCE,detail('一、账面原值合计','0','30000'), detail('项目甲','0','30000')])
        self.notes.add_paragraph('（二）投资性房地产')
        grid(self.notes,[SOURCE,detail('项目乙','70000','80000')])
        self.baseline.add_paragraph('合并无形资产明细')
        self.baseline.add_paragraph('单位：万元')
        separate = grid(self.baseline,[OLD,['项目甲','3.00']])
        self.run_prepare()
        self.assertNotEqual(self.cell(separate,1).get('reason'),'locked_source_amount')
        self.assertTrue(self.cell(self.second,1).get('disclosed_gap') or self.cell(self.second,1).get('retain_verified'))

    def test_unlabelled_page_break_requires_an_open_section_and_identical_columns(self):
        from bondbuddy_file_authoring.direct_source_facts import index_sources
        self.notes = new_note()
        start = grid(self.notes,[SOURCE,detail('一、账面原值合计','0','30000'),
                                 detail('项目甲','0','30000'),detail('二、账面净值合计','0','22000')])
        self.notes.add_paragraph()
        turn = grid(self.notes,[SOURCE,detail('项目甲','0','22000'),detail('三、账面价值合计','0','20000')])
        self.notes.add_paragraph()
        reordered = grid(self.notes,[['项目','期末余额','本期增加','本期减少','年初余额'],
                                     ['项目甲','20000','','','100']])
        self.run_prepare()
        data=json.loads((self.root/'input.json').read_text(encoding='utf-8'))
        fs,_=index_sources(self.root,data,ISSUER)
        by_source={f['source']:f for f in fs}
        net=by_source[f'notes.docx#docx/t/{turn}/1/4']
        self.assertEqual(net.get('axis'),'net_before_impairment')
        self.assertEqual(net['axis_source'],f'notes.docx#docx/t/{start}/3/0')
        self.assertNotEqual(by_source[f'notes.docx#docx/t/{reordered}/1/1'].get('axis'),'carrying_value')

    def test_multiple_amount_columns_and_foreign_baseline_subject_cannot_authorize_rollforward(self):
        self.baseline.add_paragraph('合并无形资产明细')
        self.baseline.add_paragraph('单位：万元')
        duplicate = grid(self.baseline,[['项目','2036年6月末','2036年6月末'],
                 ['一、账面原值合计','11.00','11.00'],['项目甲','3.00','3.00']])
        self.baseline.add_paragraph('编制单位：合成其他主体有限公司')
        self.baseline.add_paragraph('合并无形资产明细')
        self.baseline.add_paragraph('单位：万元')
        foreign = grid(self.baseline,[OLD,['一、账面原值合计','11.00'],['项目甲','3.00']])
        self.run_prepare()
        for b in (duplicate,foreign):
            self.assertTrue(self.cell(b,2).get('retain_verified'))

    def test_equal_displayed_amount_preserves_original_punctuation_and_precision(self):
        baseline = self.baseline.tables[0].cell(2,1)
        source = self.notes.tables[0].cell(2,4)
        baseline.text, source.text = '3，000．00', '30000010'
        self.run_prepare()
        equal = self.cell(self.first,2)
        self.assertEqual((equal['status'],equal.get('expected')),('unchanged',baseline.text))
        source.text = '30000090'
        self.run_prepare()
        revised = self.cell(self.first,2)
        self.assertEqual((revised['status'],revised.get('expected')),('ready','3,000.01'))

    def test_unqualified_amount_and_multiple_printed_measures_keep_history_pending(self):
        from bondbuddy_file_authoring.direct_obligations import verify
        self.baseline.add_paragraph('合并无形资产明细')
        self.baseline.add_paragraph('单位：万元')
        separate = grid(self.baseline,[OLD,['项目甲','3.00']])
        other = new_note()
        grid(other,[SOURCE,detail('项目甲','0','30000')])
        self.run_prepare([('unqualified.docx','notes',other)])
        cell=self.cell(separate,1)
        self.assertTrue(cell.get('retain_verified'))
        self.assertFalse(any(op['location']==cell['location'] for op in self.plan))
        pending=verify(self.root,'base.docx')['pending']
        self.assertTrue(any(g['id']==cell['id'] and g['action']=='historical_measure_unverified' for g in pending))

    def test_printed_empty_requires_the_subject_in_its_own_statement_row(self):
        self.baseline.add_paragraph('合并资产负债表')
        self.baseline.add_paragraph('单位：万元')
        target=grid(self.baseline,[OLD,['流动资产合计','4.00'],['应付利息','—'],['预收款项','—'],
                                  ['应付账款','0.00'],['合同负债','0.00']])
        self.notes.add_paragraph('（三）资产负债表')
        source=grid(self.notes,[['项目','编制单位','期末余额'],['流动资产合计',ISSUER,'90000'],
                            ['应付利息','合成其他主体有限公司',''],['预收款项',ISSUER,''],
                            ['应付账款','合成其他主体有限公司（合并口径）',''],
                            ['合同负债',ISSUER,'']])
        self.run_prepare()
        for r in (2,4):
            foreign=self.cell(target,r)
            self.assertTrue(foreign.get('disclosed_gap'))
            self.assertNotIn(f'notes.docx#docx/t/{source}/{r}/2',foreign['evidence'])
        local=self.cell(target,3)
        self.assertEqual((local['status'],local['reason']),('unchanged','current_source_cell_printed_empty'))
        self.assertIn(f'notes.docx#docx/t/{source}/3/2',local['evidence'])
        own_zero=self.cell(target,5)
        self.assertTrue(own_zero.get('disclosed_gap'))
        self.assertIn(f'notes.docx#docx/t/{source}/5/2',own_zero['evidence'])

    def test_repeated_schedule_totals_require_components_sum_and_named_subtopic(self):
        self.baseline.add_paragraph('合并长期应付款明细')
        self.baseline.add_paragraph('单位：万元')
        summary=grid(self.baseline,[OLD,['普通款','5.00'],['专项款','3.00'],['合计','8.00']])
        self.baseline.add_paragraph('合并专项应付款明细')
        self.baseline.add_paragraph('单位：万元')
        detail_table=grid(self.baseline,[OLD,['分项甲','1.00'],['分项乙','2.00'],['仅历史披露项目','0.50'],['合计','3.50']])
        self.notes.add_paragraph('（三）长期应付款')
        source_summary=grid(self.notes,[['项目','期末余额','2036年6月末'],['普通款','60000','50000'],
                                  ['专项款','35000','30000'],['合计','95000','80000']])
        self.notes.add_paragraph('1.专项应付款明细')
        source_detail=grid(self.notes,[['项目','期末余额','2036年6月末'],['分项甲','12000','10000'],
                                  ['分项乙','23000','20000'],['合计','35000','30000']])
        self.run_prepare()
        for b,r,source,value in [(summary,3,source_summary,'9.50'),(detail_table,4,source_detail,'3.50')]:
            cell=self.cell(b,r)
            self.assertEqual(cell.get('expected'),value)
            self.assertIn(f'notes.docx#docx/t/{source}/3/1',cell['evidence'])
            self.assertTrue(all(f'notes.docx#docx/t/{source}/{i}/1' in cell['evidence'] for i in (1,2)))
        self.assertTrue(self.cell(detail_table,3).get('disclosed_gap'))
        self.notes.tables[-1].cell(3,1).text='37000'
        self.run_prepare()
        conflict=next(g for g in self.groups if g['location']==f'docx/t/{detail_table}/4/1')
        self.assertEqual(conflict['allowed_actions'],['unresolved'])
        self.assertFalse(conflict['gap_permitted'])
        self.assertFalse(reviewed_value(conflict,dict(kind='replace',new='待核实',evidence=conflict['evidence']),'待核实'))
        self.notes.tables[-1].cell(3,1).text='35000'
        self.notes.add_paragraph('2.其他明细')
        grid(self.notes,[['项目','期末余额'],['分项甲','18000'],['另一个项目','33000'],['合计','51000']])
        self.run_prepare()
        competing=next(g for g in self.groups if g['location']==f'docx/t/{detail_table}/4/1')
        self.assertEqual(competing['allowed_actions'],['unresolved'])

    def test_explicit_foreign_subtopic_cannot_authorize_equal_components(self):
        self.baseline.add_paragraph('合并专项应付款明细')
        self.baseline.add_paragraph('单位：万元')
        no_total=grid(self.baseline,[OLD,['项目甲方','1.00'],['项目乙方','2.00']])
        self.baseline.add_paragraph('合并专项应付款明细')
        self.baseline.add_paragraph('单位：万元')
        table=grid(self.baseline,[OLD,['项目甲方','1.00'],['项目乙方','2.00'],['合计','3.00']])
        for with_summary in (False,True):
            with self.subTest(with_summary=with_summary):
                self.notes=new_note()
                self.notes.add_paragraph('（三）长期应付款')
                if with_summary:
                    grid(self.notes,[['项目','期末余额','2036年6月末'],['普通款','60000','50000'],
                                     ['专项款','35000','30000'],['合计','95000','80000']])
                self.notes.add_paragraph('1.其他应付款明细')
                grid(self.notes,[['项目','期末余额','2036年6月末'],['项目甲方','12000','10000'],
                                 ['项目乙方','23000','20000'],['合计','35000','30000']])
                self.run_prepare()
                for r in (1,2,3):
                    target=self.cell(table,r)
                    self.assertNotEqual(target['reason'],'locked_source_amount')
                    self.assertFalse(target.get('schedule_total_verified'))
                    self.assertFalse(any(op['location']==target['location'] and op['new'] in ('1.20','2.30','3.50','9.50')
                                         for op in self.plan))
                self.assertTrue(all(self.cell(no_total,r)['reason']!='locked_source_amount' for r in (1,2)))

    def test_subject_aliases_apply_to_both_empty_cells_and_numeric_cells(self):
        self.baseline.add_paragraph('合并资产负债表')
        self.baseline.add_paragraph('单位：万元')
        table=grid(self.baseline,[OLD,['流动资产合计','4.00'],['应付利息','—'],['应付账款','1.00']])
        for alias in ('编报单位','公司名称'):
            with self.subTest(alias=alias):
                self.notes=new_note()
                self.notes.add_paragraph('（三）资产负债表')
                source=grid(self.notes,[['项目',alias,'期末余额'],['流动资产合计',ISSUER,'90000'],
                                        ['应付利息','合成其他主体有限公司',''],['应付账款','合成其他主体有限公司','888888']])
                self.run_prepare()
                self.assertEqual(self.cell(table,1).get('expected'),'9.00')
                for r in (2,3):
                    row=self.cell(table,r)
                    self.assertTrue(row.get('disclosed_gap'))
                    self.assertNotIn(f'notes.docx#docx/t/{source}/{r}/2',row['evidence'])
