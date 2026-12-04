"""Source-relative editing invariants on freshly constructed fictional Word documents."""
import io
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from zipfile import ZipFile

from docx import Document
from lxml import etree as ET

from bondbuddy_file_authoring.check import REV, package, stories
from bondbuddy_file_authoring.direct_delivery import deliver
from bondbuddy_file_authoring.direct_protection import apply_protected_edits, bind_protected_edits, verify_protected_edits
from bondbuddy_file_authoring.word_patch import Patcher, paragraph_text, q, serialized, xml


class ProtectedEditsTests(unittest.TestCase):
    author = 'Synthetic-host'

    def setUp(self):
        area = tempfile.TemporaryDirectory()
        self.addCleanup(area.cleanup)
        root = Path(area.name)
        self.paths = tuple(root / name for name in ('base.docx', 'tracked.docx', 'clean.docx'))
        doc = Document()
        p = doc.add_paragraph('示例发行人的主营业务包括运输、仓储和维护，')
        p.add_run('上期营业收入为10万元').bold = True
        p.add_run('，相关风险包括季节波动。')
        doc.add_paragraph('独立历史事项已经审议通过。')
        table = doc.add_table(rows=2, cols=2)
        for row, values in zip(table.rows, [('项目', '期末'), ('存量事项', '18')]):
            for cell, value in zip(row.cells, values):
                cell.text = value
        doc.add_paragraph('本段是独立的后续事项。')
        doc.save(self.paths[0])

    def op(self, kind, loc, old, new, **extra):
        return dict(kind=kind, location=loc, old=old, new=new,
                    obligation_id='synthetic-field', evidence=['materials/m1.xlsx#B3'], **extra)

    def apply(self, ops):
        return apply_protected_edits(*self.paths, self.author, ops)

    def test_original_coordinates_duplicate_anchors_roundtrip_and_format(self):
        ops = [self.op('replace', 'docx/p/0', '10', '21'),
               self.op('insert_after', 'docx/p/1', '独立历史事项', '新增披露。'),
               self.op('insert_row', 'docx/t/2/1/0', '存量事项', '甲项',
                       cells=['甲项', '17'], host_authorized=True),
               self.op('insert_row', 'docx/t/2/1/0', '存量事项', '乙项',
                       cells=['乙项', '8'], host_authorized=True),
               self.op('replace', 'docx/t/2/1/1', '18', '22')]
        self.apply(ops)
        baseline, tracked, clean = map(package, self.paths)
        self.assertEqual(stories(tracked, False, self.author), stories(baseline, True))
        self.assertEqual(stories(tracked, True), stories(clean))
        d = Document(self.paths[2])
        self.assertEqual(d.paragraphs[2].text, '新增披露。')
        self.assertIn('21', ''.join(r.text for r in d.paragraphs[0].runs if r.bold))
        self.assertEqual([[c.text for c in r.cells] for r in d.tables[0].rows],
                         [['项目', '期末'], ['存量事项', '22'], ['甲项', '17'], ['乙项', '8']])
        self.assertEqual(verify_protected_edits(*self.paths, self.author, ops)['status'], 'passed')

    def test_coordinate_binds_to_unique_original_fragment(self):
        for old in ['不存在', '包括']:
            with self.subTest(old=old), self.assertRaises(ValueError):
                self.apply([self.op('replace', 'docx/p/0', old, 'x')])
        with self.assertRaises(ValueError):
            self.apply([self.op('replace', 'docx/p/0', '10', '22'),
                        self.op('replace', 'docx/p/0', '10万元', '18万元')])

    def test_empty_outline_and_structural_authorization(self):
        paragraph = Document(self.paths[0]).paragraphs[0].text
        cases = [self.op('replace', 'docx/p/0', paragraph, v) for v in ('', '详见相关章节。', '业务与风险。')]
        cases.extend([self.op('delete', 'docx/p/1', '独立历史事项已经审议通过。', ''),
                      self.op('delete', 'docx/t/2', '', ''),
                      self.op('delete', 'docx/t/2/1', '', ''),
                      self.op('delete_column', 'docx/t/2/0/1', '', '')])
        for op in cases:
            with self.subTest(op=op['kind'], new=op['new']), self.assertRaises(ValueError):
                self.apply([op])
        self.assertFalse(self.paths[1].exists())

    def test_rejects_clean_or_unlisted_tracked_changes(self):
        ops = [self.op('replace', 'docx/p/0', '10', '21')]
        authorized = ops + [self.op('replace', 'docx/t/2/1/1', '18', '29')]
        self.apply(authorized)
        with self.assertRaises(ValueError):
            verify_protected_edits(*self.paths, self.author, ops)
        self.apply(ops)
        clean = Document(self.paths[2])
        clean.paragraphs[-1].runs[0].italic = True
        clean.save(self.paths[2])
        with self.assertRaises(ValueError):
            verify_protected_edits(*self.paths, self.author, ops)

    def test_untracked_asset_or_format_change_is_detected(self):
        ops = [self.op('replace', 'docx/p/0', '10', '21')]
        self.apply(ops)
        tracked = self.paths[1]
        parts = package(tracked)
        document = xml(parts['word/document.xml'])
        document.find('.//' + q('sectPr') + '/' + q('pgSz')).set(q('w'), '777')
        parts['word/document.xml'] = serialized(document)
        with ZipFile(tracked, 'w') as archive:
            for name, data in parts.items():
                archive.writestr(name, data)
        with self.assertRaises(ValueError):
            verify_protected_edits(*self.paths, self.author, ops)

    def test_explicit_delete_and_move_retain_source_format(self):
        source = Document(self.paths[0])
        history = source.paragraphs[1].text
        end = source.paragraphs[-1].text
        self.apply([self.op('move', 'docx/p/0', source.paragraphs[0].text, '',
                            destination='docx/p/3', host_authorized=True),
                    self.op('delete', 'docx/p/1', history, '', host_authorized=True)])
        self.assertEqual(stories(package(self.paths[1]), False, self.author), stories(package(self.paths[0]), True))
        clean = Document(self.paths[2])
        self.assertEqual([p.text for p in clean.paragraphs], [end, source.paragraphs[0].text])
        self.assertIn('10万元', ''.join(r.text for r in clean.paragraphs[1].runs if r.bold))
        for loc, old in [('docx/t/2/1', '存量事项\n18'), ('docx/t/2', '项目\n期末\n存量事项\n18')]:
            with self.subTest(loc=loc):
                ops = [self.op('delete', loc, old, '', host_authorized=True)]
                self.apply(ops)
                self.assertEqual(stories(package(self.paths[1]), False, self.author), stories(package(self.paths[0]), True))
                tables = Document(self.paths[2]).tables
                self.assertEqual(sum(len(t.rows) for t in tables), 1 if loc.endswith('/1') else 0)

    def test_insert_and_delete_column_use_native_tracked_cells(self):
        ops = [self.op('insert_column', 'docx/t/2/0/0', '项目', '新期',
                       cells=['新期','62'], host_authorized=True),
               self.op('delete_column', 'docx/t/2/0/1', '期末', '', host_authorized=True)]
        self.apply(ops)
        document = xml(package(self.paths[1])['word/document.xml'])
        self.assertEqual(len(list(document.iter(q('cellDel')))), 2)
        self.assertEqual(len(list(document.iter(q('cellIns')))), 2)
        self.assertEqual(len(list(document.iter(q('tblGridChange')))), 1)
        cleaned = Document(self.paths[2])
        self.assertEqual([[c.text for c in r.cells] for r in cleaned.tables[0].rows],
                         [['项目', '新期'], ['存量事项', '62']])
        baseline, tracked, clean = map(package, self.paths)
        self.assertEqual(stories(tracked, False, self.author), stories(baseline, True))
        self.assertEqual(stories(tracked, True), stories(clean))

    def test_insert_column_preserves_width_and_unique_revision_ids_on_replay(self):
        ops = [self.op('insert_column', 'docx/t/2/0/1', '期末', '新期',
                       cells=['新期','62'], host_authorized=True)]
        self.apply(ops)
        first = self.paths[1].read_bytes()
        document = xml(package(self.paths[1])['word/document.xml'])
        ids = [node.get(q('id')) for node in document.iter() if node.tag in REV]
        self.assertEqual(len(ids), len(set(ids)))
        totals = []
        for path in (self.paths[0], self.paths[2]):
            table = Document(path).tables[0]
            totals.append(sum(col.width for col in table.columns))
        self.assertEqual(totals[0], totals[1])
        self.apply(ops)
        self.assertEqual(first, self.paths[1].read_bytes())

    def test_original_revision_outside_authorized_target_is_preserved(self):
        base = self.paths[0]
        parts = package(base)
        before = xml(parts['word/document.xml'])
        end = before.find(q('body'))[3]
        run = end.find(q('r'))
        historic = ET.SubElement(end, q('ins'), {q('author'): 'Earlier', q('id'): '42'})
        historic.append(run)
        parts['word/document.xml'] = serialized(before)
        with ZipFile(base, 'w') as archive:
            for name, raw in parts.items():
                archive.writestr(name, raw)
        ops = [self.op('replace', 'docx/p/0', '10', '21')]
        self.apply(ops)
        tracked = xml(package(self.paths[1])['word/document.xml'])
        self.assertTrue(any(n.get(q('author')) == 'Earlier' for n in tracked.iter(q('ins'))))
        self.assertEqual(Document(self.paths[2]).paragraphs[-1].text, '本段是独立的后续事项。')
        self.assertEqual(verify_protected_edits(*self.paths, self.author, ops)['status'], 'passed')

    def test_fill_only_exact_empty_cell(self):
        baseline = Document(self.paths[0])
        baseline.tables[0].cell(1, 1).text = ''
        baseline.save(self.paths[0])
        self.apply([self.op('replace', 'docx/t/2/1/1', '', '20')])
        self.assertEqual(Document(self.paths[2]).tables[0].cell(1, 1).text, '20')
        with self.assertRaises(ValueError):
            self.apply([self.op('replace', 'docx/t/2/1/0', '', '20')])

    def test_bind_reports_interacting_obligation_without_writing_any_artifacts(self):
        a=self.op('replace','docx/p/0','10','18')
        b={**self.op('replace','docx/p/0','10万元','40万元'),'obligation_id':'second'}
        self.assertEqual(bind_protected_edits(self.paths[0],self.author,[a])['status'],'passed')
        result=bind_protected_edits(self.paths[0],self.author,[a,b])
        self.assertEqual(result['errors'],[{'obligation_id':'second','code':'WORD_PROTECTION_OVERLAPPING_EDITS'}])
        self.assertEqual(list(self.paths[0].parent.iterdir()),[self.paths[0]])

    def test_one_repair_receives_each_independent_same_text_replacement(self):
        first = {**self.op('replace','docx/p/0','10','10'), 'obligation_id':'same-a'}
        valid = {**self.op('replace','docx/p/0','10','21'), 'obligation_id':'actual-change'}
        second = {**self.op('replace','docx/t/2/1/1','18','18'), 'obligation_id':'same-b'}
        invalid_anchor = {**second, 'location':'docx/t/999/1/1', 'obligation_id':'absent'}
        result = bind_protected_edits(self.paths[0], self.author, [first, valid, second, invalid_anchor])
        self.assertEqual(result['status'], 'failed')
        self.assertEqual(result['errors'], [
            {'obligation_id':'same-a', 'code':'WORD_PROTECTION_CONTENT_LOSS'},
            {'obligation_id':'same-b', 'code':'WORD_PROTECTION_CONTENT_LOSS'},
            {'obligation_id':'absent', 'code':'WORD_PROTECTION_LOCATION_INVALID'},
        ])
        self.assertFalse(self.paths[1].exists())

    def test_numeric_changes_cannot_erase_a_clause_or_change_a_notice_period(self):
        baseline=Document(self.paths[0])
        before=('截至2026年6月末，营业收入为19万元，增长率为15%。'
                '发行人须在出现违约时通知债权人。债权人会议须提前10日通知。')
        baseline.paragraphs[0].text=before
        baseline.save(self.paths[0])
        after=before.replace('6月末','9月末').replace('19万元','21万元').replace('15%','13%')
        self.apply([self.op('replace','docx/p/0',before,after)])
        for unsafe in (after.replace('发行人须在出现违约时通知债权人。',''),after.replace('提前10日','提前3日')):
            with self.assertRaisesRegex(ValueError,'WORD_PROTECTION_PROTECTED_PROSE'):
                self.apply([self.op('replace','docx/p/0',before,unsafe)])

    def test_trusted_entity_field_binding_cannot_authorize_trailing_prose(self):
        doc=Document(self.paths[0])
        doc.paragraphs[0].text='本合同贷款人为春山银行。借款人须履行信息披露义务。'
        doc.save(self.paths[0])
        old,new='春山银行','秋水银行'
        op=self.op('replace','docx/p/0',old,new,host_authorized=True,
                   field_binding={'kind':'legal_entity','old':old,'new':new})
        self.apply([op])
        for bad in ({k:v for k,v in op.items() if k!='host_authorized'}, {**op,'new':'陌生银行'},
                    {**op,'old':'春山银行。借款人须履行信息披露义务。'}):
            with self.assertRaises(ValueError):self.apply([bad])

    def test_only_host_can_annotate_exact_historic_cell_and_amount_must_survive(self):
        annotation='本期未核实（原2026-06-30列示18）'
        binding={'kind':'historical_gap','old':'18','new':annotation,'period':'2026-06-30'}
        op=self.op('replace','docx/t/2/1/1','18',annotation,host_authorized=True,field_binding=binding)
        self.apply([op])
        for bad in ({k:v for k,v in op.items() if k!='host_authorized'},
                    {**op,'new':'本期未核实','field_binding':{**binding,'new':'本期未核实'}}):
            with self.assertRaisesRegex(ValueError,'WORD_PROTECTION_FIELD_AUTHORITY'):
                self.apply([bad])

    def test_delivery_regenerates_clean_then_host_cli_verifies_all_parts(self):
        baseline, tracked, clean = self.paths
        doc = Document(baseline)
        document_header = doc.sections[0].header.paragraphs[0]
        document_header.add_run('历史页眉').italic = True
        doc.sections[0].footer.paragraphs[0].add_run('页脚固定内容').bold = True
        from PIL import Image
        picture = io.BytesIO()
        Image.new('RGB', (4, 4), (23, 21, 17)).save(picture, format='PNG')
        doc.add_picture(picture)
        doc.save(baseline)
        parts = package(baseline)
        header = xml(parts['word/header1.xml'])
        hp = header.find(q('p'))
        Patcher(header, True, 'Earlier').patch(hp, paragraph_text(hp), '核定页眉')
        parts['word/header1.xml'] = serialized(header)
        with ZipFile(baseline, 'w') as archive:
            for name, raw in parts.items():
                archive.writestr(name, raw)
        ops = [self.op('replace', 'docx/p/0', '10', '21')]
        self.apply(ops)
        clean.unlink()
        with patch('bondbuddy_file_authoring.direct_delivery.shutil.which', return_value='soffice'), \
                patch('bondbuddy_file_authoring.direct_delivery.subprocess.run') as version, \
                patch('bondbuddy_file_authoring.direct_delivery.render_pages', return_value=2):
            version.return_value.stdout = 'LibreOffice test'
            self.assertEqual(deliver(tracked, baseline, clean, self.author, 0.7)['status'], 'passed')
        plan = baseline.with_name('plan.json')
        plan.write_text(json.dumps({'operations': ops}), encoding='utf-8')
        cmd = [sys.executable, '-B', '-m', 'bondbuddy_file_authoring.direct_protection', 'verify',
               '--baseline', str(baseline), '--tracked', str(tracked), '--clean', str(clean),
               '--author', self.author, '--plan', str(plan)]
        verified = subprocess.run(cmd, capture_output=True, check=True, encoding='utf-8')
        self.assertEqual(json.loads(verified.stdout)['status'], 'passed')
        self.assertEqual(Document(clean).sections[0].header.paragraphs[0].text, '核定页眉')
        self.assertEqual(package(tracked)['word/header1.xml'], parts['word/header1.xml'])
        original_clean = package(clean)
        for component in ('word/media/image1.png', 'word/styles.xml', 'word/_rels/document.xml.rels', 'word/footer1.xml'):
            with self.subTest(component=component):
                tampered = original_clean.copy()
                if component.endswith('.png'):
                    tampered[component] += b'unapproved'
                else:
                    root = xml(tampered[component])
                    root.set('unapproved', 'changed')
                    tampered[component] = serialized(root)
                with ZipFile(clean, 'w') as archive:
                    for name, raw in tampered.items():
                        archive.writestr(name, raw)
                self.assertNotEqual(subprocess.run(cmd, capture_output=True).returncode, 0)
