import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from zipfile import ZipFile, ZIP_DEFLATED

from docx import Document
from bondbuddy_file_authoring.check import package, parse_xml, stories
from bondbuddy_file_authoring.direct_delivery import deliver
from bondbuddy_file_authoring.financial_occurrences import VERSION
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
        self.issuer='虚构'+self.root.name+'有限公司'
        doc.add_paragraph(self.issuer+'2024年净资产100万元。')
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
                                              self.issuer+'2025年净资产120万元。')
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
        self.assertEqual(report['page_check']['status'],'passed')
        self.assertFalse(self.clean.exists())
        self.assertEqual(self.tracked.read_bytes(),original)
        self.assertFalse(rendered[1].exists())

    def test_accepts_revision_and_generates_clean_copy(self):
        self.revise()
        report = self.checked(8)
        self.assertEqual(report['page_check']['status'], 'passed')
        self.assertEqual(report['page_check']['baseline_pages'], 10)
        self.assertEqual(report['page_check']['result_pages'], 8)
        self.assertEqual(stories(package(self.tracked), True), stories(package(self.clean)))

    def test_page_loss_returns_mismatch_without_changing_content(self):
        self.revise()
        self.assertEqual(self.checked(6)['page_check']['status'], 'mismatch')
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
        plan.write_text(json.dumps({"version":VERSION,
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
        self.assertEqual(report["financial_check"]["status"],"rolled_back")
        self.assertEqual(report["financial_check"]["coverage"]["uncovered"],1)
        self.assertEqual(stories(package(self.tracked),True),stories(package(self.clean),True))
        self.assertIn("financial_repair_rolled_back",audit.read_text(encoding="utf-8"))

    def test_truncated_intermediate_plan_still_reports_every_frozen_id(self):
        import json,hashlib
        from bondbuddy_file_authoring.financial.narrative_types import inventory
        self.revise();plan=self.root/'truncated-plan.json';audit=self.root/'frozen-audit.json'
        ids=['first-synthetic-position','second-synthetic-position']
        frozen=inventory([{'id':ident} for ident in ids])
        plan.write_text(json.dumps({'version':VERSION,'baseline_sha256':hashlib.sha256(self.baseline.read_bytes()).hexdigest(),
            'positions':[],'inventory':frozen}),encoding='utf-8')
        original=self.tracked.read_bytes();report=self.checked(10,financial_plan=plan,financial_audit=audit)
        self.assertEqual(self.tracked.read_bytes(),original)
        self.assertEqual(report['financial_check']['coverage']['total'],len(ids))
        details=json.loads(audit.read_text(encoding='utf-8'))
        self.assertEqual({p['id'] for p in details['positions']},set(ids))
        self.assertTrue(all(p['verdict']=='uncovered' for p in details['positions']))

    def test_financial_plan_with_wrong_baseline_is_rejected(self):
        import json
        self.revise();plan=self.root/"plan.json"
        plan.write_text(json.dumps({"version":VERSION,"baseline_sha256":"other"}),encoding="utf-8")
        with self.assertRaisesRegex(ValueError,"INPUT_REVISION_CONFLICT"):
            self.checked(10,financial_plan=plan)

    def test_legacy_plan_keeps_denominator_but_never_authorizes_a_financial_write(self):
        import hashlib,json
        self.revise();original=self.tracked.read_bytes();plan=self.root/'legacy.json';audit=self.root/'audit.json'
        plan.write_text(json.dumps({'version':'financial-occurrences-v1',
            'baseline_sha256':hashlib.sha256(self.baseline.read_bytes()).hexdigest(),
            'positions':[{'id':'legacy-position','kind':'cell','account':'资产总计','scope':'consolidated','period':None}]}),encoding='utf-8')
        with patch('bondbuddy_file_authoring.financial_occurrences.repair_document') as repair:
            report=self.checked(10,financial_plan=plan,financial_audit=audit)
        repair.assert_not_called();self.assertEqual(original,self.tracked.read_bytes())
        self.assertEqual(report['financial_check']['status'],'not_checked')
        self.assertEqual(report['financial_check']['coverage']['total'],1)
        self.assertEqual(report['financial_check']['coverage']['unresolved'],1)
        self.assertIn('legacy_plan_identity_rebuild_required',audit.read_text(encoding='utf-8'))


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
        source_manifest=self.root/'sources.json'
        material=fixture.review_sources['materials'][0]
        (self.root/'source.docx').write_bytes(material['content'])
        source_manifest.write_text(json.dumps({'issuer_name':fixture.review_sources['issuer_name'],
            'materials':[{'path':'source.docx','sha256':hashlib.sha256(material['content']).hexdigest()}]}),encoding='utf8')
        with patch('bondbuddy_file_authoring.direct_delivery.shutil.which',return_value='libreoffice'), \
             patch('bondbuddy_file_authoring.direct_delivery.subprocess.run') as command, \
             patch('bondbuddy_file_authoring.direct_delivery.render_pages',return_value=10):
            command.return_value.stdout='LibreOffice synthetic'
            report=deliver(self.tracked,self.baseline,None,'BondBuddy-test',0.7,plan_path,audit,source_manifest)
        self.assertFalse(self.clean.exists())
        self.assertGreater(report['financial_check']['corrected'],0)
        self.assertEqual(stories(package(self.tracked),False,'BondBuddy-test'),stories(package(self.baseline),True))
        self.assertNotEqual(stories(package(self.tracked),True),stories(package(self.baseline),True))
        self.assertTrue(audit.exists())

if __name__ == '__main__':
    unittest.main()
