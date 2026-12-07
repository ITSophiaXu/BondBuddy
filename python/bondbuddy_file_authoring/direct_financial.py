"""Conservative, deterministic checks. Ambiguous context is reported as unchecked."""
from __future__ import annotations

import argparse
import json
import re
from collections import defaultdict
from decimal import Decimal, InvalidOperation
from pathlib import Path

from .check import package, parse_xml
from . import numfmt
from .period_terms import strip_years
from .read_material import _physical_cells
from bondbuddy_word_delivery.writer import Q

VERSION = 'direct-financial-v1'
METRICS = {'资产总计': 'assets', '资产合计': 'assets', '负债合计': 'liabilities',
           '所有者权益合计': 'equity', '股东权益合计': 'equity', '营业收入': 'revenue',
           '净利润': 'net_profit', '经营活动产生的现金流量净额': 'operating_cash_flow'}
REQUIRED = set(METRICS.values())
NUMBER = re.compile(r'^[-−]?(?:\d{1,3}(?:[,，]\d{3})+|\d+)(?:[.．]\d+)?$')
INLINE_NUMBER = re.compile(r'(?<![\d,.，．])[-−]?(?:\d{1,3}(?:[,，]\d{3})+|\d+)(?:[.．]\d+)?(?![\d,.，．])')
AMOUNT_WITH_UNIT = re.compile(r'(?<![\d,.，．])(-?(?:[0-9]{1,3}(?:,[0-9]{3})+|[0-9]+)(?:\.[0-9]+)?)\s*(百万元|亿元|万元|千元|元)')
PERIOD = re.compile(r'(20\d{2})年(?:(?:\d{1,2}\s*[-—–至]\s*)?(\d{1,2})月|度|末)')
CELL = re.compile(r'^([A-Z]+)([1-9]\d*)$')


def number(text):
    result = numfmt.parse(text)
    return result[0] if result and result[0] != 'DASH' and not result[1].pct else None


def metric(text):
    value = re.sub(r'[\s：:]', '', re.split(r'[（(]', str(text), 1)[0])
    value = re.sub(r'^(?:[一二三四五六七八九十]+[、.]|其中)', '', value)
    return METRICS.get(value)


def period(text):
    found = PERIOD.search(str(text))
    return f'{found.group(1)}-{int(found.group(2) or 12):02d}' if found else None


def context(text):
    text = str(text)
    scope = 'consolidated' if '合并' in text and '母公司' not in text else 'parent' if '母公司' in text and '合并' not in text else None
    units = [name for name in numfmt.POW if re.search(r'(?:单位|金额单位)[：:]?\s*(?:人民币)?' + name, text)]
    unit = units[0] if len(units) == 1 else None
    return scope, unit


def multiplier(unit):
    return numfmt.convert(Decimal(1), unit, '元')


def amount(text, unit):
    parsed = number(text)
    if parsed is None:
        return None
    scale = multiplier(unit)
    # A displayed amount is rounded to its last shown digit. Treat differences
    # within the combined rounding intervals as unconfirmed, not errors.
    tolerance = scale * Decimal(10) ** parsed.as_tuple().exponent / 2
    return parsed * scale, tolerance


def measured(item):
    if isinstance(item, Decimal):
        return item, Decimal(0)
    return item[0], item[1] if len(item) > 1 and isinstance(item[1], Decimal) else Decimal(0)


def xlsx_facts(materials, issuer):
    facts = defaultdict(list)
    for material in materials:
        if material.get('role') not in ('audit', 'financial', 'interimFinancial') or material.get('media_type') != 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet':
            continue
        sheets = defaultdict(dict)
        for record in material.get('records', []):
            if record.get('locator_type') != 'xlsx_cell' or record.get('formatting', {}).get('sheet_state') != 'visible':
                continue
            uncertainty = record.get('uncertainty') or []
            formatting = record.get('formatting') or {}
            if uncertainty:
                if uncertainty != ['formula_cached_result_unverified'] or formatting.get('cached_formula_result') is None:
                    continue
                displayed = str(formatting['cached_formula_result'])
            else:
                displayed = str(record.get('literal_quote', ''))
            locator = record.get('locator') or {}
            match = CELL.fullmatch(str(locator.get('cell', '')))
            if match:
                column = 0
                for letter in match.group(1):
                    column = column * 26 + ord(letter) - 64
                sheets[str(locator.get('sheet', ''))][(int(match.group(2)), column)] = displayed
        for title, grid in sheets.items():
            head = ' '.join(value for (row, _), value in grid.items() if row <= 20)
            if issuer not in head:
                continue
            scope, unit = context(title + ' ' + head)
            if not scope or not unit:
                continue
            current_period = next((period(value) for (row, _), value in grid.items() if row <= 4 and period(value)), None)
            # A report date above the header is context, not a value column.
            # In particular, the second column of these workbooks is 行次; treating
            # its date cell as a value column would compare row numbers as money.
            header_row = next((row for (row, col), value in sorted(grid.items())
                               if row <= 6 and col <= 3 and re.sub(r'\s', '', value).startswith('项目')), None)
            if header_row is None:
                continue
            columns = {}
            for (row, col), value in grid.items():
                if row != header_row or col <= 2:
                    continue
                if found := period(value):
                    columns[col] = found
                elif current_period and value.strip() in ('期末余额', '本期金额'):
                    columns[col] = current_period
            for (row, col), label in grid.items():
                key = metric(label) if col <= 3 else None
                if not key:
                    continue
                for value_col, report_period in columns.items():
                    parsed = amount(grid.get((row, value_col), ''), unit)
                    if parsed is not None:
                        facts[(scope, report_period, key)].append((*parsed, material.get('material_id'), title))
    return facts


def text(node):
    return ''.join(node.itertext()).strip()


def grouped_amount_columns(table):
    """Resolve true Word grid spans. Empty, unmerged headings imply no mapping."""
    dates, subs = {}, {}
    for row in table.findall(Q('tr'))[:4]:
        for _, gc, span, _, cell in _physical_cells(row):
            label = re.sub(r'\s+', '', text(cell))
            found = period(label)
            sub = None
            if re.fullmatch(r'(?:占比|比例|比重)(?:[（(]%[)）])?|%', label):
                sub = 'ratio'
            elif re.fullmatch(r'金额(?:[（(](?:百万元|亿元|万元|千元|元)[)）])?', label):
                sub = 'amount'
            if found:
                for col in range(gc, gc + span):
                    if col in dates and dates[col] != found:
                        return None
                    dates[col] = found
            if sub:
                if span != 1 or gc in subs and subs[gc] != sub:
                    return None
                subs[gc] = sub
        if 'ratio' in subs.values():
            break
    if not subs or 'amount' not in subs.values() or any(col not in dates for col in subs):
        return None
    if any(col not in subs for col in dates):
        return None
    return {col: dates[col] for col, sub in subs.items() if sub == 'amount'}


def docx_facts(path, issuer):
    root = parse_xml(package(path)['word/document.xml'])
    body = root.find(Q('body'))
    all_text = text(body)
    facts = defaultdict(list)
    citations = defaultdict(list)
    unchecked = []
    if issuer not in all_text:
        return facts, citations, ['target_issuer_unconfirmed']
    preceding = []
    for child in body:
        if child.tag == Q('p'):
            value = text(child)
            if value:
                preceding = (preceding + [value])[-8:]
                key = next((name for label, name in METRICS.items() if label in value), None)
                report_period = period(value)
                scope, unit = context(' '.join(preceding))
                numbers = AMOUNT_WITH_UNIT.findall(strip_years(value))
                distinct_periods = set(PERIOD.findall(value))
                if key and report_period and scope and len(numbers) == 1 and len(distinct_periods) == 1:
                    parsed = amount(*numbers[0])
                    if parsed is not None:
                        citations[(scope, report_period, key)].append(parsed)
                elif key and len(distinct_periods) > 1:
                    unchecked.append('multi_period_sentence')
        elif child.tag == Q('tbl'):
            rows = [[text(cell) for cell in row.findall(Q('tc'))] for row in child.findall(Q('tr'))]
            grouped = any(re.search(r'占比|比例|比重|%', value) for row in rows[:2] for value in row)
            if grouped:
                columns = grouped_amount_columns(child)
                if columns is None:
                    unchecked.append('grouped_amount_ratio_header_unchecked')
                    continue
            caption = ' '.join(preceding[-5:]) + ' ' + ' '.join(' '.join(row) for row in rows[:3])
            scope, unit = context(caption)
            if not scope or not unit:
                continue
            if not grouped:
                columns = {}
                for row_xml in child.findall(Q('tr'))[:4]:
                    for _, gc, _, _, cell in _physical_cells(row_xml):
                        if found := period(text(cell)):
                            columns[gc] = found
            for row, row_xml in zip(rows, child.findall(Q('tr'))):
                key = next((metric(value) for value in row[:2] if metric(value)), None)
                if not key:
                    continue
                amounts = {gc: text(cell) for _, gc, span, merge, cell in _physical_cells(row_xml)
                           if span == 1 and merge != 'continue'}
                for col, report_period in columns.items():
                    parsed = amount(amounts.get(col, ''), unit)
                    if parsed is not None:
                        facts[(scope, report_period, key)].append(parsed)
    return facts, citations, unchecked


def verify(path, data, baseline_path=None, notes=()):
    issuer = data.get('issuer_name')
    if not isinstance(issuer, str) or not issuer.strip():
        return {'version': VERSION, 'status': 'not_checked', 'compared': 0, 'issues': [], 'unchecked': ['issuer_unconfirmed']}
    source = xlsx_facts(data.get('materials', []), issuer.strip())
    target, citations, unchecked = docx_facts(path, issuer.strip())
    unchecked.extend(str(item) for item in data.get('source_unchecked', []) if isinstance(item, str))
    issues = []
    compared = 0
    unique = {}
    for key in sorted(source.keys() & target.keys()):
        before = {measured(item) for item in source[key]}
        after = {measured(item) for item in target[key]}
        if len(before) != 1 or len(after) != 1:
            unchecked.append('ambiguous_' + '_'.join(key))
            continue
        (original, original_tolerance), (revised, revised_tolerance) = next(iter(before)), next(iter(after))
        compared += 1
        if abs(original - revised) > original_tolerance + revised_tolerance + Decimal('0.01'):
            issues.append({'code': 'STATEMENT_VALUE_MISMATCH', 'scope': key[0], 'period': key[1], 'metric': key[2],
                           'source': str(original), 'document': str(revised)})
        for citation in citations.get(key, []):
            cited, cited_tolerance = measured(citation)
            compared += 1
            if abs(cited - revised) > cited_tolerance + revised_tolerance + Decimal('0.01'):
                issues.append({'code': 'BODY_CITATION_MISMATCH', 'scope': key[0], 'period': key[1], 'metric': key[2],
                               'table': str(revised), 'body': str(cited)})
        unique[key] = (revised, revised_tolerance)
    for scope, report_period in {(key[0], key[1]) for key in unique}:
        a = unique.get((scope, report_period, 'assets'))
        l = unique.get((scope, report_period, 'liabilities'))
        e = unique.get((scope, report_period, 'equity'))
        if a is not None and l is not None and e is not None:
            compared += 1
            if abs(a[0] - l[0] - e[0]) > a[1] + l[1] + e[1] + Decimal('0.01'):
                issues.append({'code': 'BALANCE_SHEET_TOTAL_MISMATCH', 'scope': scope, 'period': report_period})
    if not source or not target:
        unchecked.append('statement_context_unconfirmed')
    contexts = {(key[0], key[1]) for key in source}
    complete = bool(contexts) and source.keys() <= unique.keys() and all(
        (scope, report_period, metric_name) in unique
        for scope, report_period in contexts for metric_name in REQUIRED)
    if not complete:
        unchecked.append('main_statement_coverage_incomplete')
    note_coverage = {"note_tables":0,"note_cells":0,"note_compared":0}
    if notes:
        from .direct_evidence import amount_notes
        from .direct_prepare import parse_profile
        from .finance_labels import compact, normalize_label
        from .finance_ledger import _read_notes
        from . import numfmt
        ledger={"notes":[],"preparers":set(),"unchecked":[]}
        for note in notes:
            _read_notes(note,note.stem,compact(issuer),ledger)
        note_coverage["note_tables"]=len(ledger["notes"])
        rows=defaultdict(list)
        for t in ledger["notes"]:
            for record in amount_notes(t):
                note_coverage["note_cells"]+=1
                if record["issuer_verified"] and record["unit"] and record["scope"] and record["period"]:
                    rows[record["label"],record["period"],record["scope"]].append(record)
        for t in parse_profile(package(path),None)[2]:
            if not t["unit"] or not t["scope"]: continue
            for row in t["rows"][t["header_rows"]:]:
                if not row: continue
                for col in t["columns"]:
                    entries=[r for r in rows.get((normalize_label(row[0]["text"]),col["period"],t["scope"]),())
                             if r["account"] and r["account"] in compact(t["caption"]) and r["kind"]==col["kind"]]
                    cell=next((c for c in row if c["gc"]==col["gc"] and c["span"]==1),None)
                    if len(entries)!=1 or not cell or col["sub"]!="amount": continue
                    p=numfmt.parse(cell["text"])
                    if not p or p[0]=="DASH" or p[1].pct: continue
                    entry=entries[0]
                    expected=numfmt.convert(Decimal(entry["value"]),entry["unit"],t["unit"])
                    note_coverage["note_compared"]+=1
                    compared+=1
                    if not numfmt.close(p[0],expected,p[1].places):
                        issues.append({"code":"NOTE_VALUE_MISMATCH","scope":t["scope"],"period":col["period"],
                                       "metric":entry["label"],"source":entry["loc"],"document":cell["loc"]})
        if not note_coverage["note_compared"]:
            unchecked.append("notes_no_unique_comparable_cells")
    blocking = {'issuer_unconfirmed', 'target_issuer_unconfirmed', 'main_statement_coverage_incomplete',
                'statement_context_unconfirmed', 'financial_source_format_unchecked', 'financial_source_parse_unchecked'}
    incomplete = any(code.partition(':')[0] in blocking for code in unchecked)
    return {'version': VERSION, 'status': 'mismatch' if issues else 'passed' if complete and not incomplete else 'not_checked',
            'compared': compared, 'issues': issues[:100], 'unchecked': sorted(set(unchecked)),
            'coverage': {'compared': compared, 'main_metrics': len(unique), **note_coverage,
                         'tables_skipped': unchecked.count('grouped_amount_ratio_header_unchecked')}}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--clean', type=Path, required=True)
    parser.add_argument('--input', type=Path, required=True)
    parser.add_argument('--baseline',type=Path)
    parser.add_argument('--notes',type=Path,action='append',default=[])
    args = parser.parse_args()
    print(json.dumps(verify(args.clean, json.loads(args.input.read_text(encoding='utf-8')),args.baseline,args.notes), ensure_ascii=False))


if __name__ == '__main__':
    main()
