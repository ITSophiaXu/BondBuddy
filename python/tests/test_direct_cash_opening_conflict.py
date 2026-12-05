import hashlib
import json
import tempfile
import unittest
from pathlib import Path

from docx import Document
from openpyxl import Workbook

from bondbuddy_file_authoring.direct_obligations import prepare,verify
from bondbuddy_file_authoring.direct_protection import apply_protected_edits,verify_protected_edits


ISSUER='合成嘉原实业有限公司'
OPENING='期初现金及现金等价物余额'
CLOSING='期末现金及现金等价物余额'
NET='现金及现金等价物净增加额'
REASON='cash_opening_composition_conflict'
RULE='保留相互冲突的值、版本、时点和来源。'


def grid(doc,rows):
    table=doc.add_table(rows=0,cols=3)
    for row in rows:
        for field,value in zip(table.add_row().cells,row):
            field.text=str(value)


class CashOpeningConflict(unittest.TestCase):
    def job(self,*,composition_open=970,roll_prior=970,heading='现金和现金等价物的构成',note_scope='合并',
            issuer=ISSUER,measure='年初余额',rule=RULE,match='2033年1-9月',footnote='',scale='元',existing=None,
            office='合并',closing=1630,roll_cash=1300,roll_equiv='',withdrawal=None):
        area=tempfile.TemporaryDirectory()
        self.addCleanup(area.cleanup)
        root=Path(area.name)
        doc=Document()
        doc.add_paragraph(ISSUER)
        doc.add_paragraph('除特别说明外，财务数据均为合并口径。')
        anchor='3、发行人最近两年及一期合并现金流量表'
        doc.add_paragraph(anchor)
        if existing:doc.add_paragraph(existing)
        doc.add_paragraph('表4-3 发行人最近两年及一期合并现金流量表')
        doc.add_paragraph('单位：元')
        grid(doc,[['项目','2034年1-6月','2033年度'],[NET,100,330],[OPENING,1300,970],[CLOSING,1400,1300]])
        doc.save(root/'base.docx')
        w=Workbook()
        sh=w.active;sh.title=office+'现金流量表'
        for row in ([sh.title],['编制单位：'+ISSUER,'2034年1-9月','单位：元'],['项目','2034年1-9月',match],
                    [NET,330,50],[OPENING,1300,970],[CLOSING,1630,1020]):
            sh.append(row)
        w.save(root/'period.xlsx');w.close()
        doc=Document()
        doc.add_paragraph(issuer+'2034年1-9月财务报表附注')
        doc.add_paragraph('五、'+note_scope+'财务报表项目附注')
        doc.add_paragraph('金额单位为人民币'+scale+'。')
        doc.add_paragraph('（一）现金流量表补充资料')
        doc.add_paragraph('1.现金流量表补充资料')
        grid(doc,[['项目','本期金额','上期金额'],['现金的期末余额',1630,1020],['减：现金的期初余额',roll_cash,roll_prior],
                  ['加：现金等价物的期末余额','',''],['减：现金等价物的期初余额',roll_equiv,''],
                  [NET,330,50]])
        doc.add_paragraph('2.'+heading)
        grid(doc,[['项目','期末余额',measure],['一、现金',closing,800],['其中：库存现金',30,20],
                  ['可随时用于支付的银行存款',1600,780],['二、现金等价物','',''],
                  ['三、'+CLOSING,closing,composition_open]])
        if footnote:doc.add_paragraph(footnote)
        if withdrawal:
            doc.add_paragraph('（二）其他说明')
            doc.add_paragraph(withdrawal)
        doc.save(root/'note.docx')
        (root/'rule.md').write_text(rule,encoding='utf-8')
        def digest(name):
            return hashlib.sha256((root/name).read_bytes()).hexdigest()
        mats=[dict(path=file,role=role,sha256=digest(file)) for file,role in
              [('base.docx','historical'),('period.xlsx','financial'),('note.docx','notes')]]
        old=[dict(scope='consolidated',end='2034-06-30')]
        mats[0]['source_information']=dict(issuer_name=ISSUER,relation='same_issuer',reporting_periods=old)
        data=dict(materials=mats,input_hash='9'*64,baseline_path='base.docx',baseline_sha256=digest('base.docx'),
                  source_reporting_periods=old,knowledge=[dict(local_path='rule.md',path='rule.md',sha256=digest('rule.md'))],
                  target=dict(market='sse',offering='private',issuer_name=ISSUER,details=dict(
                      target_reporting_periods=[dict(scope='consolidated',end='2034-09-30')])))
        (root/'input.json').write_text(json.dumps(data),encoding='utf-8')
        info=prepare(root)
        plan=json.loads((root/info['plan']).read_bytes())['operations']
        items=[i for i in json.loads((root/info['ledger']).read_bytes())['obligations'] if i['reason']==REASON]
        clean,revision=root/'clean.docx',root/'revision.docx'
        apply_protected_edits(root/'base.docx',revision,clean,'QA',plan)
        self.assertEqual(verify_protected_edits(root/'base.docx',revision,clean,'QA',plan)['status'],'passed')
        checks=verify(root,clean)
        return items,checks,Document(clean),anchor

    def test_conflict_keeps_primary_and_compares_printed_axes_at_statement(self):
        items,checks,clean,anchor=self.job()
        item,=items
        self.assertEqual(item['old'],anchor)
        msg=item['expected']
        for term in ('1,300.00元','970.00元','800.00元','年初余额','上年同期','待核实'):
            self.assertIn(term,msg)
        self.assertIn(msg,[p.text for p in clean.paragraphs])
        self.assertEqual(clean.tables[0].cell(2,1).text.replace(',',''),'1300')
        self.assertTrue(any(r.get('id')==item['id'] and '1,300.00元' in r['disclosure'] for r in checks['pending']))
        self.assertFalse(any(i.get('id')==item['id'] for i in checks['issues']))
        self.assertEqual(self.job(existing=msg)[0][0]['status'],'unchanged')
        item,=self.job(composition_open=1150)[0]
        self.assertIn('1,150.00元',item['expected'])
        self.assertNotIn('数值相同',item['expected'])

    def test_equal_or_incompatible_inputs_cannot_assert_conflict(self):
        for options in (dict(composition_open=1300),dict(issuer='合成其他公司'),dict(note_scope='母公司'),
                        dict(rule='按报表更新。'),dict(match='2033年度'),dict(roll_prior=960),dict(scale='万元'),
                        dict(heading='货币资金明细'),dict(measure='上年同期'),dict(office='母公司'),dict(closing=1620),
                        dict(roll_equiv=40),dict(withdrawal='本期“现金和现金等价物的构成”表已撤回。'),
                        dict(footnote='上表已撤回，实际金额另行核实。'),dict(footnote='本表为管理层预测数据。')):
            with self.subTest(options=options):
                self.assertEqual(self.job(**options)[0],[])

    def test_explicit_equivalent_is_added_only_when_reconciled(self):
        item,=self.job(roll_cash=1260,roll_equiv=40,footnote='上表未撤回。')[0]
        self.assertIn('现金及现金等价物的期初数',item['expected'])
        self.assertEqual(self.job(roll_cash=1260,roll_equiv=30)[0],[])
