"""Bounded BIFF XLS -> XLSX conversion; adopt only independently preserved cell data."""
import argparse
import datetime as dt
import json
import math
import os
import re
import shutil
import signal
import struct
import subprocess
import tempfile
import zipfile
from pathlib import Path

from bondbuddy_legacy_doc import ConversionError, limits

VERSION = 'legacy-xlsx-v1'
MAX_BYTES = 100 * 1024**2
MAX_CELLS = 2_000_000


def records(data):
    offset = 0
    while offset + 4 <= len(data):
        kind, size = struct.unpack_from('<HH', data, offset)
        if kind == size == 0:
            if any(data[offset:]):
                raise ConversionError('LEGACY_XLS_INVALID')
            return
        end = offset + 4 + size
        if end > len(data):
            raise ConversionError('LEGACY_XLS_INVALID')
        yield offset, kind, data[offset + 4:end]
        offset = end


def inspect_xls(source):
    import olefile
    if not source.is_file() or not 1 <= source.stat().st_size <= MAX_BYTES:
        raise ConversionError('LEGACY_XLS_INVALID')
    try:
        with olefile.OleFileIO(str(source), raise_defects=olefile.DEFECT_INCORRECT) as ole:
            names = {p.casefold() for entry in ole.listdir(streams=True, storages=True) for p in entry}
            if {'encryptedpackage', 'encryptioninfo'} & names:
                raise ConversionError('LEGACY_XLS_ENCRYPTED')
            if {'vba', '_vba_project_cur', 'macros', 'objectpool', 'activex'} & names:
                raise ConversionError('LEGACY_XLS_ACTIVE_CONTENT')
            stream = 'Workbook' if ole.exists('Workbook') else 'Book'
            if not ole.exists(stream) or ole.get_size(stream) > MAX_BYTES:
                raise ConversionError('LEGACY_XLS_INVALID')
            with ole.openstream(stream) as f:
                data = f.read(MAX_BYTES + 1)
        sheets = []
        for offset, kind, value in records(data):
            if offset == 0 and (kind != 0x0809 or len(value) < 4 or struct.unpack_from('<HH', value) not in [(0x0600, 5), (0x0500, 5)]):
                raise ConversionError('LEGACY_XLS_INVALID')
            if kind == 0x002F:
                raise ConversionError('LEGACY_XLS_ENCRYPTED')
            if kind == 0x0085:
                if len(value) < 8 or value[5] != 0:
                    raise ConversionError('LEGACY_XLS_ACTIVE_CONTENT')
                sheets.append(struct.unpack_from('<I', value)[0])
            # External workbooks, add-ins and DDE are never opened by the converter.
            if kind == 0x0023 or kind == 0x01AE and (len(value) < 4 or struct.unpack_from('<H', value, 2)[0] != 0x0401):
                raise ConversionError('LEGACY_XLS_EXTERNAL_CONTENT')
        if not sheets or len(sheets) != len(set(sheets)):
            raise ConversionError('LEGACY_XLS_INVALID')
        positions = {offset: index for index, offset in enumerate(sheets)}
        formulas = [set() for _ in sheets]
        current = None
        for offset, kind, value in records(data):
            if offset in positions:
                current = positions[offset]
            if kind == 0x0006 and current is not None:
                if len(value) < 22:
                    raise ConversionError('LEGACY_XLS_INVALID')
                row, col = struct.unpack_from('<HH', value)
                formulas[current].add((row, col))
            if kind == 0x000A:
                current = None
        return formulas
    except ConversionError:
        raise
    except Exception as error:
        raise ConversionError('LEGACY_XLS_INVALID') from error



def original_formulas(source, book):
    """Decode BIFF normal/shared expressions without executing any formula."""
    import olefile
    from xlrd.formula import decompile_formula, FMLA_TYPE_CELL, FMLA_TYPE_SHARED
    with olefile.OleFileIO(source) as ole:
        data = ole.openstream('Workbook' if ole.exists('Workbook') else 'Book').read(MAX_BYTES + 1)
    offsets = {struct.unpack_from('<I', value)[0]: index for index, (_, _, value) in enumerate((r for r in records(data) if r[1] == 0x0085))}
    formulas, shared = [dict() for _ in offsets], [dict() for _ in offsets]
    current = None
    for offset, kind, value in records(data):
        if offset in offsets:
            current = offsets[offset]
        if current is not None:
            if kind == 0x0006:
                row, col = struct.unpack_from('<HH', value)
                length = struct.unpack_from('<H', value, 20)[0]
                if len(value) < 22 + length:
                    raise ConversionError('LEGACY_XLS_INVALID')
                formulas[current][row, col] = value[22:22 + length]
            elif kind == 0x04BC:
                if len(value) < 10:
                    raise ConversionError('LEGACY_XLS_INVALID')
                first, last, left, right = struct.unpack_from('<HHBB', value)
                length = struct.unpack_from('<H', value, 8)[0]
                if len(value) < 10 + length:
                    raise ConversionError('LEGACY_XLS_INVALID')
                shared[current][first, left] = (last, right, value[10:10 + length])
        if kind == 0x000A:
            current = None
    result = []
    for index, cells in enumerate(formulas):
        decoded = {}
        for (row, col), tokens in cells.items():
            mode = FMLA_TYPE_CELL
            if tokens[:1] == b'\x01':
                if len(tokens) != 5:
                    raise ConversionError('LEGACY_XLS_FORMULA_UNSUPPORTED')
                anchor = struct.unpack_from('<HH', tokens, 1)
                definition = shared[index].get(anchor)
                if not definition or not anchor[0] <= row <= definition[0] or not anchor[1] <= col <= definition[1]:
                    raise ConversionError('LEGACY_XLS_FORMULA_UNSUPPORTED')
                tokens, mode = definition[2], FMLA_TYPE_SHARED
            try:
                text = decompile_formula(book, tokens, len(tokens), mode, browx=row, bcolx=col)
            except Exception as error:
                raise ConversionError('LEGACY_XLS_FORMULA_UNSUPPORTED') from error
            if not isinstance(text, str) or text.startswith(('SHARED FMLA', 'ARRAY FMLA')):
                raise ConversionError('LEGACY_XLS_FORMULA_UNSUPPORTED')
            decoded[row, col] = text
        result.append(decoded)
    return result


def formula_tokens(text):
    from decimal import Decimal
    from openpyxl.formula import Tokenizer
    result = []
    for token in Tokenizer(text if text.startswith('=') else '=' + text).items:
        value = token.value if token.subtype == 'TEXT' else token.value.upper()
        if token.subtype == 'NUMBER':
            value = Decimal(value)  # Exact equality for 1, 1.0 and 1E0, without rounding.
        if token.subtype == 'RANGE':
            # BIFF Area3d can spell a single-cell reference as Sheet!A1:A1.
            # Collapse only identical endpoints, preserving sheet and $ anchors.
            prefix, separator, reference = value.rpartition('!')
            match = re.fullmatch(r'(\$?[A-Z]{1,3}\$?[1-9][0-9]*):\1', reference)
            if match:
                value = (prefix + separator if separator else '') + match[1]
        # Text literals, absolute refs, operators and intersection whitespace stay exact.
        result.append((token.type, token.subtype, value))
    return tuple(result)


def preserve_numeric_roundtrip(source, result):
    """Keep original IEEE values/caches when Calc only changes storage precision.

    This is part of conversion, followed by independent exact-cell verification.
    Formula text must first match the independently decoded BIFF expression.
    Significant recalculations, type changes and unsupported formulas are rejected.
    """
    import posixpath
    import xlrd
    from openpyxl import load_workbook
    from openpyxl.utils.cell import coordinate_to_tuple
    from lxml import etree
    book = xlrd.open_workbook(source, formatting_info=True, on_demand=True)
    expression_book = load_workbook(result, data_only=False, read_only=True, keep_links=False)
    try:
        if book.sheet_names() != expression_book.sheetnames:
            raise ConversionError('LEGACY_XLS_DATA_CHANGED')
        decoded = original_formulas(source, book)
        for index, cells in enumerate(decoded):
            sheet = expression_book.worksheets[index]
            if sheet.max_row * sheet.max_column > MAX_CELLS:
                raise ConversionError('LEGACY_XLS_OUTPUT_LIMIT')
            seen = set()
            for row_index, row in enumerate(sheet.iter_rows()):
                for column_index, expression in enumerate(row):
                    position = row_index, column_index
                    if position in cells:
                        if expression.data_type != 'f' or not isinstance(expression.value, str) or formula_tokens(cells[position]) != formula_tokens(expression.value):
                            raise ConversionError('LEGACY_XLS_DATA_CHANGED')
                        seen.add(position)
            if seen != set(cells):
                raise ConversionError('LEGACY_XLS_DATA_CHANGED')
        ns = {'s': 'http://schemas.openxmlformats.org/spreadsheetml/2006/main'}
        parser = etree.XMLParser(resolve_entities=False, no_network=True)
        changed, count = {}, 0
        with zipfile.ZipFile(result) as package:
            workbook = etree.fromstring(package.read('xl/workbook.xml'), parser)
            relationships = etree.fromstring(package.read('xl/_rels/workbook.xml.rels'), parser)
            paths = {e.get('Id'): e.get('Target') for e in relationships if e.get('TargetMode') != 'External'}
            total_cells = 0
            for index, sheet in enumerate(workbook.find('s:sheets', ns)):
                original = book.sheet_by_index(index)
                total_cells += original.nrows * original.ncols
                if total_cells > MAX_CELLS:
                    raise ConversionError('LEGACY_XLS_OUTPUT_LIMIT')
                ref = sheet.get('{http://schemas.openxmlformats.org/officeDocument/2006/relationships}id')
                target = paths.get(ref, '')
                path = target.lstrip('/') if target.startswith('/') else posixpath.normpath('xl/' + target)
                if not path.startswith('xl/worksheets/') or path not in package.namelist():
                    raise ConversionError('LEGACY_XLS_INVALID')
                tree = etree.fromstring(package.read(path), parser)
                modified = False
                for cell in tree.findall('.//s:sheetData/s:row/s:c', ns):
                    if cell.get('t', 'n') != 'n':
                        continue
                    value = cell.find('s:v', ns)
                    if value is None or value.text is None:
                        continue
                    row, col = coordinate_to_tuple(cell.get('r'))
                    if row > original.nrows or col > original.ncols:
                        continue
                    raw = original.cell(row - 1, col - 1)
                    if raw.ctype != xlrd.XL_CELL_NUMBER:
                        continue
                    before, after = float(raw.value), float(value.text)
                    if before == after:
                        continue
                    same_precision = format(before, '.15g') == format(after, '.15g')
                    cancellation_cache = (row - 1, col - 1) in decoded[index] and (before == 0 or after == 0)
                    if not math.isfinite(before) or not math.isfinite(after) or abs(before - after) > 0.0001 or not (same_precision or cancellation_cache):
                        raise ConversionError('LEGACY_XLS_DATA_CHANGED')
                    # No rounding: copy the original double's round-trip decimal exactly.
                    value.text = repr(before)
                    modified, count = True, count + 1
                if modified:
                    changed[path] = etree.tostring(tree, encoding='UTF-8', xml_declaration=True)
                book.unload_sheet(index)
            if not changed:
                return result, 0
            preserved = result.with_name('source-preserved.xlsx')
            with zipfile.ZipFile(preserved, 'w') as destination:
                for member in package.infolist():
                    destination.writestr(member, changed.get(member.filename, package.read(member.filename)))
        # Replace the temporary Calc derivative before the caller copies it.
        # At most two output files coexist, matching the reserved disk budget.
        preserved.replace(result)
        return result, count
    finally:
        expression_book.close()
        book.release_resources()


def verify(source, result, formulas):
    import xlrd
    from openpyxl import load_workbook
    book = xlrd.open_workbook(source, formatting_info=True, on_demand=True)
    cached = load_workbook(result, data_only=True, keep_links=False)
    formula_book = load_workbook(result, data_only=False, keep_links=False)
    try:
        if book.sheet_names() != cached.sheetnames or len(formulas) != book.nsheets:
            raise ConversionError('LEGACY_XLS_DATA_CHANGED')
        cells = 0
        for index in range(book.nsheets):
            old = book.sheet_by_index(index)
            new, expressions = cached.worksheets[index], formula_book.worksheets[index]
            if old.nrows * old.ncols > MAX_CELLS or new.max_row * new.max_column > MAX_CELLS:
                raise ConversionError('LEGACY_XLS_OUTPUT_LIMIT')
            cells += old.nrows * old.ncols
            if cells > MAX_CELLS:
                raise ConversionError('LEGACY_XLS_OUTPUT_LIMIT')
            old_merges = {(a + 1, b, c + 1, d) for a, b, c, d in old.merged_cells}
            new_merges = {(m.min_row, m.max_row, m.min_col, m.max_col) for m in new.merged_cells.ranges}
            if old_merges != new_merges or new.sheet_state != ['visible', 'hidden', 'veryHidden'][old.visibility]:
                raise ConversionError('LEGACY_XLS_DATA_CHANGED')
            actual_formulas = {(c.row - 1, c.column - 1) for row in expressions for c in row if c.data_type == 'f'}
            # Calc represents BIFF literal booleans as constant TRUE()/FALSE() formulas.
            # Accept only that exact equivalent; every original formula must remain a formula.
            equivalent_booleans = set()
            for row, col in actual_formulas - formulas[index]:
                if row < old.nrows and col < old.ncols:
                    cell = old.cell(row, col)
                    expression = expressions.cell(row + 1, col + 1).value
                    if cell.ctype == xlrd.XL_CELL_BOOLEAN and expression == ('=TRUE()' if cell.value else '=FALSE()'):
                        equivalent_booleans.add((row, col))
            if actual_formulas - equivalent_booleans != formulas[index]:
                raise ConversionError('LEGACY_XLS_DATA_CHANGED')
            # Compare every original cell, then reject introduced nonempty cells as well.
            expected_positions = set()
            for row_index in range(old.nrows):
                for column in range(old.ncols):
                    cell = old.cell(row_index, column)
                    value = new.cell(row_index + 1, column + 1).value
                    expected = cell.value
                    if cell.ctype in (xlrd.XL_CELL_EMPTY, xlrd.XL_CELL_BLANK):
                        expected = None
                    elif cell.ctype == xlrd.XL_CELL_DATE:
                        expected = xlrd.xldate_as_datetime(expected, book.datemode)
                        if isinstance(value, dt.time):
                            expected = expected.time()
                    elif cell.ctype == xlrd.XL_CELL_BOOLEAN:
                        expected = bool(expected)
                    elif cell.ctype == xlrd.XL_CELL_ERROR:
                        expected = xlrd.error_text_from_code[expected]
                    if expected not in (None, ''):
                        expected_positions.add((row_index + 1, column + 1))
                    if isinstance(expected, (int, float)) and not isinstance(expected, bool):
                        same = isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(expected) and math.isfinite(value) and float(expected) == float(value)
                    else:
                        same = expected == value or expected in (None, '') and value in (None, '')
                    if not same:
                        raise ConversionError('LEGACY_XLS_DATA_CHANGED')
            if {(c.row, c.column) for row in new for c in row if c.value not in (None, '')} != expected_positions:
                raise ConversionError('LEGACY_XLS_DATA_CHANGED')
            book.unload_sheet(index)
    finally:
        cached.close()
        formula_book.close()
        book.release_resources()


def convert(source, destination, executable='libreoffice', timeout=90):
    source, destination = Path(source).resolve(), Path(destination).resolve()
    formulas = inspect_xls(source)
    process = None
    with tempfile.TemporaryDirectory(prefix='bb-legacy-excel-', dir=source.parent) as name:
        root = Path(name)
        (root / 'profile/user').mkdir(parents=True)
        (root / 'profile/user/registrymodifications.xcu').write_text(
            '<oor:items xmlns:oor="http://openoffice.org/2001/registry">'
            '<item oor:path="/org.openoffice.Office.Common/Security/Scripting"><prop oor:name="MacroSecurityLevel" oor:op="fuse"><value>3</value></prop></item>'
            '<item oor:path="/org.openoffice.Office.Calc/Content/Update"><prop oor:name="Link" oor:op="fuse"><value>2</value></prop></item>'
            '<item oor:path="/org.openoffice.Office.Calc/Formula/Load"><prop oor:name="OOXMLRecalcMode" oor:op="fuse"><value>0</value></prop></item>'
            '</oor:items>', encoding='utf-8')
        local, out = root / 'source.xls', root / 'output'
        shutil.copyfile(source, local)
        out.mkdir()
        env = {k: os.environ[k] for k in ['PATH', 'LANG', 'LC_ALL', 'LD_LIBRARY_PATH'] if k in os.environ}
        env.update(HOME=str(root), TMPDIR=str(root), XDG_CACHE_HOME=str(root / 'cache'), SAL_USE_VCLPLUGIN='svp')
        try:
            process = subprocess.Popen([executable, '-env:UserInstallation=' + (root / 'profile').as_uri(), '--headless', '--nologo', '--nodefault', '--norestore', '--nolockcheck', '--infilter=MS Excel 97', '--convert-to', 'xlsx:Calc MS Excel 2007 XML', '--outdir', str(out), str(local)], env=env, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True, preexec_fn=limits)
            def stop(signum, frame):
                if process.poll() is None:
                    os.killpg(process.pid, signal.SIGKILL)
                raise ConversionError('LEGACY_XLS_INTERRUPTED')
            previous = signal.signal(signal.SIGTERM, stop)
            try:
                code = process.wait(timeout=timeout)
            except subprocess.TimeoutExpired as error:
                raise ConversionError('LEGACY_XLS_TIMEOUT') from error
            finally:
                signal.signal(signal.SIGTERM, previous)
                if process.poll() is None:
                    os.killpg(process.pid, signal.SIGKILL)
                    process.wait()
            result = out / 'source.xlsx'
            if code != 0 or not result.is_file() or not 1 <= result.stat().st_size <= MAX_BYTES:
                raise ConversionError('LEGACY_XLS_CONVERSION_FAILED')
            with zipfile.ZipFile(result) as z:
                if '[Content_Types].xml' not in z.namelist() or 'xl/workbook.xml' not in z.namelist() or sum(i.file_size for i in z.infolist()) > 300 * 1024**2:
                    raise ConversionError('LEGACY_XLS_OUTPUT_LIMIT')
            result, precision_cells = preserve_numeric_roundtrip(local, result)
            verify(local, result, formulas)
            with result.open('rb') as src, destination.open('xb') as dst:
                shutil.copyfileobj(src, dst)
        except FileNotFoundError as error:
            raise ConversionError('LEGACY_XLS_CONVERTER_UNAVAILABLE') from error
    return {'version': VERSION, 'original_numeric_caches_preserved': precision_cells}


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('source')
    parser.add_argument('destination')
    args = parser.parse_args()
    try:
        print(json.dumps(convert(args.source, args.destination)))
    except Exception as error:
        print(json.dumps({'error': str(error) if isinstance(error, ConversionError) else 'LEGACY_XLS_CONVERSION_FAILED'}))
        raise SystemExit(1)
