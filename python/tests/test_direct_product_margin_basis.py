import unittest
from decimal import Decimal
from unittest.mock import patch

from bondbuddy_file_authoring import direct_segment_note as segments
from test_direct_asset_note_columns import block


class ProductMarginBasis(unittest.TestCase):
    def disclosure(self, rows):
        table=block(6,[['产品','本期收入','本期成本','上期收入','上期成本'],*rows])
        shown,totals=segments.read_table('note',table,Decimal(1),set())
        refs={f'note#docx/t/6/{len(rows)}/{c}' for c in (1,2)}
        withheld=segments.product_amounts('note',table,shown,totals,{0,1},refs)
        with patch('bondbuddy_file_authoring.direct_asset_note_disclosures.disclose_source_period',return_value=False) as report:
            segments.disclose_product_period(None,None,'营业毛利润及毛利率','2031-09-30',
                                             {('流通业务',name):v for name,v in withheld.items()},set())
        return report.call_args.args[4] if report.called else ''

    def test_explicit_and_derived_zeros_preserve_the_source_marker_and_denominate_margin(self):
        for revenue,cost in [('', '—'),('0.00','0.00')]:
            with self.subTest(revenue=revenue):
                text=self.disclosure([['配送','52.00','37.00','49.00','33.00'],
                    ['仓储',revenue,cost,'3.00','2.00'],['合计','52.00','37.00','52.00','35.00']])
                self.assertIn('毛利率不适用',text)
                self.assertIn('毛利润为0.00元',text)
                if not revenue:
                    self.assertIn('空白',text)
                    self.assertIn('横线',text)
                    self.assertIn('配送',text)
                    self.assertIn('52.00',text)
                    self.assertIn('37.00',text)

    def test_nonzero_or_two_missing_denominators_do_not_support_zero_margin(self):
        for rows in ([['配送','52.00','37.00','49.00','33.00'],['仓储','1.00','0.00','3.00','2.00'],
                      ['合计','53.00','37.00','52.00','35.00']],
                     [['配送','52.00','37.00','49.00','33.00'],['仓储','','','3.00','2.00'],
                      ['货代','—','—','1.00','2.00'],['合计','52.00','37.00','53.00','37.00']]):
            self.assertNotIn('毛利率不适用',self.disclosure(rows))
