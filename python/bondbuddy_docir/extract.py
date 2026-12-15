"""Financial materials -> normalized data (ADR-001).

  statements (xlsx)  -> ledger.json  facts with ISO periods, item path, unit, value state
  notes (docx)       -> notes.json   tables with ids, titles, units, resolved column periods, cell grid
  every file         -> quality issues for check_report.json
"""
from __future__ import annotations

import calendar
import re
import zipfile
from datetime import date, datetime, timedelta
from pathlib import Path

from docx import Document
from docx.oxml.ns import qn
from lxml import etree
from openpyxl import load_workbook

from .converter import _table_grid
from .lint import TO_YUAN, _safe_eval, parse_number
from .util import norm_space, sha256_file

STATEMENTS = [("资产负债表", "balance_sheet"), ("利润表", "income_statement"), ("现金流量表", "cash_flow"),
              ("所有者权益变动表", "equity_change"), ("股东权益变动表", "equity_change")]
INSTANT_END = ("期末余额", "期末数", "期末", "本期末", "年末余额", "年末数")
INSTANT_PREV = ("年初余额", "年初数", "期初余额", "期初数", "期初", "上年年末余额", "上年年末", "上年末")
DUR_CUR = ("本期金额", "本期发生额", "本期数", "本年金额", "本年累计", "本年数", "本期", "本年")
DUR_PREV = ("上期金额", "上期发生额", "上期数", "上年金额", "上年同期", "上年数", "上期", "上年")
UNIT_RE = re.compile(r"单位[:：]\s*(?:人民币)?\s*(元|千元|万元|百万元|亿元)")


class FormulaUnsupported(Exception):
    pass


class FormulaExternal(Exception):
    pass


# ------------------------------------------------------------------ periods
def month_end(y: int, m: int) -> date:
    return date(y, m, calendar.monthrange(y, m)[1])


def parse_period_text(text: str, statement_kind: str) -> dict | None:
    """Explicit period text -> {end, start, type}. Returns None if not explicit."""
    s = norm_space(str(text))
    m = re.search(r"(\d{4})年(\d{1,2})月(\d{1,2})日", s)
    if m:
        d = date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
        return _period_for(d, statement_kind, instant_hint=True)
    m = re.search(r"(\d{4})年(?:1|01)?[-—～~至]+(\d{1,2})月", s)
    if m:
        d = month_end(int(m.group(1)), int(m.group(2)))
        return {"end": d.isoformat(), "start": date(d.year, 1, 1).isoformat(), "type": "duration"}
    m = re.search(r"(\d{4})年(?:度|全年)", s)
    if m:
        y = int(m.group(1))
        return {"end": f"{y}-12-31", "start": f"{y}-01-01", "type": "duration"}
    m = re.search(r"(\d{4})年(\d{1,2})月末", s) or re.search(r"(\d{4})年末", s)
    if m:
        d = month_end(int(m.group(1)), int(m.group(2))) if m.lastindex == 2 else date(int(m.group(1)), 12, 31)
        return {"end": d.isoformat(), "start": None, "type": "instant"}
    return None


def _period_for(d: date, statement_kind: str, instant_hint: bool) -> dict:
    # Balance-sheet columns are points in time; income / cash-flow columns are year-to-date durations.
    if d.month == 1 and d.day == 1:          # "2025年1月1日" / "2023-01-01" means opening = previous year end
        d = d - timedelta(days=1)
    if statement_kind in ("income_statement", "cash_flow") and not instant_hint:
        return {"end": d.isoformat(), "start": date(d.year, 1, 1).isoformat(), "type": "duration"}
    return {"end": d.isoformat(), "start": None, "type": "instant"}


def relative_period(label: str, report_end: date, statement_kind: str | None) -> dict | None:
    # Relative headers ("期末余额 / 年初余额 / 本期金额 / 上期金额 ...") only make sense together with the
    # report date of the file, e.g. report_end=2025-06-30:
    #   期末 -> instant 2025-06-30, 年初/期初 -> instant 2024-12-31,
    #   本期 -> duration 2025-01-01..2025-06-30, 上期 -> duration 2024-01-01..2024-06-30.
    # INSTANT_PREV is checked before INSTANT_END because "期初" would otherwise match the "期" prefixes.
    s = norm_space(label)
    prev_end = date(report_end.year - 1, 12, 31)
    same_prev = date(report_end.year - 1, report_end.month, calendar.monthrange(report_end.year - 1, report_end.month)[1])
    if any(s.startswith(k) for k in INSTANT_PREV):
        return {"end": prev_end.isoformat(), "start": None, "type": "instant"}
    if any(s.startswith(k) for k in INSTANT_END):
        return {"end": report_end.isoformat(), "start": None, "type": "instant"}
    if any(s.startswith(k) for k in DUR_PREV):
        return {"end": same_prev.isoformat(), "start": date(same_prev.year, 1, 1).isoformat(), "type": "duration"}
    if any(s.startswith(k) for k in DUR_CUR):
        return {"end": report_end.isoformat(), "start": date(report_end.year, 1, 1).isoformat(), "type": "duration"}
    return None


def header_period(value, report_end: date | None, statement_kind: str) -> dict | None:
    if isinstance(value, datetime):
        return _period_for(value.date(), statement_kind, instant_hint=statement_kind == "balance_sheet")
    if isinstance(value, (int, float)) and 30000 < value < 60000:      # Excel serial date
        d = date(1899, 12, 30) + timedelta(days=int(value))
        return _period_for(d, statement_kind, instant_hint=statement_kind == "balance_sheet")
    if value is None:
        return None
    explicit = parse_period_text(str(value), statement_kind)
    if explicit:
        return explicit
    return relative_period(str(value), report_end, statement_kind) if report_end else None


def detect_report_end(texts: list[str]) -> date | None:
    for t in texts:
        s = norm_space(t)
        m = re.search(r"(\d{4})年(\d{1,2})月(\d{1,2})日", s)
        if m:
            return date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
        m = re.search(r"(\d{4})年(?:1|01)?[-—～~至]+(\d{1,2})月", s)
        if m:
            return month_end(int(m.group(1)), int(m.group(2)))
        m = re.search(r"(\d{4})年(?:度|12月31日)", s)
        if m:
            return date(int(m.group(1)), 12, 31)
    return None


# ------------------------------------------------------------------ labels
def clean_label(text: str) -> tuple[str, str | None]:
    """Return (item, relation) where relation is 'child' for 其中/减/加 rows."""
    s = norm_space(text)
    s = re.sub(r"^[△▲*＊#]+", "", s).rstrip("*＊")
    rel = None
    m = re.match(r"^(其中|减|加)[:：]", s)
    if m:
        rel, s = "child", s[m.end():]
    s = re.sub(r"^[（(]?[一二三四五六七八九十\d]+[)）、.．]", "", s)
    s = re.sub(r"[（(](?:亏损|净亏损|损失)[^）)]*[)）]$", "", s)
    return s.strip("：:"), rel


# ------------------------------------------------------------------ formulas
REF_RE = re.compile(r"(?:(?:'([^']+)'|([^\s'!=+\-*/(),:]+))!)?\$?([A-Z]{1,3})\$?(\d+)")


def _col_num(col: str) -> int:
    n = 0
    for ch in col:
        n = n * 26 + ord(ch) - 64
    return n


def _col_name(n: int) -> str:
    s = ""
    while n:
        n, r = divmod(n - 1, 26)
        s = chr(65 + r) + s
    return s


class Evaluator:
    """Recompute in-workbook formulas: refs, cross-sheet refs, SUM, + - * /. Anything else is unsupported.

    Why: the cached value stored in the xlsx may be stale (file saved without recalculation). Recomputing and
    comparing lets the ledger mark each number as recomputed / recompute_mismatch. Formulas that reference
    another workbook ("[2]Sheet!A1") cannot be recomputed -> cached_external.
    """

    def __init__(self, wf, wv):
        self.wf, self.wv, self.memo = wf, wv, {}

    def value(self, sheet: str, coord: str):
        key = (sheet, coord)
        if key in self.memo:
            return self.memo[key]
        if sheet not in self.wf.sheetnames:
            raise FormulaExternal(sheet)
        raw = self.wf[sheet][coord].value
        if isinstance(raw, str) and raw.startswith("="):
            v = self.formula(sheet, raw)
        else:
            v = parse_number(raw) if raw not in (None, "") else 0.0
            v = 0.0 if v is None else v
        self.memo[key] = v
        return v

    def formula(self, sheet: str, f: str) -> float:
        expr = f[1:]
        if re.search(r"\[\d+\]", expr):
            raise FormulaExternal(expr)

        def expand(m):
            parts = []
            for arg in m.group(1).split(","):
                arg = arg.strip()
                if ":" in arg:
                    a, b = arg.split(":")
                    ma, mb = REF_RE.fullmatch(a), REF_RE.fullmatch(b)
                    if not ma or not mb:
                        raise FormulaUnsupported(arg)
                    sh = ma.group(1) or ma.group(2) or ""
                    c1, c2 = sorted((_col_num(ma.group(3)), _col_num(mb.group(3))))
                    r1, r2 = sorted((int(ma.group(4)), int(mb.group(4))))
                    for c in range(c1, c2 + 1):
                        for r in range(r1, r2 + 1):
                            parts.append((f"'{sh}'!" if sh else "") + f"{_col_name(c)}{r}")
                elif arg:
                    parts.append(arg)
            return "(" + ("+".join(f"({p})" for p in parts) or "0") + ")"

        prev = None
        # Expand innermost SUM(...) first and repeat until no SUM is left (handles SUM inside SUM).
        while prev != expr:
            prev, expr = expr, re.sub(r"SUM\(([^()]*)\)", expand, expr, flags=re.I)
        if re.search(r"[A-Z]{2,}\(", expr):
            raise FormulaUnsupported(expr)

        def sub(m):
            sh = m.group(1) or m.group(2) or sheet
            return repr(self.value(sh, f"{m.group(3)}{m.group(4)}"))
        return _safe_eval(REF_RE.sub(sub, expr))


# ------------------------------------------------------------------ statements
def extract_statements(path: Path, file_id: str, period_end: date | None, start_index: int) -> tuple[list[dict], dict]:
    wf = load_workbook(path)
    wv = load_workbook(path, data_only=True)
    ev = Evaluator(wf, wv)
    facts, issues = [], {"hidden_sheets": 0, "external_formulas": 0, "missing_values": 0, "recompute_mismatch": 0,
                         "unsupported_formulas": 0, "sheets_used": [], "unrecognized_columns": []}
    fid = start_index
    for ws in wf.worksheets:
        if ws.sheet_state != "visible":
            issues["hidden_sheets"] += 1
            continue
        vs = wv[ws.title]
        top = [str(c) for row in ws.iter_rows(min_row=1, max_row=6, values_only=True) for c in row if c is not None]
        title = next((t for t in [ws.title] + top if any(k in norm_space(t) for k, _ in STATEMENTS)), None)
        if not title:
            continue
        kind = next(v for k, v in STATEMENTS if k in norm_space(title))
        if kind == "equity_change":
            continue
        scope = "母公司" if "母公司" in norm_space(title) else "合并"
        unit = next((m.group(1) for t in top for m in [UNIT_RE.search(norm_space(t))] if m), "元")
        report_end = detect_report_end(top) or period_end
        header_row = None
        for row in ws.iter_rows(min_row=1, max_row=12):
            first = next((c for c in row if c.value not in (None, "")), None)
            if first is not None and norm_space(str(first.value)).startswith("项目"):
                header_row = row
                break
        if header_row is None:
            continue
        label_col = next(c.column for c in header_row if c.value not in (None, "") and norm_space(str(c.value)).startswith("项目"))
        cols = []
        for c in header_row:
            if c.column <= label_col or c.value in (None, ""):
                continue
            lab = norm_space(str(c.value))
            if lab in ("行次", "附注", "注释", "附注编号"):
                continue
            p = header_period(c.value, report_end, kind)
            if p is None:
                issues["unrecognized_columns"].append(f"{ws.title}!{c.coordinate}:{lab}")
                continue
            cols.append((c.column, lab, p))
        issues["sheets_used"].append(ws.title)
        section, parent = None, None
        for row in ws.iter_rows(min_row=header_row[0].row + 1):
            lab_cell = row[label_col - 1] if len(row) >= label_col else None
            if lab_cell is None or lab_cell.value in (None, ""):
                continue
            raw_label = str(lab_cell.value)
            item, rel = clean_label(raw_label)
            if not item:
                continue
            if raw_label.strip().endswith(("：", ":")):
                # Section header such as "流动资产：" -> becomes the first element of item_path for rows below.
                section, parent = item, None
                continue
            if norm_space(raw_label).startswith(("△", "▲")):
                continue     # financial-enterprise-only rows
            is_total = item.endswith(("总计", "合计")) and not item.startswith(("流动", "非流动"))
            path_ = [item] if is_total else [x for x in (section, parent if rel == "child" else None, item) if x]
            any_value = False
            # One fact per (row, period column). value_state records how trustworthy the number is.
            for col, lab, p in cols:
                cell = row[col - 1]
                raw = cell.value
                cached = vs[cell.coordinate].value
                state, value = "value", parse_number(cached)
                if isinstance(raw, str) and raw.startswith("="):
                    if cached is None:
                        state = "missing"; issues["missing_values"] += 1
                        if re.search(r"\[\d+\]", raw):
                            issues["external_formulas"] += 1
                    else:
                        try:
                            rv = ev.formula(ws.title, raw)
                            state = "recomputed" if value is not None and abs(rv - value) < 0.005 else "recompute_mismatch"
                            if state == "recompute_mismatch":
                                issues["recompute_mismatch"] += 1
                        except FormulaExternal:
                            state = "cached_external"; issues["external_formulas"] += 1
                        except FormulaUnsupported:
                            state = "cached"; issues["unsupported_formulas"] += 1
                if value is None and state == "value":
                    # Blank / "-" / "——" in a row that exists in the statement means "no amount" for that period.
                    # Record it (state "nil") so the agent can write "-" with a source instead of treating the item
                    # as "no data" (seen in 任丘: 应收票据 2025-06-30 is "-", 研发费用 is blank in all periods).
                    state = "nil"
                else:
                    any_value = True
                fid += 1
                facts.append({"fact_id": f"F{fid:04d}", "statement": kind, "scope": scope, "item": item,
                              "item_path": path_, "period": p, "unit": unit, "value": value, "value_state": state,
                              "source": {"file_id": file_id, "sheet": ws.title, "cell": cell.coordinate,
                                         "column_label": lab}})
            if any_value and rel != "child":
                parent = item
            if item.endswith(("合计", "总计")):
                section = None if is_total else section
    return facts, issues


# ------------------------------------------------------------------ notes
COL_UNIT_RE = re.compile(r"[（(]\s*(元|千元|万元|百万元|亿元)\s*[)）]")      # "借款余额（万元）"
ROW_PERIOD_RE = re.compile(r"20\d{2}\s*年\s*\d{1,2}\s*月\s*\d{1,2}\s*日|年初|期初|期末|本期|上期|上年年末")
RATIO_LABEL_RE = re.compile(r"比例|比率|%|％|率")
H1 = re.compile(r"^[一二三四五六七八九十]+、")
H2 = re.compile(r"^[（(][一二三四五六七八九十]+[)）]")
H3 = re.compile(r"^\d+[、.．]")


def _style_outline_levels(doc) -> dict[str, int]:
    """style_id -> outline level (0 = top), following based-on inheritance (e.g. a custom style based on Heading 2)."""
    levels = {}
    for st in doc.styles:
        s, lvl = st, None
        while s is not None and lvl is None:
            ppr = s.element.find(qn("w:pPr"))
            ol = ppr.find(qn("w:outlineLvl")) if ppr is not None else None
            if ol is not None:
                lvl = int(ol.get(qn("w:val")))
            s = getattr(s, "base_style", None)   # numbering/table styles have no based-on chain
        if lvl is not None and lvl < 9:          # 9 = body text
            levels[st.style_id] = lvl
    return levels


def _outline_level(p_el, style_levels: dict[str, int]) -> int | None:
    """Outline level of a paragraph: direct w:outlineLvl first, then its style's level."""
    ppr = p_el.find(qn("w:pPr"))
    if ppr is None:
        return None
    ol = ppr.find(qn("w:outlineLvl"))
    if ol is not None:
        v = int(ol.get(qn("w:val")))
        return v if v < 9 else None
    ps = ppr.find(qn("w:pStyle"))
    return style_levels.get(ps.get(qn("w:val"))) if ps is not None else None


def extract_notes(path: Path, file_id: str, period_end: date | None, start_index: int) -> tuple[list[dict], dict]:
    doc = Document(str(path))
    paras_before: list[str] = []
    heading = ["", "", ""]
    unit_default = "元"
    report_end = period_end
    if report_end is None:
        m = re.search(r"(20\d{2})(\d{2})(\d{2})", path.name)
        report_end = date(int(m.group(1)), int(m.group(2)), int(m.group(3))) if m else None
    tables, issues = [], {"tables": 0, "merged_tables": 0, "tables_without_period": 0}
    tid = start_index
    pdf_converted = "pdf" in path.name.lower()
    # Headings in notes are usually Word heading/outline paragraphs whose numbering ("五、", "（三）") is generated
    # by Word and is NOT part of the text, so the outline level is the primary signal; numbering regexes are
    # only a fallback for documents without outline levels.
    style_levels = _style_outline_levels(doc)
    for el in doc.element.body.iterchildren():
        tag = etree.QName(el).localname
        if tag == "p":
            t = "".join(x.text or "" for x in el.iter(qn("w:t"))).strip()
            if not t:
                continue
            s = norm_space(t)
            lvl = _outline_level(el, style_levels)
            if lvl is not None and len(s) <= 60:
                if lvl == 0:
                    heading = [s, "", ""]
                elif lvl == 1:
                    heading[1:] = [s, ""]
                else:
                    heading[2] = s
            elif len(s) <= 40:
                if H1.match(s):
                    heading = [s, "", ""]
                elif H2.match(s):
                    heading[1:] = [s, ""]
                elif H3.match(s):
                    heading[2] = s
            m = UNIT_RE.search(s)
            if m and len(paras_before) < 5 and not tables:
                unit_default = m.group(1)
            paras_before.append(t)
            paras_before = paras_before[-3:]
        elif tag == "tbl":
            rows, merged = _table_grid(el)
            if not rows:
                continue
            tid += 1
            issues["tables"] += 1
            issues["merged_tables"] += merged
            unit = next((m.group(1) for p in reversed(paras_before) for m in [UNIT_RE.search(norm_space(p))] if m), unit_default)
            columns = []
            for i, lab in enumerate(rows[0]):
                p = None
                if i > 0:
                    p = parse_period_text(lab, "notes") or (relative_period(lab, report_end, None) if report_end else None)
                cu = COL_UNIT_RE.search(norm_space(lab))
                # a unit written in the column header overrides the table unit (otherwise values are off by 10^4)
                columns.append({"index": i, "label": lab, "period": p, "unit": cu.group(1) if cu else None})
            flags = (["merged_cells"] if merged else []) + (["pdf_converted"] if pdf_converted else [])
            short = [norm_space(p) for p in paras_before if len(norm_space(p)) <= 40 and not UNIT_RE.fullmatch(norm_space(p).strip("（）()"))]
            title = short[-1] if short else next((h for h in reversed(heading) if h), "")
            period_kind = _classify_periods(rows, columns, title, heading, paras_before, report_end, flags)
            if period_kind == "unresolved":
                issues["tables_without_period"] += 1
            elif period_kind == "inferred":
                issues["periods_inferred"] = issues.get("periods_inferred", 0) + 1
            # Title: the nearest short paragraph above the table that is not a unit line (computed above);
            # long explanatory paragraphs are not titles. Fall back to the deepest heading.
            tables.append({"table_id": f"T{tid}", "source_file_id": file_id,
                           "title": title[:80], "period_kind": period_kind,
                           "heading_path": [h for h in heading if h], "unit": unit, "columns": columns,
                           "rows": rows, "flags": flags})
            paras_before = []
    return tables, issues


def _classify_periods(rows, columns, title, heading, paras_before, report_end, flags) -> str:
    """How the periods of a note table are known:
      columns     a header cell names the period (期末余额 / 2024年12月31日 / 本期金额 ...)
      inferred    no period in the header, but the table is a point-in-time list at the report date
                  ("期末余额前五名", "借款余额", "截至2024年12月31日，...") -> numeric columns get that instant,
                  flagged "period_inferred" so the agent and the reviewer can see it was inferred
      row_labels  periods are in the row labels (变动表: "2024年1月1日余额" / "本期计提")
      descriptive no numeric data (政策、税率、组合划分 ...): nothing to cite as an amount
      unresolved  numbers without any period information -> reported in the check report"""
    if any(c["period"] for c in columns):
        return "columns"
    def amount_like(cell: str) -> bool:     # "1,234.56" / "820.99" yes; "1"（序号）/ "2023.11.2-2026.10.29" no
        cell = (cell or "").strip()
        return parse_number(cell) is not None and ("," in cell or "." in cell)

    num_cols = [j for j in range(1, len(rows[0]))
                if not RATIO_LABEL_RE.search(columns[j]["label"])
                and any(amount_like(r[j]) for r in rows[1:] if j < len(r))]
    if not num_cols:
        return "descriptive"
    context = norm_space(" ".join([title] + list(heading) + paras_before[-2:]))
    explicit = re.search(r"截[至止]\s*(20\d{2})\s*年\s*(\d{1,2})\s*月\s*(\d{1,2})\s*日", context)
    if explicit:
        end = date(int(explicit.group(1)), int(explicit.group(2)), int(explicit.group(3)))
    elif report_end and ("期末" in context or any("余额" in columns[j]["label"] for j in num_cols)):
        end = report_end
    else:
        end = None
    if end is not None:
        for j in num_cols:
            columns[j]["period"] = {"end": end.isoformat(), "start": None, "type": "instant"}
        flags.append("period_inferred")
        return "inferred"
    if any(ROW_PERIOD_RE.search(norm_space(r[0] or "")) for r in rows[1:]):
        return "row_labels"
    return "unresolved"


_ITEM_PREFIX_RE = re.compile(r"^(?:[一二三四五六七八九十]+[、.．]|[（(][一二三四五六七八九十\d]+[)）]|\d+[、.．)])+")


def _norm_item(s: str) -> str:
    return _ITEM_PREFIX_RE.sub("", re.sub(r"\s", "", s or ""))


def cross_check_notes(facts: list[dict], tables: list[dict]) -> list[dict]:
    """Compare the 合计 row of consolidated note tables with the statement item of the same name and period.

    Only tables whose title is exactly a statement item and that have an explicit 合计/总计 row are compared;
    tables describing gross amounts (账面余额 / 坏账准备 / 减值) are skipped because the statement shows the net
    value. A mismatch is NOT turned into a ledger conflict (the statement stays authoritative); it is reported
    in the check report and flagged on the note table so docfind shows it to the agent."""
    by_key: dict[tuple, list[dict]] = {}
    for f in facts:
        if f["scope"] == "合并":
            by_key.setdefault((_norm_item(f["item_path"][-1]), f["period"]["end"]), []).append(f)
    out = []
    for t in tables:
        # 母公司 notes and 关联方 tables (e.g. "应收账款" owed by related parties only) are not statement totals
        if any(re.search(r"母公司|关联", h) for h in t["heading_path"] + [t["title"]]) or t.get("period_kind") != "columns":
            continue
        if any(re.search(r"账面余额|坏账|减值|跌价", c["label"]) for c in t["columns"]):
            continue
        total = next((r for r in t["rows"][1:] if _norm_item(r[0]) in ("合计", "总计")), None)
        if total is None:
            continue
        item = _norm_item(t["title"])
        for c in t["columns"]:
            if not c["period"] or c["index"] >= len(total):
                continue
            if re.search(r"增加|减少|摊销|转出|计提|转回|变动", c["label"]):
                continue                      # movement columns (本期增加/本期摊销) are not statement balances
            v = parse_number(total[c["index"]])
            # instant vs instant (balance sheet), duration vs duration (income / cash flow)
            fs = [f for f in by_key.get((item, c["period"]["end"]), []) if f["period"]["type"] == c["period"]["type"]]
            if v is None or not fs:
                continue
            note_yuan = v * TO_YUAN.get(c.get("unit") or t["unit"] or "元", 1)
            if all(abs((f["value"] or 0.0) * TO_YUAN.get(f["unit"], 1) - note_yuan) > 1.0 for f in fs):
                f = fs[0]
                out.append({"table_id": t["table_id"], "item": item, "period_end": c["period"]["end"],
                            "note_cell": f"R{t['rows'].index(total)}C{c['index']}", "note_value_yuan": round(note_yuan, 2),
                            "fact_id": f["fact_id"], "fact_value_yuan": round((f["value"] or 0.0) * TO_YUAN.get(f["unit"], 1), 2)})
                t["flags"].append(f"与主表不一致:{f['fact_id']}@{c['period']['end']}")
    return out


# ------------------------------------------------------------------ driver
def _readable(path: Path) -> str:
    if not path.exists():
        return "missing"
    if path.suffix.lower() in (".xlsx", ".docx") and not zipfile.is_zipfile(path):
        with open(path, "rb") as f:
            head = f.read(8)
        return "encrypted" if head.startswith(b"\xd0\xcf\x11\xe0") else "unreadable"
    return "ok"


def detect_conflicts(facts: list[dict]) -> list[dict]:
    # The same (statement, scope, item, period) reported by two different files with different values
    # (e.g. annual report year-end vs. next quarter's opening balance) -> all copies become "conflict";
    # docfacts will not hand out a conflicting number and the item goes to the pending list.
    groups: dict[tuple, list[dict]] = {}
    for f in facts:
        if f["value"] is None and f["value_state"] != "nil":
            continue                         # missing values cannot be compared
        p = f["period"]
        key = (f["statement"], f["scope"], "/".join(f["item_path"]), p["end"], p["start"], p["type"])
        groups.setdefault(key, []).append(f)
    conflicts = []
    for key, fs in groups.items():
        files = {f["source"]["file_id"] for f in fs}
        if len(files) < 2:
            continue
        # nil ("-") compares as 0: "-" in one file vs 0.00 in another is consistent, vs 8.92 is a conflict
        vals = {round((f["value"] or 0.0) * {"元": 1, "万元": 1e4, "亿元": 1e8}.get(f["unit"], 1), 2) for f in fs}
        if len(vals) > 1:
            for f in fs:
                f["value_state"] = "conflict"
            conflicts.append({"statement": key[0], "scope": key[1], "item": key[2], "period_end": key[3],
                              "fact_ids": [f["fact_id"] for f in fs],
                              "values": [{"fact_id": f["fact_id"], "file_id": f["source"]["file_id"], "value": f["value"], "unit": f["unit"]} for f in fs]})
    # nil facts that did not become conflicts keep state "nil"
    return conflicts


def extract(financials: list[dict]) -> tuple[dict, dict, dict]:
    """financials: [{path, kind, period_end?}] -> (ledger, notes, quality)."""
    sources, facts, tables, files_q = [], [], [], []
    for i, m in enumerate(financials, 1):
        path = Path(m["path"])
        file_id = f"M{i:02d}"
        pe = date.fromisoformat(m["period_end"]) if m.get("period_end") else None
        status = _readable(path)
        entry = {"file_id": file_id, "path": str(path), "kind": m["kind"], "status": status, "issues": []}
        files_q.append(entry)
        if status != "ok":
            entry["issues"].append({"code": f"FILE_{status.upper()}", "message": "文件无法读取（可能加密或损坏）", "count": 1})
            continue
        sources.append({"file_id": file_id, "path": str(path), "sha256": sha256_file(path), "kind": m["kind"],
                        "format": path.suffix.lower().lstrip("."), "period_end": m.get("period_end")})
        if path.suffix.lower() == ".xlsx":
            fs, iss = extract_statements(path, file_id, pe, len(facts))
            facts += fs
            for code, key in (("HIDDEN_SHEETS", "hidden_sheets"), ("EXTERNAL_FORMULAS", "external_formulas"),
                              ("MISSING_VALUES", "missing_values"), ("RECOMPUTE_MISMATCH", "recompute_mismatch"),
                              ("UNSUPPORTED_FORMULAS", "unsupported_formulas")):
                if iss[key]:
                    entry["issues"].append({"code": code, "message": key, "count": iss[key]})
            if iss["unrecognized_columns"]:
                entry["issues"].append({"code": "UNRECOGNIZED_PERIOD_COLUMNS", "message": "表头期间无法识别",
                                        "count": len(iss["unrecognized_columns"]), "samples": iss["unrecognized_columns"][:5]})
            entry["facts"] = len(fs)
            entry["sheets_used"] = iss["sheets_used"]
        elif path.suffix.lower() == ".docx":
            ts, iss = extract_notes(path, file_id, pe, len(tables))
            tables += ts
            entry["tables"] = iss["tables"]
            if iss["merged_tables"]:
                entry["issues"].append({"code": "MERGED_TABLES", "message": "含合并单元格的表格", "count": iss["merged_tables"]})
            if iss["tables_without_period"]:
                entry["issues"].append({"code": "TABLES_WITHOUT_PERIOD", "message": "含数字但无法确定期间的表格",
                                        "count": iss["tables_without_period"]})
            if iss.get("periods_inferred"):
                entry["issues"].append({"code": "PERIODS_INFERRED", "message": "表头无期间，按“期末/余额/截至日期”推断为时点",
                                        "count": iss["periods_inferred"]})
            if "pdf" in path.name.lower():
                entry["issues"].append({"code": "PDF_CONVERTED", "message": "PDF 转换件，表格可能错位", "count": 1})
    conflicts = detect_conflicts(facts)
    note_mismatches = cross_check_notes(facts, tables)
    ledger = {"schema_version": "1.0", "sources": sources, "facts": facts, "conflicts": conflicts}
    notes = {"schema_version": "1.0", "tables": tables}
    quality = {"files": files_q, "conflicts": conflicts, "note_mismatches": note_mismatches}
    return ledger, notes, quality
