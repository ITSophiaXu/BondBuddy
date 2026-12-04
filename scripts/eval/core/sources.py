"""Index financial attachments by scope, period, account and reproducible source location.

The line-item lookup uses only dated evidence. The expected-changes value search
also includes comparative columns and disclosed amounts in financial notes.
"""
import calendar
import hashlib
import io
import json
import os
import posixpath
import re
import shutil
import subprocess
import unicodedata
import zipfile
from collections import Counter, defaultdict
from datetime import date, timedelta
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP, localcontext
from pathlib import Path
from xml.etree import ElementTree as ET


S = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
R = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}"
W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
MONEY = {"CNY": 0, "CNY_10K": 4, "CNY_100M": 8}
UNITS = {"元": "CNY", "万元": "CNY_10K", "亿元": "CNY_100M", "%": "PERCENT", "倍": "TIMES"}
STATEMENTS = {"balance_sheet": ("资产负债表", "财务状况表"), "income_statement": ("利润表", "损益表"),
              "cash_flow": ("现金流量表",)}
LABELS = {
    "total_assets": ("资产总计", "资产合计", "资产总额"),
    "total_liabilities": ("负债合计", "负债总额", "负债总计"),
    "net_assets": ("所有者权益合计", "股东权益合计", "所有者权益总计", "净资产"),
    "net_profit": ("净利润", "净利润总额"),
    "operating_cash_flow": ("经营活动产生的现金流量净额", "经营活动现金流量净额"),
    "nonoperating_expenses": ("营业外支出",), "bonds_payable": ("应付债券",),
    "deferred_income": ("递延收益",), "sales_expenses": ("销售费用",),
    "administrative_expenses": ("管理费用",), "finance_expenses": ("财务费用",),
    "investment_income": ("投资收益",), "operating_revenue": ("营业收入",),
    "profit_attributable_to_parent": ("归属于母公司所有者的净利润", "归属于母公司股东的净利润", "归属于母公司净利润"),
    "current_assets": ("流动资产合计", "流动资产总计"), "current_liabilities": ("流动负债合计", "流动负债总计"),
    "noncurrent_liabilities": ("非流动负债合计", "非流动负债总计"), "inventory": ("存货",),
    "operating_cost": ("营业成本",), "prepayments": ("预付款项", "预付账款"),
    "other_current_assets": ("其他流动资产",), "total_profit": ("利润总额",),
    "expensed_interest": ("计入财务费用的利息支出", "费用化利息支出"), "capitalized_interest": ("资本化利息", "资本化利息支出"),
    "depreciation": ("折旧", "折旧费", "固定资产折旧"), "amortization": ("摊销", "摊销费"),
}
UNIT_HEADER = re.compile(r"(?:金额单位|单位|币种)[:;为(]*(?:人民币)?(亿元|万元|元)|人民币(亿元|万元|元)")
CURRENCY_HEADER = re.compile(r"币种|幣種|币别|貨幣種類|货币种类|记账本位币|CURRENCY",re.I)
OTHER_CURRENCY = re.compile(
    r"美元|美金|美[圓圆]|美分|港[元币幣圆圓]|欧[元币]|歐元|日[元圆圓]|英镑|英鎊|澳[元币]|"
    r"加[元币]|新加坡[元币]|新[台臺][币幣]|韩[元币]|韓元|瑞士法郎|卢布|盧布|印度卢比|泰铢|"
    r"(?<![A-Z])(?:USD|HKD|EUR|JPY|GBP|AUD|CAD|CHF|SGD|KRW|TWD|RUB|THB|INR|NZD)(?![A-Z])|[€£$]",re.I)
NUMBER = re.compile(r"[+-]?(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?(?:[Ee][+-]?\d+)?")
DATE = re.compile(r"(?<!\d)(\d{4})(?:年|[-./])(\d{1,2})(?:月|[-./])(\d{1,2})(?:日)?(?!\d)")
MONTHS = re.compile(r"(?<!\d)(\d{4})年(\d{1,2})月?[-—–~至](\d{1,2})月")
CURRENT = re.compile(r"^(?:期末(?:余额|数|金额)?|本期(?:发生额|金额|数|余额|累计)?|本年(?:金额|累计(?:金额|数)?)?|年末余额)$")
OTHER = re.compile(r"年初|期初|上期|去年|上年|同期|期首")
DECLARATION = re.compile(r"^(?:编制单位|编报单位|单位名称|编制企业)[:：]?")
INDEX_HEADER = re.compile(r"^(?:项目|科目(?:名称)?|指标(?:名称)?|行次|附注.*)$")


def compact(value):
    return re.sub(r"\s+", "", unicodedata.normalize("NFKC", "" if value is None else str(value)))


def account(value):
    """Strip formatting and printed debit/credit explanations, never a qualifying account prefix."""
    label = compact(value).strip(":|")
    label = re.sub(r"^(?:(?:[一二三四五六七八九十百\d]+[、,.．:)]|\([一二三四五六七八九十\d]+\))\s*)+", "", label)
    label = re.sub(r"^(?:其中|加|减)[:,]", "", label)
    label = label.replace("(或股东权益)", "").replace("(股东权益)", "").replace("(或所有者权益)", "")
    label = re.sub(r"[（(](?:亏损|损失|净亏损|收益|净损失|净收益|减少|支出|费用|收入|以[负“-]|损益).*", "", label).rstrip(":")
    for head in ("投资收益","净利润","利润总额","归属于母公司所有者的净利润","归属于母公司股东的净利润"):
        if label.startswith(head) and label[len(head):].startswith(("(","[","净亏损以","损失以","亏损以")):
            return head
    return label


_OCR_NAMES = sorted({name for names in LABELS.values() for name in names} |
                    {"营业总收入", "营业总成本", "归属母公司股东的净利润", "归属母公司所有者的净利润"},key=len,reverse=True)


def _ocr_account(raw):
    # Chinese annual-report fonts often turn a bracket into 《, 〈 or an ASCII
    # angle, and turn the ruled left margin into a bar. Keep issuers' qualifying
    # words intact, especially 非, 其他, 少数股东 and 对联营企业.
    text = compact(raw).translate(str.maketrans({"《":"(", "〈":"(", "<":"(", "》":")", "〉":")", ">":")", ";":":"}))
    text = text.strip("|丨[]“”‘’。 ")
    text = re.sub(r"^.{0,1}(?=(?:其中|加|减)[:,])","",text)
    text = re.sub(r"^[^\u3400-\u9fff]{0,3}(?=[一二三四五六七八九十]+[、,.])","",text)
    text = re.sub(r"^(?:[lI](?=[.,])|\d+(?=归属))","",text).lstrip(".,")
    text = account(text)
    for label in _OCR_NAMES:
        if text.startswith(label) and re.fullmatch(r"[a-zA-Z\\|/_.,:;#'’”\]\[()\d-]*",text[len(label):]):
            return label
    if re.fullmatch(r"归属(?:于)?母公司(?:股东|所有者)?的?净利润",text):
        return "归属于母公司所有者的净利润"
    return text


def number(text):
    value = compact(text).replace("−", "-")
    if value in ("零", "-", "—"):
        return "0"
    if value.startswith("(") and value.endswith(")"):
        value = "-" + value[1:-1]
    if not NUMBER.fullmatch(value):
        return None
    try:
        decimal = Decimal(value.replace(",", ""))
        if not decimal.is_finite() or abs(decimal.adjusted()) > 300:
            return None
        return format(decimal, "f")
    except InvalidOperation:
        return None


def monetary_unit(cells):
    cells = list(cells)
    if not _domestic_currency(cells):
        return None
    values = _units(cells)
    return next(iter(values)) if len(values) == 1 else None


def _units(cells):
    return {UNITS[a or b] for cell in cells for a,b in UNIT_HEADER.findall(compact(cell))}


def _domestic_currency(cells):
    """A denomination such as 万元 cannot override a foreign or unknown currency declaration."""
    cells = [compact(v) for v in cells]
    for i, text in enumerate(cells):
        declaration = CURRENCY_HEADER.search(text)
        if declaration:
            currency = text[declaration.end():].lstrip(":;为(=")
            if not currency and i+1<len(cells):
                currency = cells[i+1]
            domestic = re.match(r"(?:人民币|人民幣|RMB|CNY|￥|¥)",currency,re.I)
            if not domestic:
                return False
            if OTHER_CURRENCY.search(currency):
                return False
            tail = currency[domestic.end():].lstrip("元)")
            if re.match(r"[、,/和及与+]",tail) and not re.match(
                    r"[、,/和及与+]+(?:人民币|人民幣|RMB|CNY|金额单位|计量单位|单位|编制|日期)",tail,re.I):
                return False
        if ("单位" in text or "單位" in text or re.fullmatch(OTHER_CURRENCY,text)) and OTHER_CURRENCY.search(text):
            return False
    return True


def period(text, statement=None):
    text = compact(text)
    try:
        days = list(DATE.finditer(text))
        if len(days)>=2:
            if len(days)!=2 or not re.fullmatch(r"至|到|[-—–~]",text[days[0].end():days[1].start()]):
                return None
            start,end = [date(*map(int,m.groups())) for m in days]
            return {"start":start.isoformat(),"end":end.isoformat()} if start<=end else None
        year_months = MONTHS.search(text)
        if year_months:
            year, start, end = map(int, year_months.groups())
            if not 1 <= start <= end <= 12:
                return None
            return {"start": date(year, start, 1).isoformat(),
                    "end": date(year, end, calendar.monthrange(year, end)[1]).isoformat()}
        full = days[0] if days else None
        if full:
            if re.match(r"(?:至|到|[-—–~])",text[full.end():]):
                return None
            return {"end": date(*map(int, full.groups())).isoformat()}
        m = re.fullmatch(r"(\d{4})年(\d{1,2})月(?:末)?", text)
        if m and (statement == "balance_sheet" or text.endswith("月末")):
            y, end = map(int, m.groups())
            return {"end": date(y, end, calendar.monthrange(y, end)[1]).isoformat()}
        m = re.fullmatch(r"(\d{4})年(?:度|末)?", text)
        if m:
            y = int(m[1])
            return {"end": date(y, 12, 31).isoformat(), **(
                {"start": date(y, 1, 1).isoformat()} if statement != "balance_sheet" else {})}
        m = re.fullmatch(r"(\d{4})年(上半年|第一季度|前三季度|一季度)", text)
        if m:
            y, mth = int(m[1]), {"上半年":6, "第一季度":3, "前三季度":9, "一季度":3}[m[2]]
            return {"start": date(y, 1, 1).isoformat(), "end": date(y, mth, calendar.monthrange(y, mth)[1]).isoformat()}
    except (ValueError, OverflowError):
        return None
    return None


def statement_kind(text):
    if text in STATEMENTS:
        return text
    if text == "cash_flow_statement":
        return "cash_flow"
    labels = [kind for kind, terms in STATEMENTS.items() if any(t in compact(text) for t in terms)]
    return labels[0] if len(labels) == 1 else None


def scope_of(text):
    text = compact(text)
    scopes = [key for key, terms in (("consolidated", ("合并",)), ("parent", ("母公司", "本部", "单体", "个别")))
              if any(t in text for t in terms)]
    return scopes[0] if len(scopes) == 1 else None


class SourceIndex:
    def __init__(self, cutoff):
        self.cutoff = date.fromisoformat(cutoff).isoformat()
        self._locations = {}
        self._accounts = defaultdict(list)
        self._values = defaultdict(set)
        self._rounded = {}
        self.coverage = {}
        self._documents = {}
        self._corpora = {}

    def absence_evidence(self, aliases):
        labels = (aliases,) if isinstance(aliases,str) else tuple(aliases or ())
        labels = [compact(a) for a in labels if compact(a)]
        if not labels or not self._documents:
            return None
        for sha,path in self._documents.items():
            if sha not in self._corpora:
                data = path.read_bytes()
                if hashlib.sha256(data).hexdigest()!=sha:
                    raise ValueError("SOURCE_HASH_MISMATCH")
                self._corpora[sha] = _complete_text(data)
            corpus = self._corpora[sha]
            if corpus is None or any(label in corpus for label in labels):
                return None
        return {sha:"全部财务材料中可检索的工作表单元格或 Word 故事正文已按本组科目及别名查无匹配。"
                for sha in self._documents}

    def add_value(self, value, unit):
        if value is not None and unit:
            self._values[unit].add(Decimal(value))

    def add(self, source):
        self.add_value(source["value"], source["unit"])
        if source["period"]["end"] != self.cutoff:
            return
        key = source["material_sha256"], source["locator"]
        if key in self._locations:
            return
        self._locations[key] = source
        self._accounts[(source["scope"], account(source["label"]))].append(source)

    def lookup(self, scope, metric, aliases=(), statement=None):
        name = metric.rsplit(".", 1)[-1]
        aliases = (aliases,) if isinstance(aliases, str) else aliases
        labels = {account(x) for x in (name, *LABELS.get(name, ()), *(aliases or ()))}
        kind = "equity_changes" if statement in ("equity_changes","所有者权益变动表","股东权益变动表") else statement_kind(statement)
        if statement and not kind and statement not in ("notes", "附注"):
            return []
        found = [s for lab in sorted(labels) for s in self._accounts.get((scope, lab), ())
                 if not statement or s["statement"] == (kind or "notes") or (kind and s.get("for_statement") == kind)]
        results = sorted(found, key=lambda x: (x["material_sha256"], x["locator"]))
        return [dict(s, grade="B" if len(results) > 1 else s["grade"]) for s in results]

    def by_locator(self, material_sha256, locator):
        hit = self._locations.get((material_sha256, locator))
        return dict(hit) if hit else None

    def contains(self, value, unit, decimal_places):
        if unit not in {*MONEY, "PERCENT", "TIMES"} or type(decimal_places) is not int or not 0 <= decimal_places <= 100:
            return False
        raw = number(value)
        if raw is None:
            return False
        key = unit, decimal_places
        if key not in self._rounded:
            quantum = Decimal(1).scaleb(-decimal_places)
            rounded = set()
            with localcontext() as context:
                context.prec = 650
                for src_unit, values in self._values.items():
                    if src_unit == unit:
                        shift = 0
                    elif src_unit in MONEY and unit in MONEY:
                        shift = MONEY[src_unit] - MONEY[unit]
                    else:
                        continue
                    rounded.update(v.scaleb(shift).quantize(quantum, rounding=ROUND_HALF_UP) for v in values)
            self._rounded[key] = rounded
        return Decimal(raw) in self._rounded[key]


def _rich_text(node, ns):
    if node is None:
        return ""
    # Phonetic annotations in sharedStrings are separate metadata.
    return "".join(x.text or "" for x in node.iter(ns + "t")) if ns != S else "".join(
        x.text or "" for path in (S + "t", S + "r/" + S + "t") for x in node.findall(path))


def _workbook(data, include_layout=False):
    with zipfile.ZipFile(io.BytesIO(data)) as book:
        root = ET.fromstring(book.read("xl/workbook.xml"))
        relations = {r.get("Id"): r.get("Target") for r in ET.fromstring(book.read("xl/_rels/workbook.xml.rels"))
                     if r.get("TargetMode") != "External"}
        strings = []
        if "xl/sharedStrings.xml" in book.namelist():
            strings = [_rich_text(node, S) for node in ET.fromstring(book.read("xl/sharedStrings.xml")).findall(S+"si")]
        style_dates, style_pct = set(), set()
        if "xl/styles.xml" in book.namelist():
            styles = ET.fromstring(book.read("xl/styles.xml"))
            custom = {int(f.get("numFmtId")): f.get("formatCode", "") for f in styles.findall(S+"numFmts/"+S+"numFmt")}
            for idx, xf in enumerate(styles.findall(S+"cellXfs/"+S+"xf")):
                fmt = int(xf.get("numFmtId") or "0")
                code = re.sub(r'"[^"]*"|\\.|\[[^]]*\]', "", custom.get(fmt, "")).lower()
                if fmt in {*range(14, 23), *range(27, 37), *range(50, 59)} or ("y" in code and ("d" in code or "m" in code)):
                    style_dates.add(idx)
                if fmt in (9,10) or "%" in code:
                    style_pct.add(idx)
        props = root.find(S+"workbookPr")
        epoch = date(1904,1,1) if props is not None and props.get("date1904") in ("1","true") else date(1899,12,30)
        for sheet in root.findall(S+"sheets/"+S+"sheet"):
            if sheet.get("state", "visible") != "visible":
                continue
            target = relations.get(sheet.get(R+"id"))
            if not target:
                continue
            path = target.lstrip("/") if target.startswith("/") else posixpath.normpath(posixpath.join("xl",target))
            root_sheet = ET.fromstring(book.read(path))
            rows, percentages, errors = [], set(), {}
            for row in root_sheet.findall(S+"sheetData/"+S+"row"):
                cells = {}
                for c in row.findall(S+"c"):
                    address = c.get("r", "")
                    match = re.fullmatch(r"([A-Z]+)([1-9]\d*)", address)
                    if not match:
                        continue
                    col, row_num = match[1], int(match[2])
                    raw = c.findtext(S+"v")
                    typ = c.get("t","n")
                    style = int(c.get("s") or "0")
                    if typ == "e" and raw:
                        errors[address] = raw
                    if typ == "s" and raw and raw.isdigit() and int(raw) < len(strings):
                        raw = strings[int(raw)]
                    elif typ == "inlineStr":
                        raw = _rich_text(c.find(S+"is"), S)
                    elif typ in ("b","e") or (typ == "s") or not raw:
                        continue
                    elif typ == "n" and style in style_dates:
                        try:
                            raw = (epoch + timedelta(days=int(Decimal(raw)))).isoformat()
                        except (InvalidOperation, ValueError, OverflowError):
                            continue
                    elif typ == "n" and style in style_pct:
                        decimal = number(raw)
                        if decimal is not None:
                            raw = format(Decimal(decimal).scaleb(2), "f")
                            percentages.add((row_num,col))
                    if raw is not None and raw.strip():
                        cells[col] = raw
                if cells:
                    rows.append((row_num,cells))
            if include_layout:
                spans = {}
                for merge in root_sheet.findall(S+"mergeCells/"+S+"mergeCell"):
                    bounds = re.fullmatch(r"([A-Z]+)(\d+):([A-Z]+)(\d+)",merge.get("ref",""))
                    if bounds:
                        col, row, end_col, _ = bounds.groups()
                        spans[(int(row),col)] = _colnum(end_col)
                yield sheet.get("name"), rows, percentages, spans, errors
            else:
                yield sheet.get("name"), rows, percentages


def _colnum(code):
    total = 0
    for letter in code:
        total = total * 26 + ord(letter) - 64
    return total


def _table_meta(sheet, rows):
    meta = {"sheet":sheet, "scope":None, "statement":None, "entity":None, "unit":None, "columns":{}}
    for i, (_, cells) in enumerate(rows[:16]):
        values = [compact(v) for v in cells.values()]
        time_columns = {c: compact(v) for c,v in cells.items() if period(v) or CURRENT.fullmatch(compact(v)) or OTHER.search(compact(v))}
        headers = [x for x in values if INDEX_HEADER.fullmatch(x)]
        if not time_columns or not (headers or len(time_columns) >= 2):
            continue
        pre = [compact(v) for _, row in rows[:i] for v in row.values()]
        titles = [t for t in pre if statement_kind(t) and len(t) <= 35]
        kinds = {statement_kind(t) for t in titles}
        kind = next(iter(kinds)) if len(kinds) == 1 else None
        scopes = {scope_of(t) for t in titles if scope_of(t)}
        scope = next(iter(scopes)) if len(scopes)==1 else None
        for j, value in enumerate(pre):
            if DECLARATION.match(value):
                tail = DECLARATION.sub("",value)
                if not tail and j+1 < len(pre):
                    tail = pre[j+1]
                if tail and not (monetary_unit([tail]) or period(tail, kind)):
                    meta["entity"] = tail
                    break
        unit = monetary_unit(pre + values)
        header_dates = {json.dumps(p, sort_keys=True) for v in pre if (p := period(v,kind))}
        at_date = json.loads(next(iter(header_dates))) if len(header_dates)==1 else None
        columns = {}
        for col, text in time_columns.items():
            p = period(text,kind)
            if not p and CURRENT.fullmatch(text):
                p = at_date
            if p is not None or not INDEX_HEADER.fullmatch(text):
                columns[col] = p
        first = min((_colnum(c) for c in columns),default=10000)
        labs = [c for c,v in cells.items() if _colnum(c)<first and re.fullmatch("项目|科目(?:名称)?|指标(?:名称)?",compact(v))]
        meta.update(scope=scope,statement=kind,unit=unit,columns=columns,currency_ok=_domestic_currency(pre+values),title="".join(titles),
                    header=i,label_col=labs[0] if len(labs)==1 else "A")
        return meta
    return meta


def _cell_amount(raw, fallback):
    text = compact(raw)
    explicit = re.search(r"(亿元|万元|元|%|倍)$", text)
    return (number(text[:explicit.start()]), UNITS[explicit[1]]) if explicit else (number(text), fallback)


def _index_table(index, sha, meta, rows, percentages, extraction):
    unit, kind = meta["unit"], meta["statement"]
    column_scopes = meta.get("column_scopes", {})
    count = 0
    for row_no, row in rows[meta.get("header",len(rows))+1:]:
        label = row.get(meta["label_col"], "")
        if not label or not re.search(r"[\u3400-\u9fffA-Za-z]",label):
            continue
        for col, bound in meta["columns"].items():
            val, u = _cell_amount(row.get(col), "PERCENT" if (row_no,col) in percentages else unit)
            if u in MONEY and not meta.get("currency_ok",True):
                continue
            index.add_value(val,u)
            scope = column_scopes.get(col, meta["scope"])
            if val is None or not u or not scope or not kind or not bound or not meta["entity"]:
                continue
            if kind not in ("balance_sheet","notes") and bound.get("start") != bound["end"][:4]+"-01-01":
                continue
            if kind == "balance_sheet" and "start" in bound:
                continue
            sheet, address = meta["sheet"], f"{col}{row_no}"
            index.add({"material_sha256":sha, "locator":f"{sheet}!{address}", "sheet":sheet, "cell":address,
                       "value":val,"unit":u,"scope":scope,"statement":kind,"label":label,"period":bound,
                       "entity":meta["entity"],"grade":"A","extraction":extraction})
            count += int(bound["end"] == index.cutoff)
    return count


EQUITY_TITLE = re.compile(r"(?:合并|母公司|公司本部|本部|单体|个别)?(?:所有者权益|股东权益)"
                          r"(?:\(或(?:股东权益|所有者权益)\))?变动表(?:\(续\)|续)?")
EQUITY_CLOSING = re.compile(r"(?:本年年末|本期期末|本年期末|本期末|本年末|期末)余额")
EQUITY_TOTAL = {"所有者权益合计","股东权益合计","所有者权益总计","股东权益总计"}


def _equity_error_rows(sha, meta, rows, error_cells, cutoff):
    problems = []
    if meta["statement"] != "balance_sheet" or not error_cells:
        return problems
    for row_no, row in rows:
        if account(row.get(meta["label_col"])) not in EQUITY_TOTAL:
            continue
        for col, bound in meta["columns"].items():
            address = f"{col}{row_no}"
            if address in error_cells and bound == {"end": cutoff}:
                problems.append({"material_sha256":sha, "locator":f"{meta['sheet']}!{address}", "cell":address,
                                 "scope":meta["scope"], "entity":meta["entity"], "excel_error":error_cells[address]})
    return problems


def _amount_check(method, value, total, locators):
    cent = Decimal("0.01")
    return {"method":method, "source_locators":locators, "raw_equal":value == total,
            "cny_cent_equal":value.quantize(cent,rounding=ROUND_HALF_UP) == total.quantize(cent,rounding=ROUND_HALF_UP)}


def _equity_cross_checks(index, source, owners, minority, row):
    checks = []
    def comparable(metric):
        hits = index.lookup(source["scope"],metric,statement="balance_sheet")
        return [s for s in hits if s["material_sha256"]==source["material_sha256"] and
                s["entity"]==source["entity"] and s["period"]==source["period"] and s["unit"] in MONEY]
    with localcontext() as ctx:
        ctx.prec = 100
        scale = MONEY[source["unit"]]
        value = Decimal(source["value"]).scaleb(scale)
        assets, liabilities = comparable("total_assets"), comparable("total_liabilities")
        if len(assets)==1 and len(liabilities)==1:
            a,b = assets[0],liabilities[0]
            calculated = Decimal(a["value"]).scaleb(MONEY[a["unit"]]) - Decimal(b["value"]).scaleb(MONEY[b["unit"]])
            checks.append(_amount_check("assets_less_liabilities",value,calculated,[a["locator"],b["locator"]]))
        if len(owners)==1 and len(minority)==1:
            left,right = owners[0],minority[0]
            a,b = number(row.get(left)),number(row.get(right))
            if a is not None and b is not None:
                calculated = (Decimal(a)+Decimal(b)).scaleb(scale)
                cells = [f"{source['sheet']}!{col}{source['row']}" for col in (left,right)]
                checks.append(_amount_check("owners_plus_minority",value,calculated,cells))
    return checks


def _equity_panel(index, sha, sheet, rows, spans, errors, title, label_col, last_col, head_index):
    """Bind the time band above this total column to the closing row of this panel."""
    first = _colnum(label_col)
    def in_panel(col):
        return first <= _colnum(col) <= last_col
    upper = [(n,c,compact(t)) for n,row in rows[:head_index] for c,t in row.items() if in_panel(c)]
    preparers = set()
    for i,(_,_,v) in enumerate(upper):
        if DECLARATION.match(v):
            name = DECLARATION.sub("",v) or (upper[i+1][2] if i+1<len(upper) and upper[i+1][0]==upper[i][0] else "")
            if name and not (monetary_unit([name]) or period(name) or DECLARATION.match(name)):
                preparers.add(name)
    heading = [v for _,_,v in upper]
    unit, scope = monetary_unit(heading), scope_of(title)
    if len(preparers)!=1 or not scope or unit not in MONEY:
        return 0
    entity, = preparers
    caption_dates = {p["end"] for t in heading if (p:=period(t))}
    if caption_dates and caption_dates!={index.cutoff}:
        return 0
    header_num, header = rows[head_index]
    bands = [(col,compact(t)) for col,t in header.items() if in_panel(col) and _colnum(col)>first
             and (period(t) or CURRENT.fullmatch(compact(t)) or OTHER.search(compact(t)))]
    # Subheadings can span several rows. Once the first numbered balance
    # row starts, the rest of the table is data.
    subheaders = []
    for rn,row in rows[head_index+1:]:
        if compact(row.get(label_col)):
            break
        subheaders.extend((rn,col,account(v)) for col,v in row.items() if in_panel(col))
    owners_group = [(rn,col) for rn,col,lab in subheaders if lab.startswith(("归属于母公司","归属母公司"))]
    def in_owners_group(col):
        return any(_colnum(start)<=_colnum(col)<=spans.get((rn,start),_colnum(start)) for rn,start in owners_group)
    owners = [col for _,col,lab in subheaders if lab in ("小计","合计") and in_owners_group(col)]
    minority = [col for _,col,lab in subheaders if lab in ("少数股东权益","少数股东权益合计")]
    count = 0
    for total_rn, total_col, total_label in subheaders:
        if total_label not in EQUITY_TOTAL or in_owners_group(total_col):
            continue
        covering = [(col,t) for col,t in bands if _colnum(col)<=_colnum(total_col)<=
                    spans.get((header_num,col),last_col if len(bands)==1 else _colnum(col))]
        if len(covering)!=1:
            continue
        period_col, text = covering[0]
        p = None if re.fullmatch(r"\d{4}年\d{1,2}[-—~至]\d{1,2}",text) else period(text)
        if OTHER.search(text) or not (p and p["end"]==index.cutoff or
                                      not p and CURRENT.fullmatch(text) and caption_dates=={index.cutoff}):
            continue
        for row_no,row in rows[head_index+1:]:
            if not EQUITY_CLOSING.fullmatch(account(row.get(label_col))):
                continue
            val,current_unit = _cell_amount(row.get(total_col),unit)
            if val is None or current_unit!=unit:
                continue
            address = f"{total_col}{row_no}"
            source = {"material_sha256":sha, "locator":f"{sheet}!{address}", "sheet":sheet,"cell":address,"row":row_no,
                      "scope":scope,"entity":entity,"value":val,"unit":unit,"statement":"equity_changes",
                      "for_statement":"balance_sheet","label":total_label,"period":{"end":index.cutoff},"grade":"A","extraction":"xlsx"}
            source["verification"] = {"method":"equity_closing_balance","period_header":f"{period_col}{header_num}",
                      "equity_header":f"{total_col}{total_rn}","closing_label":f"{label_col}{row_no}",
                      "balance_sheet_errors":[e for e in errors if e["scope"]==scope and e["entity"]==entity],
                      "independent_checks":_equity_cross_checks(index,source,owners,minority,row)}
            index.add(source)
            count += 1
    return count


def _index_equity(index, sha, sheet, rows, spans, errors):
    titles = [(rn,col,compact(text)) for rn,row in rows[:10] for col,text in row.items() if EQUITY_TITLE.fullmatch(compact(text))]
    if not titles:
        return 0
    rightmost = max((_colnum(c) for _,row in rows for c in row),default=0)
    for i,(rn,row) in enumerate(rows[:18]):
        labels = sorted((c for c,v in row.items() if compact(v)=="项目"),key=_colnum)
        if not labels:
            continue
        accepted = 0
        for k,col in enumerate(labels):
            matches = [(t,spans.get((title_row,left))) for title_row,left,t in titles if title_row<rn and
                       _colnum(left)<=_colnum(col)<=spans.get((title_row,left),_colnum(left))]
            if len(set(matches))==1:
                right = _colnum(labels[k+1])-1 if k+1<len(labels) else rightmost
                title,title_end = matches[0]
                accepted += _equity_panel(index,sha,sheet,rows,spans,errors,title,col,min(right,title_end or right),i)
        return accepted
    return 0


def _index_xlsx(index, sha, data):
    sheets = [(rows,pct,_table_meta(name,rows),spans,err) for name,rows,pct,spans,err in _workbook(data,include_layout=True)]
    consolidated = {(m["entity"],m["statement"]) for _,_,m,_,_ in sheets if m["entity"] and m["scope"]=="consolidated"}
    accepted = tables = 0
    errors = []
    for rows,pct,m,_,cell_errors in sheets:
        if (m["scope"] is None and m["statement"] and m["title"] and m["entity"]
                and (m["entity"],m["statement"]) in consolidated):
            # Some issuers print "资产负债表" for the stand-alone table. Require
            # the paired explicitly consolidated statement for the same preparer.
            m["scope"] = "parent"
        count = _index_table(index,sha,m,rows,pct,"xlsx")
        errors.extend(_equity_error_rows(sha,m,rows,cell_errors,index.cutoff))
        accepted += count
        tables += bool(count)
    for rows,_,m,spans,_ in sheets:
        count = _index_equity(index,sha,m["sheet"],rows,spans,errors)
        accepted += count
        tables += bool(count)
    summary = {"columns":tables,"accepted":accepted,"pages":0,"unresolved":int(accepted==0)}
    if errors:
        summary["equity_main_errors"] = errors
    return summary


def _column_name(position):
    s = ""
    while position:
        position, digit = divmod(position-1, 26)
        s = chr(65+digit) + s
    return s


def _word_grid(row, cells):
    gap = row.find(W+"trPr/"+W+"gridBefore")
    n = 1 + (int(gap.get(W+"val","0")) if gap is not None else 0)
    for cell in cells:
        yield cell, _column_name(n)
        span = cell.find(W+"tcPr/"+W+"gridSpan")
        n += int(span.get(W+"val","1")) if span is not None else 1


def _word_rows(table, addresses=None):
    addresses = addresses or {}
    for i, row in enumerate(table.findall(W+"tr"), 1):
        cells = {addresses.get(cell, col): "".join(_visible_word_text(cell))
                 for cell, col in _word_grid(row, row.findall(W+"tc"))}
        yield addresses.get(row, i), cells


def _word_native_addresses(document):
    """Keep the original table ordinal, row and grid column before accepting Word revisions."""
    from scripts.eval.scorers.update.docx_model import _descendants

    addresses = {}
    for number, table in enumerate(_descendants(document, {W+"tbl"}, {W+"p", W+"txbxContent"}), 1):
        addresses[table] = number
        rows = _descendants(table, {W+"tr"}, {W+"tbl", W+"tc", W+"txbxContent"})
        for i, row in enumerate(rows, 1):
            addresses[row] = i
            cells = _descendants(row, {W+"tc"}, {W+"tbl", W+"tr", W+"txbxContent"})
            addresses.update(_word_grid(row, cells))
    return addresses


def _visible_word_text(node):
    if node.tag in (W+"del", W+"moveFrom"):
        return
    if node.tag == W+"t" and node.text:
        yield node.text
    for child in node:
        yield from _visible_word_text(child)


def _complete_text(data):
    """Provide negative evidence only for wholly searchable financial attachments."""
    if not zipfile.is_zipfile(io.BytesIO(data)):
        return None
    with zipfile.ZipFile(io.BytesIO(data)) as book:
        names = book.namelist()
        if any(re.search(r"/(?:media|embeddings|drawings|externalLinks)/",p) for p in names):
            return None
        texts = []
        if "xl/workbook.xml" in names:
            if "xl/sharedStrings.xml" in names:
                root = ET.fromstring(book.read("xl/sharedStrings.xml"))
                texts.extend(_rich_text(n,S) for n in root.findall(S+"si"))
            for name in names:
                if not re.fullmatch(r"xl/worksheets/[^/]+\.xml",name):
                    continue
                root = ET.fromstring(book.read(name))
                for c in root.iter(S+"c"):
                    if c.get("t")=="e" or (c.find(S+"f") is not None and c.findtext(S+"v") is None):
                        return None
                    if c.get("t")=="inlineStr":
                        texts.append(_rich_text(c.find(S+"is"),S))
                    elif c.get("t")=="str":
                        texts.append(c.findtext(S+"v",""))
        elif "word/document.xml" in names:
            for name in names:
                if re.fullmatch(r"word/(?:document|header\d*|footer\d*|footnotes|endnotes|comments)\.xml",name):
                    doc = ET.fromstring(book.read(name))
                    texts.extend("".join(_visible_word_text(p)) for p in doc.iter(W+"p"))
        return "\n".join(compact(t) for t in texts) if texts else None


WORD_STATEMENTS = {title: kind for kind, titles in STATEMENTS.items() for title in titles}
WORD_BALANCE_RIGHT = {"负债和所有者权益", "负债及所有者权益", "负债和股东权益", "负债及股东权益"}
WORD_LABEL_HEADERS = {"资产", "项目", "科目", "科目名称"} | WORD_BALANCE_RIGHT
WORD_MISSING_ENTITY = {"无", "暂无", "待确认", "待定", "未知", "未填", "未填写", "未提供", "未披露", "不详",
                       "待填写", "待补充", "不适用", "略", "某某", "na", "nil", "none", "null", "tbd", "xxx"}
WORD_PERIOD = re.compile(
    rf"(?:{DATE.pattern})(?:(?:至|到|[-—–~])(?:{DATE.pattern}))?|{MONTHS.pattern}|"
    r"\d{4}年(?:度|末|\d{1,2}月末?|上半年|第一季度|前三季度|一季度)?")
WORD_CAPTION_FIELD = re.compile(
    r"(?P<entity>编制单位|编报单位|单位名称|编制企业)[:;]?|(?P<form>会[企合金工]*\d+表)|"
    r"(?P<unit>(?:金额|计量|货币)?单位)[:;为(]|(?P<currency>币种|币别|记账本位币)[:;为(]")
WORD_TIME_BAND = r"((?:期末|期初)(?:余额|金额|数)?|(?:本期|上期)(?:发生额|金额|数)?)"
WORD_SCOPE_BAND = r"(合并|母公司|本部|单体|个别)"
WORD_SCOPED_COLUMN = re.compile(rf"{WORD_TIME_BAND}[-–—:/]?{WORD_SCOPE_BAND}|{WORD_SCOPE_BAND}[-–—:/]?{WORD_TIME_BAND}")


def _word_entity_and_unit(metadata):
    """Read each complete declaration, including those printed in the same paragraph."""
    entities, units = set(), set()
    for line in metadata:
        fields = list(WORD_CAPTION_FIELD.finditer(line))
        for i, field in enumerate(fields):
            end = fields[i + 1].start() if i + 1 < len(fields) else len(line)
            value = line[field.end():end].strip(",;:。、")
            if field.lastgroup == "entity":
                # Two concatenated legal names cannot identify a single preparer.
                if (not re.fullmatch(r"[\w·()-]+", value) or not re.search(r"[^\W\d_]", value) or
                        re.search(r"公司.+公司|合伙企业.+合伙企业", value) or
                        value.strip("()-_").casefold() in WORD_MISSING_ENTITY):
                    return None
                entities.add(value)
            elif field.lastgroup == "unit":
                match = re.fullmatch(r"(?:人民币)?(亿元|万元|元)\)?", value)
                if not match:
                    return None
                units.add(UNITS[match[1]])
            elif field.lastgroup == "currency" and not re.fullmatch(r"(?:人民币|人民幣|RMB|CNY|￥|¥)(?:元|\(元\))?",
                                                                    value, re.I):
                return None
    if len(entities) == 1 and len(units) == 1 and _domestic_currency(metadata):
        return entities.pop(), units.pop()
    return None


def _word_statement_caption(paragraphs):
    # Only a contiguous caption immediately before this table can bind its columns.
    lines = []
    for line in reversed(paragraphs):
        if line not in WORD_STATEMENTS and not (WORD_CAPTION_FIELD.match(line) or WORD_PERIOD.fullmatch(line)):
            break
        lines.append(line)
    lines.reverse()
    titles = [i for i, line in enumerate(lines) if line in WORD_STATEMENTS]
    if len(titles) != 1:
        return None
    kind = WORD_STATEMENTS[lines[titles[0]]]
    metadata = lines[titles[0] + 1:]
    dates = [period(line, kind) for line in metadata if WORD_PERIOD.fullmatch(line)]
    declared = _word_entity_and_unit(metadata)
    if not declared or not dates or not dates[0] or any(d != dates[0] for d in dates):
        return None
    entity, unit = declared
    return {"statement": kind, "entity": entity, "unit": unit, "period": dates[0]}


def _word_scoped_table(sheet, rows, paragraphs, previous_assets):
    """Match financial statement scope and relative period per printed Word column."""
    if not rows:
        return None, None
    header = {col: compact(text) for col, text in rows[0][1].items()}
    bands = {}
    for col, text in header.items():
        match = WORD_SCOPED_COLUMN.fullmatch(text)
        if match:
            first, scope, reverse_scope, last = match.groups()
            bands[col] = ((first or last)[:2], scope_of(scope or reverse_scope))
    if not bands:
        return None, None
    # Keep ambiguous split headers off the ordinary single-scope notes path.
    meta = {"sheet": sheet, "header": 0, "label_col": "A", "columns": dict.fromkeys(bands),
            "statement": None, "unit": None, "entity": None, "scope": None}
    label_cols = [col for col, label in header.items() if label in WORD_LABEL_HEADERS]
    if len(label_cols) != 1 or len(set(bands.values())) != len(bands):
        return meta, None
    label_col, = label_cols
    meta["label_col"] = label_col
    if any(text and col != label_col and col not in bands and not INDEX_HEADER.fullmatch(text)
           for col, text in header.items()):
        return meta, None
    label = header[label_col]
    caption = _word_statement_caption(paragraphs)
    layout = set(bands.values())
    if not paragraphs and previous_assets and label in WORD_BALANCE_RIGHT and layout == previous_assets[1]:
        caption = previous_assets[0]
    if not caption:
        return meta, None
    kind = caption["statement"]
    balance = kind == "balance_sheet"
    if not balance and (label == "资产" or label in WORD_BALANCE_RIGHT):
        return meta, None
    allowed = {"期末", "期初"} if balance else {"本期", "上期"}
    if any(band not in allowed for band, _ in layout):
        return meta, None
    meta.update(caption)
    # A comparative amount is searchable, but its relative heading does not print an absolute date.
    meta["columns"] = {col: caption["period"] if band in {"期末", "本期"} else None
                       for col, (band, _) in bands.items()}
    meta["column_scopes"] = {col: scope for col, (_, scope) in bands.items()}
    asset_end = account(rows[-1][1].get(label_col)) in LABELS["total_assets"]
    continuation = (caption, layout) if balance and label == "资产" and asset_end else None
    return meta, continuation


def _word_scoped_groups(rows):
    """A repeated or incomplete header ends the previous column layout."""
    start = 0
    for i, (_, row) in enumerate(rows[1:], 1):
        labels = (compact(text) for text in row.values())
        if any(text in WORD_LABEL_HEADERS or WORD_SCOPED_COLUMN.fullmatch(text) for text in labels):
            yield rows[start:i]
            start = i
    yield rows[start:]


def _index_word_group(index, sha, meta, rows, preceding, declarations, scoped):
    introductory = [text for _,row in rows[:4] for text in row.values()]
    local_headers = introductory + preceding
    domestic = _domestic_currency(local_headers) and _domestic_currency(declarations)
    if scoped:
        unit = meta["unit"] if domestic else None
    else:
        # A specific table may override the notes' document-level unit.
        unit = (monetary_unit(local_headers) if _units(local_headers) else monetary_unit(declarations)) if domestic else None
    label_col = meta["label_col"] if scoped else "A"
    amounts = hits = 0
    for _, row in rows[meta.get("header", -1)+1:]:
        for col, cell in row.items():
            if col == label_col or (meta["columns"] and col not in meta["columns"]):
                continue
            val, u = _cell_amount(cell, unit)
            if val is not None and u and (u not in MONEY or domestic) and (meta["columns"] or any(t in compact(cell) for t in UNITS)):
                index.add_value(val,u)
                amounts += 1
    if meta["columns"]:
        if not scoped:
            local = preceding + introductory[:1]
            scopes = {s for t in local if (s := scope_of(t))}
            if len(scopes)==1:
                meta["scope"] = scopes.pop()
            meta["entity"] = meta.get("entity") or next((t for t in declarations if DECLARATION.match(t) and DECLARATION.sub("",t)),None)
            meta.update(statement=meta["statement"] or "notes",unit=unit)
        meta["currency_ok"] = domestic
        hits = _index_table(index, sha, meta, rows, set(), "docx_table")
    return amounts, hits


def _index_notes(index, sha, data):
    from scripts.eval.scorers.update.docx_model import MC, REV, _Reader, _accept_current, _choose_alternates, xml

    with zipfile.ZipFile(io.BytesIO(data)) as book:
        reader = _Reader(book)
        document = xml(reader.parts["word/document.xml"])
    addresses = {}
    if next(document.iter(MC+"AlternateContent", *REV), None) is not None:
        addresses = _word_native_addresses(document)
        _choose_alternates(document)
        _accept_current(document)
    if reader.hidden_styles or document.find(f".//{W}r/{W}rPr/{W}vanish") is not None:
        reader.project_display_text(document)
    body = document.find(W+"body")
    preceding, declarations, amounts, tables, hits = [], [], 0, 0, 0
    caption_paragraphs, previous_assets = [], None
    if body is None:
        return {"pages":0,"columns":0,"accepted":0,"unresolved":1}
    for item in body:
        if item.tag == W+"p":
            text = compact("".join(_visible_word_text(item)))
            if text:
                preceding = (preceding + [text])[-4:]
                caption_paragraphs.append(text)
                if len(declarations)<30 and not tables:
                    declarations.append(text)
                for match in re.finditer(r"(?<![\d.])(-?(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?)(亿元|万元|元|%|倍)",text):
                    val = number(match[1])
                    u = UNITS[match[2]]
                    if u not in MONEY or _domestic_currency(declarations+preceding):
                        index.add_value(val,u)
                        amounts += val is not None
            continue
        if item.tag != W+"tbl":
            caption_paragraphs.clear()
            previous_assets = None
            continue
        tables += 1
        rows = list(_word_rows(item, addresses))
        sheet = f"table:{addresses.get(item, tables)}"
        scoped = bool(rows and any(WORD_SCOPED_COLUMN.fullmatch(compact(text)) for text in rows[0][1].values()))
        carry, previous_assets = previous_assets, None
        for group in _word_scoped_groups(rows) if scoped else (rows,):
            if scoped:
                meta, previous_assets = _word_scoped_table(sheet, group, caption_paragraphs, carry)
                if meta is None:
                    continue
            else:
                meta = _table_meta(sheet, group)
            disclosed, accepted = _index_word_group(index, sha, meta, group, preceding, declarations, scoped)
            amounts += disclosed
            hits += accepted
        caption_paragraphs.clear()
        preceding = []
    return {"columns":tables,"accepted":hits,"disclosed_amounts":amounts,"pages":0,"unresolved":int(not hits)}


def _receipt_pages(sha, case_id, home=None):
    root = home or os.environ.get("BB_EVAL_HOME")
    if not root:
        return []
    source = Path(root) / "source-evidence"
    if case_id is not None and not re.fullmatch(r"[a-z0-9][a-z0-9_-]*",case_id):
        raise ValueError("SOURCE_CASE_INVALID")
    pattern = f"{sha}.page-*.verified.json"
    matches = sorted((source/case_id).glob(pattern)) if case_id else sorted(source.glob("*/"+pattern))
    if len({p.parent for p in matches})>1:
        return []
    return matches


def _read_receipt(file, sha, total_pages):
    raw = file.read_bytes()
    d = json.loads(raw)
    if (d.get("version")!="table-ocr-20261130.2" or d.get("result")!="recognized"
            or d.get("case_id")!=file.parent.name or d.get("material_sha256")!=sha):
        return None
    page = d.get("page")
    if type(page) is not int or not 1<=page<=total_pages or file.name != f"{sha}.page-{page:03d}.verified.json":
        return None
    digest = hashlib.sha256(raw).hexdigest()
    header = list(d.get("header_ocr", ()))
    columns = d.get("column_header_ocr",[])
    current = list(columns[2:3])
    comparison = list(columns[3:4])
    supplement = file.with_name(file.name.replace(".verified.json",".headers.json"))
    header_digest = None
    if supplement.is_file():
        extra_raw = supplement.read_bytes()
        extra = json.loads(extra_raw)
        if (extra.get("version")=="financial-header-ocr-1" and extra.get("verified_sha256")==digest
                and extra.get("material_sha256")==sha and extra.get("page")==page and extra.get("case_id")==file.parent.name):
            header_digest = hashlib.sha256(extra_raw).hexdigest()
            for region in extra.get("regions",[]):
                group = current if region["region"]=="current" else comparison if region["region"]=="comparison" else header
                group.extend(r["text"] for r in region["reads"] if r.get("conf",-1)>=45)
    independent, independent_digest = {}, None
    file2 = file.with_name(file.name.replace(".verified.json",".independent.json"))
    if file2.is_file():
        data2 = file2.read_bytes()
        doc2 = json.loads(data2)
        if (doc2.get("version")=="independent-cell-ocr-1" and doc2.get("material_sha256")==sha
                and doc2.get("page")==page and doc2.get("case_id")==file.parent.name
                and doc2.get("verified_sha256")==digest):
            independent = {row["row"]:row for row in doc2["rows"]}
            independent_digest = hashlib.sha256(data2).hexdigest()
    return {"data":d, "digest":digest, "header":header, "current":current, "comparison":comparison,
            "header_digest":header_digest, "independent":independent, "independent_digest":independent_digest}


def _ocr_value(row):
    claimed = _scan_amount(row.get("source_value"))
    evidence = []
    for field in ("cell_current","current_ocr"):
        for obs in row.get(field,()):
            val = _scan_amount(obs.get("text"))
            if val is not None:
                evidence.append((val, float(obs.get("conf",-1)),field))
    if claimed is None or any(v!=claimed and confidence>=68 for v,confidence,_ in evidence):
        return None
    cell = sorted((c for v,c,k in evidence if k=="cell_current" and v==claimed), reverse=True)
    col = [c for v,c,k in evidence if k=="current_ocr" and v==claimed]
    if len(cell)>=2 and cell[0]>=70 and cell[1]>=52:
        return claimed
    if cell and cell[0]>=80 and max(col,default=-1)>=70:
        return claimed
    return None


def _scan_amount(raw):
    # This receipt format records forms with two printed decimal places.
    # A spot, bracket or digit from the grid must not become an amount.
    text = compact(raw).replace("−","-")
    if text in ("零","-","—","0"):
        return "0"
    signed = text.startswith("(") and text.endswith(")")
    bare = text[1:-1] if signed else text
    if re.fullmatch(r"-?\d{1,3}(?:,\d{3})+,\d{2}",bare):
        left,right = bare.rsplit(",",1)
        bare = left + "." + right
    if not re.fullmatch(r"-?(?:\d{1,3}(?:,\d{3})+|\d+)\.\d{2}",bare):
        return None
    return number("("+bare+")" if signed else bare)


def _ocr_label(row, extra=None):
    reads = []
    for field in ("cell_labels","label_ocr"):
        for entry in row.get(field,()):
            value = _ocr_account(entry.get("text",""))
            if value and re.search(r"[\u3400-\u9fff]",value):
                reads.append(value)
    if extra:
        win = {_ocr_account(obs.get("text")) for obs in extra.get("windows",[]) if obs.get("text")}
        tess = [_ocr_account(obs.get("text")) for obs in extra.get("tesseract",[]) if obs.get("text")]
        shared = {label for label in win if label in reads+tess and re.search(r"[\u3400-\u9fff]",label)}
        if len(shared)==1:
            return shared.pop()
        if len(shared)>1:
            return None
        reads.extend(tess)
    if not reads:
        return None
    winning = Counter(reads).most_common()
    if winning[0][1] < 2 or (len(winning)>1 and winning[0][1] == winning[1][1]):
        return None
    return winning[0][0]


def _cross_read_amount(extra, originals, conservative):
    """Keep agreement on the same rectangle from independent recognition engines."""
    if not extra:
        return conservative
    win = Counter(v for o in extra.get("windows",[]) if (v:=_scan_amount(o.get("text"))) is not None)
    tess = defaultdict(list)
    for obs in list(extra.get("tesseract",[])) + originals:
        v = _scan_amount(obs.get("text"))
        if v is not None:
            tess[v].append(float(obs.get("conf",-1)))
    shared = {v for v in win if tess[v] and (max(tess[v])>=65 or (win[v]>=2 and len(tess[v])>=2))}
    if len(shared)>1:
        return None
    if not shared:
        if conservative and any(v!=conservative and n>=2 for v,n in win.items()):
            return None
        return conservative
    winner = shared.pop()
    if conservative and conservative!=winner:
        return None
    if any(v!=winner and (v in win or max(scores,default=-1)>=75) for v,scores in tess.items()):
        return None
    return winner


def _paper_meta(receipt, cutoff, publication_unit):
    header = [compact(v) for v in receipt["header"]]
    kinds = {k for v in header if (k:=statement_kind(v))}
    scopes = {s for v in header if (s:=scope_of(v))}
    if len(kinds)!=1 or len(scopes)!=1:
        return None
    kind, scope = kinds.pop(), scopes.pop()
    current = receipt["current"]
    dates = [p for v in current if (p:=period(v,kind))]
    at_date = [p for v in header if (p:=period(v,kind))]
    current_header = any(CURRENT.fullmatch(compact(v)) for v in current)
    # Absolute dates in both column heads must be in the documented order.
    # A partially recognized current date can still match the page heading
    # when the comparison column independently identifies an earlier period.
    previous = [p for s in receipt["comparison"] if (p:=period(s,kind))]
    target = lambda p: p["end"]==cutoff and (kind=="balance_sheet" or p.get("start")==cutoff[:4]+"-01-01")
    if any(p["end"]!=cutoff for p in dates):
        # A separate page heading plus two matching reads of the date cell can
        # resolve one differing OCR result. The original alternatives stay in
        # the hashed receipt. A tie or a conflicting page heading stays open.
        agreeing = sum(target(p) for p in dates)
        if (agreeing < 2 or agreeing <= len(dates)-agreeing or not any(target(p) for p in at_date)
                or any(not target(p) for p in at_date)):
            return None
    if any(p["end"]>=cutoff for p in previous):
        return None
    selected = next((p for p in dates if target(p)),None)
    if selected is None and (current_header or previous):
        selected = next((p for p in at_date if target(p)),None)
    page_units = _units(header)
    if len(page_units)>1 or not _domestic_currency(header):
        return None
    unit = next(iter(page_units)) if page_units else publication_unit
    if not selected or not unit:
        return None
    return kind,scope,selected,unit


def _paper_entity(header):
    seen = Counter()
    pattern = re.compile(r"(?:编制单位|编报单位|单位名称)[:：]?([\u3400-\u9fff()·A-Za-z0-9]{3,76}?公司)")
    for text in header:
        names = {m[1] for m in pattern.finditer(compact(text))}
        seen.update(names)
    if len(seen)==1:
        name, times = next(iter(seen.items()))
        if times>=2:
            return name
    return None


_BALANCE_IDENTITIES = {
    "资产总计":("负债合计","所有者权益合计","+"), "非流动负债合计":("负债合计","流动负债合计","-"),
    "流动资产合计":("资产总计","非流动资产合计","-"), "所有者权益合计":("资产总计","负债合计","-"),
}
_BALANCE_COUNTERPARTS = {"负债和所有者权益总计","负债及所有者权益总计","负债和股东权益总计","负债及股东权益总计"}


def _corroborate_balances(index, direct, pending):
    """Select an amount actually read in the cell using independently verified balance-sheet rows."""
    known = defaultdict(list)
    for source in direct:
        known[(source["scope"],source["unit"],source["label"])].append(source)
    recovered = 0
    with localcontext() as ctx:
        ctx.prec = 100
        for source, observations in pending:
            label = source["label"]
            if label not in _BALANCE_IDENTITIES or not observations:
                continue
            left,right,operator = _BALANCE_IDENTITIES[label]
            group = source["scope"],source["unit"]
            lhs,rhs = known[(*group,left)],known[(*group,right)]
            if len(lhs)!=1 or len(rhs)!=1:
                continue
            a,b = Decimal(lhs[0]["value"]),Decimal(rhs[0]["value"])
            expected = a+b if operator=="+" else a-b
            matching = [o for o in observations if Decimal(o[0])==expected]
            if not matching or any(Decimal(v)!=expected and conf>=75 for v,conf in observations):
                continue
            links = [lhs[0]["locator"],rhs[0]["locator"]]
            if len(matching)<2:
                if label!="资产总计":
                    continue
                repeats = [s["locator"] for s,raw in pending if (s["scope"],s["unit"])==group
                           and s["label"] in _BALANCE_COUNTERPARTS and sum(Decimal(v)==expected for v,_ in raw)>=2]
                repeats += [s["locator"] for s in direct if (s["scope"],s["unit"])==group
                            and s["label"] in _BALANCE_COUNTERPARTS and Decimal(s["value"])==expected]
                if not repeats:
                    continue
                links.append(sorted(repeats)[0])
            index.add(dict(source,value=matching[0][0], verification={"method":"printed_value_balanced",
                           "identity":f"{label}={left}{operator}{right}","source_locators":links}))
            recovered += 1
    return recovered


def _index_ocr(index, sha, files, num_pages):
    accepted = amounts = failures = accepted_pages = 0
    direct, pending = [], []
    pages = [receipt for file in files if (receipt:=_read_receipt(file,sha,num_pages))]
    publication_units = {u for p in pages if (u:=monetary_unit(p["header"]))}
    uniform = next(iter(publication_units)) if len(publication_units)==1 else None
    for receipt in pages:
        d = receipt["data"]
        meta = _paper_meta(receipt,index.cutoff,uniform)
        if not meta:
            failures += len(d.get("rows",()))
            continue
        kind, scope, bound, unit = meta
        prepared_by = _paper_entity(receipt["header"])
        x, y = d.get("grid_x",[]), d.get("grid_y",[])
        if len(x)!=5:
            failures += len(d.get("rows",()))
            continue
        accepted_pages += 1
        for row in d.get("rows",()):
            n = row.get("row")
            if type(n) is not int or not 2<=n<len(y) or row.get("current_rect") != [x[2],y[n-1][1],x[3],y[n][0]]:
                failures += 1
                continue
            extra = receipt["independent"].get(n,{})
            field = lambda name,col: extra.get(name) if extra.get(name,{}).get("rect")==[x[col],y[n-1][1],x[col+1],y[n][0]] else None
            comparison = _cross_read_amount(field("comparison",3),list(row.get("comparison_ocr",())),None)
            if comparison is not None:
                index.add_value(comparison,unit)
            current = field("current",2) or {}
            originals = list(row.get("cell_current",()))+list(row.get("current_ocr",()))
            value = _cross_read_amount(current, originals, _ocr_value(row))
            if value is not None:
                index.add_value(value,unit)
                amounts += 1
            if row.get("label_rect") != [x[0],y[n-1][1],x[1],y[n][0]]:
                failures += 1
                continue
            label = _ocr_label(row,field("label",0))
            if not label:
                failures += 1
                continue
            source = {"material_sha256":sha, "locator":f"page:{d['page']}/row:{n}/col:3",
                       "page":d["page"],"row":n,"rect":row["current_rect"],"receipt_sha256":receipt["digest"],
                       **({"header_receipt_sha256":receipt["header_digest"]} if receipt["header_digest"] else {}),
                       **({"independent_receipt_sha256":receipt["independent_digest"]} if receipt["independent_digest"] else {}),
                       **({"entity":prepared_by} if prepared_by else {}),
                       "label":label,"unit":unit,"value":value,"scope":scope,"statement":kind,"period":bound,
                       "grade":"C","extraction":"ocr_consensus"}
            if value is None:
                if kind=="balance_sheet":
                    reads = originals + list(current.get("windows",())) + list(current.get("tesseract",()))
                    obs = [(v,float(o.get("conf",-1))) for o in reads if (v:=_scan_amount(o.get("text"))) is not None]
                    pending.append((source,obs))
                failures += 1
                continue
            index.add(source)
            if kind=="balance_sheet":
                direct.append(source)
            accepted += 1
    recovered = _corroborate_balances(index,direct,pending)
    accepted += recovered
    amounts += recovered
    failures -= recovered
    return {"pages":accepted_pages,"received_pages":len(pages),"columns":accepted_pages,"accepted":accepted,
            "disclosed_amounts":amounts,"cross_checked_balances":recovered,"unresolved":failures}


def _pdf_pages(data):
    binary = shutil.which("pdftotext")
    if binary:
        run = subprocess.run([binary,"-layout","-enc","UTF-8","-","-"],input=data,capture_output=True,check=False)
        if not run.returncode:
            pages = run.stdout.decode("utf-8").split("\f")
            return pages[:-1] if pages and not pages[-1].strip() else pages
    try:
        from pypdf import PdfReader
    except ImportError:
        return []
    reader = PdfReader(io.BytesIO(data))
    return [p.extract_text(extraction_mode="layout") or "" for p in reader.pages]


def _index_pdf_text(index,sha,pages):
    accepted = count = 0
    for page_no, page in enumerate(pages,1):
        rows = []
        for line_no,line in enumerate(page.splitlines(),1):
            cells = re.split(r"\s{2,}|\t+",line.strip())
            if cells!=[""]:
                rows.append((line_no,{_column_name(i):v for i,v in enumerate(cells,1)}))
        if not rows:
            continue
        meta = _table_meta(f"page:{page_no}",rows)
        if not meta["columns"] or not meta["unit"]:
            continue
        accepted_page = False
        header = rows[meta["header"]][1]
        for row_no, row in rows[meta["header"]+1:]:
            # PDF layout drops empty cells. Right-align with the reported
            # amount columns only when their number agrees with the row.
            monetary = sorted(meta["columns"],key=_colnum)
            values = list(row.values())
            if len(values) not in (len(monetary)+1,len(header)) or len(values)<len(monetary)+1:
                continue
            tail = values[-len(monetary):]
            if any(number(v) is None for v in tail):
                continue
            for col,raw in zip(monetary,tail):
                value = number(raw)
                index.add_value(value,meta["unit"])
                bound = meta["columns"][col]
                if (not bound or bound["end"]!=index.cutoff or not meta["scope"] or not meta["statement"]
                        or (meta["statement"]!="balance_sheet" and bound.get("start")!=index.cutoff[:4]+"-01-01")):
                    continue
                index.add({"material_sha256":sha,"locator":f"page:{page_no}/row:{row_no}/col:{_colnum(col)}",
                           "page":page_no,"row":row_no,"label":values[0],"scope":meta["scope"],"statement":meta["statement"],
                           **({"entity":meta["entity"]} if meta["entity"] else {}),
                           "value":value,"unit":meta["unit"],"period":bound,"grade":"C","extraction":"pdf_text"})
                accepted_page = True
                accepted += 1
        count += accepted_page
    return {"pages":count,"columns":count,"accepted":accepted,"unresolved":int(not accepted)}


def build_source_index(materials, target_cutoff):
    index = SourceIndex(target_cutoff)
    for material in materials:
        role = material.get("role")
        if role and role not in ("audit","notes","interimFinancial","financial","financial_statement"):
            continue
        path = Path(material["path"])
        data = path.read_bytes()
        sha = hashlib.sha256(data).hexdigest()
        recorded = material.get("sha256") or material.get("material_sha256")
        if recorded and recorded!=sha:
            raise ValueError("SOURCE_HASH_MISMATCH")
        if sha in index.coverage:
            continue
        index._documents[sha] = path
        if data.startswith(b"%PDF-"):
            pages = _pdf_pages(data)
            receipts = _receipt_pages(sha,material.get("case_id"),material.get("home") or material.get("evidence_home"))
            if receipts and not pages:
                # Read only actual PDF page objects when there is no text extractor.
                try:
                    import pypdfium2 as pdfium
                    with pdfium.PdfDocument(data) as document:
                        pages = [""] * len(document)
                except ImportError:
                    pass
            native = _index_pdf_text(index,sha,pages)
            summary = dict(native, total_pages=len(pages),text_pages=sum(bool(p.strip()) for p in pages))
            if receipts:
                ocr = _index_ocr(index,sha,receipts,len(pages))
                summary.update(ocr, accepted=native["accepted"]+ocr["accepted"], native_pages=native["pages"])
        elif zipfile.is_zipfile(io.BytesIO(data)):
            with zipfile.ZipFile(io.BytesIO(data)) as archive:
                names = set(archive.namelist())
            if "xl/workbook.xml" in names:
                summary = _index_xlsx(index,sha,data)
            elif "word/document.xml" in names and role in (None,"notes","financial","interimFinancial","audit"):
                summary = _index_notes(index,sha,data)
            else:
                summary = {"accepted":0,"unresolved":1,"notes":"unrecognized financial attachment"}
        else:
            summary = {"accepted":0,"unresolved":1,"notes":"unrecognized financial attachment"}
        index.coverage[sha] = summary
    return index
