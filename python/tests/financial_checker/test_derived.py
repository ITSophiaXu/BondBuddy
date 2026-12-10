import copy
from decimal import Decimal,ROUND_HALF_UP
import unittest
from .test_period_binding import period_document,document_plan,point
from .raw_sources import from_fixture
from bondbuddy_file_authoring import financial_occurrences as f
from bondbuddy_file_authoring.check import resolve_revisions,signature
from bondbuddy_file_authoring.word_patch import serialized
from bondbuddy_file_authoring.financial.derived import calculate


def derived_document(case='update',transform='identity',direction='up',base_kind='year_end'):
    x,_,a,_,end,_,unit=period_document('correct',transform)
    for node in list(x.original._element.body):
        if node.tag==f.q('p') and '资产总计为' in f.paragraph_text(node):x.original._element.body.remove(node)
    base=(a/2 if direction=='up' else a*2 if direction=='down' else a if direction=='flat' else Decimal(0) if direction=='zero' else -a).quantize(Decimal('.01'))
    y=int(end[:4]);pe=f'{y-1}-12-31' if base_kind=='year_end' else str(y-1)+end[4:]
    if case!='missing':
        x.source.add_paragraph('发行人合并资产负债表 单位：'+unit)
        t=x.source.add_table(rows=2,cols=2)
        for row,vs in zip(t.rows,[['项目',point(pe)],['资产总计',str(base)]]):
            for c,v in zip(row.cells,vs):c.text=v
        if case=='ambiguous':
            other=copy.deepcopy(t._tbl);other.findall(f.q('tr'))[1].findall(f.q('tc'))[1].find('.//'+f.q('t')).text=str(base+a)
            x.source._element.body.insert(len(x.source._element.body)-1,other)
    delta=a-base;rate=abs(delta/base*100) if base>0 else None
    correct=case=='correct';word='增加' if delta>0 else '减少' if delta<0 else '变动'
    rateword='增幅' if delta>0 else '减幅' if delta<0 else '变动率'
    shown=abs(delta) if correct else a/7;shown_rate=rate if correct and rate is not None else Decimal('3.21')
    comparison='较上年末' if base_kind=='year_end' else '同比'
    text=f'截至{point(end)}，发行人资产总计为{a:.2f}{unit}，{comparison}{word if correct else "增加"}{shown:.2f}{unit}，{rateword if correct else "增幅"}为{shown_rate:.2f}%。'
    x.original.add_paragraph(text)
    return x,delta,rate,unit


class DerivedTests(unittest.TestCase):
    def test_share_and_sum_complete_missing_conflicting_and_correct(self):
        for kind in ('share','sum'):
            for case in ('update','correct','missing','ambiguous'):
                for transform in ('identity','rename','scale','perturb','unit','half','quarter'):
                    with self.subTest(kind=kind,case=case,transform=transform):
                        x,_,a,_,end,_,u=period_document('correct',transform)
                        for n in list(x.original._element.body):
                            if n.tag==f.q('p') and '资产总计为' in f.paragraph_text(n):x.original._element.body.remove(n)
                        value=(a/4).quantize(Decimal('.01'));expected=value/a*100 if kind=='share' else value*3
                        if kind=='share':
                            x.source.tables[0].add_row().cells[0].text='货币资金'
                            x.source.tables[0].rows[-1].cells[1].text=str(value)
                            row=x.original.tables[0].add_row();row.cells[0].text='货币资金';row.cells[1].text=str(value)
                            label=f'发行人货币资金占资产总计的比例为{expected if case=="correct" else expected/2:.2f}%。'
                            if case=='missing':x.source.tables[0]._tbl.remove(x.source.tables[0].rows[-1]._tr)
                            if case=='ambiguous':
                                row=x.source.tables[0].add_row();row.cells[0].text='货币资金';row.cells[1].text=str(value*2)
                        else:
                            x.source.add_paragraph('发行人合并利润表 单位：'+u)
                            t=x.source.add_table(rows=1,cols=2);t.cell(0,0).text='项目';t.cell(0,1).text=f'{end[:4]}年1—{int(end[5:7])}月'
                            for name in ('销售费用','管理费用','财务费用'):
                                if case=='missing' and name=='财务费用':continue
                                row=t.add_row();row.cells[0].text=name;row.cells[1].text=str(value)
                            if case=='ambiguous':
                                row=t.add_row();row.cells[0].text='财务费用';row.cells[1].text=str(value*2)
                            label=f'发行人期间费用为{expected if case=="correct" else expected/2:.2f}{u}，期间费用=销售费用+管理费用+财务费用。'
                        x.original.add_paragraph(f'截至{point(end)}，'+label)
                        p=document_plan(x);root=x.original._element;before=serialized(root)
                        selected=[r for r in p['positions'] if r.get('derivation',{}).get('kind')==kind]
                        self.assertEqual(len(selected),1)
                        if case in ('missing','ambiguous'):self.assertIsNone(selected[0]['expected'])
                        report=f.repair_document(root,p,'Synthetic derived',from_fixture(x))
                        if case=='update':
                            self.assertIn(f'{expected:,.2f}'+('%' if kind=='share' else u),f.paragraph_text(x.original.paragraphs[-1]._p))
                        else:self.assertEqual(before,serialized(root))

    def test_comparison_bases_are_local_and_subset_is_not_whole_account(self):
        x,*_=derived_document()
        end=x.data['target']['details']['target_reporting_periods'][0]['end']
        text=x.original.paragraphs[-1].text
        x.original.paragraphs[-1].text=text[:-1]+'；'+text[text.index('截至'):].replace('较上年末','同比')
        plan=document_plan(x);ds=[p for p in plan['positions'] if p.get('value_type')=='delta']
        self.assertEqual([p['comparison']['end'] for p in ds],[str(int(end[:4])-1)+'-12-31',str(int(end[:4])-1)+end[4:]])
        x,*_=derived_document();x.original.paragraphs[-1].text=x.original.paragraphs[-1].text.replace('资产总计','有息资产总计')
        p=document_plan(x);self.assertTrue(all(r['expected'] is None for r in p['positions'] if r.get('derivation')))

    def test_change_four_cases_transformations_direction_and_independent_commit(self):
        for transform in ('identity','rename','scale','perturb','half','quarter','annual','unit'):
            for direction in ('up','down','flat'):
                for case in ('update','correct','missing','ambiguous'):
                    with self.subTest(transform=transform,direction=direction,case=case):
                        x,delta,rate,u=derived_document(case,transform,direction);p=document_plan(x);root=x.original._element;before=copy.deepcopy(root)
                        ds=[r for r in p['positions'] if r.get('derivation')]
                        self.assertEqual(len(ds),2)
                        report=f.repair_document(root,p,'Synthetic derived',from_fixture(x))
                        text=f.paragraph_text(x.original.paragraphs[-1]._p)
                        if case=='update':
                            self.assertIn(f'{abs(delta):,.2f}'+u,text);self.assertIn(f'{rate:,.2f}%',text)
                            self.assertTrue(all(r['verdict']=='correct' for r in report['positions'] if r.get('derivation')))
                        else:self.assertEqual(serialized(before),serialized(root))
                        self.assertEqual(signature(resolve_revisions(copy.deepcopy(root),False,'Synthetic derived')),signature(before))
                        first=serialized(root);f.repair_document(root,p,'Synthetic derived',from_fixture(x));self.assertEqual(first,serialized(root))

    def test_nonpositive_base_missing_comparison_and_wrong_expected_are_pending(self):
        for direction in ('zero','negative'):
            x,*_=derived_document(direction=direction);p=document_plan(x)
            rate=next(r for r in p['positions'] if r.get('value_type')=='rate')
            self.assertIsNone(rate['expected']);self.assertIn('nonpositive',rate['reason'])
        x,*_=derived_document();x.original.paragraphs[-1].text=x.original.paragraphs[-1].text.replace('较上年末','较上期')
        p=document_plan(x);self.assertTrue(all(r['expected'] is None for r in p['positions'] if r.get('derivation')))
        x,*_=derived_document();p=document_plan(x)
        for r in p['positions']:
            if r.get('derivation'):r['expected']='17'
        original=serialized(x.original._element);report=f.repair_document(x.original._element,p,'Synthetic derived',from_fixture(x))
        self.assertEqual(original,serialized(x.original._element));self.assertTrue(any(g['status']=='rolled_back' for g in report['groups']))

    def test_formula_arithmetic_and_no_source_balancing(self):
        self.assertEqual(calculate('delta',[Decimal(2),Decimal(7)]),-5)
        self.assertIsNone(calculate('rate',[Decimal(2),Decimal(0)]))
        self.assertIsNone(calculate('rate',[Decimal(2),Decimal(-7)]))
        self.assertEqual(calculate('share',[Decimal(2),Decimal(8)]),25)
        self.assertEqual(calculate('sum',[Decimal(2),Decimal(8)]),10)
        self.assertIsNone(f.formula_fact({}, {'kind':'sum','inputs':[{'value':'2'},{'value':'8'}]},[]))

    def test_explicit_flow_interval_year_on_year_and_missing_component(self):
        x,_,a,_,end,_,u=period_document('correct',flow=True);year=int(end[:4]);base=(a/2).quantize(Decimal('.01'))
        x.source.add_paragraph('发行人合并利润表 单位：'+u);t=x.source.add_table(rows=2,cols=2)
        for row,vs in zip(t.rows,[['项目',f'{year-1}年4—6月'],['营业收入',str(base)]]):
            for c,v in zip(row.cells,vs):c.text=v
        x.original.add_paragraph(f'{year}年4—6月，发行人营业收入同比增加1.00{u}，增幅为1.00%。')
        p=document_plan(x);ds=[r for r in p['positions'] if r.get('derivation')]
        self.assertEqual(len(ds),2);self.assertTrue(all(r['expected'] is not None for r in ds))
        report=f.repair_document(x.original._element,p,'Synthetic derived',from_fixture(x))
        self.assertTrue(all(r['verdict']=='correct' for r in report['positions'] if r.get('derivation')))
        t.cell(0,1).text=f'{year-1}年1—6月';p=document_plan(x)
        self.assertTrue(all(r['expected'] is None for r in p['positions'] if r.get('derivation')))

    def test_signed_generic_changes_are_correct_without_direction_rewording(self):
        x,delta,rate,u=derived_document('correct',direction='down')
        p=x.original.paragraphs[-1];p.text=p.text.replace(f'减少{abs(delta):.2f}',f'变动额为{delta:.2f}').replace(f'减幅为{rate:.2f}',f'变动率为{-rate:.2f}')
        plan=document_plan(x);before=serialized(x.original._element)
        f.repair_document(x.original._element,plan,'Synthetic derived',from_fixture(x))
        self.assertEqual(before,serialized(x.original._element))

    def test_explicit_qualified_inputs_never_borrow_whole_account_values(self):
        for case in ('update','correct','missing','ambiguous'):
            x,*_=derived_document();end=x.data['target']['details']['target_reporting_periods'][0]['end'];base=str(int(end[:4])-1)+'-12-31'
            a=Decimal(x.source.tables[0].cell(1,1).text)/4;b=a/2;u='万元'
            delta=(a-b).quantize(Decimal('.01'),rounding=ROUND_HALF_UP)
            x.original.paragraphs[-1].text=f'截至{point(end)}，发行人有息资产总计为{a if case=="correct" else a/2:.2f}{u}，较上年末增加{delta if case=="correct" else a/3:.2f}{u}，增幅为{100 if case=="correct" else 17:.2f}%。'
            if case!='missing':
                for pe,value in ((end,a),(base,b)):
                    x.source.add_paragraph('发行人合并有息主要财务指标 单位：'+u);t=x.source.add_table(rows=2,cols=2)
                    for row,vs in zip(t.rows,[['项目',point(pe)],['资产总计',str(value)]]):
                        for cell,v in zip(row.cells,vs):cell.text=v
                if case=='ambiguous':
                    t.add_row().cells[0].text='资产总计';t.rows[-1].cells[1].text=str(b*2)
            p=document_plan(x);root=x.original._element;before=serialized(root)
            r=f.repair_document(root,p,'Synthetic derived',from_fixture(x))
            if case=='update':
                self.assertIn(f'{delta:,.2f}万元',f.paragraph_text(x.original.paragraphs[-1]._p))
                self.assertTrue(all(v['verdict']=='correct' for v in r['positions'] if v.get('derivation')))
            elif case=='ambiguous':
                # The current balance is independently known even if the
                # comparative inputs conflict; only derived values stay put.
                before_text=f.paragraph_text(f.xml(before).find(f.q('body'))[-2])
                self.assertEqual([v['value'] for v in f.prose_amounts(before_text)][1:],
                                 [v['value'] for v in f.prose_amounts(f.paragraph_text(x.original.paragraphs[-1]._p))][1:])
            else:self.assertEqual(before,serialized(root))
