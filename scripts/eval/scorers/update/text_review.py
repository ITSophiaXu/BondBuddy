"""Versioned raw-text evidence and source-backed disclosure decisions for one case."""

from collections import defaultdict
from difflib import SequenceMatcher
import hashlib
import json
from pathlib import Path
import re

from . import align, changes, disclosure, periods


STATUSES = ("audit_only", "pending_review", "verified", "incorrect")


def mechanical_rows(records, tenure_slots):
    return [row for row in records if row["kind"] != "sentence" and not row.get("tenure_period") and
            (row["dimension"] != "number" or not tenure_slots or
             align.slot_key(row["dimension"], row["kind"], row["anchor"]) not in tenure_slots)]


def legacy_display_gaps(frozen_items, visible_reference):
    """A value frozen from hidden text or unparsed math cannot certify a visible field."""
    by_slot = defaultdict(list)
    for row in visible_reference["observations"]:
        by_slot[align.slot_key(row["dimension"], row["kind"], row["anchor"])].append(row)
    gaps = {}
    for item in frozen_items:
        if item["dimension"] != "number" and item["kind"] not in {"number_display", "formula_note"}:
            continue
        slot = align.slot_key(item["dimension"], item["kind"], item["anchor"])
        sides = [k for k in ("old", "new") if k in item]
        # A new column's number format is intentionally taken from its historical
        # neighbor, so compare the neighbor evidence to the frozen requirement.
        def matches(row):
            return all(item[k] == (row.get("reference") if k == "new" and item["kind"] == "number_display"
                                   and item["expect"] == "insert" else row.get(k)) for k in sides)
        if not any(matches(row) for row in by_slot.get(slot, ())):
            gaps[item["id"]] = {"id": item["id"], "anchor": item["anchor"], "kind": item["kind"],
                                "reason": "legacy_value_unverified_in_displayed_reference"}
    return gaps


def replay_legacy_periods(expected, reference, decisions):
    """Rebuild only period requirements in blocks that printed a tenure date."""
    from scripts.eval.expect.build_expected import project_observations

    def group(row):
        anchor = {k: v for k, v in row["anchor"].items() if k != "ordinal"}
        return align.slot_key("number", "period_expr", anchor)

    dates = [r for r in reference["observations"] if r["kind"] == "period_expr"]
    affected = {group(r) for r in dates if r.get("tenure_period")}
    if not affected:
        return expected, []
    financial = [r for r in dates if not r.get("tenure_period") and group(r) in affected]
    corrected, _ = project_observations(financial, cutoff=expected["target"]["stock"], has_gold=True,
                                         source_index=None, format_equal=None)
    old_by_group, new_by_group = defaultdict(list), defaultdict(list)
    items = []
    for row in expected["items"]:
        if row["kind"] == "period_expr" and group(row) in affected:
            old_by_group[group(row)].append(row)
        else:
            items.append(row)
    for row in corrected:
        new_by_group[group(row)].append(row)

    active = changes.active_decisions(decisions, expected["case_id"]).values()
    reserved = {r["id"] for r in expected["items"]}
    replay = []
    for key in sorted(affected):
        original, revised = old_by_group[key], new_by_group[key]
        frozen = {align.slot_key("number", "period_expr", r["anchor"]): r for r in original}
        kept = set()
        for row in revised:
            old = frozen.get(align.slot_key("number", "period_expr", row["anchor"]))
            if old and all(old.get(f) == row.get(f) for f in ("expect", "old", "new")):
                row["id"] = old["id"]
                kept.add(old["id"])
            elif row["id"] in reserved:
                # The ordinal can now identify a different fact. Its predecessor's
                # errata and output-specific exceptions must keep their original ID.
                base_id = "-".join(row["id"].split("-")[:2])
                suffix = 2
                while f"{base_id}-{suffix}" in reserved:
                    suffix += 1
                row["id"] = f"{base_id}-{suffix}"
            reserved.add(row["id"])
        items.extend(revised)
        retired = {r["id"] for r in original} - kept
        if retired or len(kept) != len(revised):
            replay.append({"anchor": {k: v for k, v in (original or revised)[0]["anchor"].items() if k != "ordinal"},
                           "frozen_ids": [r["id"] for r in original], "replayed_ids": [r["id"] for r in revised],
                           "pending_decisions": [{f: d[f] for f in ("item_id", "line", "decision")}
                                                 for d in active if d.get("item_id") in retired]})
    return ({**expected, "items": items} if replay else expected), replay


def block_id(anchor):
    value = json.dumps(anchor, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)
    return "B-" + hashlib.sha256(value.encode("utf-8")).hexdigest()


def context_hash(context):
    return hashlib.sha256(context.encode("utf-8")).hexdigest()


def edits(old, new):
    """Code-point offsets refer to the displayed strings; None remains distinct from an empty block."""
    before, after = old or "", new or ""
    if before == after:
        return []
    matcher = SequenceMatcher(None, before, after, autojunk=False)
    return [{"old_start": i, "new_start": j, "old": before[i:end], "new": after[j:stop]}
            for op, i, end, j, stop in matcher.get_opcodes() if op != "equal"]


def _reasons(old, new, contexts, entities):
    if old == new:
        return set()
    return {reason for context in dict.fromkeys(contexts)
            for reason in disclosure.review_reasons(old, new, context, entities)}


def freeze_text_changes(blocks, entities=()):
    records = []
    seen = set()
    for block in blocks:
        identifier = block_id(block["anchor"])
        if identifier in seen:
            raise ValueError("EXPECT_TEXT_ANCHOR_DUPLICATE")
        seen.add(identifier)
        if block["old"] == block["new"]:
            continue
        contexts = [block.get(key, block["context"]) for key in ("old_context", "new_context")]
        records.append({**block, "id": identifier,
                        "reasons": sorted(_reasons(block["old"], block["new"], contexts, entities))})
    return records


def reference_locations(blocks):
    """Unchanged blocks usually retain their address. Store the exceptions for replay."""
    return {block_id(b["anchor"]): {"locator": b["new_locator"], "context": b.get("new_context", b["context"])}
            for b in blocks if b["old"] == b["new"] and b["old"] is not None
            and (b["old_locator"] != b["new_locator"] or b.get("old_context") != b.get("new_context"))}


def _insert_slot(block):
    if block["old"] is not None:
        return None
    anchor = dict(block["anchor"])
    if "insertion" in anchor:
        anchor["insertion"] = {"between_old": anchor["insertion"]["between_old"]}
    elif "table_identity" in anchor:
        # Match a changed cell only if its historical table and an axis still locate it.
        if "old" not in anchor["table_identity"]:
            return None
        axes = ("row_identity", "column_identity")
        if all("old" not in anchor[key] for key in axes):
            return None
        for key in axes:
            if "inserted" in anchor[key]:
                anchor[key] = {"added": True}
    else:
        return None
    return block_id(anchor), block.get("new_context", block["context"])


def _match_additions(reference, actual):
    missing, extra = defaultdict(list), defaultdict(list)
    for items, other, groups in ((reference, actual, missing), (actual, reference, extra)):
        for key in items.keys() - other.keys():
            slot = _insert_slot(items[key])
            if slot is not None:
                groups[slot].append(key)
    pending = set()
    extra_positions = {key[0] for key in extra}
    for slot, ids in missing.items():
        candidates = extra.get(slot, ())
        if len(ids) == len(candidates) == 1:
            actual[ids[0]] = actual.pop(candidates[0])
        elif slot[0] in extra_positions:
            pending.update(ids)
    return pending


def _operation(old, new):
    if old == new:
        return "unchanged"
    if old is None:
        return "added"
    if new is None:
        return "deleted"
    return "changed"


def _source_available(digest, sources, directories, output_sha256):
    if (not re.fullmatch(r"[a-f0-9]{64}", digest)
            or digest in {sources["historical_sha256"], sources.get("gold_sha256"), output_sha256}):
        return False
    roots = [directories.get("disclosure")]
    if digest in sources.get("financial_sha256", ()):
        roots.append(directories.get("materials"))
    for directory in filter(None, roots):
        root = Path(directory).resolve()
        source = (root / digest).resolve()
        if source.parent == root and source.is_file():
            with source.open("rb") as stream:
                if hashlib.file_digest(stream, "sha256").hexdigest() == digest:
                    return True
    return False


def _requirements(expected, ruler_sha, decisions, directories, output_sha):
    active = changes.active_decisions(decisions, expected["case_id"])
    grouped, fields = defaultdict(list), set()
    checked = {}
    for entry in active.values():
        if entry["decision"] != "fact_requirement":
            continue
        fact = entry["fact"]
        if fact["ruler_sha256"] != ruler_sha:
            continue
        selector = fact.get("selector", {})
        field = (fact["block_id"], selector.get("prefix"), selector.get("suffix"))
        if field in fields:
            raise ValueError("SCORE_DISCLOSURE_DUPLICATE_REQUIREMENT")
        fields.add(field)
        if any(disclosure.surface_equivalent(yes, no) for yes in fact["accepted_forms"] for no in fact["rejected_forms"]):
            raise ValueError("SCORE_DISCLOSURE_FORMS_CONFLICT")
        source = fact["source_sha256"]
        if source not in checked:
            checked[source] = _source_available(source, expected["sources"], directories, output_sha)
        valid = checked[source] and fact["report_date"] == expected["target"]["stock"]
        grouped[fact["block_id"]].append((entry, valid))
    return grouped


_SIDES = ("old", "reference", "new")
_COMPOUND = re.compile(r"[，,;；。？！!?、\n]|(?:且|并|兼)(?:担任|任职|出任)|(?:以及|分别|共同担任)|"
                       r"(?:担任|聘任|任命|出任|为|系).+?(?:担任|聘任|任命|出任|为|系)")


def _field_span(value, selector):
    if value is None:
        return (0, 0)
    start, stop = 0, len(value)
    if selector:
        prefix, suffix = selector["prefix"], selector["suffix"]
        if not (prefix or suffix):
            return None
        if prefix:
            if value.count(prefix) != 1:
                return None
            start = value.index(prefix) + len(prefix)
        if suffix:
            if value.count(suffix, start) != 1:
                return None
            stop = value.index(suffix, start)
    field = value[start:stop].strip().rstrip("。.")
    if not field or _COMPOUND.search(field):
        return None
    return start, stop


def _decide(entry, valid, row, spans, values):
    fact = entry["fact"]
    if not valid:
        return "pending_review", "source_or_period_unverified"
    if row.get("ambiguous_insertion"):
        return "pending_review", "insertion_position_ambiguous"
    if any(span is None for span in spans.values()):
        return "pending_review", "field_requires_unique_selector"
    if row["context_sha256"] != fact["context_sha256"]:
        return "pending_review", "role_context_changed"
    value = values["new"]
    # A paragraph can carry the job title or rating subject in the sentence itself.
    # Bind the predicate surrounding this field even when the Word column did not move.
    if row["new"] is not None and row["reference"] is not None and row["new"] != row["reference"]:
        def statement(side):
            text = row[side]
            start, end = spans[side]
            before = re.split(r"[，,。；;！？!?\n]", text[:start])[-1]
            after = re.split(r"[，,。；;！？!?\n]", text[end:], maxsplit=1)[0]
            return before + "该项" + after
        ownership = disclosure.review_reasons(statement("reference"), statement("new"))
        if {"role", "role_period", "organization_name", "credit_rating"}.intersection(ownership):
            return "pending_review", "role_context_changed"
    if fact.get("assessment") == "equivalent":
        if all(any(disclosure.surface_equivalent(v, form) for form in fact["accepted_forms"])
               for v in values.values()):
            return "audit_only", "verified_equivalence"
        return "pending_review", "unreviewed_form"
    if any(disclosure.surface_equivalent(value, allowed) for allowed in fact["accepted_forms"]):
        return "verified", "accepted_form"
    if any(disclosure.surface_equivalent(value, denied) for denied in fact["rejected_forms"]):
        return "incorrect", "rejected_form"
    return "pending_review", "unreviewed_form"


def _scored_fact(entry, row, values, status):
    fact = entry["fact"]
    if any(disclosure.surface_equivalent(values["old"], form) for form in fact["accepted_forms"]):
        expect = "retain"
    elif fact["accepted_forms"] == [None]:
        expect = "delete"
    elif values["old"] is None:
        expect = "insert"
    else:
        expect = "change"
    correct = status == "verified"
    if expect == "retain":
        state = "retained" if correct else "extra_change"
    elif correct:
        state = "changed_ok"
    else:
        state = "missed" if values["old"] == values["new"] or values["new"] is None else "changed_wrong"
    return {"id": entry["item_id"], "dimension": "text", "kind": "disclosure_fact", "expect": expect,
            "strength": "strict", "anchor": row["anchor"], "source": "found", "history": False,
            "actual": _operation(values["old"], values["new"]), "state": state, "raw_state": state, "good": correct,
            "stale": False, "soft_value_mismatch": False, "ignored": False, "erratum": None,
            "detail": {"old": values["old"], "new": values["new"], "accepted_forms": fact["accepted_forms"],
                       "review_line": entry["line"], "block_id": row["id"], "source_sha256": fact["source_sha256"],
                       "source_locator": fact["source_locator"], "role": fact["role"], "report_date": fact["report_date"]},
            "locator": row["new_locator"], "old_locator": row["old_locator"],
            "output_form_sha256": changes.output_form_sha256(values["new"])}


def _signals(values, contexts, entities):
    old, target, new = (values[key] for key in _SIDES)
    a, b, c = contexts
    reasons = _reasons(old, target, (a, b), entities)
    if new not in (old, target):
        reasons.update(_reasons(old, new, (a, c), entities))
        if target != old:
            reasons.update(_reasons(target, new, (b, c), entities))
    return reasons


def _role_context_changes(value, contexts, entities):
    if not value or len(set(contexts)) == 1:
        return []
    def fields(context):
        return "\n".join(line for line in context.splitlines()
                         if line.startswith(("列标题：", "行标题：", "岗位：", "前置标签：", "后置标签：")))

    labels = [fields(c) for c in contexts]
    if len(set(labels)) == 1 or not any(labels):
        return []
    kinds = _reasons(None, value, labels, entities)
    if not {"person_name", "organization_name", "credit_rating"}.intersection(kinds):
        return []
    differences = []
    for role, before, after in (("reference", labels[0], labels[1]), ("output", labels[0], labels[2])):
        if not before or not after or before == after:
            continue
        reasons = _reasons(before, after, ("",), entities).intersection(
            {"role", "role_period", "organization_name", "credit_rating"})
        if [p["period"] for p in periods.scan_periods(before)] != [p["period"] for p in periods.scan_periods(after)]:
            reasons.add("role_period")
        if reasons:
            differences.append({"side": role, "before": before, "after": after, "reasons": sorted(reasons)})
    return differences


def _assess(row, requirements, contexts, entities, scored):
    statuses, resolved = [], set()
    masked = {s: [] for s in _SIDES}
    for entry, valid in requirements:
        fact = entry["fact"]
        spans = {s: _field_span(row[s], fact.get("selector")) for s in _SIDES}
        values = {s: row[s][span[0]:span[1]] if row[s] is not None and span is not None else None
                  for s, span in spans.items()}
        result, reason = _decide(entry, valid, row, spans, values)
        statuses.append(result)
        row["decisions"].append({"id": entry["item_id"], "line": entry["line"], "status": result, "reason": reason,
                                 "role": fact["role"], "source_locator": fact["source_locator"],
                                 "source_sha256": fact["source_sha256"], "field_spans": spans})
        if result == "pending_review":
            continue
        for side, (start, end) in spans.items():
            if any(start < b and a < end for a, b, _ in masked[side]):
                raise ValueError("SCORE_DISCLOSURE_REQUIREMENTS_OVERLAP")
            masked[side].append((start, end, values["old"] or values["reference"] or values["new"] or "□"))
        resolved.update(fact["reviewed_reasons"])
        if result in ("verified", "incorrect"):
            scored.append(_scored_fact(entry, row, values, result))
    unresolved = set(row["reasons"])
    if resolved:
        remaining = {}
        for side in _SIDES:
            value = row[side] or ""
            for start, end, baseline in sorted(masked[side], reverse=True):
                # Preserve list grammar: an artificial symbol can prevent detection
                # of a second person who remains unreviewed in the same appointment.
                value = value[:start] + baseline + value[end:]
            remaining[side] = value
        unresolved -= resolved - _signals(remaining, contexts, entities)
    row["unresolved_reasons"] = sorted(unresolved)
    if unresolved:
        statuses.append("pending_review")
    row["status"] = next((s for s in ("incorrect", "pending_review", "verified") if s in statuses), "audit_only")


def evaluate(expected, reference_changes, actual_blocks, *, decisions, ruler_sha256, entities=(),
             source_directories=None, output_sha256=None):
    """Reference spelling alone never establishes the truth of a changed disclosure."""
    reference = {row["id"]: row for row in reference_changes}
    actual = {block_id(row["anchor"]): row for row in actual_blocks}
    if len(actual) != len(actual_blocks) or len(reference) != len(reference_changes):
        raise ValueError("SCORE_TEXT_ANCHOR_DUPLICATE")
    ambiguous = _match_additions(reference, actual)
    rules = _requirements(expected, ruler_sha256, decisions, source_directories or {}, output_sha256)
    audit, scored = [], []
    for identifier in dict.fromkeys([*reference, *actual, *rules]):
        gold = reference.get(identifier)
        block = actual.get(identifier)
        record = gold or block
        if record is None:
            # An extra output block from a prior attempt has disappeared. Only an explicit
            # decision for this absent form can score it; its former role cannot be inferred.
            record = {"anchor": {}, "old": None, "context": ""}
        old = record["old"]
        if gold and block and old != block["old"]:
            raise ValueError("SCORE_TEXT_ANCHOR_MISMATCH")
        target = gold["new"] if gold else old
        new = block["new"] if block else None
        requirements = rules.get(identifier, ())
        old_ctx = record.get("old_context", record["context"])
        moved = expected.get("text_locations", {}).get(identifier, {})
        ref_ctx = gold.get("new_context", gold["context"]) if gold else moved.get("context", old_ctx)
        new_ctx = block.get("new_context", block["context"]) if block and new is not None else (
            ref_ctx if gold and old is None else old_ctx)
        contexts = (old_ctx, ref_ctx, new_ctx)
        binding = _role_context_changes(old, contexts, entities) if old and (old == target or old == new) else []
        if old == target == new and not requirements and not binding:
            continue
        has_gold = bool(expected["sources"].get("gold_sha256"))
        ref_loc = gold.get("new_locator") if gold else moved.get("locator", record.get("old_locator"))
        row = {"id": identifier, "anchor": record["anchor"], "old": old, "reference": target, "new": new,
               "context": new_ctx, "old_context": old_ctx, "reference_context": ref_ctx, "new_context": new_ctx,
               "context_sha256": context_hash(new_ctx),
               "reference_context_sha256": context_hash(ref_ctx),
               "old_locator": record.get("old_locator"), "reference_locator": ref_loc if has_gold else None,
               "new_locator": block.get("new_locator") if block else None, "actual": _operation(old, new),
               "edits": edits(old, new), "reference_edits": edits(old, target),
               "decisions": []}
        if identifier in ambiguous:
            row["ambiguous_insertion"] = True
        if block and block["anchor"] != row["anchor"]:
            row["new_anchor"] = block["anchor"]
        reasons = _signals(row, contexts, entities)
        if binding:
            row["role_context_changes"] = binding
            reasons.update(r for change in binding for r in change["reasons"])
        row["reasons"] = sorted(reasons)
        _assess(row, requirements, contexts, entities, scored)
        if not has_gold:
            row["reference"] = None
        audit.append(row)
    summary = dict.fromkeys(STATUSES, 0)
    for row in audit:
        summary[row["status"]] += 1
    return audit, scored, summary
