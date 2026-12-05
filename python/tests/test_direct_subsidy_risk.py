"""A policy requiring a case-by-case risk judgment can use an identified grant even when its funding tier is unknown."""
from decimal import Decimal
from copy import deepcopy
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from bondbuddy_file_authoring.direct_obligations import Builder
from bondbuddy_file_authoring import direct_subsidy_risk as risk


class RiskDecision(unittest.TestCase):
    def setUp(self):
        self.issuer='江源基础设施有限公司'
        self.rule={'source':'rule.md#text/9-9','text':'风险分析应结合补贴的持续性及对盈利的实际影响判断，必要时在适当位置补充段落。'}
        row=dict(issuer=self.issuer,scope='consolidated',kind='flow',field='amount',before='2030-06-30',end='2030-09-30',
                 path=('营业外收入','与日常活动无关的政府补助'),history={},current=dict(value=Decimal('48901230'),unit='元',
                 refs=['note#docx/t/9/2/1','book#xlsx/income/D21'],amount_refs=['note#docx/t/9/2/1']))
        self.sources=SimpleNamespace(note_flow_series={'营业外收入':[row]})
        self.index=SimpleNamespace(issuer=self.issuer,component_shares=self.sources)
        self.builder=Builder({'baseline_path':'old.docx'},self.index,[self.rule],{}, {'consolidated':{'2030-09-30'}})
        self.blocks=[dict(index=1,text='第一节 风险因素',heading_level=1),
                     dict(index=2,text='一、发行人的相关风险',heading_level=2),
                     dict(index=3,text='（一）财务风险',heading_level=3),
                     dict(index=4,text='发行人的融资成本可能受市场利率影响。'),
                     dict(index=5,text='第二节 发行条款',heading_level=1),
                     dict(index=6,text='该融资条款不受政府补助的风险影响。')]
        self.profit=dict(value=Decimal('9012300'),display='901.23万元',reason=None,cells=['book#xlsx/income/D41'],basis=[])
        self.patch=patch('bondbuddy_file_authoring.direct_obligations_subsidy.profit_evidence',return_value=self.profit)
        self.patch.start()
        self.addCleanup(self.patch.stop)

    def bind(self,rules=None):
        risk.build(self.builder,self.blocks,'consolidated',rules if rules is not None else [self.rule],['old.docx#docx/p/12'])
        return self.builder.groups

    def test_explicit_rule_sends_verified_figures_to_a_case_by_case_judgment(self):
        group,=self.bind()
        self.assertEqual(group['location'],'docx/p/4')
        self.assertIn('retain',group['allowed_actions'])
        self.assertIn('insert_after',group['allowed_actions'])
        text=group['suggested_insert']
        for token in ('4,890.12万元','901.23万元','营业外收入','政府补助','盈利'):
            self.assertIn(token,text)
        self.assertNotIn('地方政府补贴',text)
        self.assertNotIn('未来将继续获得',text)
        op=dict(kind='insert_after',old=group['old'],new=text,location=group['location'],evidence=group['evidence'])
        self.assertTrue(risk.verifies(group,group,op,None,text,group['old']))
        self.assertFalse(risk.verifies(group,group,{**op,'evidence':[self.rule['source']]},None,text,group['old']))
        self.assertFalse(risk.verifies(group,group,op,None,text,'任意锚段'))
        for altered in (text.replace('901.23','999.23'),text.replace('政府补助','地方财政补助')):
            self.assertFalse(risk.verifies(group,group,{**op,'new':altered},None,altered,group['old']))

    def test_case_without_a_required_additional_paragraph_needs_a_grounded_review_record(self):
        group,=self.bind()
        reason='经核对本期营业外收入中政府补助4,890.12万元及同期合并净利润901.23万元，补助的持续性影响盈利；已有相关披露，不需另增段落。'
        decision=dict(action='retain',reason=reason,evidence=group['evidence'])
        self.assertFalse(risk.verifies(group,group,None,decision,group['old'],group['old']))
        self.assertFalse(risk.verifies(group,group,None,{**decision,'reason':'没有必要'},group['old'],group['old']))
        self.assertFalse(risk.verifies(group,group,None,{**decision,'evidence':[]},group['old'],group['old']))

    def test_existing_dependence_analysis_can_be_retained_after_assessment(self):
        paragraph='发行人盈利对计入营业外收入的政府补助存在依赖，若未来减少，将不利于发行人盈利。'
        self.blocks.insert(4,dict(index=7,text=paragraph))
        group,=self.bind()
        self.assertEqual(group['old'],paragraph)
        reason=group['suggested_retain']
        self.assertIn('原风险段已说明补助持续性及其对盈利的影响',reason)
        self.assertIn('2030年1-9月发行人合并口径营业外收入列示与日常活动无关的政府补助4,890.12万元',reason)
        decision=dict(action='retain',reason=reason,evidence=group['evidence'])
        self.assertTrue(risk.verifies(group,group,None,decision,paragraph,paragraph))

    def test_small_grant_makes_same_review_available_without_a_numeric_trigger(self):
        self.sources.note_flow_series['营业外收入'][0]['current']['value']=Decimal('100')
        group,=self.bind()
        self.assertEqual(set(group['allowed_actions']),{'insert_after','retain','unresolved'})
        reason=group['suggested_retain']
        self.assertIn('政府补助0.01万元，同期合并净利润为901.23万元',reason)
        self.assertNotIn('已说明补助',reason)
        self.assertIn('审阅人已考虑补助减少时盈利可能受影响',reason)
        self.assertTrue(risk.verifies(group,group,None,dict(action='retain',reason=reason,evidence=group['evidence']),
                                      group['old'],group['old']))

    def test_unfinished_disclosure_does_not_assert_risk_has_been_analyzed(self):
        examples=('发行人尚未分析政府补助的持续性及其对盈利的影响，未来补助金额变化情况和依赖程度均待核实。',
                  '发行人政府补助的资料待补充，目前关于持续性及盈利依赖性的分析尚未完成。')
        for paragraph in examples:
            with self.subTest(paragraph=paragraph):
                self.assertFalse(risk.subsidy_risk_already_disclosed(paragraph))

    def test_an_intervening_lower_outline_level_does_not_close_the_risk_section(self):
        for b in self.blocks:
            if 'heading_level' in b:
                b['heading_level']-=1
        self.blocks.insert(1,dict(index=9,text='一、本期债券的投资风险',heading_level=1))
        group,=self.bind()
        self.assertEqual(group['location'],'docx/p/4')

    def test_related_issuer_body_outranks_headings_and_unrelated_finance_text(self):
        body='发行人收入和利润可能因地方政府支持力度变化而受到影响。'
        self.blocks[3]['text']='发行人应收款项包括财政局往来款，回款情况影响流动性。'
        self.blocks[4:4]=[dict(index=7,text='（二）经营风险',heading_level=3),
                          dict(index=8,text=body)]
        group,=self.bind()
        self.assertEqual(group['old'],body)

    def test_wrong_date_owner_funding_tier_or_unsupported_assessment_never_verifies(self):
        group,=self.bind()
        for reason in ('2019年度母公司政府补助4,890.12万元，母公司净利润901.23万元，经营情况持续向好。',
                       '本期地方政府补贴4,890.12万元，合并净利润901.23万元，中央财政将持续足额拨款。',
                       '政府补助4,890.12万元，合并净利润901.23万元。持续。'):
            with self.subTest(reason=reason):
                self.assertFalse(risk.verifies(group,group,None,dict(action='retain',reason=reason,evidence=group['evidence']),
                                               group['old'],group['old']))

    def test_repeated_source_is_described_once_and_conflict_is_reported(self):
        entries=self.sources.note_flow_series['营业外收入']
        entries.append(deepcopy(entries[0]))
        group,=self.bind()
        self.assertEqual(len(group['exposures']),1)
        self.assertEqual(group['suggested_insert'].count('4,890.12万元'),1)
        entries[-1]['current']['value']+=Decimal('10000000')
        self.builder.groups.clear()
        self.assertEqual(self.bind(),[])
        self.assertTrue(any(g['reason']=='conflicting_subsidy_exposure' for g in self.builder.limits))

    def test_parent_comparison_stays_parent_in_every_sentence(self):
        self.sources.note_flow_series['营业外收入'][0]['scope']='parent'
        self.builder.targets={'parent':{'2030-09-30'}}
        risk.build(self.builder,self.blocks,'parent',[self.rule],[])
        group,=self.builder.groups
        self.assertIn('母公司净利润',group['suggested_insert'])
        self.assertNotIn('合并净利润',group['suggested_insert'])

    def test_calendar_conflict_reports_the_signed_note_amount_without_a_same_period_comparison(self):
        row=self.sources.note_flow_series['营业外收入'][0]
        row['current']['period_definitions']=['利润表项目“本期”指“2030年1-6月”']
        group,=self.bind()
        for text in (group['suggested_insert'],group['suggested_retain']):
            self.assertIn('2030年1-6月',text)
            self.assertIn('2030年1-9月',text)
            self.assertIn('4,890.12万元',text)
            self.assertIn('901.23万元',text)
            self.assertIn('待核',text)
            self.assertNotIn('同期合并净利润',text)
            self.assertNotIn('均高于',text)

    def test_no_risk_instruction_or_unidentified_receipt_creates_no_judgment(self):
        self.assertEqual(self.bind([{'source':'other','text':'核对有关财务报表项目和政府补助。'}]),[])
        row=self.sources.note_flow_series['营业外收入'][0]
        row['path']=('营业外收入','补偿款')
        self.assertEqual(self.bind(),[])
        row.update(path=('营业外收入','与日常活动无关的政府补助'),issuer='远方其他公司')
        self.assertEqual(self.bind(),[])
