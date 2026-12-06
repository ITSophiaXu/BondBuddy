"""Exercise source-bound rolling financial series through the public prepare and verification path."""
import hashlib
import json
import tempfile
import unittest
from pathlib import Path

from docx import Document
from openpyxl import Workbook

from bondbuddy_file_authoring.direct_obligations import prepare, verify
from bondbuddy_file_authoring.direct_protection import apply_protected_edits
from test_direct_component_share import grid


class RollingPeriodProbe(unittest.TestCase):
    def test_inception_can_explain_only_a_fixed_year_before_the_business_started(self):
        from bondbuddy_file_authoring.direct_rolling_disclosures import under_inception
        days=['2029-12-31','2030-12-31','2031-06-30']
        series=dict(path=('生产业务',),before=days[-1],history={d:dict(value=v) for d,v in zip(days,[None,25,30])})
        samples=[(d,str(v),'万元') for d,v in zip(days,[0,25,30])]
        self.assertEqual(list(under_inception(series,samples,'生产业务','2030')[0]['history']),days[1:])
        self.assertIsNone(under_inception(series,samples,'生产业务','2029'))
        self.assertIsNone(under_inception(series,samples,'其他业务','2030'))
        self.assertIsNone(under_inception(series,[(days[0],'1','万元'),*samples[1:]],'生产业务','2030'))
        series['history'][days[-1]]['value']=None
        self.assertIsNone(under_inception(series,samples,'生产业务','2030'))

    def job(self, paragraphs):
        area=tempfile.TemporaryDirectory()
        self.addCleanup(area.cleanup)
        root=self.root=Path(area.name)
        issuer='合成清岚实业有限公司'
        doc=Document()
        doc.add_paragraph(issuer)
        doc.add_paragraph('除明确说明外，本募集说明书中的财务数据均为合并口径。')
        self.locations=[]
        for paragraph in paragraphs:
            p=doc.add_paragraph(paragraph)
            self.locations.append('docx/p/'+str(list(doc.element.body).index(p._p)))
        book=Workbook()
        book.remove(book.active)
        for name,old,prior,current,rows in [
                ('合并现金流量表','2031年1-6月',['2030年度','2029年度'],'2031年1-9月',
                 [('筹资活动产生的现金流量净额',30,20,10,-8),('经营活动产生的现金流量净额',40,36,19,49)]),
                ('合并资产负债表','2031年6月末',['2030年末','2029年末'],'2031年9月末',
                 [('负债合计',125,100,80,150),('流动负债合计',50,30,20,90),('应付债券',12,9,7,18)])]:
            doc.add_paragraph('发行人'+name)
            doc.add_paragraph('单位：万元')
            grid(doc,[['项目',old,*prior],*[[k,b,c,d] for k,b,c,d,_ in rows]])
            sheet=book.create_sheet(name)
            for record in [[name],['编制单位：'+issuer,current,'单位：元'],
                           ['项目',*(['期末余额','年初余额'] if '资产负债' in name else ['本期金额','上期金额'])],
                           *[[k,end*10000,c*10000] for k,_,c,_,end in rows]]:
                sheet.append(record)
        mats=[]
        for file,role,obj in [('origin.docx','historical',doc),('data.xlsx','interimFinancial',book)]:
            obj.save(root/file)
            mats.append(dict(path=file,role=role,sha256=hashlib.sha256((root/file).read_bytes()).hexdigest()))
        before=[dict(end=d,scope='consolidated') for d in ('2029-12-31','2030-12-31','2031-06-30')]
        after=[*before[:-1],dict(end='2031-09-30',scope='consolidated')]
        mats[0].update(editing_baseline=True,source_information=dict(issuer_name=issuer,relation='same_issuer',reporting_periods=before))
        data=dict(input_hash='9'*64,baseline_path='origin.docx',baseline_sha256=mats[0]['sha256'],materials=mats,
                  source_reporting_periods=before,target=dict(issuer_name=issuer,details=dict(target_reporting_periods=after)))
        (root/'input.json').write_text(json.dumps(data),encoding='utf-8')
        paths=prepare(root)
        self.ledger=json.loads((root/paths['ledger']).read_bytes())['obligations']
        self.ops=json.loads((root/paths['plan']).read_bytes())['operations']
        return {op['location']:op['new'] for op in self.ops if op['kind']=='replace'}

    def test_same_financing_fact_in_two_sections_preserves_their_fixed_contracts(self):
        old='最近两年及一期，发行人筹资活动产生的现金流量净额分别为10.00万元、20.00万元和30.00万元。'
        fixed='2030年度，发行人依照原协议按时偿还本息。'
        cells=self.job([old,old+fixed])
        for loc,tail in zip(self.locations,['',fixed]):
            self.assertEqual(cells.get(loc),old.replace('30.00','-8.00')+tail)
        apply_protected_edits(self.root/'origin.docx',self.root/'tracked.docx',self.root/'clean.docx','Synthetic QA',self.ops)
        self.assertTrue(verify(self.root,'clean.docx')['ok'])

    def test_dated_relative_balance_does_not_request_its_proven_period_again(self):
        balances=('最近两年及一期末，发行人流动负债分别为20.00万元、30.00万元和50.00万元，'
                  '占负债总额的比例分别为25.00%、30.00%和40.00%。')
        sibling='截至2031年6月末，发行人应付债券为12.00万元，发行人受限流动负债为2万元。'
        cells=self.job([balances+sibling])
        loc,=self.locations
        self.assertIn('90.00万元',cells[loc])
        self.assertIn('60.00%',cells[loc])
        additions=''.join(o['new'] for o in self.ops if o['location']==loc and o['kind']=='insert_after')
        self.assertNotIn('流动负债为90.00万元',additions)
        self.assertNotIn('流动负债占负债合计比例为60.00%',additions)
        questions=[q for o in self.ledger if o['location']==loc for q in o.get('business_questions',[]) if q['label']=='流动负债']
        self.assertEqual([(q['reason'],q['periods']) for q in questions],[('narrower_measure',['2031-09-30'])])
        self.assertIn('受限流动负债',questions[0]['disclosure'])

    def test_percentages_and_amounts_reconcile_independently_at_the_rolling_column(self):
        old=('最近两年及一期末，发行人负债总额分别为80.00万元、100.00万元和125.00万元。'
             '其中流动负债分别为20.00万元、30.00万元和50.00万元，占负债总额的比例分别为25.00%、30.00%和40.00%。')
        cells=self.job([old])
        self.assertEqual(cells.get(self.locations[0]),old.replace('125.00','150.00').replace('50.00万元，占','90.00万元，占').replace('40.00%','60.00%'))

    def test_quoted_forecast_or_wrong_issuer_keeps_original(self):
        fixed='最近两年及一期，发行人筹资活动产生的现金流量净额分别为10.00万元、20.00万元和30.00万元。'
        cells=self.job([fixed.replace('发行人','担保人'),fixed.replace('发行人','预计发行人'),
                        fixed.replace('20.00万元','12.00万元'),'前次发行文件记载：“'+fixed+'”'])
        self.assertFalse(any(loc in cells for loc in self.locations))

    def test_explicit_flow_dates_roll_with_the_corresponding_amount_only(self):
        fixed='2030年度，公司按规定办理相关手续。'
        sentence='2029年度、2030年和2031年1-6月，发行人分别实现筹资活动产生的现金流量净额为10.00万元、20.00万元和30.00万元。'
        old='远山有限公司负责项目协调，'+sentence+fixed
        excluded=['前次发行文件记载：“'+sentence+'”',sentence.replace('2030年和','2028年和'),
                  sentence.replace('发行人分别','担保人分别'),sentence.replace('2031年1-6月','2031年6月末')]
        cells=self.job([old,*excluded])
        self.assertEqual(cells.get(self.locations[0]),old.replace('1-6月','1-9月').replace('30.00万元','-8.00万元'))
        self.assertTrue(all(loc not in cells for loc in self.locations[1:]))

    def test_an_unproved_dependent_share_keeps_the_historical_percent_period(self):
        old=('最近两年及一期末，发行人流动负债分别为20.00万元、30.00万元和50.00万元，'
             '占负债总额的比例分别为25.00%、30.00%和99.00%。')
        cells=self.job([old])
        result=cells.get(self.locations[0],'')
        self.assertIn('90.00万元',result)
        self.assertIn('2031年6月',result)
        self.assertIn('25.00%、30.00%和99.00%',result)
        apply_protected_edits(self.root/'origin.docx',self.root/'tracked.docx',self.root/'clean.docx','Synthetic QA',self.ops)
        self.assertIn(result,[p.text for p in Document(self.root/'clean.docx').paragraphs])

    def test_named_asset_part_and_denominator_inherit_only_a_verified_issuer(self):
        phrase=('最近两年及一期末，发行人的负债中以流动负债为主，分别为20.00万元、30.00万元和50.00万元，'
                '分别占当期期末负债总额的25.00%、30.00%和40.00%。')
        external=phrase.replace('发行人的','海野有限公司的')
        cells=self.job([phrase,external])
        self.assertEqual(cells.get(self.locations[0]),phrase.replace('50.00万元','90.00万元').replace('40.00%','60.00%'))
        self.assertNotIn(self.locations[1],cells)

    def test_external_subject_does_not_reset_at_an_unqualified_window(self):
        relative='最近两年及一期末，流动负债分别为20.00万元、30.00万元和50.00万元。'
        other='下列资料属于担保人。'
        named=relative.replace('流动负债','发行人流动负债')
        cells=self.job([other+relative,other+named])
        self.assertNotIn(self.locations[0],cells)
        self.assertEqual(cells.get(self.locations[1]),other+named.replace('50.00','90.00'))

    def test_explicit_period_needs_every_dependent_quantitative_clause(self):
        header='2029年度、2030年和2031年1-6月，'
        ready='发行人分别实现筹资活动产生的现金流量净额为10.00万元、20.00万元和30.00万元'
        cells=self.job([header+ready+'，其中分别偿还借款1.00万元、2.00万元和3.00万元。',
                        header+ready+'，资金用途如下，其中分别偿还借款1.00万元、2.00万元和3.00万元。',
                        header+ready+'，其中子公司分别偿还借款1.00万元、2.00万元和3.00万元。'])
        self.assertTrue(all(loc not in cells for loc in self.locations))

    def test_scenario_intro_cannot_be_cancelled_by_a_rolling_header(self):
        relative='最近两年及一期末，发行人流动负债分别为20.00万元、30.00万元和50.00万元。'
        cells=self.job(['在项目顺利完成的假设下，'+relative,'未来预算如下。'+relative,
                        '以下数据系预测值。'+relative,'下列数据均为预计数。'+relative])
        self.assertTrue(all(loc not in cells for loc in self.locations))

    def test_qualifier_replays_the_physical_whitespace_in_the_old_percentage_list(self):
        text=('最近两年及一期末，发行人流动负债分别为20.00万元、30.00万元和50.00万元，'
              '占负债总额的比例分别为25.00%、 30.00% 和 99.00%。')
        cells=self.job([text])
        self.assertIn('90.00万元',cells[self.locations[0]])
        apply_protected_edits(self.root/'origin.docx',self.root/'tracked.docx',self.root/'clean.docx','Synthetic QA',self.ops)
        self.assertTrue(verify(self.root,'clean.docx')['ok'])

    def test_preceding_report_owner_carries_to_an_unnamed_paragraph(self):
        relative='最近两年及一期末，流动负债分别为20.00万元、30.00万元和50.00万元。'
        cells=self.job(['以下为担保人合并财务资料。',relative,relative.replace('流动负债','发行人流动负债')])
        self.assertNotIn(self.locations[1],cells)
        self.assertIn('90.00万元',cells[self.locations[2]])

    def test_forecast_header_in_word_governs_until_explicit_actuals_resume(self):
        relative='最近两年及一期末，发行人流动负债分别为20.00万元、30.00万元和50.00万元。'
        cells=self.job(['以下数据系预测值。',relative,'以下为发行人合并财务报表实际数据。',relative])
        self.assertNotIn(self.locations[1],cells)
        self.assertIn('90.00万元',cells[self.locations[3]])
        for text,valid in [('下列数据均取自发行人实际合并财务报表。',True),('下列数据不代表发行人实际合并财务报表。',False)]:
            cells=self.job(['以下数据系预测值。',relative,text,relative])
            self.assertEqual(self.locations[3] in cells,valid)

    def test_an_unspecified_company_percentage_does_not_cancel_known_amounts(self):
        old=('最近两年及一期末，发行人流动负债分别为20.00万元、30.00万元和50.00万元，'
             '占本公司的比例分别为25.00%、30.00%和99.00%。')
        cells=self.job([old])
        self.assertIn('90.00万元',cells[self.locations[0]])
        self.assertIn('99.00%',cells[self.locations[0]])
        apply_protected_edits(self.root/'origin.docx',self.root/'tracked.docx',self.root/'clean.docx','Synthetic QA',self.ops)

if __name__=='__main__':
    unittest.main()
