"""DocIR parser + lint rules. STDLIB ONLY: this file is copied into every agent workspace
(tools/docir_lint.py) so the agent's self-check and the host's final check run the same code.

Rules
  L01 原有块不得删除、不得调换顺序；锁定块（目录、对象、分节等）不得修改
  L02 新增块只能使用 b:new
  L03 受保护对象 {{obj:…}} 与原文一致
  L04 语法：标记格式、段落内不换行、表格每行列数一致
  L05 表格行列数不变
  L06 章节标题不变
  L07 只允许修改任务范围内的块
  L08 单块不超过 5000 字
  L09 新写入的金额 / 比例必须标注来源 [[显示值|来源]]，且与来源核对一致（表格按单元格检查）
  L10 表格中期间已变更的列：每个原有数值单元格只能是 ① 来源标注（来源期间须与列期间一致）
      ② 沿用原稿中同一期间列的值（reuse_base）③ 占位“待补”
  L11 单位：表格（“单位：万元”或列名“（万元）”）或段落（数字后的“万元/亿元/元”）中引用的金额，必须按该单位换算
  R01 含“待补”的块必须列入 out/report.json 的 pending
"""
from __future__ import annotations

import ast
import calendar
import json
import operator
import re
from collections import Counter
from pathlib import Path

MARK_RE = re.compile(r"^<!--\s*b:(\S+)\s*(.*?)\s*-->\s*$")
CITE_RE = re.compile(r"\[\[([^\[\]|]+)\|([^\[\]]+)\]\]")
TOKEN_RE = re.compile(r"\{\{obj:[^}]+\}\}")
NUM_RE = re.compile(r"(?<![\d.])[-−]?\d{1,3}(?:,\d{3})+(?:\.\d+)?%?|(?<![\d.,])[-−]?\d+\.\d+%?|(?<![\d.])\d+(?:\.\d+)?%")
NOTE_RE = re.compile(r"^note:(T\d+)R(\d+)C(\d+)$")
FACT_RE = re.compile(r"F\d{4,}")
UNIT_FACTORS = (1, 1e3, 1e4, 1e6, 1e8)
PLACEHOLDER = "待补"                                   # agreed text for a cell / number without a source
DASHES = {"-", "—", "－", "--", "——", "–"}             # "no amount" in financial tables
CITE_ONLY_RE = re.compile(r"^(?:\s*\[\[[^\[\]|]+\|[^\[\]]+\]\]\s*)+$")
# "2025年6月末" "2025年1-6月" "2024年度" "2024年末" "2024年12月31日" -> period end date
PERIOD_HDR_RE = re.compile(r"(?P<y>20\d{2})\s*年\s*(?:(?P<ann>度|末)|1\s*[-—–~至]\s*(?P<m2>\d{1,2})\s*月"
                           r"|(?P<m>\d{1,2})\s*月\s*(?:(?P<d>\d{1,2})\s*日|末)?)")
TO_YUAN = {"元": 1, "千元": 1e3, "万元": 1e4, "百万元": 1e6, "亿元": 1e8}


# ------------------------------------------------------------------ parsing
def _split_row(line: str) -> list[str]:
    body = line.strip()
    if body.startswith("|"):
        body = body[1:]
    if body.endswith("|") and not body.endswith("\\|"):
        body = body[:-1]
    # Split on "|" except escaped "\\|" and the "|" inside a citation [[显示值|来源]], so a cited cell
    # stays one cell (otherwise every citation in a table would add a column and trip L04/L05).
    cells, buf, depth, i = [], [], 0, 0
    while i < len(body):
        two = body[i:i + 2]
        if two == "[[":
            depth += 1; buf.append(two); i += 2; continue
        if two == "]]" and depth:
            depth -= 1; buf.append(two); i += 2; continue
        if two == "\\|":
            buf.append(two); i += 2; continue
        if body[i] == "|" and not depth:
            cells.append("".join(buf).strip()); buf = []; i += 1; continue
        buf.append(body[i]); i += 1
    cells.append("".join(buf).strip())
    return cells


def parse_md(text: str) -> list[dict]:
    """Return ordered blocks {id, kind, attrs, text, rows?, lines, errors}."""
    blocks, cur, stray = [], None, []
    for line in text.splitlines():
        m = MARK_RE.match(line)
        if m:
            bid, attrs = m.group(1), m.group(2)
            kind = "t" if "table" in attrs.split() else ("x" if "locked" in attrs else ("h" if "heading" in attrs else "p"))
            cur = {"id": bid, "kind": kind, "attrs": attrs, "lines": [], "errors": []}
            blocks.append(cur)
            continue
        if cur is None:
            if line.strip():
                stray.append(line)
            continue
        if line.strip() or cur["kind"] == "p" and cur["lines"]:
            cur["lines"].append(line)
    for b in blocks:
        lines = [l for l in b["lines"]]
        while lines and not lines[-1].strip():
            lines.pop()
        if b["kind"] == "t":
            rows = [_split_row(l) for l in lines if l.strip() and not re.fullmatch(r"\|?(\s*-{3,}\s*\|)+\s*", l.strip())]
            b["rows"], b["text"] = rows, ""
            if len({len(r) for r in rows}) > 1:
                b["errors"].append(("L04", "表格各行列数不一致"))
        elif b["kind"] == "h":
            b["text"] = "\n".join(l.lstrip("#").strip() for l in lines if l.strip())
        elif b["kind"] == "x":
            b["text"] = ""
            if any(l.strip() for l in lines):
                b["errors"].append(("L01", "锁定块下不允许写内容"))
        else:
            content = [l for l in lines if l.strip()]
            b["text"] = "\n".join(l.strip() for l in content)
            if len(content) > 1:
                b["errors"].append(("L04", "段落内不允许换行；新段落请使用 <!-- b:new -->"))
    if stray:
        blocks.insert(0, {"id": "_stray", "kind": "p", "attrs": "", "text": "", "lines": stray,
                          "errors": [("L04", "第一个块标记之前存在内容")]})
    return blocks


# ------------------------------------------------------------------ sources
class Sources:
    """Resolves citation sources against ledger.json and notes.json."""

    def __init__(self, ledger: dict | None, notes: dict | None):
        self.facts = {f["fact_id"]: f for f in (ledger or {}).get("facts", [])}
        self.tables = {t["table_id"]: t for t in (notes or {}).get("tables", [])}

    @classmethod
    def load(cls, data_dir: Path) -> "Sources":
        def rd(name):
            p = Path(data_dir) / name
            return json.loads(p.read_text(encoding="utf-8")) if p.exists() else None
        return cls(rd("ledger.json"), rd("notes.json"))

    def fact_yuan(self, fid: str) -> tuple[float | None, str]:
        f = self.facts.get(fid)
        if f is None:
            return None, "unknown"
        if f["value_state"] == "nil":
            return 0.0, "nil"                     # "-" in the statement: may be cited as "-" (or 0)
        if f["value_state"] in ("missing", "conflict") or f["value"] is None:
            return None, f["value_state"]
        return f["value"] * TO_YUAN.get(f["unit"], 1), "ok"

    def note_yuan(self, tid: str, r: int, c: int) -> tuple[float | None, str]:
        t = self.tables.get(tid)
        if t is None or r >= len(t["rows"]) or c >= len(t["rows"][r]):
            return None, "unknown"
        cell = t["rows"][r][c].strip()
        if cell in DASHES:
            return 0.0, "nil"
        v = parse_number(cell)
        if v is None:
            return None, "not_number"
        cols = t.get("columns") or []
        unit = (cols[c].get("unit") if c < len(cols) else None) or t.get("unit") or "元"   # "借款余额（万元）"
        return v * TO_YUAN.get(unit, 1), "ok"

    def is_ratio_source(self, src: str) -> bool:
        """A note cell from a ratio column ("比例(%)", "计提比例") is a percentage, not an amount."""
        m = NOTE_RE.match(src.strip())
        if not m:
            return False
        t = self.tables.get(m.group(1))
        c = int(m.group(3))
        cols = (t or {}).get("columns") or []
        return bool(t and c < len(cols) and re.search(r"比例|比率|率|%|％", cols[c]["label"]))

    def source_ends(self, src: str) -> set[str] | None:
        """Period end dates a source refers to (calc: all referenced ends). None = unknown (not checked)."""
        src = src.strip()
        if FACT_RE.fullmatch(src):
            f = self.facts.get(src)
            return {f["period"]["end"]} if f and f.get("period") else None
        m = NOTE_RE.match(src)
        if m:
            t = self.tables.get(m.group(1))
            c = int(m.group(3))
            if t is None or c >= len(t.get("columns", [])) or not t["columns"][c].get("period"):
                return None
            return {t["columns"][c]["period"]["end"]}
        if src.startswith("calc:"):
            ends: set[str] = set()
            for ref in set(FACT_RE.findall(src)) | set(re.findall(r"note:T\d+R\d+C\d+", src)):
                e = self.source_ends(ref)
                if e is None:
                    return None
                ends |= e
            return ends or None
        return None

    def resolve(self, src: str) -> tuple[float | None, str, bool]:
        """Return (value, state, is_ratio)."""
        src = src.strip()
        m = NOTE_RE.match(src)
        if m:
            v, st = self.note_yuan(m.group(1), int(m.group(2)), int(m.group(3)))
            return v, st, False
        if FACT_RE.fullmatch(src):
            v, st = self.fact_yuan(src)
            return v, st, False
        if src.startswith("calc:"):
            expr = src[5:]
            env = {}
            for ref in set(FACT_RE.findall(expr)) | set(re.findall(r"note:T\d+R\d+C\d+", expr)):
                v, st, _ = self.resolve(ref)
                if v is None:
                    return None, f"{ref}:{st}", True
                env[ref] = v
            for ref, v in sorted(env.items(), key=lambda kv: -len(kv[0])):
                expr = expr.replace(ref, repr(v))
            try:
                return _safe_eval(expr), "ok", True
            except Exception:
                return None, "bad_expr", True
        return None, "unknown", False


_OPS = {ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul, ast.Div: operator.truediv,
        ast.USub: operator.neg, ast.UAdd: operator.pos}


def _safe_eval(expr: str) -> float:
    def ev(n):
        if isinstance(n, ast.Expression):
            return ev(n.body)
        if isinstance(n, ast.Constant) and isinstance(n.value, (int, float)):
            return n.value
        if isinstance(n, ast.BinOp) and type(n.op) in _OPS:
            return _OPS[type(n.op)](ev(n.left), ev(n.right))
        if isinstance(n, ast.UnaryOp) and type(n.op) in _OPS:
            return _OPS[type(n.op)](ev(n.operand))
        raise ValueError("unsupported expression")
    return float(ev(ast.parse(expr, mode="eval")))


def parse_number(text) -> float | None:
    if text is None:
        return None
    if isinstance(text, (int, float)):
        return float(text)
    s = str(text).strip().replace(",", "").replace("，", "").replace("−", "-").replace(" ", "")
    neg = s.startswith("(") and s.endswith(")") or s.startswith("（") and s.endswith("）")
    s = s.strip("()（）")
    try:
        v = float(s)
    except ValueError:
        return None
    return -v if neg else v


def display_matches(display: str, value: float, is_calc: bool, scaled: bool = False) -> bool:
    # The citation only carries the displayed text, not its unit. A number matches if it equals the source
    # value converted to any common unit (元/千元/万元/百万元/亿元) and rounded to the displayed decimals;
    # a trailing "%" means value*100. This catches wrong numbers and wrong rounding.
    #   is_calc: a calc: expression -- may be a ratio (0.5663 -> "0.57" / "56.63" / "56.63%") or an amount in
    #            yuan shown in another unit (docfacts calc --unit 万元 divides the display, not the expression)
    #   scaled:  the value is already a percentage number (expression ends with "*100", or a note cell from a
    #            "比例(%)" column), so "53.45%" means 53.45, not 5345
    d = display.strip()
    pct = d.endswith("%")
    num = parse_number(d.rstrip("%"))
    if num is None:
        return False
    decimals = len(d.rstrip("%").split(".")[1]) if "." in d else 0
    tol = 0.5 * 10 ** (-decimals) + 1e-9
    # A ratio may be shown without "%" under a "（%）" header, so 0.5663 matches both "0.57" and "56.63".
    if pct:
        candidates = [value * 100] + ([value] if scaled else [])
    elif is_calc:
        candidates = [value, value * 100] + [value / f for f in UNIT_FACTORS[1:]]
    else:
        candidates = [value / f for f in UNIT_FACTORS]
    return any(abs(round(c, decimals) - num) <= tol for c in candidates)


# ------------------------------------------------------------------ units (L11)
UNIT_NOTE_RE = re.compile(r"单位[:：]\s*(?:人民币)?\s*(元|千元|万元|百万元|亿元)")
COL_UNIT_RE = re.compile(r"[（(]\s*(元|千元|万元|百万元|亿元|%|％)\s*[)）]")
AFTER_UNIT_RE = re.compile(r"^\s*(亿元|百万元|万元|千元|元)")
RATIO_HDR_RE = re.compile(r"比例|占比|比率|率|%|％")


def unit_matches(display: str, value_yuan: float, unit: str) -> bool:
    """Display equals the source value expressed in `unit`, rounded to the displayed decimals."""
    d = display.strip()
    num = parse_number(d)
    if num is None or unit not in TO_YUAN:
        return True                      # not checkable here (L09 handles non-numbers)
    decimals = len(d.split(".")[1]) if "." in d else 0
    return abs(round(value_yuan / TO_YUAN[unit], decimals) - num) <= 0.5 * 10 ** (-decimals) + 1e-9


def _table_units(rows: list[list[str]], context_text: str) -> tuple[int, str | None, dict[int, str]]:
    """(header rows, table unit from "单位：…" above/inside the table, per-column unit from "（万元）"/ratio headers)."""
    m = UNIT_NOTE_RE.search(context_text) or UNIT_NOTE_RE.search(" ".join(" ".join(r) for r in rows[:2]))
    n_hdr, _ = column_periods(rows)
    col_units: dict[int, str] = {}
    for r in rows[:max(n_hdr, 1)]:
        for j, c in enumerate(r):
            cm = COL_UNIT_RE.search(c)
            if cm:
                col_units[j] = cm.group(1)
            elif RATIO_HDR_RE.search(c):
                col_units[j] = "%"
    return n_hdr, (m.group(1) if m else None), col_units


def citations_with_units(md: str) -> list[tuple[str, str, str, str | None]]:
    """(block_id, display, source, unit context) for every citation; unit None = not stated nearby."""
    out, blocks = [], parse_md(md)
    for k, b in enumerate(blocks):
        if b["kind"] == "t":
            context = " ".join(_block_text(x) for x in blocks[max(0, k - 2):k])
            n_hdr, tu, cu = _table_units(b["rows"], context)
            for i, r in enumerate(b["rows"]):
                for j, cell in enumerate(r):
                    for disp, src in CITE_RE.findall(cell):
                        out.append((b["id"], disp, src, None if i < n_hdr else (cu.get(j) or tu)))
        else:
            text = b.get("text", "")
            for m in CITE_RE.finditer(text):
                um = AFTER_UNIT_RE.match(text[m.end():])
                unit = "%" if m.group(1).strip().endswith("%") else (um.group(1) if um else None)
                out.append((b["id"], m.group(1), m.group(2), unit))
    return out


def consistency_issues(chapters_md: list[str]) -> list[dict]:
    """L13: the same source displayed with different values in the same unit, anywhere in the document."""
    seen: dict[tuple[str, str | None], dict[str, list[str]]] = {}
    for md in chapters_md:
        for bid, disp, src, unit in citations_with_units(md):
            if unit is None or disp.strip() in DASHES:
                continue                      # unit unknown or "-": nothing comparable
            shown = disp.strip().replace(" ", "")
            if unit == "%":
                shown = shown.rstrip("%％")       # "-1.29" under a "（%）" header == "-1.29%" in a sentence
            seen.setdefault((src.strip(), unit), {}).setdefault(shown, []).append(bid)
    return [{"rule": "L13", "source": src, "unit": unit, "displays": sorted(d), "blocks": sorted({x for v in d.values() for x in v})}
            for (src, unit), d in seen.items() if len(d) > 1]


def _unit_errors(b: dict, context_text: str, sources: "Sources", err) -> None:
    """L11 for one block. Tables: unit from "单位：…" in the two blocks above (or in the table itself) and from
    "（万元）" in a column header; paragraphs: the unit word right after each citation."""
    def check(disp, src, unit, where):
        if src.startswith("calc:") or disp.strip().endswith("%") or sources.is_ratio_source(src):
            return                       # ratios / calculated values carry their own scale
        value, state, _ = sources.resolve(src)
        if value is None or state == "nil" or unit in ("%", "％"):
            return
        if not unit_matches(disp, value, unit):
            err("L11", b["id"], f"{where}单位为{unit}，{disp} 与来源 {src} 按{unit}换算不一致（应为 {value / TO_YUAN[unit]:,.2f}）")
    if b["kind"] == "t":
        rows = b["rows"]
        n_hdr, table_unit, col_units = _table_units(rows, context_text)
        for i in range(n_hdr, len(rows)):
            for j, cell in enumerate(rows[i]):
                unit = col_units.get(j) or table_unit
                if not unit:
                    continue
                for disp, src in CITE_RE.findall(cell):
                    check(disp, src, unit, f"第{i}行第{j}列：表格")
    else:
        text = b.get("text", "")
        for m in CITE_RE.finditer(text):
            um = AFTER_UNIT_RE.match(text[m.end():])
            if um:
                check(m.group(1), m.group(2), um.group(1), "段落中")


# ------------------------------------------------------------------ table cells
def period_end(text: str) -> str | None:
    """Period end (YYYY-MM-DD) named in a header cell, or None."""
    m = PERIOD_HDR_RE.search(text or "")
    if not m:
        return None
    y = int(m.group("y"))
    if m.group("ann"):
        return f"{y}-12-31"
    month = int(m.group("m2") or m.group("m"))
    if not 1 <= month <= 12:
        return None
    day = int(m.group("d")) if m.group("d") else calendar.monthrange(y, month)[1]
    return f"{y}-{month:02d}-{day:02d}"


def _is_value(cell: str) -> bool:
    """A numeric (or "-") cell, ignoring citations."""
    d = CITE_RE.sub(lambda m: m.group(1), cell).strip()
    return d in DASHES or parse_number(d.rstrip("%")) is not None or bool(NUM_RE.search(d))


def column_periods(rows: list[list[str]]) -> tuple[int, list[str | None]]:
    """(number of header rows, period end per column). Header rows = leading rows without numeric cells
    (at most 3). A merged header cell spans to the right as empty cells, so a period carries over them."""
    if not rows:
        return 0, []
    n_hdr = 0
    for r in rows[:3]:
        if any(_is_value(c) for c in r[1:]):
            break
        n_hdr += 1
    ends: list[str | None] = [None] * len(rows[0])
    for r in rows[:max(n_hdr, 1)]:
        carry = None
        for j in range(1, min(len(r), len(ends))):
            e = period_end(r[j])
            if e:
                ends[j] = carry = e
            elif not r[j].strip() and carry and ends[j] is None:
                ends[j] = carry
            elif r[j].strip():
                carry = None
    return n_hdr, ends


def _norm_cell(s: str) -> str:
    return s.replace(",", "").replace(" ", "").strip()


def _table_cell_errors(o: dict, b: dict, sources: "Sources | None", err) -> None:
    """L09 / L10 for a table whose shape is unchanged (L05 reports shape changes)."""
    bid = b["id"]
    n_hdr, new_ends = column_periods(b["rows"])
    _, old_ends = column_periods(o["rows"])
    for i in range(n_hdr, len(b["rows"])):
        nr, orow = b["rows"][i], o["rows"][i]
        label = (nr[0] if nr else "")[:14]
        for j in range(1, min(len(nr), len(orow), len(new_ends), len(old_ends))):
            v, bv = nr[j].strip(), orow[j].strip()
            pe_new, pe_old = new_ends[j], old_ends[j]
            if pe_new and pe_old and pe_new != pe_old and _is_value(bv):
                # L10: the column now means another period, so the old number cannot simply stay.
                if v == PLACEHOLDER:
                    continue
                if CITE_ONLY_RE.match(v):
                    for _, src in CITE_RE.findall(v):
                        ends = sources.source_ends(src) if sources else None
                        if ends is not None and pe_new not in ends:
                            err("L10", bid, f"第{i}行“{label}”第{j}列：引用的期间 {'/'.join(sorted(ends))} 与列期间 {pe_new} 不一致（{src}）")
                    continue
                # reuse_base: same value as the base column that had this period (e.g. new 2023年末 <- old 2023年末)
                reuse = {_norm_cell(orow[k]) for k in range(1, min(len(orow), len(old_ends))) if old_ends[k] == pe_new}
                if reuse and _norm_cell(v) in reuse:
                    continue
                shown = v if len(v) <= 30 else v[:30] + "…"
                err("L10", bid, f"第{i}行“{label}”第{j}列（{pe_new}）：期间已变更，只能填来源标注、沿用原稿同期值或“{PLACEHOLDER}”，当前为“{shown}”")
                continue
            if v == bv:
                continue
            # L09 per cell: new uncited numbers must come from a citation (numbers moved within the row are fine)
            row_nums = {_norm_cell(x) for c in orow for x in NUM_RE.findall(CITE_RE.sub(lambda m: m.group(1), c))}
            for num in NUM_RE.findall(CITE_RE.sub(" ", v)):
                if _norm_cell(num) not in row_nums:
                    err("L09", bid, f"第{i}行“{label}”第{j}列：新写入的数字没有标注来源：{num}")


# ------------------------------------------------------------------ rules
def _block_text(b: dict) -> str:
    return "\n".join(" | ".join(r) for r in b["rows"]) if b["kind"] == "t" else b.get("text", "")


def _fingerprint(b: dict) -> str:
    return b["kind"] + "\x00" + _block_text(b)


def lint(base_md: str, new_md: str, scope_ids: set[str] | None, sources: Sources | None) -> list[dict]:
    """Compare an edited chapter against its base. scope_ids=None means the whole chapter is in scope."""
    errors: list[dict] = []

    def err(rule, bid, msg):
        errors.append({"rule": rule, "block_id": bid, "message": msg})

    base = [b for b in parse_md(base_md)]
    new = parse_md(new_md)
    for b in new:
        for rule, msg in b["errors"]:
            err(rule, b["id"], msg)
    base_by = {b["id"]: b for b in base}
    new_ids = [b["id"] for b in new if b["id"] in base_by]
    base_ids = [b["id"] for b in base]
    missing = [i for i in base_ids if i not in new_ids]
    for i in missing:
        err("L01", i, "原有块被删除（不允许删除，可改为空文本说明或在待补清单中说明）")
    if not missing and new_ids != base_ids:
        err("L01", None, "块顺序被调换")
    in_scope = (lambda i: True) if scope_ids is None else (lambda i: i in scope_ids)
    # new blocks must sit inside scope: previous original block must be in scope
    prev_orig = None
    for b in new:
        if b["id"] in base_by:
            prev_orig = b["id"]
            continue
        if b["id"] != "new" and not b["id"].startswith("_"):
            err("L02", b["id"], "新增块只能使用 <!-- b:new -->")
        if scope_ids is not None and (prev_orig is None or prev_orig not in scope_ids):
            err("L07", b["id"], "新增块不在任务范围内")
    for b in new:
        o = base_by.get(b["id"])
        if o is None:
            continue
        changed = _fingerprint(o) != _fingerprint(b)
        if not changed:
            continue
        if o["kind"] != b["kind"]:
            err("L04", b["id"], "块类型被修改")
            continue
        if not in_scope(b["id"]):
            err("L07", b["id"], "修改了任务范围以外的块")
        if o["kind"] == "x":
            err("L01", b["id"], "锁定块被修改")
        if o["kind"] == "h":
            err("L06", b["id"], "章节标题不允许修改")
        if o["kind"] == "t" and (len(o["rows"]) != len(b["rows"]) or
                                 (o["rows"] and b["rows"] and len(o["rows"][0]) != len(b["rows"][0]))):
            err("L05", b["id"], f"表格行列数改变：{len(o['rows'])}×{len(o['rows'][0]) if o['rows'] else 0} → "
                                f"{len(b['rows'])}×{len(b['rows'][0]) if b['rows'] else 0}")
        if Counter(TOKEN_RE.findall(_block_text(o))) != Counter(TOKEN_RE.findall(_block_text(b))):
            err("L03", b["id"], "受保护对象 {{obj:…}} 被修改或删除")
    for k, b in enumerate(new):
        text = _block_text(b)
        o = base_by.get(b["id"])
        if sources is not None and (o is None or _fingerprint(o) != _fingerprint(b)):
            context = " ".join(_block_text(x) for x in new[max(0, k - 2):k])     # "单位：万元" above a table
            _unit_errors(b, context, sources, err)
        # L08 guards against the agent merging many paragraphs into one block. Tables are excluded (their size
        # is fixed by L05) and an existing long paragraph may grow by at most 20%.
        if b["kind"] in ("p", "h") and (o is None or _fingerprint(o) != _fingerprint(b)):
            limit = max(5000, int(len(o["text"]) * 1.2)) if o else 5000
            if len(CITE_RE.sub(lambda m: m.group(1), text)) > limit:
                err("L08", b["id"], f"段落超过 {limit} 字")
        if o is not None and _fingerprint(o) == _fingerprint(b):
            continue
        for disp, src in CITE_RE.findall(text):
            if sources is None:
                continue
            value, state, ratio = sources.resolve(src)
            if value is None:
                err("L09", b["id"], f"来源不可用：{src}（{state}）")
            elif state == "nil":
                if disp.strip() not in DASHES and parse_number(disp) != 0:
                    err("L09", b["id"], f"来源为“-”（无金额），显示值应为“-”：{disp} vs {src}")
            elif not display_matches(disp, value, ratio,
                                     scaled=src.strip().endswith("*100") or sources.is_ratio_source(src)):
                err("L09", b["id"], f"数值与来源不一致：{disp} vs {src}")
        if b["kind"] == "t" and o is not None and o["kind"] == "t" and len(o["rows"]) == len(b["rows"]):
            _table_cell_errors(o, b, sources, err)    # tables: checked cell by cell (L09 + L10)
            continue
        # Paragraphs: any amount / ratio that is new compared with the base block must be cited.
        # Numbers that already existed in the base (e.g. reuse_base values that only moved) are allowed.
        old_nums = Counter(NUM_RE.findall(CITE_RE.sub(lambda m: m.group(1), _block_text(o)))) if o else Counter()
        new_plain = CITE_RE.sub(" ", text)
        for num, cnt in Counter(NUM_RE.findall(new_plain)).items():
            if cnt > old_nums.get(num, 0):
                err("L09", b["id"], f"新写入的数字没有标注来源：{num}")
    return errors


def check_report(md: str, report: dict | None) -> list[dict]:
    """R01: every block containing the placeholder must be explained in report.pending."""
    listed = {p.get("block_id") for p in (report or {}).get("pending", [])}
    return [{"rule": "R01", "block_id": b["id"], "message": f"含“{PLACEHOLDER}”但未列入 out/report.json 的 pending"}
            for b in parse_md(md) if PLACEHOLDER in _block_text(b) and b["id"] not in listed]


def citations(md: str) -> list[tuple[str, str, str]]:
    """(block_id, display, source) for every citation in a chapter."""
    out = []
    for b in parse_md(md):
        for disp, src in CITE_RE.findall(_block_text(b)):
            out.append((b["id"], disp, src))
    return out


def strip_citations(text: str) -> str:
    return CITE_RE.sub(lambda m: m.group(1), text)
