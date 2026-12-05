import json
import tempfile
import unittest
from pathlib import Path
from urllib.parse import quote

from docx import Document
from openpyxl import Workbook

from bondbuddy_file_authoring import direct_obligations as ob
from bondbuddy_file_authoring.direct_protection import apply_protected_edits,verify_protected_edits
from test_direct_balance_change_disclosures import digest

ISSUER='合成清岑实业集团有限公司'
PROMISE='发行人以合并财务报表为主，并结合母公司财务报表进行财务分析，作出简明结论性意见。'
INTRO='发行人管理层结合公司本期合并财务报表，对财务状况和经营结果进行了如下分析：'
RULE='每个事实绑定发行主体、合并或母公司、期间、币种、单位和原件版本。\n更新合并/母公司分开，原始定位保留。\n区分计算结果与业务原因。'
NET='净利润'
CFO='经营活动产生的现金流量净额'
CFF='筹资活动产生的现金流量净额'
BORROW='取得借款收到的现金'
REPAY='偿还债务支付的现金'
VALUES={'合并':{NET:(150,110),CFO:(-70,90),CFF:(50,20),BORROW:(160,70),REPAY:(100,60)},
        '母公司':{NET:(-44,57),CFO:(-22,27),CFF:(25,0),BORROW:(80,40),REPAY:(50,10)}}


class ParentFlowAnalysis(unittest.TestCase):
    def job(self,*,parent_axis='上期金额',owner=ISSUER,promise=PROMISE,market_rule=RULE,period='2037年1-9月',
            omitted=(),parent_values=None,baseline=None,withdraw='',parent_unit='元',extra_note=(),parent_duplicates=False):
        area=tempfile.TemporaryDirectory()
        self.addCleanup(area.cleanup)
        root=Path(area.name)
        old=Document(baseline) if baseline else Document()
        if not baseline:
            for line in (ISSUER,'重大事项提示',promise,withdraw,'第五节 发行人财务情况','四、管理层讨论与分析',INTRO,'（一）资产结构与变动情况分析','发行人资产结构分析如下。'):
                if line:
                    old.add_paragraph(line)
        old.save(root/'base.docx')
        book=Workbook();book.remove(book.active)
        for scope in ('合并','母公司'):
            vals=parent_values if scope=='母公司' and parent_values else VALUES[scope]
            for topic,metrics in [('利润表',[NET]),('现金流量表',[CFO,CFF,BORROW,REPAY])]:
                ws=book.create_sheet(scope+topic)
                ws.append([ws.title])
                ws.append(['编制单位：'+(owner if scope=='母公司' else ISSUER),period if scope=='母公司' else '2037年1-9月','单位：'+(parent_unit if scope=='母公司' else '元')])
                ws.append(['项目','本期金额' if scope=='母公司' else '2037年1-9月',parent_axis if scope=='母公司' else '2036年1-9月'])
                for metric in metrics:
                    if scope=='母公司' and metric in omitted:continue
                    ws.append([metric,*vals[metric]])
                    if scope=='母公司' and parent_duplicates and metric==NET:ws.append([metric,9999,7777])
        book.save(root/'quarter.xlsx');book.close()
        note=Document()
        note.add_paragraph(ISSUER+'2037年1-9月财务报表附注')
        for s in extra_note:note.add_paragraph(s)
        note.save(root/'note.docx')
        (root/'rule.md').write_text(market_rule,encoding='utf-8')
        def period_row(day):return dict(end=day,start='2037-01-01',period_kind='interim',scope='consolidated')
        before=[period_row('2037-06-30')]
        mats=[dict(path=file,role=role,sha256=digest(root/file)) for file,role in
              [('base.docx','historical'),('quarter.xlsx','financial'),('note.docx','notes')]]
        mats[0]['source_information']=dict(issuer_name=ISSUER,relation='same_issuer',reporting_periods=before)
        data=dict(materials=mats,input_hash='3'*64,baseline_path='base.docx',baseline_sha256=mats[0]['sha256'],
                  source_reporting_periods=before,knowledge=[dict(local_path='rule.md',sha256=digest(root/'rule.md'))],
                  target=dict(market='sse',offering='private',issuer_name=ISSUER,details=dict(target_reporting_periods=[period_row('2037-09-30')])))
        (root/'input.json').write_text(json.dumps(data),encoding='utf-8')
        info=ob.prepare(root)
        ops=json.loads((root/info['plan']).read_bytes())['operations']
        fields=[i for i in json.loads((root/info['ledger']).read_bytes())['obligations'] if i['kind']=='parent_flow_analysis']
        marked,clean=root/'marked.docx',root/'clean.docx'
        apply_protected_edits(root/'base.docx',marked,clean,'QA',ops)
        self.assertEqual(verify_protected_edits(root/'base.docx',marked,clean,'QA',ops)['status'],'passed')
        result=ob.verify(root,clean)
        if fields:self.assertFalse(any(i.get('kind')=='parent_flow_analysis' for i in result['issues']),result['issues'])
        return root,clean,fields,ops,result

    def test_scoped_conclusion_reads_signed_actuals_and_keeps_unbound_parent_comparator_open(self):
        _,clean,fields,ops,result=self.job()
        self.assertEqual(len(fields),3)
        lines=[p.text for p in Document(clean).paragraphs]
        start=lines.index(INTRO)+1
        self.assertEqual(set(lines[start:start+3]),{i['expected'] for i in fields})
        facts=''.join(lines[start:start+3])
        for claim in ('合并','母公司','盈利','亏损','经营活动','筹资活动','取得借款','偿还债务','净流出','净流入','上期金额','待核实'):
            self.assertIn(claim,facts)
        for literal in ('150.00元','44.00元','70.00元','22.00元','50.00元','25.00元','160.00元','100.00元','80.00元'):
            self.assertIn(literal,facts)
        self.assertIn('“上期金额”列示盈利57.00元',facts)
        self.assertNotIn('上年同期盈利57.00元',facts)
        self.assertIn('较该栏数值减少101.00元',facts)
        for i in fields:
            self.assertTrue(any(x.startswith('rule.md#') for x in i['evidence']))
            self.assertTrue(any(x['id']==i['id'] and '上期金额' in x['disclosure'] for x in result['pending']))
        _,same,repeat,later,_=self.job(baseline=clean)
        self.assertEqual([p.text for p in Document(same).paragraphs],lines)
        self.assertTrue(all(i['status']=='unchanged' for i in repeat))
        self.assertFalse(any(o['obligation_id'] in {i['id'] for i in repeat} for o in later))

    def test_current_commitment_entity_period_and_duplicate_cells_limit_what_can_be_claimed(self):
        for arg in (dict(promise='本次仅使用合并报表。'),dict(market_rule='缺少相应依据。'),
                    dict(withdraw='上述结合母公司报表分析的安排已撤回。')):
            with self.subTest(arg=arg):self.assertEqual(self.job(**arg)[2],[])
        for arg in (dict(owner='合成关联投资有限公司'),dict(period='2037年7-9月'),dict(parent_duplicates=True),
                    dict(omitted=(NET,))):
            with self.subTest(arg=arg):
                _,_,fields,_,result=self.job(**arg)
                self.assertEqual(len(fields),3)
                profit=next(i for i in fields if '净利润' in i['expected'])
                self.assertIn('150.00元',profit['expected'])
                self.assertNotIn('44.00元',profit['expected'])
                self.assertIn('待核',profit['gap_summary'])

    def test_explicit_matched_period_permits_sign_transitions_and_zero_without_division(self):
        _,_,items,_,_=self.job(parent_axis='2036年1-9月')
        self.assertEqual(len(items),3)
        text=''.join(i['expected'] for i in items)
        self.assertIn('57.00元',text)
        self.assertIn('上年同期',text)
        self.assertIn('0.00元',text)
        self.assertNotIn('%',text)
        self.assertNotIn('上期金额',text)

    def test_comparison_draws_explicit_conclusions_and_quotes_only_a_current_two_scope_cause(self):
        source='2037年1-9月，发行人合并口径与母公司单体的净利润存在差异，主要原因系子公司履行新增合同并确认收入。'
        _,_,items,_,_=self.job(extra_note=(source,))
        profit=next(i for i in items if i['account']==NET)
        self.assertIn('合并层面盈利，母公司单体亏损',profit['expected'])
        self.assertIn('履行新增合同',profit['expected'])
        self.assertNotIn('具体业务原因待核实',profit['gap_summary'])
        operating=next(i for i in items if i['account']==CFO)
        self.assertIn('两种口径均为净流出',operating['expected'])
        finance=next(i for i in items if i['account']==CFF)
        self.assertIn('经营活动净流出、筹资活动净流入',finance['expected'])
        for bad in ((source.replace('2037年1-9月','2036年1-9月'),),(source.replace('发行人合并口径','担保人合并口径'),),
                    (source,'上述净利润差异原因说明已撤回。'),(source.replace('主要原因系','可能原因系'),)):
            with self.subTest(bad=bad):
                item=next(i for i in self.job(extra_note=bad)[2] if i['account']==NET)
                self.assertNotIn('履行新增合同',item['expected'])
                self.assertIn('具体业务原因待核实',item['gap_summary'])

    def test_examples_are_excluded_and_report_gaps_quote_the_actual_comparative_header(self):
        self.assertEqual(self.job(promise='示例：'+PROMISE)[2],[])
        _,_,items,_,_=self.job(parent_axis='上期发生额',withdraw='上述结合母公司报表分析的安排未撤回。')
        self.assertEqual(len(items),3)
        self.assertTrue(all('上期发生额' in i['gap_summary'] and '上期金额' not in i['gap_summary'] for i in items))
        source='2037年1-9月，发行人合并口径与母公司单体的净利润存在差异，主要原因系子公司履行新增合同并确认收入。'
        output=self.job(extra_note=('八、分析示例',source))[2]
        self.assertNotIn('履行新增合同',''.join(i['expected'] for i in output))
        corrected=self.job(extra_note=(source,'上述净利润差异说明已更正，现有资料不足以确认原因。'))[2]
        self.assertNotIn('履行新增合同',''.join(i['expected'] for i in corrected))
        affirmed=self.job(extra_note=(source,'上述净利润差异原因说明未予撤回。'))[2]
        self.assertIn('履行新增合同',''.join(i['expected'] for i in affirmed))

    def test_relative_raw_amounts_and_coordinates_remain_separate_from_year_on_year(self):
        _,_,items,_,_=self.job(parent_axis='上期发生额')
        by_key={i['account']:i for i in items}
        for key,amount,difference in ((NET,'盈利57.00元','减少101.00元'),(CFO,'净流入27.00元','减少49.00元'),(CFF,'金额为0.00元','增加25.00元')):
            with self.subTest(key=key):
                item=by_key[key]
                self.assertIn('“上期发生额”列示'+amount,item['expected'])
                self.assertIn('较该栏数值'+difference,item['expected'])
                self.assertNotIn('上年同期'+amount,item['expected'])
                self.assertIn('上期发生额',item['gap_summary'])
                sheet='母公司利润表' if key==NET else '母公司现金流量表'
                address='C5' if key==CFF else 'C4'
                self.assertIn('quarter.xlsx#xlsx/'+quote(sheet,safe='')+'/'+address,item['evidence'])
        finance=by_key[CFF]['expected']
        self.assertIn('“上期发生额”列示40.00元',finance)
        self.assertIn('“上期发生额”列示10.00元',finance)
        prefix='quarter.xlsx#xlsx/'+quote('母公司现金流量表',safe='')+'/'
        self.assertTrue({prefix+'C6',prefix+'C7'}<=set(by_key[CFF]['evidence']))
