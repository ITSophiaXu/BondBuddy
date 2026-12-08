"""C22 tests first: primary ordinary report roles are not one ordinal value.

Origin: source headline candidates disappear when only an ordinal changes,
although independent C19 raw format evidence already proves the same role.
"""
import copy,re,unittest,unicodedata
from decimal import Decimal
from financial_checker.test_ordinary_income_role import fixture
from financial_checker.test_statement_item_identity import locked
from financial_checker.fixtures import TRANSFORMS
from financial_checker.raw_sources import from_fixture
from bondbuddy_file_authoring import financial_occurrences as f
from bondbuddy_file_authoring.word_patch import q,serialized,paragraph_text
from bondbuddy_file_authoring.check import signature,resolve_revisions
AUTHOR='Synthetic primary report role'


def total_positions(plan):
    return [p for p in plan['positions'] if p['kind']=='cell' and p.get('identity',{}).get('account')=='营业总收入']


def amount_at(x):
    row=f.table_layout(x.original.tables[0]._tbl)[1];label=next(i for i,c in enumerate(row) if c['text']=='营业总收入')
    return Decimal(unicodedata.normalize('NFKC',row[1-label]['text']).replace(',',''))


class PrimaryIncomeRoleTests(unittest.TestCase):
    def test_unknown_standalone_role_cannot_be_assumed_to_be_an_ordinary_format(self):
        for transform in TRANSFORMS:
            with self.subTest(transform=transform):
                x,amount=fixture('update',transform);table=x.source.tables[0]
                col=next(i for i,c in enumerate(table.rows[0].cells) if '年' in c.text)
                row=table.add_row();row.cells[1-col].text='合成类别'+x.data['target']['issuer_name'][2:6]
                row.cells[col].text=str(amount/7)
                plan=locked(x);found=total_positions(plan);self.assertTrue(found)
                self.assertTrue(all(p['action']=='unresolved' and p.get('expected') is None for p in found))
                before=serialized(x.original._element)
                f.repair_document(x.original._element,plan,AUTHOR,from_fixture(x))
                self.assertEqual(before,serialized(x.original._element))

    def test_primary_role_four_outcomes_all_transformations(self):
        for transform in TRANSFORMS:
            for case in ('update','correct','missing','ambiguous'):
                with self.subTest(transform=transform,case=case):
                    x,amount=fixture(case,transform);plan=locked(x);found=total_positions(plan);self.assertTrue(found)
                    before=serialized(x.original._element);original=copy.deepcopy(x.original._element)
                    ids=[p['id'] for p in plan['positions']];inventory=copy.deepcopy(plan['inventory'])
                    if case in ('update','correct'):self.assertTrue(any(p.get('source') and p.get('action')=='update' for p in found))
                    else:self.assertTrue(all(p['action']=='unresolved' for p in found))
                    f.repair_document(x.original._element,plan,AUTHOR,from_fixture(x))
                    if case in ('update','correct'):self.assertEqual(amount_at(x),amount)
                    if case!='update':self.assertEqual(before,serialized(x.original._element))
                    self.assertEqual(ids,[p['id'] for p in plan['positions']]);self.assertEqual(inventory,plan['inventory'])
                    self.assertEqual(signature(resolve_revisions(copy.deepcopy(x.original._element),False,AUTHOR)),signature(original))
                    after=serialized(x.original._element);f.repair_document(x.original._element,plan,AUTHOR,from_fixture(x));self.assertEqual(after,serialized(x.original._element))

    def test_missing_ambiguous_format_or_population_never_authorizes_a_primary_total(self):
        for transform in ('identity','columns','ordinal'):
            for mode in ('no_hierarchy','no_subtraction','extra_revenue','note','subset_closing','closing_child','flat_closing_child','outlined_subset_closing','hidden_parent','numeric_parent','parent_missing_period'):
                with self.subTest(transform=transform,mode=mode):
                    # The inherited ordinal transform replaces whole labels,
                    # erasing the deliberately missing/subset hierarchy. Keep
                    # these counterexamples intact while changing enumeration.
                    x,_=fixture('update','identity' if transform=='ordinal' else transform,mode)
                    if transform=='ordinal':
                        for node in x.source.tables[0]._tbl.iter(q('t')):
                            if node.text:node.text=re.sub(r'^([七九])[、]',r'（\1）',node.text)
                    plan=locked(x);found=total_positions(plan);self.assertTrue(found)
                    self.assertTrue(all(p['action']=='unresolved' and p.get('expected') is None for p in found))
                    before=serialized(x.original._element);f.repair_document(x.original._element,plan,AUTHOR,from_fixture(x));self.assertEqual(before,serialized(x.original._element))

    def test_primary_proposal_does_not_replace_complete_independent_raw_proof(self):
        # The original legacy planner test has a revenue/cost prefix without
        # an operating-profit close. Raw C19 review still cannot approve it.
        for transform in TRANSFORMS:
            with self.subTest(transform=transform):
                x,_=fixture('update',transform,'no_closing');plan=locked(x);before=serialized(x.original._element)
                report=f.repair_document(x.original._element,plan,AUTHOR,from_fixture(x))
                self.assertEqual(before,serialized(x.original._element))
                self.assertTrue(all(p['verdict']!='correct' for p in report['positions'] if p.get('identity',{}).get('account')=='营业总收入'))
                self.assertFalse(any(g.get('status')=='committed' for g in report.get('groups',())))

    def test_raw_source_is_retained_and_equivalent_main_rows_are_not_duplicated(self):
        x,amount=fixture('correct');t=x.source.tables[0];col=next(i for i,c in enumerate(t.rows[0].cells) if '年' in c.text);label=1-col
        row=t.add_row();row.cells[label].text='十一、净利润';row.cells[col].text=str(amount/2)
        plan=locked(x)
        raw=[p for p in plan['source_facts'] if p['account']=='营业收入']
        self.assertTrue(raw)
        self.assertTrue(all(p['identity']['account']=='营业收入' for p in raw))
        self.assertTrue(any(s.get('identity',{}).get('account')=='营业收入' for s in plan['source_value_states']))
        redundant=[p for p in plan['positions'] if p['kind']=='cell' and p.get('old') is None and p.get('account')=='营业收入']
        self.assertFalse(redundant)
        self.assertNotEqual(f.account('营业收入'),f.account('营业总收入'))

    def test_explicit_total_keeps_distinct_operating_components_and_correct_values(self):
        for transform in TRANSFORMS:
            with self.subTest(transform=transform):
                x,amount=fixture('correct',transform,'explicit_total');plan=locked(x);found=total_positions(plan);self.assertTrue(found)
                self.assertTrue(all((p.get('source') or {}).get('mapping')!='explicit_main_statement_revenue_total' for p in found))
                before=serialized(x.original._element);f.repair_document(x.original._element,plan,AUTHOR,from_fixture(x))
                self.assertEqual(before,serialized(x.original._element));self.assertEqual(amount_at(x),amount*2)

    def test_primary_expected_is_not_an_independent_answer(self):
        for transform in ('identity','columns','ordinal'):
            with self.subTest(transform=transform):
                x,amount=fixture('update',transform);plan=locked(x)
                for p in total_positions(plan):p['expected']=str(amount*99)
                before=serialized(x.original._element);report=f.repair_document(x.original._element,plan,AUTHOR,from_fixture(x))
                self.assertEqual(before,serialized(x.original._element))
                self.assertFalse(any(g.get('status')=='committed' for g in report.get('groups',())))


if __name__=='__main__':unittest.main()
