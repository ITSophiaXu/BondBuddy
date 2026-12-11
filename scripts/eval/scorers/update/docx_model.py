"""Read a Word document as ordered, locatable blocks in its displayed stories."""
from __future__ import annotations

from collections import Counter, defaultdict, deque
from pathlib import Path
import posixpath
import re
import sys
import unicodedata
from zipfile import ZipFile

from .docx_format import FormatResolver
from .numbers import column_measure
from .periods import parse_period, scan_periods

PRODUCT_PYTHON = str(Path(__file__).resolve().parents[4] / "python")
if PRODUCT_PYTHON not in sys.path:
    sys.path.insert(0, PRODUCT_PYTHON)
from bondbuddy_file_authoring import source_outline
from bondbuddy_file_authoring.check import REV, unwrap
from bondbuddy_file_authoring.word_patch import paragraph_text, q, xml


REL_NS = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
MATH = "{http://schemas.openxmlformats.org/officeDocument/2006/math}"
MC = "{http://schemas.openxmlformats.org/markup-compatibility/2006}"
WORD_NAMESPACES = {
    "http://schemas.openxmlformats.org/wordprocessingml/2006/main",
    "http://schemas.openxmlformats.org/drawingml/2006/main",
    "http://schemas.openxmlformats.org/drawingml/2006/wordprocessingDrawing",
    "urn:schemas-microsoft-com:vml",
}
HEADER_LABELS = {
    "项目", "科目", "会计科目", "报表项目", "财务指标", "主要指标", "指标", "名称",
    "期间", "年度", "报告期", "类别", "类型", "序号", "词语", "术语", "简称", "释义",
}
SUBHEADERS = {"金额", "余额", "比例", "占比", "数额", "比重", "期末数", "期初数", "本期数", "上期数"}
TERM_LABEL = re.compile(r"(?:最近|最新|近)一期(?:末|期末)?|报告期(?:末|各期末)?|报告各期末|报告期间|本期末?")
SEPARATOR = re.compile(r"\s+")
TOC_PAGE = re.compile(r"(?:\t+|[.．·…]{2,}|\s{2,})\s*(?:\d+|[ivxlcdm]+)\s*$", re.I)


def _compact(text):
    return SEPARATOR.sub("", unicodedata.normalize("NFKC", text))


def _units(text):
    found = set()
    for token in re.findall(r"亿元|万元|人民币元|(?<![美欧港日澳加])元|[%％]|倍", _compact(text)):
        found.add({"亿元": "CNY_100M", "万元": "CNY_10K", "人民币元": "CNY", "元": "CNY",
                   "%": "PERCENT", "倍": "TIMES"}[token])
    return found


def _unit(text):
    units = _units(text)
    return next(iter(units)) if len(units) == 1 else None


def _flag(element):
    return element is not None and element.get(q("val"), "1").lower() not in ("0", "false", "off")


def _int(element, attribute, default):
    value = element.get(q(attribute)) if element is not None else None
    try:
        return int(value)
    except (ValueError, TypeError):
        return default


def _choose_alternates(root):
    # Word's drawing and VML fallback frequently carry the exact same text box.
    for alternate in list(root.iter(MC + "AlternateContent")):
        parent = alternate.getparent()
        if parent is None:
            continue
        selected = alternate.find(MC + "Fallback")
        for choice in alternate.findall(MC + "Choice"):
            required = [choice.nsmap.get(prefix, "") for prefix in choice.get("Requires", "").split()]
            if required and all(uri in WORD_NAMESPACES or uri.startswith(
                    ("http://schemas.microsoft.com/office/word/", "http://schemas.microsoft.com/office/drawing/"))
                    for uri in required):
                selected = choice
                break
        index = parent.index(alternate)
        parent.remove(alternate)
        if selected is not None:
            for child in list(selected):
                parent.insert(index, child)
                index += 1


def _accept_current(root):
    """Project the current Word view, including deleted paragraph marks."""
    joins = []
    for mark in list(root.iter(*REV)):
        parent = mark.getparent()
        if parent is None:
            continue
        if mark.tag == q("cellDel") or (mark.tag == q("del") and parent.tag == q("trPr")):
            owner = parent.getparent()
            if owner is not None and owner.getparent() is not None:
                owner.getparent().remove(owner)
        elif mark.tag == q("cellMerge"):
            # The annotation gives the accepted merge state when no current
            # tcPr/vMerge was materialized by the producer.
            value = {"cont": "continue", "rest": "restart"}.get(mark.get(q("vMerge")))
            if value and parent.find(q("vMerge")) is None:
                current = parent.makeelement(q("vMerge"))
                current.set(q("val"), value)
                parent.append(current)
            parent.remove(mark)
        elif parent.tag in {q("pPr"), q("rPr"), q("tcPr"), q("trPr")}:
            if (mark.tag == q("del") and parent.tag == q("rPr") and
                    parent.getparent() is not None and parent.getparent().tag == q("pPr")):
                joins.append(parent.getparent().getparent())
            parent.remove(mark)
        elif mark.tag in {q("ins"), q("moveTo")}:
            unwrap(mark)
        else:
            # Deleted/moved-from content and snapshots such as tblPrChange are old.
            parent.remove(mark)
    for first in reversed(joins):
        if first is None or first.getparent() is None:
            continue
        second = first.getnext()
        if second is None or second.tag != q("p"):
            continue
        # The following, surviving paragraph mark supplies paragraph properties.
        old = first.find(q("pPr"))
        if old is not None:
            first.remove(old)
        props = second.find(q("pPr"))
        if props is not None:
            first.insert(0, props)
        for child in list(second):
            first.append(child)
        second.getparent().remove(second)


def _descendants(container, wanted, barriers):
    """Traverse wrappers such as content controls, stopping at owned subtrees."""
    for child in container:
        if child.tag in wanted:
            yield child
        elif child.tag not in barriers:
            yield from _descendants(child, wanted, barriers)


def _column_periods(parts, glossary):
    for text in reversed(parts):
        period = parse_period(text, glossary_terms=glossary)
        if period is not None:
            return [period]
        found = []
        for span in scan_periods(text, glossary_terms=glossary):
            if span["period"] and span["period"] not in found:
                found.append(span["period"])
        if found:
            return found
    return []


def _is_header(row, leading, glossary):
    if row["marked_header"]:
        return True
    texts = [_compact(c["text"]) for c in row["cells"] if c["text"].strip()]
    if not texts:
        return False
    if TERM_LABEL.fullmatch(texts[0]) and (glossary or len(texts) > 1 and texts[1] in {"指", "是", "指称"}):
        return False
    if leading and texts[0] in HEADER_LABELS:
        return True
    def column_label(text):
        return (column_measure(text) is not None or re.split(r"[（(]", text, maxsplit=1)[0] in SUBHEADERS or
                re.match(r"^(?:(?:截至)?(?:19|20)\d{2}(?:年|[./-]\d)|期[初末](?:余额|数))", text))
    return all(column_label(t) for t in texts)


def _title(text):
    value = text.strip()
    for pattern in (source_outline.CHAPTER, re.compile(r"^\d+(?:[.．]\d+)+(?=\s|[、．.)）])(?:[、．.)）])?\s*"),
                    source_outline.SECTION):
        prefix = pattern.match(value)
        if prefix:
            return value[prefix.end():].strip() or value
    return value


def _formula(paragraph, text):
    if "=" not in text and "＝" not in text:
        return None
    known = source_outline.financial_formula_field(paragraph)
    if known is not None:
        return known
    # Standalone, unnumbered notes are common in OOXML typed by hand. Preserve
    # even an unfamiliar RHS for the evidence-based formula parser in M2a.
    match = re.fullmatch(r"\s*(?:注[:：]\s*)?(?:(\d{1,3})[、．.]\s*)?([^=＝]{1,40})[=＝]\s*(.+)", text, re.S)
    if match is None:
        return None
    label = _compact(match[2])
    if label not in source_outline.FINANCIAL_FORMULA_LABELS:
        return None
    return {"number": int(match[1]) if match[1] else None, "marker": None,
            "label": label, "expression": SEPARATOR.sub("", match[3])}


def _dominant_paragraph(paragraphs):
    if not paragraphs:
        return None, ""
    texts = [paragraph_text(p) for p in paragraphs]
    main = max(range(len(texts)), key=lambda index: len(texts[index].strip()))
    return paragraphs[main], "\n".join(texts)


def _math_argument(tokens):
    """Keep operand precedence when a two-dimensional object is written inline."""
    text = "".join(token if isinstance(token, str) else "".join(token.itertext(q("t"))) for token in tokens)
    if not text:
        return []
    # A following run can visually sit outside an exponent or a denominator.
    # Delimit even a multi-letter operand so A^B followed by C differs from A^(BC).
    return tokens if len(text) == 1 and text.isalnum() else ["(", *tokens, ")"]


def _math_tokens(node):
    """Keep original styled runs and add linear equivalents for native math operators."""
    if node is None or not isinstance(node.tag, str):
        return []
    if node.tag in {MATH + "r", q("r")}:
        node.tag = q("r")
        for literal in node.findall(MATH + "t"):
            literal.tag = q("t")
        return [node]

    kind = node.tag.rsplit("}", 1)[-1]
    if kind.endswith("Pr"):
        return []

    def slot(name):
        return _math_tokens(node.find(MATH + name))

    def property_value(name, default):
        prop = node.find(MATH + kind + "Pr/" + MATH + name)
        return default if prop is None else prop.get(MATH + "val", "1")

    def enabled(name):
        return property_value(name, "0").lower() not in ("0", "false", "off")

    def script(name, marker):
        value = _math_argument(slot(name))
        return [marker, *value] if value else []

    def separated(name, separator):
        result = []
        for index, value in enumerate(node.findall(MATH + name)):
            if index:
                result.append(separator)
            result.extend(_math_tokens(value))
        return result

    if kind == "f":
        if property_value("type", "bar") == "noBar":
            return ["(", *slot("num"), "¦", *slot("den"), ")"]
        return [*_math_argument(slot("num")), "/", *_math_argument(slot("den"))]
    if kind in {"sSup", "sSub", "sSubSup", "sPre"}:
        base = _math_argument(slot("e"))
        if kind == "sPre":
            return ["_(", *slot("sub"), ")^(", *slot("sup"), ")", *base]
        return [*base, *script("sub", "_"), *script("sup", "^")]
    if kind == "rad":
        degree = [] if enabled("degHide") else _math_argument(slot("deg"))
        return ["√", *(["[", *degree, "]"] if degree else []), "(", *slot("e"), ")"]
    if kind == "d":
        return [property_value("begChr", "("), *separated("e", property_value("sepChr", "|")),
                property_value("endChr", ")")]
    if kind == "nary":
        lower = [] if enabled("subHide") else script("sub", "_")
        upper = [] if enabled("supHide") else script("sup", "^")
        return [property_value("chr", "∫"), *lower, *upper, "(", *slot("e"), ")"]
    if kind in {"limLow", "limUpp"}:
        return [*_math_argument(slot("e")), *script("lim", "_" if kind == "limLow" else "^")]
    if kind == "func":
        return [*slot("fName"), "(", *slot("e"), ")"]
    if kind in {"acc", "bar", "groupChr"}:
        mark = {"acc": "\u0302", "bar": "\u0305", "groupChr": "⏟"}[kind]
        if kind == "bar" and property_value("pos", "top") == "bot":
            mark = "\u0332"
        return [*_math_argument(slot("e")), property_value("chr", mark)]
    if kind == "m":
        return ["[", *separated("mr", ";"), "]"]
    if kind == "mr":
        return separated("e", ",")
    if kind == "eqArr":
        return separated("e", "\n")
    if kind == "phant" and property_value("show", "1").lower() in ("0", "false", "off"):
        return []
    return [token for child in node for token in _math_tokens(child)]


class _Reader:
    def __init__(self, book):
        names = set(book.namelist())
        if "word/document.xml" not in names:
            raise ValueError("WORD_PACKAGE_INVALID")
        rels_name = "word/_rels/document.xml.rels"
        rels = book.read(rels_name) if rels_name in names else b"<Relationships/>"
        self.related = {}
        self.relation_types = {}
        for rel in xml(rels):
            if rel.get("TargetMode", "").lower() == "external":
                continue
            target = rel.get("Target", "")
            part = posixpath.normpath(target.lstrip("/") if target.startswith("/") else posixpath.join("word", target))
            if part in names:
                self.related[rel.get("Id")] = part
                self.relation_types[rel.get("Id")] = rel.get("Type", "").rsplit("/", 1)[-1]
        needed = {name for name in names if re.fullmatch(
            r"word/(?:styles|numbering|settings|theme/[^/]+)\.xml", name)}
        needed.add("word/document.xml")
        needed.update(part for id_, part in self.related.items() if self.relation_types[id_] in {
            "header", "footer", "footnotes", "endnotes", "styles", "numbering", "settings", "theme"})
        self.parts = {name: book.read(name) for name in sorted(needed)}
        self.parts[rels_name] = rels
        # The existing outline and format helpers read standard style-part names.
        for id_, part in self.related.items():
            role = self.relation_types[id_]
            if role in {"styles", "numbering", "settings", "theme"}:
                name = "word/theme/theme1.xml" if role == "theme" else f"word/{role}.xml"
                self.parts.setdefault(name, self.parts[part])
        self.fmt = FormatResolver(self.parts)
        self.styles = self.fmt.styles.get("paragraph", {})
        self.hidden_default = self.fmt.default_rpr is not None and _flag(self.fmt.default_rpr.find(q("vanish")))
        self.hidden_styles = self.hidden_default or any(
            style.find(".//" + q("vanish")) is not None
            for styles in self.fmt.styles.values() for style in styles.values())
        self.projected_paragraphs = set()
        self.hidden_cache = {}
        self.model = {key: [] for key in ("paragraphs", "tables", "sections", "headings", "toc", "formula_notes")}
        self.by_part = {}
        self.xml_indices = {}
        self.order = 0
        self.ordinals = Counter()
        self.boxes = Counter()
        self.notes = {"footnote": {}, "endnote": {}}
        self.definitions = defaultdict(list)

    def part(self, name):
        if name not in self.by_part:
            root = xml(self.parts[name])
            # Retain physical indices in the original XML, before accepting revisions.
            counts = Counter()
            owner_tags = {q("tr"): q("tbl"), q("tc"): q("tr")}
            for node in root.iter(q("p"), q("tbl"), q("tr"), q("tc"), q("sectPr")):
                owner_tag = owner_tags.get(node.tag)
                owner = next(node.iterancestors(owner_tag), None) if owner_tag is not None else None
                key = node.tag, owner
                self.xml_indices[node] = counts[key]
                counts[key] += 1
            _choose_alternates(root)
            _accept_current(root)
            special = self.hidden_styles or next(root.iter(MATH + "oMath", MATH + "r", q("vanish")), None) is not None
            if special:
                self.project_display_text(root)
            self.by_part[name] = root
        return self.by_part[name]

    def project_display_text(self, root):
        # Resolve visibility before reading math arguments or choosing numeric evidence.
        for run in list(root.iter(q("r"), MATH + "r")):
            props = run.find(q("rPr"))
            direct = props.find(q("vanish")) if props is not None else None
            hidden = _flag(direct) if direct is not None else self.hidden_styles and self.inherited_hidden(run, props)
            if hidden:
                self.projected_paragraphs.add(next(run.iterancestors(q("p")), None))
                run.getparent().remove(run)
        for equation in list(root.iter(MATH + "oMath")):
            self.projected_paragraphs.add(next(equation.iterancestors(q("p")), None))
            parent = equation.getparent()
            index = parent.index(equation)
            for token in _math_tokens(equation):
                if isinstance(token, str):
                    run = parent.makeelement(q("r"))
                    run.append(parent.makeelement(q("t")))
                    run[0].text = token
                else:
                    run = token
                parent.insert(index, run)
                index += 1
            parent.remove(equation)

    def inherited_hidden(self, run, props):
        def style_id(element, path, kind):
            style = element.find(path) if element is not None else None
            return style.get(q("val")) if style is not None else self.fmt.defaults.get(kind)

        paragraph = next(run.iterancestors(q("p")), None)
        p_style = style_id(paragraph, q("pPr") + "/" + q("pStyle"), "paragraph")
        c_style = style_id(props, q("rStyle"), "character")
        table = next(run.iterancestors(q("tbl")), None)
        table_style, conditions = None, ()
        if table is not None:
            table_style = style_id(table, q("tblPr") + "/" + q("tblStyle"), "table")
            conditions = self.fmt._table_conditions(table, table_style, next(run.iterancestors(q("tc")), None))
        key = (table_style, conditions, p_style, c_style)
        if key not in self.hidden_cache:
            table_styles = self.fmt._chain("table", table_style)
            layers = list(table_styles)
            for condition in conditions:
                layers.extend(part for style in table_styles for part in style.findall(q("tblStylePr"))
                              if part.get(q("type")) == condition)
            layers.extend(self.fmt._chain("paragraph", p_style))
            layers.extend(self.fmt._chain("character", c_style))
            # vanish is a toggle inside the style cascade and an absolute switch on a run.
            hidden = self.hidden_default
            for layer in layers:
                if _flag(layer.find(q("rPr") + "/" + q("vanish"))):
                    hidden = not hidden
            self.hidden_cache[key] = hidden
        return self.hidden_cache[key]

    def block(self, node, part, story, section, kind):
        self.order += 1
        if node in self.projected_paragraphs:
            self.model["uses_display_view"] = True
        key = (story, tuple(section), kind)
        self.ordinals[key] += 1
        return {"order": self.order, "story": story, "section": list(section), "ordinal": self.ordinals[key],
                "locator": {"part": part, kind: self.xml_indices[node]}}

    def cell(self, elem, row, table_locator, start, span):
        paras = list(_descendants(elem, {q("p")}, {q("tbl"), q("txbxContent")}))
        if self.projected_paragraphs and not self.projected_paragraphs.isdisjoint(paras):
            self.model["uses_display_view"] = True
        main, text = _dominant_paragraph(paras)
        locator = {**table_locator, "row": self.xml_indices[row], "cell": self.xml_indices[elem]}
        width = elem.find(q("tcPr") + "/" + q("tcW"))
        twips = _int(width, "w", None) if width is not None and width.get(q("type"), "dxa") == "dxa" else None
        return {"col_start": start, "col_span": span, "row_span": 1, "text": text, "locator": locator,
                "format": self.fmt.paragraph(main) if main is not None else {}, "unit": _unit(text),
                "width_twip": twips}

    def table(self, elem, block, caption, context_unit, section_format):
        widths = [_int(col, "w", None) for col in elem.findall(q("tblGrid") + "/" + q("gridCol"))]
        rows, grid, previous_merges = [], [], {}
        width = len(widths)
        for index, row_node in enumerate(_descendants(elem, {q("tr")}, {q("tbl"), q("tc"), q("txbxContent")})):
            cells, logical, next_merges = [], {}, {}
            col = max(0, _int(row_node.find(q("trPr") + "/" + q("gridBefore")), "val", 0))
            for cell_node in _descendants(row_node, {q("tc")}, {q("tbl"), q("tr"), q("txbxContent")}):
                props = cell_node.find(q("tcPr"))
                span = max(1, _int(props.find(q("gridSpan")) if props is not None else None, "val", 1))
                if col + span > 16384:
                    raise ValueError("WORD_TABLE_GRID_INVALID")
                merge = props.find(q("vMerge")) if props is not None else None
                owner = previous_merges.get((col, span)) if merge is not None and merge.get(q("val")) != "restart" else None
                if owner is None:
                    owner = self.cell(cell_node, row_node, block["locator"], col, span)
                    cells.append(owner)
                else:
                    owner["row_span"] += 1
                if merge is not None:
                    next_merges[col, span] = owner
                for logical_col in range(col, col + span):
                    logical[logical_col] = owner
                col += span
            row_width = col + max(0, _int(row_node.find(q("trPr") + "/" + q("gridAfter")), "val", 0))
            if row_width > 16384:
                raise ValueError("WORD_TABLE_GRID_INVALID")
            width = max(width, row_width)
            label = logical.get(0, {}).get("text", "").strip()
            rows.append({"index": index, "label": label, "cells": cells,
                         "marked_header": _flag(row_node.find(q("trPr") + "/" + q("tblHeader")))})
            grid.append(logical)
            previous_merges = next_merges
        declared_units = _units(caption)
        if not declared_units and context_unit:
            declared_units = {context_unit}
        unit = next(iter(declared_units)) if len(declared_units) == 1 else None
        glossary = any("释义" in label for label in [caption, *block["section"]])
        prefix = True
        for index, row in enumerate(rows):
            header = _is_header(row, index == 0, glossary)
            # A caption spread across columns may precede the real header row.
            if index == 0 and not header and len(row["cells"]) == 1 and row["cells"][0]["col_span"] > 1 and len(rows) > 1:
                header = _is_header(rows[1], True, glossary)
            if prefix and index and rows[index-1]["is_header"] and row["label"] in HEADER_LABELS:
                header = header or _is_header(row, True, glossary)
            row["is_header"] = prefix and header
            prefix = row["is_header"]
            del row["marked_header"]
        columns = []
        for col in range(width):
            parts, data = [], []
            seen = set()
            for row, logical in zip(rows, grid):
                cell = logical.get(col)
                if cell is None or id(cell) in seen:
                    continue
                seen.add(id(cell))
                text = cell["text"].strip()
                if row["is_header"]:
                    if text and (not parts or text != parts[-1]):
                        parts.append(text)
                elif cell["col_start"] == col:
                    data.append(cell)
            width_twip = widths[col] if col < len(widths) else None
            if width_twip is None:
                cell_widths = {c["width_twip"] for c in data if c["col_span"] == 1 and c["width_twip"] is not None}
                if len(cell_widths) == 1:
                    width_twip = cell_widths.pop()
            header = " / ".join(parts)
            column_unit = _unit(header)
            measure = column_measure(header)
            if measure and not column_unit:
                candidates = {u for u in declared_units if (u.startswith("CNY") if measure == "amount" else u == "PERCENT")}
                if len(candidates) == 1:
                    column_unit = candidates.pop()
            columns.append({"index": col, "header": header, "header_parts": parts, "period": None,
                            "width_twip": width_twip, "unit": column_unit, "measure": measure,
                            "format": self.fmt.column(width_twip, data)})
        for row in rows:
            row_unit = _unit(row["label"])
            for cell in row["cells"]:
                if cell["col_start"] > 0:
                    cell["unit"] = cell["unit"] or row_unit or columns[cell["col_start"]]["unit"] or unit
        return {**block, "caption": caption, "unit": unit, "columns": columns, "rows": rows,
                "format": self.fmt.table(elem, rows, section_format)}

    def glossary_table(self, table):
        in_glossary = any("释义" in s for s in [table["caption"], *table["section"]])
        for row in table["rows"]:
            cells = [c["text"].strip() for c in row["cells"]]
            if row["is_header"] or len(cells) < 2:
                continue
            key = _compact(cells[0])
            if not key or len(key) > 80:
                continue
            has_link = len(cells) > 2 and _compact(cells[1]) in {"指", "是", "指称"}
            if in_glossary or has_link or TERM_LABEL.fullmatch(key):
                values = [s for s in cells[1:] if s and _compact(s) not in {"指", "是", "指称"}]
                if len(values) == 1:
                    self.add_definition(key, values[0])

    def add_definition(self, key, value):
        for term in re.split(r"[/、，,]|或称|亦称", key):
            term = term.strip("“”‘’\"《》")
            if term and value and value not in self.definitions[term]:
                self.definitions[term].append(value)

    def story(self, root, part, story, initial_section, section_format, *, main=False):
        # outline_resolved is the same implementation used by source_outline.outline;
        # the accepted tree is already in memory and its element indices map to XML.
        if main:
            outline = source_outline.outline_resolved(root, self.styles)
            elements = list(root.iter(q("p")))
            headings = {elements[h["paragraph"]]: h for h in outline["headings"]}
            toc = deque(entry["text"] for entry in outline["toc"])
        else:
            headings, toc = {}, deque()
        section = list(initial_section)
        titles = []
        previous = ""
        preceding = ""
        context_unit = None
        blocks = _descendants(root, {q("p"), q("tbl"), q("sectPr")}, {q("txbxContent")})
        for elem in blocks:
            if elem.tag == q("sectPr"):
                self.append_section(elem, part, story, section)
                continue
            if elem.tag == q("tbl"):
                unit_note = re.fullmatch(r"\(?(?:(?:金额|货币)?单位:?)?(?:人民币)?[亿万]?元"
                                         r"(?:[、,/和及](?:人民币)?(?:[亿万]?元|%|倍))*\)?[。.]?", _compact(previous))
                title = preceding if unit_note and preceding else previous
                self.append_table(elem, part, story, section, previous, context_unit, section_format, title)
                continue
            text = paragraph_text(elem)
            heading = headings.get(elem)
            if heading is not None:
                level = heading["level"]
                while titles and titles[-1][0] >= level:
                    titles.pop()
                titles.append((level, _title(text)))
                section = list(initial_section) + [title for _, title in titles]
                previous = ""
                preceding = ""
                context_unit = None
            entry = self.block(elem, part, story, section, "paragraph")
            style = elem.find(q("pPr") + "/" + q("pStyle"))
            entry.update(text=text, style_id=style.get(q("val")) if style is not None else None,
                         level=heading["level"] if heading is not None else None, role="paragraph",
                         format=self.fmt.paragraph(elem))
            self.model["paragraphs"].append(entry)
            if heading is not None:
                entry.update(role="heading", numbering=heading["numbering"])
                self.model["headings"].append(entry)
            elif toc and TOC_PAGE.sub("", text.strip()).strip() == toc[0]:
                entry["role"] = "toc"
                self.model["toc"].append({**entry, "text": toc.popleft()})
            else:
                formula = _formula(elem, text)
                if formula is not None:
                    entry["role"] = "formula_note"
                    self.model["formula_notes"].append({**entry, **formula})
            self.auxiliary(elem, part, story, section, section_format)
            if text.strip():
                preceding, previous = previous, text.strip()
                compact = _compact(text)
                if re.search(r"本[节章文].{0,12}金额|除另有说明|(?:币种|金额)单位", compact):
                    context_unit = _unit(text) or context_unit
                if main:
                    term = re.match(r"^(" + TERM_LABEL.pattern + r")(?:[：:]|指|是|为)+(.+)", compact)
                    if term:
                        self.add_definition(term[1], term[2])
            if main:
                boundary = elem.find(q("pPr") + "/" + q("sectPr"))
                if boundary is not None:
                    self.append_section(boundary, part, story, section)
                    section_format = self.section_formats[min(len(self.model["sections"]), len(self.section_formats)-1)]

    def append_section(self, elem, part, story, section):
        item = self.block(elem, part, story, section, "word_section")
        index = len(self.model["sections"])
        item.update(ordinal=index + 1, format=self.section_formats[index])
        self.model["sections"].append(item)

    def append_table(self, elem, part, story, section, caption, context_unit, section_format, title=""):
        block = self.block(elem, part, story, section, "table")
        data = self.table(elem, block, caption, context_unit, section_format)
        data["title"] = title or caption
        self.model["tables"].append(data)
        if story == "body":
            self.glossary_table(data)
        self.auxiliary(elem, part, story, section, section_format, barriers={q("tbl")})
        for nested in _descendants(elem, {q("tbl")}, {q("txbxContent")}):
            self.append_table(nested, part, story, section, "", data["unit"], section_format)

    def auxiliary(self, elem, part, story, section, section_format, barriers=frozenset()):
        targets = {q("txbxContent"), q("footnoteReference"), q("endnoteReference")}
        for child in _descendants(elem, targets, barriers):
            if child.tag == q("txbxContent"):
                self.boxes[story] += 1
                self.story(child, part, f"{story}/textbox:{self.boxes[story]}", section, section_format)
            else:
                key = "footnote" if child.tag == q("footnoteReference") else "endnote"
                self.notes[key].setdefault(child.get(q("id")), (list(section), section_format))

    def read(self):
        self.model["uses_display_view"] = False
        main_part = "word/document.xml"
        root = self.part(main_part)
        if root.tag != q("document") or root.find(q("body")) is None:
            raise ValueError("WORD_PACKAGE_INVALID")
        body = root.find(q("body"))
        boundaries = [elem for elem in body.iter(q("sectPr"))
                      if elem.getparent() is body or elem.getparent().tag == q("pPr") and
                      all(a.tag not in {q("tc"), q("txbxContent")} for a in elem.iterancestors())]
        self.section_formats = []
        referenced = {}
        for index, boundary in enumerate(boundaries, 1):
            previous = self.section_formats[-1] if self.section_formats else None
            self.section_formats.append(self.fmt.section(boundary, previous=previous))
            for child in boundary:
                if child.tag not in (q("headerReference"), q("footerReference")):
                    continue
                part = self.related.get(child.get(f"{{{REL_NS}}}id"))
                if part in self.parts:
                    role = "header" if child.tag == q("headerReference") else "footer"
                    referenced.setdefault(part, (f"{role}:{index}:{child.get(q('type'), 'default')}", index-1))
        # Word also has an implicit final section when its properties are omitted.
        if not boundaries or boundaries[-1].getparent() is not body:
            previous = self.section_formats[-1] if self.section_formats else None
            self.section_formats.append(self.fmt.section(None, previous=previous))
        self.story(body, main_part, "body", [], self.section_formats[0], main=True)
        if len(self.model["sections"]) < len(self.section_formats):
            self.order += 1
            self.model["sections"].append({"ordinal": len(self.section_formats), "order": self.order,
                                          "section": [], "story": "body", "format": self.section_formats[-1],
                                          "locator": {"part": main_part, "implicit_section": True}})
        for part, (story, section_index) in referenced.items():
            self.story(self.part(part), part, story, [], self.section_formats[section_index])
        for kind, refs in self.notes.items():
            part = next((self.related[id_] for id_, role in self.relation_types.items() if role == kind+"s"), None)
            if part is None or not refs:
                continue
            contents = {n.get(q("id")): n for n in self.part(part).findall(q(kind))}
            for ordinal, (note_id, (section, fmt)) in enumerate(list(refs.items()), 1):
                if note_id in contents:
                    self.story(contents[note_id], part, f"{kind}:{ordinal}", section, fmt)
        glossary = {key: values[0] for key, values in self.definitions.items() if len(values) == 1}
        self.model["glossary_terms"] = glossary
        self.model["glossary_conflicts"] = {k: v for k, v in self.definitions.items() if len(v) > 1}
        for table in self.model["tables"]:
            for column in table["columns"]:
                meanings = _column_periods(column["header_parts"], glossary)
                column["periods"] = meanings
                # Mixed indicator headers can explicitly state a flow and a stock
                # with the same cutoff. Keep both meanings for row-level lookup.
                if meanings and len({p["end"] for p in meanings}) == 1:
                    column["period"] = meanings[0]
        return self.model


def read_docx(path):
    """Parse a DOCX into JSON-compatible block records without modifying the input."""
    with ZipFile(path) as book:
        return _Reader(book).read()
