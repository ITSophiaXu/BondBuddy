"""Synthetic chapter fixtures only; no agents, storage, or project data."""
import hashlib
import io
import json
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from docx import Document
from docx.oxml import OxmlElement
from openpyxl import Workbook

from bondbuddy_file_authoring import chapter_docs as docs
from bondbuddy_file_authoring import direct_batch
from bondbuddy_file_authoring.word_patch import q


def load(path):
    return json.loads(path.read_bytes())


class ChapterDocuments(unittest.TestCase):
    run_id = 'synthetic-run'
    input_hash = 'a' * 64
    issuer = '合成示例制造有限公司'
    author = 'BondBuddy-synthetic'

    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.area = self.root / 'chapters'
        self.baseline = self.root / 'old.docx'
        self.xlsx = self.root / 'report.xlsx'
        doc = self.doc = Document()
        doc.add_paragraph(self.issuer)
        doc.add_paragraph('第一章 概况……3')
        field = doc.add_paragraph().add_run()._r
        begin = OxmlElement('w:fldChar')
        begin.set(q('fldCharType'), 'begin')
        field.append(begin)
        instr = OxmlElement('w:instrText')
        instr.text = ' TOC '
        field.append(instr)
        doc.add_heading('第二章 财务信息', 1)
        end = OxmlElement('w:fldChar')
        end.set(q('fldCharType'), 'end')
        doc.add_paragraph().add_run()._r.append(end)
        doc.add_heading('第一章 概况', 1)
        doc.add_paragraph('截至2024年末，发行人合并资产总计为50.00万元。')
        doc.add_paragraph('保留 | "原文"。').runs[0].bold = True
        doc.add_heading('第二章 财务信息', 1)
        doc.add_paragraph('发行人合并资产负债表 单位：万元')
        table = doc.add_table(rows=3, cols=3)
        for row, values in zip(table.rows, [('项目', '2024年末', '2023年末'),
                                            ('资产总计', '50.00', '40.00'), ('负债合计', '30.00', '20.00')]):
            for cell, value in zip(row.cells, values):
                cell.text = value
        doc.add_heading('第三章 保留条款', 1)
        doc.add_paragraph('无需调整。').add_run()._r.append(OxmlElement('w:drawing'))
        table = doc.add_table(rows=1, cols=3)
        table.cell(0, 0).merge(table.cell(0, 1)).text = '合并'
        table.cell(0, 2).text = '物理第二格'
        book = self.book = Workbook()
        sheet = book.active
        sheet.title = '合并资产负债表'
        sheet.append([self.issuer, '单位：元'])
        sheet.append(['项目', '2025年末', '2024年末'])
        sheet.append(['资产总计', 1000000, 500000])
        sheet.append(['负债合计', 600000, 300000])
        self.save()

    def save(self):
        self.doc.save(self.baseline)
        self.book.save(self.xlsx)
        pin = {'material_id': 'base', 'material_version': 1, 'sha256': docs.digest(self.baseline)}
        target = {'issuer_name': self.issuer, 'market': 'sse', 'offering': 'private'}
        period = lambda year: {'end': f'{year}-12-31', 'status': 'user_asserted', 'scope': 'consolidated'}
        old = [period(2024), period(2023)]
        info = {**pin, **target, 'relation': 'same_issuer', 'reporting_periods': old,
                'update_confirmation': {'same_offering': True, **{'target_' + k: v for k, v in target.items()}}}
        self.data = {'version': 'codex-file-input-v1', 'input_hash': self.input_hash, 'requirements': [],
                     'revision_author': self.author, 'baseline_path': self.baseline.name, 'baseline_kind': 'uploaded_source',
                     'baseline_sha256': pin['sha256'], 'source_reporting_periods': old,
                     'target': {**target, 'details': {'target_reporting_periods': [period(2025), period(2024)]}},
                     'materials': [{**pin, 'role': 'historical', 'editing_baseline': True, 'path': self.baseline.name,
                                    'source_information': info},
                                   {'path': self.xlsx.name, 'role': 'financial', 'sha256': docs.digest(self.xlsx)}]}
        docs.write_json(self.root / 'input.json', self.data)

    def prepare(self, **kwargs):
        return docs.prepare(self.root, self.run_id, self.input_hash, **kwargs)

    def test_outline_and_bound_physical_evidence(self):
        tasks = self.prepare()['tasks']
        self.assertEqual([t['title'] for t in tasks], ['第一章 概况', '第二章 财务信息', '第三章 保留条款'])
        cards = [load(self.area / t['task_id'] / 'input.json') for t in tasks]
        prose = cards[0]['blocks'][1]
        self.assertEqual(prose['replacement'], '截至2025年末，发行人合并资产总计为100.00万元。')
        edits = {b['id']: b for b in cards[1]['blocks'] if 'replacement' in b}
        self.assertEqual(edits['docx/t/10/0/1']['replacement'], '2025年末')
        fact = edits['docx/t/10/1/1']['facts'][0]
        self.assertEqual((fact['location'].split('/')[-1], fact['period'], fact['unit']), ('B3', '2025-12-31', '万元'))
        self.assertEqual(fact['source_sha256'], hashlib.sha256(self.xlsx.read_bytes()).hexdigest())
        self.assertEqual(cards[2]['blocks'][-2], {'id': 'docx/t/13/0/1', 'text': '物理第二格'})
        self.assertEqual({p.name for p in (self.area / 'c001').iterdir()}, {'input.json', 'chapter.md'})

    def test_refuses_unhandled_requirements_scope_and_changed_material(self):
        self.data['requirements'] = ['修改发行条款']
        docs.write_json(self.root / 'input.json', self.data)
        with self.assertRaisesRegex(ValueError, 'REQUIREMENTS'):
            self.prepare()
        self.data['requirements'] = []
        info = self.data['materials'][0]['source_information']
        for key, value in [('issuer_name', '其他'), ('relation', 'parent'), ('market', 'szse'), ('offering', 'public_all')]:
            with self.subTest(key=key), patch.dict(info, {key: value}):
                docs.write_json(self.root / 'input.json', self.data)
                with self.assertRaisesRegex(ValueError, 'UNSUPPORTED_SCOPE'):
                    self.prepare()
        docs.write_json(self.root / 'input.json', self.data)
        self.xlsx.write_bytes(b'stale')
        with self.assertRaisesRegex(ValueError, 'INPUT_REVISION_CONFLICT'):
            self.prepare()
        self.assertFalse(self.area.exists())

    def test_reuses_frozen_direct_plan_without_reopening_workbook(self):
        with redirect_stdout(io.StringIO()):
            direct_batch.index(self.root)
        frozen = self.root / 'financial-plan.json'
        (self.root / 'scratch' / '.host-financial-occurrences.json').rename(frozen)
        with self.assertRaisesRegex(ValueError, 'INPUT_REVISION_CONFLICT'):
            self.prepare(plan_sha256='0' * 64)
        with patch('openpyxl.load_workbook', side_effect=AssertionError('second extraction')):
            manifest = self.prepare(plan_sha256=docs.digest(frozen))
        self.assertEqual(manifest['evidence'], 'direct_cached')
        self.assertEqual(manifest['plan_sha256'], docs.digest(frozen))

    def test_refuses_formula_unresolved_and_oversized_chapter_before_dispatch(self):
        self.book.active['B3'] = '=10*100000'
        self.save()
        with self.assertRaisesRegex(ValueError, 'NON_LITERAL_XLSX'):
            self.prepare()
        self.book.active['B3'] = None
        self.save()
        with self.assertRaisesRegex(ValueError, 'FINANCIAL_UNRESOLVED|STRUCTURAL_EDIT'):
            self.prepare()
        self.book.active['B3'] = 1000000
        self.doc.add_paragraph('长段' * 44000)
        self.save()
        with self.assertRaisesRegex(ValueError, 'MARKDOWN_TOO_LARGE:c003'):
            self.prepare()
        self.assertFalse(self.area.exists())
