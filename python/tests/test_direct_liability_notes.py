import hashlib
import json
import tempfile
import unittest
from pathlib import Path
from docx import Document
from openpyxl import Workbook
from bondbuddy_file_authoring.direct_obligations import prepare,verify
from bondbuddy_file_authoring.direct_protection import apply_protected_edits
from test_direct_component_share import grid,ISSUER

DUE='一年内到期的非流动负债'
LONG='长期应付款'
LOAN='一年内到期的长期借款'
BOND='一年内到期的应付债券'
LEASE='一年内到期的长期应付款-应付融资租赁款'
OTHER='一年内到期的其他长期负债'
ALPHA='测试甲有限责任公司'
BETA='测试乙有限公司'
GAMMA='测试丙有限公司'


class PhysicalLiabilitySchedules(unittest.TestCase):
    def run_case(self,mode='ok',*,note_tail=None,conflict_rule=False,cutoff=None):
        area=tempfile.TemporaryDirectory()
        self.addCleanup(area.cleanup)
        root=Path(area.name)
        origin=Document()
        origin.add_paragraph(ISSUER)
        origin.add_paragraph('本募集说明书的财务数据均为合并口径。')
        origin.add_paragraph('表2-1 发行人合并资产负债表')
        origin.add_paragraph('单位：万元')
        grid(origin,[['项目','2034年4月末','2033年末'],[DUE,'10.00','9.00'],[LONG,'12.00','11.00']])
        def dated(title,body):
            origin.add_paragraph(title)
            origin.add_paragraph('单位：万元')
            rows=[['项目','2034年4月末','2033年末'],*body]
            header={'header-owner':'母公司口径','header-foreign':'美元','header-scale':'千元',
                    'header-company':'甲乙第三方有限公司','header-forecast':'管理层预测'}
            if DUE in title and mode in header:
                rows[0][1]+='（'+header[mode]+'）'
            if DUE in title and mode in ('existing-target','existing-warning'):
                conflict='本期未核实（原2034-08-31列示31.00）' if mode=='existing-warning' else '31.00'
                for row,value in zip(rows,['2034年8月末','5.00','-','3.00','5.00',conflict,'3.50','-','0.50','12.00']):
                    row.append(value)
            return grid(origin,rows)
        t1=dated('表2-2 最近两年及一期发行人'+DUE+'构成情况',[
            [LOAN,'-' if mode=='historical-loan-blank' else '4.00','3.00'],['其中：信用借款','-','-'],['保证借款','3.00','2.00'],['质押借款','1.00','1.00'],
            [BOND,'2.00','3.00'],[LEASE,'3.00','2.00'],[OTHER,'-','-'],['应付利息','1.00','1.00'],
            ['合计','10.00',{'unrelated-opening':'7.00','rounded-opening':'9.00'}.get(mode,'8.00')]])
        dated('表2-3 发行人最近两年及一期末长期应付款分类情况',[[LONG,'7.00','6.00'],['专项应付款','5.00','5.00'],['合计','12.00','11.00']])
        t2=dated('表2-4 发行人最近两年及一期末长期应付款情况',[
            [ALPHA+('融资租赁' if cutoff else '固定资产融资租赁'),'5.00','4.00'],[BETA+'融资租赁','2.00','2.00'],['合计','7.00','6.00']])
        note=Document()
        note.add_paragraph(ISSUER+'2034年1-8月财务报表附注')
        note.add_paragraph('五、合并财务报表主要项目注释')
        note.add_paragraph('金额单位为人民币元。')
        if cutoff:
            note.add_paragraph('以下项目附注中，“期末”指2034年6月31日数据。')
        note.add_paragraph('（一）'+DUE)
        head=['项目','期末余额','上年年末余额']
        grid(note,[head,[LOAN,'50000','30000'],['其中：质押借款','50000' if mode!='children' else '49000','10000']])
        grid(note,[head,['保证借款','','20000'],[BOND,'30000','30000.10' if mode=='rounded-opening' else '30000'],
                   [LEASE,'35000','20000'],['应付利息','5000','10000'],
                   ['合计','120000' if mode!='due-closing' else '110000','90000.40' if mode=='rounded-opening' else '80000']])
        if note_tail:
            note.add_paragraph(note_tail)
        note.add_paragraph('（二）'+LONG)
        h=['项目','期末余额','年初余额']
        grid(note,[h,[LONG,'80000','60000'],['专项应付款','60000','50000'],['合计','140000','110000']])
        note.add_paragraph('1、长期应付款')
        note.add_paragraph('长期应付款按性质列示')
        grid(note,[h,[ALPHA+'融资租赁','40000','40000'],[BETA+'融资租赁','20000','20000']])
        grid(note,[h,[GAMMA+'融资租赁','20000',''],['合计','80000' if mode!='leases' else '70000','60000']])
        wb=Workbook()
        s=wb.active;s.title='合并资产负债表'
        for row in [[s.title],['编制单位：'+ISSUER,'2034年8月末','单位：元'],['项目','期末余额','年初余额'],
                    [DUE,'120000','90000'],[LONG,'140000','110000']]:
            s.append(row)
        if mode=='rounded-opening':
            s['C4']=90000.10
            s['C4'].number_format='#,##0'
        mats=[]
        for f,role,obj in [('origin.docx','historical',origin),('quarter.docx','notes',note),('actual.xlsx','financial',wb)]:
            if cutoff and role=='notes':
                for tab in obj.tables:
                    for row in tab.rows[1:]:
                        for cell in row.cells[1:]:
                            if cell.text.isdigit():
                                cell.text+='.00'
                if cutoff=='local':
                    obj.add_paragraph('上表期末余额指2034年8月31日。')
            p=root/f;obj.save(p)
            mats.append(dict(path=f,role=role,sha256=hashlib.sha256(p.read_bytes()).hexdigest()))
        before=[dict(end='2034-04-30',scope='consolidated')]
        mats[0]['source_information']=dict(issuer_name=ISSUER,relation='same_issuer',reporting_periods=before)
        data=dict(materials=mats,input_hash='d'*64,baseline_path='origin.docx',baseline_sha256=mats[0]['sha256'],
                  source_reporting_periods=before,target=dict(issuer_name=ISSUER,details=dict(target_reporting_periods=[dict(end='2034-08-31',scope='consolidated')])))
        if conflict_rule:
            rule=root/'rule.md'
            rule.write_text('保留相互冲突的值、版本、时点和来源。',encoding='utf-8')
            data['knowledge']=[dict(path=rule.name,local_path=rule.name,sha256=hashlib.sha256(rule.read_bytes()).hexdigest())]
        (root/'input.json').write_text(json.dumps(data),encoding='utf-8')
        files=prepare(root); ledger=json.loads((root/files['ledger']).read_bytes())
        ops=json.loads((root/files['plan']).read_bytes())['operations']
        apply_protected_edits(root/'origin.docx',root/'marked.docx',root/'clean.docx','QA',ops)
        result=verify(root,'clean.docx')
        self.assertTrue(result['ok'],result['issues'])
        doc=Document(root/'clean.docx')
        return root,doc,ledger,files,t1,t2

    def test_conflicting_closing_date_keeps_maturity_splits_and_lease_parties_at_their_printed_cutoff(self):
        _,doc,ledger,*_=self.run_case(cutoff='chapter',conflict_rule=True)
        due,lease=doc.tables[1],doc.tables[3]
        self.assertIn('原2034-04-30列示1.00',due.cell(4,1).text)
        self.assertIn('原2034-04-30列示3.00',due.cell(3,1).text)
        self.assertIn('原2034-04-30列示-',due.cell(7,1).text)
        self.assertEqual(due.cell(9,1).text,'12.00')
        self.assertIn('原2034-04-30列示5.00',lease.cell(1,1).text)
        self.assertIn('原2034-04-30列示7.00',lease.cell(3,1).text)
        self.assertNotIn(GAMMA+'融资租赁',[r.cells[0].text for r in lease.rows])
        pending=[o['gap_summary'] for o in ledger['obligations'] if o.get('gap_summary')]
        for tokens in [('其中','质押借款','50,000.00元','6月31日','120,000.00元'),
                       ('保证借款','空白','0.00元'),('信用借款','未单列'),(OTHER,'未单列'),
                       (ALPHA+'融资租赁','40,000.00元','6月31日','140,000.00元'),
                       (GAMMA+'融资租赁','20,000.00元')]:
            self.assertTrue(any(all(t in s for t in tokens) and s in [p.text for p in doc.paragraphs]
                                for s in pending),tokens)
        # A local declaration covers only the final physical lease continuation.
        _,doc,*_=self.run_case(cutoff='local',conflict_rule=True)
        lease=doc.tables[3]
        self.assertIn('本期未核实',lease.cell(1,1).text)
        self.assertEqual(next(r.cells[1].text for r in lease.rows if r.cells[0].text==GAMMA+'融资租赁'),'2.00')
        self.assertEqual(lease.rows[-1].cells[1].text,'8.00')

    def test_prior_printed_subtotal_conflict_is_local_to_prior_period(self):
        root,doc,ledger,*_=self.run_case()
        tab=doc.tables[1]
        self.assertEqual(tab.cell(0,1).text,'2034年8月末')
        self.assertEqual([tab.cell(i,1).text for i in [1,4,5,6,8,9]],['5.00','5.00','3.00','3.50','0.50','12.00'])
        self.assertTrue(all('本期未核实' in tab.cell(i,1).text for i in [2,3,7]))
        self.assertEqual(tab.cell(9,2).text,'8.00')
        self.assertTrue(any(x['reason']=='due_opening_printed_total_conflicts_with_statement' for x in ledger['source_issues']))
        for mode in ('children','due-closing','unrelated-opening','historical-loan-blank'):
            _,doc,*_=self.run_case(mode)
            self.assertEqual(doc.tables[1].cell(0,1).text,'2034年4月末',mode)

    def test_comparative_conflict_reaches_the_financial_section_with_locked_rule(self):
        _,doc,*_=self.run_case(conflict_rule=True)
        paragraphs=[p.text for p in doc.paragraphs if '差异原因' in p.text]
        self.assertEqual(len(paragraphs),1)
        self.assertTrue(all(token in paragraphs[0] for token in
            ('2033年12月31日','一年内到期的非流动负债','90,000.00元','80,000.00元','合并资产负债表','附注')))

    def test_attached_declarations_apply_to_the_named_period_and_subject(self):
        for tail,can_use_closing,can_compare in [
                ('上表上年年末余额列实际采用2034年8月末数据。',True,False),
                ('上表年初余额系2033年12月31日。',True,True),
                ('上表为担保人口径。',False,False),
                ('上表期末余额列为担保人口径，年初余额为发行人合并口径。',False,True),
                ('上表期末余额为发行人合并口径，年初余额列为担保人口径。',True,False),
                ('上表期末余额为发行人合并口径而年初余额为担保人口径。',True,False),
                ('上表年初余额实际采用本期期末余额。',True,False),
                ('上表均采用上月末数据。',False,False),
                ('上表期末余额实际采用上月末数据。',False,True)]:
            with self.subTest(tail=tail):
                root,doc,ledger,*_=self.run_case(note_tail=tail,conflict_rule=True)
                self.assertEqual(len([p for p in doc.paragraphs if '差异原因' in p.text]),int(can_compare))
                self.assertEqual(any(x['reason']=='due_opening_printed_total_conflicts_with_statement'
                                     for x in ledger['source_issues']),can_compare)
                self.assertEqual(doc.tables[1].cell(5,1).text=='3.00',can_use_closing)
                self.assertEqual(doc.tables[0].cell(1,1).text,'12.00')
                self.assertEqual(doc.tables[1].cell(9,1).text,'12.00')
                self.assertEqual(doc.tables[1].cell(9,2).text,'8.00')
                self.assertEqual(doc.tables[3].cell(2,1).text,'2.00')
                if tail=='上表为担保人口径。':
                    self.assertIn('原2034-04-30列示2.00',doc.tables[1].cell(5,1).text)
                    doc.tables[1].cell(5,1).text='3.00'
                    doc.save(root/'unsupported.docx')
                    self.assertFalse(verify(root,'unsupported.docx')['ok'])

    def test_overlapping_display_intervals_are_not_reported_as_an_opening_difference(self):
        _,doc,ledger,*_=self.run_case('rounded-opening',conflict_rule=True)
        self.assertFalse(any('差异原因' in p.text for p in doc.paragraphs))
        self.assertFalse(any(x['reason']=='due_opening_printed_total_conflicts_with_statement'
                             for x in ledger['source_issues']))
        self.assertEqual(doc.tables[1].cell(9,1).text,'12.00')

    def test_lease_subtotal_scope_and_new_party_need_two_period_component_controls(self):
        root,doc,ledger,files,*_=self.run_case()
        tab=doc.tables[3]
        self.assertEqual(tab.cell(0,1).text,'2034年8月末')
        all_rows={r.cells[0].text:[c.text for c in r.cells] for r in tab.rows}
        self.assertIn('本期未核实',all_rows[ALPHA+'固定资产融资租赁'][1])
        self.assertEqual(all_rows[BETA+'融资租赁'][1:3],['2.00','2.00'])
        self.assertEqual(all_rows[ALPHA+'融资租赁'][1:3],['4.00','原表未单列'])
        self.assertEqual(all_rows[GAMMA+'融资租赁'][1:3],['2.00','原表未单列'])
        self.assertEqual(all_rows['合计'][1:3],['8.00','6.00'])
        canary=next(o for o in ledger['obligations'] if o.get('row_label')==GAMMA+'融资租赁')
        plan=json.loads((root/files['plan']).read_bytes())
        op=next(o for o in plan['operations'] if o.get('obligation_id')==canary['id'])
        canary['cells'][1]=op['cells'][1]='3.73'
        (root/files['ledger']).write_text(json.dumps(ledger),encoding='utf-8')
        (root/files['plan']).write_text(json.dumps(plan),encoding='utf-8')
        row=next(row for row in tab.rows if row.cells[0].text==GAMMA+'融资租赁')
        row.cells[1].text='3.73'
        doc.save(root/'tampered.docx')
        self.assertTrue(any(x.get('id')==canary['id'] for x in verify(root,'tampered.docx')['issues']))
        _,doc,*_=self.run_case('leases')
        self.assertEqual(doc.tables[3].cell(0,1).text,'2034年4月末')

    def test_existing_target_maturity_column_keeps_both_dates_and_marks_wrong_amount(self):
        root,doc,*_=self.run_case('existing-target')
        tab=doc.tables[1]
        self.assertEqual([cell.text for cell in tab.rows[0].cells],['项目','2034年4月末','2033年末','2034年8月末'])
        self.assertEqual(tab.cell(4,3).text,'5.00')
        self.assertEqual(tab.cell(5,3).text,'本期未核实（原2034-08-31列示31.00）')
        self.assertEqual(tab.cell(5,1).text,'2.00')
        tab.cell(5,3).text='31.00'
        doc.save(root/'wrong.docx')
        self.assertFalse(verify(root,'wrong.docx')['ok'])

    def test_parent_header_cannot_take_consolidated_current_values(self):
        from bondbuddy_file_authoring.direct_note_schedule_rollforward import header_basis_safe
        for mode,marker in [('owner','母公司口径'),('foreign','美元'),('scale','千元'),('company','甲乙第三方有限公司'),('forecast','管理层预测')]:
            with self.subTest(marker=marker):
                _,doc,*_=self.run_case('header-'+mode)
                self.assertEqual(doc.tables[1].cell(0,1).text,'2034年4月末（'+marker+'）')
                self.assertEqual(doc.tables[1].cell(9,1).text,'10.00')
                self.assertFalse(header_basis_safe([['项目',marker],['','2034年4月末']],ISSUER,'consolidated','万元'))
        self.assertTrue(header_basis_safe([['项目',ISSUER+'合并口径'],['','2034年4月末（万元）']],ISSUER,'consolidated','万元'))
        for marker in ('韩元','AUD','百万元','乙公司口径'):
            self.assertFalse(header_basis_safe([['项目','2034年4月末（'+marker+'）']],ISSUER,'consolidated','万元'))

    def test_reapplying_existing_target_warning_preserves_original_amount_and_date(self):
        root,doc,*_=self.run_case('existing-warning')
        self.assertEqual(doc.tables[1].cell(5,3).text,'本期未核实（原2034-08-31列示31.00）')
        self.assertTrue(verify(root,'clean.docx')['ok'])
        doc.tables[1].cell(5,3).text='31.00'
        doc.save(root/'tampered.docx')
        result=verify(root,'tampered.docx')
        self.assertFalse(result['ok'])
        self.assertTrue(any(x.get('location','').endswith('/5/3') for x in result['issues']))
