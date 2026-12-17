import datetime
import shutil
import struct
import subprocess
import tempfile
import unittest
import zipfile
from pathlib import Path

import olefile
import xlrd
import xlwt
from openpyxl import Workbook, load_workbook
from bondbuddy_legacy_doc import ConversionError
from bondbuddy_legacy_xls import convert, inspect_xls, records, verify, preserve_numeric_roundtrip, original_formulas, formula_tokens


class LegacyXlsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory(prefix='bb-xls-test-')
        cls.root = Path(cls.tmp.name)
        cls.source = cls.root / 'input.xls'
        book = xlwt.Workbook()
        sheet = book.add_sheet('财务报表')
        sheet.write_merge(0, 0, 0, 2, '2026年合成财务报表')
        sheet.write(1, 0, '货币资金')
        sheet.write(1, 1, 12345.67, xlwt.easyxf(num_format_str='#,##0.00'))
        sheet.write(2, 0, '负数与零')
        sheet.write(2, 1, -0.01)
        sheet.write(2, 2, 0)
        sheet.write(3, 0, '日期')
        sheet.write(3, 1, datetime.datetime(2026, 9, 30), xlwt.easyxf(num_format_str='yyyy-mm-dd'))
        sheet.write(4, 0, '00123')
        sheet.write(4, 1, True)
        hidden = book.add_sheet('明细')
        hidden.visibility = 1
        hidden.write(0, 0, '保留隐藏明细')
        hidden.write(1, 1, 9876543210.12)
        book.save(cls.source)
        cls.result = cls.root / 'output.xlsx'
        convert(cls.source, cls.result)

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def test_real_calc_conversion_preserves_all_cells_dates_merges_and_hidden_sheets(self):
        self.assertEqual(inspect_xls(self.source), [set(), set()])
        verify(self.source, self.result, [set(), set()])
        book = load_workbook(self.result, data_only=True)
        self.assertEqual(book['财务报表']['B2'].value, 12345.67)
        self.assertEqual(book['财务报表']['A5'].value, '00123')
        self.assertEqual(book['财务报表']['B4'].value, datetime.datetime(2026, 9, 30))
        self.assertEqual(book['明细'].sheet_state, 'hidden')
        book.close()

    def changed(self, edit):
        destination = self.root / ('changed-' + str(id(edit)) + '.xlsx')
        book = load_workbook(self.result)
        edit(book)
        book.save(destination)
        book.close()
        with self.assertRaisesRegex(ConversionError, 'LEGACY_XLS_DATA_CHANGED'):
            verify(self.source, destination, [set(), set()])

    def test_changed_amount_rejected(self):
        self.changed(lambda b: setattr(b['财务报表']['B2'], 'value', 12345.68))

    def test_large_amount_change_is_not_hidden_by_relative_tolerance(self):
        self.changed(lambda b: setattr(b['明细']['B2'], 'value', 9876543210.13))

    def test_deleted_value_rejected(self):
        self.changed(lambda b: setattr(b['财务报表']['B2'], 'value', None))

    def test_added_value_rejected(self):
        self.changed(lambda b: setattr(b['财务报表']['D7'], 'value', 'unexpected'))

    def test_changed_date_rejected(self):
        self.changed(lambda b: setattr(b['财务报表']['B4'], 'value', datetime.datetime(2026, 10, 1)))

    def test_sheet_order_and_visibility_rejected(self):
        self.changed(lambda b: setattr(b['明细'], 'sheet_state', 'visible'))
        self.changed(lambda b: b.move_sheet('明细', -1))

    def test_merge_change_rejected(self):
        self.changed(lambda b: b['财务报表'].unmerge_cells('A1:C1'))

    def test_formula_position_added_or_removed_rejected(self):
        self.changed(lambda b: setattr(b['财务报表']['B2'], 'value', '=12345.67'))
        with self.assertRaisesRegex(ConversionError, 'LEGACY_XLS_DATA_CHANGED'):
            verify(self.source, self.result, [{(1, 1)}, set()])

    def altered_biff(self, callback, name):
        path = self.root / name
        shutil.copyfile(self.source, path)
        with olefile.OleFileIO(path, write_mode=True) as ole:
            data = bytearray(ole.openstream('Workbook').read())
            callback(data)
            ole.write_stream('Workbook', bytes(data))
        return path

    def test_encrypted_biff_rejected_before_calc(self):
        def encrypted(data):
            offset = next(p for p, k, v in records(data) if k == 0x00E1)
            struct.pack_into('<H', data, offset, 0x002F)
        path = self.altered_biff(encrypted, 'encrypted.xls')
        with self.assertRaisesRegex(ConversionError, 'LEGACY_XLS_ENCRYPTED'):
            inspect_xls(path)

    def test_external_reference_rejected_before_calc(self):
        def external(data):
            offset = next(p for p, k, v in records(data) if k == 0x00E1)
            struct.pack_into('<H', data, offset, 0x0023)
        path = self.altered_biff(external, 'external.xls')
        with self.assertRaisesRegex(ConversionError, 'LEGACY_XLS_EXTERNAL_CONTENT'):
            inspect_xls(path)

    def test_xlm_sheet_rejected_before_calc(self):
        def macro(data):
            offset = next(p for p, k, v in records(data) if k == 0x0085)
            data[offset + 4 + 5] = 1
        path = self.altered_biff(macro, 'macro.xls')
        with self.assertRaisesRegex(ConversionError, 'LEGACY_XLS_ACTIVE_CONTENT'):
            inspect_xls(path)

    def test_invalid_or_renamed_file_rejected(self):
        path = self.root / 'renamed.xls'
        path.write_text('not a workbook')
        with self.assertRaisesRegex(ConversionError, 'LEGACY_XLS_INVALID'):
            convert(path, self.root / 'must-not-exist.xlsx')
        self.assertFalse((self.root / 'must-not-exist.xlsx').exists())

    def test_real_formula_and_cached_amount_preserved(self):
        directory = self.root / 'formula'
        directory.mkdir()
        book = Workbook()
        book.active.title = 'Formula'
        book.active.append(['收入', 10])
        book.active.append(['成本', 3])
        book.active.append(['利润', '=B1-B2'])
        book.save(directory / 'formula.xlsx')
        subprocess.run(['libreoffice', '-env:UserInstallation=' + (directory / 'profile').as_uri(), '--headless', '--convert-to', 'xls:MS Excel 97', '--outdir', str(directory), str(directory / 'formula.xlsx')], check=True, capture_output=True, timeout=60)
        source = directory / 'formula.xls'
        self.assertEqual(inspect_xls(source), [{(2, 1)}])
        result = directory / 'verified.xlsx'
        convert(source, result)
        cached = load_workbook(result, data_only=True)
        self.assertEqual(cached.active['B3'].value, 7)
        cached.close()
        expression = load_workbook(result, data_only=False)
        self.assertEqual(expression.active['B3'].data_type, 'f')
        expression.close()

    def test_formula_equivalence_is_narrow_and_exact(self):
        self.assertEqual(formula_tokens('Sheet1!$A1:$A1+1.0'), formula_tokens('=Sheet1!$A1+1E0'))
        for before, after in [('A1:A2', 'A1'), ('$A1', 'A1'), ('A$1', 'A1'),
                              ('Sheet1!A1', 'Sheet2!A1'), ('A1+1', 'A1-1'),
                              ('1.000000000000001', '1'), ('"Value"', '"VALUE"'),
                              ('A1 B1', 'A1+B1')]:
            with self.subTest(before=before, after=after):
                self.assertNotEqual(formula_tokens(before), formula_tokens(after))

    def edit_package(self, source, destination, replacements):
        from lxml import etree
        ns = {'s': 'http://schemas.openxmlformats.org/spreadsheetml/2006/main'}
        with zipfile.ZipFile(source) as package, zipfile.ZipFile(destination, 'w') as output:
            for info in package.infolist():
                content = package.read(info.filename)
                if info.filename == 'xl/worksheets/sheet1.xml':
                    tree = etree.fromstring(content)
                    for coordinate, kind, value in replacements:
                        cell = tree.find('.//s:c[@r="' + coordinate + '"]', ns)
                        cell.find('s:' + kind, ns).text = value
                    content = etree.tostring(tree, encoding='UTF-8', xml_declaration=True)
                output.writestr(info, content)

    def test_numeric_storage_precision_is_preserved_then_verified_exactly(self):
        directory = Path(tempfile.mkdtemp(dir=self.root))
        source = directory / 'precision.xls'
        original = 12345678901.234568
        book = xlwt.Workbook()
        book.add_sheet('Sheet1').write(0, 0, original)
        book.save(source)
        candidate = directory / 'candidate.xlsx'
        modern = Workbook()
        modern.active.title = 'Sheet1'
        modern.active['A1'] = float(format(original, '.15g'))
        modern.save(candidate)
        self.assertNotEqual(original, load_workbook(candidate, data_only=True).active['A1'].value)
        with self.assertRaisesRegex(ConversionError, 'LEGACY_XLS_DATA_CHANGED'):
            verify(source, candidate, [set()])
        preserved, count = preserve_numeric_roundtrip(source, candidate)
        self.assertEqual(count, 1)
        verify(source, preserved, [set()])
        self.assertEqual(load_workbook(preserved, data_only=True).active['A1'].value, original)
        wrong = directory / 'wrong.xlsx'
        modern.active['A1'] = original + 0.01
        modern.save(wrong)
        with self.assertRaisesRegex(ConversionError, 'LEGACY_XLS_DATA_CHANGED'):
            preserve_numeric_roundtrip(source, wrong)
        modern.close()

    def shared_fixture(self):
        directory = Path(tempfile.mkdtemp(dir=self.root))
        source = directory / 'shared.xls'
        book = xlwt.Workbook()
        sheet = book.add_sheet('Shared')
        for row in range(3):
            sheet.write(row, 0, row + 10)
            sheet.write(row, 1, xlwt.Formula('A' + str(row + 1) + '+1'))
        book.save(source)
        # Synthetic BIFF shared relative expression: left-hand cell + 1.
        tokens = b'\x4c' + struct.pack('<HH', 0, 0xC0FF) + b'\x1e\x01\x00\x03'
        definition = struct.pack('<HHBBBBH', 0, 2, 1, 1, 0, 3, len(tokens)) + tokens
        with olefile.OleFileIO(source, write_mode=True) as ole:
            data = ole.openstream('Workbook').read()
            output = bytearray()
            for offset, kind, value in records(data):
                if kind == 0x0006:
                    payload = bytearray(value[:22])
                    row, col = struct.unpack_from('<HH', payload)
                    struct.pack_into('<d', payload, 6, row + 11)
                    struct.pack_into('<H', payload, 14, struct.unpack_from('<H', payload, 14)[0] | 8)
                    struct.pack_into('<H', payload, 20, 5)
                    value = payload + b'\x01' + struct.pack('<HH', 0, 1)
                output += struct.pack('<HH', kind, len(value)) + value
                if kind == 0x0006 and row == 0:
                    output += struct.pack('<HH', 0x04BC, len(definition)) + definition
            self.assertLessEqual(len(output), len(data))
            ole.write_stream('Workbook', bytes(output).ljust(len(data), b'\x00'))
        return directory, source

    def test_shared_formula_expressions_and_caches_survive_real_calc(self):
        directory, source = self.shared_fixture()
        book = xlrd.open_workbook(source)
        self.assertEqual(original_formulas(source, book), [{(0, 1): 'A1+1.0', (1, 1): 'A2+1.0', (2, 1): 'A3+1.0'}])
        result = directory / 'verified.xlsx'
        convert(source, result)
        verify(source, result, [{(0, 1), (1, 1), (2, 1)}])
        for change in [('B1', 'f', 'A1+2'), ('B1', 'v', '111')]:
            changed = directory / ('changed-' + change[1] + '.xlsx')
            self.edit_package(result, changed, [change])
            with self.assertRaisesRegex(ConversionError, 'LEGACY_XLS_DATA_CHANGED'):
                preserve_numeric_roundtrip(source, changed)

    def test_small_formula_cancellation_cache_preserved_without_changing_expression(self):
        directory, source = self.shared_fixture()
        # Use a valid arithmetic expression with a tiny pre-existing BIFF cached residual.
        with olefile.OleFileIO(source, write_mode=True) as ole:
            data = bytearray(ole.openstream('Workbook').read())
            offset = next(p for p, k, v in records(data) if k == 0x0006)
            struct.pack_into('<d', data, offset + 4 + 6, 1e-12)
            ole.write_stream('Workbook', bytes(data))
        candidate = directory / 'candidate.xlsx'
        modern = Workbook()
        modern.active.title = 'Shared'
        for row in range(3):
            modern.active.append([row + 10, '=A' + str(row + 1) + '+1'])
        modern.save(candidate)
        cached = directory / 'cached.xlsx'
        self.edit_package(candidate, cached, [('B1', 'v', '0'), ('B2', 'v', '12'), ('B3', 'v', '13')])
        preserved, count = preserve_numeric_roundtrip(source, cached)
        self.assertEqual(count, 1)
        verify(source, preserved, [{(0, 1), (1, 1), (2, 1)}])
        changed = directory / 'wrong-expression.xlsx'
        self.edit_package(cached, changed, [('B1', 'f', 'A1+2')])
        with self.assertRaisesRegex(ConversionError, 'LEGACY_XLS_DATA_CHANGED'):
            preserve_numeric_roundtrip(source, changed)
        modern.close()


if __name__ == '__main__':
    unittest.main()
