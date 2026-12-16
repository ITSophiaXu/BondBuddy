"""Opt-in native PDF inventory. No authoring, financial plan, model, or database API.

Run only in the isolated diagnostic container. All observations are unverified;
this schema deliberately cannot be consumed as a financial correction plan.
"""
from __future__ import annotations

import argparse
import calendar
import hashlib
import json
import re
from datetime import date
from decimal import Decimal, InvalidOperation
from pathlib import Path, PurePosixPath

VERSION = "pdf-readonly-index-v1"
MAX_BYTES = 100 * 1024 * 1024
MAX_PAGES = 1500


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def explicit_scope(text):
    text = re.sub(r"\s+", "", text)
    merged = bool(re.search(r"合并", text))
    parent = bool(re.search(r"母公司", text))
    return "consolidated" if merged and not parent else "parent" if parent and not merged else None


def periods(text):
    """Explicit date observations only; never inherit a global target period."""
    found = []
    for match in re.finditer(r"(20\d{2})年(?:(\d{1,2})\s*[-—–至]\s*)?(\d{1,2})月(?:(\d{1,2})日)?", text):
        year, start, month, day = match.groups()
        try:
            y, m = int(year), int(month)
            end = date(y, m, int(day) if day else calendar.monthrange(y, m)[1])
            begin = date(y, int(start), 1).isoformat() if start else None
            if begin and begin > end.isoformat():
                continue
        except ValueError:
            continue
        found.append({"raw": match.group(), "start": begin, "end": end.isoformat()})
    return found


def number(text):
    raw = re.sub(r"[,，\s]", "", text).replace("−", "-")
    if not re.fullmatch(r"[-+]?\d+(?:\.\d+)?", raw):
        return None  # blanks, dashes and footnotes are not zero
    try:
        return str(Decimal(raw))
    except InvalidOperation:
        return None


def source_file(root, item):
    relative = item.get("path", "")
    pure = PurePosixPath(relative)
    if not relative or "\\" in relative or ":" in relative or pure.is_absolute() or any(p in {".", ".."} for p in pure.parts):
        raise ValueError("SOURCE_PATH_INVALID")
    path = root.joinpath(*pure.parts)
    if any(part.is_symlink() for part in [path, *path.parents] if part != root.parent):
        raise ValueError("SOURCE_SYMLINK_REJECTED")
    if not path.resolve().is_relative_to(root) or not path.is_file() or not 0 < path.stat().st_size <= MAX_BYTES:
        raise ValueError("SOURCE_FILE_INVALID")
    expected = item.get("sha256", "")
    if not re.fullmatch(r"[a-f0-9]{64}", expected) or digest(path) != expected:
        raise ValueError("SOURCE_HASH_MISMATCH")
    return path


def extract(path, relative, expected):
    import pdfplumber
    pages, tables = [], []
    with pdfplumber.open(path) as document:
        if len(document.pages) > MAX_PAGES:
            raise ValueError("PDF_PAGE_LIMIT")
        for pi, page in enumerate(document.pages, 1):
            text = page.extract_text(x_tolerance=2, y_tolerance=3) or ""
            raw_tables = page.find_tables()
            for ti, table in enumerate(raw_tables):
                above = page.crop((0, 0, page.width, max(1, table.bbox[1]))).extract_text() or ""
                title = next((line.strip() for line in reversed(above.splitlines()) if re.search(r"资产负债表|利润表|现金流量表|权益变动表", line)), "")
                rows = []
                for ri, (values, row) in enumerate(zip(table.extract(), table.rows)):
                    cells = []
                    for ci, (value, box) in enumerate(zip(values, row.cells)):
                        if box is None:
                            continue
                        raw = value or ""
                        cells.append({"row": ri, "cell": ci, "raw_text": raw, "number_observation": number(raw),
                            "bbox": [round(float(v), 3) for v in box],
                            "locator": f"pdf/{pi}/table/{ti}/row/{ri}/cell/{ci}"})
                    rows.append(cells)
                header = " ".join(c["raw_text"] for row in rows[:5] for c in row)
                # Ambiguous titles/column groups stay unresolved, even if a report-wide default exists.
                tables.append({"page": pi, "table": ti, "title": title, "scope_observation": explicit_scope(title),
                    "period_observations": periods(above[-3000:] + " " + header),
                    "unit_observations": sorted(set(re.findall(r"(?:人民币)?(?:亿元|万元|元)", above[-3000:] + " " + header))),
                    "header_raw": header, "rows": rows, "verification": "unverified", "writeback_allowed": False})
            pages.append({"page": pi, "tables": len(raw_tables),
                "status": "indexed" if raw_tables else "text_without_table" if text.strip() else "ocr_required"})
    if digest(path) != expected:
        raise ValueError("SOURCE_CHANGED_DURING_READ")
    return {"path": relative, "sha256": expected, "status": "partial" if any(p["status"] != "indexed" for p in pages) else "indexed", "pages": pages, "tables": tables}


def inventory(manifest, root):
    root = Path(root).resolve()
    if manifest.get("version") != VERSION or not isinstance(manifest.get("materials"), list):
        raise ValueError("MANIFEST_INVALID")
    results = []
    for item in manifest["materials"]:
        if not str(item.get("path", "")).lower().endswith(".pdf"):
            continue
        try:
            path = source_file(root, item)
            result = extract(path, item["path"], item["sha256"])
        except Exception as error:
            # Diagnostic failure cannot update task status or leak parser/source exception text.
            result = {"path": item.get("path"), "status": "unavailable", "error_type": type(error).__name__,
                "error_code": str(error) if isinstance(error, ValueError) and re.fullmatch(r"[A-Z_]+", str(error)) else "PDF_EXTRACTION_FAILED"}
        results.append(result)
    return {"version": VERSION, "purpose": "diagnostic_only", "financial_writeback": False,
        "status": "no_pdf" if not results else "partial" if any(r["status"] != "indexed" for r in results) else "indexed",
        "materials": results}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--manifest", required=True, type=Path)
    parser.add_argument("--root", required=True, type=Path)
    parser.add_argument("--output-dir", required=True, type=Path)
    args = parser.parse_args(argv)
    if args.manifest.stat().st_size > 1024 * 1024:
        raise ValueError("MANIFEST_TOO_LARGE")
    # CLI reads exclusively from --root; the container mounts it read-only.
    if args.output_dir.resolve().is_relative_to(args.root.resolve()):
        raise ValueError("OUTPUT_OVERLAPS_INPUT")
    raw = args.manifest.read_bytes()
    result = inventory(json.loads(raw), args.root)
    result["manifest_sha256"] = hashlib.sha256(raw).hexdigest()
    args.output_dir.mkdir(parents=True, exist_ok=True)
    target = args.output_dir / (result["manifest_sha256"] + ".pdf-index.json")
    with target.open("x", encoding="utf-8") as stream:
        json.dump(result, stream, ensure_ascii=False, indent=2)
    print(json.dumps({"status": result["status"], "pdf_materials": len(result["materials"]), "index": target.name}))


if __name__ == "__main__":
    main()
