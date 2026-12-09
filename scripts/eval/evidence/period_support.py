"""Verify a reported period through financial amounts at its physical disclosure position."""
from collections import defaultdict
import re

from scripts.eval.scorers.update import align, disclosure
from .number_support import _header_period, _recover_target, _site


def _region(locator):
    if not isinstance(locator, dict) or not locator.get("part"):
        return None
    if "table" in locator:
        return ("table", locator["part"], locator["table"])
    if "paragraph" in locator:
        return ("paragraph", locator["part"], locator["paragraph"])
    return None


def prepare_period_amounts(amount_rows):
    """Group the already adjudicated target amounts once, including retained amounts."""
    by_region = defaultdict(list)
    for row in amount_rows:
        loc = row.get("evidence", {}).get("target", {}).get("location")
        region = _region(loc)
        if region and _site(loc):
            by_region[region].append(row)
    return dict(by_region)


def _dates(text, glossary):
    return align.periods.scan_periods(text, glossary_terms=glossary)



def _series_amounts(sentence, dates):
    if len(dates) < 2:
        return {}
    # Only an uninterrupted list of dates may share a list of reported amounts.
    if any(not re.fullmatch(r"[、，,及与和至到\s]*", sentence[a["end"]:b["start"]])
           for a,b in zip(dates, dates[1:])):
        return {}
    numbers = [n for n in align.numbers.scan_numbers(sentence, context="narrative")
               if n["status"] == "value" and not any(n["start"] < d["end"] and d["start"] < n["end"] for d in dates)]
    bindings = align._series_bindings(sentence, numbers, dates, [])
    return {(n["start"],n["end"]):bindings[n["start"]][0] for n in numbers if n["start"] in bindings}


def _paragraph_binding(text, period_loc, period, glossary):
    start, end = period_loc.get("start"), period_loc.get("end")
    if not isinstance(start, int) or not isinstance(end, int) or not 0 <= start < end <= len(text):
        return None
    for offset, stop, sentence in align._sentences(text):
        if not offset <= start < end <= stop:
            continue
        dates = _dates(sentence, glossary)
        matching = [d for d in dates if d["period"] == period]
        if len(matching) != 1 or (matching[0]["start"]+offset, matching[0]["end"]+offset) != (start,end):
            return None
        if any(lo <= start-offset and end-offset <= hi for lo,hi in disclosure.tenure_date_spans(sentence)):
            return None

        series = _series_amounts(sentence, dates)

        def belongs(loc):
            a, b = loc.get("start"), loc.get("end")
            if not isinstance(a, int) or not isinstance(b, int) or not end <= a < b <= stop:
                return False
            if series:
                return series.get((a-offset,b-offset)) == period
            if any(end <= d["start"]+offset < a for d in dates):
                return False
            # A leading reporting-date clause may introduce a disclosure after a comma.
            # Other clauses may switch the entity or the meaning of the following date.
            bridge = text[end:a]
            if re.search(r"[,，:：]", bridge):
                prefix = text[offset:start].strip()
                if not re.fullmatch(r"(?:截至|截止至|截止|于|至|在|到|报告期为|报告期)?", prefix):
                    return False
                pieces = re.split("[,，:：]", bridge)
                if len(pieces) > 2 or pieces[0].strip(" 末底时止"):
                    return False
            return True

        return belongs
    return None


def _table_binding(node, loc, period, ctx, glossary):
    table, row, col, _ = node
    cell = next((c for c in row.get("cells", []) if _site(c.get("locator")) == _site(loc)), None)
    if not cell:
        return None
    tokens = _dates(cell.get("text", ""), glossary)
    if len(tokens) != 1 or tokens[0]["period"] != period:
        return None
    first = cell["col_start"]
    if row.get("is_header"):
        # A merged header can govern more than one physical grid column.
        last = first + cell.get("col_span", 1)
        def belongs(other):
            amount_node = ctx["target_doc"].get(_site(other))
            if not amount_node or amount_node[1].get("is_header") or other["row"] <= loc["row"]:
                return False
            amount_column = amount_node[2]
            declared = _header_period(amount_column, glossary)
            return first <= amount_column["index"] < last and declared == period
        return belongs
    # In a period-by-row table the date must explicitly identify the row's
    # reporting period. Maturity, birth and transaction-date columns are distinct.
    if not re.search(r"会计期间|报告期|报告日期|统计期|财务期间|会计年度", col.get("header", "")):
        return None
    return lambda other: other["row"] == loc["row"] and other["cell"] != loc["cell"]


def _dated_sources(amount, period, receipts):
    ev = amount["evidence"]
    target = ev.get("target", {})
    if not target.get("subject") or not target.get("basis") or target.get("period") != period:
        return []
    if amount["class"] == "A1":
        refs = ev.get("sources", [])
    elif amount["class"] == "A2" and ev.get("formula"):
        refs = ev.get("inputs", [])
        if isinstance(refs, dict):
            refs = list(refs.values())
    else:
        return []
    if not refs or any(ref.get("material_sha256") not in receipts or not ref.get("location") or
                       ref.get("subject") != target["subject"] or ref.get("basis") != target["basis"]
                       for ref in refs):
        return []
    return [ref for ref in refs if ref.get("period") == period]


def period_row(draft_row, frozen_item, numeric_ctx, amount_index):
    """Adjudicate a frozen period_expr using only position-bound material evidence."""
    period = (frozen_item.get("new") or {}).get("period")
    loc = draft_row.get("gold_locator")
    if not loc:
        loc = _recover_target(frozen_item, numeric_ctx).get("gold_locator")
    region = _region(loc)
    ctx = numeric_ctx
    base = {"target":{"location":loc, "period":period}, "searched_materials":ctx.get("material_receipts", {})}

    def unresolved(reason, **detail):
        fields = {"period_target_or_locator_unavailable":["period"], "period_physical_position_unavailable":["period"],
                  "period_not_a_unique_financial_date_at_position":["period"], "no_amount_at_bound_period_position":["account"],
                  "bound_amount_without_same_identity_and_period_source":["account","period"],
                  "ambiguous_owners_of_bound_amounts":["subject","basis"]}
        return {"class":"A5-身份", "evidence":dict(base, reason=reason, missing_identity=fields[reason], needs_review=True, **detail)}

    if not period or not region or not _site(loc):
        return unresolved("period_target_or_locator_unavailable")
    site = _site(loc)
    key = site if region[0] == "table" else site[:2]
    node = ctx["target_doc"].get(key)
    if not node:
        return unresolved("period_physical_position_unavailable")
    target_doc = (ctx.get("alignment_input") or (None, {}, None))[1]
    glossary = target_doc.get("glossary_terms", [])
    if region[0] == "table":
        belongs = _table_binding(node, loc, period, ctx, glossary)
    else:
        belongs = _paragraph_binding(node["text"], loc, period, glossary)
    if not belongs:
        return unresolved("period_not_a_unique_financial_date_at_position")
    amounts = [a for a in amount_index.get(region, []) if belongs(a["evidence"]["target"]["location"])]
    if not amounts:
        return unresolved("no_amount_at_bound_period_position")
    bound = []
    sources = {}
    owners = set()
    for amount in amounts:
        refs = _dated_sources(amount, period, base["searched_materials"])
        if not refs:
            continue
        target = amount["evidence"]["target"]
        owners.add((target["subject"], target["basis"]))
        record = {"item_id":amount["item_id"], "class":amount["class"], "location":target["location"]}
        if amount["class"] == "A2":
            record["formula"] = amount["evidence"]["formula"]
            record["inputs"] = amount["evidence"]["inputs"]
        bound.append(record)
        for ref in refs:
            sources[(ref["material_sha256"], ref["location"])] = ref
    if not bound:
        return unresolved("bound_amount_without_same_identity_and_period_source",
                          candidate_amount_ids=[a["item_id"] for a in amounts])
    if len(owners) != 1:
        return unresolved("ambiguous_owners_of_bound_amounts",
                          candidate_amount_ids=[a["item_id"] for a in amounts])
    tag = "A1" if any(a["class"] == "A1" for a in bound) else "A2"
    return {"class":tag, "evidence":dict(base, reason="period_bound_to_verified_amount",
                                         bound_amounts=bound, sources=list(sources.values()))}
