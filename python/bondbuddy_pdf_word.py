"""Bounded PDF/layout -> native DOCX. No network or provider credentials here."""
import base64
import io
import json
import re
import sys
from html.parser import HTMLParser
from pathlib import Path

VERSION = "pdf-word-v1"
MAX_CELLS = 20000


def write(path, value):
    Path(path).write_text(json.dumps(value, ensure_ascii=False), encoding="utf-8")


def checked_table(cells, rows, columns):
    if not 0 < rows <= 2000 or not 0 < columns <= 40 or rows * columns > MAX_CELLS:
        raise ValueError("TABLE_LIMIT")
    used = set()
    for cell in cells:
        r, c, rs, cs = (cell[k] for k in ("row", "column", "row_span", "column_span"))
        if r < 0 or c < 0 or rs < 1 or cs < 1 or r + rs > rows or c + cs > columns:
            raise ValueError("TABLE_GRID_INVALID")
        for rr in range(r, r + rs):
            for cc in range(c, c + cs):
                if (rr, cc) in used:
                    raise ValueError("TABLE_GRID_OVERLAP")
                used.add((rr, cc))
    if len(used) != rows * columns:
        raise ValueError("TABLE_GRID_INCOMPLETE")
    return {"type": "table", "rows": rows, "columns": columns, "cells": cells}


class LayoutHTML(HTMLParser):
    """Accept text and table structure, never evaluate HTML or retrieve resources."""
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.blocks, self.text, self.table, self.cell = [], [], None, None
        self.row, self.column, self.used, self.skip = -1, 0, set(), 0

    def flush(self):
        text = "".join(self.text).strip()
        if text:
            self.blocks.append({"type": "paragraph", "text": text})
        self.text = []

    def handle_starttag(self, tag, attrs):
        tag = tag.lower()
        if tag in ("script", "style", "iframe", "object"):
            self.skip += 1
            return
        if self.skip:
            return
        if tag == "table":
            if self.table is not None:
                raise ValueError("NESTED_TABLE")
            self.flush()
            self.table, self.row, self.column, self.used = [], -1, 0, set()
        elif tag == "tr" and self.table is not None:
            if self.cell is not None:
                raise ValueError("TABLE_UNCLOSED_CELL")
            self.row += 1
            self.column = 0
        elif tag in ("td", "th") and self.table is not None:
            if self.row < 0 or self.cell is not None:
                raise ValueError("TABLE_GRID_INVALID")
            while (self.row, self.column) in self.used:
                self.column += 1
            a = dict(attrs)
            rs, cs = int(a.get("rowspan", "1")), int(a.get("colspan", "1"))
            if not 1 <= rs <= 2000 or not 1 <= cs <= 40 or self.row >= 2000 or self.column + cs > 40:
                raise ValueError("TABLE_LIMIT")
            self.cell = {"row": self.row, "column": self.column, "row_span": rs, "column_span": cs, "text": "", "header": tag == "th"}
            for r in range(self.row, self.row + rs):
                for c in range(self.column, self.column + cs):
                    if (r, c) in self.used:
                        raise ValueError("TABLE_GRID_OVERLAP")
                    self.used.add((r, c))
            if len(self.used) > MAX_CELLS:
                raise ValueError("TABLE_LIMIT")
        elif tag == "br":
            self.handle_data("\n")
        elif tag in ("p", "div", "h1", "h2", "h3") and self.table is None:
            self.flush()

    def handle_endtag(self, tag):
        if tag in ("script", "style", "iframe", "object"):
            self.skip = max(0, self.skip - 1)
            return
        if self.skip:
            return
        if tag in ("td", "th") and self.table is not None:
            if self.cell is None:
                raise ValueError("TABLE_GRID_INVALID")
            self.cell["text"] = self.cell["text"].strip()
            self.table.append(self.cell)
            self.column += self.cell["column_span"]
            self.cell = None
        elif tag == "table" and self.table is not None:
            if self.cell is not None or not self.table:
                raise ValueError("TABLE_INCOMPLETE")
            columns = max(c["column"] + c["column_span"] for c in self.table)
            self.blocks.append(checked_table(self.table, self.row + 1, columns))
            self.table = None
        elif tag in ("p", "div", "h1", "h2", "h3") and self.table is None:
            self.flush()

    def handle_data(self, data):
        if self.skip:
            return
        if self.cell is not None:
            self.cell["text"] += data
        elif self.table is None:
            self.text.append(data)
        elif data.strip():
            raise ValueError("TABLE_STRAY_CONTENT")

    def finish(self):
        self.close()
        if self.table is not None or self.cell is not None or self.skip:
            raise ValueError("LAYOUT_INCOMPLETE")
        self.flush()
        return self.blocks


def image_crop(source, number, bbox=None):
    import pypdfium2 as pdfium
    with pdfium.PdfDocument(source) as pdf:
        page = pdf[number - 1]
        try:
            # Bound raster size even for unusual page dimensions.
            w, h = page.get_size()
            scale = min(1.5, (8_000_000 / max(1, w * h)) ** 0.5)
            bitmap = page.render(scale=scale)
            try:
                im = bitmap.to_pil().copy()
            finally:
                bitmap.close()
            if bbox:
                x1, y1, x2, y2 = bbox
                if not 0 <= x1 < x2 <= 1000 or not 0 <= y1 < y2 <= 1000:
                    raise ValueError("IMAGE_BOX_INVALID")
                im = im.crop((int(x1 * im.width / 1000), int(y1 * im.height / 1000), max(1, int(x2 * im.width / 1000)), max(1, int(y2 * im.height / 1000))))
            out = io.BytesIO()
            im.save(out, format="PNG")
            if out.tell() > 8 * 1024 * 1024:
                raise ValueError("IMAGE_LIMIT")
            return {"type": "image", "data": base64.b64encode(out.getvalue()).decode("ascii")}
        finally:
            page.close()


def inspect(source, maximum):
    import pdfplumber
    with pdfplumber.open(source) as pdf:
        if not 1 <= len(pdf.pages) <= maximum:
            raise ValueError("PDF_PAGE_LIMIT")
        # Accessing each page's box checks the actual page tree before any OCR.
        for page in pdf.pages:
            if page.width <= 0 or page.height <= 0:
                raise ValueError("PDF_PAGE_INVALID")
        return {"version": VERSION, "page_count": len(pdf.pages)}


def extract_page(source, number, destination):
    import pdfplumber
    from pypdf import PdfReader, PdfWriter
    with pdfplumber.open(source) as pdf:
        page = pdf.pages[number - 1]
        text = page.extract_text() or ""
        area = page.width * page.height
        image_area = sum(max(0, i["x1"] - i["x0"]) * max(0, i["bottom"] - i["top"]) for i in page.images)
        needs = image_area / area >= 0.6 or bool(page.images) and len(text.strip()) < 30
        blocks = []
        if not needs:
            tables = page.find_tables()
            for table in tables:
                xs = sorted(set(round(b[i], 2) for b in table.cells for i in (0, 2)))
                ys = sorted(set(round(b[i], 2) for b in table.cells for i in (1, 3)))
                cells = []
                for box in table.cells:
                    x1, y1, x2, y2 = (round(v, 2) for v in box)
                    r, c = ys.index(y1), xs.index(x1)
                    cells.append({"row": r, "column": c, "row_span": ys.index(y2)-r, "column_span": xs.index(x2)-c, "text": page.crop(box).extract_text() or "", "header": r == 0})
                blocks.append((table.bbox[1], checked_table(cells, len(ys)-1, len(xs)-1)))
            outside = page.filter(lambda obj: not any(t.bbox[0] <= (obj.get("x0", 0)+obj.get("x1", 0))/2 <= t.bbox[2] and t.bbox[1] <= (obj.get("top", 0)+obj.get("bottom", 0))/2 <= t.bbox[3] for t in tables))
            for line in outside.extract_text_lines():
                blocks.append((line["top"], {"type": "paragraph", "text": line["text"]}))
            # Preserve native-page charts/stamps as images alongside editable text.
            if len(page.images) > 40:
                raise ValueError("IMAGE_COUNT_LIMIT")
            for im in page.images:
                if im["x1"] <= im["x0"] or im["bottom"] <= im["top"]:
                    continue
                box = [max(0, im["x0"] / page.width * 1000), max(0, im["top"] / page.height * 1000), min(1000, im["x1"] / page.width * 1000), min(1000, im["bottom"] / page.height * 1000)]
                blocks.append((im["top"], image_crop(source, number, box)))
            blocks = [b for _, b in sorted(blocks, key=lambda x: x[0])]
        result = {"version": VERSION, "page": number, "needs_ocr": needs, "landscape": page.width > page.height, "blocks": blocks}
    if needs:
        writer = PdfWriter()
        writer.add_page(PdfReader(source).pages[number-1])
        with Path(destination).with_suffix(".pdf").open("wb") as out:
            writer.write(out)
    return result


def remote_page(source, number, receipt):
    if receipt.get("object") != "ocr.result" or receipt.get("page_count") != 1 or len(receipt.get("pages", [])) != 1:
        raise ValueError("OCR_RECEIPT_INVALID")
    page = receipt["pages"][0]
    if page.get("index") != 0 or page.get("finish_reason") != "stop" or not isinstance(page.get("text"), str) or not page["text"].strip():
        raise ValueError("OCR_INCOMPLETE")
    text = page["text"].replace("\\n<｜ref｜>", "\n<｜ref｜>")
    if re.search(r"<img\b", text, re.I):
        raise ValueError("OCR_IMAGE_LOCATION_MISSING")
    if re.search(r"(?m)^\s*(?:level\tpage_num\t|<tsv>|</tsv>)", text):
        raise ValueError("OCR_CONTROL_CONTENT")
    blocks = []
    chunks = re.split(r"(<｜ref｜>[\s\S]*?<｜/ref｜>)", text)
    kind = "text"
    for chunk in chunks:
        if chunk.startswith("<｜ref｜>"):
            kind = re.sub(r"<[^>]*>", "", chunk).strip().lower()
            continue
        box = re.search(r"<｜box｜>\s*\[\[?\s*(\d+)\s*,\s*(\d+)\s*,\s*(\d+)\s*,\s*(\d+)\s*\]?\]\s*<｜/box｜>", chunk)
        if kind in ("image", "figure"):
            if not box:
                raise ValueError("OCR_IMAGE_LOCATION_MISSING")
            blocks.append(image_crop(source, number, list(map(int, box.groups()))))
            continue
        cleaned = re.sub(r"<｜box｜>[\s\S]*?<｜/box｜>|<｜/?(?:det|ref)｜>", "", chunk)
        if kind == "table" and not re.search(r"<table\b", cleaned, re.I) and cleaned.strip():
            lines = [line.strip() for line in cleaned.splitlines() if line.strip()]
            rows = [[c.strip() for c in line.strip("|").split("|")] for line in lines]
            if len(rows) < 2 or not all(re.fullmatch(r":?-{3,}:?", cell) for cell in rows[1]):
                raise ValueError("OCR_TABLE_STRUCTURE_MISSING")
            rows.pop(1)
            columns = len(rows[0])
            if any(len(row) != columns for row in rows):
                raise ValueError("OCR_TABLE_STRUCTURE_INVALID")
            blocks.append(checked_table([{"row": r, "column": c, "row_span": 1, "column_span": 1, "text": value, "header": r == 0} for r, row in enumerate(rows) for c, value in enumerate(row)], len(rows), columns))
            continue
        parser = LayoutHTML()
        parser.feed(cleaned)
        blocks.extend(parser.finish())
    if not blocks:
        raise ValueError("OCR_EMPTY")
    return {"version": VERSION, "page": number, "needs_ocr": False, "landscape": any(b.get("columns", 0) > 5 for b in blocks), "blocks": blocks}


def prepare_page(source, number, destination):
    try:
        return extract_page(source, number, destination)
    except (ValueError, KeyError, IndexError):
        # A valid PDF with an unsupported native layout can use the OCR path.
        # The writer must still prove that exactly the intended page is exported.
        from pypdf import PdfReader, PdfWriter
        page = PdfReader(source).pages[number-1]
        writer = PdfWriter()
        writer.add_page(page)
        with Path(destination).with_suffix('.pdf').open('wb') as out:
            writer.write(out)
        return {"version": VERSION, "page": number, "needs_ocr": True, "landscape": page.mediabox.width > page.mediabox.height, "blocks": []}


def compose(manifest, target):
    from docx import Document
    from docx.enum.section import WD_SECTION_START, WD_ORIENT
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn
    from docx.shared import Cm, Pt
    doc = Document()
    style = doc.styles["Normal"]
    style.font.name, style.font.size = "SimSun", Pt(10.5)
    style.element.rPr.rFonts.set(qn("w:eastAsia"), "宋体")
    style.paragraph_format.space_after = Pt(3)
    for i, record in enumerate(manifest["pages"]):
        section = doc.sections[0] if i == 0 else doc.add_section(WD_SECTION_START.NEW_PAGE)
        page = json.loads(Path(record["path"]).read_text(encoding="utf-8")) if record.get("path") else None
        wide = page and (page.get("landscape") or any(b.get("columns", 0) > 5 for b in page["blocks"]))
        section.orientation = WD_ORIENT.LANDSCAPE if wide else WD_ORIENT.PORTRAIT
        section.page_width, section.page_height = (Cm(29.7), Cm(21)) if wide else (Cm(21), Cm(29.7))
        section.left_margin = section.right_margin = Cm(1.8)
        section.top_margin = section.bottom_margin = Cm(1.8)
        marker = doc.add_paragraph(f"原PDF第{record['page']}页（转换稿，请对照原件核对）")
        marker.runs[0].font.size = Pt(8)
        if page is None:
            doc.add_paragraph("本页未完成识别；请查看原PDF并补充，不能将本工作稿视为完整报告。")
            continue
        if page.get("version") != VERSION or page.get("page") != record["page"]:
            raise ValueError("PAGE_IDENTITY_INVALID")
        for block in page["blocks"]:
            if block["type"] == "paragraph":
                for line in block["text"].splitlines():
                    doc.add_paragraph(line)
            elif block["type"] == "image":
                from PIL import Image
                data = base64.b64decode(block["data"], validate=True)
                with Image.open(io.BytesIO(data)) as im:
                    scale = min((section.page_width-section.left_margin-section.right_margin)/im.width,
                                (section.page_height-section.top_margin-section.bottom_margin-Cm(1.2))/im.height)
                    doc.add_picture(io.BytesIO(data), width=int(im.width*scale))
            elif block["type"] == "table":
                checked_table(block["cells"], block["rows"], block["columns"])
                table = doc.add_table(rows=block["rows"], cols=block["columns"])
                table.style = "Table Grid"
                table.autofit = False
                for column in table.columns:
                    column.width = int((section.page_width-section.left_margin-section.right_margin)/block["columns"])
                for cell in block["cells"]:
                    r, c, rs, cs = (cell[k] for k in ("row", "column", "row_span", "column_span"))
                    dest = table.cell(r, c)
                    if rs > 1 or cs > 1:
                        dest = dest.merge(table.cell(r+rs-1, c+cs-1))
                    dest.text = cell["text"]
                    for para in dest.paragraphs:
                        for run in para.runs:
                            run.font.size = Pt(9)
                for r in range(block["rows"]):
                    starters = [c for c in block["cells"] if c["row"] == r]
                    if r and (not starters or not all(c.get("header") for c in starters)):
                        break
                    repeat = OxmlElement("w:tblHeader")
                    repeat.set(qn("w:val"), "true")
                    table.rows[r]._tr.get_or_add_trPr().append(repeat)
    doc.save(target)
    # Reopen the exact bytes; malformed OOXML never becomes a downloadable result.
    Document(target)


if __name__ == "__main__":
    command, *args = sys.argv[1:]
    if command == "inspect":
        write(args[1], inspect(args[0], int(args[2])))
    elif command == "page":
        write(args[2], prepare_page(args[0], int(args[1]), args[2]))
    elif command == "remote":
        write(args[3], remote_page(args[0], int(args[1]), json.loads(Path(args[2]).read_text(encoding="utf-8"))))
    elif command == "compose":
        compose(json.loads(Path(args[0]).read_text(encoding="utf-8")), args[1])
    else:
        raise ValueError("COMMAND_INVALID")
