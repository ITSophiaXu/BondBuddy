"""Synthetic positive role coverage; no real source labels or data."""
import copy,unittest
from financial_checker.fixtures import TRANSFORMS
from financial_checker.test_ordinary_income_role import fixture
from financial_checker.test_primary_income_role import total_positions,amount_at,AUTHOR
from financial_checker.test_statement_item_identity import locked
from financial_checker.raw_sources import from_fixture
from bondbuddy_file_authoring import financial_occurrences as f,direct_financial_review as v
from bondbuddy_file_authoring.word_patch import serialized
from bondbuddy_file_authoring.check import signature,resolve_revisions


class GainRoleTests(unittest.TestCase):
    def test_names_and_uncertain_measurements_are_not_a_reported_gain_role(self):
        for transform in TRANSFORMS:
            for mode in ('entity','uncertain'):
                with self.subTest(transform=transform,mode=mode):
                    x,amount=fixture('update',transform);table=x.source.tables[0]
                    col=next(i for i,c in enumerate(table.rows[0].cells) if '年' in c.text);label=1-col
                    row=table.add_row();row.cells[label].text=(x.data['target']['issuer_name'].replace('有限公司','收益有限公司') if mode=='entity' else '尚未确定口径的合成收益')
                    row.cells[col].text=str(amount/7)
                    plan=locked(x);found=total_positions(plan);self.assertTrue(found)
                    self.assertTrue(all(p['action']=='unresolved' for p in found))
                    before=serialized(x.original._element);f.repair_document(x.original._element,plan,AUTHOR,from_fixture(x))
                    self.assertEqual(before,serialized(x.original._element))

    def test_generic_reported_gains_do_not_make_a_complete_ordinary_format_unknown(self):
        for transform in TRANSFORMS:
            for case in ('update','correct','missing','ambiguous'):
                with self.subTest(transform=transform,case=case):
                    x,amount=fixture(case,transform);table=x.source.tables[0]
                    col=next(i for i,c in enumerate(table.rows[0].cells) if '年' in c.text);label=1-col
                    gain=amount/7;row=table.add_row();row.cells[label].text='合成'+x.data['target']['issuer_name'][2:6]+'收益';row.cells[col].text=str(gain)
                    closing=next(r for r in table.rows if f.account(r.cells[label].text)=='营业利润')
                    closing.cells[col].text=str(amount/2+gain);table._tbl.insert(table._tbl.index(closing._tr),row._tr)
                    source=from_fixture(x);reader=v.OriginalReviewer(source['materials'],source['issuer_name'])
                    if case=='correct':self.assertTrue(any(r['review']=='independently_verified' for r in reader.certify(x.original._element)))
                    plan=locked(x);found=total_positions(plan);self.assertTrue(found)
                    if case in ('update','correct'):self.assertTrue(any(p.get('source') and p['action']=='update' for p in found))
                    else:self.assertTrue(all(p['action']=='unresolved' for p in found))
                    before=serialized(x.original._element);original=copy.deepcopy(x.original._element)
                    ids=[p['id'] for p in plan['positions']];inventory=copy.deepcopy(plan['inventory'])
                    f.repair_document(x.original._element,plan,AUTHOR,source)
                    if case in ('update','correct'):self.assertEqual(amount_at(x),amount)
                    if case!='update':self.assertEqual(before,serialized(x.original._element))
                    self.assertEqual(signature(resolve_revisions(copy.deepcopy(x.original._element),False,AUTHOR)),signature(original))
                    self.assertEqual(ids,[p['id'] for p in plan['positions']]);self.assertEqual(inventory,plan['inventory'])
                    after=serialized(x.original._element);f.repair_document(x.original._element,plan,AUTHOR,source)
                    self.assertEqual(after,serialized(x.original._element))


if __name__=='__main__':unittest.main()
