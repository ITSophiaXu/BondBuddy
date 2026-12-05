import hashlib
import json
import unittest

from docx import Document
from openpyxl import load_workbook

import test_direct_income_schedules as fixture
from bondbuddy_file_authoring.direct_obligations import prepare,verify
from bondbuddy_file_authoring.direct_protection import apply_protected_edits,verify_protected_edits


RULE='保留相互冲突的值、版本、时点和来源。'


class ReferencedIncomeNotes(unittest.TestCase):
    def job(self,metric='资产处置收益',*,ref='五、（三）',previous=5,reported=4,formal=6,
            nonrecurring=False,rule=RULE,source_qualifier='',already=None,tail='',rows=None,
            formal_format=None,second_total=None,previous_header='上期金额'):
        source=fixture.IncomeSchedules()
        source.setUp()
        self.addCleanup(source.doCleanups)
        source.build(previous_header=previous_header)
        root=source.root
        base=Document(root/'base.docx')
        base.tables[0].cell(3,0).text=metric
        base.add_paragraph('三、盈利分析',style='Heading 2')
        base.add_paragraph('发行人利润随经营活动变化。')
        if already:
            base.add_paragraph(already)
        base.save(root/'base.docx')
        note=Document(root/'note.docx')
        note.paragraphs[-1].text='（三）'+metric
        if source_qualifier:
            note.paragraphs[-1].insert_paragraph_before(source_qualifier)
        t=note.tables[0]
        t.cell(1,0).text='1. 损失甲' if nonrecurring else '构成甲'
        t.cell(2,0).text='2. 损失乙' if nonrecurring else '构成乙'
        t.cell(1,1).text='2'
        t.cell(2,1).text='3' if nonrecurring else str(reported-2)
        t.cell(3,1).text=str(reported)
        if nonrecurring:
            t.cell(0,1).text='计入当期非经常性损益的金额'
            t.cell(1,1).text='2.000000'
            t.cell(2,1).text='3.000000'
        if rows:
            for i,(name,printed) in enumerate(rows,1):
                t.cell(i,0).text=name
                t.cell(i,1).text=printed
        if tail:
            note.add_paragraph(tail)
        note.save(root/'note.docx')
        book=load_workbook(root/'quarter.xlsx')
        page=book.active
        page.insert_cols(2)
        page.cell(3,2,'附注')
        page.cell(6,1).value=metric
        page.cell(6,2).value=ref
        page.cell(6,3).value=formal
        if formal_format:
            page.cell(6,3).number_format=formal_format
        page.cell(6,4).value=previous
        book.save(root/'quarter.xlsx')
        book.close()
        data=json.loads((root/'input.json').read_bytes())
        (root/'rule.md').write_text(rule,encoding='utf-8')
        digest=lambda name:hashlib.sha256((root/name).read_bytes()).hexdigest()
        if second_total is not None:
            t.cell(2,1).text=str(second_total-2)
            t.cell(3,1).text=str(second_total)
            note.save(root/'second-note.docx')
            data['materials'].append(dict(path='second-note.docx',role='notes',filename='附注补充版.docx'))
        for material in data['materials']:
            material['sha256']=digest(material['path'])
        data['baseline_sha256']=data['materials'][0]['sha256']
        data['knowledge']=[dict(path='rule.md',local_path='rule.md',sha256=digest('rule.md'))]
        (root/'input.json').write_text(json.dumps(data),encoding='utf-8')
        out=prepare(root)
        ledger=json.loads((root/out['ledger']).read_bytes())['obligations']
        plan=json.loads((root/out['plan']).read_bytes())['operations']
        return root,[o for o in ledger if o['kind']=='referenced_note_conflict'],plan

    def test_exact_comparable_conflict_reaches_both_word_views(self):
        root,items,plan=self.job()
        item,=items
        op,=[o for o in plan if o['obligation_id']==item['id']]
        self.assertIn('60,000.00元',op['new'])
        self.assertIn('40,000.00元',op['new'])
        self.assertIn('资产处置收益',op['new'])
        self.assertIn('2031年1-9月',op['new'])
        self.assertTrue(any(ref.startswith('note.docx#docx/t/') for ref in op['evidence']))
        clean,marked=root/'clean.docx',root/'marked.docx'
        apply_protected_edits(root/'base.docx',marked,clean,'QA',plan)
        self.assertEqual(verify_protected_edits(root/'base.docx',marked,clean,'QA',plan)['status'],'passed')
        self.assertNotIn(item['id'],[issue.get('id') for issue in verify(root,clean)['issues']])

    def test_constructed_nonrecurring_sum_is_compared_only_with_its_own_column(self):
        root,items,plan=self.job('营业外支出',nonrecurring=True)
        item,=items
        op,=[o for o in plan if o['obligation_id']==item['id']]
        self.assertIn('非经常性损益',op['new'])
        self.assertIn('50,000.00元',op['new'])
        self.assertIn('40,000.00元',op['new'])
        self.assertNotIn('60,000.00元',op['new'])

    def test_comparable_totals_explain_opposite_trends_in_the_document_and_gap_summary(self):
        root,items,plan=self.job(formal=9,reported=2)
        item,=items
        op=next(o for o in plan if o['obligation_id']==item['id'])
        clean,marked=root/'clean.docx',root/'marked.docx'
        apply_protected_edits(root/'base.docx',marked,clean,'QA',plan)
        check=verify(root,clean)
        summary=next(entry['disclosure'] for entry in check['pending'] if entry['id']==item['id'])
        for text in (op['new'],summary):
            self.assertIn('主表较其比较栏增加40,000.00元',text)
            self.assertIn('附注较其比较栏减少30,000.00元',text)
            self.assertIn('方向相反',text)

    def test_matching_direction_and_unresolved_rounding_do_not_imply_a_reversal(self):
        for options in (dict(formal=9,reported=7),dict(formal=5.1,formal_format='0',reported=2)):
            with self.subTest(options=options):
                _,items,_=self.job(**options)
                item,=items
                self.assertNotIn('方向相反',item['expected'])

    def test_invalid_prior_column_still_allows_the_current_amount_discrepancy(self):
        for label in ('已作废','预计','非实际','仅三季度单季'):
            with self.subTest(label=label):
                _,items,_=self.job(formal=9,reported=2,previous_header=f'2030年1-9月（{label}）')
                item,=items
                self.assertIn('90,000.00元',item['expected'])
                self.assertIn('20,000.00元',item['expected'])
                self.assertNotIn('方向相反',item['expected'])

    def test_footnote_comparability_and_rule_are_required(self):
        for kwargs in (dict(ref='五、（八）'),dict(previous=8),dict(rule='最近期间使用财报。'),
                       dict(reported=6),dict(source_qualifier='本表属于预测数据。')):
            with self.subTest(kwargs=kwargs):
                self.assertEqual(self.job(**kwargs)[1],[])

    def test_rounding_or_an_existing_verified_disclosure_does_not_create_a_new_difference(self):
        self.assertEqual(self.job(formal=6.04,reported=6)[1],[])
        _,items,plan=self.job('信用减值损失')
        item,=items
        text=next(o['new'] for o in plan if o['obligation_id']==item['id'])
        root,items,plan=self.job('信用减值损失',already='发行人已说明。'+text)
        item,=items
        self.assertEqual(item['status'],'unchanged')
        self.assertFalse(any(o['obligation_id']==item['id'] for o in plan))

    def test_scope_and_rounding_reject_apparent_discrepancies(self):
        examples=(dict(tail='本表为担保人口径。'), dict(rule='不'+RULE),
                  dict(formal=6,formal_format='0',reported=6.04),
                  dict(metric='营业外支出',nonrecurring=True,reported='4.5',
                       rows=[('1. 损失甲','2.3'),('2. 损失乙','2.3')]),
                  dict(metric='营业外支出',nonrecurring=True,reported='4.00',
                       rows=[('1. 损失小计','4.00'),('2. 其中：违约损失','2.00')]))
        for kwargs in examples:
            with self.subTest(kwargs=kwargs):
                self.assertEqual(self.job(**kwargs)[1],[])

    def test_both_versions_are_identified_when_one_note_reconciles(self):
        _,items,plan=self.job(second_total=6)
        item,=items
        text=next(o['new'] for o in plan if o['obligation_id']==item['id'])
        self.assertIn('附注补充版.docx',text)
        self.assertIn('note.docx',text)
        self.assertIn('40,000.00元',text)
        self.assertIn('60,000.00元',text)

    def test_a_complete_independent_column_can_fall_short_of_its_printed_total(self):
        _,items,plan=self.job('营业外支出',nonrecurring=True,reported=7)
        item,=items
        text=next(o['new'] for o in plan if o['obligation_id']==item['id'])
        self.assertIn('50,000.00元',text)
        self.assertIn('70,000.00元',text)

    def test_post_table_period_must_match_and_be_part_of_the_source_proof(self):
        _,items,_=self.job(tail='本表本期指2031年1-6月。')
        self.assertEqual(items,[])
        _,items,_=self.job(tail='本表本期指2031年1-9月。')
        item,=items
        self.assertIn('note.docx#docx/p/5',item['evidence'])

    def test_conflict_text_must_still_agree_with_the_locked_materials(self):
        root,items,plan=self.job()
        item,=items
        op=next(o for o in plan if o['obligation_id']==item['id'])
        paths=prepare(root)
        ledger_path=root/paths['ledger']
        ledger=json.loads(ledger_path.read_bytes())
        cached=next(i for i in ledger['obligations'] if i['id']==item['id'])
        op['new']=cached['expected']=op['new'].replace('40,000.00元','49,000.00元')
        ledger_path.write_text(json.dumps(ledger),encoding='utf-8')
        (root/paths['plan']).write_text(json.dumps({'operations':plan}),encoding='utf-8')
        apply_protected_edits(root/'base.docx',root/'marked.docx',root/'clean.docx','QA',plan)
        issues=verify(root,root/'clean.docx')['issues']
        self.assertIn(item['id'],[issue.get('id') for issue in issues])
