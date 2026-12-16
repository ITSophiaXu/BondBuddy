"""Synthetic end-to-end checks for the direct DOCX batch workbench."""
from __future__ import annotations

import io
import hashlib
import os
import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from contextlib import chdir, redirect_stdout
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



def _link(target, path):
    """Directory link as the host creates it (a junction on Windows, which needs no privilege)."""
    if os.name == 'nt':
        import _winapi
        _winapi.CreateJunction(str(target), str(path))
    else:
        path.symlink_to(target, target_is_directory=True)


def _unlink(path):
    os.rmdir(path) if os.name == 'nt' else path.unlink()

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

    def test_shared_inputs_are_bound_and_the_host_index_is_never_rebuilt(self):
        from bondbuddy_file_authoring import continuation, fixed_edit, pdf_pages
        from bondbuddy_file_authoring.workspace import shared_input
        from pypdf import PdfWriter
        shared = self.root / 'shared'
        shared.mkdir()
        for name in ('materials', 'knowledge'):
            (self.root / name).rename(shared / name)
        named_knowledge = ['knowledge/exchange-bonds/drafts/sse-private/README.md',
                           'knowledge/exchange-bonds/共通方法与差异.md']
        for path in named_knowledge:
            target = shared / path
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text('Synthetic named knowledge', encoding='utf-8')
        writer = PdfWriter()
        writer.add_blank_page(width=200, height=200)
        writer.write(shared / 'materials/m2.pdf')
        files = {p.relative_to(shared).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
                 for p in shared.rglob('*') if p.is_file()}
        data = json.loads((self.root / 'input.json').read_bytes())
        data['knowledge'].extend({'local_path': path} for path in named_knowledge)
        data.update(input_hash='a'*64, version='codex-file-input-v1', baseline_sha256=files[data['baseline_path']])
        data['materials'].append({'path': 'materials/m2.pdf'})
        for item in data['materials'] + data['knowledge']:
            item['sha256'] = files[item.get('path') or item['local_path']]
        locked = json.dumps(data).encode()
        plan = self.root / 'host/financial-plan.json'
        plan.parent.mkdir()
        (self.root / 'host/input.json').write_bytes(locked)
        with redirect_stdout(io.StringIO()):
            index(shared, plan, self.root / 'host/input.json')
        self.assertEqual(sorted(p.name for p in shared.iterdir()), ['data', 'knowledge', 'materials'])
        self.assertEqual(json.loads(plan.read_bytes())['input_hash'], data['input_hash'])
        name = 'data/direct-material-index.jsonl'
        before = (shared / name).stat()
        files[name] = hashlib.sha256((shared / name).read_bytes()).hexdigest()
        task = self.root / 'tasks/test/attempt-1'
        (task / 'scratch').mkdir(parents=True)
        (task / 'output').mkdir()
        for directory in ('materials', 'knowledge', 'data'):
            _link(shared / directory, task / directory)
        (task / 'input.json').write_bytes(locked)
        (task / 'shared-inputs.json').write_text(json.dumps({
            'version': 'authoring-shared-v1', 'files': files, 'input_sha256': hashlib.sha256(locked).hexdigest()}))
        with chdir(task), redirect_stdout(io.StringIO()) as result:
            index(task)
            search(task, ['资产总额'], 1)
            self.assertIn('2023年末资产总额', result.getvalue())
            with MaterialReader() as reader:
                self.assertIn('资产总额', reader.read('materials/m0.docx', 'docx/p/0')['text'])
            with pdf_pages.PdfPages('materials/m2.pdf') as pdf:
                self.assertEqual(pdf.page_count, 1)
            self.assertEqual(fixed_edit.load_input(task / 'input.json')[1], (shared / data['baseline_path']).resolve())
            ref = {'path': 'knowledge/k0.md', 'sha256': files['knowledge/k0.md']}
            self.assertEqual(continuation.reference_status(task, ref, data), 'current')
            for path in named_knowledge:
                self.assertEqual(shared_input(task, path), shared / path)
                self.assertEqual(continuation.reference_status(task, {'path': path, 'sha256': files[path]}, data), 'current')
            (task / 'scratch/edit-plan.json').write_text(json.dumps({'version': 'direct-batch-v1', 'operations': [
                {'location': 'docx/p/0', 'old': '2023年末资产总额100万元', 'new': '2025年末资产总额120万元'}]}))
            apply(task, 'scratch/edit-plan.json')
        self.assertTrue((task / 'output/tracked.docx').is_file())
        self.assertFalse((task / 'scratch/direct-material-index.jsonl').exists())
        self.assertFalse((task / 'scratch/.host-financial-occurrences.json').exists())
        self.assertEqual((shared / name).stat().st_ino, before.st_ino)
        for path in ('../host/financial-plan.json', 'materials/m99.docx', 'materials/../knowledge/k0.md',
                     'knowledge/exchange-bonds/../k0.md', 'knowledge//k0.md', 'knowledge/not-pinned.md',
                     'knowledge/exchange-bonds/drafts/sse-private/./README.md'):
            with self.assertRaises(ValueError):
                shared_input(task, path)
        # A link redirected elsewhere is refused even when the bytes are identical.
        decoy = self.root / 'decoy'
        shutil.copytree(shared / 'knowledge', decoy)
        _unlink(task / 'knowledge')
        _link(decoy, task / 'knowledge')
        with self.assertRaises(ValueError):
            shared_input(task, 'knowledge/k0.md')
        (task / 'input.json').write_bytes(b'{}')
        with self.assertRaises(ValueError):
            shared_input(task, data['baseline_path'])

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

    def test_renamed_legacy_office_files_are_flagged_not_fatal(self):
        # Cangzhou MTN: a quarterly statement saved as OLE .doc but named .docx failed the shared index.
        (self.root / 'materials' / 'm2.docx').write_bytes(bytes.fromhex('d0cf11e0a1b11ae1') + b'\0' * 504)
        (self.root / 'materials' / 'm3.xlsx').write_bytes(bytes.fromhex('d0cf11e0a1b11ae1') + b'\0' * 504)
        data = json.loads((self.root / 'input.json').read_text(encoding='utf-8'))
        data['materials'] += [{'path': 'materials/m2.docx', 'role': 'interimFinancial'}, {'path': 'materials/m3.xlsx', 'role': 'audit'}]
        (self.root / 'input.json').write_text(json.dumps(data), encoding='utf-8')
        output = io.StringIO()
        with redirect_stdout(output):
            index(self.root)
        summary = json.loads(output.getvalue())
        self.assertEqual(summary['needs_original_review_count'], 2)
        flagged = {row['file'] for row in summary['needs_original_review']}
        self.assertEqual(flagged, {'materials/m2.docx', 'materials/m3.xlsx'})
        self.assertTrue((self.root / 'scratch' / '.host-financial-occurrences.json').exists())
        hits = io.StringIO()
        with redirect_stdout(hits):
            search(self.root, ['资产总额'], 4)
        self.assertEqual(json.loads(hits.getvalue())['results']['资产总额'][0]['location'], 'docx/p/0')
        # The editing baseline itself must be a real DOCX: a renamed legacy file still fails.
        (self.root / 'scratch' / 'direct-material-index.jsonl').unlink()
        data['baseline_path'] = 'materials/m2.docx'
        (self.root / 'input.json').write_text(json.dumps(data), encoding='utf-8')
        with redirect_stdout(io.StringIO()), self.assertRaises(Exception):
            index(self.root)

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


if __name__ == '__main__':
    unittest.main()
