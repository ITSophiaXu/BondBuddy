"""Synthetic end-to-end checks for the direct DOCX batch workbench."""
from __future__ import annotations

import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from zipfile import ZipFile

from docx import Document
from openpyxl import Workbook

from bondbuddy_file_authoring.direct_batch import apply, index, search, candidates
from bondbuddy_file_authoring.word_patch import q, xml
from bondbuddy_file_authoring.check import package, stories, clean
from bondbuddy_file_authoring import direct_batch, word_patch


class DirectBatchTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        for folder in ('materials', 'knowledge', 'scratch', 'output'):
            (self.root / folder).mkdir()
        document = Document()
        document.add_paragraph('2023年末资产总额100万元')
        table = document.add_table(rows=1, cols=2)
        table.cell(0, 0).text = '报告期'
        table.cell(0, 1).text = '2023年末'
        document.save(self.root / 'materials' / 'm0.docx')
        workbook = Workbook()
        workbook.active['B2'] = '2025年9月末'
        workbook.save(self.root / 'materials' / 'm1.xlsx')
        (self.root / 'knowledge' / 'k0.md').write_text('本期报告期应核对。', encoding='utf-8')
        (self.root / 'input.json').write_text(json.dumps({
            'input_hash': 'a' * 64,
            'baseline_path': 'materials/m0.docx', 'revision_author': 'BondBuddy-test',
            'materials': [{'path': 'materials/m0.docx'}, {'path': 'materials/m1.xlsx'}],
            'knowledge': [{'local_path': 'knowledge/k0.md'}],
        }), encoding='utf-8')

    def test_batch_index_search_and_tracked_apply(self):
        with redirect_stdout(io.StringIO()):
            index(self.root)
        output = io.StringIO()
        with redirect_stdout(output):
            search(self.root, ['资产总额', '报告期', '2025年9月末'], 4)
        hits = json.loads(output.getvalue())['results']
        paragraph = hits['资产总额'][0]
        table_cell = next(hit for hit in hits['报告期'] if hit['location'].startswith('docx/t/'))
        self.assertEqual(paragraph['location'], 'docx/p/0')
        self.assertEqual(table_cell['location'], 'docx/t/1/0/0')
        self.assertIn('B2=2025年9月末', hits['2025年9月末'][0]['excerpt'])
        plan = {'version': 'direct-batch-v1', 'operations': [
            {'location': paragraph['location'], 'old': '2023年末资产总额100万元', 'new': '2024年6月末资产总额120万元'},
            {'location': table_cell['location'], 'old': '报告期', 'new': '财务报告期'},
        ]}
        (self.root / 'scratch' / 'edit-plan.json').write_text(json.dumps(plan, ensure_ascii=False), encoding='utf-8')
        with redirect_stdout(io.StringIO()):
            apply(self.root, 'scratch/edit-plan.json')
        tracked = self.root / 'output' / 'tracked.docx'
        with ZipFile(tracked) as archive:
            body = xml(archive.read('word/document.xml'))
        self.assertGreaterEqual(len(body.findall('.//' + q('ins'))), 2)
        self.assertGreaterEqual(len(body.findall('.//' + q('del'))), 2)
        self.assertEqual({node.get(q('author')) for node in body.findall('.//' + q('ins'))}, {'BondBuddy-test'})
        clean_path = self.root / 'output' / 'clean.docx'
        clean(tracked, clean_path)
        self.assertEqual(stories(package(tracked), False, 'BondBuddy-test'),
                         stories(package(self.root / 'materials' / 'm0.docx'), True))
        self.assertEqual(stories(package(tracked), True), stories(package(clean_path)))

    def test_stale_original_stops_without_writing_output(self):
        plan = {'version': 'direct-batch-v1', 'operations': [
            {'location': 'docx/p/0', 'old': '不匹配的原文', 'new': '新文'},
        ]}
        (self.root / 'scratch' / 'edit-plan.json').write_text(json.dumps(plan, ensure_ascii=False), encoding='utf-8')
        with self.assertRaisesRegex(ValueError, '原 Word 文字与修改位置不一致'):
            apply(self.root, 'scratch/edit-plan.json')
        self.assertFalse((self.root / 'output' / 'tracked.docx').exists())

    def test_worker_workspace_copy_runs_as_a_standalone_command(self):
        shutil.copyfile(Path(direct_batch.__file__), self.root / 'direct_batch.py')
        shutil.copyfile(Path(word_patch.__file__), self.root / 'word_patch.py')
        completed = subprocess.run([sys.executable, 'direct_batch.py', 'index'], cwd=self.root,
                                   capture_output=True, text=True, encoding='utf-8', check=True,
                                   env={**os.environ, 'PYTHONIOENCODING': 'utf-8'})
        self.assertGreater(json.loads(completed.stdout)['records'], 2)
        completed = subprocess.run([sys.executable, 'direct_batch.py', 'search', '--terms', '["资产总额"]'],
                                   cwd=self.root, capture_output=True, text=True, encoding='utf-8',
                                   env={**os.environ, 'PYTHONIOENCODING': 'utf-8'})
        self.assertEqual(completed.returncode, 0, completed.stderr)
        self.assertEqual(json.loads(completed.stdout)['results']['资产总额'][0]['location'], 'docx/p/0')

    def test_precomputed_candidates_keep_exact_positions_without_approving_edits(self):
        (self.root / 'scratch' / 'financial-plan.json').write_text(json.dumps({
            'version': 'direct-batch-v1', 'operations': [
                {'location': 'docx/t/1/0/1', 'old': '2023年末', 'new': '2025年9月末'}]}), encoding='utf-8')
        with redirect_stdout(io.StringIO()):
            index(self.root, 'direct-material-index.jsonl')
            candidates(self.root)
        report = json.loads((self.root / 'candidate-map.json').read_text(encoding='utf-8'))
        self.assertEqual(report['input_hash'], 'a' * 64)
        self.assertEqual(report['counts']['by_kind'], {'period_text': 1, 'period_table': 1})
        self.assertEqual({item['location'] for section in report['chapters'] for item in section['candidates']},
                         {'docx/p/0', 'docx/t/1'})
        self.assertTrue(all(item['status'] == 'pending_review' for section in report['chapters'] for item in section['candidates']))
        table = next(item for section in report['chapters'] for item in section['candidates'] if item['kind'] == 'period_table')
        self.assertEqual(table['financial_proposals'], 1)
        output = io.StringIO()
        with redirect_stdout(output):
            search(self.root, ['资产总额'], 3)
        self.assertEqual(json.loads(output.getvalue())['results']['资产总额'][0]['location'], 'docx/p/0')

    def test_financial_attention_table_is_in_candidate_map(self):
        (self.root / 'scratch' / 'financial-map.json').write_text(json.dumps({'tables': [
            {'node_id': 'word/document.xml#table:1:synthetic', 'body_index': 1,
             'title': '财务表', 'status': 'needs_mapping'}
        ]}, ensure_ascii=False), encoding='utf-8')
        with redirect_stdout(io.StringIO()):
            index(self.root, 'direct-material-index.jsonl')
            candidates(self.root)
        report = json.loads((self.root / 'candidate-map.json').read_text(encoding='utf-8'))
        table = next(item for section in report['chapters'] for item in section['candidates']
                     if item['location'] == 'docx/t/1')
        self.assertEqual(table['financial_review'], 'needs_mapping')


if __name__ == '__main__':
    unittest.main()
