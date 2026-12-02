"""Synthetic end-to-end checks for the direct DOCX batch workbench."""
from __future__ import annotations

import io
import json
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

from bondbuddy_file_authoring.direct_batch import apply, index, search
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
            'baseline_path': 'materials/m0.docx', 'revision_author': 'BondBuddy-test',
            'materials': [{'path': 'materials/m0.docx'}, {'path': 'materials/m1.xlsx'}],
            'knowledge': [{'local_path': 'knowledge/k0.md'}],
        }), encoding='utf-8')

    def test_batch_index_search_and_tracked_apply(self):
        summary = io.StringIO()
        with redirect_stdout(summary):
            index(self.root)
        timing = json.loads(summary.getvalue())['timing']
        self.assertGreaterEqual(timing['report_extraction_ms'], 0)
        self.assertGreaterEqual(timing['manuscript_index_ms'], 0)
        self.assertGreaterEqual(timing['total_ms'], timing['report_extraction_ms'])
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
                                   capture_output=True, text=True, encoding='utf-8', check=True)
        self.assertGreater(json.loads(completed.stdout)['records'], 2)
        completed = subprocess.run([sys.executable, 'direct_batch.py', 'search', '--terms', '["资产总额"]'],
                                   cwd=self.root, capture_output=True, text=True, encoding='utf-8', check=True)
        self.assertEqual(json.loads(completed.stdout)['results']['资产总额'][0]['location'], 'docx/p/0')


if __name__ == '__main__':
    unittest.main()
