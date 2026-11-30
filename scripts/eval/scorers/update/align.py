"""Pair two current-text Word documents and describe their observable differences.

Both ruler construction and scoring call compare_documents. Observations include
unchanged items; their identity is expressed in the coordinate system of the
historical document, independently of the expected or observed operation.
"""

from bisect import bisect_left
from collections import defaultdict, deque
from difflib import SequenceMatcher
import json
import re
import unicodedata

from . import docx_format, numbers, periods


SECTION_THRESHOLD = 0.60
PARAGRAPH_THRESHOLD = 0.60
TABLE_THRESHOLD = 0.80
SENTENCES = re.compile(r"[^。！？；;!?\n]+(?:[。！？；;!?]+|(?=\n|$))")


def _norm(text):
    return "".join(unicodedata.normalize("NFKC", str(text or "")).split())


def _json(obj):
    return json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


def mask_text(text, *, glossary_terms=None):
    """Mask complete raw spans before NFKC, including the unit belonging to a number."""
    return _masked(text, glossary_terms, {})


def _masked(text, glossary_terms, names):
    date_spans = periods.scan_periods(text, glossary_terms=glossary_terms)
    spans = [(part["start"], part["end"], "<期>") for part in date_spans]
    for hit in _narrative_tokens(text, glossary_terms, names):
        if hit["number"]["status"] == "value":
            spans.append((hit["start"], hit["end"], "<数>"))
    cursor, parts = 0, []
    for start, end, label in sorted(spans):
        if start >= cursor:
            parts.extend((text[cursor:start], label))
            cursor = end
    parts.append(text[cursor:])
    return _norm("".join(parts))


def slot_key(dimension, kind, anchor):
    """Identity for joining observations, without display-only hints or a right-hand value."""
    slot = {k: v for k, v in anchor.items() if k != "quote_hint"}
    if "column" in slot:
        col = slot["column"]
        if col.get("period"):
            slot["column"] = {"period": col["period"]}
        else:
            slot["column"] = {"header": _norm(col.get("header", ""))}
    return _json([dimension, kind, slot])


def _pairs(left, right, threshold):
    """Sequence matches first, then one-to-one similar leftovers with an order tie-break."""
    if left == right:
        return {i: i for i in range(len(left))}
    matches = {}
    for a, b, length in SequenceMatcher(None, left, right, autojunk=False).get_matching_blocks():
        matches.update((a + offset, b + offset) for offset in range(length))
    available = set(range(len(right))) - set(matches.values())
    old_free = set(range(len(left))) - matches.keys()
    # Exact moves matter for sections and for reordered table captions.
    by_label = defaultdict(deque)
    for j in sorted(available):
        by_label[right[j]].append(j)
    for i in sorted(old_free):
        if by_label[left[i]]:
            j = by_label[left[i]].popleft()
            matches[i] = j
            available.remove(j)
    if threshold >= 1 or not available:
        return matches
    old_free -= matches.keys()
    candidates = []
    for j in sorted(available):
        matcher = SequenceMatcher(None, "", right[j], autojunk=False)
        for i in old_free:
            if not left[i] or not right[j]:
                continue
            matcher.set_seq1(left[i])
            if matcher.real_quick_ratio() < threshold or matcher.quick_ratio() < threshold:
                continue
            ratio = matcher.ratio()
            if ratio >= threshold:
                candidates.append((-ratio, abs(i - j), i, j))
    for _, _, i, j in sorted(candidates):
        if i not in matches and j in available:
            matches[i] = j
            available.remove(j)
    return matches


def _steps(left, right, matches):
    for i, original in enumerate(left):
        j = matches.get(i)
        yield original, right[j] if j is not None else None
    used = set(matches.values())
    for j, current in enumerate(right):
        if j not in used:
            yield None, current


def _anchor(story, section, **fields):
    result = {"section": list(section)}
    if story != "body":
        result["story"] = story
    result.update((key, value) for key, value in fields.items() if value is not None)
    return result


def _location(block, start=None, end=None):
    if block is None:
        return None
    loc = dict(block.get("locator") or {})
    if start is not None:
        loc.update(start=start, end=end)
    return loc


def _observation(dimension, kind, anchor, old, new, old_locator, new_locator, *, same=None, reference=None):
    if old is None:
        actual = "added"
    elif new is None:
        actual = "deleted"
    elif (old == new if same is None else same):
        actual = "unchanged"
    else:
        actual = "changed"
    item = dict(dimension=dimension, kind=kind, anchor=anchor, actual=actual, old=old, new=new,
                old_locator=old_locator, new_locator=new_locator)
    if reference is not None:
        item["reference"] = reference
    return item


def _num_value(token):
    if token is None:
        return None
    status = token["status"]
    if status == "value":
        result = {"value": format(token["value"], "f"), "decimal_places": token["decimal_places"]}
        if token.get("unit"):
            result["unit"] = token["unit"]
        return result
    if status == "blank":
        return {"blank": True}
    return {("marker" if status == "marker" else "unsupported"): token["raw"]}


def _num_equal(old, new):
    if old is None or new is None or "value" not in old or "value" not in new:
        return old == new
    return numbers.equal_value(old, new)


def _period_value(part):
    if part is None:
        return None
    return {"period": part["period"]} if part.get("period") else {"unresolved_period": _norm(part["raw"])}


def _sentences(text):
    return [(match.start(), match.end(), match.group()) for match in SENTENCES.finditer(text)]


def _label(text):
    value = _norm(text).strip("：:")
    value = re.sub(r"^(?:(?:其中|加|减)[:：])+", "", value)
    return re.sub(r"\((?:单位[:：]?)?(?:%|元|万元|亿元|倍|人民币元)\)$", "", value)


def _metric_names(metrics):
    names = {}
    for metric in metrics:
        for name in [metric.get("label"), *metric.get("aliases", [])]:
            if name:
                names.setdefault(_label(name), metric)
    return names


def _scope(text):
    parent = "母公司" in text or "公司本部" in text
    consolidated = "合并" in text
    if parent and not consolidated:
        return "parent"
    if consolidated and not parent:
        return "consolidated"
    return None


def _block_scope(title, section):
    return next((owner for text in [title, *reversed(section)] if (owner := _scope(text))), None)


def _metric_unit(label, names):
    metric = names.get(_label(label), {})
    if metric.get("unit"):
        return metric["unit"]
    if any(term in label for term in ("流动比率", "速动比率", "倍数")):
        return "TIMES"
    if "%" in label or "％" in label or any(term in label for term in ("负债率", "毛利率", "占比", "的比例")):
        return "PERCENT"
    return None


def _narrative_mentions(sentence, names):
    """Keep whole metric names and map normalized spelling back to the original offsets."""
    if not names:
        return []
    folded = unicodedata.normalize("NFKC", sentence)
    offsets = None
    if len(folded) != len(sentence) or any(c.isspace() for c in folded):
        chars, offsets = [], []
        for i, original in enumerate(sentence):
            part = _norm(original)
            chars.append(part)
            offsets.extend([i] * len(part))
        folded = "".join(chars)
    spans = set()
    for label in names:
        for match in re.finditer(re.escape(label), folded):
            start, end = match.span()
            # A caller may search only for 净利润. A qualified attribution is a
            # distinct account even when the caller did not pass the full metric set.
            if label == "净利润":
                qualifier = re.search(r"(?:归属(?:于)?(?:母公司|上市公司)(?:所有者|股东)的?|归母)$", folded[:start])
                if qualifier:
                    start = qualifier.start()
            full_label = folded[start:end]
            if offsets is not None:
                start, end = offsets[start], offsets[end - 1] + 1
            spans.add((start, end, full_label))
    mentions = []
    previous_end = 0
    for start, end, label in sorted(spans, key=lambda span: (span[0], -span[1])):
        if start >= previous_end:
            mentions.append((start, end, label, previous_end))
            previous_end = end
    return mentions


def _narrative_scope(sentence, mention, number_start):
    start, end, label, previous_end = mention
    # Limit scope words to this metric's own clause. Terms inside the metric
    # name (such as 母公司 in attributable profit) describe the account.
    prefix = sentence[previous_end:start]
    before_label = re.split(r"[,，、；;]", prefix)[-1]
    after_label = re.split(r"[,，、；;]", sentence[end:number_start], maxsplit=1)[0]
    qualified_label = re.match(r"^(?:合并|母公司|公司本部)", label)
    context = before_label + (qualified_label[0] if qualified_label else "") + after_label
    owners = re.findall(r"母公司|公司本部|合并", context)
    if not owners and previous_end == 0:
        # A leading scope declaration may be separated from the first account by a date.
        owners = re.findall(r"(母公司|公司本部|合并)(?:口径|层面|报表)", prefix)
    identified = {"consolidated" if word == "合并" else "parent" for word in owners}
    if len(identified) > 1:
        return "ambiguous"
    return next(iter(identified), None)


def _narrative_tokens(text, glossary, names, unit=None, *, section=()):
    """Bind reported values to explicit periods and metric labels in their own sentence."""
    result = []
    section_owner = _block_scope("", section) or "consolidated"
    for offset, _, sentence in _sentences(text):
        date_spans = periods.scan_periods(sentence, glossary_terms=glossary)
        parsed = [n for n in numbers.scan_numbers(sentence, context="narrative")
                  if n["status"] in ("value", "marker", "unsupported")
                  and not any(p["start"] < n["end"] and n["start"] < p["end"] for p in date_spans)]
        labels = _narrative_mentions(sentence, names)
        series = re.search(r"分别(?:为|是)|依次(?:为|是)", sentence)
        series_values = [n for n in parsed if series is not None and n["start"] >= series.end()]
        series_dates = [p for p in date_spans if series is not None and p["end"] <= series.start()]
        bound_dates = {}
        if series_values and len(series_values) == len(series_dates):
            bound_dates = {n["start"]: p for n, p in zip(series_values, series_dates)}
        for number in parsed:
            matched = next((entry for entry in reversed(labels) if entry[1] <= number["start"]), None)
            label = matched[2] if matched else ""
            if matched:
                # Another predicate in a later clause introduces its own subject.
                # A series of amounts with a shared unit contains no such predicate.
                between = sentence[matched[1]:number["start"]]
                if re.search(r"[，,；;、][^，,；;、]*[\u3400-\u9fff](?:分别)?(?:为|是|达|约为|计)", between):
                    label = ""
            if not label and not number.get("unit") and number["status"] == "value":
                continue
            if not number.get("unit") and re.match(r"\s*[页名项号条年月日家人份处]", sentence[number["end"]:]):
                continue
            date = bound_dates.get(number["start"])
            if date is None:
                before = [p for p in date_spans if p["end"] <= number["start"]]
                date = before[-1] if before else (date_spans[0] if len(date_spans) == 1 else None)
            resolved = number
            if label and not number.get("unit"):
                resolved = dict(number, unit=_metric_unit(label, names) or unit)
            owner = _narrative_scope(sentence, matched, number["start"]) if label else None
            result.append({"number": resolved, "label": label, "scope": owner or section_owner,
                           "period": date.get("period") if date else None,
                           "start": offset + number["start"], "end": offset + number["end"],
                           "sentence": sentence})
    return result


def _narrative_pairs(before, after):
    # Match the same metric and period before attempting a value match. Several
    # occurrences of an identical value or label are consumed in document order.
    matches = {}
    used = set()
    def consume(make_key):
        slots = defaultdict(deque)
        for j, row in enumerate(after):
            key = make_key(row)
            if j not in used and key is not None:
                slots[key].append(j)
        for i, row in enumerate(before):
            key = make_key(row)
            if i not in matches and key is not None and slots[key]:
                j = slots[key].popleft()
                matches[i] = j
                used.add(j)
    consume(lambda r: (r["scope"], r["label"], _json(r["period"])) if r["period"] else None)
    consume(lambda r: (r["scope"], r["label"], _json(_num_value(r["number"]))) if not r["period"] else None)
    consume(lambda r: (r["scope"], r["label"]) if not r["period"] else None)
    return matches


def _paragraph_items(old, new, anchor, glossary, names):
    old_loc, new_loc = _location(old), _location(new)
    before, after = (old or {}).get("text", ""), (new or {}).get("text", "")
    role = (old or new).get("role")
    if old and new:
        a, b = old["format"], new["format"]
        yield _observation("format", "paragraph_format", anchor, a, b, old_loc, new_loc,
                           same=a == b or docx_format.equivalent("paragraph_format", a, b))
    if role in ("heading", "toc", "formula_note"):
        return
    a_sent = [(s, e, t) for s, e, t in _sentences(before) if len(_norm(t).rstrip("。；;!?！？")) >= 8]
    b_sent = [(s, e, t) for s, e, t in _sentences(after) if len(_norm(t).rstrip("。；;!?！？")) >= 8]
    a_keys = [_masked(s[2], glossary, names) for s in a_sent]
    b_keys = [_masked(s[2], glossary, names) for s in b_sent]
    seq = SequenceMatcher(None, a_keys, b_keys, autojunk=False)
    pair = {}
    for op, i, i2, j, j2 in seq.get_opcodes():
        if op in ("equal", "replace"):
            pair.update(zip(range(i, i2), range(j, j2)))
    reverse = {j: i for i, j in pair.items()}
    for i, j in [(i, pair.get(i)) for i in range(len(a_sent))] + [
            (None, j) for j in range(len(b_sent)) if j not in reverse]:
        attributes = dict(anchor)
        if i is not None:
            attributes["sentence_ordinal"] = i + 1
        elif old:
            previous = max((k for k in reverse if k < j), default=None)
            start = previous + 1 if previous is not None else 0
            attributes.update(after_sentence=(reverse[previous] + 1 if previous is not None else 0),
                              insertion_ordinal=sum(k not in reverse for k in range(start, j + 1)))
        else:
            attributes["sentence_ordinal"] = j + 1
        a = {"text_masked": a_keys[i]} if i is not None else None
        b = {"text_masked": b_keys[j]} if j is not None else None
        yield _observation("text", "sentence", attributes, a, b,
                           _location(old, *a_sent[i][:2]) if i is not None else None,
                           _location(new, *b_sent[j][:2]) if j is not None else None)
    a_dates = periods.scan_periods(before, glossary_terms=glossary)
    b_dates = periods.scan_periods(after, glossary_terms=glossary)
    for ordinal in range(max(len(a_dates), len(b_dates))):
        a = a_dates[ordinal] if ordinal < len(a_dates) else None
        b = b_dates[ordinal] if ordinal < len(b_dates) else None
        yield _observation("number", "period_expr", {**anchor, "ordinal": ordinal + 1},
                           _period_value(a), _period_value(b),
                           _location(old, a["start"], a["end"]) if a else None,
                           _location(new, b["start"], b["end"]) if b else None)
    a_num = _narrative_tokens(before, glossary, names, section=(old or {}).get("section", ()))
    b_num = _narrative_tokens(after, glossary, names, section=(new or {}).get("section", ()))
    occurrences = defaultdict(int)
    for a, b in _steps(a_num, b_num, _narrative_pairs(a_num, b_num)):
        record = a or b
        identity = (record["label"], _json(record["period"]))
        occurrences[identity] += 1
        fields = {**anchor, "ordinal": occurrences[identity]}
        if record["label"]:
            fields["metric_label"] = record["label"]
        if record["period"]:
            fields["period"] = record["period"]
        av, bv = _num_value(a["number"]) if a else None, _num_value(b["number"]) if b else None
        yield _observation("number", "narrative_number", fields, av, bv,
                           _location(old, a["start"], a["end"]) if a else None,
                           _location(new, b["start"], b["end"]) if b else None, same=_num_equal(av, bv))


def _column_spec(column):
    return {"period": column.get("period"), "header": column.get("header", "")}


def _column_key(column):
    return _json(column["period"]) if column.get("period") else _norm(column.get("header"))


def _column_anchors(columns):
    occurrences = defaultdict(int)
    anchors = []
    for column in columns:
        key = _column_key(column)
        occurrences[key] += 1
        spec = {"column": _column_spec(column)}
        if occurrences[key] > 1:
            spec["column_occurrence"] = occurrences[key]
        anchors.append(spec)
    return anchors


def _cells(row):
    return {cell["col_start"]: cell for cell in (row or {}).get("cells", [])}


def _table_anchor(old, new, section):
    table = old or new
    return _anchor(table["story"], section, table_caption=table["caption"], table_ordinal=table["ordinal"])


def _table_shape(table):
    if table is None:
        return None
    rows = [r for r in table["rows"] if not r["is_header"]]
    return {"nonempty": any(c["text"].strip() for r in rows for c in r["cells"]),
            "row_labels": [_label(r["label"]) for r in rows]}


def table_shape_preserved(old, new):
    """Keep every original row, including duplicate labels, in relative order."""
    if not old or not new or not new["nonempty"]:
        return False
    available = iter(new["row_labels"])
    return all(any(current == required for current in available) for required in old["row_labels"])


def _value_cell(cell, column, table, row_label, names):
    if cell is None:
        return None
    metric_unit = _metric_unit(row_label, names)
    # A paragraph saying "amounts in ten thousand yuan" supplies a currency
    # default for amounts only. An explicit row/column unit still applies to
    # the observation even when it contradicts the expected metric.
    row_unit = numbers.unit_from_text(row_label) if re.search(r"[（(%％]", row_label) else None
    declared = row_unit or column.get("unit")
    if not declared and metric_unit in ("TIMES", "PERCENT"):
        declared = metric_unit
    unit = declared or cell.get("unit") or table.get("unit") or metric_unit
    return numbers.parse_number(cell["text"], context="cell", unit=unit)


def _nearest_column(j, column_map, old_cols, new_cols):
    choices = [(abs(k - j), k, i) for i, k in column_map.items()
               if old_cols[i].get("period") and new_cols[k].get("period")]
    return min(choices)[2] if choices else None


def _table_items(old, new, section, glossary, names):
    base_anchor = _table_anchor(old, new, section)
    old_loc, new_loc = _location(old), _location(new)
    old_shape, new_shape = _table_shape(old), _table_shape(new)
    yield _observation("structure", "table_shape", base_anchor, old_shape, new_shape, old_loc, new_loc,
                       same=old_shape == new_shape or table_shape_preserved(old_shape, new_shape))
    left_columns = (old or {}).get("columns", [])
    right_columns = (new or {}).get("columns", [])
    old_column_anchors, new_column_anchors = _column_anchors(left_columns), _column_anchors(right_columns)
    column_map = _pairs([_column_key(c) for c in left_columns], [_column_key(c) for c in right_columns], 1)
    inverse = {j: i for i, j in column_map.items()}
    col_steps = [(i, column_map.get(i)) for i in range(len(left_columns))]
    col_steps.extend((None, j) for j in range(len(right_columns)) if j not in inverse)
    period_changed = False
    for i, j in col_steps:
        a = left_columns[i] if i is not None else None
        b = right_columns[j] if j is not None else None
        col = a or b
        if not col.get("period"):
            continue
        period_changed |= a is None or b is None
        anchor = {**base_anchor, **(old_column_anchors[i] if a else new_column_anchors[j])}
        yield _observation("structure", "period_column", anchor,
                           {"period": a["period"]} if a else None, {"period": b["period"]} if b else None,
                           old_loc if a else None, new_loc if b else None)
        if j is not None and i is None:
            neighbor = _nearest_column(j, column_map, left_columns, right_columns)
            ref = left_columns[neighbor]["format"] if neighbor is not None else None
            yield _observation("format", "new_column_format", anchor, None, b["format"], None, new_loc,
                               reference=ref)
    if old and new:
        av, bv = old["format"], new["format"]
        yield _observation("format", "table_format", base_anchor, av, bv, old_loc, new_loc,
                           same=av == bv or docx_format.equivalent("table_format", av, bv,
                                                                   period_columns_changed=period_changed))
    a_rows = [r for r in (old or {}).get("rows", []) if not r["is_header"]]
    b_rows = [r for r in (new or {}).get("rows", []) if not r["is_header"]]
    row_map = _pairs([_label(r["label"]) for r in a_rows], [_label(r["label"]) for r in b_rows], 1)
    repeated = defaultdict(int)
    for a_row, b_row in _steps(a_rows, b_rows, row_map):
        row = a_row or b_row
        label = row["label"]
        row_anchor = {**base_anchor, "row_label": label}
        repeated[_label(label)] += 1
        if repeated[_label(label)] > 1:
            row_anchor["row_occurrence"] = repeated[_label(label)]
        old_cells, new_cells = _cells(a_row), _cells(b_row)
        row_old_loc = _location(next(iter(old_cells.values()), None))
        row_new_loc = _location(next(iter(new_cells.values()), None))
        yield _observation("structure", "table_row", row_anchor,
                           {"label": _label(a_row["label"])} if a_row else None,
                           {"label": _label(b_row["label"])} if b_row else None, row_old_loc, row_new_loc)
        for i, j in col_steps:
            if i == 0 or j == 0:
                continue
            a_col = left_columns[i] if i is not None else {}
            b_col = right_columns[j] if j is not None else {}
            a_cell, b_cell = old_cells.get(i), new_cells.get(j)
            if a_cell is None and b_cell is None:
                continue
            anchor = {**row_anchor, **(old_column_anchors[i] if a_col else new_column_anchors[j])}
            a_txt, b_txt = (a_cell or {}).get("text", ""), (b_cell or {}).get("text", "")
            a_loc, b_loc = _location(a_cell), _location(b_cell)
            # Periods also occur in glossary values, outside financial period columns.
            a_dates = periods.scan_periods(a_txt, glossary_terms=glossary)
            b_dates = periods.scan_periods(b_txt, glossary_terms=glossary)
            if not (a_col or b_col).get("period"):
                for d in range(max(len(a_dates), len(b_dates))):
                    av = _period_value(a_dates[d]) if d < len(a_dates) else None
                    bv = _period_value(b_dates[d]) if d < len(b_dates) else None
                    yield _observation("number", "period_expr", {**anchor, "ordinal": d + 1}, av, bv, a_loc, b_loc)
            a_token = _value_cell(a_cell, a_col, old, label, names)
            b_token = _value_cell(b_cell, b_col, new, label, names)
            if not any(t and t["status"] in ("value", "marker") for t in (a_token, b_token)):
                continue
            av, bv = _num_value(a_token), _num_value(b_token)
            yield _observation("number", "table_cell", anchor, av, bv, a_loc, b_loc, same=_num_equal(av, bv))
            if a_cell and b_cell and a_col.get("period") and b_col.get("period"):
                old_display = docx_format.number_display(a_txt)
                new_display = docx_format.number_display(b_txt)
                if old_display is not None and new_display is not None:
                    yield _observation("format", "number_display", anchor, old_display, new_display, a_loc, b_loc,
                                       same=docx_format.equivalent("number_display", old_display, new_display))
            if b_col.get("period") and i is None and j is not None and b_cell is not None:
                neighbor = _nearest_column(j, column_map, left_columns, right_columns)
                previous = old_cells.get(neighbor)
                display = docx_format.number_display(b_txt)
                reference = docx_format.number_display(previous["text"]) if previous else None
                if display is not None:
                    yield _observation("format", "number_display", anchor, None, display, None, b_loc,
                                       reference=reference)


def _groups(doc):
    result = {}
    ordered = sorted([*doc["paragraphs"], *doc["tables"]], key=lambda block: block["order"])
    for block in ordered:
        story, section = block["story"], tuple(block["section"])
        for depth in range(len(section) + 1):
            result.setdefault((story, section[:depth]), {"paragraphs": [], "tables": []})
        group = result[(story, section)]
        if "rows" in block:
            group["tables"].append(block)
        elif block["text"].strip():
            group["paragraphs"].append(block)
    return result


def _sections(left, right):
    children = []
    for groups in (left, right):
        tree = defaultdict(list)
        for story, section in groups:
            if section:
                tree[(story, section[:-1])].append((story, section))
        children.append(tree)
    matches = {node: node for node in left if not node[1] and node in right}
    for old in left:
        if old not in matches:
            continue
        a, b = children[0][old], children[1][matches[old]]
        def title(node):
            return re.sub(r"\d+", "#", _norm(node[1][-1]))
        for i, j in _pairs([title(n) for n in a], [title(n) for n in b], SECTION_THRESHOLD).items():
            matches[a[i]] = b[j]
    return matches


def _paragraph_matches(old, new, glossary, names):
    def key(p):
        return _masked(p["text"], glossary, names).replace("<期>", "").replace("<数>", "")
    return _pairs([key(x) for x in old], [key(x) for x in new], PARAGRAPH_THRESHOLD)


def _section_observations(old, new, story, section, matches, glossary, names):
    a, b = old["paragraphs"], new["paragraphs"]
    for i, paragraph in enumerate(a):
        j = matches.get(i)
        anchor = _anchor(story, section, old_paragraph=paragraph["ordinal"])
        yield from _paragraph_items(paragraph, b[j] if j is not None else None, anchor, glossary, names)
    reverse = {j: i for i, j in matches.items()}
    positions = sorted(reverse)
    gap_counts = defaultdict(int)
    for j, paragraph in enumerate(b):
        if j in reverse:
            continue
        cut = bisect_left(positions, j)
        previous = a[reverse[positions[cut - 1]]]["ordinal"] if cut else 0
        gap_counts[previous] += 1
        anchor = _anchor(story, section, after_old_paragraph=previous, insertion_ordinal=gap_counts[previous])
        yield from _paragraph_items(None, paragraph, anchor, glossary, names)
    a, b = old["tables"], new["tables"]
    table_map = _pairs([_norm(t["caption"]) for t in a], [_norm(t["caption"]) for t in b], TABLE_THRESHOLD)
    for before, after in _steps(a, b, table_map):
        yield from _table_items(before, after, section, glossary, names)


def _outline_items(base, other):
    for kind, field, ordinal_name in (("heading", "headings", "heading_ordinal"),
                                      ("toc_entry", "toc", "ordinal"),
                                      ("formula_note", "formula_notes", "ordinal")):
        left, right = base[field], other[field]
        def key(block):
            return _norm(block["label"] if kind == "formula_note" else block["text"])
        matches = _pairs([key(x) for x in left], [key(x) for x in right], 1)
        if kind != "formula_note":
            used = set(matches.values())
            for i, x in enumerate(left):
                if i not in matches and i < len(right) and i not in used:
                    y = right[i]
                    if x.get("level") == y.get("level") and x.get("numbering") == y.get("numbering"):
                        matches[i] = i
                        used.add(i)
        reverse = {j: i for i, j in matches.items()}
        survivor_rank = {i: rank for rank, i in enumerate(sorted(matches))}
        new_rank = {j: rank for rank, j in enumerate(sorted(reverse))}
        for i, j in [(i, matches.get(i)) for i in range(len(left))] + [
                (None, j) for j in range(len(right)) if j not in reverse]:
            a = left[i] if i is not None else None
            b = right[j] if j is not None else None
            block = a or b
            ordinal = i + 1 if i is not None else j + 1
            anchor = _anchor(block["story"], block["section"], **{ordinal_name: ordinal})
            if a is None:
                anchor["inserted"] = True
            def value(part):
                if part is None:
                    return None
                if kind == "formula_note":
                    return {"label": part["label"], "expression": _norm(part["expression"]),
                            "number": part.get("number"), "marker": part.get("marker")}
                return {"level": part.get("level") or 0, "numbering": part.get("numbering")}
            av, bv = value(a), value(b)
            same = av == bv and i in survivor_rank and survivor_rank[i] == new_rank.get(j)
            yield _observation("structure", kind, anchor, av, bv, _location(a), _location(b), same=same)
    a, b = base["sections"], other["sections"]
    for i in range(max(len(a), len(b))):
        left = a[i] if i < len(a) else None
        right = b[i] if i < len(b) else None
        av, bv = left["format"] if left else None, right["format"] if right else None
        yield _observation("format", "section_format", _anchor("body", (), section_ordinal=i + 1),
                           av, bv, _location(left), _location(right),
                           same=av == bv or bool(left and right and docx_format.equivalent("section_format", av, bv)))


def compare_documents(base, other, *, target, glossary_terms=None, metrics=()):
    """Return all observations in deterministic order for either reference or output."""
    glossary = glossary_terms or {}
    names = _metric_names(metrics)
    left, right = _groups(base), _groups(other)
    section_map = _sections(left, right)
    empty = {"paragraphs": [], "tables": []}
    aligned, total = 0, 0
    observations = []
    used = set(section_map.values())
    groups = [(key, section_map.get(key)) for key in left] + [(None, key) for key in right if key not in used]
    for key, counterpart in groups:
        a, b = left.get(key, empty), right.get(counterpart, empty)
        story, section = key or counterpart
        matches = _paragraph_matches(a["paragraphs"], b["paragraphs"], glossary, names)
        aligned += len(matches)
        total += len(a["paragraphs"])
        observations.extend(_section_observations(a, b, story, section, matches, glossary, names))
    observations.extend(_outline_items(base, other))
    return {"alignment": {"historical_paragraphs": total, "aligned": aligned, "rate": aligned / total if total else 0.0},
            "observations": observations}


def _section_fit(actual, wanted):
    if not wanted or actual == wanted:
        return True
    if not actual or len(actual) != len(wanted):
        return False
    return all(a == b or SequenceMatcher(None, _norm(a), _norm(b), autojunk=False).ratio() >= SECTION_THRESHOLD
               for a, b in zip(actual, wanted))


def _table_fit(table, anchor):
    if not anchor:
        return True
    if "story" in anchor and table["story"] != anchor["story"]:
        return False
    if not _section_fit(table["section"], anchor.get("section")):
        return False
    caption = anchor.get("table_caption", "")
    if caption:
        return SequenceMatcher(None, _norm(table["caption"]), _norm(caption), autojunk=False).ratio() >= TABLE_THRESHOLD
    return anchor.get("table_ordinal", table["ordinal"]) == table["ordinal"]


def _column_period_matches(column, period, table, glossary):
    actual = column.get("period") or periods.parse_period(column["header"], glossary_terms=glossary)
    if actual == period:
        return True
    if actual is None or column.get("periods"):
        stated = column.get("periods") or [
            p["period"] for p in periods.scan_periods(column["header"], glossary_terms=glossary) if p.get("period")]
        if (len(stated) == 2 and period in stated and stated[0]["end"] == stated[1]["end"]
                and ("start" in stated[0]) != ("start" in stated[1])):
            return True
    # A mixed financial-indicator table often labels its whole column with the
    # period end. Only a separately declared reporting interval can corroborate
    # the flow interpretation for a flow metric in that table.
    if (actual and period.get("start") and actual == {"end": period["end"]}
            and "指标" in table.get("title", table["caption"]) and glossary):
        meanings = [periods.parse_period(value) for key, value in glossary.items() if key in ("最近一期", "本期")]
        return period in meanings
    return False


def _core_axis_positions(items, targets, hint, axis, legacy_key, frozen_key):
    """Keep the original multiplicity and one-based rank of a semantic row or period."""
    count = len(targets)
    if hint.get(axis + "_occurrences", count) != count:
        return []
    positions = [(i, item, count) for i, item in enumerate(targets, 1)]
    wanted = hint.get(axis + "_occurrence")
    if wanted is None:
        return positions
    if axis + "_occurrences" in hint:
        return [position for position in positions if position[0] == wanted]
    # Legacy ranks counted identical row labels or primary column keys, including
    # columns whose secondary period might not satisfy the requested period.
    seen = defaultdict(int)
    allowed = set()
    for item in items:
        key = legacy_key(item)
        seen[key] += 1
        if seen[key] == wanted and (frozen_key is None or key == frozen_key):
            allowed.add(id(item))
    return [position for position in positions if id(position[1]) in allowed]


def find_metric_positions(doc, *, labels, period, scope=None, anchor=None, glossary_terms=None, unit=None, metrics=()):
    """Return every candidate with location evidence. Return tied candidates to the caller."""
    aliases = {_label(name) for name in labels if name}
    names = _metric_names(metrics)
    for alias in aliases:
        names.setdefault(alias, {"label": alias, "unit": unit})
    if not aliases or not isinstance(period, dict) or not period.get("end"):
        return []
    hint = anchor or {}
    glossary = glossary_terms if glossary_terms is not None else doc.get("glossary_terms", {})
    results = []
    if "metric_label" not in hint and "old_paragraph" not in hint:
        table_groups = defaultdict(list)
        for table in doc["tables"]:
            group = (table["story"], tuple(table["section"]), _norm(table.get("title", table["caption"])))
            table_groups[group].append(table)
        for table in doc["tables"]:
            if not _table_fit(table, hint):
                continue
            owner = _block_scope(table.get("title", table["caption"]), table["section"])
            if scope and owner and owner != scope:
                continue
            if scope == "parent" and owner is None:
                continue
            group = (table["story"], tuple(table["section"]), _norm(table.get("title", table["caption"])))
            members = table_groups[group]
            occurrence = next(n for n, member in enumerate(members, 1) if member is table)
            if "table_occurrences" in hint:
                if len(members) != hint["table_occurrences"] or occurrence != hint["table_occurrence"]:
                    continue
            elif "table_ordinal" in hint and table["ordinal"] != hint["table_ordinal"]:
                # Older anchors carry no evidence that the caption was unique.
                continue
            target_columns = [c for c in table["columns"] if _column_period_matches(c, period, table, glossary)]
            ranked_columns = _core_axis_positions(
                table["columns"], target_columns, hint, "column", _column_key,
                _column_key(hint["column"]) if hint.get("column") else None)
            columns = {c["index"]: (index, c, count) for index, c, count in ranked_columns}
            if not columns:
                continue
            body_rows = [r for r in table["rows"] if not r["is_header"]]
            target_rows = [r for r in body_rows if _label(r["label"]) in aliases]
            ranked_rows = _core_axis_positions(
                body_rows, target_rows, hint, "row", lambda r: _label(r["label"]),
                _label(hint["row_label"]) if hint.get("row_label") else None)
            for row_index, row, row_count in ranked_rows:
                for col_start, cell in _cells(row).items():
                    if col_start not in columns:
                        continue
                    col_index, col, col_count = columns[col_start]
                    pos = {**_table_anchor(table, None, table["section"]), "row_label": row["label"],
                           "table_occurrence": occurrence, "table_occurrences": len(members),
                           "row_occurrence": row_index, "row_occurrences": row_count,
                           "column": _column_spec(col), "column_occurrence": col_index,
                           "column_occurrences": col_count}
                    number = _value_cell(cell, col, table, row["label"], names)
                    results.append({"kind": "table_cell", "anchor": pos, "locator": _location(cell), "number": number})
    if not any(k in hint for k in ("table_caption", "table_ordinal", "row_label", "column")):
        for paragraph in doc["paragraphs"]:
            if paragraph.get("role") in ("toc", "heading", "formula_note"):
                continue
            text = paragraph["text"]
            if not any(name in _norm(text) for name in aliases):
                continue
            if not _section_fit(paragraph["section"], hint.get("section")):
                continue
            if hint.get("story", paragraph["story"]) != paragraph["story"]:
                continue
            hits = _narrative_tokens(text, glossary, names, unit=unit, section=paragraph["section"])
            ordinal = 0
            for hit in hits:
                if hit["label"] not in aliases or hit["period"] != period:
                    continue
                if scope and hit["scope"] != scope:
                    continue
                ordinal += 1
                pos = _anchor(paragraph["story"], paragraph["section"], old_paragraph=paragraph["ordinal"],
                              metric_label=hit["label"], period=period, ordinal=ordinal,
                              quote_hint=hit["sentence"])
                results.append({"kind": "narrative_number", "anchor": pos,
                                "locator": _location(paragraph, hit["start"], hit["end"]), "number": hit["number"]})
    if len(results) > 1 and hint:
        if hint.get("row_label"):
            exact = [r for r in results if _label(r["anchor"].get("row_label", "")) == _label(hint["row_label"])]
            if exact:
                results = exact
        if hint.get("quote_hint"):
            ranked = [(SequenceMatcher(None, _norm(hint["quote_hint"]), _norm(r["anchor"].get("quote_hint")),
                                       autojunk=False).ratio(), r) for r in results]
            best = max(score for score, _ in ranked)
            results = [r for score, r in ranked if score == best]
        for field in ("table_ordinal", "column_occurrence", "row_occurrence", "old_paragraph", "ordinal"):
            if field in hint and len(results) > 1:
                exact = [r for r in results if r["anchor"].get(field) == hint[field]]
                if exact:
                    results = exact
    return results
