import hashlib
import json
import tempfile
import unittest
from pathlib import Path

from docx import Document
from openpyxl import Workbook

from bondbuddy_file_authoring.direct_obligations import prepare, verify
from bondbuddy_file_authoring.direct_protection import apply_protected_edits, verify_protected_edits
from test_direct_balance_change_disclosures import RULE, grid


ISSUER='合成报表集团有限公司'
CASH='经营活动产生的现金流量净额'


class FlowChanges(unittest.TestCase):
    def job(self, *, compare='2030年1-9月', scope='合并', rule=RULE, other_owner=False,
            previous=1000, current=1300, note_owner=ISSUER, existing='', withdrawn=False, cause='', details=True,
            note_item='管理费用'):
        temp=tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root=Path(temp.name)
        d=Document()
        d.add_paragraph(ISSUER)
        d.add_paragraph('除特别说明外，财务数据均为合并口径。')
        for title,rows in [('利润表',[['管理费用','5.00','9.00'],['净利润','4.00','7.00']]),
                           ('现金流量表',[[CASH,'1.00','3.00']])]:
            d.add_paragraph('发行人合并'+title)
            d.add_paragraph('单位：万元')
            grid(d,[['项目','2031年1-6月','2030年度'],*rows])
        d.add_paragraph('一、'+('担保人' if other_owner else '')+'盈利能力分析')
        d.add_paragraph('报告期内，发行人盈利能力指标如下：')
        if existing:
            d.add_paragraph(existing)
        d.add_paragraph('二、'+('担保人' if other_owner else '')+'现金流量分析')
        d.add_paragraph('报告期内，发行人现金流量指标如下：')
        d.save(root/'base.docx')
        book=Workbook();book.remove(book.active)
        for title,rows in [('利润表',[['管理费用',current,previous],['净利润',900,800]]),
                           ('现金流量表',[['一、经营活动产生的现金流量：','',''],
                                 ['经营活动现金流入小计',7200,6000],['经营活动现金流出小计',8000,5400],
                                 [CASH,-800,600]])]:
            sheet=book.create_sheet(scope+title)
            for row in [[sheet.title],['编制单位：'+ISSUER,'2031年1-9月','单位：元'],
                        ['项目','2031年1-9月',compare],*rows]:
                sheet.append(row)
        book.save(root/'book.xlsx')
        book.close()
        d=Document(); d.add_paragraph(note_owner+'2031年1-9月财务报表附注')
        d.add_paragraph('五、合并财务报表项目附注')
        d.add_paragraph('金额单位为人民币元。'); d.add_paragraph('（一）'+note_item)
        if details:
            grid(d,[['项目','本期金额','上期金额'],['职工薪酬','900','500'],['办公费','400','500'],
                    ['合计','1300','1000']])
        if withdrawn:
            d.add_paragraph('本表为管理层预测数据。')
        if cause:
            d.add_paragraph(cause)
        d.save(root/'note.docx')
        (root/'rule.md').write_text(rule,encoding='utf-8')
        def digest(path):
            return hashlib.sha256((root/path).read_bytes()).hexdigest()
        mats=[dict(path=file,role=role,sha256=digest(file)) for file,role in
              [('base.docx','historical'),('book.xlsx','financial'),('note.docx','notes')]]
        old=[dict(scope='consolidated',end='2031-06-30')]
        mats[0]['source_information']=dict(issuer_name=ISSUER,relation='same_issuer',reporting_periods=old)
        data=dict(materials=mats,input_hash='9'*64,baseline_path='base.docx',baseline_sha256=digest('base.docx'),
                  source_reporting_periods=old,knowledge=[dict(local_path='rule.md',path='rule.md',sha256=digest('rule.md'))],
                  target=dict(market='sse',offering='private',issuer_name=ISSUER,details=dict(
                      target_reporting_periods=[dict(scope='consolidated',end='2031-09-30')])))
        (root/'input.json').write_text(json.dumps(data),encoding='utf-8')
        info=prepare(root)
        plan=json.loads((root/info['plan']).read_bytes())['operations']
        items=json.loads((root/info['ledger']).read_bytes())['obligations']
        tracked,clean=root/'revision.docx',root/'clean.docx'
        apply_protected_edits(root/'base.docx',tracked,clean,'QA',plan)
        self.assertEqual(verify_protected_edits(root/'base.docx',tracked,clean,'QA',plan)['status'],'passed')
        check=verify(root,clean)
        flow=[x for x in items if x['kind']=='flow_change_analysis']
        self.assertFalse(any(i.get('id') in {f['id'] for f in flow} for i in check['issues']))
        return {x['account']:x for x in flow},check

    def test_comparable_flow_uses_workbook_and_reconciled_components_at_original_section(self):
        found,check=self.job()
        manage,cash=found['管理费用'],found[CASH]
        for marker in ('2031年1-9月','上年同期','30.00%','职工薪酬'):
            self.assertIn(marker,manage['expected'])
        self.assertIn('盈利能力',manage['old'])
        for marker in ('由正转负','600.00元','800.00元','现金流入','现金流出'):
            self.assertIn(marker,cash['expected'])
        self.assertIn('现金流量',cash['old'])
        self.assertTrue(any(x.startswith('note.docx#docx/t/') for x in manage['evidence']))
        self.assertTrue(any(i.get('id')==cash['id'] and CASH in i['disclosure'] for i in check['pending']))
        again,_=self.job(existing=manage['expected'])
        self.assertEqual(again['管理费用']['status'],'unchanged')

    def test_explicit_equivalent_periods_owner_rule_and_threshold(self):
        for options in (dict(compare='2030年度'),dict(compare='上期金额'),dict(scope='母公司'),
                        dict(other_owner=True),dict(rule='按实际情况补充财务分析。'),
                        dict(compare='2030年1-9月（仅三季度单季）'),dict(compare='2030年1-9月（同期数已作废）')):
            with self.subTest(options=options):
                self.assertEqual(self.job(**options)[0],{})
        for options in (dict(current=1299.99),dict(rule=RULE.replace('变化幅度30%以上','变化幅度超过30%'))):
            with self.subTest(options=options):
                self.assertNotIn('管理费用',self.job(**options)[0])
        self.assertIn('管理费用',self.job(compare='2030年1-9月（累计金额）')[0])

    def test_negative_or_zero_base_and_unsupported_reasons(self):
        for options in (dict(previous=0),dict(previous=-1000,current=-1500),
                        dict(note_owner='别家合成公司'),dict(withdrawn=True)):
            with self.subTest(options=options):
                item=self.job(**options)[0]['管理费用']
                self.assertNotIn('职工薪酬',item['expected'])
                self.assertIn('待核实',item['gap_summary'])
                if options.get('previous',1)<=0:
                    self.assertNotIn('%',item['expected'])

    def test_only_a_comparable_confirmed_transaction_resolves_the_business_reason(self):
        source='本期管理费用较上年同期增加，主要原因系本期交付新建办公楼并支付物业服务费所致。'
        item=self.job(cause=source)[0]['管理费用']
        self.assertIn('支付物业服务费',item['expected'])
        self.assertTrue(item['business_reason_supported'])
        self.assertFalse(item['disclosed_gap'])
        for invalid in (source.replace('上年同期','上年末'),source.replace('增加','下降'),
                        source.replace('本期交付','可能交付'),source+'上述原因说明已撤回，实际驱动仍待核实。'):
            with self.subTest(invalid=invalid):
                item=self.job(cause=invalid)[0]['管理费用']
                self.assertNotIn('物业服务费',item['expected'])
                self.assertTrue(item['disclosed_gap'])
        self.assertIn('物业服务费',self.job(cause=source,details=False)[0]['管理费用']['expected'])
        cash='本期'+CASH+'同比下降，主要原因系本期集中支付已验收项目工程款所致。'
        self.assertIn('支付已验收项目',self.job(cause=cash,details=False,note_item='现金流量表补充资料')[0][CASH]['expected'])
