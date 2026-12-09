"""Index registered source materials and propose review states for changed textual facts."""
from __future__ import annotations

import bisect
import csv
from collections import Counter
import hashlib
import re
import unicodedata
from datetime import date, datetime
from difflib import SequenceMatcher
from functools import lru_cache
from pathlib import Path
from xml.etree import ElementTree as ET
from zipfile import ZipFile


def _normalize(value):
    text = unicodedata.normalize("NFKC", str(value or "")).replace("−", "-")
    text = re.sub(r"(?<=\d),(?=\d{3}(?:\D|$))", "", text)
    return re.sub(r"\s+", "", text)


def _display(value):
    if isinstance(value, (datetime, date)):
        return f"{value.year}年{value.month}月{value.day}日 / {value:%Y-%m-%d}"
    return str(value) if value is not None else ""


def _xlsx(path):
    from openpyxl import load_workbook
    stream = path.open("rb")
    book = load_workbook(stream, read_only=True, data_only=True)
    try:
        for sheet in book:
            yield f"sheet:{sheet.title}", sheet.title
            for row in sheet.iter_rows():
                for cell in row:
                    if cell.value is not None:
                        yield f"sheet:{sheet.title}!{cell.coordinate}", _display(cell.value)
    finally:
        book.close()
        stream.close()


def _word(path):
    ns = {"w": "http://schemas.openxmlformats.org/wordprocessingml/2006/main"}
    with ZipFile(path) as package:
        parts = [p for p in package.namelist() if re.fullmatch(
            r"word/(document|header\d+|footer\d+|footnotes|endnotes)\.xml", p)]
        if "word/document.xml" not in parts:
            raise ValueError("Missing document part")
        for part in parts:
            root = ET.fromstring(package.read(part))
            positions = {}
            for table_no, table in enumerate(root.findall(".//w:tbl", ns), 1):
                for row_no, row in enumerate(table.findall("w:tr", ns), 1):
                    for cell_no, cell in enumerate(row.findall("w:tc", ns), 1):
                        for para in cell.findall("w:p", ns):
                            positions[para] = f":table{table_no}/row{row_no}/cell{cell_no}"
            for number, para in enumerate(root.findall(".//w:p", ns), 1):
                content = "".join(t.text or "" for t in para.findall(".//w:t", ns))
                if content:
                    yield f"{part}:p{number}{positions.get(para, '')}", content


def _pdf(path, descriptor, digest):
    from pypdf import PdfReader
    reader = PdfReader(path)
    # A caller may supply verified OCR for the entire same-source document.
    ocr = descriptor.get("ocr_pages")
    if ocr is not None and (descriptor.get("ocr_source_sha256", "").lower() != digest
                            or len(ocr) != len(reader.pages)):
        raise ValueError("OCR source binding or page count mismatch")
    for number, page in enumerate(reader.pages, 1):
        content = page.extract_text() or ""
        if ocr is not None:
            content += "\n" + str(ocr[number-1])
        if not content.strip():
            # Blank pages with image payloads require a registered OCR transcript.
            if len(page.images):
                raise ValueError(f"OCR required for page {number}")
            continue
        yield f"page:{number}", content


def _source_records(path, descriptor, digest):
    ext = (descriptor.get("ext") or path.suffix).casefold()
    if ext in {".xlsx", ".xlsm"}:
        yield from _xlsx(path)
    elif ext == ".docx":
        yield from _word(path)
    elif ext == ".pdf":
        yield from _pdf(path, descriptor, digest)
    elif ext in {".txt", ".md", ".csv", ".tsv"}:
        with path.open(encoding=descriptor.get("encoding", "utf-8-sig"), newline="") as stream:
            if ext in {".csv", ".tsv"}:
                for number, row in enumerate(csv.reader(stream, delimiter="," if ext == ".csv" else "\t"), 1):
                    for column, cell in enumerate(row, 1):
                        yield f"row:{number}/column:{column}", cell
            else:
                for number, line in enumerate(stream, 1):
                    yield f"line:{number}", line
    else:
        raise ValueError(f"Unindexed material format {ext!r}")


class TextContext:
    def __init__(self, materials, entries):
        self.materials = materials
        self.entries = []
        self.starts = []
        parts = []
        offset = 0
        for index, locator, normalized in entries:
            self.starts.append(offset)
            self.entries.append((index, locator))
            parts.append(normalized)
            offset += len(normalized) + 1
        self.text = "\n".join(parts)
        self.lookup = lru_cache(maxsize=16384)(self._lookup)

    def _lookup(self, query):
        hits = []
        pattern = re.escape(query)
        if re.match(r"[0-9]", query):
            pattern = r"(?<![\d.,])" + pattern
        elif re.match(r"[A-Za-z]", query):
            pattern = r"(?<![A-Za-z])" + pattern
        if re.search(r"\d$", query):
            pattern += r"(?![\d.]|\d*,\d)"
        elif re.search(r"[A-Za-z+-]$", query):
            pattern += r"(?![A-Za-z+-])"
        for match in re.finditer(pattern, self.text):
            offset = bisect.bisect_right(self.starts, match.start()) - 1
            index, locator = self.entries[offset]
            hits.append({**self.materials[index], "locator": locator, "query": query})
            # Two independent positions suffice to demonstrate a candidate hit.
            if len(hits) == 2:
                break
        return hits


def build_text_context(materials):
    """Use a path or a {path, material_id?, sha256?, ocr_pages?, ocr_source_sha256?} per material."""
    report, entries = [], []
    for material in materials:
        descriptor = material if isinstance(material, dict) else {"path": material}
        path = Path(descriptor["path"])
        with path.open("rb") as stream:
            digest = hashlib.file_digest(stream, "sha256").hexdigest()
        if descriptor.get("sha256") and descriptor["sha256"].lower() != digest:
            raise ValueError("Registered source digest mismatch")
        start = len(entries)
        for locator, value in _source_records(path, descriptor, digest):
            normalized = _normalize(value)
            if normalized:
                entries.append((len(report), locator, normalized))
        if len(entries) == start:
            raise ValueError("Material contains no searchable content")
        report.append({"material_id": str(descriptor.get("material_id") or descriptor.get("role") or path.name),
                       "sha256": digest, "indexed_locations": len(entries) - start})
    if not report:
        raise ValueError("No registered material provided")
    return TextContext(report, entries)


# Match dates, periods and ratings before quantitative facts so that e.g. a
# changed year in a full reporting date cannot degrade to isolated digits.
_YR = r"(?:19|20)\d{2}"
_DATE = rf"(?:{_YR}年(?:\d{{1,2}}月(?:\d{{1,2}}日?)?|(?:第?[一二三四1234]季度)|[上下]半年|度)?|{_YR}[-./]\d{{1,2}}[-./]\d{{1,2}})"
_RATE = r"(?<![A-Za-z])(?:AAA|AA|A|BBB|BB|B|CCC|CC|C)(?:[+-])?(?![A-Za-z+-])"
_NUMBER = r"[-+]?\d+(?:\.\d+)?(?:%|‰|亿元|万元|元|亿美元|万美元|美元|万股|股|年期|个月|年|月|日|倍|人|户|家|宗|项|期|次|吨|平方米|公里)?"
_PERIOD = r"(?:最近|近|前)[一二两三四五六七八九十\d]+(?:个)?(?:会计年度|年度|年|季度|个月)(?:及[一二两三\d]+期)?"
_REFERENCE = r"[\u4e00-\u9fff]{1,8}〔\d{4}〕\d+号"
_PHONE = r"(?:\+86[- ]?)?0\d{2,3}[-－]\d{7,8}(?:-\d{1,5})?"
_EMAIL = r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}"
_FACT = re.compile(rf"(?P<period>{_PERIOD})|(?P<reference>{_REFERENCE})|(?P<phone>{_PHONE})|"
                   rf"(?P<email>{_EMAIL})|(?P<date>{_DATE})|(?P<rating>{_RATE})|(?P<number>{_NUMBER})")

_SUFFIX = (r"(?:股份有限公司|有限责任公司|集团有限公司|有限公司|普通合伙企业|有限合伙企业|"
           r"人民政府|管理委员会|发展和改革委员会|监督管理委员会|证券交易所|高级人民法院|"
           r"中级人民法院|人民法院|商业银行|财政局|委员会)")
_ORG = re.compile(r"[\u4e00-\u9fffA-Za-z0-9·（）()]{2,44}?" + _SUFFIX)
_PREFIX = re.compile(r"(?:主体为|名称为|更名为|变更为|调整为|发行人为|担保人为|经核查|"
                     r"主要系|来源于|系指|名称[:：]|[:：]|以及|包括|分别为|主要为|"
                     r"由|向|与|及|为|是|称为|委托|聘请|来自)")
_PERSON = re.compile(r"(?:法定代表人|董事长|总经理|负责人|签字人|经办人|联系人)"
                     r"(?:由|为|是|[:：]|变更为|现为)*([\u4e00-\u9fff·]{2,6})(?=[，,。；;、()（）\s]|$)")
_TITLE = re.compile(r"^(?:第[一二三四五六七八九十百千万零〇0-9]+(?:章|节|篇|部分)|"
                    r"\([一二三四五六七八九十百0-9]+\)|[一二三四五六七八九十百0-9]+[、.](?!\d))")
_NAME_START = "赵钱孙李周吴郑王冯陈褚卫蒋沈韩杨朱秦尤许何吕施张孔曹严华金魏陶姜谢邹苏潘葛奚范彭郎鲁韦昌马苗方俞任袁柳鲍史唐费薛雷贺倪汤滕殷罗毕郝安常傅于乐皮齐康伍余顾孟黄穆萧尹姚邵汪祁毛禹董梁杜阮蓝闵季贾路娄危江童颜郭梅盛林刁钟徐邱骆高夏蔡田樊胡凌霍虞万支柯卢莫房裘解应宗丁宣邓郁单杭洪包左石崔吉龚程邢裴陆翁荀羊甄封储靳邴糜松井段富巫乌焦巴弓牧隗山谷车侯全班仰秋仲伊宫宁仇甘祖武符刘黎"

def _terms(text, category=""):
    spans = []
    for m in _FACT.finditer(text):
        # A solitary Latin letter can occur in an exhibit, ticker or series.
        if m.lastgroup == "rating" and len(m.group()) == 1 and not re.search(
            r"评级|级别|信用|等级", text[max(0, m.start()-8):m.end()+8]):
            continue
        spans.append((m.start(), m.end(), m.group()))
    for m in _ORG.finditer(text):
        prefix = list(_PREFIX.finditer(m.group()))
        start = m.start() + (prefix[-1].end() if prefix else 0)
        if m.end() - start >= 5:
            spans.append((start, m.end(), text[start:m.end()]))
    for m in _PERSON.finditer(text):
        if not re.search(r"公司|发行人|董事|负责|经理|变更|确认", m[1]):
            spans.append((*m.span(1), m[1]))
    if category == "人员与签署栏" and re.fullmatch(r"[\u4e00-\u9fff]{2,4}", text):
        if text[0] in _NAME_START and not re.search(r"公司|法人|经理|主任|经办|负责|代表|董事|监事|任期|财务|住所", text):
            spans.append((0, len(text), text))
    return sorted(spans, key=lambda x: (x[0], -(x[1]-x[0])))


def _changed_facts(old, new, category=""):
    # Section/list numbering has no standalone substantive support requirement.
    old, new = (_TITLE.sub("", _normalize(x), count=1) for x in (old, new))
    if not new or new == old:
        return []
    matcher = SequenceMatcher(None, old, new, autojunk=False)
    changes = [(j, k) for op, _, _, j, k in matcher.get_opcodes() if op != "equal"]
    terms = []
    old_counts = Counter(value for _, _, value in _terms(old, category))
    spans = _terms(new, category)
    additions = Counter(value for _, _, value in spans) - old_counts
    for start, end, value in spans:
        if value in additions or any((start < k and j < end) or (j == k and start < j < end) for j, k in changes):
            if value not in terms:
                terms.append(value)
    return terms


def _selection(full, selected, selector):
    prefix, suffix = selector["prefix"], selector["suffix"]
    hits = [i for i in range(len(full) + 1)
            if full.startswith(selected, i) and full[:i].endswith(prefix)
            and full[i + len(selected):].startswith(suffix)]
    if len(hits) != 1:
        raise ValueError("Text selector does not identify a unique source substring")
    return hits[0], hits[0] + len(selected)


def _selected_facts(row):
    # All other edits in this paragraph are held at their target value.
    # This permits a one-digit selection to recover its full date, amount or name.
    selector = row["selector"]
    previous, current = row["old"], row["new"]
    old_pos = _selection(row["old_full"], previous, selector)
    full = row["new_full"]
    start, end = _selection(full, current, selector)
    before_this_edit = full[:start] + previous + full[end:]
    changes = _changed_facts(before_this_edit, full, row.get("group", ""))
    return changes, {"old_range": list(old_pos), "new_range": [start, end]}


def text_row(draft_row, frozen_item, context):
    """Use full changed text from the keyed review row, retaining explicit evidence for each query."""
    def value(*keys):
        for row in (draft_row, frozen_item):
            for key in keys:
                if isinstance(row, dict) and row.get(key) is not None:
                    return str(row[key])
        return ""
    old = value("old_full", "old", "original", "old_value", "original_text")
    new = value("new_full", "new", "target", "new_value", "target_text")
    selected = None
    if draft_row.get("mode") == "selector" or draft_row.get("selector") and "new_full" in draft_row:
        terms, selected = _selected_facts(draft_row)
        old, new = draft_row["old"], draft_row["new"]
    else:
        terms = _changed_facts(old, new, draft_row.get("group", ""))
    hits, missed = [], []
    for term in terms:
        found = context.lookup(term)
        if found:
            hits.extend(found)
        else:
            missed.append(term)
    if not terms:
        label, status = "A5", "unresolved"
        if not new.strip():
            reason = "目标文本为空，原有片段被删除，没有目标事实可检索。"
        elif _normalize(old) == _normalize(new):
            reason = "原稿与目标文字规范化后相同，未提取到变化的事实。"
        else:
            group = draft_row.get("group") or "文字变更"
            reason = f"{group}中未能从新旧差异独立提取数字、名称、评级或日期等事实，交人工复核。"
    elif hits:
        label, status = "候选支持", "unresolved"
        reason = "已定位改变的事实片段，交人工复核其语义、主体和期间。"
    else:
        label, status = "A3候选", "missing"
        reason = "在已登记材料全文中检索改变的事实片段，未找到对应文字，交人工核定。"
    return {"class": label, "recommended_status": status,
            "evidence": {"queries": terms, "hits": hits, "unmatched_queries": missed,
                         "materials": context.materials, "reason": reason,
                         **({"selected_ranges": selected} if selected else {})}}
