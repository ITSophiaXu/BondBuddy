"""Export a revised prospectus as .docx with Word tracked changes (FR-13), or as a clean copy (FR-16 part).

Inputs : the original docx (verified by sha256 from manifest.json), the base chapter files (prep/) and the
         edited chapter files (output/). Block ids are positional: block n is the n-th child of <w:body>.
Output : a docx whose word/document.xml is rebuilt block by block; every other part of the package
         (styles, numbering, headers, footers, media, footnotes ...) is copied byte for byte.

Per block
- unchanged block (any kind)  -> original XML, untouched
- changed paragraph           -> character-level diff between old and new text; only the changed characters
                                 become <w:del>/<w:ins>; unchanged characters keep their original runs/format
- changed table               -> the same diff inside each changed cell (cells are located through the same
                                 gridSpan / vMerge expansion the converter used)
- new block (<!-- b:new -->)  -> a new paragraph after the preceding block, formatted like the nearest
                                 original paragraph, marked as inserted
Citations [[显示值|来源]] are reduced to the display value. "待补" placeholders are exported as text so the
reviewer sees them in Word.

How characters are mapped back to runs: the converter defines a block's text (w:t text, tab = "\\t",
br/cr = " ", protected objects = {{obj:…}} token + inner text, then strip). The exporter rebuilds exactly that
text from the runs; if it does not match the base Markdown (unexpected structure), the paragraph falls back to
"delete all old text + insert new text" and the fallback is counted in the export report.
"""
from __future__ import annotations

import copy
import difflib
import re
import zipfile
from datetime import datetime, timezone
from pathlib import Path

from docx.oxml.ns import qn
from lxml import etree

from .converter import PROTECTED
from .lint import parse_md, strip_citations
from .util import read_json, sha256_file, write_json

W = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
XML_SPACE = "{http://www.w3.org/XML/1998/namespace}space"
RUN_TEXT_TAGS = {qn("w:t"), qn("w:tab"), qn("w:br"), qn("w:cr")}
SKIP_ANCESTORS = set(PROTECTED) | {qn("w:del"), qn("w:moveFrom")}
# Diff units: a whole number ("1,607,220.12", "53.45%", "2025") or an ASCII word is ONE unit, everything else
# (Chinese characters, punctuation, spaces) is one character. Character-level diffs of numbers interleave old
# and new digits ("8~~270~~,67~~8~~83") and are unreadable for reviewers; whole-number units read as
# "~~82,883.66~~70,936.60".
TOKEN_RE = re.compile(r"\d[\d,]*(?:\.\d+)?%?|[A-Za-z]+|.", re.S)


def _diff_ops(old: str, new: str):
    """Opcodes like difflib's, but computed on tokens and returned in character offsets."""
    a, b = TOKEN_RE.findall(old), TOKEN_RE.findall(new)
    ca, cb = [0], [0]
    for t in a:
        ca.append(ca[-1] + len(t))
    for t in b:
        cb.append(cb[-1] + len(t))
    return [(tag, ca[i1], ca[i2], cb[j1], cb[j2])
            for tag, i1, i2, j1, j2 in difflib.SequenceMatcher(None, a, b, autojunk=False).get_opcodes()]


class Fallback(Exception):
    """The run structure cannot be mapped to the block text; use whole-text replacement."""


class Revisions:
    """Creates w:ins / w:del wrappers with unique ids (or nothing in clean mode)."""

    def __init__(self, start_id: int, author: str, clean: bool):
        self.next_id, self.author, self.clean = start_id, author, clean
        self.date = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        self.count = 0

    def wrapper(self, tag: str):
        el = etree.Element(qn(tag))
        el.set(qn("w:id"), str(self.next_id))
        el.set(qn("w:author"), self.author)
        el.set(qn("w:date"), self.date)
        self.next_id += 1
        self.count += 1
        return el


# ------------------------------------------------------------------ runs <-> text
def _has_skip_ancestor(el, stop) -> bool:
    a = el.getparent()
    while a is not None and a is not stop:
        if a.tag in SKIP_ANCESTORS:
            return True
        a = a.getparent()
    return False


def _child_len(ch, cell_mode: bool) -> int:
    """Length a run child contributes to the block text (mirrors converter._para_text_and_tokens / _cell_text)."""
    if ch.tag == qn("w:t"):
        return len(ch.text or "")
    if cell_mode:
        return 0                                 # cells only count w:t
    if ch.tag in (qn("w:tab"), qn("w:br"), qn("w:cr")):
        return 1
    return 0


def _run_children(run):
    return [c for c in run if c.tag != qn("w:rPr")]


def _run_text(run, cell_mode: bool) -> str:
    out = []
    for ch in _run_children(run):
        if ch.tag == qn("w:t"):
            out.append((ch.text or "").replace("\n", " "))
        elif not cell_mode and ch.tag == qn("w:tab"):
            out.append("\t")
        elif not cell_mode and ch.tag in (qn("w:br"), qn("w:cr")):
            out.append(" ")
    return "".join(out)


def _runs(p) -> list:
    """Runs whose text belongs to this paragraph, in document order (not inside deleted text or objects)."""
    return [r for r in p.iter(qn("w:r")) if not _has_skip_ancestor(r, p)]


def _has_protected(p) -> bool:
    return any(el.tag in PROTECTED for el in p.iter())


def _split_run(run, k: int, cell_mode: bool):
    """Split `run` so that its first k text characters stay and the rest move to a new run right after it."""
    if k <= 0:
        return run
    pos, children = 0, _run_children(run)
    for idx, ch in enumerate(children):
        n = _child_len(ch, cell_mode)
        if pos + n <= k:
            pos += n
            continue
        new = etree.Element(qn("w:r"), attrib=dict(run.attrib))
        rpr = run.find(qn("w:rPr"))
        if rpr is not None:
            new.append(copy.deepcopy(rpr))
        cut = k - pos
        rest = children[idx:]
        if cut > 0:                               # split inside this w:t
            if ch.tag != qn("w:t"):
                raise Fallback("boundary inside a non-text element")
            tail = etree.SubElement(new, qn("w:t"))
            tail.text = (ch.text or "")[cut:]
            tail.set(XML_SPACE, "preserve")
            ch.text = (ch.text or "")[:cut]
            ch.set(XML_SPACE, "preserve")
            rest = children[idx + 1:]
        for c in rest:
            new.append(c)                         # moves the element
        run.addnext(new)
        return new
    return None                                   # k == run length: boundary is after the run


class ParaEditor:
    """Applies a text diff to one paragraph in place."""

    def __init__(self, p, cell_mode: bool, rev: Revisions):
        self.p, self.cell_mode, self.rev = p, cell_mode, rev

    def segments(self):
        return [(r, len(_run_text(r, self.cell_mode))) for r in _runs(self.p)]

    def full_text(self) -> str:
        return "".join(_run_text(r, self.cell_mode) for r in _runs(self.p))

    def boundary(self, pos: int):
        """Make a run boundary at text offset pos. Returns the run that starts at pos (None = end)."""
        off = 0
        for r, n in self.segments():
            if off == pos:
                return r
            if off < pos < off + n:
                return _split_run(r, pos - off, self.cell_mode)
            off += n
        return None

    def runs_between(self, a: int, b: int):
        start = self.boundary(a)
        self.boundary(b)
        out, off = [], 0
        for r, n in self.segments():
            if off >= a and off + n <= b and n > 0:
                out.append(r)
            off += n
        return out, start

    def delete(self, a: int, b: int):
        runs, _ = self.runs_between(a, b)
        if self.rev.clean:
            for r in runs:
                for ch in _run_children(r):
                    if _child_len(ch, self.cell_mode):
                        r.remove(ch)
                if not _run_children(r):
                    r.getparent().remove(r)
            return
        # group consecutive runs that share a parent into one <w:del>
        groups: list[list] = []
        for r in runs:
            if groups and groups[-1][-1].getnext() is r:
                groups[-1].append(r)
            else:
                groups.append([r])
        for g in groups:
            d = self.rev.wrapper("w:del")
            g[0].addprevious(d)
            for r in g:
                d.append(r)
                for t in r.iter(qn("w:t")):
                    t.tag = qn("w:delText")
                for t in r.iter(qn("w:instrText")):
                    t.tag = qn("w:delInstrText")

    def insert(self, pos: int, text: str):
        if not text:
            return
        ref_after = self.boundary(pos)            # run starting at pos (insert before it)
        ref_before = None
        for r, n in self.segments():
            if r is ref_after:
                break
            if n > 0:
                ref_before = r
        style_src = ref_before if ref_before is not None else ref_after
        run = etree.Element(qn("w:r"))
        rpr = style_src.find(qn("w:rPr")) if style_src is not None else None
        if rpr is None:
            mark = self.p.find(qn("w:pPr") + "/" + qn("w:rPr"))   # paragraph mark formatting
            rpr = copy.deepcopy(mark) if mark is not None else None
            if rpr is not None:
                for bad in rpr.findall(qn("w:ins")) + rpr.findall(qn("w:del")):
                    rpr.remove(bad)
        if rpr is not None:
            run.append(copy.deepcopy(rpr))
        for k, part in enumerate(text.split("\t")):
            if k:
                etree.SubElement(run, qn("w:tab"))
            if part:
                t = etree.SubElement(run, qn("w:t"))
                t.text = part
                t.set(XML_SPACE, "preserve")
        node = run
        if not self.rev.clean:
            node = self.rev.wrapper("w:ins")
            node.append(run)
        if ref_before is not None:
            anchor = ref_before
            while anchor.getparent() is not None and anchor.getparent().tag == qn("w:del"):
                anchor = anchor.getparent()       # never insert inside a deletion
            anchor.addnext(node)
        elif ref_after is not None:
            anchor = ref_after
            while anchor.getparent() is not None and anchor.getparent().tag == qn("w:del"):
                anchor = anchor.getparent()
            anchor.addprevious(node)
        else:
            self.p.append(node)

    def apply(self, old: str, new: str) -> bool:
        """Turn the paragraph text `old` (stripped block text) into `new`. Returns False if it fell back."""
        full = self.full_text()
        lead = len(full) - len(full.lstrip())
        if full.strip() != old:
            raise Fallback(f"run text mismatch: {full.strip()[:30]!r} vs {old[:30]!r}")
        ops = _diff_ops(old, new)
        # Back to front, so the offsets of earlier text stay valid. Deleted runs no longer count as text
        # (they sit inside <w:del>), so after a deletion the insertion point of a replacement is still i1.
        for tag, i1, i2, j1, j2 in reversed(ops):
            if tag in ("delete", "replace"):
                self.delete(lead + i1, lead + i2)
            if tag in ("insert", "replace"):
                self.insert(lead + i1, new[j1:j2])
        return True


def _replace_all(p, new: str, cell_mode: bool, rev: Revisions):
    """Fallback: mark every text run as deleted and insert the new text at the end."""
    ed = ParaEditor(p, cell_mode, rev)
    total = len(ed.full_text())
    if total:
        ed.delete(0, total)
    ed.insert(0, new)


def edit_paragraph(p, old: str, new: str, cell_mode: bool, rev: Revisions, stats: dict) -> None:
    if old == new:
        return
    snapshot = copy.deepcopy(p)
    try:
        ParaEditor(p, cell_mode, rev).apply(old, new)
        stats["paragraph_diffs"] += 1
    except Fallback:
        # restore the original children (same element object, so callers' references stay valid) and use the
        # coarse but always-correct replacement
        for ch in list(p):
            p.remove(ch)
        for ch in list(snapshot):
            p.append(ch)
        _replace_all(p, new, cell_mode, rev)
        stats["fallbacks"] += 1


# ------------------------------------------------------------------ tables
def _cell_map(tbl) -> list[list]:
    """Grid (same expansion as converter._table_grid) -> the <w:tc> owning each grid cell, None for span fillers
    and vMerge continuation cells (their text belongs to the cell that starts the merge)."""
    grid = []
    for tr in tbl.iter(qn("w:tr")):
        if tr.getparent() is not tbl:
            continue
        row = []
        for tc in tr.findall(qn("w:tc")):
            tcpr = tc.find(qn("w:tcPr"))
            span, vm = 1, None
            if tcpr is not None:
                gs = tcpr.find(qn("w:gridSpan"))
                if gs is not None:
                    span = int(gs.get(qn("w:val"), "1"))
                v = tcpr.find(qn("w:vMerge"))
                if v is not None:
                    vm = v.get(qn("w:val"), "continue")
            for k in range(span):
                row.append(tc if k == 0 and vm != "continue" else None)
        grid.append(row)
    return grid


def _cell_paragraphs(tc) -> list:
    return [p for p in tc.iter(qn("w:p")) if "".join(t.text or "" for t in p.iter(qn("w:t"))).strip()]


def edit_cell(tc, old: str, new: str, rev: Revisions, stats: dict) -> None:
    old = old.replace("\\|", "|")
    new = strip_citations(new).replace("\\|", "|")
    if old == new:
        return
    paras = _cell_paragraphs(tc)
    olds, news = (old.split("<br>") if old else []), (new.split("<br>") if new else [])
    if not paras:                                  # empty cell: write into its first paragraph
        p = tc.find(".//" + qn("w:p"))
        if p is None:
            p = etree.SubElement(tc, qn("w:p"))
        edit_paragraph(p, "", " ".join(news), True, rev, stats)
    elif len(olds) == len(paras) == len(news):
        for p, o, n in zip(paras, olds, news):
            edit_paragraph(p, o, n, True, rev, stats)
    else:                                          # paragraph count changed: first paragraph gets all text
        for k, (p, o) in enumerate(zip(paras, olds)):
            edit_paragraph(p, o, " ".join(news) if k == 0 else "", True, rev, stats)
    stats["cells"] += 1


# ------------------------------------------------------------------ new paragraphs
def _new_paragraph(text: str, like, rev: Revisions):
    """A paragraph formatted like `like` (pPr + first text run's rPr), marked as inserted."""
    p = etree.Element(qn("w:p"))
    ppr = like.find(qn("w:pPr")) if like is not None else None
    ppr = copy.deepcopy(ppr) if ppr is not None else etree.Element(qn("w:pPr"))
    for sect in ppr.findall(qn("w:sectPr")):
        ppr.remove(sect)                           # never duplicate a section break
    p.append(ppr)
    if not rev.clean:                              # the paragraph mark itself is inserted
        mark = ppr.find(qn("w:rPr"))
        if mark is None:
            mark = etree.SubElement(ppr, qn("w:rPr"))
        mark.insert(0, rev.wrapper("w:ins"))
    run = etree.Element(qn("w:r"))
    src = next((r for r in (_runs(like) if like is not None else []) if _run_text(r, False).strip()), None)
    if src is not None and src.find(qn("w:rPr")) is not None:
        run.append(copy.deepcopy(src.find(qn("w:rPr"))))
    t = etree.SubElement(run, qn("w:t"))
    t.text = text
    t.set(XML_SPACE, "preserve")
    if rev.clean:
        p.append(run)
    else:
        ins = rev.wrapper("w:ins")
        ins.append(run)
        p.append(ins)
    return p


# ------------------------------------------------------------------ driver
def _md_blocks(sections_dir: Path) -> list[dict]:
    blocks = []
    for f in sorted(sections_dir.glob("*.md")):
        blocks += parse_md(f.read_text(encoding="utf-8"))
    return blocks


def export(run_dir: Path, out_path: Path, clean: bool = False, author: str = "DocIR Agent",
           base_dir: Path | None = None, new_dir: Path | None = None) -> dict:
    manifest = read_json(run_dir / "prep" / "manifest.json")
    src = Path(manifest["document"]["source_path"])
    if sha256_file(src) != manifest["document"]["source_sha256"]:
        raise RuntimeError(f"原件已变化，块 ID 不再可靠：{src}")
    base_dir = base_dir or run_dir / "prep" / "doc" / "sections"
    new_dir = new_dir or run_dir / "output" / "doc" / "sections"
    base = {b["id"]: b for b in _md_blocks(base_dir)}
    new_blocks = _md_blocks(new_dir)

    with zipfile.ZipFile(src) as z:
        doc_xml = z.read("word/document.xml")
    root = etree.fromstring(doc_xml)
    body = root.find(qn("w:body"))
    elements = list(body)                          # positional: block n <-> elements[n-1]
    by_id = {}
    for n, el in enumerate(elements, 1):
        by_id[n] = el
    ids = [int(v) for v in re.findall(rb'w:id="(\d+)"', doc_xml)]
    rev = Revisions(max(ids, default=0) + 1000, author, clean)
    stats = {"paragraphs": 0, "paragraph_diffs": 0, "cells": 0, "tables": 0, "new_paragraphs": 0,
             "fallbacks": 0, "skipped": []}

    def element_of(bid: str):
        m = re.match(r"^[phtx](\d+)$", bid)
        return by_id.get(int(m.group(1))) if m else None

    prev_el, last_para = None, None
    for b in new_blocks:
        if b["id"] == "new":
            text = strip_citations(b["text"])
            p = _new_paragraph(text, last_para, rev)
            (prev_el.addnext(p) if prev_el is not None else body.insert(0, p))
            prev_el = p
            stats["new_paragraphs"] += 1
            continue
        el, o = element_of(b["id"]), base.get(b["id"])
        if el is None or o is None:
            stats["skipped"].append(b["id"])
            continue
        prev_el = el
        if el.tag == qn("w:p") and o["kind"] in ("p", "h"):
            last_para = el
            new_text = strip_citations(b["text"])
            if new_text != o["text"]:
                edit_paragraph(el, o["text"], new_text, False, rev, stats)
                stats["paragraphs"] += 1
        elif el.tag == qn("w:tbl") and o["kind"] == "t" and b.get("rows") != o.get("rows"):
            grid = _cell_map(el)
            changed = False
            for i, (orow, nrow) in enumerate(zip(o["rows"], b["rows"])):
                for j, (oc, nc) in enumerate(zip(orow, nrow)):
                    if oc == nc or i >= len(grid) or j >= len(grid[i]):
                        continue
                    tc = grid[i][j]
                    if tc is None:                 # span filler / vMerge continuation: owner cell decides
                        continue
                    edit_cell(tc, oc, nc, rev, stats)
                    changed = True
            stats["tables"] += changed
    data = etree.tostring(root, xml_declaration=True, encoding="UTF-8", standalone=True)

    out_path.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(src) as zin, zipfile.ZipFile(out_path, "w", zipfile.ZIP_DEFLATED) as zout:
        for item in zin.infolist():
            zout.writestr(item, data if item.filename == "word/document.xml" else zin.read(item.filename))
    report = {"source": str(src), "output": str(out_path), "mode": "clean" if clean else "tracked",
              "revisions": rev.count, **stats}
    write_json(out_path.with_suffix(".export.json"), report)
    return report
