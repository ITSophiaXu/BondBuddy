import ast
import copy
from decimal import Decimal
from pathlib import Path
import unittest
from lxml import etree as E
from .fixtures import generate,TRANSFORMS
from .raw_sources import from_fixture,originals
from bondbuddy_file_authoring import financial_occurrences as f
from bondbuddy_file_authoring.check import resolve_revisions,signature
from bondbuddy_file_authoring.word_patch import serialized
from bondbuddy_file_authoring import direct_financial_review as independent


def plan_for(fixture):
    return f.build_plan(fixture.data,[{'file':'original.docx','blocks':f.layout_document(fixture.original._element.body)},
        {'file':'notes.docx','financial':True,'blocks':f.layout_document(fixture.source._element.body)}])


class IndependentReviewTests(unittest.TestCase):
    def test_independent_rules_have_general_basis_and_counterexamples(self):
        for rule in independent.REVIEW_RULES.values():
            self.assertTrue(rule['basis']);self.assertTrue(rule['counterexample'])

    def test_explicit_foreign_table_owner_cannot_inherit_the_document_owner(self):
        x=generate(case='correct');issuer=x.data['target']['issuer_name']
        reviewer=independent.OriginalReviewer(from_fixture(x)['materials'],issuer)
        x.original.paragraphs[-1].text=issuer+'虚构异名有限公司合并资产负债表 单位：万元'
        self.assertTrue(all(r['review']!='independently_verified' for r in reviewer.certify(x.original._element)))

    def test_missing_flow_column_period_is_unknown_instead_of_an_exception(self):
        x=generate(case='correct')
        x.original.paragraphs[-1].text='发行人合并利润表 单位：万元'
        table=x.original.tables[0];table.add_column(table.columns[-1].width)
        for row in table.rows:row.cells[-1].text=row.cells[1].text
        table.cell(0,2).text='';table.cell(1,0).text='营业收入'
        records=independent.scan(x.original._element,x.data['target']['issuer_name'],target=True)
        self.assertTrue(any(r['key'] is None for r in records))

    def test_independent_rows_and_clauses_in_the_same_container_commit_separately(self):
        for kind in ('rows','clauses'):
            x=generate(case='correct')
            asset=Decimal(str(x.workbook.active.cell(4,3).value))
            cash=Decimal(str(x.workbook.active.cell(7,3).value))
            period=x.original.tables[0].cell(0,1).text
            if kind=='rows':
                x.original.tables[0].cell(1,1).text=f'{asset/2:.2f}'
                x.original.tables[0].cell(4,1).text=f'{cash/2:.2f}'
            else:x.original.add_paragraph(f'截至{period}，发行人资产总计为{asset/2:.2f}万元。截至{period}，发行人货币资金为{cash/2:.2f}万元。')
            plan=plan_for(x)
            candidates=[p for p in plan['positions'] if p['account']=='资产总计' and p['kind']==('cell' if kind=='rows' else 'prose')]
            self.assertTrue(candidates)
            candidates[0]['expected']=str(asset*7*10000)
            report=f.repair_document(x.original._element,plan,'Synthetic review',from_fixture(x))
            self.assertEqual({g['status'] for g in report['groups']},{'committed','rolled_back'},kind)
            if kind=='rows':
                rows=f.table_layout(x.original.tables[0]._tbl)
                self.assertEqual(Decimal(rows[1][1]['text'].replace(',','')),asset/2)
                self.assertEqual(Decimal(rows[4][1]['text'].replace(',','')),cash)
            else:
                text=f.paragraph_text(x.original.paragraphs[-1]._p)
                self.assertIn(f'{asset/2:.2f}',text)
                self.assertIn(f'{cash:,.2f}',text)

    def test_a_poisoned_expected_equal_to_the_model_output_cannot_self_certify(self):
        x=generate(case='update');plan=plan_for(x)
        position=next(p for p in plan['positions'] if p['account']=='资产总计')
        position['expected']=str(Decimal(x.original.tables[0].cell(1,1).text)*10000)
        report=f.repair_document(x.original._element,plan,'Synthetic review',from_fixture(x))
        self.assertNotEqual(f.summary(report)['status'],'passed')
        self.assertEqual(next(p for p in report['positions'] if p['id']==position['id'])['verdict'],'unresolved')

    def test_an_unreadable_or_unsupported_original_never_silently_disappears(self):
        for mode in ('unsupported','unreadable'):
            x=generate(case='update');source=from_fixture(x);plan=plan_for(x)
            if mode=='unsupported':source['unchecked']=['independent_source_format_unavailable']
            else:source['materials'].append({'name':'damaged.docx','content':b'not an Office archive'})
            before=serialized(x.original._element)
            report=f.repair_document(x.original._element,plan,'Synthetic review',source)
            self.assertEqual(before,serialized(x.original._element))
            self.assertNotEqual(f.summary(report)['status'],'passed')

    def test_reviewer_does_not_import_or_read_primary_plan_identity_matcher_or_expected(self):
        tree=ast.parse(Path(independent.__file__).read_text(encoding='utf-8'))
        for node in ast.walk(tree):
            if isinstance(node,ast.ImportFrom):
                self.assertNotIn((node.module or '').split('.')[-1],
                    ('plan','identity','identity_plan','fact_identity','auditing','repair','financial_occurrences','parsing'))
            if isinstance(node,ast.Constant) and isinstance(node.value,str):
                self.assertNotIn(node.value,('expected','source_facts','positions','source_selection'))
        self.assertEqual(list(__import__('inspect').signature(independent.OriginalReviewer).parameters),['sources','issuer','baseline_periods'])

    def test_poisoned_expected_rolls_back_only_its_dependency_group(self):
        x=generate(case='update');amount=Decimal(str(x.workbook.active.cell(7,3).value))
        x.original.add_paragraph('发行人主要财务指标 单位：万元')
        t=x.original.add_table(rows=2,cols=2)
        t.cell(0,0).text='项目';t.cell(0,1).text=x.original.tables[0].cell(0,1).text
        t.cell(1,0).text='货币资金';t.cell(1,1).text=str(amount/2)
        plan=plan_for(x)
        p=next(p for p in plan['positions'] if p['account']=='资产总计')
        p['expected']=str(Decimal(p['expected'])*7)
        p['source']={'source':'untrusted selection','value':p['expected']}
        before=copy.deepcopy(x.original._element)
        report=f.repair_document(x.original._element,plan,'Synthetic review',from_fixture(x))
        statuses={g['status'] for g in report['groups']}
        self.assertIn('rolled_back',statuses);self.assertIn('committed',statuses)
        self.assertEqual(f.table_layout(x.original.tables[0]._tbl)[1][1]['text'],f.table_layout(before.find(f.q('body')).find(f.q('tbl')))[1][1]['text'])
        self.assertEqual(Decimal(f.table_layout(t._tbl)[1][1]['text'].replace(',','')),amount)
        self.assertEqual(signature(resolve_revisions(copy.deepcopy(x.original._element),False,'Synthetic review')),signature(before))
        accepted=resolve_revisions(copy.deepcopy(x.original._element),True)
        self.assertFalse(any(n.tag in {f.q('ins'),f.q('del')} for n in accepted.iter()))
        self.assertEqual(report['total'],len(plan['positions']))
        self.assertTrue(all(p['id'] not in report['corrected'] for p in report['positions'] if p.get('reason')=='independent_group_rolled_back'))

    def test_wrong_expected_is_rejected_under_every_frozen_transformation(self):
        for transform in TRANSFORMS:
            with self.subTest(transform=transform):
                x=generate(case='correct',transform=transform);plan=plan_for(x)
                candidates=[p for p in plan['positions'] if p['account']=='资产总计' and p.get('expected') is not None]
                if not candidates:
                    # The frozen column-reversal case has no parsed identity;
                    # exercise the independent original-reader veto directly.
                    reviewer=independent.OriginalReviewer(from_fixture(x)['materials'],x.data['target']['issuer_name'])
                    self.assertTrue(all(r['review']!='independently_verified' for r in reviewer.certify(x.original._element)))
                    continue
                p=candidates[0]
                p['expected']=str(Decimal(p['expected'])*7)
                before=serialized(x.original._element)
                report=f.repair_document(x.original._element,plan,'Synthetic review',from_fixture(x))
                self.assertEqual(serialized(x.original._element),before)
                self.assertTrue(any(g['status']=='rolled_back' for g in report['groups']))

    def test_correct_missing_ambiguous_and_repeated_execution_never_add_wrong_revisions(self):
        for case in ('update','correct','missing','ambiguous'):
            x=generate(case=case);plan=plan_for(x);before=serialized(x.original._element)
            source=from_fixture(x)
            report=f.repair_document(x.original._element,plan,'Synthetic review',source)
            after=serialized(x.original._element)
            if case!='update':self.assertEqual(before,after,case)
            again=f.repair_document(x.original._element,plan,'Synthetic review',source)
            self.assertEqual(after,serialized(x.original._element),case)
            self.assertEqual(again['corrected'],[])
        x=generate();plan=plan_for(x);before=serialized(x.original._element)
        report=f.repair_document(x.original._element,plan,'Synthetic review')
        self.assertEqual(before,serialized(x.original._element))
        self.assertIn('independent_original_sources_missing',report['unresolved_sources'])

    def test_source_conflict_cannot_be_bypassed_by_a_poisoned_plan(self):
        x=generate(case='ambiguous');plan=plan_for(x)
        p=next(p for p in plan['positions'] if p['account']=='资产总计')
        p.update(expected=str(Decimal(x.workbook.active.cell(4,3).value)*10000*3),action='update')
        before=serialized(x.original._element)
        report=f.repair_document(x.original._element,plan,'Synthetic review',from_fixture(x))
        self.assertEqual(before,serialized(x.original._element))
        self.assertTrue(any(g.get('reason')=='independent_source_conflict' for g in report['groups']))

    def test_new_cross_table_and_sibling_contradictions_are_vetoed(self):
        x=generate(case='correct')
        # A source-supported value cannot introduce an unbalanced statement.
        source=x.source.tables[0]
        source.cell(1,1).text=str(Decimal(source.cell(1,1).text)+17)
        plan=plan_for(x);before=serialized(x.original._element)
        report=f.repair_document(x.original._element,plan,'Synthetic review',from_fixture(x))
        self.assertEqual(before,serialized(x.original._element))
        self.assertTrue(any(g.get('reason') in ('independent_new_reconciliation_conflict',
            'independent_source_reconciliation_conflict') for g in report['groups']))
        # Explicit exhaustive sibling totals; whereof/blank rows are not zero.
        key=('entity','consolidated','其他应收款',('甲',),'note','nature','gross','member',(),None,'period','RMB')
        records=[{'block':0,'key':key,'value':Decimal(3),'quantum':Decimal('.01'),'kind':'cell','reconciliation_complete':True},
                 {'block':0,'key':(*key[:3],('合计',),*key[4:7],'table_total',*key[8:]),'value':Decimal(3),'quantum':Decimal('.01'),'kind':'cell','reconciliation_complete':True}]
        self.assertFalse(independent.contradictions(records))
        records[0]['value']=Decimal(7);self.assertTrue(independent.contradictions(records))
        records[0]['key']=(*key[:7],'subset',*key[8:]);self.assertFalse(independent.contradictions(records))

    def test_docx_and_xlsx_are_read_directly_and_missing_owner_never_matches(self):
        x=generate(case='correct');issuer=x.data['target']['issuer_name']
        source=originals(issuer,x.source,x.workbook)
        reviewer=independent.OriginalReviewer(source['materials'],issuer)
        records=reviewer.certify(x.original._element)
        self.assertTrue(records);self.assertTrue(all(r['review']=='independently_verified' for r in records))
        self.assertGreaterEqual(reviewer.cold_seconds,0)
        alien=independent.OriginalReviewer(source['materials'],issuer+'虚构异名')
        self.assertFalse(alien.index)
