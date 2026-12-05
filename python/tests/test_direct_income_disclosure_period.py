import hashlib
import json
import unittest

from docx import Document
from openpyxl import load_workbook

from bondbuddy_file_authoring.direct_obligations import prepare, verify
from bondbuddy_file_authoring.direct_protection import apply_protected_edits, verify_protected_edits
from test_direct_component_share import grid
import test_direct_income_schedules as fixture


class IncomeDisclosurePeriod(unittest.TestCase):
    def project(self, topic, period, legend='',*,interest_note=None,previous_interest=6,dated_fee=False):
        case=fixture.IncomeSchedules()
        case.setUp()
        self.addCleanup(case.doCleanups)
        case.build()
        root=case.root
        book=load_workbook(root/'quarter.xlsx')
        book.active.cell(6,1).value=topic
        if interest_note is not None:
            page=book.active
            page.insert_cols(2)
            page.cell(3,2,'附注')
            page.cell(6,2,'五（三）')
            page.append(['其中：利息费用',interest_note,7,previous_interest])
            page.append(['利息收入','五（三）',1.5,1.5])
            if dated_fee:
                page.append(['手续费支出','五（三）',0.5,0.5])
        book.save(root/'quarter.xlsx')
        book.close()
        baseline=Document(root/'base.docx')
        baseline.tables[0].cell(3,0).text=topic
        for paragraph in baseline.paragraphs:
            if '财务费用明细' in paragraph.text:
                paragraph.text=paragraph.text.replace('财务费用',topic)
        note=Document(root/'note.docx')
        note.paragraphs[2].text=f'除另有指明者外，“本期”指{period}，“上期”指2030年1-6月，金额单位为人民币元。'
        note.paragraphs[3].text='（三）'+topic
        if topic=='财务费用':
            old=[['利息支出','3.00','4.00','5.00'],['减：利息收入','1.00','1.00','1.00'],
                 ['手续费支出','0.50','0.50','0.50'],['其他','0.50','0.50','0.50']]
            source=[['利息支出','70000.00','60000.00'],['减：利息收入','15000.00','15000.00'],
                    ['手续费支出','5000.00','5000.00'],['其他','-','-']]
        else:
            old=[['投资甲','1.00','1.00','1.00'],['投资乙','1.00','2.00','3.00'],['其他','1.00','1.00','1.00']]
            source=[['投资甲','—','10000.00'],['投资乙','60000.00','30000.00'],['其他','-','10000.00']]
        for doc,rows in ((baseline,[['项目','2031年1-6月','2030年度','2029年度'],*old,['合计','3.00','4.00','5.00']]),
                         (note,[['项目','本期金额','上期金额'],*source,['合计','60000.00','50000.00']])):
            previous=doc.tables[-1]._tbl
            previous.getparent().remove(previous)
            grid(doc,rows)
        if legend:
            note.add_paragraph(legend)
        baseline.save(root/'base.docx')
        note.save(root/'note.docx')
        data=json.loads((root/'input.json').read_bytes())
        if interest_note is not None:
            rule=root/'rule.md'
            rule.write_text('保留相互冲突的值、版本、时点和来源。',encoding='utf-8')
            data['knowledge']=[dict(path=rule.name,local_path=rule.name,sha256=hashlib.sha256(rule.read_bytes()).hexdigest())]
        for item in data['materials']:
            item['sha256']=hashlib.sha256((root/item['path']).read_bytes()).hexdigest()
        data['baseline_sha256']=data['materials'][0]['sha256']
        (root/'input.json').write_text(json.dumps(data),encoding='utf-8')
        paths=prepare(root)
        ops=json.loads((root/paths['plan']).read_bytes())['operations']
        clean,tracked=root/'clean.docx',root/'tracked.docx'
        apply_protected_edits(root/'base.docx',tracked,clean,'QA',ops)
        self.assertEqual(verify_protected_edits(root/'base.docx',tracked,clean,'QA',ops)['status'],'passed')
        checked=verify(root,clean.name)
        self.assertTrue(checked['ok'],checked['issues'])
        word=Document(clean)
        messages={p.text for p in word.paragraphs} & {p.get('disclosure') for p in checked['pending']}
        self.period_rows=' '.join(s for s in messages if s.startswith('本表分项期间说明'))
        return [r.cells[1].text for r in word.tables[-1].rows], ' '.join(sorted(messages))

    def test_residual_refers_to_the_period_of_its_operands(self):
        column,text=self.project('财务费用','2031年1-6月')
        self.assertEqual(column[-2:],['本期未核实（原2031-06-30列示0.50）','6.00'])
        self.assertTrue(all(k in text for k in ('其他','暂算','0.00元','1-6月','待核')))
        dated,_=self.project('财务费用','2031年1-9月')
        self.assertEqual(dated[-2:],['0.00','6.00'])

    def test_expensed_interest_requires_the_primary_rows_note_reference_and_comparative(self):
        for ref,prior,unproved in [('五（三）',6,False),('五（四）',6,True),('五（三）',5,True)]:
            with self.subTest(reference=ref,prior=prior):
                self.project('财务费用','2031年1-6月',interest_note=ref,previous_interest=prior)
                self.assertIn('手续费支出',self.period_rows)
                self.assertNotIn('减:利息收入',self.period_rows)
                self.assertEqual('／利息支出' in self.period_rows,unproved)

    def test_only_the_uncorroborated_operand_limits_the_fee_residual(self):
        column,text=self.project('财务费用','2031年1-6月',interest_note='五（三）')
        self.assertIn('本期未核实',column[-2])
        self.assertIn('手续费支出及据此暂算的其他净额',text)
        column,text=self.project('财务费用','2031年1-6月',interest_note='五（三）',dated_fee=True)
        self.assertEqual(column[-2:],['0.00','6.00'])
        self.assertNotIn('据此暂算',text)

    def test_dash_is_a_physical_marker_in_its_own_column(self):
        for legend,expected in [('', '图例'),('上表横线均表示本期金额为零。','零')]:
            with self.subTest(legend=legend):
                column,text=self.project('投资收益','2031年1-6月',legend)
                self.assertEqual([column[i] for i in (1,3,4)],['本期未核实（原2031-06-30列示1.00）']*2+['6.00'])
                self.assertTrue(all(k in text for k in ('投资甲','其他','“—”','“-”','1-6月',expected,'待核')))
        dated,_=self.project('投资收益','2031年1-9月','上表横线均表示本期金额为零。')
        self.assertEqual([dated[i] for i in (1,3,4)],['0.00','0.00','6.00'])

    def test_comparative_marker_and_wrong_issuer_have_no_current_marker_proof(self):
        from types import SimpleNamespace
        from bondbuddy_file_authoring.direct_note_period_limits import source_columns
        from test_direct_asset_note_columns import block
        owner='合成西海实业有限公司'
        note=[dict(index=0,text=owner+'2031年1-9月财务报表附注'),
              dict(index=1,text='三、合并财务报表项目附注'),
              dict(index=2,text='“本期”指2031年1-6月，单位：元。'),
              dict(index=3,text='（一）投资收益'),
              block(4,[['项目','上期金额','本期金额'],['投资甲','—','-'],['投资乙','-','25.00']])]
        def find(issuer):
            return source_columns(SimpleNamespace(issuer=issuer,notes=[('n.docx',note)]),'2031-09-30',markers_only=True)
        fields=find(owner)
        self.assertEqual(set(fields),{'n.docx#docx/t/4/1/2'})
        field,=fields.values()
        self.assertEqual((field.row,field.value,field.definition),('投资甲',None,'2031年1-6月'))
        self.assertEqual(find('另一家主体有限公司'),{})
