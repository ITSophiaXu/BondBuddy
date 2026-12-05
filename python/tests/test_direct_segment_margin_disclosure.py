import hashlib
import json
import unittest
from dataclasses import replace
from decimal import Decimal
from types import SimpleNamespace

from docx import Document

from bondbuddy_file_authoring.direct_obligations import prepare, verify
from bondbuddy_file_authoring.direct_protection import apply_protected_edits, verify_protected_edits
from test_direct_component_share import grid
import test_direct_income_schedules as fixture


class SegmentMarginDisclosure(unittest.TestCase):
    def project(self, note_period):
        case = fixture.IncomeSchedules()
        case.setUp()
        self.addCleanup(case.doCleanups)
        case.build()
        root = case.root
        base = Document(root / 'base.docx')
        base.add_paragraph('表4-15 最近两年及一期发行人营业毛利润及毛利率情况')
        base.add_paragraph('单位：万元、%')
        grid(base, [
            ['项目', '2031年1-6月', '2031年1-6月', '2030年度', '2030年度', '2029年度', '2029年度'],
            ['', '毛利润', '毛利率', '毛利润', '毛利率', '毛利润', '毛利率'],
            ['设备业务', '-3.00', '-15.00', '5.00', '10.00', '20.00', '40.00'],
            ['其他业务', '13.00', '43.33', '20.00', '40.00', '40.00', '57.14'],
            ['合计', '10.00', '20.00', '25.00', '25.00', '60.00', '50.00'],
        ])
        claim = '最近两年及一期，发行人设备业务毛利润分别为20.00万元、5.00万元和-3.00万元，毛利率分别为40.00%、10.00%和-15.00%。'
        all_claims = [claim, claim, claim.replace('设备业务','运输业务'), claim.replace('发行人', '担保人')]
        locations = []
        for heading, sentence in zip(('经营分析', '财务分析', '其他业务说明', '担保业务'), all_claims):
            base.add_heading(heading, level=2)
            paragraph = base.add_paragraph(sentence)
            locations.append('docx/p/' + str(list(base.element.body).index(paragraph._p)))
        base.save(root / 'base.docx')
        note = Document(root / 'note.docx')
        note.paragraphs[2].text = f'本期指{note_period}，金额单位为人民币万元。'
        note.add_paragraph('（四）营业收入及营业成本')
        grid(note, [
            ['项目','本期收入','本期成本','上期收入','上期成本'],
            ['设备业务',30,35,20,14], ['其他业务',50,13,50,31], ['合计',80,48,70,45],
        ])
        note.save(root / 'note.docx')
        data = json.loads((root / 'input.json').read_bytes())
        rule = root / 'rule.md'
        rule.write_text('保留相互冲突的值、版本、时点和来源。', encoding='utf-8')
        data['knowledge'] = [dict(local_path=rule.name, sha256=hashlib.sha256(rule.read_bytes()).hexdigest())]
        for file in data['materials']:
            file['sha256'] = hashlib.sha256((root / file['path']).read_bytes()).hexdigest()
        data['baseline_sha256'] = data['materials'][0]['sha256']
        (root / 'input.json').write_text(json.dumps(data),encoding='utf-8')
        paths = prepare(root)
        ops = json.loads((root / paths['plan']).read_bytes())['operations']
        clean, tracked = root / 'clean.docx', root / 'tracked.docx'
        apply_protected_edits(root / 'base.docx', tracked, clean, 'QA', ops)
        self.assertEqual(verify_protected_edits(root / 'base.docx', tracked, clean, 'QA', ops)['status'], 'passed')
        checked = verify(root, clean.name)
        self.assertTrue(checked['ok'], checked['issues'])
        word = [p.text for p in Document(clean).paragraphs]
        pending = {entry.get('disclosure') for entry in checked['pending']}
        local = []
        for index, loc in enumerate(locations):
            replacements = [op['new'] for op in ops if op['location']==loc and op['kind']=='replace']
            body = replacements[0] if replacements else all_claims[index]
            self.assertIn(body, word)
            supplements = [op['new'] for op in ops if op['location']==loc and op['kind']=='insert_after']
            self.assertTrue(all(s in word for s in supplements))
            local.append((body, [s for s in supplements if s in pending]))
        self.column = [row.cells[2].text for row in Document(clean).tables[-1].rows]
        return local

    def test_conflicting_note_calendar_keeps_the_local_profit_and_margin_on_the_note_basis(self):
        local = self.project('2031年1-6月')
        self.assertIn('按列示金额暂算-16.67', self.column[2])
        for body, supplements in local[:2]:
            self.assertIn('原报告期', body)
            self.assertIn('-15.00%', body)
            self.assertEqual(len(supplements), 1)
            disclosure, = supplements
            self.assertIn('1-6月', disclosure)
            self.assertIn('仍待核实', disclosure)
            self.assertIn('设备业务毛利润为-5.00万元', disclosure)
            self.assertIn('设备业务毛利率为-16.67%', disclosure)
        for _, supplements in local[2:]:
            self.assertFalse(any('设备业务毛利率' in s for s in supplements))

    def test_agreeing_calendar_updates_the_series_at_each_matching_paragraph(self):
        local = self.project('2031年1-9月')
        for body, supplements in local[:2]:
            self.assertIn('-5.00万元', body)
            self.assertIn('-16.67%', body)
            self.assertFalse(supplements)

    def test_only_the_two_operands_on_one_calendar_and_row_support_the_matched_measure(self):
        from bondbuddy_file_authoring.direct_note_period_limits import Printed, retain_segment_calculation
        revenue = Printed('note.docx','本期','2034年1-6月','营业收入及营业成本','零售业务收入及成本（分产品）',
                          '甲产品','本期营业收入',Decimal(10),'万元',('note#income',))
        cost = replace(revenue, column='本期营业成本', value=Decimal(55000), unit='元', refs=('note#cost',))
        record = dict(field='毛利率',end='2034-09-30',path=('零售业务','甲产品'),current=dict(unit='%',value=Decimal(45)))
        def result(fields, row=record):
            source = SimpleNamespace()
            retain_segment_calculation(source, 5, row, fields, '0.00', '%')
            return getattr(source, 'withheld_segment_calculations', {})
        self.assertIn('零售业务／甲产品毛利率为45.00%', next(iter(result({revenue,cost}).values())))
        for fields in ({cost}, {revenue, replace(cost,definition='2034年1-3月')},
                       {revenue, replace(cost,row='乙产品')}, {replace(revenue,value=Decimal(0)),cost}):
            self.assertFalse(result(fields))
        self.assertFalse(result({revenue,cost},{**record,'current':dict(unit='%',value=Decimal(50))}))

    def test_note_margin_uses_the_same_financial_rounding_as_the_table(self):
        from bondbuddy_file_authoring.direct_note_period_limits import Printed, retain_segment_calculation
        revenue = Printed('note.docx','本期','2034年1-6月','营业收入及营业成本','分产品',
                          '甲产品','本期营业收入',Decimal(100000),'元',('note#income',))
        for cost_value, percentage, sample, expected in (
            ('97655','2.345','1.00','2.35%'),
            ('102345','-2.345','1.00','-2.35%'),
            ('100001','-0.001','1.00','0.00%'),
            ('97655','2.345','1.000','2.345%'),
        ):
            with self.subTest(percentage=percentage):
                source = SimpleNamespace()
                cost = replace(revenue, column='本期营业成本', value=Decimal(cost_value), refs=('note#cost',))
                record = dict(field='毛利率',end='2034-09-30',path=('甲产品',),
                              current=dict(unit='%',value=Decimal(percentage)))
                retain_segment_calculation(source, 5, record, {revenue,cost}, sample, '%')
                disclosure, = next(iter(source.withheld_segment_calculations.values()))
                self.assertEqual(disclosure, '甲产品毛利率为'+expected)

        source = SimpleNamespace()
        cost = replace(revenue, column='本期营业成本', value=Decimal('87654.5'), refs=('note#cost',))
        record = dict(field='毛利润',end='2034-09-30',path=('甲产品',),
                      current=dict(unit='万元',value=Decimal('1.23455')))
        retain_segment_calculation(source, 5, record, {revenue,cost}, '1,000.00', '元')
        disclosure, = next(iter(source.withheld_segment_calculations.values()))
        self.assertEqual(disclosure, '甲产品毛利润为12,345.50元')

        for peers, expected in ((['1,200.00','2,300.00'],'12,345.50'),
                                (['1200.00','2,300.00'],'12345.50'),
                                (['1.00','2.00'],'12345.50')):
            with self.subTest(peers=peers):
                source = SimpleNamespace()
                series = [(n,'元') for n in peers]
                retain_segment_calculation(source, 5, record, {revenue,cost}, '99.00', '元', series)
                disclosure, = next(iter(source.withheld_segment_calculations.values()))
                self.assertEqual(disclosure, '甲产品毛利润为'+expected+'元')


if __name__ == '__main__':
    unittest.main()
