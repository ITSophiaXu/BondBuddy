"""Deterministic financial-table update proposals for prospectus authoring.

The tool reads the locked baseline (after replaying the current operation log),
the locked financial materials (XLSX statements, DOCX statements/notes and PDF
pages that carry a text layer) and proposes cell edits for prospectus tables
whose rows are financial line items and whose header columns are reporting
periods. Its purpose is to remove the slowest part of model authoring: reading
dozens of tables and writing hundreds of cell edits one by one.

Output is data, never an approval:
- every proposal keeps the exact current cell text as ``before`` and records the
  source cell it came from;
- a table is only proposed when the row mapping is confirmed by unchanged
  historical columns (the old prospectus values must agree with the material);
- rows taken from notes (not from primary statements) need their own
  confirmation; ambiguous or unconfirmed rows are listed as pending.

The author still reviews the summary, applies the proposals with the normal
``fixed_edit apply`` (or ``direct_batch apply``) interface and handles pending
tables, narrative text and everything else in task.md.
"""
from __future__ import annotations

import argparse
import calendar
import json
import re
import sys
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from datetime import date, timedelta
from pathlib import Path

from .template_manifest import capability_limits
from .word_patch import paragraph_text, paragraphs, q

VERSION = 'financial-map-v1'
CONTROLLED_BATCH = 12  # matches fixed_edit RECOVERY_BATCH_OPERATIONS
SUMMARY_TABLES = 40

# --------------------------------------------------------------------------- periods

CN_DIGITS = {'一': 1, '二': 2, '三': 3, '四': 4, '五': 5, '六': 6, '七': 7, '八': 8, '九': 9, '十': 10,
             '十一': 11, '十二': 12}


@dataclass(frozen=True, order=True)
class Period:
    """kind=point: balance at ``end``; kind=flow: Jan 1 – ``end`` accumulated amount."""
    end: date
    kind: str

    def label(self) -> str:
        y, m = self.end.year, self.end.month
        if self.kind == 'point':
            return f'{y}年末' if m == 12 else f'{y}年{m}月末'
        return f'{y}年度' if m == 12 else f'{y}年1-{m}月'


def month_end(y: int, m: int) -> date:
    return date(y, m, calendar.monthrange(y, m)[1])


_NUM = r'(\d{1,2}|[一二三四五六七八九十]{1,3})'
_PATTERNS = [
    (re.compile(r'(20\d{2})\s*年\s*1\s*[-–—~～至]\s*' + _NUM + r'\s*月'), 'flow_ytd'),
    (re.compile(r'(20\d{2})\s*年\s*(\d{1,2})\s*月\s*(\d{1,2})\s*日'), 'point_date'),
    (re.compile(r'(20\d{2})\s*年\s*' + _NUM + r'\s*月\s*末'), 'point_month'),
    (re.compile(r'(20\d{2})\s*年\s*(?:年末|末|底)'), 'point_year'),
    (re.compile(r'(20\d{2})\s*年\s*度'), 'flow_year'),
    (re.compile(r'(20\d{2})\s*年(?![\d一二三四五六七八九十])'), 'flow_year_bare'),
]


def _num(token: str) -> int:
    return int(token) if token.isdigit() else CN_DIGITS[token]


def parse_period(text: str, allow_bare_year: bool = True) -> Period | None:
    t = re.sub(r'\s+', '', text or '')
    if not t or len(t) > 24:
        return None
    for rx, kind in _PATTERNS:
        m = rx.search(t)
        if not m:
            continue
        y = int(m.group(1))
        try:
            if kind == 'flow_ytd':
                return Period(month_end(y, _num(m.group(2))), 'flow')
            if kind == 'point_date':
                mo, d = int(m.group(2)), int(m.group(3))
                if 1 <= mo <= 12 and d == calendar.monthrange(y, mo)[1]:
                    return Period(date(y, mo, d), 'point')
                return None
            if kind == 'point_month':
                return Period(month_end(y, _num(m.group(2))), 'point')
        except (KeyError, ValueError):
            return None
        if kind == 'point_year':
            return Period(date(y, 12, 31), 'point')
        if kind == 'flow_year':
            return Period(date(y, 12, 31), 'flow')
        if kind == 'flow_year_bare' and allow_bare_year and re.fullmatch(r'20\d{2}年', t):
            return Period(date(y, 12, 31), 'flow')
    return None


def find_period_mentions(text: str) -> list[tuple[int, int, Period, str]]:
    found, taken = [], [False] * (len(text) + 1)
    for rx, _kind in _PATTERNS[:5]:
        for m in rx.finditer(text):
            if any(taken[m.start():m.end()]):
                continue
            p = parse_period(m.group(0))
            if p is None:
                continue
            found.append((m.start(), m.end(), p, m.group(0)))
            for i in range(m.start(), m.end()):
                taken[i] = True
    return sorted(found)


@dataclass
class PeriodPlan:
    mode: str
    old_points: list[date]
    new_points: list[date]
    mapping: dict[date, date] = field(default_factory=dict)
    notes: list[str] = field(default_factory=list)
    column_change: bool = False

    def new_for(self, old: Period) -> Period:
        return Period(self.mapping.get(old.end, old.end), old.kind)

    def to_json(self) -> dict:
        return {'mode': self.mode, 'column_change': self.column_change, 'old': [d.isoformat() for d in self.old_points],
                'new': [d.isoformat() for d in self.new_points],
                'mapping': {k.isoformat(): v.isoformat() for k, v in self.mapping.items()}, 'notes': self.notes}


def report_points(latest: date, years: int) -> list[date]:
    start = latest.year - 1
    return [latest] + [date(start - i, 12, 31) for i in range(years)]


def plan_periods(old_points: list[date], new_points: list[date]) -> PeriodPlan:
    olds, news = sorted(set(old_points), reverse=True), sorted(set(new_points), reverse=True)
    if not olds:
        raise ValueError('FINANCIAL_MAP_OLD_PERIODS_UNKNOWN')
    if news[0] <= olds[0]:
        raise ValueError('FINANCIAL_MAP_PERIOD_NOT_NEWER')
    plan = PeriodPlan('', olds, news)
    old_years = [d for d in olds[1:] if d.month == 12]
    new_years = [d for d in news[1:] if d.month == 12]
    if old_years == new_years and olds[0].month != 12 and news[0].month != 12:
        plan.mode = 'replace_latest'
        plan.mapping[olds[0]] = news[0]
    else:
        plan.mode = 'roll' if set(olds) & set(news) else 'replace_all'
        for o, n in zip(olds, news):
            if o != n:
                plan.mapping[o] = n
    if len(olds) != len(news):
        plan.column_change = True
        plan.notes.append(f'报告期数量由 {len(olds)} 期变为 {len(news)} 期：需要增删期间列，本工具不生成表格修改，'
                          '请用 insert_column 等结构操作处理')
    return plan


def relabel(raw: str, p: Period) -> str:
    y, m, d = p.end.year, p.end.month, p.end.day
    if re.search(r'月\s*\d{1,2}\s*日', raw):
        return f'{y}年{m}月{d}日'
    if re.search(r'1\s*[-–—~～至]', raw):
        dash = re.search(r'[-–—~～至]', raw).group(0)
        return f'{y}年1{dash}{m}月' if m != 12 else f'{y}年度'
    if '月末' in raw or '月 末' in raw:
        return f'{y}年{m}月末' if m != 12 else f'{y}年末'
    if '年末' in raw or '年底' in raw:
        return f'{y}年末' if m == 12 else f'{y}年{m}月末'
    if '年度' in raw:
        return f'{y}年度' if m == 12 else f'{y}年1-{m}月'
    if re.fullmatch(r'\s*20\d{2}\s*年\s*', raw):
        return f'{y}年' if m == 12 else f'{y}年1-{m}月'
    return raw


def replace_periods(text: str, plan: PeriodPlan) -> str:
    out, pos = [], 0
    mentions = find_period_mentions(text)
    if not mentions:
        p = parse_period(text)
        if p is not None and p.end in plan.mapping:
            return relabel(text, plan.new_for(p))
    for start, end, p, raw in mentions:
        if p.end not in plan.mapping:
            continue
        out.append(text[pos:start])
        out.append(relabel(raw, plan.new_for(p)))
        pos = end
    out.append(text[pos:])
    result = ''.join(out)
    for old, new in plan.mapping.items():
        if old.month != new.month:
            result = re.sub(rf'(/|／)\s*{old.month}\s*月末', rf'\g<1>{new.month}月末', result)
    return result

# --------------------------------------------------------------------------- line items

_PREFIX = re.compile(
    r'^(?:[一二三四五六七八九十]+[、.．]|[（(][一二三四五六七八九十0-9]+[)）]|\d+[、.．)）]|'
    r'其中[:：]|加[:：]|减[:：]|△|▲|\*|★)+')
_SUFFIX = re.compile(r'[（(][^()（）]*(?:填列|损失以|亏损以|净亏损|号填|以“|以")[^()（）]*[)）]$')
_SPACES = re.compile(r'[\s\u3000\xa0]+')
GENERIC = {'合计', '小计', '总计', '其他', '项目', '其中', '期末余额', '期初余额', ''}
ALIASES = {
    '现金': '库存现金', '资产合计': '资产总计',
    '负债和所有者权益总计': '负债和所有者权益合计', '负债及所有者权益合计': '负债和所有者权益合计',
    '负债和股东权益合计': '负债和所有者权益合计', '负债和所有者权益（或股东权益）总计': '负债和所有者权益合计',
    '负债和所有者权益（或股东权益）合计': '负债和所有者权益合计',
    '所有者权益（或股东权益）合计': '所有者权益合计', '股东权益合计': '所有者权益合计',
    '归属于母公司所有者权益（或股东权益）合计': '归属于母公司所有者权益合计',
    '归属于母公司所有者权益': '归属于母公司所有者权益合计', '归属于母公司股东权益合计': '归属于母公司所有者权益合计',
    '实收资本（或股本）': '实收资本', '股本': '实收资本', '其他应收款合计': '其他应收款', '长期应付款合计': '长期应付款',
    '经营活动现金流量净额': '经营活动产生的现金流量净额', '投资活动现金流量净额': '投资活动产生的现金流量净额',
    '筹资活动现金流量净额': '筹资活动产生的现金流量净额',
}


def normalize(label: str) -> str:
    s = _SPACES.sub('', label or '').rstrip(':：')
    prev = None
    while prev != s:
        prev = s
        s = _PREFIX.sub('', s)
        s = _SUFFIX.sub('', s)
    s = s.replace('(', '（').replace(')', '）')
    return ALIASES.get(s, s)


_LOOSE = re.compile(r'[的所]|以(?=及)|产生(?=的?现金流[入出]小计)')


def loose(key: str) -> str:
    return _LOOSE.sub('', key)

# --------------------------------------------------------------------------- numbers

NUM_RX = re.compile(r'^[-－—–]?\(?[\d,，]+(\.\d+)?\)?%?$')
BLANK = {'-', '—', '－', '–', '--', '/', '', '0', '0.00', '——'}


def parse_number(text) -> float | None:
    if isinstance(text, (int, float)) and not isinstance(text, bool):
        return float(text)
    s = re.sub(r'\s+', '', str(text or '')).replace('，', ',').replace('－', '-').replace('—', '-').replace('–', '-')
    if not s or not NUM_RX.match(s):
        return None
    neg = s.startswith('-') or (s.startswith('(') and s.endswith(')'))
    s = s.strip('-()%').replace(',', '')
    try:
        v = float(s)
    except ValueError:
        return None
    return -v if neg else v


def fmt_like(value: float, sample: str) -> str:
    s = (sample or '').strip()
    m = re.search(r'\.(\d+)', s)
    decimals = len(m.group(1)) if m else 2
    comma = ',' in s or '，' in s or abs(parse_number(s) or 0) < 1000
    text = f'{abs(value):,.{decimals}f}' if comma else f'{abs(value):.{decimals}f}'
    if value < 0 and round(abs(value), decimals) != 0:
        text = ('(' + text + ')') if s.startswith('(') else '-' + text
    return text


def zero_like(sample: str) -> str:
    s = (sample or '').strip()
    return s if s in BLANK else '-'

# --------------------------------------------------------------------------- sources

STATEMENTS = [
    ('balance', re.compile(r'资产负债表')),
    ('income', re.compile(r'利润表|损益表')),
    ('cashflow', re.compile(r'现金流量表')),
    ('equity', re.compile(r'所有者权益变动表|股东权益变动表')),
]
UNITS = [(re.compile(r'(?:单位|金额单位)[：:]?\s*(?:人民币)?\s*亿元'), 1e8),
         (re.compile(r'(?:单位|金额单位)[：:]?\s*(?:人民币)?\s*万元'), 1e4),
         (re.compile(r'(?:单位|金额单位)[：:]?\s*(?:人民币)?\s*元'), 1.0)]
LABEL_HEADERS = {'项目', '项目名称', '资产', '负债和所有者权益', '负债和股东权益', '科目', '报表项目'}
OPENING = {'年初余额', '年初数', '期初余额', '期初数', '年初金额', '期初金额'}


IDENTITIES = [
    ('所有者权益合计', [(1, '资产总计'), (-1, '负债合计')]),
    ('负债和所有者权益合计', [(1, '资产总计')]),
    ('归属于母公司所有者权益合计', [(1, '所有者权益合计'), (-1, '少数股东权益')]),
]


@dataclass
class Record:
    scope: str
    statement: str
    label: str
    key: str
    period: Period
    value: float  # in yuan
    source: str


@dataclass
class Dataset:
    report_date: date | None = None
    records: list[Record] = field(default_factory=list)
    ignored: list[str] = field(default_factory=list)
    index: dict = field(default_factory=dict)
    conflicts: set = field(default_factory=set)
    ambiguous: set = field(default_factory=set)
    loose_keys: dict = field(default_factory=dict)
    findings: list = field(default_factory=list)

    def build(self):
        self.index, self.conflicts, self.loose_keys = {}, set(), {}
        for r in self.records:
            k = (r.scope, r.key, r.period)
            have = self.index.get(k)
            if have is None:
                self.index[k] = r
            elif have.statement == r.statement and abs(have.value - r.value) > 1.0:
                # The same statement reports two different values: never choose.
                self.conflicts.add(k)
            elif have.statement == 'note' and r.statement != 'note':
                self.index[k] = r
            self.loose_keys.setdefault((r.scope, loose(r.key)), set()).add(r.key)
        return self

    def resolve(self, scope: str, key: str) -> str | None:
        if any(k[0] == scope and k[1] == key for k in self.index):
            return key
        found = self.loose_keys.get((scope, loose(key)), set())
        return next(iter(found)) if len(found) == 1 else None

    def known(self, scope: str, key: str) -> bool:
        return (scope, key) not in self.ambiguous and any(k[0] == scope and k[1] == key for k in self.index)

    def derive(self) -> list[dict]:
        """Fill totals missing from a statement (e.g. a #REF! cell) by accounting identity."""
        findings = []
        periods = {(r.scope, r.period) for r in self.records if r.statement == 'balance'}
        for scope, period in sorted(periods, key=lambda x: (x[0], x[1].end)):
            for target, terms in IDENTITIES:
                parts = [self.index.get((scope, k, period)) for _, k in terms]
                if any(p is None or p.statement != 'balance' for p in parts):
                    continue
                value = sum(c * p.value for (c, _), p in zip(terms, parts))
                have = self.index.get((scope, target, period))
                if have is None:
                    self.records.append(Record(scope, 'balance', target, target, period, value,
                                               '按恒等式推算：' + ' '.join(('+' if c > 0 else '-') + k for c, k in terms)))
                    findings.append({'kind': 'derived', 'scope': scope, 'item': target, 'period': period.label()})
                elif have.statement == 'balance' and abs(have.value - value) > 1.0:
                    findings.append({'kind': 'mismatch', 'scope': scope, 'item': target, 'period': period.label(),
                                     'source': have.source})
        self.build()
        return findings

    def get(self, scope: str, key: str, end: date):
        if (scope, key) in self.ambiguous:
            return None
        found = []
        for kind in ('point', 'flow'):
            k = (scope, key, Period(end, kind))
            if k in self.conflicts:
                return None
            if k in self.index:
                found.append(self.index[k])
        # Primary statements outrank notes regardless of point/flow labelling.
        return next((r for r in found if r.statement != 'note'), found[0] if found else None)


def _cell(v) -> str:
    return '' if v is None else str(v).strip()


def _header_period(text: str, rd: date, statement: str, has_opening: bool) -> Period | None:
    t = re.sub(r'\s+', '', text)
    if not t:
        return None
    y, m = rd.year, rd.month
    if t in ('期末余额', '期末数', '期末金额', '本期末', '期末账面余额', '期末账面价值'):
        return Period(rd, 'point')
    if t in OPENING:
        return Period(date(y - 1, 12, 31), 'point')
    if t in ('上年年末余额', '上年末余额', '上年年末数'):
        # With an explicit opening column, "上年年末余额" is the prior year-end again.
        return Period(date(y - (2 if has_opening else 1), 12, 31), 'point')
    if t in ('本期金额', '本期数', '本期发生额', '本年金额', '本年累计', '本年累计数', '本年数', '本期累计'):
        return Period(rd, 'flow')
    if t in ('上期金额', '上期数', '上期发生额', '上年金额', '上年同期', '上年同期数', '上年数', '上期累计'):
        return Period(month_end(y - 1, m), 'flow')
    p = parse_period(t)
    if p is None:
        return None
    return Period(p.end, 'point' if statement == 'balance' else 'flow') if statement != 'note' else p


def _report_date(values) -> date | None:
    best = None
    for v in values:
        d = None
        if hasattr(v, 'year') and hasattr(v, 'month') and hasattr(v, 'day'):
            d = date(v.year, v.month, v.day)
        elif isinstance(v, (int, float)) and 36000 < v < 60000 and float(v).is_integer():
            d = date(1899, 12, 30) + timedelta(days=int(v))
        else:
            for _s, _e, p, _raw in find_period_mentions(_cell(v)):
                d = p.end if d is None or p.end > d else d
        if d and (best is None or d > best):
            best = d
    return best


def records_from_grid(ds: Dataset, rows: list[list], head_text: str, name: str, statement_hint: str | None = None,
                      report_date: date | None = None):
    """Shared reader for one statement/notes grid. Rows hold raw cell values."""
    statement = statement_hint or next((k for k, rx in STATEMENTS if rx.search(head_text[:300])), None)
    if statement is None or statement == 'equity':
        return False
    scope = 'parent' if '母公司' in head_text[:300] else 'consolidated'
    rd = report_date or _report_date([head_text] + [c for r in rows[:6] for c in r])
    if rd is None:
        ds.ignored.append(f'{name}：找不到报表日期，未使用')
        return False
    unit = next((mult for rx, mult in UNITS if rx.search(head_text)), None)
    if unit is None:
        unit = next((mult for rx, mult in UNITS if any(rx.search(_cell(c)) for r in rows[:4] for c in r)), 1.0)
    hdr_i = next((i for i, r in enumerate(rows[:6]) if any(re.sub(r'\s+', '', _cell(v)) in LABEL_HEADERS for v in r)), None)
    if hdr_i is None:
        return False
    hdr = [_cell(v) for v in rows[hdr_i]]
    label_cols = [j for j, h in enumerate(hdr) if re.sub(r'\s+', '', h) in LABEL_HEADERS]
    if statement == 'note':
        width = len(hdr)
        body = [r for r in rows[hdr_i + 1:] if any(_cell(c) for c in r)]
        if not body or any(len(r) != width for r in body) or any(
                all(parse_number(c) is None for c in r[1:] if _cell(c)) and sum(1 for c in r[1:] if _cell(c)) > 1 for r in body[:1]):
            return False  # multi-level note headers are not mapped column by column
    used = False
    seen = Counter()
    for si, lc in enumerate(label_cols):
        for i in range(hdr_i + 1, len(rows)):
            r = rows[i]
            label = _cell(r[lc] if lc < len(r) else None)
            if label and len(label) <= 60:
                seen[normalize(label)] += 1
    for si, lc in enumerate(label_cols):
        end = label_cols[si + 1] if si + 1 < len(label_cols) else len(hdr)
        has_opening = any(re.sub(r'\s+', '', h) in OPENING for h in hdr[lc + 1:end])
        cols = []
        for j in range(lc + 1, end):
            p = _header_period(hdr[j], rd, statement, has_opening)
            if p is not None and p not in [c[1] for c in cols]:
                cols.append((j, p))
        for i in range(hdr_i + 1, len(rows)):
            r = rows[i]
            label = _cell(r[lc] if lc < len(r) else None)
            if not label or len(label) > 60:
                continue
            key = normalize(label)
            if key in GENERIC or parse_number(key) is not None:
                continue
            if seen[key] > 1:
                ds.ambiguous.add((scope, key))
                continue
            for j, p in cols:
                v = parse_number(r[j] if j < len(r) else None)
                if v is None:
                    continue
                ds.records.append(Record(scope, statement, label, key, p, v * unit, f'{name}!R{i + 1}C{j + 1}'))
                used = True
    if used and statement != 'note' and (ds.report_date is None or rd > ds.report_date):
        ds.report_date = rd
    return used


def read_xlsx(path: Path, display: str, ds: Dataset):
    from openpyxl import load_workbook
    wb = load_workbook(path, data_only=True, read_only=True)
    try:
        for ws in wb.worksheets:
            rows = [list(r) for r in ws.iter_rows(values_only=True)]
            head = ws.title + ' ' + ' '.join(_cell(v) for r in rows[:6] for v in r if v is not None)
            hint = None
            if re.fullmatch(r'(合并)?(资产表|负债表)', ws.title.strip()):
                hint = 'balance'
            if re.fullmatch(r'(资产表|负债表|利润表|现金流量表)', ws.title.strip()):
                head = '母公司' + head
            if not records_from_grid(ds, rows, head, f'{display}!{ws.title}', hint):
                ds.ignored.append(f'{display}!{ws.title}：不是可识别的资产负债表、利润表或现金流量表，未使用')
    finally:
        wb.close()


def _docx_grid(tbl):
    rows = []
    for tr in tbl.findall(q('tr')):
        row = []
        for tc in tr.findall(q('tc')):
            if tc.find('.//' + q('tbl')) is not None:
                row.append('')
                continue
            row.append('\n'.join(t for t in (paragraph_text(p) for p in tc.findall(q('p'))) if t.strip()))
        rows.append(row)
    return rows


def read_docx(path: Path, display: str, ds: Dataset):
    from zipfile import ZipFile
    from .word_patch import xml
    with ZipFile(path) as package:
        if sum(m.file_size for m in package.infolist()) > 250_000_000:
            ds.ignored.append(f'{display}：文件过大，未读取')
            return
        root = xml(package.read('word/document.xml'))
    body = root.find(q('body'))
    if body is None:
        return
    recent, head_dates, count = [], [], 0
    for child in body:
        if child.tag == q('p'):
            text = paragraph_text(child).strip()
            if text:
                recent = (recent + [text])[-5:]
                if len(head_dates) < 40:
                    head_dates.append(text)
        elif child.tag == q('tbl'):
            count += 1
            context = ' '.join(recent)
            rows = _docx_grid(child)
            statement = next((k for k, rx in STATEMENTS if rx.search(context)), None)
            doc_date = _report_date(head_dates[:40])
            if statement and statement != 'equity':
                records_from_grid(ds, rows, context, f'{display}!表{count}', statement)
            else:
                records_from_grid(ds, rows, context, f'{display}!表{count}', 'note', doc_date)
            recent = []


PDF_NUMBER = re.compile(r'^[-−（(]?\d{1,3}(?:,\d{3})*(?:\.\d+)?[)）]?$|^[-−]?\d+\.\d{2}$')
NOTE_REF = re.compile(r'^(?:[一二三四五六七八九十]+、\d+|[（(]?[一二三四五六七八九十]+[)）]|\d+(?:\.\d+)?|附注.*)$')


def _lines(words, tolerance=3.0):
    lines = []
    for w in sorted(words, key=lambda w: (round(w['top']), w['x0'])):
        if lines and abs(lines[-1][0] - w['top']) <= tolerance:
            lines[-1][1].append(w)
        else:
            lines.append([w['top'], [w]])
    return [sorted(ws, key=lambda w: w['x0']) for _top, ws in lines]


def _is_amount(text):
    t = text.replace('，', ',').replace('−', '-')
    return bool(PDF_NUMBER.match(t)) and ('.' in t or ',' in t)


def statement_page_records(ds: Dataset, words, head: str, name: str, statement: str):
    """Text-layer statement page: assign each amount to a column by its x position.

    Handles both one-entity pages and "合并及公司" pages whose columns are grouped
    under period headers with 合并/公司 sub-headers. Empty cells are simply absent,
    so positions (not word order) decide the column."""
    rd = _report_date([head])
    if rd is None:
        ds.ignored.append(f'{name}：找不到报表日期，未使用')
        return False
    unit = next((mult for rx, mult in UNITS if rx.search(head)), 1.0)
    lines = _lines(words)
    data_start = next((i for i, ws in enumerate(lines)
                       if any(_is_amount(w['text']) for w in ws) and not _is_amount(ws[0]['text'])), None)
    if data_start is None:
        return False
    header_words = [w for ws in lines[:data_start] for w in ws]
    has_opening = any(re.sub(r'\s+', '', w['text']) in OPENING for w in header_words)
    periods = []
    for w in header_words:
        p = _header_period(w['text'], rd, statement, has_opening)
        if p is not None and len(w['text']) <= 12:
            periods.append(((w['x0'] + w['x1']) / 2, p))
    subs = [((w['x0'] + w['x1']) / 2, 'parent' if w['text'] in ('公司', '母公司') else 'consolidated')
            for w in header_words if w['text'] in ('合并', '公司', '母公司')]
    if not periods:
        return False
    page_scope = 'parent' if re.search(r'母公司|^\s*公司', head[:80]) and '合并' not in head[:80] else 'consolidated'
    amounts = [w for ws in lines[data_start:] for w in ws if _is_amount(w['text'])]
    if not amounts:
        return False
    # Right-aligned amounts: cluster right edges.
    edges = sorted(w['x1'] for w in amounts)
    clusters = [[edges[0]]]
    for x in edges[1:]:
        if x - clusters[-1][-1] > 18:
            clusters.append([x])
        else:
            clusters[-1].append(x)
    centers = [sum(c) / len(c) for c in clusters]
    width = max(1.0, (max(edges) - min(edges)) / max(1, len(centers)))
    columns = []
    for x1 in centers:
        x = x1 - width / 3
        period = min(periods, key=lambda item: abs(item[0] - x))[1]
        scope = min(subs, key=lambda item: abs(item[0] - x))[1] if subs else page_scope
        columns.append((x1, scope, period))
    if len({(c[1], c[2]) for c in columns}) != len(columns):
        ds.ignored.append(f'{name}：金额列与表头无法一一对应，未使用')
        return False
    used = False
    labels = Counter()
    parsed = []
    for ws in lines[data_start:]:
        label_words = []
        for w in ws:
            if _is_amount(w['text']):
                break
            label_words.append(w['text'])
        while label_words and NOTE_REF.match(label_words[-1]):
            label_words.pop()
        label = ''.join(label_words)
        values = [w for w in ws if _is_amount(w['text'])]
        if not label or not values or len(label) > 60:
            continue
        key = normalize(label)
        labels[key] += 1
        parsed.append((label, key, values))
    for label, key, values in parsed:
        if key in GENERIC or labels[key] > 1:
            if labels[key] > 1:
                for column in columns:
                    ds.ambiguous.add((column[1], key))
            continue
        for w in values:
            x1, scope, period = min(columns, key=lambda c: abs(c[0] - w['x1']))
            if abs(x1 - w['x1']) > 18:
                continue
            value = parse_number(w['text'].replace('（', '(').replace('）', ')').replace('−', '-'))
            if value is None:
                continue
            ds.records.append(Record(scope, statement, label, key, period, value * unit, f'{name}'))
            used = True
    if used and (ds.report_date is None or rd > ds.report_date):
        ds.report_date = rd
    return used


def read_pdf(path: Path, display: str, ds: Dataset):
    import pdfplumber
    scanned = 0
    with pdfplumber.open(str(path)) as pdf:
        for page_no, page in enumerate(pdf.pages, 1):
            text = page.extract_text() or ''
            if len(re.sub(r'\s+', '', text)) < 30:
                scanned += 1
                continue
            head = text[:300]
            statement = next((k for k, rx in STATEMENTS if rx.search(head[:120])), None)
            if statement is None or statement == 'equity':
                continue  # notes and equity statements in PDFs are left to the author
            statement_page_records(ds, page.extract_words(), head, f'{display}!第{page_no}页', statement)
    if scanned:
        ds.ignored.append(f'{display}：{scanned} 页没有文字层（扫描页），本工具未读取，须按原件或 OCR 核对')


def load_sources(root: Path, data: dict) -> Dataset:
    ds = Dataset()
    ordered = []
    for material in data.get('materials', []):
        if material.get('editing_baseline') or material.get('source_information'):
            continue  # prospectuses are not financial sources
        path = (root / material['path']).resolve()
        if not path.is_relative_to(root) or not path.is_file():
            continue
        display = material.get('filename') or material['path']
        suffix = path.suffix.lower()
        ordered.append(({'.xlsx': 0, '.xlsm': 0, '.pdf': 1, '.docx': 2}.get(suffix, 9), path, display, suffix))
    for _rank, path, display, suffix in sorted(ordered, key=lambda x: x[0]):
        try:
            if suffix in ('.xlsx', '.xlsm'):
                read_xlsx(path, display, ds)
            elif suffix == '.pdf':
                read_pdf(path, display, ds)
            elif suffix == '.docx':
                read_docx(path, display, ds)
        except Exception as exc:  # a damaged material is reported, never guessed
            ds.ignored.append(f'{display}：读取失败（{type(exc).__name__}），须人工核对原件')
    ds.build()
    ds.findings = ds.derive()
    return ds

# --------------------------------------------------------------------------- prospectus tables


@dataclass
class Cell:
    row: int
    col: int
    span: int
    tc: object
    node_id: str | None
    location: str
    texts: list[str]
    editable: bool

    @property
    def text(self) -> str:
        return '\n'.join(t for t in self.texts if t.strip()).strip()


@dataclass
class Table:
    node_id: str | None
    body_index: int
    rows: list[list[Cell]]
    caption: str
    unit_text: str
    context: list[str]

    def cell_at(self, row: int, col: int):
        for c in self.rows[row - 1]:
            if c.col == col:
                return c
        return None


_CAPTION = re.compile(r'^表\s*[0-9一二三四五六七八九十]+[-－—.．]\s*\d+')


def prospectus_tables(root, ids: dict) -> list[Table]:
    body = root.find(q('body'))
    tables, recent = [], []
    for body_index, child in enumerate(body):
        if child.tag == q('p'):
            text = paragraph_text(child).strip()
            if text:
                recent = (recent + [text])[-4:]
        elif child.tag == q('tbl'):
            rows = []
            for r_no, tr in enumerate(child.findall(q('tr')), 1):
                before = tr.find(q('trPr') + '/' + q('gridBefore'))
                col = int(before.get(q('val'))) + 1 if before is not None else 1
                cells = []
                for c_index, tc in enumerate(tr.findall(q('tc'))):
                    span_el = tc.find(q('tcPr') + '/' + q('gridSpan'))
                    span = int(span_el.get(q('val'))) if span_el is not None else 1
                    merge = tc.find(q('tcPr') + '/' + q('vMerge'))
                    if merge is None or merge.get(q('val')) == 'restart':
                        ps = paragraphs(tc)
                        editable = tc.find('.//' + q('tbl')) is None and bool(ps) and not any(
                            {'existing_revisions', 'fields_or_embedded_objects'} & set(capability_limits(p)) for p in ps)
                        cells.append(Cell(r_no, col, span, tc, ids.get(id(tc)), f'docx/t/{body_index}/{r_no - 1}/{c_index}',
                                          [paragraph_text(p) for p in ps], editable))
                    col += span
                rows.append(cells)
            caption = next((s for s in reversed(recent) if _CAPTION.match(s)), '')
            unit = next((s for s in reversed(recent) if re.search(r'单位[:：]', s) and len(s) < 40), '')
            tables.append(Table(ids.get(id(child)), body_index, rows, caption, unit, list(recent[-3:])))
            recent = []
    return tables


RATIO_HDR = re.compile(r'^(占比|比例|比重|占比（%）|占比\(%\)|%|占比%)$')
VALUE_SUB = re.compile(r'^(金额|余额|账面余额|账面价值|期末余额|数值|万元|元|亿元|金额（万元）|金额（元）|金额（亿元）)$')
DENOM_CANDIDATES = ['资产总计', '负债合计', '流动资产合计', '非流动资产合计', '流动负债合计', '非流动负债合计',
                    '所有者权益合计', '营业总收入', '营业收入', '营业成本', '负债和所有者权益合计']


@dataclass
class Column:
    col: int
    period: Period
    span: int
    header_cells: list
    ratio_cols: list = field(default_factory=list)


def find_columns(t: Table):
    for hr in range(1, min(3, len(t.rows)) + 1):
        cols, last = [], None
        for c in t.rows[hr - 1]:
            p = parse_period(c.text)
            if p is not None:
                last = Column(c.col, p, c.span, [c])
                cols.append(last)
            elif last is not None and RATIO_HDR.match(re.sub(r'\s+', '', c.text)):
                last.ratio_cols.append(c.col)
        if len(cols) >= 2:
            if hr < len(t.rows) and any(c.span > 1 for c in cols):
                sub = {c.col: re.sub(r'\s+', '', c.text) for c in t.rows[hr]}
                for c in cols:
                    inside = [(k, v) for k, v in sub.items() if c.col <= k < c.col + c.span]
                    values = [k for k, v in inside if VALUE_SUB.match(v)]
                    if values:
                        c.col = values[0]
                    c.ratio_cols = [k for k, v in inside if RATIO_HDR.match(v)]
                return hr + 1, cols
            return hr, cols
    return None


def table_unit(t: Table) -> float:
    text = t.unit_text + ' ' + t.caption + ' ' + ' '.join(t.context) + ' ' + ' '.join(c.text for c in (t.rows[0] if t.rows else []))
    for word, mult in (('亿元', 1e8), ('万元', 1e4)):
        if word in text:
            return mult
    if re.search(r'单位[:：]\s*(?:人民币)?\s*元', text):
        return 1.0
    return 1e4


def table_scope(t: Table) -> str:
    return 'parent' if '母公司' in (t.caption + ' '.join(t.context)) else 'consolidated'


@dataclass
class Edit:
    cell: Cell
    paragraph: int
    after: str
    reason: str


@dataclass
class TableResult:
    node_id: str | None
    title: str
    status: str
    reason: str = ''
    edits: list = field(default_factory=list)
    pending: list = field(default_factory=list)
    checked: int = 0
    check_failed: list = field(default_factory=list)


def _set(edits: list, cell: Cell, after_text: str, reason: str, pending: list):
    if not cell.editable:
        pending.append(f'{reason}：单元格含旧修订、域或嵌套表，须手工处理')
        return
    index = next((i for i, t in enumerate(cell.texts) if t.strip()), 0 if cell.texts else None)
    if index is None or cell.texts[index].strip() == after_text:
        return
    edits.append(Edit(cell, index, after_text, reason))


def update_table(t: Table, ds: Dataset, plan: PeriodPlan) -> TableResult:
    title = t.caption or (t.context[-1] if t.context else '')
    res = TableResult(t.node_id, title[:60], 'skipped')
    found = find_columns(t)
    if not found:
        res.reason = 'no_period_columns'
        return res
    hr, cols = found
    changed = [c for c in cols if plan.new_for(c.period).end != c.period.end]
    if not changed:
        res.reason = 'periods_unchanged'
        return res
    if plan.column_change:
        res.status = 'needs_column_change'
        res.reason = 'period_count_changed'
        return res
    scope, unit = table_scope(t), table_unit(t)
    # Real prospectuses can contain structural rows without any physical cells.
    # They have no label or value to update; keep the remaining row indices intact.
    data_rows = [row for row in t.rows[hr:] if row]
    labels, exact = [], set()
    for row in data_rows:
        first = row[0] if row else None
        key = normalize(first.text) if first else ''
        resolved = (ds.resolve(scope, key) or key) if key and key not in GENERIC else ''
        if resolved and resolved == key:
            exact.add(key)
        labels.append(resolved)
    named = [x for x in labels if x]
    matched = [x for x in named if ds.known(scope, x)]
    if not named or len(matched) < max(2, int(0.6 * len(named))):
        res.status = 'needs_mapping'
        res.reason = f'rows_matched {len(matched)}/{len(named)}'
        return res
    confirmed_rows = set()
    for col in cols:
        if col in changed:
            continue
        for row, key in zip(data_rows, labels):
            if not key:
                continue
            cell = t.cell_at(row[0].row, col.col)
            old = parse_number(cell.text) if cell else None
            record = ds.get(scope, key, col.period.end)
            if record is None or old is None:
                continue
            if abs(record.value / unit - old) <= 0.0101 + abs(old) * 1e-9:
                res.checked += 1
                confirmed_rows.add(key)
            else:
                res.check_failed.append(f'{key} {col.period.label()}：原稿 {cell.text}，材料 {record.value / unit:,.2f}（{record.source}）')
    total = res.checked + len(res.check_failed)
    unconfirmed = total == 0
    if unconfirmed and plan.mode == 'replace_all':
        res.status = 'needs_review'
        res.reason = 'no_historical_confirmation'
        return res
    if res.check_failed and len(res.check_failed) > max(1, 0.05 * total):
        res.status = 'verify_failed'
        res.reason = f'historical_mismatch {len(res.check_failed)}/{total}'
        return res

    def old_value(row, period_end):
        for c in cols:
            if c.period.end == period_end:
                cell = t.cell_at(row[0].row, c.col)
                return parse_number(cell.text) if cell else None
        return None

    def infer_denominator(col, rcol):
        olds = []
        for row, key in zip(data_rows, labels):
            v, r = t.cell_at(row[0].row, col.col), t.cell_at(row[0].row, rcol)
            if v and r and parse_number(v.text) is not None and parse_number(r.text) is not None:
                olds.append((key, parse_number(v.text), parse_number(r.text)))
        best, best_hits = None, 0
        for kind, name, dv in [('row', k, v) for k, v, _ in olds if v] + [('item', k, None) for k in DENOM_CANDIDATES]:
            if kind == 'item':
                record = ds.get(scope, name, col.period.end)
                if record is None:
                    continue
                dv = record.value / unit
            hits = sum(1 for _, v, pct in olds if dv and abs(v / dv * 100 - pct) <= 0.011)
            if hits > best_hits:
                best, best_hits = (kind, name), hits
        return best if best and best_hits >= max(2, int(0.6 * len(olds))) else None

    for col in changed:
        newp = plan.new_for(col.period)
        for hc in col.header_cells:
            for index, text in enumerate(hc.texts):
                new_text = replace_periods(text, plan)
                if new_text != text and hc.editable:
                    res.edits.append(Edit(hc, index, new_text, '表头报告期'))
        new_values = {}
        for row, key in zip(data_rows, labels):
            cell = t.cell_at(row[0].row, col.col)
            if cell is None or not key:
                continue
            record = ds.get(scope, key, newp.end)
            if unconfirmed and record is not None and key not in exact:
                res.pending.append(f'{key}（{newp.label()}）：行名仅近似对应且本表没有历史期间可复核，须核对后填写')
                continue
            if record is not None and record.statement == 'note' and key not in confirmed_rows:
                res.pending.append(f'{key}（{newp.label()}）：仅附注有数且该行未经历史期间复核，须核对后填写')
                continue
            if record is None:
                prior = old_value(row, newp.end)
                if prior is not None:  # roll: the new period already exists in this table
                    value, source = prior * unit, '原稿同期数'
                elif cell.text.strip() in BLANK:
                    continue
                else:
                    if cell.text.strip() and cell.text.strip() not in BLANK:
                        res.pending.append(f'{key}（{newp.label()}）：材料中没有本期数，原值 {cell.text.strip()} 未更新')
                    continue
            else:
                value, source = record.value, record.source
                if record.statement == 'note' and cell.text.strip() in BLANK:
                    res.pending.append(f'{key}（{newp.label()}）：原稿为空，附注本期数 {value / unit:,.2f} 待确认是否列示')
                    continue
            new_values[key] = value / unit
            after = fmt_like(value / unit, cell.text) if abs(value) >= 0.005 else zero_like(cell.text)
            _set(res.edits, cell, after, f'{key} {newp.label()}｜{source}', res.pending)
        for rcol in col.ratio_cols:
            den = infer_denominator(col, rcol)
            if den is None:
                res.pending.append(f'第{rcol}列占比：无法确定分母，未重算')
                continue
            kind, name = den
            if kind == 'row':
                dv = new_values.get(name)
            else:
                record = ds.get(scope, name, newp.end)
                dv = record.value / unit if record else None
            if not dv:
                res.pending.append(f'第{rcol}列占比：新一期分母「{name}」缺失，未重算')
                continue
            for row, key in zip(data_rows, labels):
                rc = t.cell_at(row[0].row, rcol)
                if rc is None or key not in new_values:
                    continue
                pct = new_values[key] / dv * 100
                after = fmt_like(pct, rc.text) if abs(pct) >= 0.005 else zero_like(rc.text)
                _set(res.edits, rc, after, f'{key} 占比 {newp.label()}（分母：{name}）', res.pending)
    if unconfirmed:
        res.status = 'proposed_unconfirmed' if res.edits else 'needs_review'
        res.reason = 'no_historical_confirmation'
    else:
        res.status = 'proposed' if res.edits else 'no_change'
    return res

# --------------------------------------------------------------------------- operations


def operations(results: list[TableResult], fmt: str, prefix: str = 'fm') -> list[dict]:
    by_cell: dict[int, tuple[Cell, dict, list]] = {}
    order = []
    for result in results:
        for edit in result.edits:
            key = id(edit.cell)
            if key not in by_cell:
                by_cell[key] = (edit.cell, {}, [])
                order.append(key)
            cell, changes, reasons = by_cell[key]
            changes[edit.paragraph] = edit.after
            reasons.append(edit.reason)
    ops = []
    for n, key in enumerate(order, 1):
        cell, changes, reasons = by_cell[key]
        after = [changes.get(i, t) for i, t in enumerate(cell.texts)]
        reason = '；'.join(dict.fromkeys(reasons))[:400]
        if fmt == 'direct':
            ops.append({'location': cell.location, 'old': '\n'.join(cell.texts), 'new': '\n'.join(after)})
        else:
            if cell.node_id is None:
                continue
            ops.append({'id': f'{prefix}_{n:04d}', 'kind': 'replace_cell_text', 'node_id': cell.node_id,
                        'before': '\n'.join(cell.texts), 'after': after[0] if len(after) == 1 else after,
                        'reason': '财务表确定性更新：' + reason})
    return ops


def target_points(data: dict, ds: Dataset, old: list[date]) -> list[date] | None:
    details = (data.get('target') or {}).get('details') if isinstance(data.get('target'), dict) else None
    entries = details.get('target_reporting_periods') if isinstance(details, dict) else None
    if isinstance(entries, list):
        ends = set()
        for entry in entries:
            try:
                if isinstance(entry, dict) and entry.get('scope', 'consolidated') == 'consolidated':
                    ends.add(date.fromisoformat(entry['end']))
            except (KeyError, TypeError, ValueError):
                continue
        if len(ends) >= 2:
            return sorted(ends, reverse=True)
    if ds.report_date is None:
        return None
    years = max(2, len([d for d in old[1:] if d.month == 12]))
    return report_points(ds.report_date, years)


def build(input_path: Path, operations_path: Path | None, fmt: str):
    from .fixed_edit import load_editor
    data, _source, _raw, _log, editor = load_editor(input_path, operations_path)
    root_dir = input_path.resolve().parent
    ds = load_sources(root_dir, data)
    ids = {id(node): key for key, (_part, node) in editor.nodes.items()}
    tables = prospectus_tables(editor.roots['word/document.xml'], ids)
    counts, period_tables = Counter(), 0
    for t in tables:
        found = find_columns(t)
        if found:
            period_tables += 1
            for end in {c.period.end for c in found[1]}:
                counts[end] += 1
    # Main reporting periods recur across many tables; one-off dates in detail tables do not.
    threshold = max(3 if period_tables >= 6 else 1, int(0.3 * max(counts.values(), default=0)))
    old = sorted([d for d, n in counts.items() if n >= threshold], reverse=True)[:4]
    report = {'version': VERSION, 'input_hash': data.get('input_hash'), 'format': fmt,
              'sources': {'records': len(ds.records), 'latest_period': ds.report_date.isoformat() if ds.report_date else None,
                          'ignored': ds.ignored[:80], 'conflicting_items': len(ds.conflicts),
                          'ambiguous_items': len(ds.ambiguous), 'reconciliation': ds.findings[:40]},
              'content_review': 'not_performed'}
    new = target_points(data, ds, old)
    if not old or not new or not ds.records:
        report.update(status='no_proposals', reason='没有识别到历史报告期或可用的财务报表数据', tables=[], operation_count=0)
        return report, [], []
    try:
        plan = plan_periods(old, new)
    except ValueError as exc:
        report.update(status='no_proposals', reason=str(exc), tables=[], operation_count=0)
        return report, [], []
    results = [update_table(t, ds, plan) for t in tables]
    if not any(r.status == 'proposed' for r in results):
        # Statement rows without history are only trusted once the same data set has been
        # confirmed against this prospectus elsewhere.
        for r in results:
            if r.status == 'proposed_unconfirmed':
                r.status, r.edits = 'needs_review', []
    ops = operations([r for r in results if r.status == 'proposed'], fmt)
    unconfirmed_ops = operations([r for r in results if r.status == 'proposed_unconfirmed'], fmt, prefix='fu')
    report.update(status='proposed' if ops or unconfirmed_ops else 'no_proposals', period_plan=plan.to_json(),
                  operation_count=len(ops), unconfirmed_operation_count=len(unconfirmed_ops),
                  tables=[{'node_id': r.node_id, 'body_index': t.body_index, 'title': r.title, 'status': r.status, 'reason': r.reason,
                           'cells': len({id(e.cell) for e in r.edits}), 'checked': r.checked,
                           'check_failed': r.check_failed[:10], 'pending': r.pending[:30]}
                          for t, r in zip(tables, results) if r.status != 'skipped'])
    return report, ops, unconfirmed_ops


def write_json(path: Path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.is_symlink():
        raise ValueError('FINANCIAL_MAP_OUTPUT_UNSAFE')
    tmp = path.with_name(path.name + '.tmp')
    tmp.write_text(json.dumps(value, ensure_ascii=False, indent=1), encoding='utf-8')
    tmp.replace(path)


def summary(report: dict, files: list[str], unconfirmed_files: list[str] = ()) -> dict:
    tables = report.get('tables', [])
    status = Counter(t['status'] for t in tables)
    attention = [{k: t[k] for k in ('node_id', 'title', 'status', 'reason')} | {'pending': len(t['pending'])}
                 for t in tables if t['status'] not in ('proposed', 'no_change') or t['pending']][:SUMMARY_TABLES]
    return {'version': VERSION, 'status': report['status'], 'operation_count': report.get('operation_count', 0),
            'operation_files': files, 'unconfirmed_operation_count': report.get('unconfirmed_operation_count', 0),
            'unconfirmed_operation_files': list(unconfirmed_files),
            'period_plan': report.get('period_plan'), 'table_status': dict(status),
            'needs_attention': attention, 'ignored_sources': report['sources']['ignored'][:10],
            'report': 'scratch/financial-map.json', 'content_review': 'not_performed'}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--input', required=True)
    parser.add_argument('--operations')
    parser.add_argument('--format', choices=['controlled', 'direct'], default='controlled')
    parser.add_argument('--out-dir', default='scratch')
    args = parser.parse_args(argv)
    try:
        input_path = Path(args.input)
        root = input_path.resolve().parent
        out_dir = (root / args.out_dir).resolve()
        if not out_dir.is_relative_to(root / 'scratch'):
            raise ValueError('FINANCIAL_MAP_OUTPUT_UNSAFE')
        operations_path = Path(args.operations) if args.operations and Path(args.operations).exists() else None
        report, ops, unconfirmed = build(input_path, operations_path, args.format)
        write_json(out_dir / 'financial-map.json', report)
        small = (root / 'authoring-batch-policy.json').exists()

        def emit(items, stem):
            files = []
            if not items:
                return files
            if args.format == 'direct':
                name = out_dir / f'{stem.replace("ops", "plan")}.json'
                write_json(name, {'version': 'direct-batch-v1', 'operations': items})
                return [str(name.relative_to(root))]
            size = CONTROLLED_BATCH if small else len(items)
            for n, start in enumerate(range(0, len(items), size), 1):
                name = out_dir / (f'{stem}.json' if not small else f'{stem}-{n:03d}.json')
                write_json(name, items[start:start + size])
                files.append(str(name.relative_to(root)))
            return files
        files = emit(ops, 'financial-ops')
        unconfirmed_files = emit(unconfirmed, 'financial-ops-unconfirmed')
        print(json.dumps(summary(report, files, unconfirmed_files), ensure_ascii=False))
        return 0
    except Exception as exc:
        code = str(exc) if isinstance(exc, ValueError) and re.fullmatch(r'(WORD|FINANCIAL_MAP)_[A-Z_]+', str(exc)) else 'FINANCIAL_MAP_FAILED'
        print(json.dumps({'error': code, 'detail': type(exc).__name__}), file=sys.stderr)
        return 1


if __name__ == '__main__':
    sys.exit(main())
