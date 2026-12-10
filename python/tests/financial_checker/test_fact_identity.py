import copy
from decimal import Decimal
import json
import unittest
from .fixtures import generate
from .raw_sources import from_fixture
from bondbuddy_file_authoring import financial_occurrences as f
from bondbuddy_file_authoring.financial.fact_identity import compatible, complete, make_identity, with_entity, UNKNOWN
from bondbuddy_file_authoring.financial.semantic_rules import VOCABULARY,MEASURES,LIMITS,ROLE_EQUIVALENCE


SCENARIOS = (
    ('gross_net','发行人合并其他应收款按性质构成','账面余额','合计'),
    ('entity_member','发行人合并长期借款按主体明细','账面余额','entity'),
    ('excluded_special','发行人合并长期应付款不含专项明细','账面余额','合计'),
    ('interest_subset','发行人合并有息长期应付款明细','账面余额','合计'),
    ('maturity','发行人合并长期借款长期部分明细','账面余额','合计'),
    ('parent_scope','发行人母公司其他应收款按性质构成','账面余额','合计'),
    ('business_member','发行人合并其他应收款按性质构成','账面余额','性质丙'),
)


def fixture_for(scenario,mode,seed=9191,transform='identity'):
    fixture=generate(seed=seed,case='correct',transform=transform)
    body=fixture.source._element.body
    first_table=next(i for i,node in enumerate(body) if node.tag==f.q('tbl'))
    for node in list(body)[first_table+1:]:
        if node.tag!=f.q('sectPr'):body.remove(node)
    _,title,measure,label=scenario
    if label=='entity':label=fixture.data['target']['issuer_name']+'虚构甲公司'
    period=fixture.original.tables[0].cell(0,1).text
    # Independent values come from the PR0 synthetic workbook, never the plan.
    base=Decimal(str(fixture.workbook.active.cell(4,3).value))
    expected=base/7
    old=expected if mode=='correct' else expected/3
    def add(doc,amount,caption=title,member=label):
        doc.add_paragraph(caption+' 单位：万元')
        table=doc.add_table(rows=3,cols=2)
        for row,values in zip(table.rows,[['项目',period],['项目',measure],[member,f'{amount:.2f}']]):
            for cell,text in zip(row.cells,values):cell.text=text
        return table
    target=add(fixture.original,old)
    if mode!='missing':add(fixture.source,expected)
    if mode=='ambiguous':add(fixture.source,expected*2)
    # A tempting, incompatible whole-account figure must not substitute for
    # the note/member, excluded perimeter, interest subset or parent scope.
    add(fixture.source,base,caption='发行人合并其他应收款按性质构成',member='其他性质')
    return fixture,target,expected,old


class FactIdentityTests(unittest.TestCase):
    def test_publisher_is_not_a_counterparty_and_requires_unambiguous_declaration(self):
        from bondbuddy_file_authoring.financial.fact_identity import declared_entity
        for mode in ('same','other','missing','conflict'):
            fixture=generate(case='update')
            owner=fixture.data['target']['issuer_name']
            other='虚构独立报表所有者有限公司'
            for p in fixture.source.paragraphs:
                if p.text==owner:p.text='与'+owner+'有交易'
            if mode!='missing':fixture.source.add_paragraph('编制单位：'+(owner if mode=='same' else other))
            if mode=='conflict':fixture.source.add_paragraph('编制单位：'+owner)
            plan=f.build_plan(fixture.data,[{'file':'original.docx','blocks':f.layout_document(fixture.original._element.body)},
                {'file':'notes.docx','financial':True,'blocks':f.layout_document(fixture.source._element.body)}])
            p=next(p for p in plan['positions'] if p.get('account')=='资产总计')
            self.assertEqual(p['action'],'update' if mode=='same' else 'unresolved',mode)
        self.assertEqual(declared_entity(['与'+owner+'有交易'],owner),(UNKNOWN,False))

    def test_every_new_semantic_rule_has_general_basis_and_counterexample(self):
        for rule in (*VOCABULARY.values(),*ROLE_EQUIVALENCE.values()):
            self.assertTrue(rule['basis']);self.assertTrue(rule['counterexample'])
        for name,pattern,basis,counterexample in (*MEASURES,*LIMITS):
            self.assertTrue(name and pattern and basis and counterexample)

    def test_seven_mechanisms_have_four_document_counterexamples(self):
        for scenario in SCENARIOS:
            for mode in ('update','correct','missing','ambiguous'):
                with self.subTest(mechanism=scenario[0],mode=mode):
                    fixture,target,expected,old=fixture_for(scenario,mode)
                    plan=f.build_plan(fixture.data,[{'file':'original.docx','blocks':f.layout_document(fixture.original._element.body)},
                        {'file':'notes.docx','financial':True,'blocks':f.layout_document(fixture.source._element.body)}])
                    positions=[p for p in plan['positions'] if p.get('table')==plan['tables'][-1]['id']]
                    self.assertEqual(len(positions),1)
                    p=positions[0];self.assertIn('identity',p)
                    if mode in ('missing','ambiguous'):
                        self.assertEqual(p['action'],'unresolved');self.assertIsNone(p['expected'])
                    else:
                        self.assertEqual(p['action'],'update')
                        self.assertEqual(Decimal(f.display(p['expected'],'万元',2).replace(',','')),expected.quantize(Decimal('.01')))
                    report=f.repair_document(fixture.original._element,plan,'Synthetic identity',from_fixture(fixture))
                    result=Decimal(f.table_layout(target._tbl)[2][1]['text'].replace(',',''))
                    self.assertEqual(result,(expected if mode in ('update','correct') else old).quantize(Decimal('.01')))
                    self.assertEqual(len(report['positions']),len(plan['positions']))
                    self.assertEqual(len({p['id'] for p in plan['positions']}),len(plan['positions']))

    def test_unknown_is_not_a_wildcard_and_json_roundtrip_preserves_matching(self):
        fixture=generate(case='correct')
        table=next(b for b in f.layout_document(fixture.original._element.body) if b['kind']=='t')
        field=f.fields(table,default_unit='万元')[0]
        identity=make_identity(table,field,issuer=fixture.data['target']['issuer_name'])
        self.assertTrue(complete(identity))
        self.assertTrue(compatible(identity,json.loads(json.dumps(identity))))
        for key in ('entity','scope','account','measure','end','version'):
            changed=copy.deepcopy(identity);changed[key]=UNKNOWN
            self.assertFalse(compatible(identity,changed),key)

    def test_aggregate_requires_structural_proof_not_caption_words(self):
        self.assertIsNone(f.aggregate_account({'title':'其他应收款构成'}))
        self.assertIsNone(f.aggregate_account({'title':'其他应收款账面余额构成','_whole_account_complete':True}))

    def test_unparsed_column_member_is_unknown_instead_of_a_whole_account(self):
        fixture=generate(case='correct')
        table=next(b for b in f.layout_document(fixture.original._element.body) if b['kind']=='t')
        field=f.fields(table,default_unit='万元')[0]
        field['identity']=make_identity(table,field,'虚构地区甲 账面余额',fixture.data['target']['issuer_name'])
        self.assertIn(UNKNOWN,field['identity']['members'])
        self.assertFalse(complete(field['identity']))
        field['label']=fixture.data['target']['issuer_name']+'虚构甲公司'
        named=make_identity(table,field,'虚构地区甲 账面余额',fixture.data['target']['issuer_name'])
        self.assertIn(UNKNOWN,named['members'])
        self.assertFalse(complete(named))

    def test_repeated_same_identity_cells_each_enter_the_frozen_denominator(self):
        fixture=generate(case='correct');table=fixture.original.tables[0]
        table.add_column(table.columns[-1].width)
        for row in table.rows:row.cells[-1].text=row.cells[1].text
        plan=f.build_plan(fixture.data,[{'file':'original.docx','blocks':f.layout_document(fixture.original._element.body)},
            {'file':'notes.docx','financial':True,'blocks':f.layout_document(fixture.source._element.body)}])
        self.assertEqual(len([p for p in plan['positions'] if p['account']=='资产总计']),2)
        self.assertEqual(len({p['id'] for p in plan['positions']}),len(plan['positions']))

    def test_note_parent_perimeters_do_not_alias_and_owner_rename_is_not_caption_evidence(self):
        fixture=generate(case='correct')
        owner=fixture.data['target']['issuer_name']+'表的合并示范有限公司'
        field={'account':'合计','label':'合计','period':fixture.data['target']['details']['target_reporting_periods'][0]['end'],
               'scope':'consolidated','unit':'万元','precision':2}
        def identity(title):
            return with_entity(make_identity({'family':'analysis:其他应收款','title':title},field,'账面余额'),owner)
        nature=identity('发行人合并其他应收款性质构成')
        renamed=identity(owner+'合并其他应收款按性质明细')
        aging=identity('发行人合并其他应收款账龄构成')
        self.assertTrue(compatible(nature,renamed))
        self.assertFalse(compatible(nature,aging))

    def test_identity_conclusions_survive_generated_entity_amount_period_unit_order_variants(self):
        for transform in ('rename','members','scale','perturb','quarter','half','unit','precision','rows','tables','alias'):
            fixture,_,_,_=fixture_for(SCENARIOS[0],'update',transform=transform)
            plan=f.build_plan(fixture.data,[{'file':'original.docx','blocks':f.layout_document(fixture.original._element.body)},
                {'file':'notes.docx','financial':True,'blocks':f.layout_document(fixture.source._element.body)}])
            p=next(p for p in reversed(plan['positions']) if p['kind']=='cell')
            self.assertEqual(p['action'],'update',transform)
            self.assertEqual(p['identity']['measure'],'gross')

    def test_member_addition_removal_and_row_permutation_never_select_a_neighbor(self):
        for extra in (False,True):
            fixture,target,expected,_=fixture_for(SCENARIOS[1],'update')
            target.cell(2,0).text='（一）'+target.cell(2,0).text
            source=fixture.source.tables[1]
            if extra:
                row=source.add_row();row.cells[0].text=fixture.data['target']['issuer_name']+'虚构乙公司'
                row.cells[1].text=f'{expected*13:.2f}'
                node=row._tr;source._tbl.remove(node);source._tbl.insert(source._tbl.index(source.rows[2]._tr),node)
            plan=f.build_plan(fixture.data,[{'file':'original.docx','blocks':f.layout_document(fixture.original._element.body)},
                {'file':'notes.docx','financial':True,'blocks':f.layout_document(fixture.source._element.body)}])
            f.repair_document(fixture.original._element,plan,'Synthetic identity',from_fixture(fixture))
            value=Decimal(f.table_layout(target._tbl)[2][1]['text'].replace(',',''))
            self.assertEqual(value,expected.quantize(Decimal('.01')))

    def test_measure_alias_currency_conversion_and_caption_wording_keep_identity(self):
        fixture,target,expected,_=fixture_for(SCENARIOS[0],'update')
        target.cell(1,1).text='余额'
        source=fixture.source.tables[1]
        source.cell(2,1).text=f'{expected*10000:.2f}'
        for doc,table,new_caption in ((fixture.original,target,'发行人其他应收款性质明细 单位：万元'),
                                     (fixture.source,source,'发行人合并其他应收款按性质构成 单位：元')):
            prior=table._tbl.getprevious()
            while prior is not None and prior.tag!=f.q('p'):prior=prior.getprevious()
            for child in list(prior):prior.remove(child)
            from lxml import etree as E
            E.SubElement(E.SubElement(prior,f.q('r')),f.q('t')).text=new_caption
        plan=f.build_plan(fixture.data,[{'file':'original.docx','blocks':f.layout_document(fixture.original._element.body)},
            {'file':'notes.docx','financial':True,'blocks':f.layout_document(fixture.source._element.body)}])
        position=next(p for p in reversed(plan['positions']) if p['kind']=='cell')
        self.assertEqual(position['action'],'update')
        self.assertEqual(position['identity']['measure'],'gross')
        self.assertEqual(Decimal(f.display(position['expected'],'万元',2).replace(',','')),expected.quantize(Decimal('.01')))
