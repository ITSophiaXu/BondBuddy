"""[Phase 3/4] Host-only DocIR over the locked direct-authoring workspace."""
from __future__ import annotations

import hashlib
import json
import re
from collections import defaultdict

from . import financial_occurrences as finance
from .check import package, parse_xml, resolve_revisions
from .source_outline import CHAPTER, heading_role, style_map
from .word_patch import paragraph_text, q

DOCUMENT = "word/document.xml"
VERSION = "chapter-edits-v1"


def digest(raw):
    return hashlib.sha256(raw).hexdigest()


def encode(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode()


def unique_keys(pairs):
    data = dict(pairs)
    if len(data) != len(pairs):
        raise ValueError("CHAPTER_DUPLICATE_KEY")
    return data


def load(path):
    return json.loads(path.read_text(encoding="utf-8"), object_pairs_hook=unique_keys)


def locked_source(shared, host):
    data = load(host / "input.json")
    plan = load(host / "financial-plan.json")
    path = data["baseline_path"]
    if (not re.fullmatch(r"materials/m\d+\.docx", path) or plan["version"] != finance.VERSION
            or plan["input_hash"] != data["input_hash"] or plan["baseline_sha256"] != data["baseline_sha256"]
            or digest((shared / path).read_bytes()) != data["baseline_sha256"]):
        raise ValueError("INPUT_REVISION_CONFLICT")
    return data, plan, package(shared / path)


def paragraphs(block):
    if block.tag == q("p"):
        yield "", block
    elif block.tag == q("tbl"):
        for r, row in enumerate(block.findall(q("tr"))):
            for c, cell in enumerate(row.findall(q("tc"))):
                for p, paragraph in enumerate(cell.findall(q("p"))):
                    yield f"/r{r}/c{c}/p{p}", paragraph


def docir(root, styles):
    """Use physical body/row/cell positions, never titles or flattened merged cells."""
    chapters = []
    current = {"id": "ch0000", "title": "前置内容", "blocks": []}
    fields = []
    for index, node in enumerate(root.find(q("body"))):
        kind = {q("p"): "p", q("tbl"): "t"}.get(node.tag, "x")
        block = {"id": f"{kind}{index + 1:05}", "index": index, "paragraphs": []}
        for suffix, p in paragraphs(node):
            text = paragraph_text(p)
            title = text.strip()
            role = heading_role(p, styles) if kind == "p" else None
            protected = bool(fields)
            for item in p.iter():
                if item.tag == q("fldChar"):
                    if item.get(q("fldCharType")) == "begin":
                        fields.append(index)
                    elif item.get(q("fldCharType")) == "end" and fields:
                        fields.pop()
                if item.tag in {q("fldChar"), q("fldSimple"), q("instrText"), q("drawing"),
                                q("object"), q("pict"), q("sdt")}:
                    protected = True
            toc = (role and role["kind"] == "toc") or re.search(r"(?:\t|[.．…·]{2,}|\s{2,})\s*\d+$", title)
            if kind == "p" and title and not protected and not toc and role and role["level"] == 0 and (
                    role["recognition"] != "text_candidate" or
                    (CHAPTER.match(title) and len(title) <= 40 and not re.search(r"[。；！？]", title))):
                if current["blocks"]:
                    chapters.append(current)
                current = {"id": f"ch{index + 1:04}", "title": title, "blocks": []}
            block["paragraphs"].append({"id": block["id"] + suffix, "text": text,
                                        "editable": not (protected or toc or role or not title)})
        current["blocks"].append(block)
    if current["blocks"]:
        chapters.append(current)
    if not chapters or chapters[-1]["id"] == "ch0000":
        raise ValueError("CHAPTER_HEADINGS_MISSING")
    return chapters


def prepare(shared, host, area):
    data, plan, parts = locked_source(shared, host)
    root = resolve_revisions(parse_xml(parts[DOCUMENT]), True)
    chapters = docir(root, style_map(parts))
    tables = {t["id"]: t["baseline_block"] for t in plan["tables"]}
    positions = defaultdict(list)
    for item in plan["positions"]:
        index = tables[item["table"]] if "table" in item else item.get("block")
        if index is not None:
            positions[index].append(item)
    manifest = []
    plan_hash = digest(encode(plan))
    for chapter in chapters:
        indexes = {block["index"] for block in chapter["blocks"]}
        card = {**chapter, "version": VERSION, "input_hash": data["input_hash"],
                "baseline_sha256": data["baseline_sha256"], "plan_sha256": plan_hash,
                "source_periods": data["source_reporting_periods"],
                "target_periods": (data["target"].get("details") or {}).get("target_reporting_periods", []),
                "tables": [t for t in plan["tables"] if t["baseline_block"] in indexes],
                "positions": [p for b in chapter["blocks"] for p in positions[b["index"]]],
                "unresolved": plan["unresolved"]}
        raw = encode(card)
        (area / (chapter["id"] + ".json")).write_bytes(raw)
        manifest.append({"id": chapter["id"], "sha256": digest(raw), "blocks": len(indexes)})
    (area / "manifest.json").write_bytes(encode(manifest))
    return manifest


def validate(card, result):
    if (not isinstance(result, dict) or set(result) != {"version", "id", "card_sha256", "edits"}
            or result["version"] != VERSION or result["id"] != card["id"]
            or result["card_sha256"] != digest(encode(card)) or not isinstance(result["edits"], list)):
        raise ValueError("CHAPTER_RESULT_INVALID")
    anchors = {p["id"]: p for b in card["blocks"] for p in b["paragraphs"]}
    edits = {}
    for edit in result["edits"]:
        if not isinstance(edit, dict) or set(edit) != {"id", "before", "after"} or not isinstance(edit["id"], str):
            raise ValueError("CHAPTER_EDIT_INVALID")
        key = edit["id"]
        if key in edits:
            raise ValueError("CHAPTER_DUPLICATE_EDIT")
        if key not in anchors or not anchors[key]["editable"]:
            raise ValueError("CHAPTER_OUT_OF_SCOPE")
        if edit["before"] != anchors[key]["text"]:
            raise ValueError("CHAPTER_SOURCE_MISMATCH")
        after = edit["after"]
        if (not isinstance(after, str) or not after.strip() or after == edit["before"]
                or len(after) > 32768 or CHAPTER.match(after.strip()) and not CHAPTER.match(edit["before"].strip())):
            raise ValueError("CHAPTER_EDIT_INVALID")
        edits[key] = after
    return edits


def merge(cards, results):
    by_id = {}
    for result in results:
        if not isinstance(result, dict) or not isinstance(result.get("id"), str):
            raise ValueError("CHAPTER_RESULT_INVALID")
        if result["id"] in by_id:
            raise ValueError("CHAPTER_DUPLICATE")
        by_id[result["id"]] = result
    if set(by_id) != {card["id"] for card in cards} or len(cards) != len(by_id):
        raise ValueError("CHAPTER_COVERAGE_INVALID")
    ordered = {}
    for card in cards:
        edits = validate(card, by_id[card["id"]])
        for block in card["blocks"]:
            for p in block["paragraphs"]:
                if p["id"] in edits:
                    ordered[p["id"]] = edits[p["id"]]
    if not ordered:
        raise ValueError("WORD_NO_REVISIONS")
    return ordered
