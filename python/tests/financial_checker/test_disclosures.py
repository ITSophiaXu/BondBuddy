import copy
from decimal import Decimal
import unittest
from .test_period_binding import period_document,document_plan,point
from .raw_sources import from_fixture
from bondbuddy_file_authoring import financial_occurrences as f
from bondbuddy_file_authoring.word_patch import serialized
from bondbuddy_file_authoring.check import resolve_revisions,signature
from bondbuddy_file_authoring.financial.semantic_rules import DISCLOSURE_RULES


def disclosure_document(case='update',transform='identity',name='投资收益',existing=False,template=True,states=False,unrelated=False):
    x,_,a,_,end,_,u=period_document('correct',transform)
    x.original.paragraphs[-1].text=f'截至{point(end)}，发行人{name}构成分析：{name}为{a:.2f}{u}。'
    if unrelated:
        x.original.paragraphs[1].text='第五节 业务介绍'
    if not template:
        for table in list(x.original.tables):table._tbl.getparent().remove(table._tbl)
    measure='发生额' if name in DISCLOSURE_RULES['income']['accounts'] else '账面价值'
    caption='发行人合并'+name+'完整构成明细 单位：'+u
    member_names=['合成性质甲','合成性质乙'] if transform!='rename' else ['替换性质丙','替换性质丁','替换性质戊']
    values=[(a/len(member_names)).quantize(Decimal('.01')) for _ in member_names]
    values[-1]=a-sum(values[:-1])
    rows=[(n,str(v)) for n,v in zip(member_names,values)]
    if states:rows += [('合成零项目','0'),('合成横线项目','—'),('合成空白项目','')]
    rows += [('合计',str(a))]
    date=f'{end[:4]}年1—{int(end[5:7])}月' if measure=='发生额' else point(end)
    def add(doc,selected,conflict=False):
        doc.add_paragraph(caption);t=doc.add_table(rows=2,cols=2)
        for row,vs in zip(t.rows,[['项目',date],['项目',measure]]):
            for c,v in zip(row.cells,vs):c.text=v
        for label,value in selected:
            row=t.add_row();row.cells[0].text=label;row.cells[1].text=value
        if conflict:t.rows[2].cells[1].text=str(a*2)
        return t
    if existing:add(x.original,rows[:-2]+rows[-1:] if not states else [rows[0],rows[-1]])
    if case!='missing':add(x.source,rows)
    if case=='ambiguous':add(x.source,rows,True)
    if case=='correct' and not existing:add(x.original,rows)
    return x,rows,caption


class DisclosureTests(unittest.TestCase):
    def test_new_table_four_cases_transformations_reversible_and_idempotent(self):
        for transform in ('identity','rename','scale','perturb','unit','half','quarter'):
            for name in ('投资收益','管理费用','其他应收款'):
                for case in ('update','correct','missing','ambiguous'):
                    with self.subTest(transform=transform,name=name,case=case):
                        x,rows,caption=disclosure_document(case,transform,name);plan=document_plan(x);root=x.original._element;before=copy.deepcopy(root)
                        count=len(x.original.tables);specs=plan.get('disclosures',[])
                        if case=='update':
                            self.assertEqual(len(specs),1);self.assertTrue(specs[0]['safe'],specs)
                            initial=f.audit(plan,f.layout_document(root.body));self.assertTrue(any(p.get('disclosure_requirement') and p['verdict']=='missing' for p in initial['positions']))
                        r=f.repair_document(root,plan,'Synthetic disclosure',from_fixture(x))
                        if case=='update':
                            self.assertEqual(len(x.original.tables),count+1,r['groups'])
                            self.assertTrue(all(p['verdict']=='correct' for p in r['positions'] if p.get('disclosure') or p.get('disclosure_requirement')),r['positions'])
                        else:self.assertEqual(serialized(before),serialized(root))
                        self.assertEqual(plan['inventory'],r['inventory'])
                        self.assertEqual(signature(resolve_revisions(copy.deepcopy(root),False,'Synthetic disclosure')),signature(before))
                        first=serialized(root);f.repair_document(root,plan,'Synthetic disclosure',from_fixture(x));self.assertEqual(first,serialized(root))

    def test_new_members_zero_dash_blank_and_correct_existing_rows(self):
        for existing in (False,True):
            x,rows,_=disclosure_document(states=True,existing=existing);plan=document_plan(x);root=x.original._element;before=copy.deepcopy(root)
            r=f.repair_document(root,plan,'Synthetic disclosure',from_fixture(x))
            values=[c['text'] for row in f.table_layout(x.original.tables[-1]._tbl) for c in row[1:]]
            self.assertTrue(any(f.decimal(value)==0 for value in values));self.assertIn('—',values);self.assertIn('',values)
            self.assertTrue(all(p['verdict']=='correct' for p in r['positions'] if p.get('disclosure') or p.get('disclosure_requirement')),r['groups'])
            self.assertEqual(signature(resolve_revisions(copy.deepcopy(root),False,'Synthetic disclosure')),signature(before))
            first=serialized(root);f.repair_document(root,plan,'Synthetic disclosure',from_fixture(x));self.assertEqual(first,serialized(root))

    def test_unrelated_no_template_and_poisoned_blueprint_never_write(self):
        for mode in ('unrelated','template','poison'):
            x,_,_=disclosure_document(unrelated=mode=='unrelated',template=mode!='template');p=document_plan(x);before=serialized(x.original._element)
            if mode=='unrelated':self.assertFalse(p.get('disclosures'))
            elif mode=='template':self.assertEqual(p['disclosures'][0]['reason'],'disclosure_same_section_template_missing')
            else:p['disclosures'][0]['rows'][1][1]='17.00'
            r=f.repair_document(x.original._element,p,'Synthetic disclosure',from_fixture(x))
            self.assertEqual(before,serialized(x.original._element))
            if mode=='poison':self.assertTrue(any(g['status']=='rolled_back' for g in r['groups']))

    def test_every_rule_has_general_basis_and_counterexample(self):
        for name in ('income','balance'):
            self.assertTrue(DISCLOSURE_RULES[name]['basis']);self.assertTrue(DISCLOSURE_RULES[name]['counterexample'])
        for rule in DISCLOSURE_RULES['note_types'].values():self.assertTrue(rule['basis'] and rule['counterexample'])

    def test_column_row_table_and_section_order_changes_keep_the_same_facts(self):
        for mode in ('source_columns','template_columns','rows','source_tables','section_order'):
            with self.subTest(mode=mode):
                x,rows,_=disclosure_document(states=True)
                if mode.endswith('columns'):
                    table=x.source.tables[-1] if mode=='source_columns' else x.original.tables[0]
                    for row in table._tbl.findall(f.q('tr')):row.append(row.findall(f.q('tc'))[0])
                elif mode=='rows':
                    table=x.source.tables[-1]._tbl;data=table.findall(f.q('tr'))[2:-1]
                    for row in data:table.remove(row)
                    for row in reversed(data):table.insert(table.index(table.findall(f.q('tr'))[-1]),row)
                elif mode=='source_tables':
                    body=x.source._element.body;caption=x.source.paragraphs[-1]._p;table=x.source.tables[-1]._tbl
                    body.remove(caption);body.remove(table);body.insert(2,caption);body.insert(3,table)
                else:
                    body=x.original._element.body
                    from docx.oxml import OxmlElement
                    p=OxmlElement('w:p');r=OxmlElement('w:r');t=OxmlElement('w:t');t.text='第四节 风险因素';r.append(t);p.append(r);body.insert(1,p)
                plan=document_plan(x);root=x.original._element;before=copy.deepcopy(root);count=len(x.original.tables)
                r=f.repair_document(root,plan,'Synthetic disclosure',from_fixture(x))
                self.assertEqual(len(x.original.tables),count+1,r['groups'])
                actual={row[0]['text']:row[1]['text'] for row in f.table_layout(x.original.tables[-1]._tbl)[1:]}
                self.assertEqual(set(actual),{name for name,value in rows})
                self.assertEqual(actual['合成横线项目'],'—');self.assertEqual(actual['合成空白项目'],'')
                self.assertEqual(signature(resolve_revisions(copy.deepcopy(root),False,'Synthetic disclosure')),signature(before))

    def test_uncovered_policy_note_type_complex_template_and_ambiguous_discussions_stay_pending(self):
        for mode in ('policy','ageing','merged','discussion'):
            x,_,_=disclosure_document(name='应付职工薪酬' if mode=='policy' else '投资收益')
            if mode=='ageing':
                x.source.paragraphs[-1].text=x.source.paragraphs[-1].text.replace('完整构成明细','账龄构成明细')
            elif mode=='merged':x.original.tables[0].rows[0].cells[0].merge(x.original.tables[0].rows[0].cells[1])
            elif mode=='discussion':x.original.add_paragraph(x.original.paragraphs[-1].text)
            p=document_plan(x);root=x.original._element;before=serialized(root)
            if mode=='policy':self.assertTrue(any(r.get('reason')=='disclosure_applicability_rule_uncovered' for r in p['positions']))
            else:self.assertFalse(p['disclosures'][0]['safe'])
            f.repair_document(root,p,'Synthetic disclosure',from_fixture(x));self.assertEqual(before,serialized(root))

    def test_yuan_display_conversion_and_precision_do_not_turn_empty_states_into_zero(self):
        import re
        x,_,_=disclosure_document(states=True)
        for doc in (x.original,x.source):
            for table in doc.tables:
                for row in table.rows:
                    for cell in row.cells:
                        if f.decimal(cell.text) is not None:cell.text=str(f.decimal(cell.text)*Decimal(10000))
            for node in doc._element.iter(f.q('t')):
                value=node.text or ''
                value=re.sub(r'([\d.]+)万元',lambda m:str(Decimal(m[1])*Decimal(10000))+'元',value)
                node.text=value.replace('万元','元')
        p=document_plan(x);root=x.original._element;before=copy.deepcopy(root)
        r=f.repair_document(root,p,'Synthetic disclosure',from_fixture(x))
        self.assertTrue(all(v['verdict']=='correct' for v in r['positions'] if v.get('disclosure') or v.get('disclosure_requirement')))
        actual={row[0]['text']:row[1]['text'] for row in f.table_layout(x.original.tables[-1]._tbl)[1:]}
        self.assertEqual(actual['合成空白项目'],'');self.assertEqual(actual['合成横线项目'],'—');self.assertEqual(Decimal(actual['合成零项目']),0)
        self.assertEqual(signature(resolve_revisions(copy.deepcopy(root),False,'Synthetic disclosure')),signature(before))

    def test_equal_totals_do_not_authorize_merging_different_source_populations(self):
        x,_,_=disclosure_document(states=True)
        source=x.source.tables[-1];other=copy.deepcopy(source._tbl)
        # A second table can have an equal literal total without proving that
        # its different member universe belongs to the first composition.
        label=other.findall(f.q('tr'))[2].findall(f.q('tc'))[0].find('.//'+f.q('t'));label.text='另一合成成员'
        x.source._element.body.insert(len(x.source._element.body)-1,copy.deepcopy(x.source.paragraphs[-1]._p))
        x.source._element.body.insert(len(x.source._element.body)-1,other)
        p=document_plan(x);self.assertEqual(p['disclosures'][0]['reason'],'disclosure_source_populations_differ')
        before=serialized(x.original._element);f.repair_document(x.original._element,p,'Synthetic disclosure',from_fixture(x));self.assertEqual(before,serialized(x.original._element))

    def test_whole_account_row_inside_a_member_note_is_pending_without_crashing(self):
        x,_,_=disclosure_document();t=x.source.tables[-1];row=t.add_row();row.cells[0].text='投资收益';row.cells[1].text='17.00'
        p=document_plan(x);self.assertFalse(p['disclosures'][0]['safe'])
        before=serialized(x.original._element);f.repair_document(x.original._element,p,'Synthetic disclosure',from_fixture(x));self.assertEqual(before,serialized(x.original._element))

    def test_incomplete_or_complex_source_note_cannot_disappear_from_the_inventory(self):
        for mode in ('total','merge'):
            x,_,_=disclosure_document();t=x.source.tables[-1]
            if mode=='total':t._tbl.remove(t.rows[-1]._tr)
            else:t.rows[0].cells[0].merge(t.rows[0].cells[1])
            p=document_plan(x)
            self.assertTrue(any(str(r.get('reason','')).startswith('disclosure_') for r in p['positions']))
            before=serialized(x.original._element);r=f.repair_document(x.original._element,p,'Synthetic disclosure',from_fixture(x));self.assertEqual(before,serialized(x.original._element))
            self.assertEqual(p['inventory'],r['inventory'])

    def test_existing_note_retains_target_precision_without_duplicate_positions(self):
        x,_,_=disclosure_document(existing=True);source=x.source.tables[-1]
        total=Decimal(source.rows[-1].cells[1].text)
        source.rows[2].cells[1].text='1.2345';source.rows[3].cells[1].text=str(total-Decimal('1.2345'))
        p=document_plan(x);root=x.original._element;before=copy.deepcopy(root)
        r=f.repair_document(root,p,'Synthetic disclosure',from_fixture(x))
        actual={row[0]['text']:row[1]['text'] for row in f.table_layout(x.original.tables[-1]._tbl)[2:]}
        self.assertEqual(Decimal(actual['合成性质甲'].replace(',','')),Decimal('1.23'))
        self.assertTrue(all(v['verdict']=='correct' for v in r['positions'] if v.get('disclosure')),r['groups'])
        keys=[(v.get('table'),v.get('account'),v.get('period')) for v in p['positions'] if v['kind']=='cell']
        self.assertEqual(len(keys),len(set(keys)))
        self.assertEqual(signature(resolve_revisions(copy.deepcopy(root),False,'Synthetic disclosure')),signature(before))

    def test_existing_note_in_different_currency_unit_converts_the_new_member(self):
        x,_,_=disclosure_document(existing=True);source=x.source.tables[-1]
        x.source.paragraphs[-1].text=x.source.paragraphs[-1].text.replace('万元','元')
        for row in source.rows[2:]:row.cells[1].text=str(Decimal(row.cells[1].text)*Decimal(10000))
        p=document_plan(x);root=x.original._element;before=copy.deepcopy(root)
        r=f.repair_document(root,p,'Synthetic disclosure',from_fixture(x))
        self.assertTrue(all(v['verdict']=='correct' for v in r['positions'] if v.get('disclosure')),r['groups'])
        expected=Decimal(source.rows[3].cells[1].text)/Decimal(10000)
        actual={row[0]['text']:row[1]['text'] for row in f.table_layout(x.original.tables[-1]._tbl)[2:]}
        self.assertEqual(Decimal(actual['合成性质乙'].replace(',','')),expected)
        self.assertEqual(signature(resolve_revisions(copy.deepcopy(root),False,'Synthetic disclosure')),signature(before))

    def test_inserted_table_revision_ids_do_not_collide_with_independent_clause_commits(self):
        x,_,_=disclosure_document();a=Decimal(x.source.tables[0].rows[1].cells[1].text)
        row=x.source.tables[0].add_row();row.cells[0].text='货币资金';row.cells[1].text=str(a/3)
        x.original.tables[0].rows[1].cells[1].text=str(a/2)
        end=x.data['target']['details']['target_reporting_periods'][0]['end']
        x.original.add_paragraph(f'截至{point(end)}，发行人资产总计为{a/2:.2f}万元；截至{point(end)}，发行人货币资金为{a/4:.2f}万元。')
        p=document_plan(x);root=x.original._element;before=copy.deepcopy(root)
        r=f.repair_document(root,p,'Synthetic disclosure',from_fixture(x))
        self.assertEqual(len(x.original.tables),2,r['groups'])
        ids=[n.get(f.q('id')) for n in root.iter() if n.tag in {f.q('ins'),f.q('del'),f.q('cellIns')}]
        self.assertEqual(len(ids),len(set(ids)))
        self.assertEqual(signature(resolve_revisions(copy.deepcopy(root),False,'Synthetic disclosure')),signature(before))
