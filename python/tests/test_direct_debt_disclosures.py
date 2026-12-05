import hashlib
import json
import tempfile
import unittest
from pathlib import Path

from docx import Document
from openpyxl import Workbook
from bondbuddy_file_authoring.direct_debt_disclosures import bind_debt_disclosures
from bondbuddy_file_authoring.direct_debt_disclosures_source import loan_index
from bondbuddy_file_authoring.direct_obligations import Builder,Facts,FinalLocations
from bondbuddy_file_authoring.direct_protection import apply_protected_edits,verify_protected_edits
from bondbuddy_file_authoring.direct_source_facts import index_sources,word_content


def p(i,text):
    return {'index':i, 'text':text}


def grid(i,rows):
    return {'index':i, 'rows':rows, 'coords':[list(range(len(r))) for r in rows], 'simple':True}


class LoanSourceTests(unittest.TestCase):
    def test_local_note_ownership_date_and_withdrawals_qualify_the_correct_loan_fields(self):
        from docx.shared import Cm
        from test_direct_debt_assertions import job,grid as add_table
        from bondbuddy_file_authoring import direct_obligations as ob
        withdrawal='注：上述短期借款明细中借方甲向东屿银行借款的保证人记录有误，已撤回，实际保证人待核实。'
        for before,after,permitted,unresolved in (
                ('编制单位：合成外部科技有限公司。','',False,False),
                ('截至2034年4月30日。','',False,False),
                ('',withdrawal,True,True),
                ('','注：上述短期借款明细中借方甲向东屿银行借款的保证人记录未被撤回。',True,False),
                ('截至2034年9月30日。','',True,False)):
            with self.subTest(before=before,after=after),tempfile.TemporaryDirectory() as name:
                root=Path(name)
                job(root)
                base=Document(root/'old.docx')
                base.add_paragraph('表三 截至2034年4月末发行人银行贷款明细')
                base.add_paragraph('单位：万元')
                add_table(base,[['借款单位','贷款单位','余额','借款期限'],
                          ['借方甲','东屿银行','19','2033.6.1-2035.6.1'],['借方丙','西港银行','1','2033.5.1-2035.5.1'],
                          ['借方乙','青河银行','30','2032.2.1-2038.2.1'],['合计','','50','']])
                base.save(root/'old.docx')
                note=Document(root/'note0.docx')
                t=note.tables[0]
                t.add_column(Cm(3))
                t.rows[0].cells[-1].text='保证人'
                t.cell(1,2).text='30'
                t.cell(1,3).text='杉岭公司'
                for cell,value in zip(t.add_row().cells,['借方丙','西港银行','10','柘川公司']):
                    cell.text=value
                if before:
                    t._tbl.addprevious(note.add_paragraph(before)._p)
                if after:
                    t._tbl.addnext(note.add_paragraph(after)._p)
                note.save(root/'note0.docx')
                data=json.loads((root/'input.json').read_bytes())
                for m in data['materials']:
                    m['sha256']=hashlib.sha256((root/m['path']).read_bytes()).hexdigest()
                data['baseline_sha256']=next(m['sha256'] for m in data['materials'] if m['path']=='old.docx')
                (root/'input.json').write_text(json.dumps(data),encoding='utf-8')
                paths=ob.prepare(root)
                ops=json.loads((root/paths['plan']).read_bytes())['operations']
                outputs=[root/k for k in ('old.docx','marked.docx','clean.docx')]
                apply_protected_edits(*outputs,'QA',ops)
                self.assertEqual(verify_protected_edits(*outputs,'QA',ops)['status'],'passed')
                checked=ob.verify(root,outputs[-1])
                self.assertTrue(checked['ok'],checked['issues'])
                public=[p['disclosure'] for p in checked['pending'] if p.get('reason')=='historical_loan_term_unconfirmed']
                physical=[p.text for p in Document(outputs[-1]).paragraphs if p.text.startswith('本表借款期限说明。')]
                self.assertEqual(physical,public)
                txt=''.join(public)
                self.assertEqual('杉岭公司' in txt,permitted and not unresolved)
                self.assertEqual('柘川公司' in txt,permitted)
                if unresolved:
                    self.assertIn('保证人待核实',txt)
                    self.assertIn('余额30万元',txt)

    def test_explicit_contract_number_can_identify_a_loan_while_its_dates_remain_unconfirmed(self):
        from bondbuddy_file_authoring.direct_debt_disclosures import _match, _term_note
        issue='合成霖川有限公司'
        note=[p(0,issue+'2032年1-9月财务报表附注'),p(1,'三、合并财务报表项目注释'),p(2,'单位：元'),
              p(3,'（一）短期借款'),p(4,'保证借款'),grid(5,[['借款单位','贷款单位','合同编号','余额'],
              ['借方甲','钱庄甲','A-102','36']])]
        idx=loan_index(note,'notes.docx',issue,'2032-09-30',{'短期借款':(36,['financial.xlsx#A1'])})
        self.assertTrue(idx['verified']['short'])
        record,=idx['short']
        self.assertEqual(record.get('contract_id'),'A-102')
        row=dict(borrower='借方甲',lender='钱庄甲',contract_id='A-102',term='2031.2.3-2033.6.1',cutoff='2032-09-30')
        self.assertIs(_match(row,[record]),record)
        self.assertIsNone(_match({**row,'contract_id':'B-102'},[record]))
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder)
            d=Document()
            caption='表一 截至2032年6月末发行人短期借款明细'
            d.add_paragraph(caption)
            d.add_paragraph('单位：元')
            t=d.add_table(rows=2,cols=5)
            for r,values in enumerate([['借款单位','贷款单位','余额','合同编号','借款期限'],
                                       ['借方甲','钱庄甲','36','A-102',row['term']]]):
                for c,v in enumerate(values):
                    t.cell(r,c).text=v
            base=root/'base.docx'
            d.save(base)
            table=word_content(base)[2]
            fields={'borrower':0,'lender':1,'gross':2,'contract_id':3,'term':4}
            builder=Builder({'baseline_path':'base.docx'},Facts([],issue),[],{}, {})
            _term_note(builder,(table,'short','元',fields,[(0,caption),(1,'单位：元')]),
                       [(1,record,['term'],idx['controls']['short'])],'2032-06-30','2032-09-30')
            marked,clean=root/'marked.docx',root/'clean.docx'
            apply_protected_edits(base,marked,clean,'QA',builder.operations)
            self.assertEqual(verify_protected_edits(base,marked,clean,'QA',builder.operations)['status'],'passed')
            text=Document(clean).paragraphs[1].text
            self.assertIn('合同编号',text)
            self.assertIn('A-102',text)
            self.assertIn('起止日期',text)
            self.assertNotIn('是否为同一合同',text)
            self.assertEqual(text,builder.obligations[0]['gap_summary'])

    def test_foreign_or_unbound_continuation_does_not_inherit_the_bank_rosters_scope_or_unit(self):
        from bondbuddy_file_authoring.direct_debt_disclosures import _tables
        issue='合成霖川有限公司'
        title=p(0,'表十 截至2032年6月末发行人银行贷款明细')
        head=['借款主体','贷款机构','余额','起息日','到期日']
        row=['借方甲','钱庄甲','12','2032.1.1','2032.12.31']
        for declarations,permitted in ((['单位：万元'],True),(['单位：万元','币种：美元'],False),
                                      (['单位：万元','单位：人民币元'],False),
                                      (['单位：万元','编制单位：合成其他主体有限公司'],False)):
            with self.subTest(declarations=declarations):
                blocks=[title,*[p(i,s) for i,s in enumerate(declarations,1)],grid(4,[head,row]),
                        p(5,'续表'),grid(6,[head,row])]
                tables,_=_tables(blocks,'2032-06-30','2032-09-30',issue)
                self.assertEqual([t[0]['index'] for t in tables],[4] if permitted else [])

    def test_fragment_reconciliation_requires_scope_period_and_independent_control(self):
        blocks=[p(0,'模拟甲公司2026年1-9月财务报表附注'),p(1,'三、合并财务报表项目注释'),
                p(2,'金额单位为人民币元'),p(3,'（一）长期借款'),p(4,'1、保证借款'),
                grid(5,[['序号','借款单位','贷款单位','借款余额（万元）'],['1','子公司甲','机构乙','30.00']]),
                p(6,'续表'),grid(7,[['序号','借款单位','一年内到期非流动负债（万元）','期末净额（万元）','借款期限'],
                                    ['1','子公司甲','3.00','27.00','2024.2.1-2028.2.1']])]
        control={'长期借款':(270000,['m.xlsx#C4'])}
        index=loan_index(blocks,'notes.docx','模拟甲公司','2026-09-30',control)
        self.assertEqual(len(index['long']),1)
        row=index['long'][0]
        self.assertEqual((row['gross'],row['net'],row['current']), (300000,270000,30000))
        self.assertEqual(row['term'],'2024.2.1-2028.2.1')
        self.assertTrue(index['verified']['long'])
        self.assertFalse(loan_index(blocks,'notes.docx','模拟甲公司','2026-09-30',{})['verified']['long'])
        self.assertFalse(loan_index(blocks,'notes.docx','模拟甲公司','2026-09-30',
                                   {'长期借款':(310000,['m.xlsx#C4'])})['verified']['long'])

    def test_scoped_schedule_to_two_real_word_tables_and_readback_at_original_anchors(self):
        area=tempfile.TemporaryDirectory()
        self.addCleanup(area.cleanup)
        root=Path(area.name)
        issuer='合成启辰有限公司'
        def table(doc,rows):
            t=doc.add_table(rows=0,cols=len(rows[0]))
            for row in rows:
                for cell,value in zip(t.add_row().cells,row):
                    cell.text=value
        notes=Document()
        for line in (issuer+'2026年1-9月财务报表附注','一、合并财务报表项目注释',
                     '以下金额单位为人民币元，期末指2026年6月31日。','（一）短期借款','保证借款'):
            notes.add_paragraph(line)
        table(notes,[['借款单位','贷款单位','保证人','余额'],['借方甲','钱庄甲','保证方甲','60']])
        notes.add_paragraph('（二）长期借款')
        notes.add_paragraph('1、抵押借款')
        table(notes,[['序号','借款单位','贷款单位','借款余额'],['1','借方乙','钱庄乙','110'],['2','借方丙','钱庄丙','20']])
        table(notes,[['序号','借款单位','期末净额','借款期限'],['1','借方乙','90','2024.2.1-2029.2.1'],
                     ['2','借方丙','15','2026.7.1-2030.7.1']])
        notes.save(root/'notes.docx')
        wb=Workbook()
        sheet=wb.active;sheet.title='合并资产负债表'
        for row in ([issuer],['单位：元'],['项目','2026年9月末'],['短期借款',60],['长期借款',105]):
            sheet.append(row)
        wb.save(root/'stmt.xlsx')
        doc=Document()
        for title,rows in [
                ('长期借款明细',[['序号','借款单位','贷款单位','借款余额','期末净额','借款期限'],
                                 ['1','借方乙','钱庄乙','100','80','2024.2.1-2029.2.1'],
                                 ['合计','','','100','80','—']]),
                ('银行贷款明细',[['序号','借款单位','贷款单位','借款余额','借款期限'],
                                 ['1','借方乙','钱庄乙','100','2024.2.1-2029.2.1'],
                                 ['2','借方甲','钱庄甲','50','2025.9.1-2026.12.1'],
                                 ['合计','','','150','—']])]:
            doc.add_paragraph('表1 截至2026年6月末'+title)
            doc.add_paragraph('单位：元')
            table(doc,rows)
        doc.save(root/'baseline.docx')
        mats=[{'path':name,'role':role,'sha256':hashlib.sha256((root/name).read_bytes()).hexdigest()}
              for name,role in [('notes.docx','notes'),('stmt.xlsx','audit'),('baseline.docx','historical')]]
        data={'baseline_path':'baseline.docx','materials':mats}
        facts,_=index_sources(root,data,issuer)
        builder=Builder(data,Facts(facts,issuer),[],{('consolidated','2026-06-30'):'2026-09-30'}, {})
        bind_debt_disclosures(root,data,builder,word_content(root/'baseline.docx'))
        self.assertEqual(len([o for o in builder.operations if o['kind']=='insert_row']),2)
        paths=[root/s for s in ('baseline.docx','tracked.docx','clean.docx')]
        apply_protected_edits(*paths,'Host',builder.operations)
        self.assertEqual(verify_protected_edits(*paths,'Host',builder.operations)['status'],'passed')
        final=FinalLocations(paths[2],builder.operations)
        for op in builder.operations:
            self.assertEqual(final.read(op['location'],op),op.get('cells',op['new']))
        doc=Document(paths[2])
        self.assertEqual([t.rows[-1].cells[3].text for t in doc.tables],['130','190'])
        self.assertTrue(any(x['reason']=='loan_field_not_disclosed' for x in builder.limits))
        qualifications=[o for o in builder.obligations if o['reason']=='historical_loan_term_unconfirmed']
        self.assertEqual(len(qualifications),1)
        item,=qualifications
        self.assertTrue(item['disclosed_gap'])
        self.assertEqual(item['expected'],item['gap_summary'])
        body=[p.text for p in doc.paragraphs]
        caption=next(i for i,s in enumerate(body) if s.startswith('表') and '银行贷款' in s)
        self.assertEqual(body[caption+1],item['expected'])
        for token in ('借方甲','钱庄甲','保证方甲','2025.9.1-2026.12.1','合同','本期','待核实'):
            self.assertIn(token,item['gap_summary'])
        for actual in ('借方乙','借方丙'):
            self.assertNotIn(actual,item['gap_summary'])
        self.assertTrue(any('/1/2' in v and v.startswith('notes.docx#docx/t/') for v in item['evidence']))
        clash=next(x for x in builder.limits if x['reason']=='loan_note_period_definition_conflicts_with_cover')
        self.assertEqual(clash['reconciled'],{'short':True,'long':True})
