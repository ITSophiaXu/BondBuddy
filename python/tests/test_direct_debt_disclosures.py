import hashlib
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
        table(notes,[['借款单位','贷款单位','余额'],['借方甲','钱庄甲','60']])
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
        clash=next(x for x in builder.limits if x['reason']=='loan_note_period_definition_conflicts_with_cover')
        self.assertEqual(clash['reconciled'],{'short':True,'long':True})
