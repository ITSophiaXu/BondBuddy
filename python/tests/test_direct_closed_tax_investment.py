import unittest
from decimal import Decimal as D
from types import SimpleNamespace

from bondbuddy_file_authoring.direct_component_note import AmbiguousNote
from test_direct_asset_note_columns import block


class ClosedTaxInvestment(unittest.TestCase):
    def test_composite_tax_label_requires_each_opening_value_and_both_totals(self):
        from bondbuddy_file_authoring.direct_closed_statement_details import tax_component
        rows=[['项目','2034年6月末','2033年末'],['消费税','5.00','6.00'],['教育费附加','3.00','4.00'],['合计','8.00','10.00']]
        source={'消费税':[D(5),D(6)],'教育费附加及地方教育费附加':[D(9),D(4)],'合计':[D(14),D(10)]}
        self.assertEqual(tax_component(rows,source,1,2,'元',[D(14),D(10)],D(8)),9)
        for key in ('消费税','教育费附加及地方教育费附加','合计'):
            denied={k:list(v) for k,v in source.items()};denied[key][1]+=D(1)
            with self.assertRaises(AmbiguousNote): tax_component(rows,denied,1,2,'元',[D(14),D(10)],D(8))
        denied={**source,'地方教育费附加':[D(0),D(0)]}
        with self.assertRaises(AmbiguousNote): tax_component(rows,denied,1,2,'元',[D(14),D(10)],D(8))

    def test_equal_opening_does_not_identify_a_narrow_tax_charge(self):
        from bondbuddy_file_authoring.direct_closed_statement_details import tax_disclosure
        # Both allocations match the same printed combined balances: historic
        # ordinary/local 4+0, current either 9+0 or 6+3.
        self.assertEqual(tax_disclosure(D(9),'元',['教育费附加','3.00','4.00'],1),
                         ['教育费附加及地方教育费附加（本期合并列示）','9.00','原表未单列'])

    def test_only_empty_classification_captions_are_headings(self):
        from bondbuddy_file_authoring.direct_closed_statement_details import classification_heading
        self.assertTrue(classification_heading('income',['（一）按经营持续性分类：','','']))
        self.assertTrue(classification_heading('balance',['所有者权益（或股东权益）：','','']))
        self.assertFalse(classification_heading('income',['（一）按经营持续性分类：','','5']))
        self.assertFalse(classification_heading('income',['经营利润：','','']))

    def test_security_terms_reconcile_the_whole_comparative_and_both_totals(self):
        from bondbuddy_file_authoring.direct_closed_statement_details import loan_component
        rows=[['项目','2034年6月末','2033年末'],['保证、抵押借款、质押借款','4.00','6.00'],['信用借款','1.00','2.00'],['合计','5.00','8.00']]
        source={'保证、抵押、质押借款':(D('8.00'),D('6.00')),'信用借款':(D('1.00'),D('2.00')),'合计':(D('9.00'),D('8.00'))}
        values=loan_component(rows,source,1,2,'元',(D(9),D(8)),D(5))
        self.assertIn([D(8),D(6)],values.values())
        rows[1][0]='保证、抵押借款'
        with self.assertRaises(AmbiguousNote):loan_component(rows,source,1,2,'元',(D(9),D(8)),D(5))

    def test_intangible_component_and_group_checks_reject_mismatch(self):
        from bondbuddy_file_authoring.direct_closed_intangibles import close_rows
        vals={('cost','total'):D(10),('cost','甲'):D(7),('cost','乙'):D(3),
              ('depreciation','total'):D(2),('depreciation','甲'):D(2),('depreciation','乙'):None,
              ('net','total'):D(8),('net','甲'):D(5),('net','乙'):D(3),
              ('impairment','total'):None,('impairment','甲'):None,('impairment','乙'):None}
        self.assertEqual(close_rows(dict(vals),D(8))['impairment','甲'],0)
        with self.assertRaises(AmbiguousNote):close_rows({**vals,('impairment','乙'):D(1)},D(8))
        with self.assertRaises(AmbiguousNote):close_rows({**vals,('depreciation','甲'):None},D(8))

    def test_new_investment_source_line_preserves_different_holding_and_history(self):
        from bondbuddy_file_authoring.direct_closed_statement_details import investment_rows
        head=['项目','2034年1-6月','2033年度']
        data=[head,['持有交易性金融资产期间取得的投资收益','3.00','5.00'],['其他','1.00','1.00'],['合计','4.00','6.00']]
        members={'持有交易性金融资产期间取得的投资收益':None,'其他':D(2),'处置交易性金融资产取得的投资收益':D(3)}
        actual=investment_rows(block(5,data),1,{'2034-06-30':{'amount':1},'2033-12-31':{'amount':2}},
                               '2034-06-30','2034-09-30','元',members)
        self.assertEqual(actual,[['处置交易性金融资产取得的投资收益','3.00','原表未单列']])
        data[-1][2]='10.00'
        with self.assertRaises(AmbiguousNote):
            investment_rows(block(5,data),1,{'2034-06-30':{'amount':1},'2033-12-31':{'amount':2}},
                            '2034-06-30','2034-09-30','元',members)
