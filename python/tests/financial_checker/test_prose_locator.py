import copy
from decimal import Decimal
import unittest
from .test_period_binding import period_document,document_plan,point
from .test_derived import derived_document
from .raw_sources import from_fixture
from bondbuddy_file_authoring import financial_occurrences as f
from bondbuddy_file_authoring.word_patch import serialized
from bondbuddy_file_authoring.check import resolve_revisions,signature


def rewrite(x,style):
    p=x.original.paragraphs[-1];text=p.text
    if style=='synonym':p.text=text.replace('发行人资产总计为','发行人披露的资产总计金额为')
    elif style=='split':
        first,second=text.split('，',1);p.text=first+'。';x.original.add_paragraph(first+'，'+second)
    elif style=='heading':
        for node in x.original.paragraphs:
            if node.text=='第五节 财务信息':node.text='第五节 财务状况与经营成果'
        p.text=text.replace('发行人资产总计为','发行人资产总计金额为')
    elif style=='duplicate':x.original.add_paragraph(text.replace('发行人资产总计为','发行人披露的资产总计为'))
    elif style=='delete':p.text='本段继续讨论发行人财务状况，保留这句独立说明。'
    return p


class ProseLocatorTests(unittest.TestCase):
    def test_rewrites_four_cases_and_transformations_keep_unrelated_words(self):
        for style in ('synonym','split','heading'):
            for transform in ('identity','rename','scale','perturb','half','quarter','unit'):
                for case in ('update','correct','missing','ambiguous'):
                    with self.subTest(style=style,transform=transform,case=case):
                        x,_,a,_,end,_,u=period_document(case,transform);plan=document_plan(x)
                        rewrite(x,style);before=copy.deepcopy(x.original._element)
                        r=f.repair_document(x.original._element,plan,'Synthetic locator',from_fixture(x))
                        found=[p for p in r['positions'] if p['kind']=='prose']
                        if case=='update':
                            self.assertTrue(all(p['verdict']=='correct' for p in found),found)
                            self.assertIn(f'{a:,.2f}'+u,f.paragraph_text(x.original.paragraphs[-1]._p))
                        else:self.assertEqual(serialized(before),serialized(x.original._element))
                        self.assertEqual(len(plan['positions']),r['total'])
                        self.assertEqual(signature(resolve_revisions(copy.deepcopy(x.original._element),False,'Synthetic locator')),signature(before))
                        first=serialized(x.original._element);f.repair_document(x.original._element,plan,'Synthetic locator',from_fixture(x))
                        self.assertEqual(first,serialized(x.original._element))

    def test_duplicate_is_ambiguous_never_pick_first_and_deletion_is_missing(self):
        for style in ('duplicate','delete'):
            x,*_=period_document('update');plan=document_plan(x);rewrite(x,style)
            r=f.audit(plan,f.layout_document(x.original._element.body));ps=[p for p in r['positions'] if p['kind']=='prose']
            self.assertEqual({p['location_status'] for p in ps},{'ambiguous' if style=='duplicate' else 'deleted'})
            if style=='duplicate':
                before=[serialized(p._p) for p in x.original.paragraphs];f.repair_document(x.original._element,plan,'Synthetic locator',from_fixture(x))
                self.assertEqual(before,[serialized(p._p) for p in x.original.paragraphs])
            else:self.assertTrue(all(p['verdict']=='missing' for p in ps))

    def test_deleted_change_clause_is_restored_as_fact_only_and_idempotent(self):
        x,delta,rate,u=derived_document();plan=document_plan(x);p=x.original.paragraphs[-1]
        p.text=p.text.split('，较')[0]+'。保留独立说明。'
        before=copy.deepcopy(x.original._element)
        r=f.repair_document(x.original._element,plan,'Synthetic locator',from_fixture(x))
        text=f.paragraph_text(p._p)
        self.assertIn('保留独立说明。',text)
        self.assertIn(f'{abs(delta):,.2f}'+u,text)
        self.assertNotIn('因为',text)
        self.assertEqual(signature(resolve_revisions(copy.deepcopy(x.original._element),False,'Synthetic locator')),signature(before))
        first=serialized(x.original._element);f.repair_document(x.original._element,plan,'Synthetic locator',from_fixture(x));self.assertEqual(first,serialized(x.original._element))

    def test_same_fact_in_different_sections_has_separate_ids(self):
        x,_,a,_,end,_,u=period_document('update')
        x.original.add_paragraph('第六节 风险因素');x.original.add_paragraph(f'截至{point(end)}，发行人资产总计为{a/3:.2f}{u}。')
        plan=document_plan(x);last=x.original.paragraphs[-1];last.text='保留独立风险说明。'
        r=f.audit(plan,f.layout_document(x.original._element.body));ps=[p for p in r['positions'] if p['kind']=='prose']
        self.assertEqual(len({p['id'] for p in ps}),2)
        self.assertIn('deleted',{p.get('location_status') for p in ps});self.assertEqual(r['inventory'],plan['inventory'])

    def test_paragraph_order_and_semantic_section_order_do_not_choose_a_neighbour(self):
        x,_,a,_,end,_,u=period_document('update');x.original.add_paragraph('与财务数值无关的独立段落。')
        plan=document_plan(x);body=x.original._element.body;node=x.original.paragraphs[-2]._p
        body.remove(node);body.insert(len(body)-1,node)
        r=f.repair_document(x.original._element,plan,'Synthetic locator',from_fixture(x))
        self.assertIn(f'{a:,.2f}'+u,f.paragraph_text(node));self.assertTrue(all(p['verdict']=='correct' for p in r['positions'] if p['kind']=='prose'))

    def test_measurement_change_is_ambiguous_and_missing_section_is_not_deletion(self):
        x,*_=period_document('update');plan=document_plan(x)
        x.original.paragraphs[-1].text=x.original.paragraphs[-1].text.replace('资产总计为','资产总计账面余额为')
        r=f.audit(plan,f.layout_document(x.original._element.body))
        self.assertTrue(all(p.get('location_status')=='ambiguous' for p in r['positions'] if p['kind']=='prose'))
        for node in list(x.original._element.body):
            if node.tag==f.q('p') and '第五节' in f.paragraph_text(node):x.original._element.body.remove(node)
        r=f.audit(plan,f.layout_document(x.original._element.body))
        self.assertTrue(all(p.get('location_status')=='ambiguous' for p in r['positions'] if p['kind']=='prose'))
