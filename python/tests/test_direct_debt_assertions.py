import hashlib
import json
import tempfile
import unittest
from pathlib import Path

from docx import Document
from openpyxl import Workbook
from bondbuddy_file_authoring.direct_obligations import prepare,verify,FinalLocations
from bondbuddy_file_authoring.direct_protection import apply_protected_edits,verify_protected_edits


ISSUER='青屿产业有限公司'
BEFORE='2034-04-30'
END='2034-09-30'


def grid(doc,rows):
    t=doc.add_table(rows=0,cols=len(rows[0]))
    for row in rows:
        for cell,txt in zip(t.add_row().cells,row):
            cell.text=txt
    return t


def job(root,paragraphs=(),notes_count=1,tenor=False,perimeter=True,lease_roster=False):
    base=Document()
    base.add_paragraph(ISSUER)
    base.add_paragraph('本募集说明书的财务数据均为合并口径。')
    base.add_paragraph('表1-1 发行人合并资产负债表')
    base.add_paragraph('单位：万元')
    grid(base,[['项目','2034年4月末','2033年末'],['短期借款','20.00','10.00'],['负债合计','200.00','180.00']])
    base.add_paragraph('表1-2 截至2034年4月末发行人有息负债结构')
    base.add_paragraph('单位：万元')
    t=grid(base,[['项目','2034年4月末',''],['','余额','占有息债务的比例'],
                 ['银行贷款','50.00','50.00'],['融资租赁','10.00','10.00'],['公司债券','40.00','40.00'],['合计','100.00','100.00']])
    t.cell(0,1).merge(t.cell(0,2)).text='2034年4月末'
    for p in paragraphs:base.add_paragraph(p)
    if lease_roster:
        base.add_paragraph('表1-5 截至2034年4月末发行人固定资产融资租赁款明细')
        base.add_paragraph('单位：万元')
        grid(base,[['序号','承租方','出租方','租赁期间','期末余额','期末余额'],
                   ['','','','','1年内到期的非流动负债','期末净额'],
                   ['1','甲产业有限公司','乙租赁有限公司','2033.3.15-2038.3.15','6.70','3.30'],
                   ['合计','','','','6.70','3.30']])
    if tenor:
        base.add_paragraph('表1-3 截至2034年9月末发行人合并有息负债期限结构')
        base.add_paragraph('单位：万元')
        t=grid(base,[['项目','一年以内（含1年）','','2034年9月末','','2034年4月末',''],
                     ['','金额','占比','金额','占比','金额','占比'],
                     ['银行贷款','9.00','60.00','60.07','60.00','50.00','50.00'],
                     ['银行细类','3.00','20.00','2.00','2.00','9.00','9.00'],
                     ['合计','15.00','100.00','100.00','100.00','100.00','100.00']])
        for c in (1,3,5):
            printed=t.cell(0,c).text
            t.cell(0,c).merge(t.cell(0,c+1)).text=printed
    base.save(root/'old.docx')
    note=Document()
    note.add_paragraph(ISSUER+'2034年1-9月财务报表附注')
    note.add_paragraph('五、合并财务报表项目附注')
    note.add_paragraph('金额单位为人民币万元。')
    note.add_paragraph('（一）短期借款')
    grid(note,[['借款单位','贷款单位','余额'],['借方甲','东屿银行','40']])
    note.add_paragraph('（二）长期借款')
    grid(note,[['序号','借款单位','贷款单位','借款余额','一年内到期的非流动负债','期末净额','借款期限'],
               ['1','借方乙','青河银行','30','4','26','2032.2.1-2038.2.1']])
    note.add_paragraph('（三）一年内到期的非流动负债')
    grid(note,[['项目','期末余额'],['一年内到期的长期借款','4'],['一年内到期的应付债券','20'],
               ['一年内到期的长期应付款-应付融资租赁款','3'],['合计','27']])
    note.add_paragraph('（四）应付债券')
    grid(note,[['债券名称','一年内到期非流动负债','期末余额'],['青屿公司债券','20','30']])
    note.add_paragraph('（五）长期应付款')
    grid(note,[['项目','期末余额'],['长期应付款','20'],['专项应付款','10']])
    grid(note,[['项目','期末余额'],['海路有限公司融资租赁','20']])
    if perimeter is True:
        note.add_paragraph('截至2034年9月末，'+ISSUER+'合并口径有息债务本金总额为143.00万元。')
    if perimeter in ('table','limited_table','wrong_date_table'):
        date='2034年4月末' if perimeter=='wrong_date_table' else '2034年9月末'
        note.add_paragraph('截至'+date+'发行人合并口径有息债务期限结构表')
        note.add_paragraph('单位：人民币万元')
        grid(note,[['项目','一年内到期','全部'],['银行贷款','44','70'],['债券融资','20','50'],
                   ['融资租赁','3','23'],['合计','67','143']])
        if perimeter=='limited_table':note.add_paragraph('注：本表仅含银行借款。')
    book=Workbook();sheet=book.active;sheet.title='合并资产负债表'
    for row in [[sheet.title],['编制单位：'+ISSUER,'2034年9月末','单位：万元'],['项目','期末余额','年初余额'],
                ['短期借款',40,10],['长期借款',26,15],['一年内到期的非流动负债',27,18],
                ['应付债券',30,20],['长期应付款',30,15],['负债合计',250,180]]:
        sheet.append(row)
    if perimeter in ('formal','limited_formal'):
        sheet.append(['一年内到期的有息债务总额',67,80])
        sheet.append(['有息负债合计',143,122])
        if perimeter=='limited_formal':sheet.append(['注：上述数据仅含银行借款。'])
    book.save(root/'quarter.xlsx')
    materials=[('old.docx','historical'),('quarter.xlsx','financial')]
    for i in range(notes_count):
        name=f'note{i}.docx';note.save(root/name);materials.append((name,'notes'))
    mats=[dict(path=f,role=role,sha256=hashlib.sha256((root/f).read_bytes()).hexdigest()) for f,role in materials]
    source=[dict(end=BEFORE,scope='consolidated')];target=[dict(end=END,scope='consolidated')]
    mats[0]['source_information']=dict(issuer_name=ISSUER,relation='same_issuer',reporting_periods=source)
    data=dict(materials=mats,input_hash='d'*64,baseline_path='old.docx',baseline_sha256=mats[0]['sha256'],
              source_reporting_periods=source,target=dict(issuer_name=ISSUER,details=dict(target_reporting_periods=target)))
    (root/'input.json').write_text(json.dumps(data),encoding='utf8')
    files=prepare(root);ops=json.loads((root/files['plan']).read_bytes())['operations']
    paths=[root/n for n in ('old.docx','marked.docx','clean.docx')]
    apply_protected_edits(*paths,'QA',ops)
    return paths,files,ops


class PhysicalDebtAssertions(unittest.TestCase):
    def test_lease_contract_schedule_keeps_its_cutoff_and_distinguishes_reported_totals(self):
        with tempfile.TemporaryDirectory() as work:
            root=Path(work)
            paths,_,_=job(root,lease_roster=True)
            checked=verify(root,paths[-1])
            self.assertTrue(checked['ok'],checked['issues'])
            texts=[p['disclosure'] for p in checked['pending'] if p.get('reason')=='lease_contract_roster_date']
            self.assertEqual(len(texts),1)
            self.assertIn(texts[0],[p.text for p in Document(paths[-1]).paragraphs])
            for term in ('2034-04-30','2034-09-30','1笔','6.70万元','3.30万元','10.00万元',
                         '23.00万元','合同','待核实'):
                self.assertIn(term,texts[0])

    def test_scoped_amounts_and_dates_apply_only_to_their_own_assertions(self):
        stale='截至2033年4月末，发行人银行贷款余额为50.00万元。'
        other='截至2034年4月末，担保人银行贷款余额为50.00万元。'
        parent='截至2034年4月末，发行人母公司有息负债余额为100.00万元。'
        narrow='截至2034年4月末，发行人飞机融资租赁余额为10.00万元。'
        projected='截至2034年4月末，发行人银行贷款余额为50.00万元，上述余额为预测数。'
        qualified='截至2034年4月末，发行人银行贷款余额为50.00万元（母公司口径）。'
        real='截至2034年4月末，发行人银行贷款余额为50.00万元。'
        updated='截至2034年9月末，发行人银行贷款余额为70.00万元。'
        interest='截至2034年4月末，发行人有息负债余额为100.00万元，占总负债的比例为50.00%。'
        new_interest='截至2034年9月末，发行人有息负债余额为143.00万元，占总负债的比例为57.20%。'
        lease='截至2034年4月末，发行人融资租赁余额为10.00万元。'
        new_lease='截至2034年9月末，发行人融资租赁余额为23.00万元。'
        postfix=real+'上述余额为预测数。'
        compound=qualified[:-1]+'，'+lease
        paragraphs=[stale,other,parent,narrow,projected,qualified,stale+real,other+real,narrow+interest,lease,postfix,
                    real,'上述金额按担保人口径列示。','以下数据为预测数。',real,compound]
        with tempfile.TemporaryDirectory() as name:
            root=Path(name);paths,files,ops=job(root,paragraphs)
            self.assertEqual(verify_protected_edits(*paths,'QA',ops)['status'],'passed')
            actual=FinalLocations(paths[2],ops)
            expected=[stale,other,parent,narrow,projected,qualified,stale+updated,other+updated,narrow+new_interest,new_lease,
                      postfix,real,paragraphs[12],paragraphs[13],real,qualified[:-1]+'，'+new_lease]
            mismatches=[(i,actual.read(f'docx/p/{8+i}'),v) for i,v in enumerate(expected) if actual.read(f'docx/p/{8+i}')!=v]
            self.assertEqual(mismatches,[])
            result=verify(root,'clean.docx')
            debt_ids={o['id'] for o in json.loads((root/files['ledger']).read_bytes())['obligations'] if o['kind']=='debt_narrative'}
            self.assertFalse(any(i.get('id') in debt_ids for i in result['issues']),result['issues'])
            approved=next(o for o in ops if o['location']=='docx/p/14' and o['kind']=='replace')
            pristine=paths[2].read_bytes()
            doc=Document(paths[2])
            anchor=next(p for p in doc.paragraphs if p.text==stale+updated)
            anchor.text=anchor.text.replace('2033年4月末','2034年9月末',1)
            doc.save(paths[2])
            self.assertIn(approved['obligation_id'],[i.get('id') for i in verify(root,'clean.docx')['issues']])
            paths[2].write_bytes(pristine)
            plan_file=root/files['plan'];plan=json.loads(plan_file.read_bytes())
            next(o for o in plan['operations'] if o['obligation_id']==approved['obligation_id'])['evidence']=['old.docx#docx/p/14']
            plan_file.write_text(json.dumps(plan),encoding='utf8')
            self.assertIn(approved['obligation_id'],[i.get('id') for i in verify(root,'clean.docx')['issues']])

    def test_absent_or_ambiguous_notes_mark_every_current_cell_and_verifier_rejects_erased_warning(self):
        for copies in (0,2):
            with self.subTest(copies=copies),tempfile.TemporaryDirectory() as name:
                root=Path(name);paths,files,ops=job(root,notes_count=copies,tenor=True)
                self.assertEqual(verify_protected_edits(*paths,'QA',ops)['status'],'passed')
                t=Document(paths[2]).tables[-1]
                for r in range(2,5):
                    for c in (1,2,3,4):
                        self.assertIn('原2034-09-30列示',t.cell(r,c).text)
                    for c in (5,6):self.assertEqual(t.cell(r,c).text,Document(paths[0]).tables[-1].cell(r,c).text)
                self.assertTrue(verify(root,'clean.docx')['ok'])
                doc=Document(paths[2]);doc.tables[-1].cell(2,3).text='60.07';doc.save(paths[2])
                self.assertFalse(verify(root,'clean.docx')['ok'])
