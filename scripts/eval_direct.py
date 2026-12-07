"""Evaluate one delivered DOCX against labelled original units, a clean standard and frozen item scores.

python scripts/eval_direct.py --baseline base.docx --standard standard.docx --draft tracked.docx
  --truth annotations.jsonl --guard guard.json --delivery-note final-delivery.md --item-scores scores.jsonl --run-id ID --out report.json
"""
import argparse
from collections import Counter, defaultdict
from dataclasses import dataclass
from difflib import SequenceMatcher
from hashlib import sha256
import json
from pathlib import Path
import re
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "python"))
from bondbuddy_file_authoring import direct_units as units
from bondbuddy_file_authoring.check import package, resolve_revisions
from bondbuddy_file_authoring.word_patch import paragraph_text, q, xml
from r0_unit_deletions import bind_native, native_nodes, norm, read_truth, records


def blocks(path, originals=None):
    root = xml(package(path)["word/document.xml"])
    source_nodes = list(native_nodes(root)) if originals is not None else []
    resolve_revisions(root, True)
    result = []
    addresses = {}
    for pos, element in enumerate(root.find(q("body"))):
        if element.tag == q("p"):
            result.append({"kind": "p", "text": paragraph_text(element), "loc": f"docx/p/{pos}"})
            addresses[element] = f"docx/p/{pos}"
        elif element.tag == q("tbl"):
            rows = [["\n".join(paragraph_text(p) for p in cell.findall(q("p"))) for cell in row.findall(q("tc"))]
                    for row in element.findall(q("tr"))]
            result.append({"kind": "t", "rows": rows, "loc": f"docx/t/{pos}"})
            if originals is not None:
                for r, row in enumerate(element.findall(q("tr"))):
                    addresses[row] = f"docx/t/{pos}/r{r}"
                    for c, cell in enumerate(row.findall(q("tc"))):
                        addresses[cell] = f"docx/t/{pos}/{r}/{c}"
    for key, node in source_nodes:
        owner = next((a for a in (node, *node.iterancestors()) if a in addresses), None)
        if owner is not None:
            if node.tag == q("tr"):
                text = " | ".join("\n".join(paragraph_text(p) for p in c.iter(q("p"))) for c in node.findall(q("tc")))
            else:
                text = paragraph_text(node) if node.tag == q("p") else "\n".join(paragraph_text(p) for p in node.iter(q("p")))
            originals[key] = (addresses[owner], text)
    return result


def sentences(text):
    return [text[start:end] for start, end in units.split_sentences(text)]


def paired_text(before, after):
    left, right = sentences(before), sentences(after)
    if left == right:
        return list(zip(left, right))
    pairs = units.align([units.skeleton(t)[0] for t in left], [units.skeleton(t)[0] for t in right], left, right)
    return [(s, right[j] if j is not None else "") for i, s in enumerate(left) for j in [pairs[i]]]


def aligned_slot_values(old, new, old_spans, new_spans):
    """Track original values through insertions without giving two facts the same target."""
    original = [old[a:b] for a, b in old_spans]
    target = [new[a:b] for a, b in new_spans]
    if not original or not target or old == new:
        return original if old == new else [""] * len(original)
    if len(original) == len(target) == 1:
        return target

    def tokens(text, spans):
        visible, positions = [], {}
        end = 0
        for i, (start, stop) in enumerate(spans):
            visible.extend(text[end:start])
            positions[len(visible)] = i
            visible.append((norm(text[start:stop]),))
            end = stop
        visible.extend(text[end:])
        return visible, [None if i in positions else token for i, token in enumerate(visible)], positions

    old_tokens, old_mask, left = tokens(old, old_spans)
    new_tokens, new_mask, right = tokens(new, new_spans)
    if old_mask == new_mask:
        return target  # Identical surrounding text identifies even two swapped amounts.

    def matching_slots(before, after):
        pairs = {}
        for block in SequenceMatcher(None, before, after, autojunk=False).get_matching_blocks():
            for step in range(block.size):
                i, j = block.a + step, block.b + step
                if i in left and j in right:
                    pairs[left[i]] = right[j]
        return pairs

    # Keep unchanged originals first. Their boundaries prevent an inserted first
    # amount in a series from inheriting the original first amount's label.
    pairs = matching_slots(old_tokens, new_tokens)
    context = matching_slots(old_mask, new_mask)
    def gaps(pairs):
        anchors = [(-1, -1), *sorted(pairs.items()), (len(original), len(target))]
        return zip(anchors, anchors[1:])

    for (i0, j0), (i1, j1) in gaps(pairs):
        for i in range(i0 + 1, i1):
            j = context.get(i)
            if j is not None and j0 < j < j1:
                pairs[i] = j
    for (i0, j0), (i1, j1) in gaps(pairs):
        if i1 - i0 == j1 - j0:
            pairs.update(zip(range(i0 + 1, i1), range(j0 + 1, j1)))
    return [target[pairs[i]] if i in pairs else "" for i in range(len(original))]


def paired_blocks(base, other):
    pairs = units.align_elements(base, other)
    # A paragraph retaining only one short sentence may fall below the whole-paragraph similarity floor.
    # Within each unmatched gap, an exact, uniquely shared sentence still identifies that paragraph.
    mapped = [(-1, -1), *((i, j) for i, j in sorted(pairs.items()) if j is not None), (len(base), len(other))]
    for (i0, j0), (i1, j1) in zip(mapped, mapped[1:]):
        if i1 == i0 + 1 or j1 == j0 + 1:
            continue
        indices = defaultdict(set)
        originals = defaultdict(set)
        for doc, lo, hi, index in ((base, i0, i1, originals), (other, j0, j1, indices)):
            for idx in range(lo + 1, hi):
                if doc[idx]["kind"] == "p":
                    for sentence in sentences(doc[idx]["text"]):
                        if norm(sentence):
                            index[norm(sentence)].add(idx)
        candidates = defaultdict(set)
        for s in originals.keys() & indices.keys():
            if len(originals[s]) == len(indices[s]) == 1:
                candidates[next(iter(originals[s]))].update(indices[s])
        matches = [(i, next(iter(js))) for i, js in sorted(candidates.items()) if len(js) == 1]
        if all(a[1] < b[1] for a, b in zip(matches, matches[1:])):
            pairs.update(matches)
    return pairs


def axis_pairs(old, new):
    if len(old) == len(new) and all(norm(a) == norm(b) for a, b in zip(old, new)):
        return dict(enumerate(range(len(old))))
    return units.align_elements([("p", s) for s in old], [("p", s) for s in new])


def descendants(parent, unit):
    if unit == parent or unit.startswith((parent + "/", parent + "#")):
        return True
    if re.fullmatch(r".+#s\d+", parent):
        return bool(re.fullmatch(re.escape(parent) + r"[ant]\d+", unit))
    row = re.fullmatch(r"(docx/t/\d+)/r(\d+)", parent)
    return bool(row and unit.startswith(f"{row[1]}/{row[2]}/"))


@dataclass
class Projection:
    before: dict
    after: dict
    deleted: dict
    slot_aliases: dict


SENTENCE_SUFFIX = r"#s\d+(?:[ant]\d+)?"
CELL_PATH = r"docx/t/\d+/\d+/\d+"
CELL_SENTENCE = re.compile(CELL_PATH + SENTENCE_SUFFIX)


def project(base, other, sentence_cells=()):
    before, after, deleted, slot_aliases = {}, {}, {}, {}
    pairs = paired_blocks(base, other)
    mapped = [(i, j) for i, j in sorted(pairs.items()) if j is not None]
    next_j = {i: k for (i, _), (_, k) in zip(mapped, [*mapped[1:], (len(base), len(other))])}

    def structural(loc, kind, text):
        deleted[loc] = {"unit": loc, "kind": kind, "text": text}

    def leaf(loc, b, a, kind, detect=True):
        before[loc], after[loc] = b, a
        needs_sentences = kind == "paragraph" or loc in sentence_cells
        if kind == "cell":
            cell_slots = units.skeleton(b)[1]
            new_slots = units.skeleton(a)[1]
            values = aligned_slot_values(b, a, [(s["start"], s["end"]) for s in cell_slots],
                                         [(s["start"], s["end"]) for s in new_slots])
            for slot, value in zip(cell_slots, values):
                uid = f"{loc}#n{slot['idx']}"
                before[uid], after[uid] = slot["value"], value
            periods = units.period_spans(b)
            values = aligned_slot_values(b, a, periods, units.period_spans(a))
            for idx, ((start, end), value) in enumerate(zip(periods, values)):
                uid = f"{loc}#t{idx + 1}"
                before[uid], after[uid] = b[start:end], value
        if detect:
            for found in units.deleted_units(b, a, loc=loc, kind=kind):
                uid = found["unit"]
                if found["kind"] == "cell_number":
                    slot = next(s for s in units.skeleton(b)[1] if s["start"] == found["start"])
                    uid = f"{uid}#n{slot['idx']}"
                    before[uid], after[uid] = slot["value"], ""
                deleted[uid] = found
                if CELL_SENTENCE.fullmatch(uid):
                    needs_sentences = True
        if needs_sentences and b:
            # Native table truth uses cell-wide slot numbers. Signed narrative units
            # use sentence-local numbers. Only identical source spans are aliases.
            flat_slots = {}
            if kind == "cell":
                for code, slot_kind in (("n", "narrative_number"), ("t", "period_expr")):
                    for start, end, uid in source_slots(loc, b, slot_kind):
                        flat_slots[code, start, end] = uid
            for n, ((offset, _), (old, new)) in enumerate(zip(units.split_sentences(b), paired_text(b, a)), 1):
                section = f"{loc}#s{n}"
                before[section], after[section] = old, new
                periods = units.period_spans(old)
                values = aligned_slot_values(old, new, periods, units.period_spans(new))
                for idx, ((start, end), value) in enumerate(zip(periods, values)):
                    uid = f"{section}t{idx + 1}"
                    before[uid] = old[start:end]
                    after[uid] = value
                    flat = flat_slots.get(("t", offset + start, offset + end))
                    if flat:
                        slot_aliases[flat] = uid
                        after[flat] = after[uid]
                for idx, qualification in enumerate(units.audit_qualifications(old), 1):
                    uid = f"{section}a{idx}"
                    phrase = old[qualification["start"]:qualification["end"]]
                    before[uid] = phrase
                    after[uid] = phrase if phrase in new else ""
                old_slots = units.skeleton(old)[1]
                new_slots = units.skeleton(new)[1]
                values = aligned_slot_values(old, new, [(s["start"], s["end"]) for s in old_slots],
                                             [(s["start"], s["end"]) for s in new_slots])
                for s, value in zip(old_slots, values):
                    slot_id = f"{section}n{s['idx']}"
                    before[slot_id], after[slot_id] = s["value"], value
                    flat = flat_slots.get(("n", offset + s["start"], offset + s["end"]))
                    if flat:
                        slot_aliases[flat] = slot_id
                        after[flat] = after[slot_id]

    for i, block in enumerate(base):
        loc = block["loc"]
        j = pairs.get(i)
        target = other[j] if j is not None else None
        if block["kind"] == "p":
            b, a = block["text"], target["text"] if target else ""
            if target:
                for extra in other[j + 1:next_j[i]]:
                    if extra["kind"] != "p":
                        break
                    a += "\n" + extra["text"]
            if b.strip() and not a.strip():
                structural(loc, "paragraph", b)
            leaf(loc, b, a, "paragraph", loc not in deleted)
            continue
        old_rows, new_rows = block["rows"], target["rows"] if target else []
        flat = lambda rows: "\n".join(" | ".join(row) for row in rows)
        before[loc], after[loc] = flat(old_rows), flat(new_rows)
        if old_rows and not new_rows:
            structural(loc, "table", before[loc])
        row_pairs = axis_pairs([r[0] if r else "" for r in old_rows], [r[0] if r else "" for r in new_rows])
        for r, old in enumerate(old_rows):
            cell_row = f"{loc}/r{r}"
            s = row_pairs.get(r)
            new = new_rows[s] if s is not None else []
            before[cell_row], after[cell_row] = " | ".join(old), " | ".join(new)
            if old and not new and loc not in deleted:
                structural(cell_row, "row", before[cell_row])
            if len(old) == len(new):
                cols = dict(enumerate(range(len(old))))
            elif new_rows:
                cols = axis_pairs(old_rows[0], new_rows[0])
            else:
                cols = {}
            for c, value in enumerate(old):
                k = cols.get(c)
                accepted = new[k] if k is not None and k < len(new) else ""
                leaf(f"{loc}/{r}/{c}", value, accepted, "cell", loc not in deleted and cell_row not in deleted)
    return Projection(before, after, deleted, slot_aliases)


def source_slots(loc, text, kind, *, per_sentence=False):
    """Project the original character ranges into the same unit IDs as project()."""
    sections = ([(f"{loc}#s{i}", a, b) for i, (a, b) in enumerate(units.split_sentences(text), 1)]
                if per_sentence or loc.startswith("docx/p/") else [(loc + "#", 0, len(text))])
    spans = []
    for section, start, end in sections:
        body = text[start:end]
        if kind == "narrative_number":
            spans.extend((start + s["start"], start + s["end"], f"{section}n{s['idx']}")
                         for s in units.skeleton(body)[1])
        else:
            spans.extend((start + a, start + b, f"{section}t{i}")
                         for i, (a, b) in enumerate(units.period_spans(body), 1))
    return spans


def resolve_truth(rows, before):
    labelled, unresolved = {}, []
    conflicting = set()
    sources = defaultdict(list)
    index = defaultdict(list)
    span_cache = {}
    alias_cache, representatives = {}, {}
    for loc, text in before.items():
        # Additional projections must not make an unqualified native annotation
        # ambiguous between two spellings of the same original character range.
        if norm(text) and not CELL_SENTENCE.fullmatch(loc):
            index[norm(text)].append(loc)
    for row in rows:
        loc, original = row["loc"], norm(row["original"])
        if loc and loc not in before:
            unresolved.append(row["id"])
            continue
        if "source_span" in row:
            if before.get(loc) != row["source_container"]:
                unresolved.append(row["id"])
                continue
            key = (loc, row["source_kind"])
            if key not in span_cache:
                span_cache[key] = source_slots(loc, before[loc], row["source_kind"])
            start, end = row["source_span"]
            overlapping = [uid for a, b, uid in span_cache[key] if max(a, start) < min(b, end)]
            if len(overlapping) == 1 and overlapping[0] in before:
                loc, original = overlapping[0], ""
            elif overlapping or row["source_kind"] == "narrative_number":
                unresolved.append(row["id"])
                continue
        if original:
            scoped_cell = bool(loc and CELL_SENTENCE.fullmatch(loc))
            candidates = ([u for u, t in before.items() if descendants(loc, u) and norm(t) == original]
                          if scoped_cell else [u for u in index[original] if not loc or descendants(loc, u)])
            # The same single-sentence paragraph or cell/one-cell row can appear at several granularities.
            deepest = [u for u in candidates if not any(u != v and descendants(u, v) for v in candidates)]
            if not deepest and len(original) >= 2:
                # Some source annotations quote the affected clause rather than the whole sentence.
                containers = [u for u, t in before.items() if (not loc or descendants(loc, u))
                              and (re.search(r"#s\d+$", u) or re.fullmatch(r"docx/t/\d+/\d+/\d+", u))
                              and (scoped_cell or not CELL_SENTENCE.fullmatch(u))
                              and original in norm(t)]
                if len(containers) == 1:
                    section = containers[0]
                    quoted = {s["value"] for s in units.skeleton(row["original"])[1]}
                    slots = [u for u,t in before.items() if u.startswith(section + "n") and t in quoted]
                    deepest = slots if len(slots) == 1 else [section]
            if loc in before and norm(before[loc]) == original:
                pass
            elif len(deepest) == 1:
                loc = deepest[0]
            else:
                loc = ""
        if loc not in before:
            unresolved.append(row["id"])
            continue
        action, expected = row["action"], row["standard"]
        if not action and expected is not None:
            action = "keep" if norm(before[loc]) == norm(expected) else ("update" if norm(expected) else "delete")
        if action not in {"keep", "delete", "update"}:
            unresolved.append(row["id"])
            continue
        # A native cell-wide name and a signed sentence-local name may cover
        # precisely the same original range. Compare actions on that range.
        scoped = re.fullmatch(rf"({CELL_PATH})#s\d+([nt])\d+", loc)
        canonical = loc
        if scoped:
            cell, code = scoped.groups()
            if (cell, code) not in alias_cache:
                kind = "narrative_number" if code == "n" else "period_expr"
                flat = {(a, b): u for a, b, u in source_slots(cell, before[cell], kind)}
                alias_cache[cell, code] = {u: flat[a, b] for a, b, u in
                    source_slots(cell, before[cell], kind, per_sentence=True) if (a, b) in flat}
            canonical = alias_cache[cell, code].get(loc, loc)
        loc = representatives.setdefault(canonical, loc)
        if loc in conflicting:
            unresolved.append(row["id"])
            continue
        if loc in labelled and labelled[loc] != action:
            conflicting.add(loc)
            unresolved.extend([*sources[loc], row["id"]])
            del labelled[loc]
            continue
        labelled[loc] = action
        sources[loc].append(row["id"])
    return labelled, unresolved


COORDINATE = re.compile(rf"(?<![A-Za-z0-9_/])(?:docx/p/\d+(?:{SENTENCE_SUFFIX})?|"
                        rf"{CELL_PATH}(?:{SENTENCE_SUFFIX}|#[nt]\d+|（第 (?P<slot>\d+) 个数）)?|"
                        r"docx/t/\d+(?:/r\d+)?)(?![/#A-Za-z0-9_]|（第)")
REVIEW_GROUPS = {"无据删除（未恢复，请核对）": "unrestored", "已恢复无据删除": "restored",
                 "大幅改写，请核对": "rewrite", "有依据的删除": "verified"}


def delivery_review(note):
    """Read coordinate-bearing manual points and the host block emitted by withUnitReview()."""
    pending, rows = set(), []
    manual = host = False
    group = None
    for line in note.splitlines():
        if line.startswith("## "):
            manual = bool(re.match(r"^##\s+(?:待人工确认|签发前须核实)", line))
        if line == "<!-- bondbuddy:unit-deletions:start -->":
            host, group = True, None
        elif line == "<!-- bondbuddy:unit-deletions:end -->":
            host = False
        elif host and line.startswith("### "):
            group = REVIEW_GROUPS.get(line[4:].strip())
        elif host and group and line.startswith("- "):
            fields = line[2:].split(" · ")
            match = COORDINATE.fullmatch(fields[0])
            if not match:
                continue
            loc = review_coordinate(match)
            basis = next((name for label, name in (("模型理由，宿主只按 v1.6 核实", "model_reason"),
                         ("到期日（expired）", "expired"), ("移出报告期（period_window）", "period_window"))
                         if any(f.startswith(label) for f in fields[2:])), None)
            rows.append({"unit_id": loc, "group": group, "basis": basis})
        elif manual and not host:
            pending.update(review_coordinate(m) for m in COORDINATE.finditer(line))
    return rows, pending


def review_coordinate(match):
    if match["slot"]:
        return match[0].partition("（")[0] + "#n" + match["slot"]
    return match[0]


def review_inputs(guard, note):
    final = json.loads(guard.read_text(encoding="utf-8-sig")) if guard else {}
    pending = {r["loc"] for r in final.get("manual_review", []) if r.get("loc")}
    rows = []
    if note:
        body = note.read_bytes()
        ref = final.get("delivery_note")
        if ref and (sha256(body).hexdigest() != ref["sha256"] or len(body) != ref["byte_size"]):
            raise ValueError("Final delivery note does not match the saved product summary")
        rows, notes = delivery_review(body.decode("utf-8-sig"))
        pending.update(notes)
    elif final.get("delivery_note") and "unit_deletion_review" not in final:
        raise ValueError("Pass --delivery-note to evaluate the review attached to this product summary")
    for row in final.get("unit_deletion_review", []):
        loc = row["unit_id"]
        if row.get("kind") == "cell_number" and row.get("slot_idx") is not None:
            loc += "#n" + str(row["slot_idx"])
        rows.append(dict(row, unit_id=loc))
    return rows, pending


def unsupported_additions(original, standard, made):
    """Test extra amounts/periods inside a kept unit against the corresponding standard unit."""
    if made == original or made == standard:
        return False
    def values(text):
        return (Counter(s["numeric"] for s in units.skeleton(text)[1]),
                Counter(norm(text[a:b]) for a, b in units.period_spans(text)))
    for old, allowed, observed in zip(values(original), values(standard), values(made)):
        if observed.total() > old.total() and observed - (old | allowed):
            return True
    return False


def score(base, standard, made, truth, review, manual_review=()):
    addressed = {r["loc"] for r in truth} | {r["unit_id"] for r in review} | set(manual_review)
    sentence_cells = {u.partition("#")[0] for u in addressed if u and CELL_SENTENCE.fullmatch(u)}
    candidate = project(base, made, sentence_cells)
    sentence_cells.update(u.partition("#")[0] for u in candidate.deleted if CELL_SENTENCE.fullmatch(u))
    target = project(base, standard, sentence_cells)
    labels, unresolved = resolve_truth(truth, candidate.before)
    pending = set(manual_review) | {r["unit_id"] for r in review if r.get("group") != "verified"}
    detail = {}

    def report(metric, loc, text=None):
        detail[metric, loc] = {"metric": metric, "unit": loc, "original": (text or candidate.before.get(loc, ""))[:80]}

    def affected(loc, projection):
        return [u for u in projection.deleted if contains(loc, u) or contains(u, loc)]

    def contains(parent, child):
        return descendants(candidate.slot_aliases.get(parent, parent), candidate.slot_aliases.get(child, child))

    changes_at, lost_periods_at = defaultdict(list), defaultdict(list)
    unassigned_periods = {}
    for uid, old in candidate.before.items():
        slot = re.search(r"(?:#s\d+|#)([nt])\d+$", uid)
        if not slot or uid in candidate.slot_aliases:
            continue
        current = candidate.after[uid]
        if norm(old) == norm(current):
            continue
        index = changes_at
        if not current:
            if slot[1] != "t":
                continue  # Numeric deletions already come from the shared detector.
            parent = uid[:slot.start(1)].removesuffix("#")
            text = candidate.after[parent]
            if not text:
                continue
            if parent not in unassigned_periods:
                # Only a period with no existing source match can cover a potential
                # move. One retained occurrence cannot cover two original facts.
                available = Counter(norm(text[a:b]) for a, b in units.period_spans(text))
                prefix = parent + ("t" if "#" in parent else "#t")
                for n in range(1, len(units.period_spans(candidate.before[parent])) + 1):
                    assigned = candidate.after[f"{prefix}{n}"]
                    if assigned:
                        available[norm(assigned)] -= 1
                unassigned_periods[parent] = available
            available = unassigned_periods[parent]
            if available[norm(old)] > 0:
                available[norm(old)] -= 1
                continue
            index = lost_periods_at
        element = uid.partition("#")[0]
        index[element].append(uid)
        cell = re.fullmatch(r"(docx/t/\d+)/(\d+)/\d+", element)
        if cell:
            index[cell[1]].append(uid)
            index[f"{cell[1]}/r{cell[2]}"].append(uid)
    for loc, action in labels.items():
        missing = affected(loc, candidate)
        element = loc.partition("#")[0]
        for uid in lost_periods_at[element]:
            if contains(loc, uid) and not any(contains(u, uid) for u in missing):
                missing.append(uid)
        if action == "keep":
            for unit in missing:
                hit = candidate.deleted.get(unit)
                report("unsupported_deletions", unit, hit["text"] if hit else candidate.before[unit])
            if not any(contains(u, loc) for u in missing):
                for child in changes_at[element]:
                    if contains(loc, child) and not any(contains(u, child) for u in missing):
                        if missing:
                            report("unsupported_updates", child)
                            continue
                        report("unsupported_updates", loc)
                        break
                if unsupported_additions(candidate.before[loc], target.after[loc], candidate.after[loc]):
                    report("unsupported_updates", loc)
        if action == "delete" and not any(contains(u, loc) for u in missing):
            if not any(contains(unit, loc) for unit in pending):
                report("missed_deletions", loc)
    verified = defaultdict(Counter)
    counted = set()
    for row in review:
        loc, reason = row["unit_id"], row.get("basis")
        key = (candidate.slot_aliases.get(loc, loc), reason)
        if (row.get("group") != "verified" or not reason or key in counted
                or not any(contains(u, loc) for u in affected(loc, candidate))):
            continue
        counted.add(key)
        verified[reason]["total"] += 1
        verified[reason]["correct"] += any(action == "delete" and contains(lab, loc) for lab, action in labels.items())
        report("justified_deletion", loc)
        detail["justified_deletion", loc]["basis"] = reason
    for unit, lost in candidate.deleted.items():
        if any(contains(loc, unit) or contains(unit, loc) for loc in labels):
            continue
        if (unit in candidate.before and unit in target.after and not affected(unit, target)
                and candidate.before[unit] == target.after[unit]):
            report("outside_truth_deletions", unit, lost["text"])
    metrics = {name: sum(k[0] == name for k in detail) for name in
               ("unsupported_deletions", "unsupported_updates", "missed_deletions", "outside_truth_deletions")}
    metrics["justified_precision"] = {r: {"total": c["total"], "correct": c["correct"], "rate": c["correct"]/c["total"]}
                                       for r, c in verified.items()}
    return {"unit_metrics": metrics, "resolved_truth_units": len(labels), "unresolved_truth_ids": unresolved,
            "details": list(detail.values())}


def accuracy(path, run_id):
    rows = [r for r in records(path) if str(r.get("run_id")) == run_id or r.get("sample") == run_id]
    if len(rows) != 810 or len({r["id"] for r in rows}) != 810:
        raise ValueError("The frozen score file must contain exactly 810 distinct facts for this run")
    counts = Counter(r["outcome"] for r in rows)
    return {"correct": counts["correct"], "total": len(rows), "rate": counts["correct"]/len(rows), "outcomes": dict(counts)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for field in ("baseline", "standard", "draft", "truth", "out"):
        parser.add_argument("--" + field, type=Path, required=True)
    parser.add_argument("--guard", type=Path)
    parser.add_argument("--delivery-note", type=Path)
    parser.add_argument("--item-scores", type=Path)
    parser.add_argument("--run-id")
    args = parser.parse_args()
    if args.item_scores and not args.run_id:
        parser.error("--item-scores requires --run-id")
    review, pending = review_inputs(args.guard, args.delivery_note)
    truth = read_truth(args.truth)
    originals = {} if any(r.get("native") for r in truth) else None
    base = blocks(args.baseline, originals)
    report = score(base, blocks(args.standard), blocks(args.draft), bind_native(truth, originals or {}), review, pending)
    report["run_id"] = args.run_id
    report["item_accuracy"] = accuracy(args.item_scores, args.run_id) if args.item_scores else None
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
