"""Score the frozen ruler against the shared old-to-output document observations."""

from bisect import bisect_left
from collections import defaultdict, deque
from difflib import SequenceMatcher
import hashlib
import json
import unicodedata

from . import align, docx_format, numbers


AMOUNTS = {"table_cell", "narrative_number"}
GOOD_STATES = {"retained", "changed_ok", "covered"}
COUNT_KEYS = ("retain", "change", "insert", "delete", "reword", "strict", "soft")


def _normalized(text):
    return "".join(unicodedata.normalize("NFKC", text).split())


def output_form_sha256(value):
    """Hash the displayed spelling or the canonical JSON of a visible format."""
    data = (_normalized(value) if isinstance(value, str) else
            json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False))
    return hashlib.sha256(data.encode("utf-8")).hexdigest()


def active_decisions(decisions, case_id):
    """Replay the append-only file in order. Item and core-position IDs are distinct."""
    active = {}
    for line, decision in enumerate(decisions, 1):
        if decision["case_id"] != case_id:
            continue
        field = "item_id" if "item_id" in decision else "pos_id"
        key = (field, decision[field], decision["output_form_sha256"])
        if decision["decision"] == "revoked":
            active.pop(key, None)
        else:
            active[key] = {**decision, "line": decision.get("_line", line)}
    return active


def merge_errata(expected, decisions):
    """Build the effective ruler without changing the frozen object or its stable IDs."""
    active = active_decisions(decisions, expected["case_id"])
    items, errata = [], {}
    for original in expected["items"]:
        decision = active.get(("item_id", original["id"], None))
        if not decision or decision["decision"] != "gold_erratum":
            items.append(original)
            continue
        correction = decision["corrected_expect"]
        excluded = correction.get("exclude", False)
        errata[original["id"]] = {k: original[k] for k in ("kind", "dimension", "anchor", "expect")}
        errata[original["id"]].update(line=decision["line"], excluded=excluded)
        if excluded:
            for key in ("old", "new"):
                if key in original:
                    errata[original["id"]][key] = original[key]
            continue
        item = {**original, **correction}
        expect = item["expect"]
        if expect in {"retain", "delete"}:
            item.pop("new", None)
            item.pop("source", None)
            if expect == "retain":
                item["strength"] = correction.get("strength", "strict")
        if expect == "insert":
            item.pop("old", None)
        if (item["kind"] in AMOUNTS and expect in {"change", "insert"} and
                ("source" not in item or original.get("new") != item.get("new"))):
            # A correction gives a desired value. Extraction evidence for the
            # original value cannot establish that the revised one was found.
            item["source"] = "unknown"
            item["strength"] = correction.get("strength", "soft")
        if (expect != "insert" and not item.get("old")) or (expect not in {"retain", "delete"} and
                                                             not item.get("new")):
            raise ValueError("SCORE_ERRATUM_VALUE_MISSING")
        items.append(item)
    if not errata:
        return expected, {}
    counts = dict.fromkeys(COUNT_KEYS, 0)
    for item in items:
        counts[item["expect"]] += 1
        counts[item["strength"]] += 1
    return {**expected, "items": items, "counts": counts}, errata


def _section(anchor):
    return anchor.get("story", "body"), tuple(anchor.get("section", ()))


def _table(anchor):
    return (_section(anchor), anchor.get("table_caption", ""), anchor.get("table_ordinal"))


def _slot(item):
    anchor = item["anchor"]
    # The published §6.2 examples carry the period in the value of a column.
    if item["kind"] == "period_column" and "column" not in anchor:
        period = (item.get("new") or item.get("old") or {}).get("period")
        if period:
            anchor = {**anchor, "column": {"period": period}}
    return align.slot_key(item["dimension"], item["kind"], anchor)


def _insertion_gap(item):
    anchor, kind = item["anchor"], item["kind"]
    if "after_old_paragraph" not in anchor or kind not in {"sentence", "narrative_number", "period_expr"}:
        return None
    # Different divisions into new paragraphs at the same old boundary can still
    # cover a sentence. Match amounts only within the same metric and period.
    period = anchor.get("period") or {}
    return (_section(anchor), tuple(anchor.get("section_occurrences", ())), anchor["after_old_paragraph"], kind, anchor.get("metric_label"),
            period.get("start"), period.get("end"))


def _match(items, observations):
    by_slot, by_gap = defaultdict(deque), defaultdict(deque)
    for j, observation in enumerate(observations):
        by_slot[_slot(observation)].append(j)
        gap = _insertion_gap(observation)
        if gap and observation["actual"] == "added":
            by_gap[gap].append(j)
    pairs, used = {}, set()
    for i, item in enumerate(items):
        queue = by_slot.get(_slot(item))
        if queue:
            j = queue.popleft()
            pairs[i] = j
            used.add(j)
    for i, item in enumerate(items):
        if i in pairs or item.get("expect") != "insert":
            continue
        queue = by_gap.get(_insertion_gap(item))
        while queue and queue[0] in used:
            queue.popleft()
        if queue:
            j = queue.popleft()
            pairs[i] = j
            used.add(j)
    return pairs, used


def _history_position(item):
    anchor = item["anchor"]
    if item["kind"] == "table_cell":
        position = (_table(anchor), anchor.get("row_label"), anchor.get("row_occurrence", 1),
                    anchor.get("column_occurrence", 1))
        period = (anchor.get("column") or {}).get("period")
    elif item["kind"] == "narrative_number" and anchor.get("metric_label") and "old_paragraph" in anchor:
        position = (_section(anchor), anchor["old_paragraph"], anchor["metric_label"], item.get("scope"))
        period = anchor.get("period")
    else:
        return None, None
    if not period or not period.get("end"):
        return None, None
    return (item["kind"], position, "start" in period), period["end"]


def _historical_amounts(observations):
    rows = defaultdict(lambda: defaultdict(list))
    for obs in observations:
        old = obs["old"] or {}
        if "value" in old:
            key, end = _history_position(obs)
            if key:
                rows[key][end].append(old)
    return {k: (sorted(by_date), by_date) for k, by_date in rows.items()}


def _previous_period_matches(item, observed, history):
    key, end = _history_position(item)
    if key not in history:
        return False
    dates, values = history[key]
    index = bisect_left(dates, end) - 1
    if index < 0:
        return False
    previous = values[dates[index]]
    # If multiple different historical amounts share the position, the item
    # has no unique previous value. A coincidence must not become stale proof.
    return all(numbers.equal_value(amount, observed) for amount in previous)


def _same(item, reference, observed, actual, period_tables):
    kind = item["kind"]
    if reference is None or observed is None:
        return False
    if kind in AMOUNTS:
        if "marker" in reference:
            return reference["marker"] == observed.get("marker")
        return numbers.equal_value(reference, observed)
    if kind in {"period_expr", "period_column"}:
        return bool(reference.get("period") and reference["period"] == observed.get("period"))
    if kind == "sentence":
        return ("text_masked" in reference and "text_masked" in observed and
                _normalized(reference["text_masked"]) == _normalized(observed["text_masked"]))
    if kind == "table_shape":
        return align.table_shape_preserved(reference, observed)
    if item["dimension"] == "format":
        return reference == observed or docx_format.equivalent(
            kind, reference, observed, period_columns_changed=_table(item["anchor"]) in period_tables)
    if kind in {"heading", "toc_entry"}:
        same_outline = all(reference.get(k) == observed.get(k) for k in ("level", "numbering"))
        return same_outline and (item["expect"] != "retain" or actual != "changed")
    return reference == observed


def _classify(item, observation, actual, period_tables, history):
    kind, expect = item["kind"], item["expect"]
    amount = kind in AMOUNTS
    value = observation.get("new") if observation else None
    no_amount = amount and (value is None or value.get("blank"))
    if item["strength"] == "soft":
        covered = observation is not None and actual != "unchanged"
        if expect in {"change", "insert"} and no_amount:
            covered = False
        mismatch = False
        if amount:
            mismatch = ((value is not None and not value.get("blank")) if expect == "delete" else
                        not _same(item, item.get("new"), value, actual, period_tables))
        return ("covered" if covered else "not_covered"), False, mismatch
    if expect == "retain":
        if actual == "unchanged" and value and value == item.get("old") and (
                "unsupported" in value or "unresolved_period" in value):
            return "retained", False, False
        equal = _same(item, item.get("old"), value, actual, period_tables)
        return ("retained" if equal else "extra_change"), False, False
    if expect == "delete":
        return ("changed_ok" if observation and actual == "deleted" else "missed"), False, False
    if no_amount or value is None:
        return "missed", False, False
    if amount and value.get("marker"):
        return "marked_pending", False, False
    if actual == "unchanged":
        stale = amount and numbers.equal_value(item.get("old"), value)
        return "missed", stale, False
    if _same(item, item.get("new"), value, actual, period_tables):
        return "changed_ok", False, False
    if amount and expect in {"change", "insert"} and _previous_period_matches(observation, value, history):
        return "missed", True, False
    return "changed_wrong", False, False


def _detail(item, old, new):
    detail = {"old": old, "new": new}
    if old == new:
        return detail
    if item["kind"] == "sentence":
        before, after = ((x or {}).get("text_masked", "") for x in (old, new))
        matches = SequenceMatcher(None, before, after, autojunk=False)
        detail["edits"] = [{"old": before[i:i2], "new": after[j:j2], "old_start": i, "new_start": j}
                           for op, i, i2, j, j2 in matches.get_opcodes() if op != "equal"]
    elif item["dimension"] == "format":
        a, b = old or {}, new or {}
        detail["fields"] = sorted(k for k in a.keys() | b.keys() if a.get(k) != b.get(k))
    return detail


def _result(item, observation, actual, raw_state, stale, mismatch, decisions, erratum):
    old = observation.get("old") if observation else item.get("old")
    new = observation.get("new") if observation else None
    output = observation.get("output_form", new) if observation else None
    sha = output_form_sha256(output)
    decision = decisions.get(("item_id", item["id"], sha))
    good = raw_state in GOOD_STATES or (raw_state == "marked_pending" and item.get("source") == "unknown")
    ignored = bool(not good and decision and decision["decision"] == "equivalent")
    state = raw_state
    if ignored:
        if item["strength"] == "soft":
            state = "covered"
        elif item["expect"] is None:
            state = "ignored"
        else:
            state = "retained" if item["expect"] == "retain" else "changed_ok"
    return {
        **{k: item[k] for k in ("id", "dimension", "kind", "expect", "strength", "anchor")},
        "source": item.get("source"), "history": item.get("history", False), "actual": actual, "state": state,
        "raw_state": raw_state, "good": good or ignored, "stale": stale, "soft_value_mismatch": mismatch,
        "detail": _detail(item, old, new), "locator": observation.get("new_locator") if observation else None,
        "old_locator": observation.get("old_locator") if observation else None, "output_form_sha256": sha,
        "ignored": ignored, "erratum": erratum.get("line") if erratum else None,
    }


def unresolved_periods(comparison):
    """Keep the original term and both physical locations in the private evidence."""
    return [{**{k: row[k] for k in ("anchor", "actual", "old", "new", "old_locator")}, "locator": row["new_locator"]}
            for row in comparison["observations"] if row["kind"] == "period_expr"
            and any("unresolved_period" in (row[side] or {}) for side in ("old", "new"))]


def evaluate_changes(effective_expected, comparison, *, decisions=(), errata=None):
    """Join one-to-one in document order, preserving unmatched output additions."""
    items = effective_expected["items"]
    observations = comparison["observations"]
    errata = errata or {}
    excluded = [entry for entry in errata.values() if entry["excluded"]]
    pairs, used = _match([*items, *excluded], observations)
    active = active_decisions(decisions, effective_expected["case_id"])
    period_tables = {_table(i["anchor"]) for i in items
                     if i["kind"] == "period_column" and i["expect"] in {"insert", "delete"}}
    inserted_tables, inserted_sections = set(), set()
    for i, item in enumerate([*items, *excluded]):
        if item["expect"] == "insert" and i in pairs and observations[pairs[i]]["actual"] == "added":
            anchor = item["anchor"]
            if "table_ordinal" in anchor or "table_caption" in anchor:
                inserted_tables.add(_table(anchor))
            story, path = _section(anchor)
            inserted_sections.update((story, path[:n]) for n in range(1, len(path) + 1))
    history = _historical_amounts(observations)
    result = []
    for i, item in enumerate(items):
        observation = observations[pairs[i]] if i in pairs else None
        if item["kind"] == "paragraph_format" and (observation is None or observation["new"] is None):
            continue  # §9.3 limits paragraph formatting to surviving historical paragraphs.
        actual = (observation["actual"] if observation else
                  ("unchanged" if item["expect"] == "insert" else "deleted"))
        raw_state, stale, mismatch = _classify(item, observation, actual, period_tables, history)
        result.append(_result(item, observation, actual, raw_state, stale, mismatch, active, errata.get(item["id"])))
    repeats = defaultdict(int)
    for j, obs in enumerate(observations):
        if j in used or obs["actual"] != "added" or obs["dimension"] == "format":
            continue
        if obs["kind"] == "period_expr" and not (obs["new"] or {}).get("period"):
            continue  # An unresolved term is not evidence that a specific period was added.
        if obs["kind"] == "table_shape" and obs["new"]["nonempty"] and _table(obs["anchor"]) in inserted_tables:
            continue
        if obs["kind"] == "heading" and _section(obs["anchor"]) in inserted_sections:
            continue
        digest = hashlib.sha256(_slot(obs).encode("utf-8")).hexdigest()[:16]
        repeats[digest] += 1
        count = repeats[digest]
        identifier = "X-" + digest + (f"-{count}" if count > 1 else "")
        item = {**obs, "id": identifier, "expect": None, "strength": "strict"}
        result.append(_result(item, obs, "added", "extra_addition", False, False, active, None))
    return result
