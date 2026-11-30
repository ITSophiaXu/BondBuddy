"""Resolve the Word properties used by the four-dimensional update scorer."""

from __future__ import annotations

from collections import Counter
from functools import lru_cache
import posixpath
import re
import unicodedata

from python.bondbuddy_file_authoring.word_patch import leaves, q, xml
from .config import COLUMN_SHARE_POINTS, FONT_ALIASES, LENGTH_TOLERANCE_TWIP, TABLE_WIDTH_PERCENT
from .numbers import parse_number


DRAWING = "{http://schemas.openxmlformats.org/drawingml/2006/main}"
REL_ID = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}id"
RELATIONSHIP = "{http://schemas.openxmlformats.org/package/2006/relationships}Relationship"
FALSE = {"false", "0", "off", "no"}
INDENTS = ("indent_left_twip", "indent_right_twip", "first_line_twip")
SPACES = ("before_twip", "after_twip")
MARGINS = ("top", "bottom", "left", "right", "gutter", "header", "footer")


def _attr(node, key, default=None):
    return node.get(q(key), default) if node is not None else default


def _child(node, name):
    return node.find(q(name)) if node is not None else None


def _on(value):
    return value is not None and value.lower() not in FALSE


def _int(value):
    try:
        return int(value)
    except (ValueError, TypeError):
        return None


def _font(name):
    if not name:
        return None
    name = unicodedata.normalize("NFKC", name).strip()
    return FONT_ALIASES.get(name.casefold(), name)


def _winner(weighted, default=None):
    """First occurrence breaks ties, independently of dictionary/hash ordering."""
    counts = Counter()
    for value, weight in weighted:
        if weight and value is not None:
            counts[value] += weight
    return counts.most_common(1)[0][0] if counts else default


def _width(node, body_width):
    kind, raw = _attr(node, "type", "dxa"), _attr(node, "w")
    if raw is None:
        return None
    if kind == "dxa":
        return _int(raw)
    if kind == "pct" and body_width is not None:
        # Transitional OOXML stores fiftieths of a percent; strict producers
        # may write a percent sign.
        try:
            ratio = float(raw[:-1]) / 100 if raw.endswith("%") else int(raw) / 5000
        except ValueError:
            return None
        return round(body_width * ratio)
    return None


def number_display(text):
    """Return observable number-format properties of a cell's complete text."""
    number = parse_number(text, context="cell")
    if number["status"] != "value":
        return None
    token = "".join(unicodedata.normalize("NFKC", number["raw"]).split())
    if not re.search(r"\d", token):  # A zero dash discloses no decimal or grouping convention.
        return None
    integer = token.partition(".")[0]
    sign = "parentheses" if token.startswith("(") else "minus" if token.startswith(("-", "−")) else None
    return {
        "decimal_places": number["decimal_places"],
        "thousands": "," in integer if sum(c.isdigit() for c in integer) >= 4 else None,
        "negative_style": sign,
    }


def _numeric_cell(cell):
    return parse_number(cell.get("text"), context="cell")["status"] in ("value", "marker")


class FormatResolver:
    """Per-document style, numbering, theme and relationship lookup."""

    def __init__(self, parts):
        def part(name):
            data = parts.get(name)
            if isinstance(data, (bytes, bytearray)):
                return xml(data)
            return data

        styles = part("word/styles.xml")
        style_nodes = styles.findall(q("style")) if styles is not None else []
        self.styles = {}
        self.defaults = {}
        for node in style_nodes:
            style_id = _attr(node, "styleId")
            if not style_id:
                continue
            # Some Word producers reuse an ID across paragraph, character and table styles.
            style_type = _attr(node, "type", "paragraph")
            self.styles.setdefault(style_type, {})[style_id] = node
            if _on(_attr(node, "default")):
                self.defaults[style_type] = style_id
        defaults = _child(styles, "docDefaults")
        self.default_rpr = _child(_child(defaults, "rPrDefault"), "rPr")
        self.default_ppr = _child(_child(defaults, "pPrDefault"), "pPr")
        numbering = part("word/numbering.xml")
        self.nums = {}
        self.abstract = {}
        if numbering is not None:
            self.nums = {_attr(n, "numId"): n for n in numbering.findall(q("num"))}
            self.abstract = {_attr(n, "abstractNumId"): n for n in numbering.findall(q("abstractNum"))}
        theme = part("word/theme/theme1.xml")
        self.theme = {}
        if theme is not None:
            for group in ("minor", "major"):
                node = theme.find(".//" + DRAWING + group + "Font")
                if node is not None:
                    self.theme[group] = {
                        child.get("script") or child.tag.removeprefix(DRAWING): child.get("typeface")
                        for child in node if isinstance(child.tag, str) and child.get("typeface")
                    }
        lang = _child(part("word/settings.xml"), "themeFontLang")
        self.east_asia_lang = _attr(lang, "eastAsia", "zh-CN")
        self.related = set()
        relationships = part("word/_rels/document.xml.rels")
        if relationships is not None:
            for rel in relationships.findall(RELATIONSHIP):
                if rel.get("TargetMode") == "External":
                    continue
                target = rel.get("Target", "")
                path = posixpath.normpath(posixpath.join("word", target)).lstrip("/")
                if path in parts:
                    self.related.add(rel.get("Id"))
        # Keep caches local to the document, so one scorer process can release
        # previous cases and their private XML.
        self._chain = lru_cache(maxsize=None)(self._style_chain)
        self._base = lru_cache(maxsize=1024)(self._style_base)
        self._levels = lru_cache(maxsize=256)(self._number_levels)
        self._conditional_cells = {}

    def _style_chain(self, style_type, style_id):
        styles = self.styles.get(style_type, {})
        result, seen = [], set()
        while style_id in styles and style_id not in seen:
            seen.add(style_id)
            definition = styles[style_id]
            result.append(definition)
            style_id = _attr(_child(definition, "basedOn"), "val")
        return tuple(reversed(result))

    def _number_levels(self, num_id, level):
        num = self.nums.get(num_id)
        if num is None or num_id == "0":
            return ()
        abstract = self.abstract.get(_attr(_child(num, "abstractNumId"), "val"))
        base = next((n for n in abstract.findall(q("lvl")) if _attr(n, "ilvl") == level),
                    None) if abstract is not None else None
        override = next((n for n in num.findall(q("lvlOverride")) if _attr(n, "ilvl") == level), None)
        return tuple(n for n in (base, _child(override, "lvl")) if n is not None)

    @staticmethod
    def _run_props(out, props, *, style=False):
        if props is None:
            return
        fonts = props.find(q("rFonts"))
        for key in ("ascii", "hAnsi", "eastAsia"):
            theme, face = _attr(fonts, key + "Theme"), _attr(fonts, key)
            if theme or face:
                out[key] = ("theme", theme) if theme else ("face", face)
        size = _int(_attr(props.find(q("sz")), "val"))
        if size is not None:
            out["font_size_pt"] = size / 2
        bold = props.find(q("b"))
        if bold is not None:
            value = _on(_attr(bold, "val", "1"))
            if not style:
                out["bold"] = value
            elif value:
                # OOXML bold is a toggle inside a style definition.
                out["bold"] = not out.get("bold", False)
        language = _attr(props.find(q("lang")), "eastAsia")
        if language:
            out["language"] = language

    @staticmethod
    def _paragraph_props(out, props):
        if props is None:
            return
        for tag in ("jc", "bidi"):
            child = props.find(q(tag))
            if child is not None:
                out[tag] = _attr(child, "val", "1")
        ind = props.find(q("ind"))
        for key, names in (
            ("indent_left_twip", ("left", "start")),
            ("indent_right_twip", ("right", "end")),
            ("first_line_twip", ("firstLine", "hanging")),
        ):
            for name in names:
                value, chars = _int(_attr(ind, name)), _int(_attr(ind, name + "Chars"))
                if chars is not None or value is not None:
                    sign = -1 if name == "hanging" else 1
                    out[key] = (sign * chars, "chars") if chars is not None else sign * value
        spacing = props.find(q("spacing"))
        for name in ("before", "after"):
            twips, lines = _int(_attr(spacing, name)), _int(_attr(spacing, name + "Lines"))
            if lines is not None or twips is not None:
                out[name + "_twip"] = (lines, "lines") if lines else twips or 0
            auto = _attr(spacing, name + "Autospacing")
            if auto is not None:
                out[name + "_auto"] = _on(auto)
        for name in ("line", "lineRule"):
            value = _attr(spacing, name)
            if value is not None:
                out[name] = _int(value) if name == "line" else value
        num = props.find(q("numPr"))
        for key in ("numId", "ilvl"):
            value = _attr(_child(num, key), "val")
            if value is not None:
                out[key] = value

    def _table_conditions(self, table, style_id, cell):
        if cell is None or not style_id:
            return ()
        if table in self._conditional_cells:
            return self._conditional_cells[table].get(cell, ())
        styles = self._chain("table", style_id)
        by_cell = {}
        self._conditional_cells[table] = by_cell
        if not any(s.find(q("tblStylePr")) is not None for s in styles):
            return ()
        props = [_child(s, "tblPr") for s in styles] + [_child(table, "tblPr")]
        flags = {"firstRow": False, "lastRow": False, "firstColumn": False,
                 "lastColumn": False, "noHBand": False, "noVBand": False}
        row_size = col_size = 1
        for layer in props:
            look = _child(layer, "tblLook")
            mask = _attr(look, "val")
            for index, key in enumerate(flags):
                if mask and re.fullmatch(r"[0-9A-Fa-f]+", mask):
                    flags[key] = bool(int(mask, 16) & (0x20 << index))
                if _attr(look, key) is not None:
                    flags[key] = _on(_attr(look, key))
            row_size = max(1, _int(_attr(_child(layer, "tblStyleRowBandSize"), "val")) or row_size)
            col_size = max(1, _int(_attr(_child(layer, "tblStyleColBandSize"), "val")) or col_size)
        rows = table.findall(q("tr"))
        grid = _child(table, "tblGrid")
        ncols = len(grid.findall(q("gridCol"))) if grid is not None else 0
        for row_idx, row in enumerate(rows):
            col_idx = _int(_attr(_child(_child(row, "trPr"), "gridBefore"), "val")) or 0
            physical = row.findall(q("tc"))
            for ordinal, tc in enumerate(physical):
                span = _int(_attr(_child(_child(tc, "tcPr"), "gridSpan"), "val")) or 1
                first = flags["firstRow"] and row_idx == 0
                last = flags["lastRow"] and row_idx == len(rows) - 1
                left = flags["firstColumn"] and col_idx == 0
                at_right_edge = col_idx + span == ncols if ncols else ordinal == len(physical) - 1
                right = flags["lastColumn"] and at_right_edge
                conditions = ["wholeTable"]
                if not flags["noVBand"] and not (left or right):
                    band = (col_idx - int(flags["firstColumn"])) // col_size % 2 + 1
                    conditions.append(f"band{band}Vert")
                if not flags["noHBand"] and not (first or last):
                    band = (row_idx - int(flags["firstRow"])) // row_size % 2 + 1
                    conditions.append(f"band{band}Horz")
                for enabled, kind in ((left, "firstCol"), (right, "lastCol"), (first, "firstRow"),
                                      (last, "lastRow"), (first and left, "nwCell"),
                                      (first and right, "neCell"), (last and left, "swCell"),
                                      (last and right, "seCell")):
                    if enabled:
                        conditions.append(kind)
                by_cell[tc] = tuple(conditions)
                col_idx += span
        return by_cell.get(cell, ())

    def _style_base(self, paragraph_style, table_style, conditions):
        run = {"bold": False}
        para = {}
        self._run_props(run, self.default_rpr)
        self._paragraph_props(para, self.default_ppr)
        table_chain = self._chain("table", table_style)
        layers = list(table_chain)
        for kind in conditions:
            for style in table_chain:
                layers.extend(n for n in style.findall(q("tblStylePr")) if _attr(n, "type") == kind)
        layers.extend(self._chain("paragraph", paragraph_style))
        for style in layers:
            self._run_props(run, _child(style, "rPr"), style=True)
            self._paragraph_props(para, _child(style, "pPr"))
        return run, para

    def _face(self, token, language):
        if token is None:
            return None
        mode, value = token
        if mode == "face":
            return _font(value)
        group = "major" if value.startswith("major") else "minor"
        collection = self.theme.get(group, {})
        if value.endswith("EastAsia"):
            locale = language.replace("_", "-").lower()
            script = ("Jpan" if locale.startswith("ja") else "Hang" if locale.startswith("ko")
                      else "Hant" if any(tag in locale for tag in ("tw", "hk", "mo", "hant")) else "Hans")
            face = collection.get("ea") or collection.get(script)
        else:
            face = collection.get("latin") if not value.endswith("Bidi") else collection.get("cs")
        # Unresolved themes must not conflate distinct references with a real font.
        return _font(face) if face else "theme:" + value

    def _signature(self, values):
        language = values.get("language", self.east_asia_lang)
        return (self._face(values.get("eastAsia"), language),
                self._face(values.get("ascii") or values.get("hAnsi"), language),
                values.get("font_size_pt"), values.get("bold", False))

    def paragraph(self, p):
        direct = p.find(q("pPr"))
        style = _attr(_child(direct, "pStyle"), "val", self.defaults.get("paragraph"))
        tbl = next(p.iterancestors(q("tbl")), None)
        table_style = None
        conditions = ()
        if tbl is not None:
            table_style = _attr(_child(_child(tbl, "tblPr"), "tblStyle"), "val", self.defaults.get("table"))
            conditions = self._table_conditions(tbl, table_style, next(p.iterancestors(q("tc")), None))
        base, paragraph_props = self._base(style, table_style, conditions)
        para = paragraph_props.copy()
        numbering = _child(direct, "numPr")
        num = _attr(_child(numbering, "numId"), "val", para.get("numId"))
        level = _attr(_child(numbering, "ilvl"), "val", para.get("ilvl", "0"))
        for definition in self._levels(num, level):
            # A numbering level's rPr formats its label, not the paragraph text.
            self._paragraph_props(para, _child(definition, "pPr"))
        self._paragraph_props(para, direct)
        weights = Counter()
        for leaf, text, _, _ in leaves(p):
            weights[leaf.getparent()] += len(text)
        counted = []
        for run, weight in weights.items():
            props = run.find(q("rPr"))
            values = base.copy()
            character_style = _attr(_child(props, "rStyle"), "val", self.defaults.get("character"))
            for definition in self._chain("character", character_style):
                self._run_props(values, _child(definition, "rPr"), style=True)
            self._run_props(values, props)
            counted.append((self._signature(values), weight))
        if counted:
            east, west, size, bold = _winner(counted)
        else:
            mark = base.copy()
            self._run_props(mark, _child(direct, "rPr"))
            east, west, size, bold = self._signature(mark)
        align = para.get("jc", "start")
        rtl = _on(para.get("bidi"))
        align = {"start": "right" if rtl else "left", "end": "left" if rtl else "right"}.get(align, align)
        fmt = {
            "font_east_asia": east, "font_western": west, "font_size_pt": size, "bold": bold,
            "align": align, "line": para.get("line", 240), "line_rule": para.get("lineRule", "auto"),
        }
        for key in (*INDENTS, *SPACES):
            value = para.get(key, 0)
            if isinstance(value, tuple):
                count, unit = value
                if unit == "chars" and size is not None:
                    value = round(count * size / 5)
                elif unit == "lines" and fmt["line_rule"] == "exact":
                    value = round(count * fmt["line"] / 100)
                else:
                    value = {"hundredths": count, "unit": unit}
            fmt[key] = value
        for name in ("before", "after"):
            if para.get(name + "_auto"):
                fmt[name + "_twip"] = "auto"
        return fmt

    def section(self, sect_pr, *, previous=None):
        size, margin = _child(sect_pr, "pgSz"), _child(sect_pr, "pgMar")
        width, height = _int(_attr(size, "w")), _int(_attr(size, "h"))
        orientation = _attr(size, "orient", "landscape" if width and height and width > height else "portrait")
        fmt = {"page_width_twip": width, "page_height_twip": height, "orientation": orientation}
        for key in MARGINS:
            fmt["margin_" + key + "_twip"] = _int(_attr(margin, key, "0" if key == "gutter" else None))
        dims = [fmt["margin_" + key + "_twip"] for key in ("left", "right", "gutter")]
        fmt["body_width_twip"] = width - sum(dims) if width and all(n is not None for n in dims) else None
        for kind in ("header", "footer"):
            key = kind + "_types"
            types = set((previous or {}).get(key, []))
            for ref in sect_pr.findall(q(kind + "Reference")) if sect_pr is not None else ():
                name = _attr(ref, "type", "default")
                if ref.get(REL_ID) in self.related:
                    types.add(name)
                else:
                    types.discard(name)
            fmt[key] = sorted(types)
            fmt["has_" + kind] = bool(types)
        return fmt

    @staticmethod
    def column(width_twip, cells):
        data = [c for c in cells if _numeric_cell(c)]
        data = data or [c for c in cells if c.get("text", "").strip()]
        signature = _winner((((c["format"].get("align"), c["format"].get("font_size_pt")), 1)
                             for c in data), (None, None))
        return {"width_twip": width_twip, "align": signature[0], "font_size_pt": signature[1]}

    def table(self, tbl, rows, section_format):
        props = tbl.find(q("tblPr"))
        grid = tbl.find(q("tblGrid"))
        widths = [_int(_attr(col, "w")) for col in grid.findall(q("gridCol"))] if grid is not None else []
        body = section_format.get("body_width_twip") if section_format else None
        preferred = _width(_child(props, "tblW"), body)
        cells = [cell for row in rows for cell in row["cells"]]
        if not widths and cells:
            count = max(c["col_start"] + c["col_span"] for c in cells)
            widths = [None] * count
            for cell in cells:
                if cell["col_span"] == 1 and cell.get("width_twip") is not None:
                    widths[cell["col_start"]] = cell["width_twip"]
        grid_width = sum(widths) if widths and all(n is not None for n in widths) else None
        actual = max((n for n in (preferred, grid_width) if n), default=None)
        indent = _width(_child(props, "tblInd"), body) or 0
        within = actual + max(0, indent) <= body if actual is not None and body is not None else None
        by_column = [[] for _ in widths]
        for cell in cells:
            index = cell["col_start"]
            if index < len(by_column) and cell["col_span"] == 1 and _numeric_cell(cell):
                by_column[index].append(cell)
        return {
            "width_twip": actual, "column_widths_twip": widths, "within_body": within,
            "font_size_pt": _winner((c["format"].get("font_size_pt"), len(c.get("text", ""))) for c in cells),
            "numeric_alignments": [
                _winner((c["format"].get("align"), 1) for c in group) for group in by_column
            ],
        }


def _near(left, right, tolerance):
    if isinstance(left, (float, int)) and isinstance(right, (float, int)):
        return abs(left - right) <= tolerance
    return left == right


def _paragraph_fields(fmt):
    """Also read frozen paragraph values written in the §6.2 example layout."""
    if "east_asia_font" not in fmt and "size_half_points" not in fmt:
        return fmt
    indent, spacing = fmt.get("indent_twips", {}), fmt.get("spacing", {})
    size = fmt.get("size_half_points")
    return {
        "font_east_asia": fmt.get("east_asia_font"), "font_western": fmt.get("ascii_font"),
        "font_size_pt": size / 2 if size is not None else None, "bold": fmt.get("bold", False),
        "align": fmt.get("alignment", "left"), "line": spacing.get("line", 240),
        "line_rule": spacing.get("line_rule", "auto"), "before_twip": spacing.get("before", 0),
        "after_twip": spacing.get("after", 0), "indent_left_twip": indent.get("left", 0),
        "indent_right_twip": indent.get("right", 0), "first_line_twip": indent.get("first_line", 0),
    }


def equivalent(kind, before, after, *, period_columns_changed=False):
    """Compare visible values. Relative tolerances use the historical reference."""
    if not before or not after:
        return False
    if kind == "paragraph_format":
        before, after = _paragraph_fields(before), _paragraph_fields(after)
        if "font_size_pt" not in before or "font_size_pt" not in after:
            return False
        for key in ("font_east_asia", "font_western"):
            if (_font(before.get(key)) or "").casefold() != (_font(after.get(key)) or "").casefold():
                return False
        return (all(before.get(k) == after.get(k) for k in ("font_size_pt", "bold", "align", "line", "line_rule"))
                and all(_near(before.get(k), after.get(k), LENGTH_TOLERANCE_TWIP) for k in (*INDENTS, *SPACES)))
    if kind == "section_format":
        lengths = ["page_width_twip", "page_height_twip",
                   *("margin_" + k + "_twip" for k in ("top", "bottom", "left", "right", "gutter"))]
        for part in ("header", "footer"):
            if before.get("has_" + part) and after.get("has_" + part):
                lengths.append("margin_" + part + "_twip")
        return (before.get("orientation") == after.get("orientation")
                and all(_near(before.get(k), after.get(k), LENGTH_TOLERANCE_TWIP) for k in lengths)
                and all(not before.get(k) or after.get(k) for k in ("has_header", "has_footer")))
    if kind == "table_format":
        old_width, new_width = before.get("width_twip"), after.get("width_twip")
        if old_width is None or new_width is None or after.get("within_body") is not True:
            return False
        if abs(new_width - old_width) * 100 > old_width * TABLE_WIDTH_PERCENT:
            return False
        if period_columns_changed:
            return True
        old_cols, new_cols = before["column_widths_twip"], after["column_widths_twip"]
        if len(old_cols) != len(new_cols) or not all(n is not None for n in (*old_cols, *new_cols)):
            return False
        old_sum, new_sum = sum(old_cols), sum(new_cols)
        proportions_ok = bool(old_sum and new_sum) and all(
            abs(a * new_sum - b * old_sum) * 100 <= COLUMN_SHARE_POINTS * old_sum * new_sum
            for a, b in zip(old_cols, new_cols)
        )
        return (proportions_ok and before["font_size_pt"] == after["font_size_pt"]
                and before["numeric_alignments"] == after["numeric_alignments"])
    if kind == "new_column_format":
        keys = ("width_twip", "align", "font_size_pt")
        return all(k in before and k in after and before[k] == after[k] for k in keys)
    if kind == "number_display":
        if before.get("decimal_places") is None or before.get("decimal_places") != after.get("decimal_places"):
            return False
        for key in ("thousands", "negative_style"):
            old = before.get(key, before.get("negative") if key == "negative_style" else None)
            new = after.get(key, after.get("negative") if key == "negative_style" else None)
            if old is not None and new is not None and old != new:
                return False
        return True
    raise ValueError(f"Unknown format kind: {kind}")
