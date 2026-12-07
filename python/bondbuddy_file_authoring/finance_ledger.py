"""Read source statements and notes with explicit entity, units, periods and locations."""
from calendar import monthrange
from collections import defaultdict
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path
import re
from zipfile import ZipFile

from . import numfmt
from .check import package
from .finance_labels import account, compact, detect_format, normalize_label, rulepack, scope_of, statement_of, unit_of
from .word_patch import paragraph_text, paragraphs, q, xml


FINANCIAL_ROLES = {"audit", "financial", "interimFinancial"}
KEY_HEADERS = {"项目", "科目", "会计科目", "报表项目"}
CN_DATE = re.compile(r"(?<!\d)((?:19|20)[0-9]{2})年([0-9]{1,2})月([0-9]{1,2})日")
NUM_DATE = re.compile(r"(?<!\d)((?:19|20)[0-9]{2})([./-])([0-9]{1,2})\2([0-9]{1,2})(?!\d)")
PERIOD_FLOW = re.compile(r"((?:19|20)[0-9]{2})年(?:1月?[-–—~至])?(1[0-2]|0?[1-9])月")
YEAR_END = re.compile(r"((?:19|20)[0-9]{2})年(?:末|底|度|全年)")
PREPARER = re.compile(r"(?:编制单位|编报单位|单位名称)[:：]([^，,；;、]+)")
NUMBERED = re.compile(r"^(?:(?:附注|注释)\s*[0-9一二三四五六七八九十]+[.、：:\s]*|(?:[（(][0-9一二三四五六七八九十百]+[)）]|[0-9一二三四五六七八九十百]+[、.．])\s*)")


def explicit_end(value):
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    s = compact(value)
    cn, numeric = CN_DATE.search(s), NUM_DATE.search(s)
    if cn or numeric:
        parts = cn.groups() if cn else numeric.group(1, 3, 4)
        try:
            return date(*map(int, parts))
        except ValueError:
            return None
    if match := PERIOD_FLOW.search(s):
        year, month = map(int, match.groups())
        return date(year, month, monthrange(year, month)[1])
    if match := YEAR_END.search(s):
        return date(int(match[1]), 12, 31)
    if match := re.search(r"((?:19|20)[0-9]{2})年(第?一季度|上半年|半年度|前三季度|第三季度)", s):
        month = {"一季度": 3, "第一季度": 3, "上半年": 6, "半年度": 6, "前三季度": 9, "第三季度": 9}[match[2]]
        return date(int(match[1]), month, monthrange(int(match[1]), month)[1])
    return None


def column_period(label, report_end, statement):
    s = compact(label)
    is_point = statement == "balance_sheet"
    if not s:
        return None
    if re.search(r"本报告期|本季度|单季|第[一二三四]季度(?!末)|(?:4[-至]6|7[-至]9|10[-至]12)月", s):
        return None if is_point or report_end is None else (report_end, "quarter", False)
    explicit = explicit_end(s)
    if explicit:
        if explicit.day != monthrange(explicit.year, explicit.month)[1]:
            return None
        if is_point and ("1-" in s or "1至" in s or "累计" in s):
            return None
        return explicit, "point" if is_point else "flow", False
    if report_end is None:
        return None
    if is_point:
        if s in {"期末余额", "期末数", "期末金额", "期末", "本期期末"}:
            return report_end, "point", False
        if s in {"上年年末余额", "上年年末", "上年末", "年初余额", "期初余额", "年初数", "期初数"}:
            return date(report_end.year - 1, 12, 31), "point", s.startswith(("期初", "年初"))
    else:
        if s in {"本期金额", "本期发生额", "本年累计", "年初至报告期末", "本期累计", "本年累计数", "本期数"}:
            return report_end, "flow", False
        if s in {"上期金额", "上期发生额", "上年同期", "上年年初至报告期末", "上年同期数"}:
            previous = date(report_end.year - 1, report_end.month, monthrange(report_end.year - 1, report_end.month)[1])
            return previous, "flow", False
    return None


def cell_text(cell):
    return "\n".join(paragraph_text(p) for p in paragraphs(cell))


def safe_material(root, relative):
    if not isinstance(relative, str) or Path(relative).is_absolute():
        raise ValueError("MATERIAL_PATH_INVALID")
    path = (root / relative).resolve()
    if not path.is_relative_to(root.resolve()) or not path.is_file():
        raise ValueError("MATERIAL_PATH_INVALID")
    return path


def _plain(value):
    return str(value) if value is not None else ""


def _amount(raw):
    if isinstance(raw, (int, float, Decimal)) and not isinstance(raw, bool):
        val = Decimal(str(raw))
        return val if val.is_finite() else None
    parsed = numfmt.parse(_plain(raw))
    if parsed is None or parsed[0] != "DASH" and parsed[1].pct:
        return None
    return Decimal(0) if parsed[0] == "DASH" else parsed[0]


def _workbook_rows(path, display_places=None):
    from openpyxl import load_workbook
    with ZipFile(path) as z:
        if sum(item.file_size for item in z.infolist()) > 250_000_000:
            raise ValueError("FINANCE_WORKBOOK_TOO_LARGE")
    book = load_workbook(path, read_only=True, data_only=True, keep_links=False)
    try:
        for sheet in book:
            if sheet.sheet_state == "visible":
                if (sheet.max_row or 0) * (sheet.max_column or 0) > 2_000_000:
                    yield sheet.title, []
                else:
                    if display_places is None:
                        yield sheet.title, list(sheet.values)
                        continue
                    rows = []
                    for row in sheet.iter_rows():
                        rows.append(tuple(cell.value for cell in row))
                        for cell in row:
                            if isinstance(cell.value, (int, float, Decimal)) and not isinstance(cell.value, bool):
                                fmt = (cell.number_format or "").split(";")[0]
                                pattern = re.search(r"[0#][0#,]*(?:\.([0#]+))?", fmt)
                                if pattern:
                                    display_places[sheet.title, cell.coordinate] = len(pattern[1] or "")
                    yield sheet.title, rows
    finally:
        book.close()


def _read_statements(path, file_id, target_issuer, data, diagnostic_rows=None):
    from openpyxl.utils import get_column_letter
    display_places = {} if diagnostic_rows is not None else None
    sheets = list(_workbook_rows(path, display_places))
    form = detect_format(row[0] for _, rows in sheets for row in rows if row)
    if form:
        data["formats"].add(form)
    for title, rows in sheets:
        headers = [(r, c) for r, row in enumerate(rows[:18]) for c, value in enumerate(row)
                   if compact(value) in KEY_HEADERS]
        if not headers:
            data["unchecked"].append({"source": file_id, "sheet": title, "code": "STATEMENT_HEADER_MISSING"})
            continue
        h, keycol = headers[0]
        heading = [_plain(v) for row in rows[:h] for v in row if v is not None]
        names = {compact(m[1]) for v in heading if (m := PREPARER.search(compact(v)))}
        data["preparers"].update(names)
        statement = statement_of(title + (" " + _plain(rows[0][0]) if rows[0] else ""))
        scope = scope_of(title + " " + " ".join(heading[:2]))
        unit, error = unit_of(*heading, *[_plain(v) for v in rows[h]])
        dates = {d for v in heading if (d := explicit_end(v))}
        end = next(iter(dates)) if len(dates) == 1 else None
        reason = error or ("ISSUER_UNVERIFIED" if names != {target_issuer} else
                           "SCOPE_UNVERIFIED" if not scope else "STATEMENT_UNVERIFIED" if not statement else None)
        if reason:
            data["unchecked"].append({"source": file_id, "sheet": title, "code": reason})
            continue
        if end:
            data["main_periods"].add(end.isoformat())
        columns = [(c, p) for c, value in enumerate(rows[h]) if c > keycol and (p := column_period(value, end, statement))]
        parent_label = None
        statement_section = "main"
        for r, row in enumerate(rows[h + 1:], h + 1):
            if len(row) <= keycol or not (label := normalize_label(row[keycol])):
                continue
            raw_label = compact(row[keycol])
            if statement == "cash_flow" and "补充资料" in raw_label:
                statement_section = "supplement"
            match = account(label, form, statement)
            for col, (cutoff, kind, opening) in columns:
                if col >= len(row) or (value := _amount(row[col])) is None:
                    continue
                coord = get_column_letter(col + 1) + str(r + 1)
                loc = f"{file_id}/{title}/{coord}"
                if diagnostic_rows is not None:
                    diagnostic_rows[loc] = {"statement_section": statement_section, "parent_label": parent_label,
                                            "display_places": display_places.get((title, coord))}
                data["records"].append({
                    "source": "xlsx", "material": file_id, "sheet": title, "cell": coord,
                    "loc": loc, "label": label, "account": match[0] if match else None,
                    "format": form, "statement": statement, "scope": scope, "issuer": target_issuer,
                    "unit": unit, "period": cutoff.isoformat(), "kind": kind, "opening": opening,
                    "period_start": None if kind == "point" else date(cutoff.year, (cutoff.month - 1) // 3 * 3 + 1 if kind == "quarter" else 1, 1).isoformat(),
                    "value": str(value), "value_yuan": str(numfmt.convert(value, unit, "元")), "restated": False})
            if not raw_label.startswith("其中"):
                parent_label = raw_label


def _read_notes(path, file_id, target_issuer, data):
    body = xml(package(path)["word/document.xml"]).find(q("body"))
    header = [paragraph_text(p) for p in list(body)[:30] if p.tag == q("p")]
    header_keys = [compact(v) for v in header]
    for v in header_keys:
        issuer = re.fullmatch(r"(.{2,70}(?:有限公司|股份公司|集团公司))(?:财务报表附注|财务报告附注)?", v)
        if issuer:
            data["preparers"].add(issuer[1])
    front = []
    for v in header_keys:
        if NUMBERED.match(v): break
        front.append(v)
    title_periods = []
    for v in front:
        title = re.fullmatch(r"(.{2,85}?(?:有限公司|股份公司|集团公司))((?:19|20)[0-9]{2}.{0,42}?)?(?:财务报表|财务报告)附注",v)
        if title:
            data["preparers"].add(title[1])
            if title[2] and (end:=explicit_end(title[2])):
                title_periods.append(end)
    confirmed = target_issuer in {m[1] for v in front if (m:=re.fullmatch(
        r"(.+?(?:有限公司|股份公司|集团公司))(?:(?:19|20)[0-9]{2}.{0,42}?)?(?:财务报表|财务报告)附注",v))} or any(v in {target_issuer, target_issuer + "财务报表附注", target_issuer + "财务报告附注"} or
                    (m := PREPARER.fullmatch(v)) and compact(m[1]) == target_issuer for v in header_keys)
    dates = set(title_periods) | {d for v in front if (d := explicit_end(v))}
    report_end = next(iter(dates)) if len(dates) == 1 else None
    # The note can define units and relative periods at the start of its
    # financial-statement section, well after the cover and accounting policies.
    declarations = [compact(paragraph_text(p)) for p in body if p.tag == q("p") and
                    re.search(r"除(?:非|另有|特别|特殊)|金额单位均", paragraph_text(p))]
    global_units = {unit for declaration in declarations
                    if re.search(r"除.{0,12}外|金额单位均", declaration)
                    and (unit := unit_of(declaration.replace("均为","为"))[0])}
    flow_definitions = set()
    for declaration in declarations:
        for label in re.finditer(r"[“「\x22]本期[”」\x22](?:是?指|为)([^，。；,;]{2,36})",declaration):
            cutoff=explicit_end(label[1])
            if cutoff:
                flow_definitions.add(cutoff.isoformat())
    conflict = bool(report_end and flow_definitions.difference({report_end.isoformat()}))
    if confirmed:
        data["preparers"].add(target_issuer)
    scope, account_heading, recent = None, "", []
    for index, node in enumerate(body):
        if node.tag == q("p"):
            value = paragraph_text(node).strip()
            if value:
                recent = (recent + [value])[-3:]
                if NUMBERED.match(value) and len(value) <= 80:
                    account_heading = NUMBERED.sub("", value)
                    if "报表项目" in value or "财务报表附注" in value or "财务报表主要项目" in value:
                        scope = scope_of(value) or scope
            continue
        if node.tag != q("tbl"):
            continue
        rows = [[cell_text(c) for c in r.findall(q("tc"))] for r in node.findall(q("tr"))]
        if not rows:
            continue
        caption = " ".join(recent)
        unit, error = unit_of(*recent, *rows[0])
        if not unit and error == "UNIT_MISSING" and len(global_units) == 1:
            unit, error = next(iter(global_units)), None
        table_scope = scope_of(caption) or scope
        subtypes = [k for k, v in rulepack("notes").items() if any(a == compact(account_heading) or a == compact(s)
                    for a in v["caption"] for s in recent)]
        table = {"source": "docx_table", "material": file_id, "loc": f"{file_id}/t/{index}",
                 "caption": caption, "account": account_heading, "scope": table_scope, "unit": unit,
                 "period": report_end.isoformat() if report_end else None, "issuer_verified": confirmed,
                 "period_conflict": conflict,"declared_flow_periods":sorted(flow_definitions),
                 "types": subtypes, "rows": rows}
        data["notes"].append(table)
        if error or not confirmed or not report_end or not table_scope:
            data["unchecked"].append({"loc": table["loc"], "code": error or "NOTE_CONTEXT_UNVERIFIED"})
        recent = []


def build_ledger(root, input_json, *, diagnostic_rows=None):
    from .direct_evidence import amount_notes
    target = compact((input_json.get("target") or {}).get("issuer_name"))
    data = {"version": "direct-ledger-v1", "records": [], "notes": [], "preparers": set(),
            "main_periods": set(), "formats": set(), "unchecked": []}
    for material in input_json.get("materials", ()):
        if material.get("role") not in FINANCIAL_ROLES or material.get("editing_baseline"):
            continue
        path = safe_material(root, material["path"])
        file_id = path.stem
        if path.suffix.lower() == ".xlsx":
            _read_statements(path, file_id, target, data, diagnostic_rows)
        elif path.suffix.lower() == ".docx":
            _read_notes(path, file_id, target, data)
        else:
            data["unchecked"].append({"source": file_id, "code": "HOST_CANNOT_VERIFY_" + path.suffix[1:].upper()})
    balances = defaultdict(list)
    for record in data["records"]:
        if record["kind"] == "point":
            balances[(record["material"], record["sheet"], record["label"], record["period"])].append(record)
    for rows in balances.values():
        if any(r["opening"] for r in rows) and len({Decimal(r["value_yuan"]) for r in rows}) > 1:
            for r in rows:
                r["restated"] = True
    for key in ("preparers", "main_periods", "formats"):
        data[key] = sorted(data[key])
    note_records = []
    for note in data["notes"]:
        rows = list(amount_notes(note))
        if note["period_conflict"]:
            # A matching total binds only its own column in this table. It
            # cannot establish the remaining note or its comparative column.
            eligible = [r for r in data["records"] if r["scope"]==note["scope"] and
                        r["label"]==normalize_label(note["account"]) and not r["restated"] and not r["opening"]]
            accepted = {}
            for row in rows:
                if row["label"] not in {"合计","总计"} or not row["unit"] or not row["issuer_verified"]:
                    continue
                value = numfmt.convert(Decimal(row["value"]),row["unit"],"元")
                matches = [r for r in eligible if r["value_yuan"] is not None and
                           Decimal(r["value_yuan"])==value and value!=0]
                if len(matches)==1 and matches[0]["period"]==note["period"] and row["column"] in {
                        "本期金额","本期发生额","期末余额","期末数","本期数"}:
                    accepted[row["column"]] = matches[0]
            for row in rows:
                anchor = accepted.get(row["column"])
                if anchor and not row["period"]:
                    row.update(period=anchor["period"],kind=anchor["kind"],period_source=anchor["loc"])
            data["unchecked"].append({"loc":note["loc"],"code":"NOTE_RELATIVE_PERIOD_CONFLICT"})
        note_records.extend(rows)
    data["note_records"] = note_records
    return data
