import hashlib
import json
import unittest
from decimal import Decimal as D
from types import SimpleNamespace
from docx import Document
from bondbuddy_file_authoring import direct_disclosure_status as state
from bondbuddy_file_authoring.direct_component_note import AmbiguousNote
from bondbuddy_file_authoring.direct_note_table_declarations import attached_note_declarations
from bondbuddy_file_authoring.direct_source_facts import word_content
from bondbuddy_file_authoring.direct_obligations import prepare,verify
from bondbuddy_file_authoring.direct_protection import apply_protected_edits,verify_protected_edits
import test_direct_note_schedule_rollforward as fixtures
from test_direct_debt_disclosures import grid,p


class PhysicalDisclosureStates(unittest.TestCase):
    def test_legends_respect_their_measure_source_period_and_referenced_table(self):
        table=grid(1,[['项目','期末余额'],['应付款','']])
        other=grid(3,[['项目','期末余额'],['其他应付款','']])
        read=lambda body,at,kind:attached_note_declarations(body,[at],fixtures.ISSUER,'2034-09-30',kind,1)
        for text,kind in [('本表金额以万元列示。','point'),('本表数据截至2034年9月末，本期为三季度单季。','flow'),
                          ('（1）本表按担保人口径列报。','point')]:
            with self.subTest(text=text),self.assertRaises(AmbiguousNote):
                read([table,p(2,text)],table,kind)
        for text,kind in [('本表空白表示本期发生额为零。','point'),('本表空白表示期末余额为零。','flow'),
                          ('本表空白表示待核实。','point')]:
            with self.subTest(text=text):
                self.assertEqual(read([table,p(2,text)],table,kind),({2},{'blank':'unknown'}))
        above=[table,p(2,'上表空白表示余额为零。'),other]
        self.assertEqual(read(above,table,'point'),({2},{'blank':'zero'}))
        self.assertEqual(read(above,other,'point'),(set(),{}))
        below=[table,p(2,'下表空白表示余额为零。'),other]
        self.assertEqual(read(below,table,'point'),(set(),{}))
        self.assertEqual(read(below,other,'point'),({2},{'blank':'zero'}))
        both=[table,p(2,'注：本表空白或“—”均表示未单独列示。')]
        self.assertEqual(read(both,table,'point'),({2},{'blank':'not_disclosed','dash':'not_disclosed'}))
        refers_to_blank=[table,p(2,'上表横线表示尚待填列的空白。')]
        self.assertEqual(read(refers_to_blank,table,'point'),({2},{'dash':'unknown'}))

    def test_finance_residual_depends_on_signed_history_exact_scope_and_source_precision(self):
        labels={'利息支出':['利息支出','51.00','63.00'],'减:利息收入':['减:利息收入','3.00','5.00'],
                '手续费支出':['手续费支出','2.00','4.00'],'其他':['其他','-','8.00'],'合计':['合计','50.00','70.00']}
        source={'利息支出':'100.00','减:利息收入':'12.00','手续费支出':'3.00','汇兑损失':'5.00','其他':'-','合计':'96.00'}
        def proof(old,printed,total,scale=1):
            return state.residual_amount(old,state.FINANCE,'其他',[1,2],printed,D(total),scale)
        self.assertEqual(proof(labels,source,'96.00'),5)
        self.assertEqual(proof(labels,{**source,'汇兑损失':'-2.00','合计':'89.00'},'89.00'),-2)
        for old,printed,total,scale in [
                ({**labels,'其他融资费用':['其他融资费用','0.00','0.00']},source,'96.00',1),
                ({**labels,'合计':['合计','50.00','88.00']},source,'96.00',1),
                ({**labels,'手续费支出':['手续费支出','','4.00']},source,'96.00',1),
                (labels,{**source,'利息支出':'100'},'96.00',1),
                (labels,{**source,'减:利息收入':'-'},'96.00',1),
                (labels,{**source,'汇兑损失':'7.00'},'96.00',1),
                (labels,source,'96.00',10000)]:
            with self.subTest(old=old,source=printed,scale=scale),self.assertRaises(AmbiguousNote):
                proof(old,printed,total,scale)

    def test_due_residual_does_not_absorb_a_second_unbound_parent_or_a_loan_subtotal(self):
        core=state.BASE_DUE
        rows={k:[k,'10.00','20.00'] for k in core}
        rows[state.OTHER_DUE]=[state.OTHER_DUE,'5.00','0.00']
        rows['合计']=['合计','45.00','80.00']
        current={k:'12.00' for k in core}
        self.assertEqual(state.residual_amount(rows,core,state.OTHER_DUE,[1,2],current,D('48.00'),1),0)
        for surplus in ('一年内到期的其他租赁','其中:保证借款'):
            with self.subTest(surplus=surplus),self.assertRaises(AmbiguousNote):
                state.residual_amount({**rows,surplus:[surplus,'-','-']},core,state.OTHER_DUE,[1],current,D('48.00'),1)
        for text in ('本表仅列示部分项目','其他费用专指中介费用','本表按管理层预测口径列示'):
            self.assertTrue(state.qualified(text))

    def test_caption_with_adjacent_definition_cannot_certify_the_residual(self):
        table=grid(3,[['项目','2034年1-6月'],['其他','0.00'],['合计','10.00']])
        blocks={i['index']:i for i in [p(0,'2034年融资分析。'),p(1,'表5-1 发行人财务费用明细'),p(2,'单位：元'),table]}
        source=SimpleNamespace(blocks=blocks,issuer=fixtures.ISSUER)
        self.assertIn(1,state.local_declarations(source,table)[1])
        for loc,text in [(0,'表中“其他”仅指中介顾问费用。'),(4,'其他财务费用仅指套期保值。'),(4,'本表未包括担保手续费。')]:
            with self.subTest(loc=loc,text=text),self.assertRaises(AmbiguousNote):
                state.local_declarations(SimpleNamespace(blocks={**blocks,loc:p(loc,text)},issuer=source.issuer),table)

    def test_signed_note_markers_retain_identity_and_are_not_interchangeable_with_blanks(self):
        owner=fixtures.ISSUER
        head=['产生投资收益的来源','本期金额','上期金额']
        table=grid(4,[head,['投资甲','—','2.00'],['投资乙','','3.00'],['投资丙','8.00','1.00'],['合计','8.00','6.00']])
        table['source_coords']=table['coords']
        blocks=[p(0,owner+'2034年1-9月财务报表附注'),p(1,'五、合并财务报表项目附注'),
                p(2,'金额单位为人民币元。'),p(3,'（一）投资收益'),table]
        src=lambda body:SimpleNamespace(issuer=owner,notes=[('n.docx',body)])
        physical={f'n.docx#docx/t/4/{r}/{c}' for r in range(5) for c in range(3)}
        found,_,_,_=state.note_rows(src(blocks),'投资收益','2034-09-30',physical)
        self.assertEqual(found['投资甲'],'—')
        self.assertEqual(found['投资乙'],'')
        for body,day,refs in [(blocks,'2034-06-30',physical),(blocks,'2034-09-30',physical-{'n.docx#docx/t/4/1/1'}),
                ([*blocks,p(5,'本表项目仅列示部分投资。')],'2034-09-30',physical),
                ([*blocks,p(5,'本表数据按担保人口径列报。')],'2034-09-30',physical)]:
            with self.subTest(day=day,refs=len(refs)),self.assertRaises(AmbiguousNote):
                state.note_rows(src(body),'投资收益',day,refs)

    def blank_payables(self,tail=''):
        case=fixtures.PhysicalNoteSchedules()
        self.addCleanup(case.doCleanups)
        case.job()
        root=case.verify_root
        note=Document(root/'quarter.docx')
        table=next(t for t in note.tables if any(row.cells[0].text=='应付股利' for row in t.rows))
        for row in table.rows:
            if row.cells[0].text in ('应付利息','应付股利'):row.cells[1].text=''
            if row.cells[0].text=='其他应付款':row.cells[1].text='880000'
        if tail:
            table._tbl.addnext(note.add_paragraph(tail)._p)
        note.save(root/'quarter.docx')
        data=json.loads((root/'input.json').read_bytes())
        next(m for m in data['materials'] if m['path']=='quarter.docx')['sha256']=hashlib.sha256((root/'quarter.docx').read_bytes()).hexdigest()
        (root/'input.json').write_text(json.dumps(data),encoding='utf-8')
        info=prepare(root);ops=json.loads((root/info['plan']).read_bytes())['operations']
        matched=[op for op in ops if op.get('field_binding',{}).get('kind')=='verified_disclosure_state']
        return root,ops,matched

    def test_note_tail_with_another_period_or_owner_blocks_payables_disclosure(self):
        for tail in ('本表期末余额指2036年6月末。','本表为乙方城投有限公司的数据。'):
            with self.subTest(tail=tail):
                root,ops,matched=self.blank_payables(tail)
                self.assertEqual(matched,[])

    def test_incompatible_note_keeps_statement_total_and_each_named_component_independent(self):
        for tail in ('本表期末余额指2036年6月末。','本表为乙方城投有限公司的数据。'):
            with self.subTest(tail=tail):
                root,ops,_=self.blank_payables(tail)
                marked,clean=root/'total-marked.docx',root/'total-clean.docx'
                apply_protected_edits(root/'origin.docx',marked,clean,'QA',ops)
                self.assertEqual(verify_protected_edits(root/'origin.docx',marked,clean,'QA',ops)['status'],'passed')
                self.assertTrue(verify(root,clean)['ok'])
                table=Document(clean).tables[4]
                self.assertEqual(table.cell(0,1).text,'2036年9月末')
                self.assertEqual(table.cell(4,1).text,'88.00')
                self.assertEqual(table.cell(3,1).text,'本期未核实（原2036-06-30列示58.00）')
                self.assertEqual([row.cells[2].text for row in table.rows],['2035年末','3.00','2.00','80.00','85.00'])
                total=next(op for op in ops if op['location']=='docx/t/16/4/1')
                self.assertTrue(any('#xlsx/' in ref for ref in total['evidence']))
                self.assertFalse(any('quarter.docx#docx/t/' in ref for ref in total['evidence']))

    def test_scoped_blank_legend_and_unresolved_markers_do_not_hide_printed_components(self):
        examples=[
            ('上表中留空的期末余额均表示余额为零。','0.00','88.00'),
            ('上表中留空的期末余额均表示尚待填列。','本期未核实（原2036-06-30列示0.00）','88.00'),
            ('上表空白仅表示待核实。','本期未核实（原2036-06-30列示0.00）','88.00'),
            ('上表空白表示未披露；上表空白表示余额为零。','本期未核实（原2036-06-30列示0.00）','88.00'),
            ('上表期末余额指2036年6月末，留空的期末余额均表示余额为零。','本期未核实（原2036-06-30列示0.00）','本期未核实（原2036-06-30列示58.00）'),
            ('上表期末余额为去年末且留空项尚待填列。','本期未核实（原2036-06-30列示0.00）','本期未核实（原2036-06-30列示58.00）'),
            ('上表采用担保人口径，留空的期末余额均表示余额为零。','本期未核实（原2036-06-30列示0.00）','本期未核实（原2036-06-30列示58.00）')]
        for tail,marker,printed in examples:
            with self.subTest(tail=tail):
                root,ops,_=self.blank_payables(tail)
                marked,clean=root/'marker-tracked.docx',root/'marker-clean.docx'
                apply_protected_edits(root/'origin.docx',marked,clean,'QA',ops)
                self.assertEqual(verify_protected_edits(root/'origin.docx',marked,clean,'QA',ops)['status'],'passed')
                self.assertTrue(verify(root,clean)['ok'])
                t=Document(clean).tables[4]
                self.assertEqual([r.cells[1].text for r in t.rows],['2036年9月末',marker,marker,printed,'88.00'])
                self.assertEqual([r.cells[2].text for r in t.rows],['2035年末','3.00','2.00','80.00','85.00'])

    def test_explicit_blank_legend_is_bound_to_physical_output_and_current_period(self):
        for tail,expected in [('注：本表空白表示本期金额为零。','0.00'),
                              ('本表空白表示不适用。','不适用'),
                              ('本表期末余额指2036年9月末。',state.NOT_STATED)]:
            with self.subTest(tail=tail):
                root,ops,matched=self.blank_payables(tail)
                # The authentic zero may already be the historical amount.
                ledger=json.loads((root/prepare(root)['ledger']).read_bytes())['obligations']
                updated=[i for i in ledger if i.get('reason')=='verified_current_disclosure_state']
                self.assertEqual([o['expected'] for o in updated],[expected]*2)
                witness=next(b['index'] for b in word_content(root/'quarter.docx') if b.get('text')==tail)
                self.assertTrue(all(f'quarter.docx#docx/p/{witness}' in o['evidence'] for o in updated))
                marked,clean=root/'legend-marked.docx',root/'legend-clean.docx'
                apply_protected_edits(root/'origin.docx',marked,clean,'QA',ops)
                self.assertEqual(verify_protected_edits(root/'origin.docx',marked,clean,'QA',ops)['status'],'passed')
                self.assertEqual(Document(clean).tables[4].cell(1,1).text,expected)
                self.assertTrue(verify(root,clean)['ok'])

    def test_blank_note_amount_is_a_current_disclosure_state_and_historical_value_is_preserved(self):
        root,ops,matched=self.blank_payables()
        self.assertEqual([o['new'] for o in matched],[state.NOT_STATED]*2)
        marked,clean=root/'checked-marked.docx',root/'checked-clean.docx'
        apply_protected_edits(root/'origin.docx',marked,clean,'QA',ops)
        self.assertEqual(verify_protected_edits(root/'origin.docx',marked,clean,'QA',ops)['status'],'passed')
        self.assertTrue(verify(root,clean)['ok'])
        actual=Document(clean).tables[4]
        self.assertEqual(actual.cell(1,1).text,state.NOT_STATED)
        self.assertEqual(actual.cell(1,2).text,'3.00')
        original_new=matched[0]['new']
        matched[0]['new']=matched[0]['field_binding']['new']='0.01'
        with self.assertRaisesRegex(ValueError,'FIELD_AUTHORITY'):
            apply_protected_edits(root/'origin.docx',marked,clean,'QA',ops)
        self.assertNotEqual(original_new,matched[0]['new'])
