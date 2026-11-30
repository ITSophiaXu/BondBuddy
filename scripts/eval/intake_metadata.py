"""Return bounded intake metadata without emitting text from an input document."""

import calendar
import datetime as dt
import hashlib
import json
import re
import sys
import unicodedata
from pathlib import Path
from zipfile import ZipFile

from lxml import etree


ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "python"))
from bondbuddy_file_authoring.word_patch import q, xml  # noqa: E402


def compact(value):
    return re.sub(r"\s+", "", unicodedata.normalize("NFKC", value))


def current_text(element):
    return "".join(n.text or "" for n in element.iter(q("t"))
                   if not any(a.tag in (q("del"), q("moveFrom")) for a in n.iterancestors()))


def dates(text):
    text = compact(text)
    found = set()
    full = r"(?<!\d)((?:19|20)\d{2})(?:年|[-./])([01]?\d)(?:月|[-./])([0-3]?\d)(?:日|号)?"
    for year, month, day in re.findall(full, text):
        found.add(dt.date(int(year), int(month), int(day)).isoformat())
    for year, month in re.findall(r"(?<!\d)((?:19|20)\d{2})年([01]?\d)月(?:末|底)", text):
        y, m = int(year), int(month)
        found.add(dt.date(y, m, calendar.monthrange(y, m)[1]).isoformat())
    for year in re.findall(r"(?<!\d)((?:19|20)\d{2})年(?:末|底)", text):
        found.add(f"{year}-12-31")
    return found


def glossary_kind(label):
    terms = [v.strip("《》【】()") for v in re.split(r"[/、,，或及与]", compact(label))]
    if any(v in {"最近一期末", "最新一期末", "近一期末", "最近一期期末"} for v in terms):
        return "recent"
    if any(v in {"报告期末", "报告期各期末", "报告各期末"} for v in terms):
        return "report"
    return None


def docx_metadata(path):
    with ZipFile(path) as book:
        info = book.getinfo("word/document.xml")
        if info.file_size > 150_000_000 or book.namelist().count(info.filename) != 1:
            raise ValueError("invalid main document")
        doc = xml(book.read(info))
        if doc.tag != q("document") or doc.find(q("body")) is None:
            raise ValueError("invalid main document")
        definitions = {"recent": set(), "report": set()}
        for row in doc.iter(q("tr")):
            cells = row.findall(q("tc"))
            if len(cells) >= 2:
                kind = glossary_kind(current_text(cells[0]))
                if kind:
                    value = dates(" ".join(current_text(cell) for cell in cells[1:]))
                    if value:
                        definitions[kind].add(max(value) if kind == "report" else tuple(sorted(value)))
        for p in doc.iter(q("p")):
            if any(a.tag == q("tc") for a in p.iterancestors()):
                continue
            match = re.match(r"^(最近一期末|最新一期末|近一期末|报告期各期末|报告期末)(?:[:：]|指|为|是)+(.*)$",
                             compact(current_text(p)))
            if match:
                kind, value = glossary_kind(match[1]), dates(match[2])
                if kind and value:
                    definitions[kind].add(max(value) if kind == "report" else tuple(sorted(value)))
        if definitions["recent"]:
            values = set().union(*(set(entry) for entry in definitions["recent"]))
            basis = "glossary_recent"
        else:
            values = definitions["report"]
            basis = "glossary_report_end"
        pages = None
        if "docProps/app.xml" in book.namelist() and book.getinfo("docProps/app.xml").file_size < 1_000_000:
            app = xml(book.read("docProps/app.xml"))
            for value in app.xpath("//*[local-name()='Pages']/text()"):
                if str(value).strip().isdigit() and int(value) > 0:
                    pages = int(value)
        return {"cutoff": next(iter(values)) if len(values) == 1 else None,
                "basis": basis if len(values) == 1 else ("ambiguous" if values else "unresolved"),
                "pages": pages}


def inspect_request(request):
    if "archive" in request:
        gold = request["gold_record"]
        wanted = compact(gold["original_name"]).casefold()
        with ZipFile(request["archive"]) as book:
            for entry in book.infolist():
                if entry.is_dir():
                    continue
                if compact(Path(entry.filename.replace("\\", "/")).name).casefold() == wanted:
                    return {"contains_gold": True}
                if entry.file_size == gold["bytes"]:
                    with book.open(entry) as stream:
                        if hashlib.file_digest(stream, "sha256").hexdigest() == gold["sha256"]:
                            return {"contains_gold": True}
        return {"contains_gold": False}
    historical = docx_metadata(request["historical"]) if request.get("historical_docx") else {"pages": None}
    gold = docx_metadata(request["gold"]) if request.get("gold") else None
    scanned = request.get("scanned_pdf_pages")
    if scanned is None:
        scanned = 0
        if request.get("pdfs"):
            from pypdf import PdfReader
            for filename in request["pdfs"]:
                with open(filename, "rb") as stream:
                    reader = PdfReader(stream, strict=False)
                    for page in reader.pages:
                        if not (page.extract_text() or "").strip():
                            scanned += 1
    return {"gold": gold, "source_pages": historical["pages"], "scanned_pdf_pages": scanned}


if __name__ == "__main__":
    try:
        print(json.dumps(inspect_request(json.load(sys.stdin))))
    except Exception:
        sys.stderr.write("INTAKE_TARGET_INVALID\n")
        raise SystemExit(1)
