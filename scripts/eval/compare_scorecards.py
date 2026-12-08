"""Compare material acceptance evidence in the immutable generations of two scorecards."""
import argparse
import ast
from collections import Counter, defaultdict
from functools import lru_cache
import hashlib
import io
import json
import os
from pathlib import Path
import re
import sys
from string import ascii_letters, digits


ITEM_ID = re.compile(r"(?:[A-Z]-[0-9a-f]{8}|X-[0-9a-f]{16})(?:-[1-9][0-9]*)?"
                     r"|B-[0-9a-f]{64}|(?:native-target|native-ambiguous|unmatched)-[0-9]+")
PART = re.compile(r"word/(?:document|header[0-9]+|footer[0-9]+|footnotes|endnotes|comments)\.xml")
# A package-relative XML member uses URI path characters. Only the standard names above are public.
XML_MEMBER = re.compile(r"(?:[a-z0-9._~!$&'()*+,;=:@/-]|%[0-9a-f]{2})+\.xml", re.ASCII | re.IGNORECASE)
COORDINATES = {"paragraph", "table", "row", "cell", "start", "end", "section_properties", "word_section", "section"}
RESULTS = {"pass", "fail", "pending_human"}
# These are scorer-issued codes. An arbitrary string from a private file is never a public reason.
REASONS = set("""
absence_unverified addition_omitted_at_verified_position adjudicated_equivalent deletion_unverified
equivalent_quantities field_not_uniquely_located field_projection_unverified historical_content_or_scope_changed
historical_content_removed historical_position_unverified incorrect_fact matches_native_target matches_target
matches_target_in_verified_text_remainder matches_target_or_equivalent material_or_position_unresolved
material_unresolved native_position_ambiguous native_position_unverified native_target_mismatch
output_position_unverified output_role_context_changed position_unverified quantity_or_period_mismatch
rejected_disclosure required_change_missing same_reviewed_text_field target_content_missing target_deletion
target_deletion_missing target_mismatch target_requires_same_printed_marker target_value_pending
unchanged_at_historical_position unclassified_reader_change unexpected_addition_or_omission unexpected_change
unexpected_native_addition unsupported_insertion verified_fact wording_needs_review
""".split())


@lru_cache(maxsize=1)
def known_reasons():
    # The frozen vocabulary covers older releases. A later rule may introduce a new code in
    # its own scorer module. Only literal machine labels present in that public code qualify.
    codes = REASONS.copy()
    for path in (Path(__file__).parent / "scorers").rglob("*.py"):
        parsed = ast.parse(path.read_bytes(), filename="<scorer>")
        for node in ast.walk(parsed):
            if (isinstance(node, ast.Constant) and isinstance(node.value, str) and len(node.value) <= 100
                    and re.fullmatch(r"[a-z][a-z0-9]*(?:_[a-z0-9]+)+", node.value)):
                codes.add(node.value)
    return codes


def public_part(part):
    if not isinstance(part, str):
        return None
    if PART.fullmatch(part):
        return part
    segments = part.split("/")
    if (not XML_MEMBER.fullmatch(part) or ":" in segments[0]
            or any(not segment or segment.endswith(".") for segment in segments)):
        return None
    # OPC forbids escaped separators and escaped URI-unreserved characters. Exclude controls as well.
    for escape in re.findall(r"%([0-9A-Fa-f]{2})", part):
        octet = int(escape, 16)
        if octet < 32 or octet == 127 or chr(octet) in ascii_letters + digits + "-._~/\\":
            return None
    return "sha256:" + hashlib.sha256(part.encode("ascii")).hexdigest()


def safe_location(value):
    if value is None:
        return None
    if not isinstance(value, dict):
        raise ValueError
    location = {key: value[key] for key in COORDINATES if type(value.get(key)) is int and value[key] >= 0}
    part = public_part(value.get("part"))
    if part is not None:
        location["part"] = part
    if value.get("implicit_section") is True:
        location["implicit_section"] = True
    return location or None


def verified_sidecars(directory, with_text):
    hashes, snapshots = [], {}
    for name in ("changes.jsonl", "core.jsonl", "evidence.json", "text-audit.jsonl"):
        digest = hashlib.sha256()
        with (directory / name).open("rb") as stream:
            if name == "evidence.json" or (with_text and name in ("changes.jsonl", "text-audit.jsonl")):
                snapshots[name] = stream.read()
                digest.update(snapshots[name])
            else:
                for chunk in iter(lambda: stream.read(1024 * 1024), b""):
                    digest.update(chunk)
        hashes.append(digest.hexdigest())
    # score_document publishes this ordered SHA-256 list as compact UTF-8 JSON.
    encoded = json.dumps(hashes, separators=(",", ":")).encode("utf-8")
    if hashlib.sha256(encoded).hexdigest() != directory.name:
        raise ValueError
    return snapshots


def read_card(path, with_text):
    card = json.loads(path.read_bytes())
    case = card["case_id"]
    ref = card["changes_ref"]
    match = re.fullmatch(r"private://((?:[A-Za-z0-9_.-]+/)+)([a-f0-9]{64})/changes\.jsonl", ref)
    if not isinstance(case, str) or not case or not match or any(k in (".", "..") for k in match[1].split("/")):
        raise ValueError
    prefix = ref.removesuffix("changes.jsonl")
    for field, name in (("text_audit_ref", "text-audit.jsonl"), ("core_verdicts_ref", "core.jsonl")):
        if field in card and card[field] != prefix + name:
            raise ValueError
    directory = path.parent / match[2]
    snapshots = verified_sidecars(directory, with_text)
    items = json.loads(snapshots.pop("evidence.json"))["material_acceptance_items"]
    if not isinstance(items, list):
        raise ValueError
    indexed = {}
    for row in items:
        item_id, result, reason = row["id"], row["result"], row["reason"]
        if not ITEM_ID.fullmatch(item_id) or result not in RESULTS or reason not in known_reasons():
            raise ValueError
        # A reviewed text block may have several independent fields as well as an unselected remainder.
        # Keep the selector private even when it supplies the identity of otherwise identical coordinates.
        selector = row.get("selector")
        if selector is not None and (not isinstance(selector, dict) or set(selector) != {"prefix", "suffix"}
                                     or any(not isinstance(s, str) for s in selector.values())):
            raise ValueError
        key = (item_id, json.dumps(selector, ensure_ascii=False, sort_keys=True))
        if key in indexed:
            raise ValueError
        indexed[key] = {"result": result, "reason": reason, **{
            field: safe_location(row.get(field)) for field in ("old_locator", "reference_locator", "locator")}}
    return case, snapshots, indexed


SIDES = (("old", "old_locator"), ("reference", "reference_locator"), ("new", "locator"))


def block_address(location):
    if not location or "part" not in location or not any(k in location for k in ("paragraph", "cell")):
        return None
    return tuple(sorted((k, v) for k, v in location.items() if k not in ("start", "end")))


def attach_private_text(snapshots, targets):
    """Use direct item evidence and unique same-side positions in the corresponding text audit."""
    wanted = {item_id for item_id, _ in targets}
    addresses = {(side, address) for _, row in targets for side, field in SIDES
                 if (address := block_address(row[field])) is not None}
    direct = defaultdict(list)
    blocks = {}
    for filename in ("changes.jsonl", "text-audit.jsonl"):
        with io.BytesIO(snapshots[filename]) as stream:
            for line in stream:
                row = json.loads(line)
                if row["id"] in wanted:
                    entry = row.get("detail", row)
                    fields = {k: entry[k] for k, _ in SIDES if k in entry}
                    if fields:
                        direct[row["id"]].append(fields)
                if filename == "text-audit.jsonl":
                    for side, field in SIDES:
                        location = row.get("new_locator" if side == "new" else field)
                        key = (side, block_address(safe_location(location)))
                        value = row.get(side)
                        if key in addresses and isinstance(value, str):
                            # Conflicting blocks at one address cannot supply a unique text witness.
                            blocks[key] = value if key not in blocks or blocks[key] == value else None
    for item_id, row in targets:
        row["text"] = list(direct.get(item_id, ()))
        located = {}
        for side, field in SIDES:
            location = row[field]
            value = blocks.get((side, block_address(location)))
            if value is None:
                continue
            start, end = location.get("start", 0), location.get("end", len(value))
            if 0 <= start <= end <= len(value):
                located[side] = value[start:end]
        if located and located not in row["text"]:
            row["text"].append(located)


def compare(before_path, after_path, with_text=False):
    old_case, old_snapshots, old_items = read_card(before_path, with_text)
    new_case, new_snapshots, new_items = read_card(after_path, with_text)
    if old_case != new_case:
        raise ValueError
    matrix = Counter()
    changes = []
    matches = 0
    for key in sorted(old_items.keys() | new_items.keys()):
        old, new = old_items.get(key), new_items.get(key)
        matches += old is not None and new is not None
        before = (old["result"], old["reason"]) if old else ("absent", None)
        after = (new["result"], new["reason"]) if new else ("absent", None)
        matrix[before, after] += 1
        if before != after:
            changes.append({"id": key[0], "before": old, "after": new})
    if with_text:
        for side, snapshots in (("before", old_snapshots), ("after", new_snapshots)):
            targets = [(r["id"], r[side]) for r in changes if r[side] is not None]
            attach_private_text(snapshots, targets)
    transitions = [{"before": {"result": old[0], "reason": old[1]}, "after": {"result": new[0], "reason": new[1]},
                    "count": n} for (old, new), n in sorted(matrix.items())]
    return {"compared": sum(matrix.values()), "matched": matches, "changed": len(changes),
            "matrix": transitions, "changes": changes}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("before", type=Path)
    parser.add_argument("after", type=Path)
    parser.add_argument("--out", type=Path, help="write JSON to a new local file")
    parser.add_argument("--with-text", action="store_true", help="include private item text in --out")
    args = parser.parse_args()
    if args.with_text and args.out is None:
        parser.error("--with-text requires --out")
    try:
        if args.out is not None and (str(args.out.resolve()).startswith(("\\\\", "//"))
                                     or not args.out.parent.is_dir()):
            raise ValueError
        result = compare(args.before, args.after, args.with_text)
        output = json.dumps(result, ensure_ascii=True, sort_keys=True, indent=2) + "\n"
        if args.out is None:
            sys.stdout.write(output)
        else:
            # Exclusive creation also protects existing scorecards and their sidecars.
            descriptor = os.open(args.out, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
            with os.fdopen(descriptor, "w", encoding="utf-8") as stream:
                stream.write(output)
    except (OSError, ValueError, KeyError, TypeError, AttributeError, SyntaxError):
        print("COMPARE_SCORECARDS_INVALID_INPUT_OR_OUTPUT", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
