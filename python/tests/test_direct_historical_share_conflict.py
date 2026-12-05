import hashlib
import json
import tempfile
import unittest
from pathlib import Path

from docx import Document
from openpyxl import Workbook

from bondbuddy_file_authoring.direct_obligations import prepare,verify
from bondbuddy_file_authoring.direct_protection import apply_protected_edits
from test_direct_component_share import ISSUER,grid


class HistoricalShareConflict(unittest.TestCase):
    def job(self,issuer=ISSUER,latest='30%',middle='29%',history=True,opening='报告期内'):
        area=tempfile.TemporaryDirectory()
        self.addCleanup(area.cleanup)
        self.root=Path(area.name)
        base=Document()
        base.add_paragraph(ISSUER)
        base.add_paragraph('本募集说明书中财务数据均为合并口径。')
        self.paragraph=f'{opening}，发行人短期借款账面价值分别为10万元、24万元和45万元，占当期末流动资产比例为10%、{middle}和{latest}。'
        p=base.add_paragraph(self.paragraph)
        self.loc='docx/p/'+str(list(base.element.body).index(p._p))
        if history:
            base.add_paragraph('发行人合并资产负债表')
            base.add_paragraph('单位：万元')
            grid(base,[['项目','2028年末','2029年末','2030年6月末'],['短期借款','10','24','45'],['流动资产合计','100','120','150']])
        book=Workbook()
        sheet=book.active
        sheet.title='合并资产负债表'
        for row in [[sheet.title],['编制单位：'+issuer,'2030年9月末','单位：万元'],['项目','期末余额','年初余额'],
                    ['短期借款','24','24'],['流动资产合计','96','120']]:
            sheet.append(row)
        files=[]
        for doc,name,role in [(base,'source.docx','historical'),(book,'quarter.xlsx','interimFinancial')]:
            doc.save(self.root/name)
            files.append(dict(path=name,role=role,sha256=hashlib.sha256((self.root/name).read_bytes()).hexdigest()))
        before=[dict(end=d,scope='consolidated') for d in ('2028-12-31','2029-12-31','2030-06-30')]
        files[0].update(editing_baseline=True,source_information=dict(issuer_name=ISSUER,relation='same_issuer',reporting_periods=before))
        data=dict(input_hash='d'*64,baseline_path='source.docx',baseline_sha256=files[0]['sha256'],materials=files,
                  source_reporting_periods=before,target=dict(issuer_name=ISSUER,details=dict(target_reporting_periods=[*before[:-1],dict(scope='consolidated',end='2030-09-30')])))
        (self.root/'input.json').write_text(json.dumps(data),encoding='utf-8')
        self.paths=prepare(self.root)
        self.ops=json.loads((self.root/self.paths['plan']).read_bytes())['operations']
        self.ledger=json.loads((self.root/self.paths['ledger']).read_bytes())
        return [i for i in self.ledger['obligations'] if i.get('historical_share_conflict')]

    def test_present_statement_ratio_and_disputed_historical_rate_are_separate(self):
        item,=self.job()
        self.assertIn('25%',item['expected'])
        self.assertIn('2029年',item['expected'])
        self.assertIn('29%',item['expected'])
        self.assertIn('20%',item['expected'])
        self.assertTrue(any(g['reason']=='historical_share_conflict' for g in self.ledger['source_issues']))
        apply_protected_edits(self.root/'source.docx',self.root/'tracked.docx',self.root/'clean.docx','Synthetic QA',self.ops)
        self.assertIn(self.paragraph,[p.text for p in Document(self.root/'clean.docx').paragraphs])
        checked=verify(self.root,'clean.docx')
        self.assertTrue(checked['ok'],checked['issues'])
        gap,=[p for p in checked['pending'] if p.get('reason')=='historical_share_conflict']
        self.assertEqual(gap.get('disclosure'),item['expected'])
        clean=Document(self.root/'clean.docx')
        next(p for p in clean.paragraphs if p.text==item['expected']).text=item['expected'].replace('20%','18%')
        clean.save(self.root/'clean.docx')
        altered=verify(self.root,'clean.docx')
        self.assertFalse(altered['ok'])
        self.assertFalse(any(p.get('reason')=='historical_share_conflict' for p in altered['pending']))

    def test_no_salvage_with_missing_subject_history_or_rolling_period_mismatch(self):
        for options in [dict(issuer='另一家科技有限公司'),dict(latest='80%'),dict(history=False),dict(middle='20%')]:
            with self.subTest(options=options):
                self.assertEqual(self.job(**options),[])

    def test_retained_relative_sequence_discloses_the_actual_historical_dates(self):
        obligation,=self.job()
        apply_protected_edits(self.root/'source.docx',self.root/'tracked.docx',self.root/'clean.docx','Synthetic QA',self.ops)
        paragraphs=[p.text for p in Document(self.root/'clean.docx').paragraphs]
        update=paragraphs[paragraphs.index(self.paragraph)+1]
        self.assertIn('短期借款',update)
        self.assertIn('2028年12月31日、2029年12月31日、2030年6月30日',update)
        self.assertIn('2030年9月30日',update)
        self.assertEqual(obligation['expected'],update)
        self.assertTrue(verify(self.root,'clean.docx')['ok'])

    def test_explicit_historical_periods_are_preserved_without_repeating_the_calendar(self):
        obligation,=self.job(opening='2028年末、2029年末及2030年6月末')
        self.assertIn('2030年9月30日',obligation['expected'])
        self.assertNotIn('依次对应',obligation['expected'])
