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
    if plan.get("anchored"):
        for chapter in chapters:
            for block in chapter["blocks"]:
                labels = {(old["label_row"], old["label_cell"]) for p in positions[block["index"]]
                          if (old := p.get("old")) and "label_row" in old}
                for p in block["paragraphs"]:
                    cell = re.search(r"/r(\d+)/c(\d+)/", p["id"])
                    if cell and tuple(map(int, cell.groups())) in labels:
                        p["editable"] = False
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


def direct_references(text, accounts, reporting_periods):
    """Check new balance assertions, not a prior sentence's account against a delta or a subset."""
    amounts = finance.prose_amounts(text)
    indexes = {m["span"][0]: i for i, m in enumerate(amounts)}
    for ref in finance.narrative_references(text, accounts):
        start = ref["span"][0]
        i = indexes[start]
        first, last = finance.amount_series(text, amounts, i)
        end = amounts[first]["span"][0]
        lo = max(finance.clause_span(text,end)[0], amounts[first-1]["span"][1] if first else 0)
        prefix = finance.compact(text[lo:end])
        labels = {ref["account"], *(k for k,v in finance.ALIASES.items() if v==ref["account"])}
        name = max((key for key in labels if key in prefix), key=len, default=None)
        if not name:
            continue
        before, _, after = prefix.rpartition(name)
        if (re.search(r"受限|前[一二三四五六七八九十\d]+[名大]|账龄|年以上|(?:局|委员会|有限公司|政府性)$|该公司|子公司|部分$", before.split(",")[-1])
                or re.search(r"增加|减少|变动|增长|下降|较上|同比|环比|同期|其中|扣除|本期发生|受限|计提|转回|所占|利息|融资租赁|回款", after)):
            continue
        ref["period"] = finance.series_period(text, amounts, i, reporting_periods)
        if "分别" in after and last > first:
            dates = finance.periods(prefix)
            if len(dates) == 1 and before.endswith("其"):
                continue
            if len(dates) == 1 and last == first+1:
                names = [label for label in accounts if any(before.endswith(label+sep) for sep in "与和及、")]
                if names:
                    ref["period"] = dates[0]["end"]
                    if i == first:
                        ref["account"] = max(names,key=len)
        ref["scope"] = finance.scope(prefix)
        yield ref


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
            if item.get("period") and item.get("expected") is not None and not item.get("context_only") and item["account"] in finance.PRIMARY_ACCOUNTS:
                key = (item["scope"], item["account"], item.get("denominator"), item.get("start"), item["period"], item["unit"], item["precision"])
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
            refs = finance.fields({**block, "anchored": plan.get("anchored")}, default_scope=block["scope"] or "consolidated",
                                  default_unit=block["unit"])
        elif plan.get("anchored"):
            refs = direct_references(block["text"], accounts, plan["reporting_periods"])
        else:
            refs = finance.narrative_references(block["text"], accounts)
        for ref in refs:
            span = tuple(ref["span"]) if block["kind"] == "p" else ()
            if (block["block"], ref.get("row"), ref.get("cell"), span) in verified:
                continue
            key = (ref.get("scope") or block["scope"] or "consolidated", ref["period"], ref["account"])
            if key not in facts or ref["value"] is None or ref["unit"] not in {"元", "万元", "亿元"}:
                continue
            if block["kind"] == "t":
                actual, precision = finance.decimal(ref["text"]), ref["precision"]
            else:
                actual = ref["value"]
                precision = max(0, -actual.as_tuple().exponent)
            source = finance.unique_fact(facts, (*key, ref["start"]) if ref.get("start") else key)
            if not source:
                raise ValueError("CHAPTER_FINANCIAL_SOURCE_CONFLICT")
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


def projection(blocks, body):
    return {b["id"] + suffix: paragraph_text(p)
            for b, node in zip(blocks, body, strict=True) for suffix, p in paragraphs(node)}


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
    if projection(blocks, resolve_revisions(parse_xml(serialized(root)), True).find(q("body"))) != expected:
        raise ValueError("WORD_ACCEPT_MISMATCH")
    if plan.get("anchored"):
        corrected = finance.repair_document(root, {**plan, "positions": [
            p for p in plan["positions"] if p["kind"] == "cell"]}, author)["corrected"]
        additions = [key for key in corrected if key.startswith("new:")]
    else:
        additions = insert_planned_rows(root, plan, author)
        corrected = additions
    # Empty text runs in inserted rows must have their canonical serialization
    # before hashing. Direct delivery parses and serializes the same XML again.
    tracked = {**parts, DOCUMENT: serialized(parse_xml(serialized(root)))}
    if stories(tracked, False, author) != stories(parts, True):
        raise ValueError("WORD_REJECT_MISMATCH")
    accepted = resolve_revisions(parse_xml(tracked[DOCUMENT]), True)
    if projection(blocks, accepted.find(q("body"))) != projection(blocks, body):
        raise ValueError("WORD_ACCEPT_MISMATCH")
    report = {"version": VERSION, "chapters": manifest, "edited": list(edits), "inserted": additions, "corrected": corrected,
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
