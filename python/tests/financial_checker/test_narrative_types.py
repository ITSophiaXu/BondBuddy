import copy
from decimal import Decimal
import unittest
from .test_period_binding import period_document,document_plan,point
from .raw_sources import from_fixture
from bondbuddy_file_authoring import financial_occurrences as f
from bondbuddy_file_authoring.financial.narrative_types import VALUE_TYPES,REASON_CODES,inventory,comparison_period,frozen_pending
from bondbuddy_file_authoring.financial.semantic_rules import NARRATIVE_RULES
from bondbuddy_file_authoring.word_patch import serialized


def mixed(case='correct',transform='identity',synonym=False):
    x,_,a,_,end,_,unit=period_document(case,transform)
    y=int(end[:4]);base=f'{y-1}-12-31';b=(a/2).quantize(Decimal('.01'))
    if case!='missing':
        x.source.add_paragraph('发行人合并资产负债表 单位：'+unit)
        t=x.source.add_table(rows=2,cols=2)
        for row,values in zip(t.rows,[['项目',point(base)],['资产总计',str(b)]]):
            for cell,text in zip(row.cells,values):cell.text=text
    delta='增加' if not synonym else '减少';rate='增幅' if not synonym else '减幅'
    x.original.add_paragraph(f'截至{point(end)}，发行人资产总计为{a:.2f}{unit}，'
        f'较上年末{delta}{b:.2f}{unit}，{rate}为{b/a:.2f}%，占资产总计的比例为{b/a:.2f}%。')
    x.original.add_paragraph(f'截至{point(end)}，其中受限货币资金为{b:.2f}{unit}。')
    x.original.add_paragraph(f'截至{point(end)}，资产总计不超过{a:.2f}{unit}。')
    x.original.add_paragraph(f'截至{point(end)}，担保人资产总计为{b:.2f}{unit}。')
    x.original.add_paragraph(f'历史截至{point(base)}发行人资产总计为{b:.2f}{unit}。')
    return x


class NarrativeTypeTests(unittest.TestCase):
    def test_all_types_dependencies_and_reasons_survive_mechanism_transformations(self):
        for transform in ('identity','rename','scale','perturb','unit','annual','half','quarter','width'):
            for case in ('update','correct','missing','ambiguous'):
                for synonym in (False,True):
                    with self.subTest(transform=transform,case=case,synonym=synonym):
                        x=mixed(case,transform,synonym);plan=document_plan(x)
                        prose=[p for p in plan['positions'] if p['kind']=='prose']
                        self.assertEqual(set(VALUE_TYPES),{p['value_type'] for p in prose})
                        self.assertTrue(all(p['dependencies'] and p['dependency_status'] in ('resolvable','unresolved') for p in prose))
                        self.assertFalse(any(p.get('reason')=='narrative_delta_or_subset' for p in prose))
                        for p in prose:
                            if p['value_type'] in ('delta','rate','share'):
                                self.assertIn(p['calculation_status'],('calculated','unresolved'))
                            if p['dependency_status']=='unresolved':self.assertTrue(p['dependency_reasons'])
                        report=f.audit(plan,f.layout_document(x.original._element.body))
                        self.assertEqual({p['id'] for p in plan['positions']},{p['id'] for p in report['positions']})
                        self.assertEqual(report['inventory'],plan['inventory'])
                        self.assertTrue(set(f.summary(report)['reason_counts'])<=set(REASON_CODES))

    def test_deletion_and_ambiguity_do_not_reduce_the_frozen_denominator(self):
        x=mixed();plan=document_plan(x);expected=plan['inventory']
        for mode in ('deleted','rewritten','duplicated'):
            with self.subTest(mode=mode):
                root=copy.deepcopy(x.original._element);body=root.find(f.q('body'))
                for node in list(body):
                    if node.tag!=f.q('p'):continue
                    text=f.paragraph_text(node)
                    if '较上年末' not in text:continue
                    if mode=='deleted':body.remove(node)
                    elif mode=='duplicated':body.insert(list(body).index(node),copy.deepcopy(node))
                    else:f.Patcher(root,False).patch(node,text,'本段仅保留不含金额的概括性说明。')
                report=f.repair_document(root,plan,'Synthetic types',from_fixture(x))
                self.assertEqual(expected,report['inventory'])
                self.assertEqual(expected['total'],report['total'])
                self.assertEqual(len(plan['positions']),len(report['positions']))
                self.assertTrue(all(p.get('reason_code') in REASON_CODES for p in report['positions'] if p['verdict'] in ('unresolved','uncovered')))

    def test_generation_time_inventory_cannot_be_silently_truncated(self):
        x=mixed();plan=document_plan(x);original_ids={p['id'] for p in plan['positions']};plan['positions'].pop()
        with self.assertRaisesRegex(ValueError,'financial_inventory_changed'):
            f.audit(plan,f.layout_document(x.original._element.body))
        pending=frozen_pending(plan,'financial_inventory_changed')
        self.assertEqual(original_ids,{p['id'] for p in pending})
        self.assertTrue(all(p['verdict']=='unresolved' for p in pending))

    def test_comparison_basis_is_semantic_and_never_the_nearest_column(self):
        x=mixed();pe=x.data['target']['details']['target_reporting_periods'][0]['end'];y=int(pe[:4])
        self.assertEqual(comparison_period('较年初',pe)[0],f'{y-1}-12-31')
        self.assertEqual(comparison_period('较上年末',pe)[0],f'{y-1}-12-31')
        self.assertEqual(comparison_period('同比',pe)[0],str(y-1)+pe[4:])
        self.assertIsNone(comparison_period('环比',pe)[0])
        self.assertIsNone(comparison_period('较上期',pe)[0])
        plan=document_plan(x)
        change=next(p for p in plan['positions'] if p.get('value_type')=='delta')
        rate=next(p for p in plan['positions'] if p.get('value_type')=='rate')
        self.assertEqual(change['comparison'],rate['comparison'])
        self.assertEqual(rate['dependency_status'],'resolvable')
        share=next(p for p in plan['positions'] if p.get('value_type')=='share')
        self.assertEqual(share['dependency_status'],'unresolved')

    def test_declared_entity_keywords_do_not_change_the_type(self):
        for word in ('增加','同比','受限','不超过'):
            x=mixed();name=word+x.data['target']['issuer_name'];x.data['target']['issuer_name']=name
            for doc in (x.original,x.source):doc.paragraphs[0].text=name
            p=x.original.paragraphs[-1];p.text=p.text.replace('发行人',name)
            plan=document_plan(x)
            self.assertEqual(next(p['value_type'] for p in reversed(plan['positions']) if p['kind']=='prose'),'historical')

    def test_versioned_rules_have_generic_basis_and_counterexamples(self):
        for rule in NARRATIVE_RULES.values():self.assertTrue(rule['basis'] and rule['counterexample'])
