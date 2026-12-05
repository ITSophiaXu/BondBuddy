import hashlib
import json
import unittest
from decimal import Decimal
from types import SimpleNamespace

from docx import Document

from bondbuddy_file_authoring.direct_obligations import prepare, verify
from bondbuddy_file_authoring.direct_protection import apply_protected_edits
from test_direct_component_share import ISSUER, grid


class RetainedReportingSeries(unittest.TestCase):
    def test_subaccount_keeps_its_original_glossary_period_beside_current_note(self):
        from test_direct_payable_components import PayableComponents
        job = PayableComponents()
        job.setUp()
        self.addCleanup(job.doCleanups)
        job.job()
        root = job.root
        document = Document(root/'base.docx')
        document.add_heading('释义', level=1)
        document.add_paragraph('在本募集说明书中，除非文中另有所指，下列词语具有如下含义：')
        grid(document, [['发行人/本公司','指',ISSUER], ['最近两年及一期末','指','2034年末、2035年末和2036年6月末']])
        document.save(root/'base.docx')
        manifest = json.loads((root/'input.json').read_bytes())
        manifest['baseline_sha256'] = manifest['materials'][0]['sha256'] = hashlib.sha256((root/'base.docx').read_bytes()).hexdigest()
        (root/'input.json').write_text(json.dumps(manifest),encoding='utf-8')
        paths = prepare(root)
        operations = json.loads((root/paths['plan']).read_bytes())['operations']
        new = [op['new'] for op in operations if op['location']==job.loc and op['kind']=='insert_after']
        self.assertTrue(any('原报告期' in s and '2036年6月30日' in s and '长期应付款' in s for s in new),new)
        self.assertTrue(any('长期应付款的各期数据及其主要构成' in s and '原报告期' in s for s in new),new)
        self.assertTrue(any('24万元' in s for s in new),new)
        apply_protected_edits(root/'base.docx',root/'tracked.docx',root/'clean.docx','Synthetic QA',operations)
        result = verify(root,'clean.docx')
        self.assertFalse(any(i.get('location')==job.loc for i in result['issues']),result['issues'])

    def supplement(self, revenue=Decimal(0), other_path=False, term='最近两年及一期', text=None, extra_record=None, profit=True, note_period=None):
        from bondbuddy_file_authoring.direct_retained_reporting_series import bind
        sentence = text or '最近两年及一期，发行人维修业务毛利润分别为3万元、0万元和0万元，毛利率分别为15%、0%和0%。'
        block = dict(text=sentence,index=2)
        before,end='2042-06-30','2042-09-30'
        gross = dict(issuer=ISSUER,scope='consolidated',kind='flow',before=before,end=end,
                     field='毛利润',path=('设备业务','维修业务'),aliases=('维修业务毛利润',),
                     source_identity=('base','notes','book'),current=dict(unit='万元',value=Decimal(0),refs=('notes#profit',)))
        sales = dict(gross,field='收入',aliases=('维修业务收入',),current=dict(unit='万元',value=revenue,refs=('notes#revenue',)))
        if other_path:
            sales['path']=('施工业务','维修业务')
        records=[*([gross] if profit else []),sales,*([extra_record(sales)] if extra_record else [])]
        source=SimpleNamespace(blocks={2:block},issuer=ISSUER,scope_refs=['base#scope'],base='base',
                               para=lambda i:'base#docx/p/'+str(i),segment_disclosure_records=records)
        if note_period:
            from test_direct_asset_note_columns import block as note_table
            source.notes=[('notes', [dict(index=0,text=ISSUER+'2042年1-9月财务报表附注'),
                dict(index=1,text='三、合并财务报表项目附注'),dict(index=2,text=f'“本期”指{note_period}，单位：元。'),
                dict(index=3,text='（一）营业收入及营业成本'),dict(index=4,text='设备业务收入及成本（分产品）'),
                note_table(5,[['项目','本期营业收入','本期营业成本'],['维修业务','0.00','0.00']])])]
            for record in records:
                record['current']['refs']=('notes#docx/t/5/1/1','notes#docx/t/5/1/2')
        data=dict(status='ready',kind='period_header',location='docx/t/0/1/2',reason='verified_reporting_window_definition',
                  verified_definition=term,old='2040年度、2041年度和2042年1-6月',
                  expected='2040年度、2041年度和2042年1-9月',evidence=['base#definition'])
        b=SimpleNamespace(facts=SimpleNamespace(component_shares=source),operations=[],obligations=[data],
                          pairs={('consolidated',d):e for d,e in [('2040-12-31','2040-12-31'),('2041-12-31','2041-12-31'),(before,end)]})
        results=[]
        b.add=lambda *args,**kwargs: results.append(kwargs)
        bind(b,[block])
        return results

    def test_zero_revenue_is_a_dated_non_numeric_margin_with_separate_evidence(self):
        result,=self.supplement()
        self.assertIn('原报告期',result['new'])
        self.assertIn('2042年6月30日',result['new'])
        self.assertIn('2042年1-9月',result['new'])
        self.assertIn('毛利率不适用',result['new'])
        self.assertIn('notes#revenue',result['refs'])
        self.assertIn('base#definition',result['refs'])

    def test_zero_denominator_needs_no_cost_estimate(self):
        result,=self.supplement(profit=False)
        self.assertIn('营业收入为零，毛利率不适用',result['new'])
        self.assertNotIn('毛利润为',result['new'])

    def test_zero_revenue_with_a_different_note_calendar_cannot_date_the_margin(self):
        self.assertEqual(self.supplement(note_period='2042年1-6月'),[])
        result,=self.supplement(note_period='2042年1-9月')
        self.assertIn('营业收入为零',result['new'])

    def test_uncertain_or_unrelated_sources_do_not_establish_a_zero_margin(self):
        for kwargs in [dict(revenue=None),dict(revenue=1),dict(other_path=True),dict(term='旧合同报告期'),
                       dict(text='前次文件记载：“最近两年及一期，发行人维修业务毛利润分别为3万元、0万元和0万元，毛利率分别为15%、0%和0%。”'),
                       dict(extra_record=lambda s:{**s,'current':{'unit':'万元','value':1,'refs':('other',)}}),
                       dict(extra_record=lambda s:{**s,'path':('施工业务','维修业务')})]:
            with self.subTest(kwargs=kwargs):
                self.assertEqual(self.supplement(**kwargs),[])

    def test_repeated_claim_has_one_obligation_and_parent_scope_does_not_inherit_the_group(self):
        source='最近两年及一期，发行人维修业务毛利润分别为3万元、0万元和0万元，毛利率分别为15%、0%和0%。'
        self.assertEqual(len(self.supplement(text=source+source)),1)
        self.assertFalse(self.supplement(text='本段数据采用母公司口径。'+source))
