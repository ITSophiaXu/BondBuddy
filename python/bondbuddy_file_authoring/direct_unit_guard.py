"""Identify, verify, and selectively restore missing original Word content."""
from dataclasses import replace
from collections import Counter
from functools import lru_cache
import os
import re

from . import direct_units, numfmt
from .check import resolve_revisions
from .direct_worklist import visible
from .finance_ledger import CN_DATE, NUM_DATE, explicit_end
from .locmap import orig_spans
from .period_terms import detect_old, period_window_ok
from .word_patch import q, run_with_text


KINDS = ("sentence", "number", "cell", "cell_number", "row", "audit_qualification")
EXPIRY = re.compile("到期日|到期时间|终止日|届满日")
DELIMITERS = "，,；;。！？!?\n"
PLACEHOLDER = re.compile(r"(?:\[待[^\]]*\]|【待[^】]*】|××|XX|xx|待补充|待更新|待填)")


def effective_mode(checks):
    requested = os.environ.get("BB_DIRECT_UNIT_GUARD", "list_only")
    if requested == "off":
        return "off"
    return "revert" if requested == "revert" and checks.get("UNIT_DELETION") == "revert" else "list_only"


def period_label(text, terms, *, target=False):
    if terms:
        if target:
            terms = replace(terms, old_end=terms.new_end)
        matches = detect_old(text, terms)
        if matches:
            a, b = matches[0]
            return text[a:b]
    return ""


def row_context(table, index, lm, terms):
    """Select column header evidence by original grid column, including spans."""
    header_rows = table["rows"][:min(index, max(1, table["header_rows"]))]
    columns, expiries = {}, set()
    for header_row in header_rows:
        for cell in header_row:
            label = cell["text"].strip()
            accepted = visible(lm.clean.get(cell["loc"])).strip()
            for gc in range(cell["gc"], cell["gc"] + cell["span"]):
                if EXPIRY.search(label):
                    expiries.add(gc)
                if explicit_end(label) or period_label(label, terms) or period_label(accepted, terms, target=True):
                    columns[gc] = (label, accepted)
    return columns, expiries


@lru_cache(maxsize=2048)
def changed_period(old, new, terms):
    if not terms or old == new:
        return False
    def header_periods(text):
        periods = {end for end in (*terms.src, *terms.tgt)
                   if detect_old(text, replace(terms, old_end=end))}
        if date := explicit_end(text):
            periods.add(date)
        return periods
    after = header_periods(new)
    return terms.new_end in after and header_periods(old) != after


def expiry_detail(row, expiries, terms):
    if not terms:
        return None
    dates = []
    for c in row:
        if not expiries.intersection(range(c["gc"], c["gc"] + c["span"])):
            continue
        text = c["text"].strip()
        matches = [*CN_DATE.finditer(text), *NUM_DATE.finditer(text)]
        if len(matches) != 1 or re.search(r"(?:19|20)[0-9]{2}", text[:matches[0].start()] + text[matches[0].end():]):
            return None
        dates.append(explicit_end(text))
    if dates and None not in dates and len(set(dates)) == 1 and dates[0] <= terms.new_end:
        return dates[0].isoformat()
    return None


def inserted_paragraphs(lm, loc, author):
    result = []
    for block in lm.new_after.get(loc, ()):
        if block.tag != q("p"):
            break
        marker = block.find(q("pPr") + "/" + q("rPr") + "/" + q("ins"))
        if marker is None or marker.get(q("author")) != author:
            break
        result.append(block)
    return result


def rewrite_detail(unit, live, following, author, terms):
    if not unit["subjects"]:
        return None
    chunks = []
    for span in orig_spans(live, author):
        if span.kind == "ins" and unit["start"] <= span.start <= unit["end"]:
            if chunks and chunks[-1][0] == span.start:
                chunks[-1][1] += span.text
            else:
                chunks.append([span.start, span.text])
    candidates = [text for _, text in chunks] + [visible(p) for p in following[:1]]
    for text in candidates:
        if set(unit["subjects"]).isdisjoint(direct_units.subjects(text)):
            continue
        has_number = bool(direct_units.skeleton(text, terms)[1])
        if (has_number or period_label(text, terms, target=True)) and (not direct_units.skeleton(unit["text"], terms)[1] or has_number):
            return text
    return None


def _entry(unit, section, basis=None, detail=None, original_period="", period_changed=False):
    return dict(unit_id=unit["unit"], loc=unit["loc"], kind=unit["kind"], section=section,
                original=unit["text"], value=unit.get("value") or (unit["text"] if unit["kind"] == "cell" else ""),
                slot_idx=unit.get("slot_idx"), original_period=original_period,
                **({"audit_status":unit["status"]} if unit["kind"] == "audit_qualification" else {}),
                group="rewrite" if basis == "rewrite" else "verified" if basis else "unrestored",
                basis=basis, basis_detail=detail, restoration=None, period_check=None,
                priority="M" if basis else "H", position_uncertain=False, period_changed_column=period_changed)


def unit_deletion_report(work, content, lm, terms, reasons, nodes):
    author = work.data["revision_author"]
    valid_targets = None
    out = []
    for paragraph in content["paragraphs"]:
        loc, old = paragraph["loc"], paragraph["text"]
        live = lm.tracked[loc]
        current = visible(lm.clean.get(loc))
        if not old.strip() or not current.strip() or current == old:
            continue
        following = inserted_paragraphs(lm, loc, author)
        after = "\n".join([current, *(visible(p) for p in following)])
        for u in direct_units.deleted_units(old, after, loc=loc, ctx=direct_units.UnitContext(terms=terms)):
            text = u["text"]
            basis = detail = None
            evidence = u["value"] if u["kind"] == "audit_qualification" else text
            if terms and period_window_ok(evidence, terms):
                basis, detail = "period_window", evidence
            elif (u["kind"] == "sentence" and not direct_units.missing_audit_qualifications(text, after)
                  and (detail := rewrite_detail(u, live, following, author, terms))):
                basis = "rewrite"
            original_period = u.get("original_period") or period_label(text, terms) or (str(explicit_end(text)) if explicit_end(text) else "")
            out.append((u, _entry(u, paragraph["section"], basis, detail, original_period)))
    for table in content["tables"]:
        tableloc = table["loc"]
        live_table = lm.tracked[tableloc]
        if not any(n.get(q("author")) == author for n in live_table.iter(q("del"), q("moveFrom"))):
            continue
        if tableloc not in lm.clean or not visible(lm.clean[tableloc]).strip():
            continue
        for ri, row in enumerate(table["rows"]):
            if not row:
                continue
            rowloc = f"{tableloc}/r{ri}"
            live_row = lm.resolve(rowloc)
            columns, expiries = row_context(table, ri, lm, terms)
            if direct_units.row_deleted(live_row, author):
                orig = " | ".join(c["text"] for c in row)
                u = dict(unit=rowloc, loc=rowloc, kind="row", text=orig)
                expiry = expiry_detail(row, expiries, terms)
                changed = any(changed_period(o,n,terms) for o,n in columns.values())
                periods = "、".join(dict.fromkeys(o for o,_ in columns.values()))
                out.append((u, _entry(u, table["section"], "expired" if expiry else None, expiry, periods, changed)))
                continue
            for cell in row:
                loc, old = cell["loc"], cell["text"]
                current = visible(lm.clean.get(loc))
                if not old.strip() or old == current:
                    continue
                context = direct_units.UnitContext(terms=terms, row_label=row[0]["text"], table_title=table["caption"])
                old_header, new_header = columns.get(cell["gc"], ("", ""))
                for u in direct_units.deleted_units(old, current, loc=loc, kind="cell", ctx=context):
                    evidence = (old_header if u["kind"] in {"cell","cell_number"} else
                                u["value"] if u["kind"] == "audit_qualification" else u["text"])
                    basis = detail = None
                    if terms and period_window_ok(evidence, terms):
                        basis, detail = "period_window", evidence
                    elif u["kind"] == "cell" and not current.strip() and isinstance(reasons, dict) and loc in reasons:
                        if valid_targets is None:
                            from .locmap import signature
                            valid_targets = {k for k,n in lm.clean.items() if k in nodes and visible(n).strip()
                                             and signature(nodes[k]) != signature(n)}
                        try:
                            work.validate_reason(loc, reasons[loc], old, valid_targets, nodes)
                        except ValueError:
                            pass
                        else:
                            basis, detail = "model_reason", reasons[loc]
                    if u["kind"] == "sentence" and not basis and not direct_units.missing_audit_qualifications(u["text"], current):
                        detail = rewrite_detail(u, lm.tracked[loc], (), author, terms)
                        if detail:
                            basis = "rewrite"
                    orig_period = (old_header if u["kind"] in {"cell","cell_number"} else
                                   u.get("original_period") or period_label(u["text"], terms))
                    out.append((u, _entry(u, table["section"], basis, detail, orig_period, changed_period(old_header,new_header,terms))))
    return out

def _simple(run):
    return all(child.tag in {q("rPr"), q("t"), q("delText"), q("br"), q("tab")} for child in run)


def _selection(span, lo, hi):
    """Split at rejected-view offsets, keeping the style and revision wrapper."""
    run = span.run
    if lo == span.start and hi == span.end:
        return run
    if not _simple(run):
        return None
    left, middle, right = span.text[:lo-span.start], span.text[lo-span.start:hi-span.start], span.text[hi-span.start:]
    if left:
        run.addprevious(run_with_text(run, left, True))
    selected = run_with_text(run, middle, True)
    run.addprevious(selected)
    if right:
        run.addprevious(run_with_text(run, right, True))
    run.getparent().remove(run)
    return selected


def _reject_slice(element, author, lo, hi, allocate_id=None):
    runs = []
    for span in orig_spans(element, author):
        if span.kind == "del" and span.start < hi and lo < span.end:
            if span.run.getparent().tag != q("del") or span.run.getparent().get(q("author")) != author:
                return False
            runs.append((span, max(lo, span.start), min(hi, span.end)))
        elif (span.kind == "ins" and lo <= span.anchor < hi and _placeholder(span.text)
              and span.run.getparent().tag == q("ins") and span.run.getparent().get(q("author")) == author):
            runs.append((span, span.start, span.end))
    if not any(s.kind == "del" for s, _, _ in runs):
        return False
    selected = []
    for span, a, b in runs:
        run = _selection(span, a, b) if span.kind == "del" else span.run
        if run is None:
            return False
        selected.append(run)
    resolve_revisions(element, False, author, only=selected, allocate_id=allocate_id)
    return True


def _placeholder(text):
    text = text.strip()
    return not text or text in numfmt.DASHES or PLACEHOLDER.fullmatch(text) is not None


def _commit_content(element, trial):
    for child in list(element):
        element.remove(child)
    element.extend(list(trial))


def _number_interval(unit, terms):
    """Limit restoration to the missing slot and the clause that carried it."""
    old, new = unit["text"], unit["new"]
    offset = unit["sentence_start"]
    a, b = unit["start"] - offset, unit["end"] - offset
    start, end = a, b
    while start and old[start-1] not in DELIMITERS:
        start -= 1
    while end < len(old) and old[end] not in DELIMITERS:
        end += 1
    label = old[start:a].strip()
    if label and label in new:
        # The subject survived. Restore the value and only the missing suffix.
        suffix = old[b:end]
        candidate = new[new.find(label) + len(label):]
        if suffix and suffix not in candidate:
            b = end
        return offset + a, offset + b
    if len(direct_units.skeleton(old[start:end], terms)[1]) == 1 and not period_label(old[start:end], terms):
        if start and old[start-1] in "，,":
            start -= 1
        elif not start and end < len(old) and old[end] in "，,":
            end += 1
        return offset + start, offset + end
    # The enumeration separator belongs to the missing entry. Word can put it
    # in a different deletion from the amount itself.
    if a and old[a-1] == "、":
        a -= 1
    # Unlabelled shared clauses may also contain correctly updated slots.
    return offset + a, offset + b


def _left_anchor(old_prefix, new_sentence):
    """Use the longest exact, adjacent suffix unique in the paired new sentence."""
    if not old_prefix:
        return None
    ranked = []
    for end, char in enumerate(new_sentence, 1):
        if char != old_prefix[-1]:
            continue
        size = 1
        limit = min(end, len(old_prefix))
        while size < limit and new_sentence[end-size-1] == old_prefix[-size-1]:
            size += 1
        ranked.append((size,end))
    if not ranked:
        return None
    best, end = max(ranked)
    if sum(length == best for length,_ in ranked) != 1 or not any(c.isalnum() for c in old_prefix[-best:]):
        return None
    return end


def _facts(text):
    periods = direct_units.period_spans(text)
    result = Counter([("period",text[a:b]) for a,b in periods]
                     + [("number",slot["value"]) for slot in direct_units.skeleton(text)[1]])
    # An amount must not become a member of an existing list of report dates.
    for (a,b),(c,d) in zip(periods,periods[1:]):
        if re.fullmatch(r"[，,、与及和或到至～—\s]*",text[b:c]):
            result["period_list",text[a:d]] += 1
    return result


def _preserves_projection(before,after,prior=None,updated=None):
    if (prior if prior is not None else _facts(before)) - (updated if updated is not None else _facts(after)):
        return False
    # Two percentages, or a new amount appended immediately after an old
    # currency unit, can still tokenize as separate numbers while reading
    # as a single damaged disclosure.
    glued = re.compile(r"(?:[％%‰]|(?:[百千万亿]+)?元|倍)\s*[-−+]?[0-9０-９]+(?:[.,，．][0-9０-９]+)*")
    return not Counter(glued.findall(after)) - Counter(glued.findall(before))


def _remove_slot_placeholder(element, position, author):
    """Clear a replacement placeholder only when all its characters are newly authored."""
    current = visible(element)
    candidate = PLACEHOLDER.match(current, position)
    marker = candidate[0] if candidate else next((d for d in sorted(numfmt.DASHES, key=len, reverse=True)
                                                  if current.startswith(d, position)), "")
    if not marker:
        return True
    end = position + len(marker)
    touched = [s for s in orig_spans(element, author) if s.kind != "del"
               and s.accepted < end and position < s.accepted + len(s.text)]
    if not touched or any(s.kind != "ins" or s.run.getparent().tag != q("ins")
                          or s.run.getparent().get(q("author")) != author or not _simple(s.run) for s in touched):
        return False
    for span in touched:
        run = span.run
        left = span.text[:max(0, position - span.accepted)]
        right = span.text[max(0, end - span.accepted):]
        if left:
            run.addprevious(run_with_text(run, left))
        if right:
            run.addprevious(run_with_text(run, right))
        resolve_revisions(element, False, author, only=[run])
    return True


def _insert_at(element, position, text, author, patcher):
    visible_runs = [s for s in orig_spans(element, author) if s.kind != "del"]
    span = next((s for s in visible_runs if s.accepted < position <= s.accepted+len(s.text)), None)
    if span is None and visible_runs and position == 0:
        span = visible_runs[0]
    if span is None or not _simple(span.run):
        return False
    run = span.run
    wrappers = [p for p in run.iterancestors() if p.tag in {q("ins"),q("del"),q("moveTo"),q("moveFrom")}]
    if wrappers and (len(wrappers) != 1 or wrappers[0].tag != q("ins") or wrappers[0].get(q("author")) != author):
        return False
    a = position - span.accepted
    if span.text[:a]:
        run.addprevious(run_with_text(run, span.text[:a]))
    addition = run_with_text(run, text)
    run.addprevious(addition if wrappers else patcher.revision_node(addition, "ins"))
    if span.text[a:]:
        run.addprevious(run_with_text(run, span.text[a:]))
    run.getparent().remove(run)
    return True


def _restore_audit(unit, live, author, patcher):
    """Keep the original period attached to its own status in the accepted Word view."""
    from copy import deepcopy
    old, new, phrase = unit["text"], unit["new"], unit["value"]
    start = unit["start"] - unit["sentence_start"]
    current = visible(live)
    if current.count(new) != 1 or not new:
        return None
    facts = direct_units.audit_qualifications(phrase)
    if not any(f["status"] == unit.get("status") for f in facts):
        return None
    accepted_facts = direct_units.audit_qualifications(current)
    present = False
    for fact in facts:
        for kept in accepted_facts:
            if (set(fact["periods"]).intersection(kept["periods"]) and fact["scope"] == kept["scope"]
                    and fact["status"][-2:] == kept["status"][-2:]):
                if fact["status"] != kept["status"]:
                    return None  # Do not publish opposing conclusions about the same source.
                present = True
    trial = deepcopy(live)
    if _reject_slice(trial, author, unit["start"], unit["end"], patcher.allocate_revision_id):
        trial_text = visible(trial)
        # A true in-place restoration adds only the words missing from this
        # disclosure while preserving every character of the accepted text.
        if (trial_text.count(phrase) == 1 and not direct_units.missing_audit_qualifications(phrase, trial_text)
                and len(trial_text) > len(current)):
            at = trial_text.index(phrase)
            suffix = trial_text[at + len(phrase):]
            if current.startswith(trial_text[:at]) and current.endswith(suffix):
                middle = current[at:len(current)-len(suffix)]
                gap = len(phrase) - len(middle)
                split = next((i for i,(a,b) in enumerate(zip(phrase,middle)) if a != b), len(middle))
                if middle and gap > 0 and phrase[split+gap:] == middle[split:]:
                    _commit_content(live, trial)
                    return "in_place"
    # A rewritten source list can keep both sources. Insert the exact old
    # noun phrase at the shared list boundary, before the new dated source.
    prefix = old[:start]
    if present or not new.startswith(prefix) or not re.search(r"以及|及|和|与|、|包括", prefix[-2:]):
        return None
    rest = new[len(prefix):]
    periods = direct_units.period_spans(rest)
    if not periods or periods[0][0] != 0 or rest[:periods[0][1]] in phrase:
        return None
    trial = deepcopy(live)
    position = current.index(new) + len(prefix)
    if _insert_at(trial, position, phrase + "、", author, patcher):
        expected = current[:position] + phrase + "、" + current[position:]
        if visible(trial) == expected and not direct_units.missing_audit_qualifications(phrase, expected):
            _commit_content(live, trial)
            return "reinserted"
    return None


def _restore_text(unit, lm, author, terms, patcher):
    from copy import deepcopy
    live = lm.tracked[unit["loc"]]
    if unit["kind"] == "audit_qualification":
        return _restore_audit(unit, live, author, patcher)
    trial = deepcopy(live)
    lo, hi = unit["start"], unit["end"]
    current = visible(live)
    current_facts = _facts(current)
    if unit["kind"] == "sentence":
        sentence = unit["text"]
        if _reject_slice(trial, author, lo, hi, patcher.allocate_revision_id):
            rebuilt = visible(trial)
            if rebuilt.count(sentence) > current.count(sentence) and _preserves_projection(current,rebuilt,current_facts):
                _commit_content(live, trial)
                return "in_place"
        # A tracked word diff can interleave the deleted sentence with an
        # entirely new disclosure. Restore the exact sentence as an insertion
        # at its unique preceding sentence boundary, leaving the new text intact.
        rejected = "".join(s.text for s in orig_spans(live,author) if s.kind != "ins")
        point = _left_anchor(rejected[:lo],current)
        if point is None or point not in {b for _,b in direct_units.split_sentences(current)}:
            return None
        trial = deepcopy(live)
        expected = current[:point] + sentence + current[point:]
        if _preserves_projection(current,expected,current_facts) and _insert_at(trial,point,sentence,author,patcher) and visible(trial) == expected:
            _commit_content(live,trial)
            return "reinserted"
        return None

    lo, hi = _number_interval(unit, terms)
    start = unit["sentence_start"]
    old, new = unit["text"], unit["new"]
    fragment = old[lo-start:hi-start]
    anchor = _left_anchor(old[:lo-start], new)
    def valid_number(rebuilt):
        facts = _facts(rebuilt)
        key = ("number",unit["value"])
        return facts[key] > current_facts[key] and _preserves_projection(current,rebuilt,current_facts,facts)

    # A local Word deletion with both neighbours in place proves its own anchor,
    # including a deletion at the start of a clause or paragraph.
    spans = list(orig_spans(live, author))
    deleted = [s for s in spans if s.kind == "del" and s.start < hi and s.end > lo]
    bounded = bool(deleted) and all(lo <= s.start and s.end <= hi for s in deleted)
    if _reject_slice(trial, author, lo, hi, patcher.allocate_revision_id):
        rebuilt = visible(trial)
        if anchor is not None and unit["new_start"] is not None:
            point = unit["new_start"] + anchor
            expected = current[:point] + fragment + current[point:]
            if (rebuilt == expected or bounded and fragment in rebuilt) and valid_number(rebuilt):
                _commit_content(live, trial)
                return "in_place"
        elif bounded and fragment in rebuilt and valid_number(rebuilt):
            _commit_content(live, trial)
            return "in_place"
    if anchor is None or unit["new_start"] is None:
        return None
    position = unit["new_start"] + anchor
    for target in [live, *inserted_paragraphs(lm, unit["loc"], author)]:
        length = len(visible(target))
        if position <= length:
            trial = deepcopy(target)
            before = visible(target)
            if _remove_slot_placeholder(trial, position, author) and _insert_at(trial, position, fragment, author, patcher):
                rebuilt = visible(trial)
                # The anchor can be in a following authored paragraph. Compare
                # that paragraph's accepted slots to its own trial projection.
                facts, prior = _facts(rebuilt), _facts(before)
                key = ("number",unit["value"])
                if facts[key] > prior[key] and _preserves_projection(before,rebuilt,prior,facts):
                    _commit_content(target, trial)
                    return "reinserted"
            return None
        position -= length + 1
    return None


def _safe_table_rejection(owner, author):
    """Compare visible cells by identity across structural Word revisions."""
    from copy import deepcopy
    from lxml import etree
    holder = etree.Element(q("body"))
    holder.append(deepcopy(owner))
    marker = "{urn:bondbuddy:projection}cell"
    for i, cell in enumerate(holder.iter(q("tc"))):
        cell.set(marker, str(i))

    def accepted_cells(tree):
        resolve_revisions(tree, True)
        return {cell.get(marker): visible(cell) for cell in tree.iter(q("tc"))}

    current = accepted_cells(deepcopy(holder))
    resolve_revisions(holder, False, author)
    restored = accepted_cells(holder)
    for ident, text in current.items():
        candidate = restored.get(ident, "")
        if text == candidate or _placeholder(text):
            continue
        if text not in candidate or not _preserves_projection(text, candidate):
            return False
    return True


class UnitGuard:
    def __init__(self, mode, work, content, terms, reasons, nodes):
        self.mode = mode
        self.work = work
        self.content = content
        self.terms = terms
        self.reasons = reasons
        self.nodes = nodes
        self.owned = set()
        self.author = work.data["revision_author"]
        self.review = {}
        self.failed = set()
        self.submitted_units = None

    def scan(self, lm, *, retry_units=None):
        if self.mode == "off":
            return []
        hits = unit_deletion_report(self.work, self.content, lm, self.terms, self.reasons, self.nodes)
        if self.submitted_units is None:
            self.submitted_units = frozenset((e["unit_id"], e["slot_idx"]) for _, e in hits)
            if retry_units is not None:
                self.submitted_units = self.submitted_units.intersection(retry_units)
        for _, entry in hits:
            ident = (entry["unit_id"], entry["slot_idx"])
            if (self.mode == "revert" and ident not in self.submitted_units
                    and not entry["basis"] and not entry["period_changed_column"]):
                # Another repair can change which original sentence gets paired.
                # Keep the new finding for review without letting our own edit authorize it.
                entry["position_uncertain"] = True
                self.failed.add(entry["unit_id"])
            self.owned.add(entry["loc"])
            if ident not in self.review or self.review[ident]["group"] != "restored":
                self.review[ident] = entry
        return hits

    def apply(self, lm, patcher):
        hits = self.scan(lm)
        if self.mode != "revert":
            return False
        changed = False
        restored_qualifications = {}
        structural = {}
        # Positions in a later sentence never shift the offsets in an earlier one.
        for unit, entry in reversed(hits):
            if (entry["basis"] or entry["period_changed_column"]
                    or (entry["unit_id"], entry["slot_idx"]) not in self.submitted_units):
                continue
            loc, kind = unit["loc"], unit["kind"]
            method = None
            if kind in {"cell","cell_number","row"}:
                tloc = "/".join(loc.split("/")[:3])
                table = lm.tracked[tloc]
                promote = tloc in structural or any(marker.get(q("author")) == self.author for marker in table.iter(q("cellIns")))
                owner = tloc if promote else loc
                if kind == "cell_number" and not promote:
                    method = _restore_text(unit, lm, self.author, self.terms, patcher)
                else:
                    if owner not in structural:
                        node = lm.resolve(owner)
                        structural[owner] = _safe_table_rejection(node, self.author)
                        if structural[owner]:
                            resolve_revisions(node, False, self.author)
                    if structural[owner]:
                        method = "table" if promote else "in_place"
            elif kind == "audit_qualification":
                # One Word deletion can cover both an audit and a review conclusion.
                phrase = (loc, unit["start"], unit["end"], unit["value"])
                method = restored_qualifications.get(phrase)
                if not method:
                    method = _restore_audit(unit, lm.tracked[loc], self.author, patcher)
                    if method:
                        restored_qualifications[phrase] = method
            else:
                method = _restore_text(unit, lm, self.author, self.terms, patcher)
            if method:
                entry.update(group="restored", restoration=method)
                if kind == "number" and entry["original_period"] and period_label(unit["new"], self.terms, target=True):
                    lo, hi = _number_interval(unit, self.terms)
                    frag = unit["text"][lo-unit["sentence_start"]:hi-unit["sentence_start"]]
                    if not direct_units.period_spans(frag, self.terms):
                        entry["period_check"] = f"期间待核：该数为原稿{entry['original_period']}的数"
                changed = True
            else:
                entry["position_uncertain"] = True
            self.review[entry["unit_id"], entry["slot_idx"]] = entry
        return changed

    def finish(self, lm, report):
        if self.mode == "revert" and lm is not None:
            final_hits = self.scan(lm)
            final_ids = {(e["unit_id"], e["slot_idx"]) for _,e in final_hits}
            for _, entry in final_hits:
                if not entry["basis"]:
                    if not entry["period_changed_column"]:
                        entry["position_uncertain"] = True
                        self.failed.add(entry["unit_id"])
                    self.review[entry["unit_id"], entry["slot_idx"]] = entry
            # Re-pairing after another edit may remove a hit. Only the exact
            # restored source sentence proves that its own numeric slot returned.
            for ident, entry in self.review.items():
                if ident in final_ids or not entry["position_uncertain"] or entry["group"] != "unrestored":
                    continue
                sentence_id = re.sub(r"n\d+$","",entry["unit_id"])
                donor = self.review.get((sentence_id,None))
                accepted = visible(lm.clean.get(entry["loc"]))
                if ((self.submitted_units is None or ident in self.submitted_units)
                        and entry["kind"] == "number" and donor and donor["kind"] == "sentence" and donor["restoration"]
                        and donor["original"] == entry["original"] and entry["original"] in accepted):
                    entry.update(group="restored",restoration=donor["restoration"],position_uncertain=False)
                else:
                    self.failed.add(entry["unit_id"])
        rows = list(self.review.values())
        counts = dict(mode=self.mode, detected=dict.fromkeys(KINDS, 0), justified=dict.fromkeys(("period_window","expired","v16_reason"),0),
                      treated_as_rewrite=0, unjustified=0,
                      repair=dict(restored_in_place=0, reinserted=0, not_restored=dict(period_changed_column=0,position_uncertain=0),
                                  period_check=0),
                      keep=dict(model_keep_no_material=sum(d.get("disposition") in {"keep_no_material", "no_material"}
                                  and bool(self.work.items.get(k, {}).get("priority")) for k,d in self.work.state.items())))
        restored = []
        for entry in rows:
            counts["detected"][entry["kind"]] += 1
            if entry["group"] == "verified":
                basis = entry["basis"]
                counts["justified"]["v16_reason" if basis == "model_reason" else basis] += 1
            elif entry["group"] == "rewrite":
                counts["treated_as_rewrite"] += 1
            else:
                counts["unjustified"] += 1
            if entry["restoration"]:
                method = entry["restoration"]
                counts["repair"]["reinserted" if method == "reinserted" else "restored_in_place"] += 1
                counts["repair"]["period_check"] += bool(entry["period_check"])
                restored.append(dict(unit_id=entry["unit_id"], slot_idx=entry["slot_idx"], excerpt=entry["original"][:80], method=method))
            elif self.mode == "revert" and entry["group"] == "unrestored":
                reason = "period_changed_column" if entry["period_changed_column"] else "position_uncertain"
                counts["repair"]["not_restored"][reason] += 1
        report.update(unit_deletions=counts, unit_deletion_review=rows, reverted_unit_deletions=restored)
