"""Tests first: #1828 mainline port lost a dated amount left of one label.

Expectations come from synthetic source cells and physical coordinates. Unknown
members and multiple label axes must not acquire an adjacent account identity.
"""
import itertools
import unittest
from decimal import Decimal
from docx.shared import Twips
from test_financial_column_groups import document, layout
from .test_relative_scoped_point import prepared, verdict
from .test_incomplete_scope import locked
from .raw_sources import originals
from bondbuddy_file_authoring import financial_occurrences as f
from bondbuddy_file_authoring.financial.raw_inventory import register


class SingleLabelNumericPrefixTests(unittest.TestCase):
    def test_explicit_dates_on_either_side_keep_physical_label_coordinates(self):
        source = [('资产', '货币资金'), ('2026年6月末', '1100.00'), ('2025年末', '900.00')]
        for order in itertools.permutations(range(3)):
            with self.subTest(order=order):
                doc = document([[source[i][r] for i in order] for r in range(2)])
                table = layout(doc)
                fields = f.fields(table, default_scope='consolidated', default_unit='元', source=True)
                self.assertEqual({x['period']: x['value'] for x in fields},
                                 {'2026-06-30': '1100.00', '2025-12-31': '900.00'})
                for field in fields:
                    self.assertEqual(field['account'], '货币资金')
                    self.assertEqual((field['label_row'], field['label_col'], field['label_cell']),
                                     (1, order.index(0), order.index(0)))
                    self.assertEqual((field['row'], field['col'], field['cell']),
                                     (1, order.index(1 if field['period']=='2026-06-30' else 2),
                                      order.index(1 if field['period']=='2026-06-30' else 2)))

    def test_relative_comparison_four_outcomes_keep_current_source_independent(self):
        for transform, scope, case in itertools.product(('identity', 'columns'), ('consolidated', 'parent'),
                                                       ('update', 'correct', 'missing', 'ambiguous')):
            with self.subTest(transform=transform, scope=scope, case=case):
                x, col, amount, before = prepared(transform, case, scope)
                for table in x.source.tables:
                    table.cell(0, 1-col).text='资产'
                    table.add_column(Twips(1800))
                    table.cell(0, 2).text='期初-'+('合并' if scope=='consolidated' else '母公司')
                    if len(table.rows)>1:table.cell(1, 2).text=format(amount*3, 'f')
                plan=locked(x)
                self.assertEqual(next(p for p in plan['positions'] if p['kind']=='cell')['expected'] is not None,
                                 case in ('update', 'correct'))
                f.repair_document(x.original._element, plan, 'Synthetic numeric prefix',
                                  originals(x.data['target']['issuer_name'], x.source))
                actual=Decimal(f.table_layout(x.original.tables[0]._tbl)[1][col]['text'].replace(',', ''))
                self.assertEqual(actual, amount if case in ('update', 'correct') else before)
                self.assertEqual(verdict(x, col, amount)=='independently_verified', case in ('update', 'correct'))

    def test_unknown_entity_prefix_or_suffix_cannot_borrow_the_only_label(self):
        for header in ('公司名称', '未知成员'):
            for reverse in (False, True):
                with self.subTest(header=header, reverse=reverse):
                    rows=[[header, '2026年6月末', '资产', '2025年末'],
                          ['其他主体', '1100.00', '货币资金', '900.00']]
                    if reverse:rows=[list(reversed(r)) for r in rows]
                    table=layout(document(rows))
                    fields=f.fields(table, default_scope='consolidated', default_unit='元', source=True)
                    self.assertEqual(fields, [])
                    self.assertTrue(table.get('_unresolved_label_groups'))
                    ledger=register({}, [{'file':'source.docx', 'financial':True, 'blocks':[table]}])
                    self.assertEqual([(r['row'],r['column'],r['text']) for r in ledger['entries'] if r['row']==1],
                                     [(1,c,text) for c,text in enumerate(rows[1])])

    def test_multiple_label_axes_cannot_adopt_unowned_numeric_prefix(self):
        rows=[['2026年6月末', '资产', '2025年末', '负债和所有者权益', '2025年末'],
              ['1100.00', '货币资金', '900.00', '短期借款', '300.00']]
        table=layout(document(rows))
        fields=f.fields(table, default_scope='consolidated', default_unit='元', source=True)
        self.assertFalse(any(x['value']=='1100.00' for x in fields))
        self.assertTrue({(x['account'], x['value']) for x in fields} <=
                        {('货币资金', '900.00'), ('短期借款', '300.00')})
        ledger=register({}, [{'file':'source.docx', 'financial':True, 'blocks':[table]}])
        self.assertTrue(any(r['row']==1 and r['column']==0 and r['text']=='1100.00' for r in ledger['entries']))
