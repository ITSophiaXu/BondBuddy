import hashlib,json,tempfile,unittest
from pathlib import Path
from decimal import Decimal as D
from docx import Document
from openpyxl import load_workbook
from bondbuddy_file_authoring import direct_bank_type_balances as bank
from bondbuddy_file_authoring.direct_obligations import prepare,FinalLocations
from bondbuddy_file_authoring.direct_protection import apply_protected_edits
from test_direct_debt_assertions import job

CLAIM='截至2034年4月末，发行人有息负债余额为100.00万元，占总负债的比例为50.00%。'

def rendered(root,form,lines=(),actual=None,also_formal=False):
    docs,_,_=job(root,[CLAIM],perimeter=form)
    note=Document(root/'note0.docx')
    for line in lines:note.add_paragraph(line)
    note.save(root/'note0.docx')
    if actual or also_formal:
        book=load_workbook(root/'quarter.xlsx')
        ws=book.active
        ws.append(['有息负债合计',actual if actual is not None else 143,110])
        book.save(root/'quarter.xlsx')
    packet=json.loads((root/'input.json').read_bytes())
    for item in packet['materials']:
        item['sha256']=hashlib.sha256((root/item['path']).read_bytes()).hexdigest()
    (root/'input.json').write_text(json.dumps(packet),encoding='utf8')
    plan=prepare(root);ops=json.loads((root/plan['plan']).read_bytes())['operations']
    apply_protected_edits(docs[0],root/'r-marked.docx',root/'r-clean.docx','QA',ops)
    return FinalLocations(root/'r-clean.docx',ops)

class PhysicalPerimeterAndRounding(unittest.TestCase):
    def test_only_the_qualified_witness_is_excluded(self):
        samples=[('table','本次统计仅含银行借款、债券和融资租赁。',False),
                 (True,'发行人以上有息债务数据未包括信托融资本金。',False),
                 ('table','发行人以上债务余额取自2034年4月末。',False),
                 ('table','本次统计仅含银行借款、债券和融资租赁。',True)]
        for form,warning,formal in samples:
            with self.subTest(warning=warning,formal=formal),tempfile.TemporaryDirectory() as name:
                loc=rendered(Path(name),form,['',warning],also_formal=formal)
                self.assertEqual('未核实' in loc.read('docx/t/7/5/1'),not formal)
                self.assertEqual('未核实' in loc.read('docx/t/7/2/2'),not formal)
                self.assertEqual('143.00' in loc.read('docx/p/8'),formal)

    def test_independent_larger_formal_total_is_not_a_known_portfolio_sum(self):
        with tempfile.TemporaryDirectory() as name:
            loc=rendered(Path(name),False,actual=150)
            self.assertEqual(loc.read('docx/t/7/5/1'),'150.00')
            self.assertEqual(loc.read('docx/t/7/2/2'),'46.67')
            self.assertIn('150.00',loc.read('docx/p/8'))
            self.assertIn('60.00%',loc.read('docx/p/8'))
            self.assertTrue(any('差额7.00万元的融资类别待核实' in p.text for p in Document(Path(name)/'r-clean.docx').paragraphs))

    def test_two_indistinguishable_loan_disclosures_straddle_a_display_boundary(self):
        p=((bank.Balance(D('.545'),D('.00001')),bank.Balance()),(bank.Balance(D('.655'),D('.00001')),bank.Balance()))
        self.assertEqual(bank.render({p},0,D(1),'0.55',True),'按附注已披露金额合计约0.66')
        self.assertEqual(bank.render({p},0,D(1),'按附注已披露金额合计约0.55',True),'按附注已披露金额合计约0.66')
        self.assertTrue(bank.interval_matches(bank.Balance(D('.545'),D('.00001')),D(1),'按附注已披露金额合计约0.55'))
