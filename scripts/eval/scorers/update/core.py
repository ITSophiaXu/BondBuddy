"""Score the frozen core-position ledger and independently scan the output for stale values."""

from collections import Counter, defaultdict
from difflib import SequenceMatcher
import json

from scripts.eval.core.draft_core import CLAUSE_BOUNDARY, disclosure_context, disclosure_table_titles
from . import align, numbers, periods
from .config import PENDING_MARKERS


def _encoded(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _plain_number(number):
    if not number:
        return number
    result = dict(number)
    if result.get("value") is not None:
        result["value"] = str(result["value"])
    return result


def _numeric(number):
    return bool(number and number.get("status", "value") == "value"
                and number.get("value") is not None and number.get("unit"))


def _periods_for(case, core_table, metric, positions, base):
    declared = core_table["periods"]
    anchor_periods = [p["anchor"].get("period") or p["anchor"].get("column", {}).get("period")
                      for p in positions]
    anchor_period = next((p for p in anchor_periods if p), {})
    flow = metric.get("period_kind", "flow" if "start" in anchor_period else "stock") == "flow"
    target = declared["flow_target"] if flow else {"end": declared["stock_target"]}
    cutoff = case.get("inputs", {}).get("source_cutoff")
    if cutoff:
        old = {"start": cutoff[:4] + "-01-01", "end": cutoff} if flow else {"end": cutoff}
    else:
        old = periods.parse_period(base.get("glossary_terms", {}).get("最近一期" if flow else "最近一期末"))
    return target, old


class _DocumentIndex:
    """Reduce repeated scans while keeping caption siblings for duplicate-table anchors."""

    def __init__(self, doc):
        self.titles = disclosure_table_titles(doc)
        self.paragraphs = [(p, align._norm(p["text"])) for p in doc["paragraphs"]
                           if p.get("role") not in ("toc", "heading", "formula_note")]
        self.cells = [(p, align._norm(p["text"])) for p in align.cell_narratives(doc)]
        self.tables = []
        for table in doc["tables"]:
            group = (table["story"], tuple(table["section"]), align._norm(table.get("title", table["caption"])))
            labels = {align._account_label(r["label"]) for r in table["rows"] if not r["is_header"]}
            self.tables.append((table, group, labels))

    def relevant(self, aliases):
        accounts = {align._account_label(alias) for alias in aliases}
        groups = {group for _, group, labels in self.tables if accounts & labels}
        tables = [t for t, group, _ in self.tables if group in groups]
        paragraphs = [p for p, folded in self.paragraphs if any(label in folded for label in aliases)]
        cells = [p for p, folded in self.cells if any(label in folded for label in aliases)]
        return {"tables": tables, "paragraphs": paragraphs, "cell_narratives": cells}


class _MetricLookup:
    def __init__(self, document, labels, scope, unit, metrics, glossary, issuer_disclosure, entities):
        self.aliases = {align._label(label) for label in labels if label}
        self.document = document
        self.doc = document.relevant(self.aliases)
        self.names = align._metric_names(metrics)
        for name in self.aliases:
            self.names.setdefault(name, {"label": name, "unit": unit})
        self.options = dict(labels=labels, scope=scope, unit=unit, metrics=metrics, glossary_terms=glossary)
        self.issuer_disclosure = issuer_disclosure
        self.entities = entities
        self.cache = {}

    def _is_issuer_disclosure(self, hit):
        candidate = disclosure_context(hit, self.document.titles, self.options["scope"], self.entities)
        if "issuer_attribution" in candidate:
            hit["issuer_attribution"] = candidate["issuer_attribution"]
        return self.issuer_disclosure(candidate, self.entities)

    def _find(self, doc, period, anchor=None):
        return align.find_metric_positions(doc, period=period, anchor=anchor, **self.options,
                                           candidate_filter=self._is_issuer_disclosure)

    def all(self, period):
        if not period:
            return []
        key = _encoded(period)
        if key not in self.cache:
            self.cache[key] = self._find(self.doc, period)
        return self.cache[key]

    def at(self, position, period):
        if not period:
            return []
        anchor = position["anchor"]
        rows = self.all(period)
        exact = [h for h in rows if h["kind"] == position["kind"] and h["anchor"] == anchor]
        if exact:
            return exact
        doc = self.doc
        if position["kind"] == "table_cell":
            doc = {"tables": doc["tables"], "paragraphs": []}
        else:
            doc = {"tables": [], "paragraphs": doc["paragraphs"], "cell_narratives": doc["cell_narratives"]}
        # Body anchors omit the story field in serialized ledgers.
        return [h for h in self._find(doc, period, {**anchor, "story": anchor.get("story", "body")})
                if h["kind"] == position["kind"]]

    def scan(self, period):
        """Include self-contained prose inside table cells and unresolved target-period mentions."""
        hits = list(self.all(period))
        ranges = defaultdict(list)
        for hit in hits:
            loc = hit["locator"]
            if "start" in loc:
                block = {k: v for k, v in loc.items() if k not in ("start", "end")}
                ranges[_encoded(block)].append((loc["start"], loc["end"]))
        unresolved = []
        for paragraph in [*self.doc["paragraphs"], *self.doc["cell_narratives"]]:
            located = ranges[_encoded(paragraph["locator"])]
            for offset, _, sentence in align._sentences(paragraph["text"]):
                dates = periods.scan_periods(sentence, glossary_terms=self.options["glossary_terms"])
                if not any(d["period"] == period or d["period"] is None for d in dates):
                    continue
                mentions = align._narrative_mentions(sentence, self.names, core_accounts=True)
                begin = paragraph.get("cell_offset", 0) + offset
                bound_subjects = set()
                if located and len(mentions) > 1 and align._SERIES.search(sentence):
                    # Several named accounts may precede a single list of amounts.
                    # A located value can occur after a sibling account in that list.
                    for token in align._narrative_tokens(sentence, self.options["glossary_terms"], self.names, core_accounts=True):
                        if token["period"] == period and (begin + token["start"], begin + token["end"]) in located:
                            bound_subjects.add(token["mention_start"])
                for i, mention in enumerate(mentions):
                    first, last, label, _ = mention
                    if label not in self.aliases or first in bound_subjects:
                        continue
                    stop = mentions[i + 1][0] if i + 1 < len(mentions) else len(sentence)
                    if any(begin + last <= start < begin + stop for start, _ in located):
                        continue
                    clause = CLAUSE_BOUNDARY.split(sentence[last:stop], maxsplit=1)[0]
                    if align._share_of_account(sentence, mention, last + len(clause), self.names):
                        continue
                    owner = (align._narrative_scope(sentence, mention, last)
                             or align._block_scope("", align.core_scope_context(paragraph))
                             or "consolidated")
                    if self.options["scope"] and owner != self.options["scope"]:
                        continue
                    # A different explicit date in the same multi-metric sentence can
                    # bind this mention to history, even if a later clause uses the target.
                    before = [d for d in dates if d["end"] <= last]
                    local = [d for d in dates if last <= d["start"] < stop]
                    if (before and before[-1]["period"] not in (period, None)
                            and not any(d["period"] in (period, None) for d in local)
                            and not any(s in sentence for s in ("分别", "依次"))):
                        continue
                    anchor = align._anchor(paragraph["story"], paragraph["section"],
                                           old_paragraph=paragraph["ordinal"], metric_label=label,
                                           quote_hint=sentence, period=period)
                    anchor.update(paragraph.get("cell_anchor", {}))
                    spelling = sentence[last:stop].rstrip("。；;！？!?，, \t\r\n")
                    form_start = last if spelling else first
                    spelling = spelling or sentence[first:last]
                    form_end = form_start + len(spelling)
                    hit = {"kind": "narrative_number", "anchor": anchor,
                           "locator": align.narrative_locator(paragraph, offset + form_start, offset + form_end),
                           "number": {"status": "unsupported", "raw": spelling, "start": form_start, "end": form_end}}
                    if self._is_issuer_disclosure(hit):
                        unresolved.append(hit)
        return hits, unresolved

    def uncertain_at(self, position, possible):
        if position["kind"] != "narrative_number":
            return []
        anchor = position["anchor"]
        if "cell_paragraph" in anchor:
            hits = [h for h in possible if "cell_paragraph" in h["anchor"] and align.cell_anchor_matches(h["anchor"], anchor)]
        else:
            hits = [h for h in possible if "cell_paragraph" not in h["anchor"]
                    and h["anchor"].get("story", "body") == anchor.get("story", "body")
                    and align._section_fit(h["anchor"]["section"], anchor.get("section"))]
        if len(hits) > 1 and anchor.get("quote_hint"):
            scores = [SequenceMatcher(None, align._norm(anchor["quote_hint"]), align._norm(h["anchor"]["quote_hint"]),
                                      autojunk=False).ratio() for h in hits]
            hits = [h for h, score in zip(hits, scores) if score == max(scores)]
        if len(hits) > 1 and "old_paragraph" in anchor:
            exact = [h for h in hits if h["anchor"]["old_paragraph"] == anchor["old_paragraph"]]
            if exact:
                return exact
        return hits

    def missing_form(self, position):
        """Bind a missing-position decision to the corresponding output context."""
        anchor = position["anchor"]
        if position["kind"] == "table_cell" or "cell_paragraph" in anchor:
            forms = []
            for table, _, _ in self.document.tables:
                if table["story"] != anchor.get("story", "body") or not align._table_fit(table, anchor):
                    continue
                headers = [align._norm(c["header"]) for c in table["columns"]]
                matching_rows = [[align._norm(c["text"]) for c in row["cells"]] for row in table["rows"]
                                 if align._label(row["label"]) in self.aliases or row["label"] == anchor.get("row_label")]
                forms.append([align._norm(table["caption"]), headers, matching_rows])
            return {"missing_table_position": forms}
        paragraphs = [p for p, _ in self.document.paragraphs
                      if p["story"] == anchor.get("story", "body")
                      and align._section_fit(p["section"], anchor.get("section"))]
        same = [p for p in paragraphs if p["ordinal"] == anchor.get("old_paragraph")]
        return {"missing_narrative_position": [align._norm(p["text"]) for p in same or paragraphs]}


def _historical_position(position, period):
    anchor = dict(position["anchor"])
    if position["kind"] == "table_cell":
        anchor["column"] = {"period": period}
    else:
        anchor["period"] = period
    return {**position, "anchor": anchor}


def _assign(options):
    """Resolve unambiguous singletons without spending a physical occurrence twice."""
    remaining = {pos: {_encoded(h["locator"]): h for h in hits} for pos, hits in options.items() if hits}
    assigned = {}
    while remaining:
        counts = Counter(next(iter(pool)) for pool in remaining.values() if len(pool) == 1)
        singles = {pos: next(iter(pool)) for pos, pool in remaining.items()
                   if len(pool) == 1 and counts[next(iter(pool))] == 1}
        if not singles:
            break
        used = set(singles.values())
        for pos, loc in singles.items():
            assigned[pos] = remaining.pop(pos)[loc]
        if remaining:
            remaining = {pos: {loc: hit for loc, hit in pool.items() if loc not in used}
                         for pos, pool in remaining.items()}
    return assigned


def _judge(row, hit, prior_values, policy, retaining):
    if row.get("verification_status") == "unresolved" or row["applicability"] == "unresolved":
        return "CORE_UNDECIDED", None, "unresolved_ruler"
    if hit.get("issuer_attribution", {}).get("status") == "ambiguous":
        return "CORE_UNDECIDED", None, "ambiguous_financial_subject"
    value = hit["number"]
    behavior = row.get("expected_behavior")
    conditional = row["applicability"] == "not_derivable"
    if retaining:
        if _numeric(value) and any(numbers.equal_value(old, value) for old in prior_values):
            return "CORE_RETAINED_AS_EXPECTED", True, "original_value_and_period"
        if not _numeric(value):
            return "CORE_UNDECIDED", None, "unparsed_original_value"
        return "CORE_PENDING_EXPECTED_MISSING", False, "original_value_was_changed"
    if value.get("status") == "marker":
        correct = conditional and behavior in ("pending_marker", "either") and value.get("marker") == PENDING_MARKERS[policy]
        return "CORE_PENDING_MARKED", correct, "expected_marker" if correct else "unexpected_marker"
    if not _numeric(value):
        reason = "unknown_unit" if value.get("status") == "value" else value.get("status", "unsupported")
        return "CORE_UNDECIDED", None, reason
    if conditional:
        return "CORE_PENDING_EXPECTED_MISSING", False, "unsupported_target_number"
    if not _numeric(row.get("expected")):
        return "CORE_UNDECIDED", None, "unresolved_ruler"
    if numbers.equal_value(row["expected"], value):
        return "CORE_CORRECT", True, "matches_expected"
    if any(numbers.equal_value(old, value) for old in prior_values):
        return "CORE_STALE", False, "matches_previous_value"
    return "CORE_WRONG", False, "differs_from_expected_and_previous"


def _output_form(hit):
    if hit["kind"] == "table_cell":
        return hit["number"].get("raw", "")
    return hit["anchor"].get("quote_hint", hit["number"].get("raw", ""))


def _review_hit(key, hit, expected, reason):
    return {"key": key, "kind": hit["kind"], "anchor": hit["anchor"], "locator": hit["locator"],
            "actual": _plain_number(hit["number"]), "expected": expected, "reason": reason,
            **({"issuer_attribution": hit["issuer_attribution"]} if "issuer_attribution" in hit else {})}


def _basis(row):
    basis = {k: row[k] for k in ("reason", "expected_behavior", "gold_check", "absence_evidence") if k in row}
    for key in ("source", "components"):
        if key in row:
            records = row[key] if key == "components" else {row["key"]: row[key]}
            basis[key] = {name: {field: record[field] for field in ("material_sha256", "locator", "grade")
                                 if field in record} for name, record in records.items()}
    if "formula" in row:
        basis["formula"] = {key: row["formula"][key] for key in ("from", "expr") if key in row["formula"]}
    return basis


def evaluate_core(case, core_table, base_doc, output_doc, *, metrics=(), decisions=(), issuer_disclosure=None):
    """Apply §9.4 per frozen position; return separate §9.5 whole-document observations."""
    from .changes import active_decisions, output_form_sha256

    if case["case_id"] != core_table["case_id"]:
        raise ValueError("CORE_CASE_MISMATCH")
    case_id = case["case_id"]
    policy = case["pending_policy"]
    entities = core_table.get("entities", {})
    if issuer_disclosure is None:
        from scripts.eval.core.draft_core import issuer_disclosure
    if isinstance(metrics, dict):
        metrics = metrics["metrics"]
    catalog = {m["key"]: m for m in metrics}
    base_index, out_index = _DocumentIndex(base_doc), _DocumentIndex(output_doc)
    entries, options = [], {}
    unresolved_metrics, stale_hits, unparsed_stale, unexpected_target_values = [], [], [], []
    for row in core_table["metrics"]:
        if row["applicability"] == "not_applicable":
            continue
        key, positions = row["key"], row["positions"]
        uncertain = (row["applicability"] == "unresolved" or row.get("verification_status") == "unresolved"
                     or (row["applicability"] == "applicable" and not _numeric(row.get("expected"))))
        if uncertain or not positions:
            unresolved_metrics.append({"key": key, "applicability": row["applicability"],
                                       "position_count": len(positions), "reason": row.get("reason") or
                                       ("unresolved_ruler" if uncertain else "no_frozen_positions")})
        metric = catalog.get(key, {})
        labels = list(dict.fromkeys(label for label in (
            metric.get("label"), *metric.get("aliases", []),
            *(p["anchor"].get("metric_label") or p["anchor"].get("row_label") for p in positions)
        ) if label))
        if not labels and not positions:
            continue
        target, previous = _periods_for(case, core_table, metric, positions, base_doc)
        args = (labels, metric.get("scope", key.partition(".")[0]), metric.get("unit"), metrics)
        historical = _MetricLookup(base_index, *args, base_doc.get("glossary_terms", {}), issuer_disclosure, entities)
        output = _MetricLookup(out_index, *args, core_table["periods"].get("glossary_terms", {}),
                               issuer_disclosure, entities)
        previous_values = [h["number"] for h in historical.all(previous) if _numeric(h["number"])]
        already_disclosed = bool(historical.all(target))
        original_by_locator = defaultdict(list)
        old_output = None
        observations, unsupported = output.scan(target)
        for position in positions:
            pos_id = position["pos_id"]
            if pos_id in options:
                raise ValueError("CORE_DUPLICATE_POS_ID")
            hits = output.at(position, target)
            if not hits:
                hits = output.uncertain_at(position, unsupported)
            retaining = False
            old_number = position.get("old_number")
            same_position = [old_number] if _numeric(old_number) else []
            if already_disclosed:
                original_hits = historical.at(position, target)
                if len(original_hits) == 1 and _numeric(original_hits[0]["number"]):
                    same_position.append(original_hits[0]["number"])
            prior_values = [*previous_values, *same_position]
            if len(hits) == 1:
                original_by_locator[_encoded(hits[0]["locator"])].extend(same_position)
            if (not hits and previous and row["applicability"] == "not_derivable"
                    and row.get("expected_behavior") in ("retain_old", "either")):
                prior = _historical_position(position, previous)
                if not _numeric(old_number):
                    base_hits = historical.at(prior, previous)
                    old_number = base_hits[0]["number"] if len(base_hits) == 1 else None
                if _numeric(old_number):
                    if old_output is None:
                        old_output = _MetricLookup(out_index, *args, output_doc.get("glossary_terms", {}),
                                                   issuer_disclosure, entities)
                    hits = old_output.at(prior, previous)
                    prior_values = [old_number]
                    retaining = bool(hits)
            options[pos_id] = hits
            entries.append((row, position, prior_values, retaining, output))
        if not uncertain and row["applicability"] == "applicable":
            for hit in [*observations, *unsupported]:
                number = hit["number"]
                if hit.get("issuer_attribution", {}).get("status") == "ambiguous":
                    unparsed_stale.append(_review_hit(key, hit, row["expected"], "ambiguous_financial_subject"))
                    continue
                if number.get("status") == "marker" or numbers.equal_value(row["expected"], number):
                    continue
                if not _numeric(number):
                    unparsed_stale.append(_review_hit(key, hit, row["expected"], "unparsed_target_value"))
                    continue
                prior_values = [*previous_values, *original_by_locator.get(_encoded(hit["locator"]), ())]
                if any(numbers.equal_value(old, number) for old in prior_values):
                    stale_hits.append(_review_hit(key, hit, row["expected"], "previous_value_in_target_period"))
                else:
                    unexpected_target_values.append(_review_hit(key, hit, row["expected"], "unexpected_target_value"))
    assigned = _assign(options)
    active = active_decisions(decisions, case_id)
    equivalent_scan = {}
    verdicts = []
    for row, position, old_values, retaining, output in entries:
        pos_id = position["pos_id"]
        hits, hit = options[pos_id], assigned.get(pos_id)
        if hit:
            code, correct, reason = _judge(row, hit, old_values, policy, retaining)
            form = _output_form(hit)
        elif row.get("verification_status") == "unresolved" or row["applicability"] == "unresolved":
            code, correct, reason = "CORE_UNDECIDED", None, "unresolved_ruler"
            form = [align._norm(_output_form(h)) for h in hits] if hits else output.missing_form(position)
        elif hits:
            code, correct, reason = "CORE_UNDECIDED", None, "ambiguous_location"
            form = [align._norm(_output_form(h)) for h in hits]
        else:
            code, correct, reason = "CORE_MISSING", None, "target_position_missing"
            form = output.missing_form(position)
        digest = output_form_sha256(form)
        record = {"key": row["key"], "pos_id": pos_id, "kind": position["kind"],
                  "anchor": position["anchor"], "verdict": code, "correct": correct, "reason": reason,
                  "applicability": row["applicability"], "verification_status": row.get("verification_status"),
                  "expected_behavior": row.get("expected_behavior"), "basis": _basis(row),
                  "locator": hit["locator"] if hit else None, "actual": _plain_number(hit["number"]) if hit else None,
                  "expected": row.get("expected"), "output_form_sha256": digest, "ignored": False}
        if hit and hit.get("issuer_attribution", {}).get("status") == "ambiguous":
            record["issuer_attribution"] = hit["issuer_attribution"]
        if not hit and hits:
            record["candidates"] = [{"locator": h["locator"], "actual": _plain_number(h["number"])} for h in hits]
        decision = active.get(("pos_id", pos_id, digest))
        if correct is None and reason != "unresolved_ruler" and decision and decision["decision"] in ("equivalent", "fail"):
            record.update(correct=decision["decision"] == "equivalent", ignored=decision["decision"] == "equivalent",
                          review_decision=decision["decision"])
            if "line" in decision:
                record["decision_line"] = decision["line"]
            if record["ignored"] and hit:
                equivalent_scan[row["key"], _encoded(hit["locator"]), digest] = (pos_id, decision)
        verdicts.append(record)
    reviewed_scan, open_scan = [], []
    for evidence in unparsed_stale:
        form = _output_form({**evidence, "number": evidence["actual"]})
        digest = output_form_sha256(form)
        reviewed = equivalent_scan.get((evidence["key"], _encoded(evidence["locator"]), digest))
        if reviewed:
            pos_id, decision = reviewed
            reviewed_scan.append({**evidence, "pos_id": pos_id, "output_form_sha256": digest, "decision": decision})
        else:
            open_scan.append(evidence)
    return {"verdicts": verdicts, "stale_hits": stale_hits, "unparsed_stale": open_scan, "reviewed_scan": reviewed_scan,
            "unexpected_target_values": unexpected_target_values, "unresolved_metrics": unresolved_metrics}
