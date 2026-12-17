"""docx -> DocIR: detect chapters from the uploaded prospectus and render each chapter as Markdown.

Every top-level body element becomes one block with a stable id:
  p0001  paragraph      h0002  heading-like paragraph (chapter / section titles)
  t0003  table          x0004  locked block (TOC lines, empty-text objects, section breaks)
The original XML is NOT copied anywhere: block ids are positional (the n-th body element), so the XML of any
block can be read back from the original docx on demand (load_block_xml). The manifest records the source
sha256 so a replaced or edited original is detected instead of silently mis-mapping ids.
"""
from __future__ import annotations

import json
import re
from pathlib import Path

from docx import Document
from docx.oxml.ns import qn
from lxml import etree

from .util import norm_space, sha256_file, validate, write_json

CHAPTER_RE = re.compile(r"^第[一二三四五六七八九十百]+[节章]")
SECOND_RE = re.compile(r"^[一二三四五六七八九十]+、")
THIRD_RE = re.compile(r"^[（(][一二三四五六七八九十]+[）)]")
PAGE_TAIL_RE = re.compile(r"[\t\s.…·]+\d+$")
PROTECTED = {qn("w:drawing"): "img", qn("w:pict"): "img", qn("w:object"): "obj",
             qn("w:footnoteReference"): "fn", qn("w:endnoteReference"): "fn", qn("w:txbxContent"): "txbx"}


def _para_text_and_tokens(p, bid: str) -> tuple[str, list[str]]:
    """Plain text of a paragraph; protected objects become {{obj:<bid>-<n>}} tokens in run order."""
    out, tokens, n = [], [], 0
    for el in p.iter():
        if el.tag == qn("w:t"):
            out.append(el.text or "")
        elif el.tag == qn("w:tab"):
            out.append("\t")
        elif el.tag in (qn("w:br"), qn("w:cr")):
            out.append(" ")
        elif el.tag in PROTECTED:
            n += 1
            tok = f"{{{{obj:{bid}-{n}}}}}"
            tokens.append(tok)
            out.append(tok)
    return "".join(out).replace("\n", " "), tokens


def _style_name(p, styles) -> str:
    ppr = p.find(qn("w:pPr"))
    sid = None
    if ppr is not None and ppr.find(qn("w:pStyle")) is not None:
        sid = ppr.find(qn("w:pStyle")).get(qn("w:val"))
    return styles.get(sid, sid or "Normal")


def _cell_text(tc) -> str:
    parts = []
    for p in tc.iter(qn("w:p")):
        parts.append("".join(x.text or "" for x in p.iter(qn("w:t"))).strip())
    return "<br>".join(x for x in parts if x).replace("|", "\\|")


def _table_grid(tbl) -> tuple[list[list[str]], bool]:
    """Expand gridSpan/vMerge so every row has the same number of cells.

    - gridSpan=n (horizontal merge): the text goes to the first grid column, the remaining n-1 columns are "".
    - vMerge="continue" (vertical merge): the cell repeats the text of the cell above (vmerge_prev),
      so a reader sees the label on every row it applies to.
    The resulting rectangle is what the agent edits; L05 forbids changing its size.
    """
    rows, merged = [], False
    vmerge_prev: dict[int, str] = {}
    for tr in tbl.iter(qn("w:tr")):
        if tr.getparent() is not tbl:   # skip nested tables' rows
            continue
        row, col = [], 0
        for tc in tr.findall(qn("w:tc")):
            tcpr = tc.find(qn("w:tcPr"))
            span = 1
            vm = None
            if tcpr is not None:
                gs = tcpr.find(qn("w:gridSpan"))
                if gs is not None:
                    span = int(gs.get(qn("w:val"), "1")); merged = merged or span > 1
                v = tcpr.find(qn("w:vMerge"))
                if v is not None:
                    vm = v.get(qn("w:val"), "continue"); merged = True
            text = _cell_text(tc)
            if vm == "continue":
                text = vmerge_prev.get(col, "")
            for k in range(span):
                row.append(text if k == 0 else "")
                if vm in ("restart", None) and k == 0:
                    vmerge_prev[col] = text
                col += 1
        rows.append(row)
    width = max((len(r) for r in rows), default=0)
    return [r + [""] * (width - len(r)) for r in rows], merged


def parse_docx(path: Path, with_xml: bool = False) -> list[dict]:
    """Return ordered blocks: {id, kind, text, style, level?, tokens, rows?} (+ "xml" when with_xml=True).

    Serializing the original XML of every block costs ~25% of the parse time and ~16 MB of strings for the
    任丘 prospectus, and only load_block_xml (export) needs it, so it is off by default."""
    doc = Document(str(path))
    styles = {s.style_id: s.name for s in doc.styles}
    blocks, n = [], 0
    # Walk top-level body children in order; n is the running position used to build stable ids,
    # so the same document always yields the same block ids (p0001, t0002, ...).
    for el in doc.element.body.iterchildren():
        tag = etree.QName(el).localname
        n += 1
        if tag == "p":
            style = _style_name(el, styles)
            tmp_id = f"p{n:04d}"
            text, tokens = _para_text_and_tokens(el, tmp_id)
            text = text.strip()
            flat = norm_space(text)
            # Chapter detection: Word "toc*" styles are table-of-contents lines (locked); a short paragraph
            # starting with "第X节/第X章" and without a trailing page number is a chapter heading.
            if style.lower().startswith("toc"):
                kind = "x"   # TOC line: regenerated, never edited
            elif CHAPTER_RE.match(flat) and len(flat) <= 40 and not PAGE_TAIL_RE.search(text):
                kind = "h"
            elif not text:
                kind = "x" if tokens or el.find(".//" + qn("w:sectPr")) is not None else "e"
            else:
                kind = "p"
            bid = f"{kind if kind in 'phx' else 'x'}{n:04d}"
            if tokens and bid != tmp_id:
                text = text.replace(f"obj:{tmp_id}-", f"obj:{bid}-")
                tokens = [t.replace(f"obj:{tmp_id}-", f"obj:{bid}-") for t in tokens]
            blocks.append({"id": bid, "kind": "x" if kind == "e" else kind, "text": text, "style": style,
                           "tokens": tokens, "level": 1 if kind == "h" else None,
                           "xml": etree.tostring(el, encoding="unicode") if with_xml else None})
        elif tag == "tbl":
            rows, merged = _table_grid(el)
            blocks.append({"id": f"t{n:04d}", "kind": "t", "text": "", "rows": rows, "merged": merged,
                           "style": "table", "tokens": [],
                           "xml": etree.tostring(el, encoding="unicode") if with_xml else None})
        else:  # bookmarks, sectPr ...
            blocks.append({"id": f"x{n:04d}", "kind": "x", "text": "", "style": tag, "tokens": [],
                           "xml": etree.tostring(el, encoding="unicode") if with_xml else None})
    return blocks


def detect_chapters(blocks: list[dict]) -> list[dict]:
    # The number of chapters is whatever the uploaded document contains (任丘: 16 sections + front matter).
    """Chapter = run of blocks starting at a level-1 heading; front matter before the first heading is chapter 00."""
    chapters, current = [], {"title": "封面、目录及释义", "blocks": []}
    for b in blocks:
        if b["kind"] == "h":
            if current["blocks"]:
                chapters.append(current)
            current = {"title": norm_space(b["text"]), "blocks": []}
        current["blocks"].append(b)
    chapters.append(current)
    return chapters


def block_chars(b: dict) -> int:
    if b["kind"] == "t":
        return sum(len(c) for r in b["rows"] for c in r)
    return len(b["text"])


def render_block(b: dict) -> str:
    if b["kind"] == "t":
        rows = b["rows"]
        head = f"<!-- b:{b['id']} table rows={len(rows)} cols={len(rows[0]) if rows else 0}{' merged=1' if b.get('merged') else ''} -->"
        lines = [head]
        for i, r in enumerate(rows):
            lines.append("| " + " | ".join(r) + " |")
            if i == 0:
                lines.append("|" + "---|" * len(r))
        return "\n".join(lines)
    if b["kind"] == "h":
        return f"<!-- b:{b['id']} heading level=1 -->\n# {b['text']}"
    if b["kind"] == "x":
        label = "locked" + (f" text={json.dumps(b['text'][:60], ensure_ascii=False)}" if b["text"] else "")
        return f"<!-- b:{b['id']} {label} -->"
    return f"<!-- b:{b['id']} -->\n{b['text']}"


def segments_for(chapter_blocks: list[dict], limit: int) -> list[dict]:
    """Split a large chapter into consecutive ranges at second-level headings (一、二、...), and inside a
    second-level section that alone exceeds the limit, at third-level headings ((一)、(二)...)."""
    total = sum(block_chars(b) for b in chapter_blocks)
    if limit <= 0 or total <= limit:
        return []
    def heading_at(rule):
        return [i for i, b in enumerate(chapter_blocks) if i and b["kind"] == "p" and rule.match(norm_space(b["text"]))
                and len(b["text"]) <= 40]
    sizes = [block_chars(b) for b in chapter_blocks]
    cuts = [0] + heading_at(SECOND_RE)
    # A second-level section that alone exceeds the limit is cut further at its third-level headings
    # ((一)、(二)...), e.g. 管理层讨论与分析 (38k chars in Renqiu June) into its analyses.
    third = heading_at(THIRD_RE)
    ends = cuts[1:] + [len(chapter_blocks)]
    cuts = sorted(set(cuts) | {i for a, z in zip(cuts, ends) if sum(sizes[a:z]) > limit for i in third if a < i < z})
    parts, start, size = [], 0, 0
    bounds = cuts[1:] + [len(chapter_blocks)]
    seg_start = 0
    for i, end in enumerate(bounds):
        piece = sum(sizes[cuts[i]:end])
        if size and size + piece > limit:
            parts.append((seg_start, cuts[i]))
            seg_start, size = cuts[i], 0
        size += piece
    parts.append((seg_start, len(chapter_blocks)))
    segs = []
    for k, (a, b_) in enumerate(parts, 1):
        first, last = chapter_blocks[a], chapter_blocks[b_ - 1]
        heading = next((x["text"] for x in chapter_blocks[a:b_] if x["kind"] == "p"
                        and (SECOND_RE.match(norm_space(x["text"])) or THIRD_RE.match(norm_space(x["text"])))), first["text"][:30])
        segs.append({"key": f"s{k}", "first_block": first["id"], "last_block": last["id"],
                     "from_heading": heading[:40], "char_count": sum(sizes[a:b_])})
    return segs


def convert(prospectus: Path, out_dir: Path, segment_limit: int = 0) -> tuple[dict, list[dict]]:
    """Input: the whole prospectus. Output (under out_dir):
      doc/sections/NN-<title>.md  one Markdown file per detected chapter (agent-editable)
      manifest.json               chapter list with block ids + source path / sha256 (schema: manifest)
    The original docx stays the single source of the block XML (see load_block_xml).
    segment_limit > 0 additionally records split points for very large chapters (off by default).
    Returns (manifest, blocks): the parsed blocks are handed back so the caller (prepare) can reuse them
    instead of parsing the same docx a second time."""
    blocks = parse_docx(prospectus)
    chapters = detect_chapters(blocks)
    sec_dir = out_dir / "doc" / "sections"
    sec_dir.mkdir(parents=True, exist_ok=True)
    manifest_chapters = []
    for i, ch in enumerate(chapters):
        key = f"c{i:02d}"
        safe = re.sub(r'[\\/:*?"<>|]', "", ch["title"])[:24]
        rel = f"doc/sections/{i:02d}-{safe}.md"
        (out_dir / rel).write_text("\n\n".join(render_block(b) for b in ch["blocks"]) + "\n", encoding="utf-8")
        manifest_chapters.append({"key": key, "index": i, "title": ch["title"], "file": rel,
                                  "char_count": sum(block_chars(b) for b in ch["blocks"]),
                                  "block_ids": [b["id"] for b in ch["blocks"]],
                                  "segments": segments_for(ch["blocks"], segment_limit)})
    manifest = {"schema_version": "1.0",
                "document": {"source_path": str(prospectus), "source_sha256": sha256_file(prospectus),
                             "block_count": len(blocks), "chapter_count": len(chapters)},
                "chapters": manifest_chapters}
    validate(manifest, "manifest")
    write_json(out_dir / "manifest.json", manifest)
    return manifest, blocks


class SourceChanged(RuntimeError):
    """The original docx no longer matches the sha256 recorded in manifest.json."""


def load_block_xml(manifest: dict, ids: set[str] | None = None) -> dict[str, str]:
    """Read the original XML of the given blocks (all blocks if ids is None) from the source docx.

    Used by the exporter (unchanged blocks are written back as-is; changed blocks get tracked changes on top of
    their original runs) and by roundtrip_check. Fails loudly if the source file changed since prepare."""
    doc = manifest["document"]
    src = Path(doc["source_path"])
    if sha256_file(src) != doc["source_sha256"]:
        raise SourceChanged(f"原件已变化，块 ID 不再可靠：{src}")
    return {b["id"]: b["xml"] for b in parse_docx(src, with_xml=True) if ids is None or b["id"] in ids}


def roundtrip_check(prospectus: Path, out_dir: Path) -> dict:
    """(1) Markdown parses back to the same block texts;
    (2) the chapter files contain every block of the original exactly once, in document order, so the original
        body can be rebuilt from (block ids -> original XML);
    (3) the original file is unchanged since prepare (sha256)."""
    from .lint import parse_md
    from .util import read_json
    manifest = read_json(out_dir / "manifest.json")
    ordered = parse_docx(prospectus)
    blocks = {b["id"]: b for b in ordered}
    text_mismatch, seen = [], []
    for md in sorted((out_dir / "doc" / "sections").glob("*.md")):
        for pb in parse_md(md.read_text(encoding="utf-8")):
            seen.append(pb["id"])
            ob = blocks.get(pb["id"])
            if ob is None:
                text_mismatch.append(pb["id"]); continue
            if ob["kind"] == "t":
                if pb.get("rows") != ob["rows"]:
                    text_mismatch.append(pb["id"])
            elif ob["kind"] in ("p", "h") and pb["text"] != ob["text"]:
                text_mismatch.append(pb["id"])
    return {"blocks": len(blocks), "text_mismatch": text_mismatch,
            "order_ok": seen == [b["id"] for b in ordered],          # every block once, in original order
            "source_unchanged": sha256_file(prospectus) == manifest["document"]["source_sha256"]}
