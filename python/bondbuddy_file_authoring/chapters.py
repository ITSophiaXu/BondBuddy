"""[Phase 3/4] Host-only DocIR over the locked direct-authoring workspace."""
from __future__ import annotations

import argparse
import hashlib
import json
import re
from collections import defaultdict
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile

from . import financial_occurrences as finance
from .check import package, parse_xml, resolve_revisions, stories
from .source_outline import CHAPTER, heading_role, style_map
from .word_patch import Patcher, paragraph_text, q, serialized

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
    try:
        return json.loads(path.read_text(encoding="utf-8"), object_pairs_hook=unique_keys)
    except (json.JSONDecodeError, UnicodeDecodeError) as exc:
        raise ValueError("CHAPTER_JSON_INVALID") from exc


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
            numbered = kind == "p" and CHAPTER.match(title) and len(title) <= 40 and not re.search(r"[。；！？]", title)
            toc = (role and role["kind"] == "toc") or (numbered and re.search(r"[\s.．…·]+\d+$", title))
            top_level = role and role["level"] == 0 and role["recognition"] != "text_candidate"
            if kind == "p" and title and not protected and not toc and (numbered or top_level):
                if current["blocks"]:
                    chapters.append(current)
                current = {"id": f"ch{index + 1:04}", "title": title, "blocks": []}
            block["paragraphs"].append({"id": block["id"] + suffix, "text": text,
                                        "editable": not (protected or numbered or role or (not title and kind != "t"))})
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
                or re.search(r"[\x00-\x08\x0b-\x1f\ud800-\udfff\ufffe\uffff]", after)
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


def check_finance(plan, body, changed):
    blocks = finance.layout_document(body)
    audit = finance.audit(plan, blocks)
    # A rewritten sentence cannot make a known conflict disappear by losing its match.
    verified, displays = set(), {}
    for item in audit["positions"]:
        if item["verdict"] in {"wrong", "missing"} or (
                item["expected"] is not None and item["verdict"] != "correct"):
            raise ValueError("CHAPTER_FINANCIAL_MISMATCH:" + item["verdict"])
        target = item.get("target")
        if target and item["verdict"] == "correct":
            verified.add((target["block"], target.get("row"), target.get("cell"), tuple(target.get("span", []))))
            # Even retained values can disagree across the source's prose and tables.
            if item.get("period") and item.get("expected") is not None and item["account"] in finance.PRIMARY_ACCOUNTS:
                key = (item["scope"], item["account"], item.get("start"), item["period"], item["unit"], item["precision"])
                shown = finance.display(item["expected"], item["unit"], item["precision"])
                if displays.setdefault(key, shown) != shown:
                    raise ValueError("CHAPTER_FINANCIAL_CONFLICT")

    # The frozen denominator alone cannot see a newly written reference elsewhere.
    facts = defaultdict(list)
    for fact in plan["source_facts"]:
        facts[fact["scope"], fact["period"], fact["account"]].append(fact)
    accounts = {key[2] for key in facts}
    for block in blocks:
        if block["block"] not in changed or block["external"] or not accounts:
            continue
        if block["kind"] == "t":
            refs = finance.fields(block, default_scope=block["scope"] or "consolidated",
                                  default_unit=block["unit"])
        else:
            refs = finance.narrative_references(block["text"], accounts)
        for ref in refs:
            span = tuple(ref["span"]) if block["kind"] == "p" else ()
            if (block["block"], ref.get("row"), ref.get("cell"), span) in verified:
                continue
            key = (ref.get("scope") or block["scope"] or "consolidated", ref["period"], ref["account"])
            if key not in facts or ref["value"] is None or ref["unit"] not in {"元", "万元", "亿元"}:
                continue
            source = finance.unique_fact(facts, (*key, ref["start"]) if ref.get("start") else key)
            if not source:
                raise ValueError("CHAPTER_FINANCIAL_SOURCE_CONFLICT")
            if block["kind"] == "t":
                actual, precision = finance.decimal(ref["text"]), ref["precision"]
            else:
                actual = ref["value"]
                precision = max(0, -actual.as_tuple().exponent)
            wanted = finance.display(source["value"], ref["unit"], precision)
            if actual != finance.decimal(wanted):
                raise ValueError("CHAPTER_FINANCIAL_CONFLICT")
    return finance.summary(audit)


def insert_planned_rows(root, plan, author):
    """Only the host can add a row absent from the source, and only from a frozen fact."""
    additions = [p for p in plan["positions"] if p["action"] == "insert" and p["expected"] is not None]
    if not additions:
        return []
    ids = {p["table"] for p in additions}
    subset = {**plan, "positions": additions, "tables": [t for t in plan["tables"] if t["id"] in ids]}
    report = finance.repair_document(root, subset, author)
    if not set(report["corrected"]) <= {p["id"] for p in additions}:
        raise ValueError("CHAPTER_INSERT_OUT_OF_SCOPE")
    return report["corrected"]


def export(shared, host, area):
    data, plan, parts = locked_source(shared, host)
    manifest = load(area / "manifest.json")
    cards, results = [], []
    plan_hash = digest(encode(plan))
    for item in manifest:
        key = item["id"]
        if not re.fullmatch(r"ch\d+", key):
            raise ValueError("CHAPTER_MANIFEST_INVALID")
        card = load(area / (key + ".json"))
        if (card["id"] != key or digest(encode(card)) != item["sha256"] or card["plan_sha256"] != plan_hash
                or card["baseline_sha256"] != data["baseline_sha256"] or card["input_hash"] != data["input_hash"]):
            raise ValueError("INPUT_REVISION_CONFLICT")
        cards.append(card)
        result = load(area / (key + ".result.json"))
        if not isinstance(result, dict) or result.get("id") != key:
            raise ValueError("CHAPTER_RESULT_INVALID")
        results.append(result)
    edits = merge(cards, results)
    root = resolve_revisions(parse_xml(parts[DOCUMENT]), True)
    body = root.find(q("body"))
    blocks = [b for card in cards for b in card["blocks"]]
    if [b["index"] for b in blocks] != list(range(len(body))):
        raise ValueError("CHAPTER_COVERAGE_INVALID")
    author = data["revision_author"]
    patcher = Patcher(root, True, author)
    expected, changed = {}, set()
    for block, node in zip(blocks, body):
        for suffix, paragraph in paragraphs(node):
            anchor = block["id"] + suffix
            text = paragraph_text(paragraph)
            expected[anchor] = edits.get(anchor, text)
            if anchor in edits:
                changed.add(block["index"])
                patcher.patch(paragraph, text, edits[anchor])
    additions = insert_planned_rows(root, plan, author)
    tracked = {**parts, DOCUMENT: serialized(root)}
    if stories(tracked, False, author) != stories(parts, True):
        raise ValueError("WORD_REJECT_MISMATCH")
    accepted = parse_xml(tracked[DOCUMENT])
    # Compare model edits at original row coordinates, not shifted by host insertions.
    for row in list(accepted.iter(q("tr"))):
        if row.find(q("trPr") + "/" + q("ins")) is not None:
            row.getparent().remove(row)
    resolve_revisions(accepted, True)
    actual = {b["id"] + suffix: paragraph_text(p)
              for b, node in zip(blocks, accepted.find(q("body"))) for suffix, p in paragraphs(node)}
    if actual != expected or not edits.keys() <= actual.keys():
        raise ValueError("WORD_ACCEPT_MISMATCH")
    if additions:
        accepted = resolve_revisions(parse_xml(tracked[DOCUMENT]), True)
    report = {"version": VERSION, "chapters": manifest, "edited": list(edits), "inserted": additions,
              "financial": check_finance(plan, accepted.find(q("body")), changed)}
    (area / "chapter-report.json").write_bytes(encode(report))
    with ZipFile(area / "tracked.docx", "x", ZIP_DEFLATED) as output:
        for name, raw in tracked.items():
            output.writestr(name, raw)
    return report


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("action", choices=["prepare", "validate", "export"])
    parser.add_argument("--shared", type=Path, required=True)
    parser.add_argument("--area", type=Path, required=True)
    parser.add_argument("--chapter")
    args = parser.parse_args()
    if args.action == "validate":
        if not re.fullmatch(r"ch\d+", args.chapter or ""):
            raise ValueError("CHAPTER_RESULT_INVALID")
        validate(load(args.area / (args.chapter + ".json")), load(args.area / (args.chapter + ".result.json")))
        return
    action = prepare if args.action == "prepare" else export
    action(args.shared, args.shared.parent / "host", args.area)


if __name__ == "__main__":
    main()
