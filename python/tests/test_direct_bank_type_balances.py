import tempfile
import unittest
from decimal import Decimal as D
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from bondbuddy_file_authoring import direct_bank_type_balances as bank
from bondbuddy_file_authoring import direct_debt_perimeter as perimeter
from bondbuddy_file_authoring.direct_obligations import FinalLocations
from test_direct_debt_assertions import job,ISSUER


class IssuerSpecificBankBalances(unittest.TestCase):
    def test_complete_portfolio_uses_the_same_issuer_period_and_physical_evidence_for_both_consumers(self):
        from test_direct_debt_disclosures import p,grid
        from bondbuddy_file_authoring.direct_debt_disclosures_source import loan_index
        end='2034-09-30';rel='note.docx'
        head=['序号','借款单位','贷款单位','借款余额','一年内到期的非流动负债','期末净额']
        body=[p(0,ISSUER+'2034年1-9月财务报表附注'),p(1,'五、合并财务报表项目附注'),
              p(2,'金额单位为人民币万元。'),p(3,'（一）长期借款'),
              grid(4,[head,['1','甲企业','青河银行','100','0','100']])]
        control={'长期借款':(D('1000000'),['book.xlsx#xlsx/sheet/D41'])}
        source=SimpleNamespace(issuer=ISSUER,notes=[(rel,body)])
        index=loan_index(body,rel,ISSUER,end,control)
        self.assertEqual(bank.inventory(source,index,end,'long'),set(index['inventory_sources']['long']))
        for field,value in [('lender','云川信托'),('net',D('900000'))]:
            changed=[{**index['long'][0],field:value}]
            with self.subTest(field=field),self.assertRaises(bank.AmbiguousNote):
                bank.inventory(source,{**index,'long':changed},end,'long')
        body[-1]['rows'][0].append('共同贷款人')
        body[-1]['rows'][1].append('云川信托')
        hidden=loan_index(body,rel,ISSUER,end,control)
        self.assertFalse(hidden['complete_contract_inventory']['long'])
        with self.assertRaises(bank.AmbiguousNote):
            bank.inventory(source,hidden,end,'long')

    def test_rounding_cannot_hide_a_second_unnumbered_creditor(self):
        from test_direct_debt_disclosures import p,grid
        from bondbuddy_file_authoring.direct_debt_disclosures_source import loan_index
        end='2034-09-30';rel='note.docx'
        head=['序号','借款单位','贷款单位','借款余额（万元）','一年内到期的非流动负债（万元）','期末净额（万元）']
        body=[p(0,ISSUER+'2034年1-9月财务报表附注'),p(1,'五、合并财务报表项目附注'),
              p(2,'金额单位为人民币万元。'),p(3,'（一）长期借款'),
              grid(4,[['项目','期末余额','年初余额'],['合计','100.40','90.00']]),
              grid(5,[head,['1','甲企业','青河银行','100','0','100'],['','乙企业','云川信托','20.40','20.00','0.40']])]
        controls={'长期借款':(D('1004000'),['book.xlsx#balance'])}
        index=loan_index(body,rel,ISSUER,end,controls)
        source=SimpleNamespace(issuer=ISSUER,notes=[(rel,body)])
        # A rounded accounting check can still accept an incomplete index.
        # Simulate that state even when a newer parser has recovered this row.
        incomplete={**index,'verified':{'long':True},'long':index['long'][:1]}
        with self.assertRaises(bank.AmbiguousNote):bank.inventory(source,incomplete,end,'long')
        body[-1]['rows'][-1][0]='2'
        full=loan_index(body,rel,ISSUER,end,controls)
        self.assertTrue(bank.inventory(source,full,end,'long'))
        with self.assertRaises(bank.AmbiguousNote):bank.identity(full['long'][1]['lender'])
        full['issues']=[dict(reason='loan_note_period_definition_conflicts_with_cover',declared_period='2034-03-31')]
        with self.assertRaises(bank.AmbiguousNote):bank.inventory(source,full,end,'long')
    def test_equal_subsets_agree_only_in_stable_current_cells(self):
        pair=lambda v:(bank.Balance(D(v)),bank.Balance(D(0)))
        old={k:pair(v) for k,v in [('甲',10),('乙',10),('丙',30)]}
        tests={k:[(0,D(1),'10.00')] for k in ('类别一','类别二')}
        tests[bank.OTHER]=[(0,D(1),'30.00')]
        matching=bank.memberships(old,{'甲':pair(8),'乙':pair(8)},tests)
        self.assertEqual(bank.render(matching['类别一'],0,D(1),'10.00'),'8.00')
        divergent=bank.memberships(old,{'甲':pair(8),'乙':pair(9)},tests)
        self.assertIsNone(bank.render(divergent['类别一'],0,D(1),'10.00'))
        self.assertEqual(bank.render(divergent['类别一'],1,D(1),'0.00'),'0.00')
        with self.assertRaises(bank.AmbiguousNote):bank.memberships(old,{'丁':pair(8)},tests)
        with self.assertRaises(bank.AmbiguousNote):bank.memberships(old,old,{**tests,bank.OTHER:[(0,D(1),'20.00')]})

    def test_boundary_needs_same_axis_prior_tie_and_one_published_center(self):
        def balances(a,b):
            return ((bank.Balance(D(a),D('.00001')),bank.Balance()),
                    (bank.Balance(D(b),D('.00001')),bank.Balance()))
        seen=balances('.545','.655')
        self.assertEqual(bank.render({seen},0,D(1),'0.55',True),'按附注已披露金额合计约0.66')
        self.assertIsNone(bank.render({seen},0,D(1),'0.55'))
        self.assertEqual(bank.render({balances('.550','.655')},0,D(1),'0.55',True),'按附注已披露金额合计约0.66')
        self.assertIsNone(bank.render({seen,balances('.545','.6549999')},0,D(1),'0.55',True))

    def test_named_bank_contract_identity_and_numeric_provenance(self):
        self.assertEqual(bank.identity('安江银行股份有限公司城南支行'),bank.identity('安江银行股份有限公司北城分行'))
        for val in ('', '财务公司','安江银行和南河银行','安江银行股份有限公司南河银行支行'):
            with self.assertRaises(bank.AmbiguousNote):bank.identity(val)
        with self.assertRaises(bank.AmbiguousNote):bank.latest({'short':[{}],'long':[{}],'verified':{'short':False,'long':True}},set())
        self.assertEqual(bank.printed('23.59',D(10000)),bank.Balance(D(235900),D(50)))
        with self.assertRaises(bank.AmbiguousNote):
            bank.unambiguous_loan_headers({'rows':[['借款单位','贷款人','借款余额（万元）','贷款余额（元）']]})

    def test_unnamed_template_retains_explicit_disclosures(self):
        raw=['其中：请按企业实际情况列举具体构成','-','','-','-']
        fake=SimpleNamespace(base='x')
        stub=lambda s,t,r,c:f'x#docx/t/0/{r}/{c}'
        with patch('bondbuddy_file_authoring.direct_debt_tenor.physical',side_effect=stub):
            for label,values,valid in [('其他融资',raw,True),('其他融资',[*raw[:2],'0.00',*raw[3:]],False),('融资租赁',raw,False)]:
                data={(1,c):(v,'待核','旧期') for c,v in enumerate(values[1:],1)}
                bank.preserve_unnamed_template(fake,{'rows':[[label],values]},data,set())
                self.assertEqual(data[1,2][1],values[2] if valid else '待核')

    def test_independent_current_disclosure_controls_the_issuer_wide_axis(self):
        paragraph='截至2034年4月末，发行人有息负债余额为100.00万元，占总负债的比例为50.00%。'
        for certified in (True,False):
            with self.subTest(certified=certified),tempfile.TemporaryDirectory() as folder:
                root=Path(folder)
                docs,files,ops=job(root,[paragraph],perimeter=certified)
                actual=FinalLocations(docs[2],ops)
                self.assertEqual(actual.read('docx/t/7/2/1'),'70.00')
                self.assertEqual(actual.read('docx/t/7/5/2'),'100.00')
                self.assertEqual('未核实' in actual.read('docx/t/7/2/2'),not certified)
                self.assertEqual('未核实' in actual.read('docx/t/7/5/1'),not certified)
                self.assertEqual('143.00' in actual.read('docx/p/8'),certified)
                if not certified:
                    import json
                    result=json.loads((root/files['ledger']).read_bytes())['obligations']
                    gap=[v for v in result if v['location']=='docx/p/8' and v.get('disclosed_gap')]
                    self.assertTrue(any('相关占比待核实' in str(v.get('expected')) or '比例待核实' in str(v.get('expected')) for v in gap))
                    self.assertFalse(any(v['location']=='docx/p/8' and v.get('business_questions') for v in result))

    def test_explicit_quarterly_table_and_formal_statement_bind_both_perimeters(self):
        import json
        paragraph='截至2034年4月末，发行人有息负债余额为100.00万元，占总负债的比例为50.00%。'
        for form in ('table','formal','limited_table','wrong_date_table','limited_formal'):
            with self.subTest(form=form),tempfile.TemporaryDirectory() as folder:
                root=Path(folder);docs,files,ops=job(root,[paragraph],perimeter=form)
                actual=FinalLocations(docs[2],ops)
                if form in ('table','formal'):
                    self.assertEqual(actual.read('docx/t/7/5/1'),'143.00')
                    self.assertEqual(actual.read('docx/t/7/2/2'),'48.95')
                    self.assertIn('143.00',actual.read('docx/p/8'))
                    from bondbuddy_file_authoring.direct_obligations import classify_locked_inputs
                    builder,*_=classify_locked_inputs(root,json.loads((root/'input.json').read_bytes()))
                    available=perimeter.published_totals(builder.facts.component_shares,'2034-09-30')
                    self.assertEqual({axis:{v for v,_ in reads} for axis,reads in available.items()},
                                     {'current':{D(670000)},'interest':{D(1430000)}})
                else:
                    self.assertIn('未核实',actual.read('docx/t/7/5/1'))

    def test_a_published_principal_is_separate_from_carrying_amounts_even_when_the_figures_match(self):
        def found(text,after=''):
            lines=[ISSUER+'2034年1-9月财务报表附注','五、合并财务报表项目附注',text,after]
            blocks=[dict(index=i,text=s) for i,s in enumerate(lines)]
            src=SimpleNamespace(issuer=ISSUER,notes=[('n.docx',blocks)])
            return perimeter.published_totals(src,'2034-09-30')
        claim='截至2034年9月末，'+ISSUER+'合并口径有息债务本金总额为10万元。'
        good=found(claim)
        self.assertEqual(good['interest_principal'][0][0],D(100000))
        self.assertFalse(good['interest'])
        for text,tail in [(claim.replace('9月','8月'),''),(claim.replace('合并','母公司'),''),
                          (claim.replace(ISSUER,'其他股份有限公司'),''),(claim.replace('万元','美元'),''),
                          (claim,'上述数据为预测数。'),(claim,'上述余额仅含银行借款。')]:
            self.assertFalse(found(text,tail).get('interest_principal'))
        for value in (D(99999),D(100000)):
            totals={'interest':(value,['book'])}
            perimeter.qualify(totals,'interest',good)
            self.assertIn('interest',totals.get('unverified_perimeter',()))
            self.assertEqual(totals['reported_principal']['interest'][0],D(100000))
            totals={'interest':(value,['book'])}
            perimeter.qualify(totals,'interest',found(claim.replace('本金总额','总额')))
            self.assertEqual('interest' in totals.get('unverified_perimeter',()),value!=D(100000))
