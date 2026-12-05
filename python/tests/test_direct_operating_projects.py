import hashlib
import json
import unittest

from docx import Document

from bondbuddy_file_authoring import direct_obligations as ob, direct_protection
from test_direct_component_share import ISSUER, grid


RULE = '上交所3.6.7要求对收入或毛利润占比20%以上板块等披露运营信息。'
REFERENCE = '- [sse-application-2023 / P00184](../../sources/sse-application-2023.md#p00184)'
SEGMENT = '管廊建设业务'
TITLE = '表六 发行人2031年1-6月' + SEGMENT + '主要在建项目情况'


class OperatingProjectUpdate(unittest.TestCase):
    def test_share_uses_the_named_denominator_and_either_reportable_period(self):
        from decimal import Decimal as D
        from types import SimpleNamespace
        from bondbuddy_file_authoring.direct_operating_projects import major_segments
        def record(path,metric,latest,annual):
            def sample(v):
                return dict(value=D(v),unit='元',refs=('evidence',))
            return dict(issuer=ISSUER,scope='consolidated',kind='flow',path=path,field=metric,
                        before='2031-06-30',end='2031-09-30',source_identity=('base','notes'),
                        current=sample(latest),history={'2030-12-31':sample(annual)},row_refs=('original',))
        def present(metric,main,company,segment):
            product=SimpleNamespace(segment_disclosure_records=[
                record(('主营业务',),metric,*main),record(('合计',),metric,*company),
                record(('主营业务',SEGMENT),metric,*segment)])
            return bool(major_segments(product,D(20)))
        self.assertTrue(present('收入',(60,60),(100,100),(2,12)))
        self.assertFalse(present('毛利润',(60,60),(100,100),(12,12)))
        self.assertTrue(present('毛利润',(60,60),(100,100),(20,12)))
        self.assertFalse(present('毛利润',(60,60),(0,-5),(20,12)))

    def job(self, threshold=20, target='sse', caption=TITLE, detail=None, note_rule=REFERENCE, workbook_ledger=None,
            second_project=False):
        from test_direct_income_schedules import IncomeSchedules
        setup = IncomeSchedules()
        setup.setUp()
        self.addCleanup(setup.doCleanups)
        setup.build()
        root = setup.root
        data = json.loads((root / 'input.json').read_bytes())
        data['target']['market'] = target
        base = Document(root/'base.docx')
        base.add_paragraph('第四节 发行人基本情况')
        base.add_paragraph('五、发行人主营业务情况')
        base.add_paragraph('发行人营业收入构成')
        base.add_paragraph('单位：万元')
        grid(base,[['项目','2031年1-6月','2030年度','2029年度'],['主营业务','40.00','80.00','96.00'],
                   ['其中：'+SEGMENT,'10.00','20.00','24.00'],['养护业务','30.00','60.00','72.00'],
                   ['其他业务','10.00','20.00','24.00'],['合计','50.00','100.00','120.00']])
        base.add_paragraph('（一）'+SEGMENT)
        base.add_paragraph(caption)
        base.add_paragraph('单位：万元')
        grid(base,[['项目名称','已投资','已回款','建设期间','是否签订协议'],
                   ['林港改造项目','8','3','2030-2032','是'],
                   *([['东港改造项目','5','1','2030-2032','是']] if second_project else []),
                   ['合计','13' if second_project else '8','4' if second_project else '3','','']])
        base.save(root/'base.docx')
        note = Document(root/'note.docx')
        note.add_paragraph('（四）营业收入和营业成本')
        head=['项目','本期金额营业收入','本期金额营业成本','上期金额营业收入','上期金额营业成本']
        grid(note,[head,['主营业务','64','40','56','36'],['其他业务','16','8','14','9'],['合计','80','48','70','45']])
        note.add_paragraph('主营业务收入和成本（分产品）')
        grid(note,[['产品名称',*head[1:]],[SEGMENT,'16','8','14','9'],
                   ['养护业务','48','32','42','27'],['合计','64','40','56','36']])
        if detail:
            note.add_paragraph('六、项目运营资料')
            for text in detail:
                note.add_paragraph(text)
        note.save(root/'note.docx')
        if workbook_ledger:
            from openpyxl import load_workbook
            book=load_workbook(root/'quarter.xlsx')
            sheet=book.create_sheet('项目台账')
            for row in workbook_ledger:
                sheet.append(row)
            book.save(root/'quarter.xlsx')
            book.close()
        digest=lambda name:hashlib.sha256((root/name).read_bytes()).hexdigest()
        for material in data['materials']:
            material['sha256']=digest(material['path'])
        data['baseline_sha256']=digest('base.docx')
        (root/'rule.md').write_text(RULE.replace('20%',str(threshold)+'%')+'\n'+note_rule,encoding='utf-8')
        data['knowledge']=[dict(path='knowledge/sse-private.md',local_path='rule.md',sha256=digest('rule.md'))]
        (root/'input.json').write_text(json.dumps(data),encoding='utf-8')
        result=ob.prepare(root)
        ledger=json.loads((root/result['ledger']).read_bytes())['obligations']
        ops=json.loads((root/result['plan']).read_bytes())['operations']
        return root,[o for o in ledger if o['kind']=='operating_project_disclosure'],ops

    def test_explicit_major_segment_gets_current_project_evidence_limit_at_historical_schedule(self):
        root,items,ops=self.job()
        self.assertEqual(len(items),1)
        item,=items
        self.assertEqual(item['old'],TITLE)
        text=item['expected']
        for word in (SEGMENT,'2031年9月末','2031年1-6月','已投资','已回款','项目台账'):
            self.assertIn(word,text)
        self.assertEqual(text,item['gap_summary'])
        self.assertTrue(any(ref.startswith('note.docx#') for ref in item['evidence']))
        self.assertTrue(any(ref.startswith('quarter.xlsx#') for ref in item['evidence']))
        direct_protection.apply_protected_edits(root/'base.docx',root/'marked.docx',root/'clean.docx','QA',ops)
        self.assertEqual(direct_protection.verify_protected_edits(root/'base.docx',root/'marked.docx',root/'clean.docx','QA',ops)['status'],'passed')
        self.assertTrue(ob.verify(root,root/'clean.docx')['ok'])

    def test_knowledge_threshold_market_and_owner_restrict_new_disclosure(self):
        for opts in ({'threshold':30},{'target':'szse'},{'note_rule':''},
                     {'caption':TITLE.replace('发行人','担保人')}):
            with self.subTest(opts=opts):
                self.assertEqual(self.job(**opts)[1],[])

    def test_only_current_same_project_details_can_resolve_their_own_fields(self):
        prefix='项目台账：截至2031年9月末，'
        for line,confirmed in ((prefix+'林港改造项目累计已投资13万元，已回款6万元。',('13万元','6万元')),
                               (prefix+'林港改造项目累计已投资13万元。',('13万元',)),
                               (prefix+'东湖建设项目累计已投资13万元。',()),
                               (prefix.replace('9月','6月')+'林港改造项目累计已投资13万元。',()),
                               (prefix+'第三方林港改造项目累计已投资13万元。',()),
                               (prefix+'林港改造项目预计已投资13万元。',())):
            with self.subTest(line=line):
                root,items,ops=self.job(detail=[line])
                self.assertEqual(len(items),1)
                item,=items
                self.assertEqual(item['expected'],item['gap_summary'])
                for value in ('13万元','6万元'):
                    self.assertEqual(value in item['expected'],value in confirmed)
                self.assertIn('建设进度',item['expected'])
                direct_protection.apply_protected_edits(root/'base.docx',root/'marked.docx',root/'clean.docx','QA',ops)
                self.assertTrue(ob.verify(root,root/'clean.docx')['ok'])

    def test_cost_note_binds_the_named_budget_and_keeps_carrying_values_separate_from_progress(self):
        from decimal import Decimal as D
        from bondbuddy_file_authoring.direct_operating_projects import matched_costs
        history=[['项目名称','性质','计划总投资额','截至2031年6月末已投资额'],
                 ['东区管线','政府代建','100.00','18.01'], ['东区管线','政府代建','200.00','42.00'],
                 ['南区管线','政府代建','-','2.00'],['合计','','300.00','62.01']]
        source={('东区管线',D(1000000)):(D(180150),D(170000)),
                ('东区管线',D(2000000)):(D(440000),D(400000)),
                ('南区管线',None):(D(21500),D(20100)),('西区管线',None):(D(13000),None)}
        self.assertEqual(matched_costs(history,'万元',source), (3,D(641650)))
        self.assertIsNone(matched_costs(history,'元',source))
        self.assertIsNone(matched_costs(history,'万元',{**source,('南区管线',None):(None,D(20100))}))
        history[2]=history[1][:]
        self.assertIsNone(matched_costs(history,'万元',source))

    def test_partial_workbook_ledger_attests_only_its_dated_issuer_project_field(self):
        for owner,date,name,wanted in ((ISSUER,'2031年9月末','林港改造项目',True),
                (ISSUER,'2031年6月末','林港改造项目',False),
                ('合成松溪有限公司','2031年9月末','林港改造项目',False),
                (ISSUER,'2031年9月末','其他项目',False)):
            with self.subTest(owner=owner,date=date,name=name):
                root,items,ops=self.job(workbook_ledger=[
                    ['项目台账'],['编制单位：'+owner,date,'单位：万元'],['项目名称','已投资'],[name,17]])
                item,=items
                self.assertEqual('17万元' in item['expected'],wanted)
                self.assertIn('建设进度',item['gap_summary'])
                if wanted:
                    self.assertTrue(any(ref.endswith('/B4') and 'xlsx/' in ref for ref in item['evidence']))

    def test_examples_foreign_ledgers_and_withdrawn_fields_cannot_supply_a_current_project_amount(self):
        line='项目台账：截至2031年9月末，林港改造项目累计已投资13万元。'
        for details in (['以下是示例模板，各行数据仅供演示。',line],
                        ['项目台账编制单位：合成外部科技有限公司。',line],
                        [line,'上述林港改造项目的投资数据已撤回，实际金额待核实。']):
            with self.subTest(details=details):
                root,items,ops=self.job(detail=details)
                item,=items
                direct_protection.apply_protected_edits(root/'base.docx',root/'marked.docx',root/'clean.docx','QA',ops)
                self.assertTrue(ob.verify(root,root/'clean.docx')['ok'])
                self.assertNotIn('13万元',item['gap_summary'])
                self.assertIn('已投资',item['expected'])
        _,items,_=self.job(detail=[line],workbook_ledger=[['项目台账'],['编制单位：'+ISSUER,'2031年9月末','单位：元'],
                                                      ['项目名称','已投资'],['林港改造项目',130000]])
        item,=items
        self.assertIn('13万元',item['expected'])
        self.assertNotIn('存在差异',item['gap_summary'])

    def test_whole_ledger_withdrawal_and_named_withdrawal_have_different_scopes(self):
        prefix='项目台账：截至2031年9月末，'
        history=[prefix+'林港改造项目累计已投资13万元。',prefix+'东港改造项目累计已投资22万元。']
        for notice,expected in (('上述项目台账所有记录均已作废，投资数据请勿使用。',(False,False)),
                                ('上述东港改造项目的投资数据已撤回。',(True,False)),
                                ('上述项目台账所有记录均未被撤回。',(True,True))):
            with self.subTest(notice=notice):
                root,entries,ops=self.job(detail=[*history,notice],second_project=True)
                item,=entries
                direct_protection.apply_protected_edits(root/'base.docx',root/'marked.docx',root/'clean.docx','QA',ops)
                self.assertTrue(ob.verify(root,root/'clean.docx')['ok'])
                self.assertEqual(tuple(k in item['expected'] for k in ('13万元','22万元')),expected)
                self.assertEqual(item['expected'],item['gap_summary'])
