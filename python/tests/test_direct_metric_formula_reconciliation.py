import hashlib
import json
import unittest
from copy import deepcopy
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import patch

from docx import Document

from bondbuddy_file_authoring import direct_financial_metric_debt as metric
from bondbuddy_file_authoring.direct_obligations import prepare, verify
from bondbuddy_file_authoring.direct_protection import apply_protected_edits, bind_protected_edits, verify_protected_edits
from test_direct_component_share import ISSUER, grid
import test_direct_financial_ratio_schedules as fixtures


class FormulaReconciliation(unittest.TestCase):
    def test_paired_header_rolls_both_dates_only_when_the_same_old_cutoff_applies(self):
        job=fixtures.RollingRatioSchedules()
        self.addCleanup(job.doCleanups)
        job.job()
        root=job.root
        for header,expected,updated in [('2038年1-6月/6月末','2038年1-9月/9月末',True),
                ('2038年1-6月／5月末','2038年1-6月／5月末',False)]:
            doc=Document(root/'base.docx')
            doc.add_paragraph('表8-1 发行人主要盈利能力指标')
            doc.add_paragraph('单位：万元')
            table=grid(doc,[['项目',header,'2037年度/末'],['营业收入','10','12'],['营业成本','8','9'],
                            ['营业毛利率（%）','20.00','25.00']])
            doc.add_paragraph('1.营业毛利率=（营业收入-营业成本）/营业收入')
            doc.save(root/'base.docx')
            manifest=json.loads((root/'input.json').read_bytes())
            manifest['baseline_sha256']=manifest['materials'][0]['sha256']=hashlib.sha256((root/'base.docx').read_bytes()).hexdigest()
            (root/'input.json').write_text(json.dumps(manifest),encoding='utf-8')
            paths=prepare(root)
            plan=json.loads((root/paths['plan']).read_bytes())['operations']
            ops={x['location']:x['new'] for x in plan}
            self.assertEqual(ops.get(f'docx/t/{table}/0/1',header),expected)
            self.assertEqual(f'docx/t/{table}/1/1' in ops,updated)
            if updated:
                clean,tracked=root/'paired-clean.docx',root/'paired-tracked.docx'
                apply_protected_edits(root/'base.docx',tracked,clean,'QA',plan)
                self.assertEqual(verify_protected_edits(root/'base.docx',tracked,clean,'QA',plan)['status'],'passed')
                self.assertTrue(verify(root,clean)['ok'])
                operation=next(o for o in plan if o['location']==f'docx/t/{table}/0/1')
                forged=deepcopy(operation)
                forged['field_binding']['new']=forged['new']='2038年1-9月/10月末'
                self.assertEqual(bind_protected_edits(root/'base.docx','QA',[forged])['status'],'failed')

    def test_formula_takes_full_current_maturities_and_reconciles_principal_independently(self):
        before,day='2050-06-30','2050-09-30'
        old={k:Decimal(n) for k,n in zip((*metric.BALANCES,metric.LEASE,'合计'),('2','3','4','5','6','20'))}
        new={k:Decimal(n) for k,n in zip(metric.BALANCES,('2','12','4','5'))}
        def account(sources,label,scope,period,when,current,refs):
            refs.add(('book:' if current else 'base:')+label)
            return (new if current else old)[label]
        src=SimpleNamespace(blocks={},notes=[('notes',[])],issuer=ISSUER,base='base',para=lambda n:f'base#p/{n}',
                            cell=lambda t,r,c:f'base#t/{r}/{c}')
        table=dict(rows=[['项目','2050年6月末'],['','金额'],*[[k,str(n)] for k,n in old.items()]])
        tables=[(table,'overall','元',{},[(1,'发行人有息负债总体情况'),(2,'单位：元')])]
        index={'short':[1],'line_items':{('一年内到期的非流动负债','应付利息'):[(Decimal(3),'notes#interest')]}}
        current={'lease_net':(Decimal(6),['note#lease']),'current_noncurrent':(Decimal(9),['notes#principal'])}
        with patch.object(metric.debt,'_tables',return_value=(tables,{})),patch.object(metric.debt,'_controls',return_value={}),\
             patch.object(metric.debt,'loan_index',return_value=index),patch.object(metric.debt,'_totals',return_value=current),\
             patch.object(metric,'by_financing_type',return_value=({'base#type'},Decimal(26),{'note#type'})),\
             patch('bondbuddy_file_authoring.direct_financial_ratio_schedules.account',side_effect=account):
            original,actual=metric.debt_basis(None,src,before,day,'consolidated')
            index['line_items'][('一年内到期的非流动负债','应付利息')]=[(Decimal(4),'notes#contradiction')]
            with self.assertRaises(metric.AmbiguousNote):
                metric.debt_basis(None,src,before,day,'consolidated')
        self.assertEqual(original[0],20)
        self.assertEqual(actual[0],29)
        self.assertIn('book:一年内到期的非流动负债',actual[1])
        self.assertIn('note#type',actual[1])

    def history(self,printed='33.00',formula='全部债务/（全部债务+所有者权益）',detail='30',owner='发行人',
                amount_unit='万元',maturity='10',primary=True,prior_equity='75',prior_debt='30',prior_year=2037):
        job=fixtures.RollingRatioSchedules()
        self.addCleanup(job.doCleanups)
        job.job(summary=True)
        root=job.root
        doc=Document(root/'base.docx')
        table_by_index={list(doc.element.body).index(t._tbl):t for t in doc.tables}
        base=doc.tables[0]
        for c,v in zip(base.add_row().cells,['所有者权益合计','60',prior_equity]):
            c.text=v
        if primary:
            for label,value in zip(metric.BALANCES,('5',maturity,'6','7')):
                for c,v in zip(base.add_row().cells,[label,value,value]):
                    c.text=v
        summary=table_by_index[job.m]
        def insert(row,values):
            line=summary.add_row()
            for c,v in zip(line.cells,values):
                c.text=v
            summary.rows[row]._tr.addprevious(line._tr)
        insert(3,['全部债务','30',prior_debt])
        insert(4,['所有者权益','60','75'])
        insert(6,['债务资本比率（%）','33.33',printed])
        note=next(p for p in doc.paragraphs if p.text.startswith('1.流动比率='))
        note.insert_paragraph_before('全部债务='+metric.FORMULA)
        note.insert_paragraph_before('债务资本比率='+formula)
        doc.add_paragraph('表8-2 '+owner+'有息负债总体情况')
        doc.add_paragraph('单位：'+amount_unit)
        grid(doc,[['项目','2038年6月末','2037年末'],['','金额','金额'],
                  ['短期借款','5','5'],['一年内到期的非流动负债','10','10'],['长期借款','6','6'],
                  ['应付债券','7','7'],[metric.LEASE,'2','2'],['合计','30',detail]])
        if prior_year!=2037:
            for block in [*doc.paragraphs,*(p for t in doc.tables for row in t.rows for c in row.cells for p in c.paragraphs)]:
                for run in block.runs:
                    run.text=run.text.replace('2037',str(prior_year))
        doc.save(root/'base.docx')
        data=json.loads((root/'input.json').read_text(encoding='utf8').replace('2037-12-31',f'{prior_year}-12-31'))
        data['baseline_sha256']=data['materials'][0]['sha256']=hashlib.sha256((root/'base.docx').read_bytes()).hexdigest()
        (root/'input.json').write_text(json.dumps(data),encoding='utf-8')
        paths=prepare(root)
        ops=json.loads((root/paths['plan']).read_bytes())['operations']
        return root,ops,f'docx/t/{job.m}/6/2'

    def test_published_historical_financing_basis_survives_an_alternative_formula_in_any_retained_year(self):
        for year in (2036,2037):
            with self.subTest(year=year):
                root,ops,ratio=self.history(maturity='15',printed='28.57',prior_year=year)
                debt=ratio.replace('/6/2','/3/2')
                self.assertFalse(any(o['kind']=='replace' and o['location'] in (debt,ratio) for o in ops))
                clean=root/'historical-clean.docx'
                apply_protected_edits(root/'base.docx',root/'historical-tracked.docx',clean,'QA',ops)
                checked=verify(root,clean)
                self.assertTrue(checked['ok'],checked['issues'])
                disclosure=next(p['disclosure'] for p in checked['pending'] if p.get('disclosure') and
                                str(year)+'年末' in p['disclosure'] and '融资项目账面余额' in p['disclosure'])
                for amount in ('30万元','35万元','28.57%','31.82%'):
                    self.assertIn(amount,disclosure)
                self.assertIn(disclosure,[p.text for p in Document(clean).paragraphs])

    def test_corroborated_annual_ratio_is_corrected_and_both_printed_values_reach_word_and_summary(self):
        root,ops,loc=self.history()
        changes={o['location']:o['new'] for o in ops if o['kind']=='replace'}
        self.assertEqual(changes.get(loc),'28.57')
        note,=[o for o in ops if o['kind']=='insert_after' and '33.00%' in o['new'] and '28.57%' in o['new']]
        for value in ('2037年末','30','75','债务资本比率'):
            self.assertIn(value,note['new'])
        clean,marked=root/'clean.docx',root/'marked.docx'
        apply_protected_edits(root/'base.docx',marked,clean,'QA',ops)
        self.assertEqual(verify_protected_edits(root/'base.docx',marked,clean,'QA',ops)['status'],'passed')
        self.assertIn(note['new'],[p.text for p in Document(clean).paragraphs])
        checked=verify(root,clean)
        self.assertTrue(checked['ok'],checked['issues'])
        self.assertTrue(any(note['new']==gap.get('disclosure') for gap in checked['pending']))
        changed=Document(clean)
        next(p for p in changed.paragraphs if p.text==note['new']).text='年度复核没有差异。'
        changed.save(clean)
        self.assertFalse(verify(root,clean)['ok'])

    def test_rounding_the_two_debt_bases_to_one_displayed_amount_does_not_authorize_replacing_the_ratio(self):
        _,ops,ratio=self.history(maturity='10.1',printed='28.57')
        self.assertFalse(any(o['location']==ratio and o['kind']=='replace' for o in ops))
        note=next(o['new'] for o in ops if o['kind']=='insert_after' and '2037年末融资项目账面余额' in o['new'])
        for value in ('30万元','30.1万元','28.57%','28.64%'):
            self.assertIn(value,note)

    def test_matching_history_and_unbound_operands_are_preserved(self):
        for options in (dict(printed='28.57'),dict(detail='35'),dict(owner='担保人'),dict(amount_unit='亿元'),
                        dict(formula='全部债务/所有者权益')):
            with self.subTest(options=options):
                _,ops,loc=self.history(**options)
                self.assertFalse(any(o['location']==loc for o in ops))
                if 'detail' in options or 'owner' in options or 'amount_unit' in options:
                    self.assertTrue(any('保留原列比例' in o['new'] for o in ops))

    def test_annual_full_maturity_calculation_is_disclosed_alongside_either_published_ratio_basis(self):
        for rate in ('31.82','28.57'):
            with self.subTest(rate=rate):
                root,ops,ratio=self.history(printed=rate,maturity='15')
                values={o['location']:o['new'] for o in ops if o['kind']=='replace'}
                debt=ratio.replace('/6/2','/3/2')
                self.assertNotIn(debt,values)
                self.assertNotIn(ratio,values)
                notes=[o['new'] for o in ops if o['kind']=='insert_after' and '2037年末' in o['new']]
                self.assertTrue(any('全部债务' in text and '融资项目账面余额合计30万元' in text and '35' in text for text in notes))
                self.assertTrue(any('按融资项目账面余额口径复算为28.57%' in text and '31.82%' in text for text in notes))
                apply_protected_edits(root/'base.docx',root/'marked.docx',root/'clean.docx','QA',ops)
                summary=next(t for t in Document(root/'clean.docx').tables if t.cell(0,0).text=='主要财务指标')
                self.assertEqual(summary.cell(3,2).text,'30')
                self.assertEqual(summary.cell(6,2).text,rate)
                checked=verify(root,'clean.docx')
                self.assertTrue(checked['ok'],checked['issues'])
                self.assertTrue(any('按融资项目账面余额口径复算为28.57%' in p.get('disclosure','') and
                                    '31.82%' in p['disclosure'] for p in checked['pending']))

    def test_financing_subtotal_cannot_authorize_an_annual_ratio_without_its_primary_operands(self):
        _,ops,ratio=self.history(primary=False)
        self.assertFalse(any(o['location']==ratio for o in ops))

    def test_missing_equity_confirmation_does_not_hide_a_proven_annual_debt_amount(self):
        _,ops,ratio=self.history(maturity='10',prior_equity='74',prior_debt='31')
        changes={o['location']:o['new'] for o in ops if o['kind']=='replace'}
        self.assertEqual(changes.get(ratio.replace('/6/2','/3/2')),'30')
        self.assertNotIn(ratio,changes)
        self.assertTrue(any('权益' in o['new'] and '待核实' in o['new'] for o in ops if o['kind']=='insert_after'))
