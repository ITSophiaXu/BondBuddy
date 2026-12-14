"""Synthetic chapter fixtures only; no agents, storage, or project data."""
import hashlib
import io
import json
import os
import subprocess
import sys
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from docx import Document
from docx.oxml import OxmlElement
from openpyxl import Workbook

from bondbuddy_file_authoring import chapter_docs as docs
from bondbuddy_file_authoring import direct_batch, direct_delivery
from bondbuddy_file_authoring.check import package, stories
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

    def output(self, task_id):
        return self.root / 'results' / task_id / 'output'

    def submit(self, task_id):
        path = self.area / task_id
        card = load(path / 'input.json')
        lines = (path / 'chapter.md').read_text(encoding='utf-8').splitlines()
        changed = False
        for i, block in enumerate(card['blocks'], 1):
            if 'replacement' in block:
                changed = True
                lines[i] = lines[i].partition(' --> ')[0] + ' --> ' + json.dumps(block['replacement'], ensure_ascii=False)
        output = self.output(task_id)
        output.mkdir(parents=True)
        (output / 'chapter.md').write_bytes('\r\n'.join(lines).encode())
        docs.write_json(output / 'report.json', {
            'task_id': task_id, 'result': 'changed' if changed else 'no_change',
            'summary': '更新财务数据' if changed else '保留条款', 'pending': ['请复核披露范围'] if changed else [],
            'no_change_reason': None if changed else '本章无本期财务数字'})
        return lines

    def validate(self, task_id):
        return docs.validate(self.root, self.run_id, self.input_hash, task_id)

    def test_blocks_identity_order_scope_and_financial_values(self):
        self.prepare()
        lines = self.submit('c001')
        output = self.output('c001') / 'chapter.md'
        self.assertEqual(self.validate('c001')['operations'][0]['location'], 'docx/p/6')
        for code, candidate in [
            ('IDENTITY', [lines[0] + 'x', *lines[1:]]),
            ('BLOCK_COUNT', lines[:-1]),
            ('BLOCK_COUNT', lines + lines[-1:]),
            ('BLOCK_ORDER', [lines[0], lines[2], lines[1], lines[3]]),
            ('BLOCK_ORDER', [*lines[:-1], lines[2]]),
            ('BLOCK_ORDER', [*lines[:-1], lines[3].replace('/7', '/11')]),
            ('LOCKED_BLOCK', [*lines[:-1], lines[-1] + '改写']),
            ('FACT_MISMATCH', [s.replace('100.00', '99.99') for s in lines]),
            ('FACT_MISMATCH', [s.replace('万元', '亿元') for s in lines]),
            ('FACT_MISMATCH', [s.replace('2025年', '2024年') for s in lines]),
        ]:
            with self.subTest(code=code, candidate=candidate):
                output.write_bytes('\n'.join(candidate).encode())
                with self.assertRaisesRegex(ValueError, code):
                    self.validate('c001')

    def test_report_must_match_actual_edits_and_trusted_identity(self):
        self.prepare()
        self.submit('c003')
        path = self.output('c003') / 'report.json'
        report = load(path)
        for bad in [{'task_id': 'c002'}, {'result': 'changed'}, {'no_change_reason': ''}, {'pending': '无'},
                    {'summary': ''}, {'pending': [{}]}, {'passed': True}]:
            with self.subTest(bad=bad):
                docs.write_json(path, report | bad)
                with self.assertRaisesRegex(ValueError, 'REPORT'):
                    self.validate('c003')
        path.write_text('{"task_id":"c002","task_id":"c003"}', encoding='utf-8')
        with self.assertRaisesRegex(ValueError, 'DUPLICATE_FIELD'):
            self.validate('c003')
        with self.assertRaisesRegex(ValueError, 'UNKNOWN_TASK'):
            self.validate('..')
        with self.assertRaisesRegex(ValueError, 'INPUT_REVISION_CONFLICT'):
            docs.validate(self.root, 'another-run', self.input_hash, 'c003')
        (self.area / 'c003' / 'input.json').write_bytes(b'{}')
        with self.assertRaisesRegex(ValueError, 'INPUT_REVISION_CONFLICT'):
            self.validate('c003')

    def test_merge_revalidates_every_result_in_source_order(self):
        self.prepare()
        for task in ('c003', 'c002'):
            self.submit(task)
        with self.assertRaisesRegex(ValueError, 'INCOMPLETE_SET'):
            docs.merge(self.root, self.run_id, self.input_hash)
        self.submit('c001')
        result = docs.merge(self.root, self.run_id, self.input_hash)
        self.assertEqual([r['task_id'] for r in result['reports']], ['c001', 'c002', 'c003'])
        self.assertEqual([op['location'] for op in result['operations'][:2]], ['docx/p/6', 'docx/t/10/0/1'])
        (self.output('c002') / 'chapter.md').unlink()
        with self.assertRaisesRegex(ValueError, 'INVALID_FILE:c002'):
            docs.merge(self.root, self.run_id, self.input_hash)
        self.assertFalse((self.root / 'output').exists())

    def cli(self, action, *args, success=True):
        process = subprocess.run([sys.executable, '-m', 'bondbuddy_file_authoring.chapter_docs', action,
                                  '--root', str(self.root), '--run-id', self.run_id, '--input-hash', self.input_hash,
                                  *args], capture_output=True, encoding='utf-8')
        self.assertEqual(process.returncode, 0 if success else 1, process.stderr + process.stdout)
        result = json.loads(process.stdout)
        self.assertIs(result['ok'], success)
        return result

    def test_cli_round_trip_and_direct_acceptance(self):
        original = package(self.baseline)
        manifest = self.cli('prepare')
        self.assertEqual(len(manifest['tasks']), 3)
        self.submit('c003')
        self.assertEqual(self.cli('validate', '--task-id', 'c003')['result'], 'no_change')
        self.assertEqual(self.cli('export', success=False)['error'], 'CHAPTER_INCOMPLETE_SET')
        output = self.root / 'output'
        self.assertFalse(output.exists())
        self.submit('c002')
        self.submit('c001')
        self.assertEqual(self.cli('validate', '--task-id', 'c001')['result'], 'changed')
        self.assertEqual(self.cli('merge')['operations'], 7)
        self.assertFalse(output.exists())
        result = self.cli('export')
        self.assertEqual((result['compared_positions'], result['pending'], result['render']), (5, 2, 'not_run'))
        self.assertEqual({p.name for p in output.iterdir()}, {'tracked.docx', 'delivery.md'})
        delivery = (output / 'delivery.md').read_text(encoding='utf-8')
        self.assertIn('待人工确认：请复核披露范围', delivery)
        self.assertRegex(delivery, r'(?m)^## 待人工确认')
        self.assertRegex(delivery, r'(?m)^## 章节自查')
        self.assertLess(delivery.index('c001'), delivery.index('c003'))
        tracked = output / 'tracked.docx'
        parts = package(tracked)
        self.assertEqual(stories(parts, False, self.author), stories(original, True))
        self.assertEqual({raw for key, raw in parts.items() if key != docs.DOCUMENT},
                         {raw for key, raw in original.items() if key != docs.DOCUMENT})
        revisions = [n for n in docs.xml(parts[docs.DOCUMENT]).iter() if n.tag in docs.REV]
        self.assertEqual({n.get(q('author')) for n in revisions}, {self.author})
        self.assertEqual(len({n.get(q('id')) for n in revisions}), len(revisions))
        clean = self.root / 'accepted.docx'
        with patch.object(direct_delivery.shutil, 'which', return_value='soffice'), \
                patch.object(direct_delivery.subprocess, 'run') as command, \
                patch.object(direct_delivery, 'render_pages', return_value=3):
            command.return_value.stdout = 'synthetic'
            check = direct_delivery.deliver(tracked, self.baseline, clean, self.author, 0.7,
                                            self.area / 'financial-plan.json')
        self.assertEqual(check['financial_check']['status'], 'passed')
        self.assertEqual(check['financial_check']['corrected'], 0)
        self.assertEqual(stories(parts, True), stories(package(clean)))
        doc = Document(clean)
        self.assertEqual(doc.paragraphs[6].text, '截至2025年末，发行人合并资产总计为100.00万元。')
        self.assertTrue(doc.paragraphs[7].runs[0].bold)
        self.assertEqual([[c.text for c in r.cells] for r in doc.tables[0].rows],
                         [['项目', '2025年末', '2024年末'], ['资产总计', '100.00', '50.00'], ['负债合计', '60.00', '30.00']])
        self.assertEqual(package(self.baseline), original)
        self.assertEqual(self.cli('export', success=False)['error'], 'CHAPTER_DESTINATION_EXISTS')

    def test_export_never_publishes_failed_or_untrusted_inputs(self):
        self.prepare()
        for task in ('c001', 'c002', 'c003'):
            self.submit(task)
        output = self.root / 'output'
        with patch.object(docs, 'delivery', side_effect=ValueError('late failure')), \
                patch('openpyxl.load_workbook', side_effect=AssertionError('second extraction')):
            with self.assertRaisesRegex(ValueError, 'late failure'):
                docs.export(self.root, self.run_id, self.input_hash)
        self.assertFalse(output.exists())
        report = self.output('c002') / 'report.json'
        linked = self.root / 'linked.json'
        os.link(report, linked)
        with self.assertRaisesRegex(ValueError, 'INVALID_FILE'):
            docs.export(self.root, self.run_id, self.input_hash)
        linked.unlink()
        plan = self.area / 'financial-plan.json'
        previous = plan.read_bytes()
        plan.write_bytes(b'{}')
        with self.assertRaisesRegex(ValueError, 'INPUT_REVISION_CONFLICT'):
            docs.export(self.root, self.run_id, self.input_hash)
        plan.write_bytes(previous)
        self.baseline.write_bytes(b'stale')
        with self.assertRaisesRegex(ValueError, 'INPUT_REVISION_CONFLICT'):
            docs.export(self.root, self.run_id, self.input_hash)
        self.assertFalse(output.exists())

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

    def test_rejects_ambiguous_issuer_unit_and_period_evidence(self):
        sheet = self.book.active
        for key, value, code in [('A1', '其他' + self.issuer, 'ISSUER_UNCONFIRMED'),
                                 ('B1', '单位：元 单位：万元', 'UNIT_UNCONFIRMED'),
                                 ('B2', '2025年3—12月', 'XLSX_PERIOD_UNCONFIRMED')]:
            with self.subTest(key=key):
                previous = sheet[key].value
                sheet[key] = value
                self.save()
                with self.assertRaisesRegex(ValueError, code):
                    self.prepare()
                sheet[key] = previous
        self.doc.tables[0].cell(0, 1).text = '2026年末'
        self.save()
        with self.assertRaisesRegex(ValueError, 'TABLE_PERIOD_UNCONFIRMED'):
            self.prepare()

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
