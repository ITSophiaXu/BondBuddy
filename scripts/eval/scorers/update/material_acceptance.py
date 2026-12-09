"""Business acceptance against the target, with independently reviewed source gaps."""
from collections import defaultdict
import json
import re

from . import align, changes, disclosure, numbers, periods, text_review


PASS, FAIL, PENDING = "pass", "fail", "pending_human"
SIDES = ("old", "reference", "new")
INLINE_KINDS = {"narrative_number", "period_expr"}


def _key(locator):
    if not locator:
        return None
    address = {key: value for key, value in locator.items() if key not in ("start", "end")}
    return json.dumps(address, sort_keys=True) if address else None


def _entry(item_id, policy, result, reason, row, *, required=False, selector=None, **extra):
    actual = row.get("actual")
    extra_change = policy == "extra" or (
        policy == "baseline" and not required and result != PASS and actual in ("added", "deleted", "changed")
        and bool(row.get("old_locator") or row.get("new_locator") or row.get("locator")))
    return {"id": item_id, "policy": policy, "result": result, "reason": reason, "required_change": required,
            "old_locator": row.get("old_locator"), "locator": row.get("new_locator", row.get("locator")),
            "reference_locator": row.get("reference_locator"), "actual": actual, "extra_change": extra_change,
            **({"selector": selector} if selector else {}), **extra}


def _extra_positions(items):
    # Count distinct located fields. A block-level witness of the same changes is corroboration.
    historical = {_key(i["locator"]): _key(i["old_locator"]) for i in items if i["locator"] and i["old_locator"]}
    fields = defaultdict(set)
    for item in items:
        if not item["extra_change"]:
            continue
        old, new = item["old_locator"], item["locator"]
        group = _key(old) or historical.get(_key(new)) or _key(new) or item["id"]
        spans = fields[group]
        loc = old or new or {}
        if "start" in loc and "end" in loc:
            spans.add((loc["start"], loc["end"]))
    return sum(max(1, len(spans)) for spans in fields.values())


def _summary(items, runnable):
    def count(rows):
        rows = [r for r in rows if r.get("counted", True)]
        return {"correct": sum(entry["result"] == PASS for entry in rows), "total": len(rows)}

    pending_rows = [entry for entry in items if entry["result"] == PENDING]
    direct = [entry["id"] for entry in pending_rows if "review_inherited_from" not in entry]
    inherited = {entry["review_inherited_from"] for entry in pending_rows if "review_inherited_from" in entry}
    pending = len(direct) + len(inherited.difference(direct))
    if not runnable or not items:
        verdict = "not_run"
    elif any(entry["result"] == FAIL for entry in items):
        verdict = FAIL
    elif pending:
        verdict = PENDING
    else:
        verdict = PASS
    return {"verdict": verdict, "baseline": count([i for i in items if i["policy"] == "baseline"]),
            "missing": count([i for i in items if i["policy"] == "missing"]),
            "required_changes": count([i for i in items if i["required_change"]]),
            "extra_count": _extra_positions(items), "pending_count": pending}


def _text_rows(audit, actual_blocks, references):
    # The reader omits wholly unchanged blocks from the audit. Keep their physical witnesses too.
    indexed = {r["id"]: r for r in audit}
    aliases = {text_review.block_id(r["new_anchor"]) for r in audit if r.get("new_anchor")}
    for block in actual_blocks:
        item_id = text_review.block_id(block["anchor"])
        if item_id in indexed or item_id in aliases:
            continue
        ref = references.get(item_id)
        indexed[item_id] = {**block, "id": item_id, "reference": ref["new"] if ref else block["old"],
                            "reference_locator": ref["new_locator"] if ref else block["old_locator"],
                            "actual": text_review._operation(block["old"], block["new"])}
    for item_id, ref in references.items():
        if item_id not in indexed:
            indexed[item_id] = {**ref, "id": item_id, "reference": ref["new"], "new": None,
                                "reference_locator": ref["new_locator"], "new_locator": None, "unobserved": True}
    return indexed


def _field_span(value, selector):
    """Offsets in a displayed block. Empty fields between retained delimiters are meaningful."""
    if value is None:
        return None
    if not selector:
        return (0, len(value))
    prefix, suffix = selector["prefix"], selector["suffix"]
    if not (prefix or suffix) or (prefix and value.count(prefix) != 1):
        return None
    start = value.index(prefix) + len(prefix) if prefix else 0
    if suffix and value.count(suffix, start) != 1:
        return None
    return (start, value.index(suffix, start) if suffix else len(value))


def _qualifiers(text, span):
    """Dates that govern this field, excluding dates in adjacent independent disclosures."""
    if not text or not span:
        return {}
    start, end = span
    result = {}
    before = periods.scan_periods(text[:start])
    if before:
        period = before[-1]
        tail = text[period["end"]:start]
        prefix = re.split("[，,。；;！？]", text[:period["start"]])[-1].strip()
        # A leading '截至...，' can qualify the following named fact. A preceding
        # financial assertion followed by a comma belongs to its own clause.
        between = re.fullmatch(r"[末底]?[）)]?\s*(?:[，,]\s*)?[^，,。；;！？（）()0-9]{0,20}", tail)
        if between and (not re.search("[，,]", tail) or
                re.fullmatch(r"[（(]?\s*(?:截至|截止至?|于|报告日为?|期末为?|时点为?)?\s*", prefix)):
            result["before"] = (period["start"], period["end"])
    after = re.match(r"\s*[（(]\s*([^（）()，,；;。]{1,60})\s*[）)]", text[end:])
    if not after:
        # A labelled tenure clause is attached to the preceding officeholder. An ordinary
        # '，截至...营业收入...' begins the next disclosure and must retain its own target date.
        after = re.match(r"\s*[，,]\s*((?:任期|聘期|任职期(?:间|限)?|有效期(?:限)?|履职期(?:间|限)?)"
                         r"(?:截至|截止至?|自|从|至|到|为)[^，,。；;！？]{1,52})", text[end:])
    if after:
        dates = periods.scan_periods(after[1])
        if 1 <= len(dates) <= 2:
            annotation = after[1]
            for p in reversed(dates):
                annotation = annotation[:p["start"]] + annotation[p["end"]:]
            if re.fullmatch(r"(?:任职(?:期间|期限)?|任期|有效期(?:限)?|聘期|履职期(?:间|限)?|截至|截止至?|"
                            r"报告日|时点|自|从|于|至|到|为|起|止|末|底|[-—~～\s])*", annotation):
                for i, p in enumerate(dates):
                    offset = end + after.start(1)
                    result[f"after-{i}"] = (offset + p["start"], offset + p["end"])
    return result


def _time_fields(block, spans):
    dates = {s: _qualifiers(block.get(s), spans.get(s)) for s in SIDES}
    return [{s: dates[s][key] for s in SIDES} for key in dates["old"] if all(key in dates[s] for s in SIDES)]


def _scope_changed(block, spans=None):
    if any(change["side"] == "output" for change in block.get("role_context_changes", ())):
        return True
    old_context = block.get("old_context", "")
    new_context = block.get("new_context", "")
    def scope(text):
        return [p.get("period") or p["raw"] for p in periods.scan_periods(text)]
    if old_context != new_context:
        if scope(old_context) != scope(new_context):
            return True
        labels = ("岗位：", "列标题：", "行标题：", "前置标签：", "后置标签：")
        if [s for s in old_context.splitlines() if s.startswith(labels)] != [
                s for s in new_context.splitlines() if s.startswith(labels)]:
            return True
    if spans and all(block.get(s) is not None and spans.get(s) is not None for s in ("old", "new")):
        def nearby(side):
            return {key: scope(block[side][a:b])
                    for key, (a, b) in _qualifiers(block[side], spans[side]).items()}
        return nearby("old") != nearby("new")
    return False


def _absence_supported(block, surviving):
    neighbors = block.get("anchor", {}).get("insertion", {}).get("between_old", ())
    anchored = [_key(loc) for loc in neighbors if loc]
    return bool(anchored) and all(key in surviving for key in anchored)


def _protection(old, actual, *, old_loc, new_loc, absent=False, changed_scope=False):
    if old is None:
        if actual is not None:
            return FAIL, "unsupported_insertion"
        return (PASS, "addition_omitted_at_verified_position") if absent else (PENDING, "absence_unverified")
    if not old_loc:
        return PENDING, "historical_position_unverified"
    if actual is None:
        return FAIL, "historical_content_removed"
    if not new_loc:
        return PENDING, "output_position_unverified"
    if old != actual or changed_scope:
        return FAIL, "historical_content_or_scope_changed"
    return PASS, "unchanged_at_historical_position"


def _regular_item(item, row, affected_tables):
    expect = item.get("expect")
    if row is None:
        return PENDING, "position_unverified"
    actual = row["actual"]
    detail = row["detail"]
    if expect == "delete":
        if actual != "deleted" or detail["new"] is not None:
            return FAIL, "target_deletion_missing"
        return (PASS, "target_deletion") if row["old_locator"] else (PENDING, "deletion_unverified")
    if detail["new"] is None:
        return FAIL, "target_content_missing"
    if not row.get("locator") or (expect != "insert" and not row.get("old_locator")):
        return PENDING, "position_unverified"
    if row.get("ignored") and row["state"] in ("changed_ok", "retained"):
        return PASS, "adjudicated_equivalent"
    if row["kind"] == "disclosure_fact":
        return (PASS, "verified_fact") if row["good"] else (FAIL, "incorrect_fact")
    target = item.get("old") if expect == "retain" else item.get("new")
    if expect == "reword" and target is None:
        return PENDING, "wording_needs_review"
    if item["kind"] in changes.AMOUNTS and "marker" in detail["new"]:
        if target == detail["new"]:
            return PASS, "target_requires_same_printed_marker"
        return FAIL, "target_value_pending"
    if expect in ("change", "insert", "reword") and actual == "unchanged":
        return FAIL, "required_change_missing"
    if item["kind"] in changes.AMOUNTS and isinstance(target, dict) and "value" in target:
        same = numbers.equal_value(target, detail["new"]) and numbers.equal_value(detail["new"], target)
    else:
        same = target is not None and (target == detail["new"] or
                changes._same(item, target, detail["new"], actual, affected_tables))
    if same:
        return PASS, "matches_target"
    return FAIL, "target_mismatch"


def _locator_span(locator, value):
    if not locator or value is None:
        return None
    start, end = locator.get("start", 0), locator.get("end", len(value))
    return (start, end) if 0 <= start <= end <= len(value) else None


def _readout_span(item, locator, value):
    # Inline readouts need token offsets within the enclosing paragraph.
    if item["kind"] in INLINE_KINDS and (not locator or "start" not in locator or "end" not in locator):
        return None
    return _locator_span(locator, value)


def _token_positions(value, item):
    target = item.get("new") or {}
    if item["kind"] in changes.AMOUNTS:
        context = "cell" if item["kind"] == "table_cell" else "narrative"
        for token in numbers.scan_numbers(value, context=context, unit=target.get("unit")):
            if token["status"] == "value" and "value" in target and numbers.equal_value(target, align._num_value(token)):
                yield token["start"], token["end"]
    elif item["kind"] in ("period_column", "period_expr"):
        for token in periods.scan_periods(value):
            if token.get("period") is not None and token["period"] == target.get("period"):
                yield token["start"], token["end"]


def _numeric_spans(block, item, row, reference_by_slot):
    old, target, output = (block.get(s) for s in SIDES)
    if old is None or target is None or output is None:
        return None
    old_span = _readout_span(item, row.get("old_locator"), old)
    new_span = _readout_span(item, row.get("locator"), output)
    if old_span is None or new_span is None:
        return None
    ref_rows = [r for r in reference_by_slot.get(align.slot_key(item["dimension"], item["kind"], item["anchor"]), ())
                if r.get("old_locator") == row.get("old_locator") and
                _key(r.get("new_locator")) == _key(block.get("reference_locator"))]
    if len(ref_rows) == 1:
        target_span = _readout_span(item, ref_rows[0]["new_locator"], target)
    else:
        candidates = list(_token_positions(target, item))
        if len(candidates) != 1:
            return None
        start, end = candidates[0]
        a, b = old_span
        # A coincidental number elsewhere in the paragraph is not a field mapping.
        left = re.search(r"[^\d。；;]{1,6}$", old[:a])
        right = re.match(r"[^\d。；;]{1,6}", old[b:])
        if (a or b != len(old)) and not ((left and target[:start].endswith(left[0])) or
                                          (right and target[end:].startswith(right[0]))):
            return None
        target_span = candidates[0]
    if target_span is None:
        return None
    return dict(old=old_span, reference=target_span, new=new_span)


def _remainder(block, fields):
    remaining = {}
    for side in SIDES:
        value = block[side]
        if value is None:
            remaining[side] = None
            continue
        segments = sorted((spans[side][0], spans[side][1], marker) for spans, marker in fields if spans.get(side))
        previous = None
        for a, b, marker in segments:
            if previous and (a < previous[1] or (a, b) == previous):
                raise ValueError("SCORE_MATERIAL_REVIEW_OVERLAP")
            previous = a, b
        for a, b, marker in reversed(segments):
            value = value[:a] + "\x00" + marker + "\x00" + value[b:]
        remaining[side] = value
    return remaining


def _quantity_comparison(target, output):
    """When all other words agree, use the existing numeric/period readers to decide the facts."""
    def fields(text):
        periods_found = [(p["start"], p["end"], "period", p.get("period")) for p in periods.scan_periods(text)]
        numbers_found = [(p["start"], p["end"], "amount", align._num_value(p))
                         for p in numbers.scan_numbers(text, context="narrative") if p["status"] == "value"]
        tokens = sorted(periods_found + numbers_found)
        parts, values, start = [], [], 0
        for a, b, kind, value in tokens:
            parts.extend((text[start:a], "\x00" + kind + "\x00"))
            start = b
            values.append((kind, value))
        parts.append(text[start:])
        return "".join(parts), values
    target_text, wanted = fields(target)
    output_text, observed = fields(output)
    if not wanted or len(wanted) != len(observed) or not disclosure.surface_equivalent(target_text, output_text):
        return None
    for (kind, a), (_, b) in zip(wanted, observed):
        if a is None or b is None:
            return None
        if kind == "amount":
            if not (numbers.equal_value(a, b) and numbers.equal_value(b, a)):
                return False
        elif a != b:
            return False
    return True


def _text_result(block, value, *, projected=False):
    old, target, output = (value.get(s) for s in SIDES)
    if block.get("ambiguous_insertion") or block.get("unobserved"):
        return PENDING, "position_unverified"
    if any(c["side"] == "output" for c in block.get("role_context_changes", ())):
        if block.get("new_context") != block.get("reference_context"):
            return PENDING, "output_role_context_changed"
    if output is not None and not block.get("new_locator"):
        return PENDING, "output_position_unverified"
    if disclosure.surface_equivalent(target, output):
        return PASS, "matches_target_or_equivalent"
    if target is None or output is None:
        return FAIL, "unexpected_addition_or_omission"
    quantities_agree = _quantity_comparison(target, output)
    if quantities_agree is not None:
        return (PASS, "equivalent_quantities") if quantities_agree else (FAIL, "quantity_or_period_mismatch")
    if disclosure.surface_equivalent(old, output):
        return FAIL, "required_change_missing"
    if block.get("status") == "incorrect" and not projected:
        return FAIL, "rejected_disclosure"
    return PENDING, "wording_needs_review"


def _review_locations(items, rows, blocks, rules, reference_by_slot):
    """Match signed rules on the historical locator, or the target locator for an insertion."""
    if not rules:
        return {}
    places = {}
    for item_id, item in (rows | items).items():
        kind = item.get("kind")
        if item.get("dimension") not in ("number", "format") and kind != "period_column":
            continue
        slot = align.slot_key(item["dimension"], item["kind"], item["anchor"])
        refs = reference_by_slot.get(slot, ())
        row_old = rows.get(item_id, {}).get("old_locator")
        if len(refs) > 1:
            refs = [r for r in refs if (not row_old or r.get("old_locator") == row_old)
                    and ("old" not in item or item["old"] == r.get("old"))
                    and ("new" not in item or item["new"] in (r.get("new"), r.get("reference")))]
        if len(refs) == 1:
            ref = refs[0]
            side, loc = ("old", ref["old_locator"]) if ref.get("old_locator") else ("reference", ref.get("new_locator"))
        else:
            side, loc = "old", row_old if item.get("expect") != "insert" else None
        address = _key(loc)
        if address and kind in ("period_column", "new_column_format"):
            # These native locators identify only a table. Its frozen column anchor
            # distinguishes both the column and the occurrence of a repeated header.
            if not item["anchor"].get("column"):
                continue
            address = (address, align.slot_key("structure", "period_column", item["anchor"]))
        if address:
            span = (loc["start"], loc["end"]) if "start" in loc and "end" in loc else None
            places[item_id] = (side, address, span)

    # A paragraph or cell can have a different address in the target. Retain the side
    # in the key so another field at that address on the opposite side cannot match.
    sources = defaultdict(list)
    for item_id, entries in rules.items():
        block = blocks.get(item_id)
        if block:
            for side, field in (("old", "old_locator"), ("reference", "reference_locator")):
                address = _key(block.get(field))
                if not address:
                    continue
                for rule in entries:
                    selector = rule.get("selector")
                    if not selector:
                        sources[side, address].append((None, rule))
                    else:
                        value = block.get(side)
                        span = _field_span(value, selector)
                        if span is not None:
                            sources[side, address].append((span, rule))
                            for dates in _qualifiers(value, span).values():
                                sources[side, address].append((dates, rule))
        elif item_id in places:
            side, address, span = places[item_id]
            item = items.get(item_id) or rows[item_id]
            if span is not None or item["kind"] not in INLINE_KINDS:
                sources[side, address].append((span, entries[0]))

    inherited = {}
    for block_id, block in blocks.items():
        side, loc = ("old", block["old_locator"]) if block.get("old_locator") else ("reference", block.get("reference_locator"))
        if _key(loc):
            places[block_id] = (side, _key(loc), None)
    for item_id, (side, address, span) in places.items():
        if item_id in rules:
            continue
        matches = []
        for scope, rule in sources.get((side, address), ()):
            if scope is None or (span is not None and scope[0] <= span[0] and span[1] <= scope[1]):
                # Prefer the narrowest applicable field. Equally specific conflicting
                # decisions keep the unregistered peer unresolved.
                rank = (scope[1] - scope[0] if scope is not None else float("inf"),
                        rule["status"] != "unresolved", rule["item_id"])
                matches.append((rank, rule))
        if matches:
            inherited[item_id] = min(matches, key=lambda match: match[0])[1]
    return inherited


def _numeric_coordinates(item, row, reference_by_slot, indexes):
    slot = align.slot_key(item["dimension"], item["kind"], item["anchor"])
    refs = [r for r in reference_by_slot.get(slot, ()) if
            ("old" not in item or r["old"] == item["old"]) and ("new" not in item or r["new"] == item["new"])]
    ref = refs[0] if len(refs) == 1 else {}
    locs = {"old": row.get("old_locator") or ref.get("old_locator"), "reference": ref.get("new_locator"),
            "new": row.get("locator")}
    blocks = {block["id"]: block for s, loc in locs.items() if (block := indexes[s].get(_key(loc)))}
    if len(blocks) != 1:
        return None, {}
    block = next(iter(blocks.values()))
    # Only the historical location (or the frozen target for an insertion) identifies
    # the field. An output-only coordinate can coincide with an unrelated moved block.
    source = "old" if locs["old"] else "reference"
    if indexes[source].get(_key(locs[source])) is not block:
        return None, {}
    spans = {s: span for s, loc in locs.items()
             if loc and _key(loc) == _key(block.get("reference_locator" if s == "reference" else s+"_locator"))
             and (span := _readout_span(item, loc, block[s])) is not None}
    return block, spans


def _single_amount_phrase(text, span):
    a, b = span
    before = text[:a].strip(" \t\r\n，。；;：:")
    after = text[b:].strip(" \t\r\n，。；;：:")
    if after:
        return False
    if not before:
        return True
    # Only a plain label is incidental to an absent amount. Other disclosures in
    # the same sentence, such as a default preceding a deposit amount, still have a target.
    return bool(re.fullmatch(r"(?:本期|当期|本次|该笔|该项|期末|期初|新增|累计|合计|剩余|账面|"
                             r"短期|长期|银行|授信|借款|贷款|融资|存款|债券|担保|质押|抵押|"
                             r"受限|营业|主营业务|募集资金|净)*"
                             r"(?:金额|保证金|额度|余额|规模|费用|收入|利润|利率|比例|占比)"
                             r"(?:为|为约|约为|约)?[：:]?", before))


def _new_amount_evidence(block, target_span, surviving, all_text_retained):
    """Bind the source/actual gap to this exact frozen insertion, even when other paragraphs changed."""
    if block.get("ambiguous_insertion") or not target_span:
        return None
    old, target, output = (block[s] for s in SIDES)
    if target is None:
        return None
    if old is None:
        if not _single_amount_phrase(target, target_span):
            return None
        if output is None and not (_absence_supported(block, surviving) or all_text_retained):
            return None
        return {"absent": output is None, "entire": True, "spans": None}
    if not (block.get("old_locator") and block.get("new_locator")) or output is None:
        return None
    for edit in text_review.edits(old, target):
        a, b = edit["new_start"], edit["new_start"] + len(edit["new"])
        if edit["old"] or not (a <= target_span[0] and target_span[1] <= b):
            continue
        if not _single_amount_phrase(edit["new"], (target_span[0]-a, target_span[1]-a)):
            continue
        k = edit["old_start"]
        if old == output:
            output_span = k, k
        else:
            selector = {"prefix": old[max(0, k-12):k], "suffix": old[k:k+12]}
            if not any(selector.values()):
                return None
            output_span = _field_span(output, selector)
        if output_span is not None:
            return {"absent": output_span[0] == output_span[1], "entire": False,
                    "spans": {"old": (k, k), "reference": (a, b), "new": output_span}}
    return None


def _quantity_label(text, span):
    a, b = span
    before = re.split("[，。；;！？]", text[:a])[-1]
    after = re.split("[，。；;！？]", text[b:])[0]
    def without_dates(part):
        for token in reversed(periods.scan_periods(part)):
            part = part[:token["start"]] + "\x00date\x00" + part[token["end"]:]
        return part.strip()
    return without_dates(before), without_dates(after)


def _rolled_amount_spans(block, target_span, item, deleted_amounts):
    """Rejoin a period-key deletion/insertion only at one independently identifiable printed field."""
    if not target_span or any(block.get(s) is None for s in SIDES):
        return None
    label = _quantity_label(block["reference"], target_span)
    if not any(re.search(r"[\u3400-\u9fffA-Za-z]", part.replace("\x00date\x00", "")) for part in label):
        return None
    old_spans = []
    for candidate in deleted_amounts.get(_key(block["old_locator"]), ()):
        if candidate["kind"] != item["kind"]:
            continue
        metric = candidate["anchor"].get("metric_label")
        if metric and item["anchor"].get("metric_label") not in (None, metric):
            continue
        span = _locator_span(candidate["old_locator"], block["old"])
        if span and _quantity_label(block["old"], span) == label:
            old_spans.append(span)
    def matching_spans(side):
        context = "cell" if item["kind"] == "table_cell" else "narrative"
        spans = [(p["start"], p["end"]) for p in numbers.scan_numbers(block[side], context=context)
                 if p["status"] in ("value", "marker")]
        return [s for s in spans if _quantity_label(block[side], s) == label]
    target_spans, actual_spans = matching_spans("reference"), matching_spans("new")
    if len(old_spans) == 1 and target_spans == [target_span] and len(actual_spans) == 1:
        return {"old": old_spans[0], "reference": target_span, "new": actual_spans[0]}
    return None


def _projected_numeric_results(evidence, candidates, reviewed_fields, remainder_results):
    for entry, block, spans in candidates:
        for covered, decision in reviewed_fields.get(block["id"], ()):
            # A native period change can be split into a deletion and insertion. Only
            # the observable sides of this exact native position participate in the join.
            if not spans or (covered is not None and not all(
                    covered.get(s) and covered[s][0] <= span[0] and span[1] <= covered[s][1]
                    for s, span in spans.items() if span is not None)):
                continue
            entry.update(policy=decision["policy"], result=decision["result"], reason="same_reviewed_text_field",
                         review_reason=decision["review_reason"], counted=False, extra_change=False,
                         required_change=False, block_id=block["id"],
                         review_inherited_from=decision.get("review_inherited_from", decision["id"]))
            break
        else:
            remainder = remainder_results.get(block["id"])
            if (not remainder or remainder["result"] != PASS or not spans or
                block.get("new_context", "") != block.get("reference_context", block.get("context", ""))):
                continue
            # An exempt reporting date can change the reader's period-based numeric
            # identity. A passing residual proves every other printed fact at this same
            # block. Never transfer this evidence to a different occurrence.
            if entry["result"] != PASS:
                entry.update(result=PASS, reason="matches_target_in_verified_text_remainder",
                             extra_change=False, block_id=block["id"])
                if entry["policy"] == "extra":
                    entry.update(policy="baseline", counted=False)


def _reviewed_as_equivalent(block, decision, raw_rows):
    if decision.get("reason") == "verified_equivalence" and decision["status"] == "audit_only":
        return True
    spans = decision.get("field_spans")
    if decision["status"] != "verified" or not spans:
        return False
    accepted = raw_rows.get(decision["id"], {}).get("detail", {}).get("accepted_forms", ())
    # A verified assertion that contradicts the supplied target is not clearance to rewrite the target.
    for side in ("new", "reference"):
        value = block.get(side)
        if value is not None and spans.get(side) is None:
            return False
        field = value[slice(*spans[side])] if value is not None else None
        if not any(disclosure.surface_equivalent(field, form) for form in accepted):
            return False
    return True


def _raw_key(record):
    return (align.slot_key(record["dimension"], record["kind"], record["anchor"]),
            json.dumps(record.get("old_locator"), sort_keys=True))


def _native_remainder(actual, references, represented, blocks):
    """Reconcile both directions for native positions outside the frozen per-kind scoring rules."""
    old_blocks = {_key(b["old_locator"]) for b in blocks.values() if b.get("old_locator")}
    new_blocks = {_key(b["new_locator"]) for b in blocks.values() if b.get("new_locator")}
    def covered(r):
        if r["kind"] == "sentence" or _raw_key(r)[0] in represented:
            return True
        # A text block is checked against its full target, including independently adjudicated fields.
        return r["dimension"] in ("text", "number") and (
            _key(r.get("old_locator")) in old_blocks or _key(r.get("new_locator")) in new_blocks)

    observed = defaultdict(list)
    for index, row in enumerate(actual):
        if not covered(row):
            observed[_raw_key(row)].append((index, row))
    expected = defaultdict(list)
    for index, row in enumerate(references):
        if not covered(row):
            expected[_raw_key(row)].append((index, row))

    evidence = []
    for key in dict.fromkeys([*expected, *observed]):
        wanted = expected.get(key, [])
        found = observed.get(key, [])
        if not any(r["actual"] != "unchanged" for _, r in wanted + found):
            continue
        # Repeated positions are not interchangeable. An ambiguous join requires a reviewer.
        if len(wanted) > 1 or len(found) > 1:
            for idx, row in wanted or found:
                evidence.append(_entry(f"native-ambiguous-{idx}", "unresolved", PENDING,
                                       "native_position_ambiguous", row))
            continue
        if not wanted:
            index, output = found[0]
            verified_extra = bool(references) and output["actual"] == "added"
            evidence.append(_entry(f"unmatched-{index}", "extra", FAIL if verified_extra else PENDING,
                                   "unexpected_native_addition" if verified_extra else "unclassified_reader_change",
                                   output))
            continue
        index, ref = wanted[0]
        if not found:
            evidence.append(_entry(f"native-target-{index}", "baseline", PENDING, "native_position_unverified",
                                   ref, required=ref["actual"] != "unchanged"))
            continue
        output = found[0][1]
        same = output["actual"] == ref["actual"] and output["new"] == ref["new"]
        if not same and ref["actual"] == output["actual"] and ref["new"] is not None and output["new"] is not None:
            same = changes._same({**ref, "expect": "change"}, ref["new"], output["new"], output["actual"], set())
        required = ref["actual"] != "unchanged"
        evidence.append(_entry(f"native-target-{index}", "baseline" if required or same else "extra",
                               PASS if same else FAIL, "matches_native_target" if same else "native_target_mismatch",
                               {**output, "reference_locator": ref["new_locator"]}, required=required))
    return evidence


def evaluate(expected, rows, audit, review, *, readable=True, pending_ids=(), actual_blocks=(),
             reference_changes=(), reference_observations=(), actual_observations=()):
    """Score positions independently. Missing-source reviews come from the case-bound scorer input."""
    evidence = []
    if not readable or not expected.get("sources", {}).get("gold_sha256"):
        return _summary(evidence, False), evidence

    rules = defaultdict(list)
    for rule in (review.get("items", ()) if isinstance(review, dict) else review or ()):
        rules[rule["item_id"]].append(rule)
    references = {r["id"]: r for r in reference_changes or expected.get("text_changes", ())}
    blocks = _text_rows(audit, actual_blocks, references)
    raw_rows = {r["id"]: r for r in rows}
    items = {r["id"]: r for r in expected.get("items", ()) if r["kind"] != "sentence" and not r.get("tenure_period")}
    if rules.keys() - (items.keys() | raw_rows.keys() | blocks.keys()):
        raise ValueError("SCORE_MATERIAL_REVIEW_ITEM_UNKNOWN")
    physical = {_key(b.get("old_locator")): b for b in blocks.values() if b.get("old_locator")}
    indexes = {"old": physical, "reference": {_key(b["reference_locator"]): b for b in blocks.values()
               if b.get("reference_locator")}, "new": {_key(b["new_locator"]): b for b in blocks.values()
               if b.get("new_locator")}}
    surviving = {key for key, b in physical.items() if b.get("new_locator") and b["new"] is not None}
    affected_tables = {changes._table(item["anchor"]) for item in items.values() if
                       item["kind"] == "period_column" and item["expect"] in ("insert", "delete")}
    reference_by_slot = defaultdict(list)
    deleted_amounts = defaultdict(list)
    for obs in reference_observations:
        reference_by_slot[align.slot_key(obs["dimension"], obs["kind"], obs["anchor"])].append(obs)
        if obs["kind"] in changes.AMOUNTS and obs["actual"] == "deleted" and obs.get("old_locator"):
            deleted_amounts[_key(obs["old_locator"])].append(obs)
    inherited = _review_locations(items, raw_rows, blocks, rules, reference_by_slot)
    projections = defaultdict(list)
    unbound_projections = set()
    represented = set()
    entire_omissions = set()
    numeric_candidates = []
    reviewed_fields, remainder_results = defaultdict(list), {}
    all_text_retained = bool(actual_blocks) and all(b["old"] == b["new"] and b.get("old_locator") and
                              b.get("new_locator") for b in actual_blocks)
    for item_id in dict.fromkeys([*items, *raw_rows, *pending_ids]):
        row = raw_rows.get(item_id)
        item = items.get(item_id) or row or {}
        linked = item_id in inherited
        rule = inherited[item_id] if linked else next(iter(rules.get(item_id, ())), None)
        block = physical.get(_key((row or {}).get("old_locator")))
        spans = None
        mirrored, coordinates = None, {}
        if row and row["kind"] in changes.AMOUNTS | {"period_expr", "period_column"}:
            mirrored, coordinates = _numeric_coordinates(item, row, reference_by_slot, indexes)
        if mirrored and not block:
            block = mirrored
        if item.get("kind") and item.get("expect") is not None:
            represented.add(align.slot_key(item["dimension"], item["kind"], item["anchor"]))
        if block and rule and row and row["dimension"] == "number":
            if row.get("old_locator") and _key(row.get("locator")) == _key(block.get("new_locator")):
                spans = _numeric_spans(block, item, row, reference_by_slot)
                if spans and not linked:
                    projections[block["id"]].append((spans, item_id))
                    projections[block["id"]].extend((dates, f"{item_id}-time-{i}")
                        for i, dates in enumerate(_time_fields(block, spans)))
                elif not linked and block["old"] != block["reference"]:
                    unbound_projections.add(block["id"])
        if rule and rule.get("selector") and not linked:
            raise ValueError("SCORE_MATERIAL_REVIEW_SELECTOR_INVALID")
        origin = {"review_inherited_from": rule["item_id"]} if linked else {}
        if (rule and rule["status"] == "unresolved") or item_id in pending_ids:
            evidence.append(_entry(item_id, "unresolved", PENDING, "material_or_position_unresolved", row or {},
                                   **({"counted": False, **origin} if linked else {})))
            continue
        if rule and rule["status"] == "missing":
            detail = (row or {}).get("detail", {})
            old = item.get("old", detail.get("old"))
            inserted = None
            rolled = None
            if old is None and mirrored and item["kind"] in changes.AMOUNTS:
                inserted = _new_amount_evidence(mirrored, coordinates.get("reference"), surviving, all_text_retained)
                if inserted:
                    if inserted["entire"]:
                        entire_omissions.add(mirrored["id"])
                    else:
                        projections[mirrored["id"]].append((inserted["spans"], item_id))
                else:
                    rolled = _rolled_amount_spans(mirrored, coordinates.get("reference"), item, deleted_amounts)
                    if rolled:
                        projections[mirrored["id"]].append((rolled, item_id))
                        projections[mirrored["id"]].extend((dates, f"{item_id}-time-{i}")
                            for i, dates in enumerate(_time_fields(mirrored, rolled)))
            if row is None or old is not None and (not row.get("old_locator") or detail.get("old") != old):
                result, reason = PENDING, "historical_position_unverified"
            elif inserted is not None:
                result, reason = ((PASS, "addition_omitted_at_verified_position") if
                                  inserted["absent"] and detail.get("new") is None else (FAIL, "unsupported_insertion"))
            elif rolled:
                historic = mirrored["old"][slice(*rolled["old"])]
                delivered = mirrored["new"][slice(*rolled["new"])]
                result, reason = _protection(historic, delivered, old_loc=mirrored.get("old_locator"),
                    new_loc=mirrored.get("new_locator"), changed_scope=_scope_changed(mirrored, rolled))
            else:
                local_spans = spans
                if block and local_spans is None:
                    local_spans = {"old": _locator_span(row.get("old_locator"), block["old"]),
                                   "new": _locator_span(row.get("locator"), block["new"])}
                result, reason = _protection(old, detail.get("new"), old_loc=row.get("old_locator"),
                    new_loc=row.get("locator"), absent=all_text_retained and item["dimension"] in ("text", "number"),
                    changed_scope=bool(block and _scope_changed(block, local_spans)))
            evidence.append(_entry(item_id, "missing", result, reason, row or {}, counted=not linked,
                                   review_reason=rule["reason"], **origin))
            # A number or reporting date in a wholly new prose disclosure is evidence
            # of that disclosure. Preserve its block witness and its proof of absence.
            if (linked and mirrored and mirrored["id"] == rule["item_id"] and mirrored["old"] is None
                    and not rule.get("selector") and item["kind"] in INLINE_KINDS):
                numeric_candidates.append((evidence[-1], mirrored, coordinates))
            if mirrored and not linked:
                if inserted and inserted["entire"]:
                    reviewed_fields[mirrored["id"]].append((None, evidence[-1]))
                protected = rolled or (inserted["spans"] if inserted else spans)
                if protected:
                    for scope in [protected, *_time_fields(mirrored, protected)]:
                        reviewed_fields[mirrored["id"]].append((scope, evidence[-1]))
            continue
        if item.get("expect") is None and row:
            if not row.get("ignored"):
                slot = align.slot_key(row["dimension"], row["kind"], row["anchor"])
                at_target = any(ref["actual"] == row["actual"] and ref.get("old") == row["detail"].get("old") and
                                ref.get("new") == row["detail"].get("new") for ref in reference_by_slot.get(slot, ()))
                if not at_target:
                    evidence.append(_entry(item_id, "extra", FAIL, "unexpected_change", row))
                    if mirrored and not rule:
                        numeric_candidates.append((evidence[-1], mirrored, coordinates))
                represented.add(slot)
            continue
        if row is None and item.get("kind") == "paragraph_format":
            continue  # The existing format obligation covers surviving paragraphs only.
        result, reason = _regular_item(item, row, affected_tables)
        evidence.append(_entry(item_id, "baseline", result, reason, row or {}, required=item.get("expect") != "retain"))
        if mirrored and not rule:
            numeric_candidates.append((evidence[-1], mirrored, coordinates))

    registered = {entry["id"]: entry for entry in evidence if entry["id"] in rules}
    for block_id, block in blocks.items():
        fields = []
        linked = block_id in inherited
        block_rules = [inherited[block_id]] if linked else rules.get(block_id, ())
        if block_rules and any(rule.get("selector") is None for rule in block_rules) and len(block_rules) != 1:
            raise ValueError("SCORE_MATERIAL_REVIEW_OVERLAP")
        entire = False
        incomplete = block_id in unbound_projections
        for index, rule in enumerate(block_rules):
            selector = rule.get("selector")
            entire = selector is None
            spans = {s: _field_span(block.get(s), selector) for s in SIDES}
            values = {s: block[s][slice(*spans[s])] if spans[s] is not None else None for s in SIDES}
            if rule["status"] == "unresolved":
                result, reason = PENDING, "material_unresolved"
            elif block.get("ambiguous_insertion") or any(block[s] is not None and spans[s] is None for s in SIDES):
                result, reason = PENDING, "field_not_uniquely_located"
            else:
                result, reason = _protection(values["old"], values["new"], old_loc=block.get("old_locator"),
                    new_loc=block.get("new_locator"), absent=_absence_supported(block, surviving) or all_text_retained,
                    changed_scope=_scope_changed(block, spans))
            evidence.append(_entry(block_id, rule["status"], result, reason, block, selector=selector,
                                   review_reason=rule["reason"],
                                   **({"review_inherited_from": rule["item_id"], "counted": False} if linked else {})))
            decision = evidence[-1]
            reviewed_fields[block_id].append((None if entire else spans, decision))
            if not entire:
                scoped = {s: _qualifiers(block.get(s), spans[s]) for s in SIDES}
                for key in sorted(set().union(*(value.keys() for value in scoped.values()))):
                    reviewed_fields[block_id].append(({s: scoped[s].get(key) for s in SIDES}, decision))
            if not entire and all(spans[s] is not None for s in SIDES):
                fields.append((spans, f"field-{index}"))
                for i, dates in enumerate(_time_fields(block, spans)):
                    if not any(all(other[s] == dates[s] for s in SIDES) for other, _ in fields):
                        fields.append((dates, f"field-{index}-time-{i}"))
            elif not entire:
                incomplete = True
        if entire or block_id in entire_omissions:
            continue
        for spans, source in projections.get(block_id, ()):
            if not any(all(field[s][0] <= spans[s][0] and spans[s][1] <= field[s][1] for s in SIDES)
                       for field, _ in fields):
                fields.append((spans, source))
        # Only a reviewed and located equivalent field is masked. Other words remain accountable.
        for decision in block.get("decisions", ()):
            spans = decision.get("field_spans")
            if _reviewed_as_equivalent(block, decision, raw_rows) and spans and all(spans.get(s) for s in SIDES):
                if not any(all(spans[s] == other[s] for s in SIDES) for other, _ in fields):
                    fields.append((spans, decision["id"]))
        remaining = _remainder(block, fields)
        required = not disclosure.surface_equivalent(remaining["old"], remaining["reference"])
        result, reason = _text_result(block, remaining, projected=bool(fields))
        if incomplete and result != PASS:
            result, reason = PENDING, "field_projection_unverified"
        extra = remaining["old"] is None and remaining["reference"] is None and remaining["new"] is not None
        entry = _entry(block_id, "extra" if extra else "baseline", result, reason, block, required=required)
        if block_rules or projections.get(block_id):
            remainder_results[block_id] = dict(entry)
        # When just one registered field accounts for the complete difference, the block
        # corroborates that field. Keep an independent residual disclosure on its own rule.
        sources = {source for _, source in projections.get(block_id, ()) if source in registered}
        if not block_rules and len(sources) == 1 and not required and result == PASS:
            source = sources.pop()
            decision = registered[source]
            entry.update(policy=decision["policy"], result=decision["result"], reason="same_reviewed_text_field",
                         counted=False, extra_change=False, review_inherited_from=source,
                         review_reason=rules[source][0]["reason"])
        evidence.append(entry)

    _projected_numeric_results(evidence, numeric_candidates, reviewed_fields, remainder_results)
    evidence.extend(_native_remainder(actual_observations, reference_observations, represented, blocks))
    return _summary(evidence, True), evidence
