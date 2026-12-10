import hashlib
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from zipfile import ZipFile
from .fixtures import generate
from bondbuddy_file_authoring import financial_occurrences as f
from bondbuddy_file_authoring.check import package, parse_xml
from bondbuddy_file_authoring.direct_delivery import deliver
from bondbuddy_file_authoring.word_patch import Patcher, paragraph_text, q, serialized


def report_for(verdicts, unresolved_sources=None):
    counts = {name: verdicts.count(name) for name in ('correct','missing','wrong','uncovered','unresolved')}
    positions = [{'id':f'position-{i}','verdict':v,'kind':'cell','account':'资产总计',
                  'scope':'consolidated','period':'synthetic-period'} for i,v in enumerate(verdicts)]
    return {'version':f.VERSION,'total':len(verdicts),'covered':sum(counts[k] for k in ('correct','missing','wrong')),
            **counts,'positions':positions,'unresolved_sources':unresolved_sources or [],'corrected':[]}


class DeliveryStateTests(unittest.TestCase):
    def test_summary_never_passes_incomplete_coverage_or_source_evidence(self):
        for verdict in ('missing','wrong','uncovered','unresolved'):
            self.assertNotEqual(f.summary(report_for([verdict]))['status'], 'passed')
        self.assertNotEqual(f.summary(report_for(['correct'], ['source_missing']))['status'], 'passed')
        self.assertNotEqual(f.summary(report_for([]))['status'], 'passed')
        self.assertEqual(f.summary(report_for(['correct']))['status'], 'passed')

    def test_all_positions_are_reported_without_a_hundred_item_cutoff(self):
        report = f.summary(report_for(['missing','wrong'] * 127))
        self.assertEqual(len(report['issues']), 254)
        self.assertEqual(len({p['position_id'] for p in report['issues']}), 254)

    def test_four_financial_states_and_page_results_are_independent_and_hash_bound(self):
        scenarios = [('passed',['correct']),('mismatch',['missing','wrong']),
                     ('not_checked',['unresolved']),('rolled_back',['correct'])]
        for status, verdicts in scenarios:
            for pages in (3,10):
                for single in (False,True):
                    with self.subTest(status=status,pages=pages,single=single), tempfile.TemporaryDirectory() as td:
                        area=Path(td);fixture=generate(case='correct')
                        baseline=area/'baseline.docx';tracked=area/'tracked.docx';clean=area/'clean.docx'
                        fixture.original.save(baseline);parts=package(baseline)
                        root=parse_xml(parts['word/document.xml']);p=root.find(q('body')).find(q('p'))
                        Patcher(root,True,'Synthetic').patch(p,paragraph_text(p),paragraph_text(p)+'（修订）')
                        with ZipFile(tracked,'w') as archive:
                            for name,raw in parts.items():archive.writestr(name,serialized(root) if name=='word/document.xml' else raw)
                        plan=area/'plan.json';audit=area/'audit.json'
                        plan.write_text(json.dumps({'version':f.VERSION,'positions':[],
                            'baseline_sha256':hashlib.sha256(baseline.read_bytes()).hexdigest()}),encoding='utf-8')
                        with patch('bondbuddy_file_authoring.financial_occurrences.repair_document',
                                   side_effect=ValueError('synthetic rollback') if status=='rolled_back' else None,
                                   return_value=report_for(verdicts)), \
                             patch('bondbuddy_file_authoring.direct_delivery.shutil.which',return_value='synthetic-renderer'), \
                             patch('bondbuddy_file_authoring.direct_delivery.subprocess.run') as command, \
                             patch('bondbuddy_file_authoring.direct_delivery.render_pages',
                                   side_effect=lambda path,*args:10 if path==baseline else pages):
                            command.return_value.stdout='Synthetic renderer'
                            result=deliver(tracked,baseline,None if single else clean,'Synthetic',0.7,plan,audit)
                        self.assertEqual(result['status'],'work_draft')
                        self.assertEqual(result['financial_check']['status'],status)
                        self.assertEqual(result['page_check']['status'],'passed' if pages==10 else 'mismatch')
                        hashes={'tracked':hashlib.sha256(tracked.read_bytes()).hexdigest()}
                        if not single:hashes['clean']=hashlib.sha256(clean.read_bytes()).hexdigest()
                        self.assertEqual(result['financial_check']['delivered_sha256'],hashes)
                        self.assertEqual(json.loads(audit.read_text(encoding='utf-8'))['delivered_sha256'],hashes)
                        self.assertEqual(clean.exists(),not single)
