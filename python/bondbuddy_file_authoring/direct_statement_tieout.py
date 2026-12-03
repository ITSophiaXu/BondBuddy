"""Re-read the pinned workbooks and delivered Word primary statements, independent of the edit ledger."""
import argparse
import json
import re
from collections import defaultdict
from decimal import Decimal
from pathlib import Path

from openpyxl import load_workbook

from .direct_financial import METRICS, REQUIRED, VERSION
from .direct_source_equity import reconcile as reconcile_equity
from .direct_equity_rollforward import confirmed, identifies_issuer, schedules
from .direct_source_facts import UNIT, UNIT_SCALE, amount, checked_path, compact, label_key, periods, scopes, word_content


STATEMENTS = {'资产负债表': {'assets', 'liabilities', 'equity'}, '利润表': {'revenue', 'net_profit'},
              '现金流量表': {'operating_cash_flow'}}


def statement(text):
    names = [name for name in STATEMENTS if name in text]
    return names[0] if len(names) == 1 else None


def key_of(text):
    name = re.sub(r'[（(][^）)]*[）)]', '', label_key(text))
    name = re.sub(r'^(?:一|二|三|四|五|六|七|八|九|十)[、.]', '', name)
    return METRICS.get(name)


def one(options):
    values = set(options)
    return values.pop() if len(values) == 1 else None


def unit_of(lines):
    return one(u for line in lines for u in UNIT.findall(compact(line)))


def numbers(rows, header, column, unit, metrics):
    result = defaultdict(list)
    for row in rows[header + 1:]:
        if column >= len(row):
            continue
        metric = next((key_of(v) for v in row[:min(column, 3)] if key_of(v) in metrics), None)
        value = amount(row[column])
        if metric and value is not None:
            scale = Decimal(UNIT_SCALE[unit])
            result[metric].append((value * scale, Decimal(1).scaleb(value.as_tuple().exponent) * scale / 2))
    return result


def workbook_values(paths, issuer, end):
    output, scopes_seen, gaps = defaultdict(list), set(), set()
    for path in paths:
        book = load_workbook(path, read_only=True, data_only=True)
        try:
            rolls = schedules(book, issuer, path.name)
            for sheet in book:
                if sheet.sheet_state != 'visible':
                    continue
                rows = list(sheet.values)
                header = next((i for i, row in enumerate(rows[:30]) if any(compact(v) == '项目' for v in row)), None)
                if header is None:
                    continue
                context = [compact(v) for r in rows[:header] for v in r if v is not None]
                titles = [compact(sheet.title), *context]
                kind = one(filter(None, (statement(c) for c in titles)))
                if not kind or not identifies_issuer(context,issuer):
                    continue
                report_dates = {d for c in context for d, _, _ in periods(c)}
                scope = one(s for c in titles if statement(c) for s in scopes(c))
                if not scope:
                    # A standalone statement requires an explicit scope in the material.
                    scope = one(s for c in titles for s in scopes(c))
                unit = unit_of(context)
                explicit = [i for i, v in enumerate(rows[header]) if end in {p[0] for p in periods(v)}]
                soft = ('期末余额', '期末数') if kind == '资产负债表' else ('本期金额', '本期发生额', '本期数')
                current = explicit or [i for i, v in enumerate(rows[header]) if compact(v) in soft and report_dates == {end}]
                if not current and end not in report_dates:
                    continue
                if not scope or not unit or len(current) != 1:
                    gaps.add('workbook_statement_context_unconfirmed')
                    continue
                scopes_seen.add(scope)
                measured = numbers(rows, header, current[0], unit, STATEMENTS[kind])
                if kind == '资产负债表':
                    # Several workbooks ship a broken cached total. Recompute from the
                    # original cells only if the independent component sum and A-L agree.
                    derived, conflicts = [], []
                    meta = dict(scope=scope, unit=unit, issuer=issuer, topic='balance', stamp=end)
                    reconcile_equity(rows[header:], meta, lambda r, c: f'{r + header + 1},{c + 1}', derived, conflicts)
                    for fact in derived:
                        if fact['period'] == end and key_of(fact['label']) == 'equity':
                            measured['equity'] = [(Decimal(fact['value']) * UNIT_SCALE[unit], Decimal(0))]
                    if any(item['source'].endswith(',' + str(current[0] + 1)) for item in conflicts):
                        gaps.add('workbook_equity_component_conflict')
                    proof = confirmed(rolls,scope,end,one(measured.get('assets',())),one(measured.get('liabilities',())))
                    if proof and not measured.get('equity'):
                        measured['equity']=[(proof['value_yuan'],proof['tolerance'])]
                for metric, matches in measured.items():
                    output[scope, metric].extend(matches)
        finally:
            book.close()
    return output, scopes_seen, gaps


def word_values(path, issuer, end):
    blocks = word_content(path)
    if not any(issuer in compact(b.get('text')) for b in blocks):
        return {}, {'target_issuer_unconfirmed'}
    result, context, gaps = defaultdict(list), [], set()
    for b in blocks:
        if 'rows' not in b:
            if b['text'].strip():
                context = (context + [compact(b['text'])])[-6:]
            continue
        rows = b['rows']
        caption = next((c for c in reversed(context) if len(c) <= 90 and statement(c) and not re.search(r'[。；]', c)), '')
        kind = statement(caption)
        if kind and rows:
            scope = one(scopes(caption)) or one(s for c in context[-3:] for s in scopes(c))
            unit = unit_of(context[-3:] + [v for row in rows[:2] for v in row])
            for h, row in enumerate(rows[:4]):
                matches = [i for i, v in enumerate(row) if end in {p[0] for p in periods(v)}]
                if not matches:
                    continue
                if not scope or not unit or len(matches) != 1:
                    gaps.add('word_statement_context_unconfirmed')
                    break
                for metric, candidates in numbers(rows, h, matches[0], unit, STATEMENTS[kind]).items():
                    result[scope, metric].extend(candidates)
                break
        context = []
    return result, gaps


def tieout(workbooks, document, issuer, end):
    source, scopes_seen, gaps = workbook_values(workbooks, compact(issuer), end)
    result, doc_gaps = word_values(document, compact(issuer), end)
    gaps.update(doc_gaps)
    if not scopes_seen:
        gaps.add('workbook_statement_context_unconfirmed')
    issues, compared, checked = [], 0, {}
    for scope in sorted(scopes_seen):
        for metric in sorted(REQUIRED):
            key = scope, metric
            supplied = one(source.get(key, ()))
            written = one(result.get(key, ()))
            if not supplied or not written:
                gaps.add('_'.join(('primary_missing_or_ambiguous', scope, metric)))
                continue
            compared += 1
            checked[key] = written
            if abs(supplied[0] - written[0]) > supplied[1] + written[1]:
                issues.append(dict(code='STATEMENT_VALUE_MISMATCH', scope=scope, metric=metric, period=end,
                                   source=str(supplied[0]), document=str(written[0])))
        balance = [checked.get((scope, k)) for k in ('assets', 'liabilities', 'equity')]
        if all(balance):
            compared += 1
            if abs(balance[0][0] - balance[1][0] - balance[2][0]) > sum(n[1] for n in balance):
                issues.append(dict(code='BALANCE_SHEET_TOTAL_MISMATCH', scope=scope, period=end))
    return dict(version=VERSION, status='mismatch' if issues else 'not_checked' if gaps else 'passed',
                compared=compared, issues=issues, unchecked=sorted(gaps))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--root', type=Path, required=True)
    parser.add_argument('--document', type=Path, required=True)
    args = parser.parse_args()
    data = json.loads((args.root / 'input.json').read_text(encoding='utf-8'))
    books = [checked_path(args.root, m['path'], m['sha256']) for m in data['materials'] if m['path'].endswith('.xlsx')]
    details = data['target']['details']
    end = max((p['end'] for p in details.get('target_reporting_periods', []) if p.get('end')), default='')
    print(json.dumps(tieout(books, args.document, data['target']['issuer_name'], end)))
