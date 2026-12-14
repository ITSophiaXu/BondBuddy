import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
import os
from zipfile import ZipFile, ZIP_DEFLATED

from docx import Document
from bondbuddy_file_authoring.check import package, parse_xml, stories
from bondbuddy_file_authoring.direct_delivery import deliver, financial_writeback_enabled
from bondbuddy_file_authoring.word_patch import Patcher, paragraph_text, q, serialized


class DirectDeliveryTests(unittest.TestCase):
    author = 'BondBuddy-test-author'

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.baseline = self.root / 'baseline.docx'
        self.tracked = self.root / 'tracked.docx'
        self.clean = self.root / 'clean.docx'
        doc = Document()
        doc.add_paragraph('任丘市建设投资集团有限公司2024年净资产100万元。')
        doc.add_paragraph('保留的发行条款。')
        doc.save(self.baseline)
        self.parts = package(self.baseline)

    def save_tracked(self):
        with ZipFile(self.tracked, 'w', ZIP_DEFLATED) as archive:
            for name, raw in self.parts.items():
                archive.writestr(name, raw)

    def revise(self):
        root = parse_xml(self.parts['word/document.xml'])
        paragraph = root.find(q('body')).find(q('p'))
        Patcher(root, True, self.author).patch(paragraph, paragraph_text(paragraph),
                                              '任丘市建设投资集团有限公司2025年净资产120万元。')
        self.parts['word/document.xml'] = serialized(root)
        self.save_tracked()

    def checked(self, result_pages, **kwargs):
        with patch('bondbuddy_file_authoring.direct_delivery.shutil.which', return_value='libreoffice'), \
             patch('bondbuddy_file_authoring.direct_delivery.subprocess.run') as command, \
             patch('bondbuddy_file_authoring.direct_delivery.render_pages',
                   side_effect=lambda source, _area, _executable: 10 if source == self.baseline else result_pages):
            command.return_value.stdout = 'LibreOffice 7.4.7.2\n'
            return deliver(self.tracked, self.baseline, self.clean, self.author, 0.7, **kwargs)

    def test_single_revision_has_only_tracked_output_and_render_view_is_disposed(self):
        self.revise()
        original=self.tracked.read_bytes()
        rendered=[]
        def pages(source, area, executable):
            rendered.append(source)
            return 10 if source==self.baseline else 8
        with patch('bondbuddy_file_authoring.direct_delivery.shutil.which',return_value='libreoffice'), \
             patch('bondbuddy_file_authoring.direct_delivery.subprocess.run') as command, \
             patch('bondbuddy_file_authoring.direct_delivery.render_pages',side_effect=pages):
            command.return_value.stdout='LibreOffice test'
            report=deliver(self.tracked,self.baseline,None,self.author,0.7)
        self.assertEqual(report['status'],'passed')
        self.assertFalse(self.clean.exists())
        self.assertEqual(self.tracked.read_bytes(),original)
        self.assertFalse(rendered[1].exists())

    def test_accepts_revision_and_generates_clean_copy(self):
        self.revise()
        report = self.checked(8)
        self.assertEqual(report['status'], 'passed')
        self.assertEqual(report['baseline_pages'], 10)
        self.assertEqual(report['result_pages'], 8)
        self.assertEqual(stories(package(self.tracked), True), stories(package(self.clean)))

    def test_page_loss_returns_mismatch_without_changing_content(self):
        self.revise()
        self.assertEqual(self.checked(6)['status'], 'mismatch')
        self.assertTrue(self.clean.exists())

    def test_untracked_change_cannot_be_delivered(self):
        root = parse_xml(self.parts['word/document.xml'])
        root.find(q('body')).find(q('p')).find('.//' + q('t')).text = '未标修订的修改'
        self.parts['word/document.xml'] = serialized(root)
        self.save_tracked()
        with self.assertRaisesRegex(ValueError, 'WORD_NO_REVISIONS'):
            self.checked(10)


    def test_financial_failure_rolls_back_without_an_extra_render(self):
        import json,hashlib
        self.revise()
        plan=self.root/"financial-plan.json";audit=self.root/"audit.json"
        plan.write_text(json.dumps({"version":"financial-occurrences-v1",
            "baseline_sha256":hashlib.sha256(self.baseline.read_bytes()).hexdigest(),
            "positions":[{"id":"original-position","kind":"unlocated","account":"资产总计",
                          "scope":"consolidated","period":None,"expected":None,"action":"uncovered"}]}),encoding="utf-8")
        original=self.tracked.read_bytes()
        def unsafe_repair(root,*args):
            root.find(q("body")).find(q("p")).find(".//"+q("t")).text="untracked incorrect change"
            return {"version":"financial-occurrences-v1","total":1,"covered":1,"correct":1,"missing":0,
                    "wrong":0,"uncovered":0,"unresolved":0,"positions":[],"corrected":[],"unresolved_sources":[]}
        with patch("bondbuddy_file_authoring.financial_occurrences.repair_document",side_effect=unsafe_repair):
            report=self.checked(10,financial_plan=plan,financial_audit=audit)
        self.assertEqual(self.tracked.read_bytes(),original)
        self.assertEqual(report["financial_check"]["status"],"not_checked")
        self.assertEqual(report["financial_check"]["coverage"]["uncovered"],1)
        self.assertEqual(stories(package(self.tracked),True),stories(package(self.clean),True))
        self.assertIn("financial_repair_rolled_back",audit.read_text(encoding="utf-8"))

    def test_financial_plan_with_wrong_baseline_is_rejected(self):
        import json
        self.revise();plan=self.root/"plan.json"
        plan.write_text(json.dumps({"version":"financial-occurrences-v1","baseline_sha256":"other"}),encoding="utf-8")
        with self.assertRaisesRegex(ValueError,"INPUT_REVISION_CONFLICT"):
            self.checked(10,financial_plan=plan)


    def test_single_revision_financial_repair_preserves_rejection_and_creates_no_clean_artifact(self):
        import hashlib,json
        from test_financial_occurrences import FinancialOccurrenceTests
        fixture=FinancialOccurrenceTests()
        root,parts,plan=fixture.fixture()
        self.parts=parts
        with ZipFile(self.baseline,'w',ZIP_DEFLATED) as archive:
            for name,raw in parts.items():archive.writestr(name,raw)
        fixture.model_table_only(root)
        self.parts['word/document.xml']=serialized(root)
        self.save_tracked()
        plan['baseline_sha256']=hashlib.sha256(self.baseline.read_bytes()).hexdigest()
        plan_path=self.root/'plan.json';audit=self.root/'audit.json'
        plan_path.write_text(json.dumps(plan,ensure_ascii=False),encoding='utf8')
        with patch('bondbuddy_file_authoring.direct_delivery.shutil.which',return_value='libreoffice'), \
             patch('bondbuddy_file_authoring.direct_delivery.subprocess.run') as command, \
             patch('bondbuddy_file_authoring.direct_delivery.render_pages',return_value=10):
            command.return_value.stdout='LibreOffice synthetic'
            report=deliver(self.tracked,self.baseline,None,'BondBuddy-test',0.7,plan_path,audit)
        self.assertFalse(self.clean.exists())
        self.assertGreater(report['financial_check']['corrected'],0)
        self.assertEqual(stories(package(self.tracked),False,'BondBuddy-test'),stories(package(self.baseline),True))
        self.assertNotEqual(stories(package(self.tracked),True),stories(package(self.baseline),True))
        self.assertTrue(audit.exists())

    def test_read_only_switch_preserves_same_period_model_cells_and_reports_findings(self):
        import hashlib,json
        from bondbuddy_file_authoring import financial_occurrences as f
        doc=Document();doc.add_paragraph('锦禾机械制造有限公司');doc.add_paragraph('第五节 财务信息')
        doc.add_paragraph('发行人合并资产负债表 单位：万元')
        table=doc.add_table(rows=2,cols=2)
        for row,values in zip(table.rows,[['项目','2024年末'],['资产总计','50.00']]):
            for cell,value in zip(row.cells,values):cell.text=value
        doc.add_paragraph('保留发行条款。')
        doc.save(self.baseline);self.parts=package(self.baseline)
        root=parse_xml(self.parts['word/document.xml'])
        data={'input_hash':'synthetic','baseline_path':'old.docx','baseline_sha256':hashlib.sha256(self.baseline.read_bytes()).hexdigest(),
              'target':{'issuer_name':'锦禾机械制造有限公司','details':{'target_reporting_periods':[{'end':'2024-12-31'}]}},
              'materials':[{'path':'latest.pdf','role':'audit'}]}
        plan=f.build_plan(data,[{'file':'old.docx','financial':False,'headers':'','blocks':f.layout_document(root.find(q('body')))}])
        cell=root.find(q('body')).find(q('tbl')).findall(q('tr'))[1].findall(q('tc'))[1].find(q('p'))
        Patcher(root,True,self.author).patch(cell,'50.00','75.00')
        paragraph=root.find(q('body')).findall(q('p'))[-1]
        Patcher(root,True,self.author).patch(paragraph,'保留发行条款。','保留发行条款及补充说明。')
        self.parts['word/document.xml']=serialized(root);self.save_tracked()
        original=self.tracked.read_bytes();plan_path=self.root/'plan.json';audit_path=self.root/'audit.json'
        plan_path.write_text(json.dumps(plan,ensure_ascii=False),encoding='utf8')
        for single in (True,False):
            with self.subTest(single=single), patch.dict(os.environ,{'BB_DIRECT_FINANCIAL_WRITEBACK':'0'}), \
                 patch('bondbuddy_file_authoring.financial_occurrences.repair_document',side_effect=AssertionError('Must not write')), \
                 patch('bondbuddy_file_authoring.direct_delivery.shutil.which',return_value='libreoffice'), \
                 patch('bondbuddy_file_authoring.direct_delivery.subprocess.run') as command, \
                 patch('bondbuddy_file_authoring.direct_delivery.render_pages',return_value=10):
                command.return_value.stdout='LibreOffice synthetic'
                result=deliver(self.tracked,self.baseline,None if single else self.clean,self.author,0.7,plan_path,audit_path)
            self.assertEqual(self.tracked.read_bytes(),original)
            self.assertGreater(result['financial_check']['coverage']['unresolved'],0)
            self.assertEqual(result['financial_check']['corrected'],0)
            self.assertFalse(json.loads(audit_path.read_text('utf8'))['writeback_enabled'])
        with patch.dict(os.environ,{'BB_DIRECT_FINANCIAL_WRITEBACK':'1'}), \
             patch('bondbuddy_file_authoring.word_patch.serialized',side_effect=AssertionError('No audited change must preserve the exact input XML')):
            self.checked(10,financial_plan=plan_path)
        self.assertEqual(self.tracked.read_bytes(),original)

    def test_restoration_only_can_deliver_original_as_explicitly_unverified(self):
        import copy,json
        from bondbuddy_file_authoring.word_patch import Patcher,serialized,xml,q,paragraph_text
        from bondbuddy_file_authoring.financial_occurrences import build_plan,layout_document
        from zipfile import ZipFile
        parts=package(self.baseline);root=xml(parts['word/document.xml']);base=copy.deepcopy(root)
        paragraph=next(p for p in root.iter(q('p')) if paragraph_text(p).strip())
        Patcher(root,True,self.author).patch(paragraph,paragraph_text(paragraph),'')
        with ZipFile(self.tracked,'w') as archive:
            for name,raw in parts.items():archive.writestr(name,serialized(root) if name=='word/document.xml' else raw)
        import hashlib
        plan=build_plan({'baseline_path':'old','baseline_sha256':hashlib.sha256(self.baseline.read_bytes()).hexdigest(),'target':{}},
                        [{'file':'old','blocks':layout_document(base.find(q('body')))}])
        plan_path=self.root/'retention-plan.json';plan_path.write_text(json.dumps(plan),encoding='utf8')
        result=self.checked(10,financial_plan=plan_path)
        self.assertGreater(result['financial_check']['restored'],0)
        self.assertEqual(result['financial_check']['status'],'not_checked')

    def test_invalid_writeback_switch_fails_closed(self):
        with patch.dict(os.environ,{},clear=True):self.assertTrue(financial_writeback_enabled())
        with patch.dict(os.environ,{'BB_DIRECT_FINANCIAL_WRITEBACK':'false'}):
            with self.assertRaisesRegex(ValueError,'DIRECT_FINANCIAL_WRITEBACK_INVALID'):
                financial_writeback_enabled()

if __name__ == '__main__':
    unittest.main()
