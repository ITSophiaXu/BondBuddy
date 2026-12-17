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
from docx.oxml import OxmlElement
from openpyxl import Workbook

from bondbuddy_file_authoring.direct_batch import apply, index, search
from bondbuddy_file_authoring.word_patch import q, xml
from bondbuddy_file_authoring.check import package, stories, clean
from bondbuddy_file_authoring import direct_batch, word_patch
from bondbuddy_file_authoring.read_material import MaterialReader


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

    def test_phase_one_physical_read(self):
        source = self.root / 'materials/m0.docx'
        doc = Document()
        table = doc.add_table(rows=2, cols=3)
        table.cell(0, 0).merge(table.cell(0, 1)).text = 'merged'
        table.cell(0, 2).merge(table.cell(1, 2)).text = 'anchor'
        doc.save(source)
        with MaterialReader() as reader:
            cell = reader.read(source, 'docx/t/0/0/1')
            self.assertEqual(cell['text'], 'anchor')
            self.assertEqual((cell['gc'], cell['span'], cell['vmerge']), (2, 1, 'restart'))
            child = reader.read(source, 'docx/t/0/1/2')
            self.assertEqual((child['vmerge'], child['anchor']), ('continue', 'docx/t/0/0/1'))
        with MaterialReader(physical_docx_cells=False) as reader:
            self.assertEqual(reader.read(source, 'docx/t/0/0/1')['text'], 'merged')
        # Invoke the same standalone helpers that the direct workspace installs.
        from bondbuddy_file_authoring import read_material
        for module in (read_material, direct_batch, word_patch):
            shutil.copyfile(module.__file__, self.root / Path(module.__file__).name)
        def cli(*args):
            run = subprocess.run([sys.executable, 'read_material.py', str(source), *args], cwd=self.root,
                                 capture_output=True, text=True, encoding='utf-8', check=True)
            return json.loads(run.stdout)
        outline = cli('--outline')
        self.assertEqual(outline['first_row'], ['merged','anchor'])
        self.assertEqual([cli(loc)['text'] for loc in outline['first_row_locations']], outline['first_row'])

    def test_phase_one_all_errors(self):
        operations = [
            {'location':'docx/p/0', 'old':'2023年末资产总额100万元', 'new':'valid'},
            {'location':'docx/t/1/0/0', 'old':'stale', 'new':'next'},
            {'location':'docx/t/1/100/0', 'old':'x', 'new':'y'},
            {'location':'docx/p/0', 'old':'x', 'new':'y'},
        ]
        plan = self.root / 'scratch/edit-plan.json'
        plan.write_text(json.dumps({'version':'direct-batch-v1', 'operations':operations}), encoding='utf-8')
        target = self.root / 'output/tracked.docx'
        target.write_bytes(b'prior verified output')
        run = subprocess.run([sys.executable, direct_batch.__file__, 'apply'], cwd=self.root,
                             capture_output=True, text=True, encoding='utf-8')
        self.assertNotEqual(run.returncode, 0)
        self.assertEqual(target.read_bytes(), b'prior verified output')
        self.assertTrue(run.stdout.startswith('{'), 'expected one structured error report on stdout')
        report = json.loads(run.stdout)
        self.assertIs(report['ok'], False)
        self.assertEqual(report['checked'], len(operations))
        self.assertEqual([(e['i'], e['code']) for e in report['errors']],
                         [(1,'OLD_MISMATCH'), (2,'OUT_OF_RANGE'), (3,'DUPLICATE_LOCATION')])

    def test_period_parenthetical_detection(self):
        count = direct_batch._period_parentheticals
        for text in ('资产总额（2024年末、2025年末、2026年6月末）分别为',
                     '现金流量净额（2024年度、2025年度、2026年1—6月）分别为',
                     '净额(2024年度、2025年度及2026年1-6月)分别为', '余额（2025年12月31日）为'):
            self.assertEqual(count(text), 1, text)
        for text in ('2026年6月末（未经审计）', '邹平国信招商发展有限公司（以下简称“公司”）',
                     '（所有者权益变动表“所有者投入和减少资本—其他”项）', '（2025年度净利润9,650.19万元）',
                     '报告期各期末，资产总额分别为'):
            self.assertEqual(count(text), 0, text)

    def _apply_plan(self, operations):
        (self.root / 'scratch/edit-plan.json').write_text(
            json.dumps({'version':'direct-batch-v1', 'operations':operations}, ensure_ascii=False), encoding='utf-8')
        return subprocess.run([sys.executable, direct_batch.__file__, 'apply'], cwd=self.root,
                              capture_output=True, text=True, encoding='utf-8')

    def test_added_period_parenthetical_is_rejected(self):
        run = self._apply_plan([{'location':'docx/p/0', 'old':'2023年末资产总额100万元',
                                 'new':'报告期各期末，资产总额（2024年末、2025年末、2026年6月末）分别为100万元'}])
        self.assertNotEqual(run.returncode, 0)
        report = json.loads(run.stdout)
        self.assertEqual([(e['i'], e['code']) for e in report['errors']], [(0, 'ADDED_PERIOD_PARENTHETICAL')])
        self.assertFalse((self.root / 'output/tracked.docx').exists())

    def test_standalone_date_is_not_a_repeated_reporting_period(self):
        run = self._apply_plan([{'location':'docx/p/0', 'old':'2023年末资产总额100万元',
                                 'new':'报告期内经营稳定。资产总额（2025年6月末）为120万元。'}])
        self.assertEqual(run.returncode, 0, run.stdout + run.stderr)

    def test_existing_or_non_period_parentheticals_still_apply(self):
        source = self.root / 'materials/m0.docx'
        document = Document()
        for text in ('资产总额（2023年末）为100万元', '净利润（2025年度净利润9,650.19万元）', '发行人'):
            document.add_paragraph(text)
        document.save(source)
        run = self._apply_plan([
            {'location':'docx/p/0', 'old':'资产总额（2023年末）为100万元', 'new':'资产总额（2026年6月末）为120万元'},
            {'location':'docx/p/1', 'old':'净利润（2025年度净利润9,650.19万元）', 'new':'归属于母公司股东的净利润9,643.56万元'},
            {'location':'docx/p/2', 'old':'发行人', 'new':'发行人（以下简称“公司”）2026年6月末（未经审计）'},
        ])
        self.assertEqual(run.returncode, 0, run.stdout + run.stderr)
        self.assertTrue((self.root / 'output/tracked.docx').is_file())

    def test_merge_offsets_and_every_editable_cell_round_trip(self):
        source = self.root / 'materials/m0.docx'
        doc = Document()
        doc.element.body.insert(0, OxmlElement('w:sdt'))
        doc.add_paragraph('正文')
        table = doc.add_table(rows=3, cols=4)
        table.cell(0, 1).merge(table.cell(0, 2)).text = '金额'
        table.cell(0, 3).merge(table.cell(1, 3)).text = '跨行'
        table.cell(2, 2).add_table(rows=1, cols=1).cell(0, 0).text = '嵌套表'
        table.add_row()
        for col, kind in enumerate(('ins', 'del', 'moveFrom', 'moveTo')):
            paragraph = table.cell(3, col).paragraphs[0]
            old_revision = OxmlElement('w:' + kind)
            old_revision.append(paragraph.add_run('已有修订')._r)
            paragraph._p.append(old_revision)
        for row in table.rows[:2]:
            before = OxmlElement('w:gridBefore')
            before.set(q('val'), '1')
            row._tr.get_or_add_trPr().append(before)
            row._tr.remove(row._tr.findall(q('tc'))[0])
        doc.save(source)
        plan = self.root / 'scratch/edit-plan.json'
        edits, rejected = [], []
        with MaterialReader() as reader:
            for r, tr in enumerate(table._tbl.findall(q('tr'))):
                for c, _ in enumerate(tr.findall(q('tc'))):
                    loc = f'docx/t/2/{r}/{c}'
                    data = reader.read(source, loc)
                    self.assertEqual(data['native_location'], loc)
                    if r == 3:
                        self.assertFalse(data['editable'], loc)
                    op = {'location':loc, 'old':data['text'], 'new':f'位置 {r},{c}'}
                    (edits if data['editable'] else rejected).append(op)
            first = reader.read(source, 'docx/t/2/0/0')
            self.assertEqual((first['gc'], first['span']), (1, 2))
            self.assertEqual(reader.read(source, 'docx/t/2/1/2')['anchor'], 'docx/t/2/0/1')
            self.assertEqual(reader.read(source, 'docx/p/1')['text'], '正文')
        self.assertTrue(any(op['old'] == '' for op in edits), 'fixture covers empty physical cells')
        plan.write_text(json.dumps({'version':'direct-batch-v1','operations':edits}), encoding='utf-8')
        with redirect_stdout(io.StringIO()):
            apply(self.root, 'scratch/edit-plan.json')
        tracked = self.root / 'output/tracked.docx'
        with MaterialReader() as reader:
            for op in edits:
                self.assertEqual(reader.read(tracked, op['location'])['text'], op['new'])
        previous = tracked.read_bytes()
        rejected.extend({'location':loc,'old':'','new':'x'} for loc in ('docx/p/0','docx/p/3'))
        plan.write_text(json.dumps({'version':'direct-batch-v1','operations':rejected}), encoding='utf-8')
        with self.assertRaises(direct_batch.InvalidPlan) as err:
            apply(self.root, 'scratch/edit-plan.json')
        self.assertEqual([e['code'] for e in err.exception.report['errors']],
                         ['VMERGE_CONTINUATION','NESTED_TABLE'] + ['HAS_TRACKED_CHANGES'] * 4
                         + ['BAD_LOCATION','BAD_LOCATION'])
        self.assertEqual(tracked.read_bytes(), previous)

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
        from bondbuddy_file_authoring import financial_occurrences
        shutil.copyfile(Path(financial_occurrences.__file__), self.root / 'financial_occurrences.py')
        completed = subprocess.run([sys.executable, '-X', 'utf8', 'direct_batch.py', 'index'], cwd=self.root,
                                   capture_output=True, text=True, encoding='utf-8', check=True)
        self.assertGreater(json.loads(completed.stdout)['records'], 2)
        completed = subprocess.run([sys.executable, '-X', 'utf8', 'direct_batch.py', 'search', '--terms', '["资产总额"]'],
                                   cwd=self.root, capture_output=True, text=True, encoding='utf-8', check=True)
        self.assertEqual(json.loads(completed.stdout)['results']['资产总额'][0]['location'], 'docx/p/0')

    def test_financial_pdf_page_gap_is_preserved_in_host_plan(self):
        from pypdf import PdfWriter
        pdf=self.root/'materials/m2.pdf'
        writer=PdfWriter();writer.add_blank_page(width=400,height=500)
        with pdf.open('wb') as stream:writer.write(stream)
        data=json.loads((self.root/'input.json').read_text(encoding='utf-8'))
        data['materials'].append({'path':'materials/m2.pdf','role':'audit'})
        (self.root/'input.json').write_text(json.dumps(data),encoding='utf-8')
        with redirect_stdout(io.StringIO()):index(self.root)
        plan=json.loads((self.root/'scratch/.host-financial-occurrences.json').read_text(encoding='utf-8'))
        inventory=next(x for x in plan['source_inventory'] if x['file']=='materials/m2.pdf')
        self.assertEqual(inventory['pages'][0]['status'],'ocr_required')
        self.assertIn('pdf_page_ocr_required:materials/m2.pdf:1',plan['unresolved'])
        self.assertFalse(any(x=='financial_source_unindexed:materials/m2.pdf' for x in plan['unresolved']))


if __name__ == '__main__':
    unittest.main()
