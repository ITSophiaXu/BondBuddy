import hashlib
import json
import tempfile
import unittest
from pathlib import Path

from docx import Document
from openpyxl import Workbook
from bondbuddy_file_authoring.direct_obligations import prepare,verify
from bondbuddy_file_authoring.direct_protection import apply_protected_edits
from test_direct_component_share import ISSUER,grid


class IntangiblePeriod(unittest.TestCase):
    def job(self,conflict=True,*,dated_cost=False):
        area=tempfile.TemporaryDirectory()
        self.addCleanup(area.cleanup)
        root=Path(area.name)
        base=Document()
        for line in (ISSUER,'本募集说明书的财务数据均为合并口径。','表1-1 发行人合并资产负债表','单位：元'):
            base.add_paragraph(line)
        grid(base,[['项目','2037年6月末','2036年末'],['无形资产','85.00','80.00']])
        base.add_paragraph('表1-2 发行人无形资产明细')
        base.add_paragraph('单位：元')
        classes=['其中：软件','土地使用权']
        headings=['一、原价合计','二、累计摊销额合计','三、减值准备金额合计','四、账面价值合计']
        old=[['105.00','65.00','40.00'],['20.00','20.00',''],['','',''],['85.00','45.00','40.00']]
        prior=[['100.00','60.00','40.00'],['20.00','20.00',''],['','',''],['80.00','40.00','40.00']]
        new=[['120.00','70.00','50.00'],['25.00','25.00',''],['','',''],['95.00','45.00','50.00']]
        original=[['项目','2037年6月末','2036年末']]
        note=Document()
        for line in (ISSUER+'2037年1-9月财务报表附注','五、合并财务报表项目附注','除特别说明外，金额单位为人民币元。'):
            note.add_paragraph(line)
        if conflict:
            note.add_paragraph('下列项目附注中，“期末”指2037年6月31日数据。')
        note.add_paragraph('（一）无形资产')
        header=['项目','年初余额','本年增加','本年减少','期末余额']
        all_rows=[]
        for n,head in enumerate(headings):
            section=[]
            for idx,name in enumerate([head,*classes]):
                original.append([name,old[n][idx],prior[n][idx]])
                section.append([name,prior[n][idx],'','',new[n][idx]])
            if dated_cost and n==0:
                grid(note,[header,*section])
                note.add_paragraph('上表“期末”指2037年9月30日。')
            else:
                all_rows.extend(section)
        grid(note,[header,*all_rows])
        grid(base,original)
        book=Workbook(); sheet=book.active; sheet.title='合并资产负债表'
        for row in ([sheet.title],['编制单位：'+ISSUER,'2037年9月末','单位：元'],['项目','期末余额','年初余额'],['无形资产',95,80]):
            sheet.append(row)
        mats=[]
        for file,role,obj in [('origin.docx','historical',base),('quarter.docx','notes',note),('book.xlsx','financial',book)]:
            path=root/file; obj.save(path)
            mats.append(dict(path=file,role=role,sha256=hashlib.sha256(path.read_bytes()).hexdigest()))
        before=[dict(end='2037-06-30',scope='consolidated')]
        mats[0]['source_information']=dict(issuer_name=ISSUER,relation='same_issuer',reporting_periods=before)
        rule=root/'method.md'
        rule.write_text('保留相互冲突的值、版本、时点和来源。',encoding='utf-8')
        data=dict(materials=mats,baseline_path='origin.docx',baseline_sha256=mats[0]['sha256'],input_hash='4'*64,
                  knowledge=[dict(local_path=rule.name,sha256=hashlib.sha256(rule.read_bytes()).hexdigest())],
                  source_reporting_periods=before,target=dict(issuer_name=ISSUER,details=dict(
                      target_reporting_periods=[dict(end='2037-09-30',scope='consolidated')])))
        (root/'input.json').write_text(json.dumps(data),encoding='utf-8')
        bundle=prepare(root)
        ops=json.loads((root/bundle['plan']).read_bytes())['operations']
        apply_protected_edits(root/'origin.docx',root/'marked.docx',root/'clean.docx','Synthetic QA',ops)
        checked=verify(root,'clean.docx')
        self.assertTrue(checked['ok'],checked['issues'])
        return Document(root/'clean.docx'),checked['pending']

    def test_blank_amounts_take_the_periods_of_their_signed_operands(self):
        doc,pending=self.job()
        table=doc.tables[1]
        self.assertEqual(doc.tables[0].cell(1,1).text,'95.00')
        for r in (6,7,8,9):
            self.assertEqual(table.cell(r,1).text,'本期未核实（原2037-06-30列示空白）')
            self.assertEqual(table.cell(r,2).text,'')
        visible=[p.text for p in doc.paragraphs]
        for label in ('土地使用权累计摊销','减值准备合计','软件减值准备','土地使用权减值准备'):
            disclosure,=[s for s in visible if label in s and '暂算' in s]
            self.assertIn('0.00元',disclosure)
            self.assertIn('2037年6月31日',disclosure)
            self.assertTrue(any(g.get('disclosure')==disclosure for g in pending))

    def test_same_period_valid_computation_remains_available(self):
        doc,_=self.job(conflict=False)
        for r in (6,7,8,9):
            self.assertEqual(doc.tables[1].cell(r,1).text,'0.00')

    def test_a_dated_cost_page_does_not_date_an_amortization_operand_on_the_next_page(self):
        doc,_=self.job(dated_cost=True)
        table=doc.tables[1]
        self.assertEqual(table.cell(3,1).text,'50.00')
        self.assertEqual(table.cell(9,1).text,'本期未核实（原2037-06-30列示空白）')

    def test_a_missing_amortization_is_expanded_only_for_the_asset_that_uses_it(self):
        from decimal import Decimal
        from bondbuddy_file_authoring.direct_closed_intangibles import close_rows
        values={('cost','total'):100,('cost','甲'):60,('cost','乙'):40,
                ('depreciation','total'):15,('depreciation','甲'):10,('depreciation','乙'):None,
                ('net','total'):80,('net','甲'):45,('net','乙'):35,
                ('impairment','total'):None,('impairment','甲'):None,('impairment','乙'):None}
        deps={}
        solved=close_rows({k:Decimal(n) if n is not None else None for k,n in values.items()},Decimal(80),deps)
        self.assertEqual(solved['impairment','甲'],5)
        self.assertEqual(solved['depreciation','乙'],5)
        self.assertEqual(deps['impairment','甲'],{('cost','甲'),('depreciation','甲'),('net','甲')})
        self.assertEqual(deps['impairment','乙'],{('cost','乙'),('depreciation','甲'),('depreciation','total'),('net','乙')})
