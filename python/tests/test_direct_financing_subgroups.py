import unittest
from decimal import Decimal as D
import hashlib
import json
from pathlib import Path
import tempfile
from zipfile import ZipFile

from docx import Document
from lxml import etree

from bondbuddy_file_authoring import direct_financing_portfolio as portfolio
from bondbuddy_file_authoring import direct_obligations as ob
from bondbuddy_file_authoring.direct_protection import apply_protected_edits, verify_protected_edits
from test_direct_debt_assertions import grid, job


class FinancingSubgroups(unittest.TestCase):
    def test_period_caveat_uses_the_same_loan_security_combination_as_the_reconciled_cell(self):
        from bondbuddy_file_authoring import direct_note_period_limits as limits
        from dataclasses import replace
        table=dict(rows=[['项目','期末余额'],['抵押借款、质押借款、保证借款','91.75']],source_coords=[[0,1],[0,1]])
        item=dict(location='docx/t/7/1/1',kind='table_cell',expected='91.75',reason='verified_security_class',
                  statement_schedule='长期借款',topic='长期借款',unit='万元')
        correct=limits.Printed('notes.docx','期末','2034年6月末','长期借款','明细','保证、抵押、质押借款',
                               '期末余额',D(917500),'元',('note#exact',))
        subset=replace(correct,row='质押借款')
        other=replace(correct,topic='短期借款')
        mismatch=replace(correct,value=D(917600))
        self.assertEqual(limits.printed_matches(item,table,[correct,subset,other,mismatch],'万元'),{correct})
        table['rows'][1][0]='质押借款'
        self.assertEqual(limits.printed_matches(item,table,[correct,subset,other,mismatch],'万元'),{subset})
        table['rows'][1][0]='抵押借款、保证借款'
        self.assertFalse(limits.printed_matches(item,table,[correct,subset,other,mismatch],'万元'))

    def test_bond_classes_require_one_history_class_per_active_instrument_and_both_controls(self):
        balances={'X':dict(total=D(20),current=D(3)), 'Y':dict(total=D(30),current=D(0)),
                  'Z':dict(total=D(0),current=D(0))}
        history=[('X','企业债券',{'doc#x'}),('Y','债务融资工具',{'doc#y'})]
        result=portfolio.bond_groups(balances,history,D(50),D(3))
        full,due,refs=result
        self.assertEqual(full,{'公司债券':0,'企业债券':20,'债务融资工具':30})
        self.assertEqual(due,{'公司债券':0,'企业债券':3,'债务融资工具':0})
        self.assertEqual(refs,{'doc#x','doc#y'})
        for records,whole,short in ((history[:1],50,3),(history+[('Y','公司债券',{'doc#z'})],50,3),
                                    (history,51,3),(history,50,5)):
            self.assertIsNone(portfolio.bond_groups(balances,records,D(whole),D(short)))

    def test_loan_security_reconciles_long_net_and_due_without_double_counting_short_or_credit(self):
        def rec(kind,category,gross,net=None,current=None,**extra):
            entry=dict(kind=kind,category=category,gross=D(gross),**extra)
            if net is not None:entry['net']=D(net)
            if current is not None:entry['current']=D(current)
            return entry
        short=rec('short','信用借款',11)
        guarantee=rec('long','保证借款',39,30,9)
        mortgage=rec('long','保证、抵押借款',50,50)
        records=[short,guarantee,mortgage]
        current=portfolio.loan_security_balances(records)
        self.assertEqual(current,{'short':{'信用借款':(11,11,0)},
                                  'long':{'保证借款':(39,9,30),'保证、抵押借款':(50,0,50)}})
        for invalid in (dict(guarantee,current=D(10)),dict(guarantee,security_disputes=[('保证人','line')]),
                        dict(guarantee,printed_security_category='质押借款'), dict(guarantee,net=D(40))):
            self.assertIsNone(portfolio.loan_security_balances([short,invalid,mortgage]))

    def test_subclass_amounts_use_separate_known_full_and_due_financing_denominators(self):
        def yuan(v):return D(v)*10000
        groups={'short':{'信用借款':(yuan(10),yuan(10),D(0))},
                'long':{'保证借款':(yuan(40),yuan(15),yuan(25))}}
        totals={k:(yuan(n),[]) for k,n in [('bank',50),('bank_current',25),('bonds',30),('bonds_current',5),
                ('lease',20),('lease_current',10),('interest',160),('current',90)]}
        totals['unverified_perimeter']={'interest','current'}
        text=portfolio.security_breakdown(groups,totals)
        for phrase in ('担保贷款40.00万元（40.00%）','担保贷款15.00万元（37.50%）',
                       '长期借款','非流动净额25.00万元','已列融资工具小计100.00万元','一年内列示小计40.00万元'):
            self.assertIn(phrase,text)
        self.assertIn('短期及长期借款一年内列示额合计25.00万元',text)
        self.assertIn('信用借款10.00万元（40.00%）',text)
        self.assertIn('保证借款15.00万元（60.00%）',text)
        self.assertNotIn('全口径的40.00%',text)
        self.assertFalse(portfolio.security_breakdown(groups,dict(totals,bank=(yuan(47),[]))))

    def test_equal_loan_totals_do_not_override_disagreeing_security_components(self):
        scale=D(10000)
        groups={'short':{'信用借款':(10*scale,10*scale,0)},'long':{'保证借款':(40*scale,15*scale,25*scale)}}
        summary={('短期借款','合计'):[(10*scale,'a')],('短期借款','信用借款'):[(10*scale,'b')],
                 ('长期借款','合计'):[(25*scale,'c')],('长期借款','保证借款'):[(25*scale,'d')],
                 ('一年内到期的非流动负债','其中:保证借款'):[(15*scale,'e')]}
        self.assertEqual(portfolio.security_controls(groups,summary),set('abcde'))
        wrong=dict(summary)
        wrong['长期借款','质押借款']=wrong.pop(('长期借款','保证借款'))
        self.assertIsNone(portfolio.security_controls(groups,wrong))
        wrong=dict(summary)
        wrong['一年内到期的非流动负债','其中:保证借款']=[(2*scale,'e')]
        self.assertIsNone(portfolio.security_controls(groups,wrong))

    def test_normal_entry_prints_and_verifies_only_reconciled_security_subgroups(self):
        for contradictory in (False, True):
            with self.subTest(contradictory=contradictory), tempfile.TemporaryDirectory() as work:
                root=Path(work)
                outputs,_,_=job(root,tenor=True,perimeter=False)
                base=Document(outputs[0])
                base.tables[-1].cell(3,0).text='其中担保贷款'
                base.save(outputs[0])
                note=root/'note0.docx'
                doc=Document(note)
                for t,category,value,opening in ((doc.tables[0],'信用借款','40','10'),
                                                (doc.tables[1],'保证借款','26','15')):
                    printed='质押借款' if contradictory and category=='保证借款' else category
                    table=grid(doc,[['项目','期末余额','年初余额'],[printed,value,opening],['合计',value,opening]])
                    t._tbl.addprevious(table._tbl)
                    t._tbl.addprevious(doc.add_paragraph(category+'明细')._p)
                doc.save(note)
                manifest=root/'input.json'
                data=json.loads(manifest.read_bytes())
                for m in data['materials']:
                    m['sha256']=hashlib.sha256((root/m['path']).read_bytes()).hexdigest()
                data['baseline_sha256']=data['materials'][0]['sha256']
                manifest.write_text(json.dumps(data),encoding='utf8')
                paths=ob.prepare(root)
                ops=json.loads((root/paths['plan']).read_bytes())['operations']
                apply_protected_edits(*outputs,'QA',ops)
                self.assertEqual(verify_protected_edits(*outputs,'QA',ops)['status'],'passed')
                verified=ob.verify(root,outputs[-1])
                self.assertTrue(verified['ok'],verified['issues'])
                notes=[p['disclosure'] for p in verified['pending'] if p.get('reason')=='financing_tenor_subclasses']
                self.assertEqual(len(notes),0 if contradictory else 1)
                for path in outputs[1:]:
                    with ZipFile(path) as archive:
                        w={'w':'http://schemas.openxmlformats.org/wordprocessingml/2006/main'}
                        tree=etree.fromstring(archive.read('word/document.xml'))
                        texts=[''.join(p.xpath('.//w:t[not(ancestor::w:del)]/text()',namespaces=w))
                               for p in tree.xpath('//w:body/w:p',namespaces=w)]
                    if contradictory:
                        self.assertFalse(any('本表融资细类' in p for p in texts))
                    else:
                        self.assertEqual(texts.count(notes[0]),1)
                        self.assertIn('担保贷款30.00万元（20.98%）',notes[0])
                        self.assertIn('担保贷款4.00万元（5.97%）',notes[0])
