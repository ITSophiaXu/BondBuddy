import calendar
import hashlib
import json
import tempfile
import unittest
from pathlib import Path

from docx import Document
from openpyxl import Workbook

from bondbuddy_file_authoring.direct_obligations import OUT, prepare, verify
from bondbuddy_file_authoring.direct_protection import apply_protected_edits, verify_protected_edits


ISSUER = '合成澄川发展有限公司'
ANNUAL = '本募集说明书中的财务数据来源于发行人2036年度经审计的财务报告及'
SOURCE = ANNUAL + '2037年1-6月已审阅的财务报告。'
OPINION = '澄川会计师事务所于2037年4月18日出具了虚构衡审字第009号审计报告，对2036年度财务报告发表保留意见。'
HEADINGS = ['第五节 发行人主要财务情况','一、财务报告编制及审计情况','（一）审计情况']
RULE = '中期依据对应报表与附注。逐年度核对机构、报告号、意见、审计范围和基准。不推定中期已经审计。'


class IssuerSourceCycles(unittest.TestCase):
    def run_job(self, paragraphs, previous=6, month=9, assurance='未经审计，并已审阅',after_opinion=()):
        area = tempfile.TemporaryDirectory()
        self.addCleanup(area.cleanup)
        root = Path(area.name)
        day = calendar.monthrange(2037,month)[1]
        period = f'2037年1-{month}月'
        if isinstance(paragraphs,Path):
            root.joinpath('draft.docx').write_bytes(paragraphs.read_bytes())
        else:
            doc = Document()
            for text in [*HEADINGS,*paragraphs,OPINION,*after_opinion,'（二）财务报表编制基础']:
                doc.add_paragraph(text)
            doc.save(root/'draft.docx')
        wb = Workbook()
        wb.remove(wb.active)
        for scope in ('合并','母公司'):
            for name,account in [('资产负债表','资产总计'),('利润表','营业收入'),('现金流量表','经营活动产生的现金流量净额')]:
                ws=wb.create_sheet(scope+name)
                point=name=='资产负债表'
                stamp=f'2037年{month}月{day}日' if point else period
                ws.append([scope+name])
                ws.append(['编制单位：'+ISSUER,stamp,'单位：元'])
                ws.append(['项目',stamp,'2036年末' if point else f'2036年1-{month}月'])
                ws.append([account,6500,5000])
        wb.save(root/'all.xlsx')
        wb.close()
        note=Document()
        note.add_paragraph(ISSUER+period+'财务报表附注')
        note.add_paragraph('二、财务报表的编制基础')
        if assurance:
            note.add_paragraph('本公司'+period+'财务报表'+assurance+'。')
        note.save(root/'notes.docx')
        (root/'rule.md').write_text(RULE,encoding='utf-8')
        def period_set(m):
            stop=calendar.monthrange(2037,m)[1]
            return [dict(start='2037-01-01',end=f'2037-{m:02d}-{stop}',period_kind='interim',scope=s)
                    for s in ('consolidated','parent')]
        def digest(name):
            return hashlib.sha256((root/name).read_bytes()).hexdigest()
        before=period_set(previous)
        history=dict(role='historical',path='draft.docx',editing_baseline=True,sha256=digest('draft.docx'),
                     source_information=dict(issuer_name=ISSUER,relation='same_issuer',reporting_periods=before))
        data=dict(input_hash='5'*64,baseline_path='draft.docx',baseline_sha256=history['sha256'],
                  source_reporting_periods=before,target=dict(issuer_name=ISSUER,details=dict(target_reporting_periods=period_set(month))),
                  materials=[history,dict(role='financial',path='all.xlsx',sha256=digest('all.xlsx')),
                             dict(role='notes',path='notes.docx',sha256=digest('notes.docx'))],
                  knowledge=[dict(local_path='rule.md',sha256=digest('rule.md'))])
        (root/'input.json').write_text(json.dumps(data),encoding='utf-8')
        result=prepare(root)
        operations=json.loads((root/result['plan']).read_bytes())['operations']
        marked,clean=root/'marked.docx',root/'clean.docx'
        apply_protected_edits(root/'draft.docx',marked,clean,'QA',operations)
        self.assertEqual(verify_protected_edits(root/'draft.docx',marked,clean,'QA',operations)['status'],'passed')
        return root,clean,operations

    def test_equivalent_historical_assurance_rolls_at_the_original_location(self):
        for old in ('已审阅','经审阅','已审计'):
            with self.subTest(old=old):
                root,clean,ops=self.run_job([SOURCE.replace('已审阅',old)])
                current=[p.text for p in Document(clean).paragraphs]
                self.assertEqual([o['kind'] for o in ops if o['location']=='docx/p/3'],['replace'])
                self.assertTrue(current[3].startswith(ANNUAL+'2037年1-9月财务报表及同期财务报表附注。'))
                self.assertEqual(current[4],OPINION)
                self.assertTrue(verify(root,clean)['ok'])

    def test_clean_source_rolls_twice_and_uses_only_the_new_assurance(self):
        for former in ('未经审计，但已经审阅',''):
            with self.subTest(former=former):
                _,first,_=self.run_job([SOURCE],assurance=former)
                prior=[p.text for p in Document(first).paragraphs]
                self.assertIn('2037年1-9月财务报表及同期财务报表附注',prior[3])
                root,second,ops=self.run_job(first,previous=9,month=10,assurance='已审计，但未经审阅')
                new=[p.text for p in Document(second).paragraphs]
                self.assertEqual([o['kind'] for o in ops if o['location']=='docx/p/3'],['replace'])
                self.assertEqual(new[3],ANNUAL+'2037年1-10月财务报表及同期财务报表附注。该期财务报表已审计，未经审阅。')
                self.assertEqual(new[:3]+new[4:],prior[:3]+prior[4:])
                self.assertTrue(verify(root,second)['ok'])

    def test_two_current_source_sentences_with_the_same_basis_are_replaced_in_place(self):
        local=SOURCE.replace('本募集说明书','本节')
        root,clean,ops=self.run_job([SOURCE,local])
        text=[p.text for p in Document(clean).paragraphs]
        self.assertEqual([(o['location'],o['kind']) for o in ops if o['location'] in ('docx/p/3','docx/p/4')],
                         [('docx/p/3','replace'),('docx/p/4','replace')])
        self.assertEqual(len(text),7)
        self.assertEqual(text[3].replace('本募集说明书','本节'),text[4])
        self.assertIn('2037年1-9月',text[3])
        self.assertEqual(text[5],OPINION)
        self.assertTrue(verify(root,clean)['ok'])

    def test_independent_assurance_tail_with_additional_claims_remains_intact(self):
        source = ANNUAL+'2037年1-6月财务报表及同期财务报表附注。该期财务报表未经审计，已审阅。另有上期独立专项报告。'
        root,clean,ops=self.run_job([source])
        self.assertFalse(any(o['location']=='docx/p/3' and o['kind']=='replace' for o in ops))
        self.assertIn(source,[p.text for p in Document(clean).paragraphs])
        self.assertTrue(verify(root,clean)['ok'])

    def test_existing_source_pointers_rebind_the_original_issuer_status_in_the_same_section(self):
        body='财务报表及同期财务报表附注。该期财务报表未经审计，已审阅。'
        full=ANNUAL+'2037年1-9月'+body
        dated='发行人2037年1-9月财务数据取自发行人本期'+body
        for line in (full,dated,full.replace('年度经审计','年度已审计')):
            with self.subTest(line=line):
                original=SOURCE.replace('年度经审计','年度已审计') if '年度已审计' in line else SOURCE
                _,first,_=self.run_job([original],after_opinion=[line])
                self.assertIn('下文所述的2037年1-9月财务资料',[p.text for p in Document(first).paragraphs][3])
                root,second,ops=self.run_job(first,previous=9,month=10,assurance='已审计，但未经审阅')
                new=[p.text for p in Document(second).paragraphs]
                self.assertIn('2037年1-10月',new[3])
                self.assertEqual(new[4],OPINION)
                self.assertEqual(len(new),7)
                if line!=dated:
                    self.assertIn('下文所述的2037年1-10月财务资料',new[3])
                    self.assertIn('2037年1-10月财务报表',new[5])
                    self.assertIn('已审计，未经审阅',new[5])
                else:
                    self.assertIn('已审计，未经审阅',new[3])
                    self.assertEqual(new[5],dated)
                self.assertTrue(verify(root,second)['ok'])

    def test_missing_or_conflicting_sources_report_their_original_locations(self):
        missing=ANNUAL+'下文所述的2037年1-6月财务资料。'
        cases=[([missing],{'docx/p/3'}),([SOURCE,SOURCE.replace('2036年度','2035年度')],{'docx/p/3','docx/p/4'})]
        for originals,locations in cases:
            with self.subTest(originals=originals):
                root,clean,ops=self.run_job(originals)
                self.assertFalse(any(o['location'] in locations for o in ops))
                ledger=json.loads((root/OUT/'ledger.json').read_bytes())
                issues=[s for s in ledger['source_issues'] if s['reason'] in
                        ('ambiguous_interim_report_source','interim_source_pointer_not_resolved')]
                self.assertEqual({s['location'] for s in issues},locations)
                for issue in issues:
                    self.assertIn('draft.docx#'+issue['location'],issue['evidence'])
