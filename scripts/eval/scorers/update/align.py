"""Pair two current-text Word documents and describe their observable differences.

Both ruler construction and scoring call compare_documents. Observations include
unchanged items; their identity is expressed in the coordinate system of the
historical document, independently of the expected or observed operation.
"""

from bisect import bisect_left
from collections import Counter, defaultdict, deque
from difflib import SequenceMatcher
from itertools import groupby
import hashlib
import json
import re
import unicodedata

from . import disclosure, docx_format, numbers, periods
from .config import MIN_SENTENCE_CHARS, PARAGRAPH_THRESHOLD, SECTION_THRESHOLD, TABLE_THRESHOLD


SENTENCES = re.compile(r"[^。！？；;!?\n]+(?:[。！？；;!?]+|(?=\n|$))")
_DATE_CUE = re.compile(r"[年月期季]|[12１２](?:\s*[0-9０-９]){3}\s*[-./Qq－．／Ｑｑ]")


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
            measure = numbers.column_measure(col.get("header", ""))
            if measure:
                slot["column"]["measure"] = measure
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


def _index_steps(left, right, matches):
    return _steps(range(len(left)), range(len(right)), matches)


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


def _observation(dimension, kind, anchor, old, new, old_locator, new_locator, *, same=None, reference=None,
                 output_form=None):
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
    if output_form is not None:
        item["output_form"] = output_form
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


def _column_scope(table, column):
    """A previous statement heading governs its own table, while an enclosing entity chapter can span tables."""
    header = _scope(column.get("header", ""))
    title = table.get("title") or table.get("caption", "")
    explicit = header or _scope(title)
    if explicit:
        return explicit
    sections = table["section"]
    if re.search(r"主要财务指标|财务比率|构成(?:情况|明细)?表|主要会计数据", _norm(title)):
        sections = [s for s in sections if not re.search(r"(?:资产负债表|现金流量表|利润表|所有者权益变动表)(?:[（(]续[)）])?$", _norm(s))]
    return _block_scope("", sections)


def _metric_unit(label, names):
    metric = names.get(_label(label), {})
    if metric.get("unit"):
        return metric["unit"]
    if any(term in label for term in ("流动比率", "速动比率", "倍数")):
        return "TIMES"
    if "%" in label or "％" in label or any(term in label for term in ("负债率", "毛利率", "占比", "的比例")):
        return "PERCENT"
    return None


def _narrative_mentions(sentence, names, *, core_accounts=False):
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
            elif core_accounts and label in ("负债合计", "负债总额", "负债总计", "总负债"):
                qualifier = re.search(r"(?:有息|无息|非流动|流动|或有)$", folded[:start])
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


_SERIES = re.compile(r"(?:分别|依次)(?:约)?(?:为|是|达)")
_SERIES_BEFORE_ACCOUNT = re.compile(r"(?:分别|依次)(?:实现|取得|确认|录得|产生)")
_LIST_SEPARATOR = re.compile(r"\s*(?:[、,，]|\s*(?:以及|及|和|与)\s*)+\s*")
_YEAR_SERIES = re.compile(r"(?:截至到?|截止至?)?([12]\d{3})年?[-—–−~～至到]([12]\d{3})年(?:度|末|底)?")
_ANNUAL = re.compile(r"(?:截至到?|截止至?)?([12]\d{3})年(度|末|底)?")


def _series_periods(sentence, earlier, count):
    """Use only the last contiguous date list. Expand an annual range when enumerated separately."""
    if not earlier:
        return []
    selected = [earlier[-1]]
    for candidate in reversed(earlier[:-1]):
        right = selected[-1]
        gap = sentence[candidate["end"]:right["start"]].strip().lstrip("末底")
        if re.fullmatch(r"[-—–−~～至到]", gap):
            first, last = _ANNUAL.fullmatch(_norm(candidate["raw"])), _ANNUAL.fullmatch(_norm(right["raw"]))
            if first and last and first[2] == last[2] and 0 < int(last[1]) - int(first[1]) < count:
                # The period parser sees two separate dates in “2021年末至2023年末”.
                selected[-1] = {**right, "raw": f"{first[1]}-{last[1]}年{last[2] or ''}",
                                "start": candidate["start"], "period": None}
                continue
        if not _LIST_SEPARATOR.fullmatch(gap):
            break
        selected.append(candidate)
    selected.reverse()
    result = []
    for date in selected:
        raw = _norm(date["raw"])
        years = _YEAR_SERIES.fullmatch(raw)
        if years and 0 < int(years[2]) - int(years[1]) < count:
            is_stock = raw.endswith(("末", "底")) or sentence[date["end"]:].lstrip().startswith(("末", "底"))
            for year in range(int(years[1]), int(years[2]) + 1):
                period = {"end": f"{year}-12-31"}
                if not is_stock:
                    period["start"] = f"{year}-01-01"
                result.append(period)
        else:
            result.append(date["period"])
    if len(result) > count:
        groups = [(period, sum(1 for _ in entries)) for period, entries in groupby(result)]
        if len(groups) == count:
            # A repeated date makes its own value ambiguous; distinct dates
            # elsewhere in the enumerated series still retain their order.
            return [period if size == 1 else None for period, size in groups]
    return result


def _series_bindings(sentence, parsed, dates, labels, *, core_accounts=False):
    bound = {}
    cues = [m.span() for m in _SERIES.finditer(sentence)]
    if core_accounts:
        for cue in _SERIES_BEFORE_ACCOUNT.finditer(sentence):
            mention = next((m for m in labels if m[0] >= cue.end() and not sentence[cue.end():m[0]].strip()), None)
            if mention:
                cues.append((cue.start(), mention[1]))
    for cue_start, cue_end in cues:
        later = [n for n in parsed if n["start"] >= cue_end]
        if not later or not re.fullmatch(r"[\s:：]*(?:人民币|约)?\s*", sentence[cue_end:later[0]["start"]]):
            continue
        values = [later[0]]
        for number in later[1:]:
            if not _LIST_SEPARATOR.fullmatch(sentence[values[-1]["end"]:number["start"]]):
                break
            values.append(number)
        count = len(values)
        stated = _series_periods(sentence, [d for d in dates if d["end"] <= cue_start], count)
        subjects = []
        prior_labels = [m for m in labels if m[1] <= cue_start]
        if prior_labels and not sentence[prior_labels[-1][1]:cue_start].strip():
            subjects = [prior_labels[-1]]
            for mention in reversed(prior_labels[:-1]):
                if not _LIST_SEPARATOR.fullmatch(sentence[mention[1]:subjects[-1][0]]):
                    break
                subjects.append(mention)
            subjects.reverse()
        # One date can introduce multiple distinct accounts. One account with
        # several values requires a separate period for each displayed value.
        per_account = count > 1 and len(stated) == 1 and len(subjects) == count
        for i, value in enumerate(values):
            when = stated[0] if per_account else stated[i] if len(stated) == count else None
            bound[value["start"]] = (when, subjects[i] if per_account else None)
    return bound


def _share_of_account(sentence, mention, value_start, names):
    if _metric_unit(mention[2], names) in ("PERCENT", "TIMES"):
        return False
    before = _norm(sentence[:mention[0]])
    after = _norm(sentence[mention[1]:value_start])
    return bool(re.search(r"(?:占|占到)(?:发行人|本公司|公司|本集团|集团|母公司|合并|同期|当期|期末|报告期末|其|的)*$", before)
                or re.search(r"占比|比重|比例|占(?:$|其|同期|当期|发行人|公司|营业收入|总资产|资产总额|净资产)", after))


def _narrative_tokens(text, glossary, names, unit=None, *, section=(), core_accounts=False):
    """Bind reported values to explicit periods and metric labels in their own sentence."""
    result = []
    section_owner = _block_scope("", section) or "consolidated"
    for offset, _, sentence in _sentences(text):
        all_dates = periods.scan_periods(sentence, glossary_terms=glossary)
        parsed = [n for n in numbers.scan_numbers(sentence, context="narrative")
                  if n["status"] in ("value", "marker", "unsupported")
                  and not any(p["start"] < n["end"] and n["start"] < p["end"] for p in all_dates)]
        # A tenure date still shields its digits from number parsing. Only a
        # financial period may bind a reported amount in the same sentence.
        tenure = disclosure.tenure_date_spans(sentence) if all_dates and parsed else set()
        date_spans = [p for p in all_dates if (p["start"], p["end"]) not in tenure] if tenure else all_dates
        labels = _narrative_mentions(sentence, names, core_accounts=core_accounts)
        series = _series_bindings(sentence, parsed, date_spans, labels, core_accounts=core_accounts)
        for number in parsed:
            matched = next((entry for entry in reversed(labels) if entry[1] <= number["start"]), None)
            bound, subject = series.get(number["start"], (None, None))
            if subject is not None:
                matched = subject
            label = matched[2] if matched else ""
            if matched:
                # Another predicate in a later clause introduces its own subject.
                # A series of amounts with a shared unit contains no such predicate.
                between = sentence[matched[1]:number["start"]]
                new_predicate = re.search(r"[，,；;、][^，,；;、]*[\u3400-\u9fff](?:分别)?(?:为|是|达|约为|计)", between)
                if (new_predicate and not subject) or _share_of_account(sentence, matched, matched[1] if subject else number["start"], names):
                    label = ""
            if not label and not number.get("unit") and number["status"] == "value":
                continue
            if not number.get("unit") and re.match(r"\s*[页名项号条年月日家人份处]", sentence[number["end"]:]):
                continue
            if number["start"] not in series:
                before = [p for p in date_spans if p["end"] <= number["start"]]
                date = before[-1] if before else (date_spans[0] if len(date_spans) == 1 else None)
                bound = date["period"] if date else None
            resolved = number
            if label and not number.get("unit"):
                resolved = dict(number, unit=_metric_unit(label, names) or unit)
            owner = _narrative_scope(sentence, matched, number["start"]) if label else None
            result.append({"number": resolved, "label": label, "scope": owner or section_owner,
                           "period": bound,
                           "mention_start": offset + matched[0] if label else None,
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


def _period_items(old, new, anchor, glossary, contexts, *, cell=False):
    """Keep the original ordinal for a historical date and match within its disclosure role."""
    def classified(block, context):
        text = (block or {}).get("text", "")
        dates = periods.scan_periods(text, glossary_terms=glossary)
        if not dates:
            return []
        tenure = disclosure.tenure_date_spans(text, context(block))
        return [(part, any(start <= part["start"] and part["end"] <= end for start, end in tenure))
                for part in dates]

    before = classified(old, contexts[0])
    after = classified(new, contexts[1])
    available = {False: deque(), True: deque()}
    for part, tenure in after:
        available[tenure].append(part)
    pairs = [(part, available[tenure].popleft() if available[tenure] else None, tenure)
             for part, tenure in before]
    # Newly disclosed financial periods keep their ordinals even if the output
    # adds or omits a personnel date anywhere else in the same paragraph or cell.
    for tenure in (False, True):
        pairs.extend((None, part, tenure) for part in available[tenure])
    has_tenure = any(tenure for _, _, tenure in pairs)

    def location(block, part):
        if cell and not has_tenure:
            return _location(block)
        return _location(block, part["start"], part["end"]) if part else None

    for ordinal, (a, b, tenure) in enumerate(pairs, 1):
        row = _observation("number", "period_expr", {**anchor, "ordinal": ordinal},
                           _period_value(a), _period_value(b), location(old, a), location(new, b),
                           output_form=b["raw"] if b else None)
        if tenure:
            row["tenure_period"] = True
        yield row


def _paragraph_items(old, new, anchor, glossary, names, period_contexts):
    old_loc, new_loc = _location(old), _location(new)
    before, after = (old or {}).get("text", ""), (new or {}).get("text", "")
    role = (old or new).get("role")
    if old and new:
        a, b = old["format"], new["format"]
        yield _observation("format", "paragraph_format", anchor, a, b, old_loc, new_loc,
                           same=a == b or docx_format.equivalent("paragraph_format", a, b))
    if role in ("heading", "toc", "formula_note"):
        return
    a_sent = [(s, e, t) for s, e, t in _sentences(before) if len(_norm(t).rstrip("。；;!?！？")) >= MIN_SENTENCE_CHARS]
    b_sent = [(s, e, t) for s, e, t in _sentences(after) if len(_norm(t).rstrip("。；;!?！？")) >= MIN_SENTENCE_CHARS]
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
                           _location(new, *b_sent[j][:2]) if j is not None else None,
                           output_form=b_sent[j][2] if j is not None else None)
    yield from _period_items(old, new, anchor, glossary, period_contexts)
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
        observation = _observation("number", "narrative_number", fields, av, bv,
                                   _location(old, a["start"], a["end"]) if a else None,
                                   _location(new, b["start"], b["end"]) if b else None, same=_num_equal(av, bv),
                                   output_form=after[b["start"]:b["end"]] if b else None)
        observation["scope"] = record["scope"]
        yield observation


def _column_spec(column):
    return {"period": column.get("period"), "header": column.get("header", "")}


def _column_key(column):
    if not column.get("period"):
        return _norm(column.get("header"))
    return _json([column["period"], numbers.column_measure(column.get("header", ""))])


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


def _column_matches(old, new, cache):
    pair = (id(old), id(new))
    if pair not in cache:
        before = [_column_key(c) for c in (old or {}).get("columns", [])]
        after = [_column_key(c) for c in (new or {}).get("columns", [])]
        cache[pair] = before, after, _pairs(before, after, 1)
    return cache[pair]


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
    if not old or not new:
        return False
    if not new["nonempty"]:
        return old == new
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
    if column.get("measure") and not declared:
        return numbers.parse_number(cell["text"], context="cell")
    if not declared and metric_unit in ("TIMES", "PERCENT"):
        declared = metric_unit
    unit = declared or cell.get("unit") or table.get("unit") or metric_unit
    return numbers.parse_number(cell["text"], context="cell", unit=unit)


def _nearest_column(j, column_map, old_cols, new_cols):
    measure = new_cols[j].get("measure")
    choices = [(abs(k - j), k, i) for i, k in column_map.items()
               if old_cols[i].get("period") and new_cols[k].get("period") and old_cols[i].get("measure") == measure]
    return min(choices)[2] if choices else None


def _table_items(old, new, section, glossary, names, column_cache):
    base_anchor = _table_anchor(old, new, section)
    old_loc, new_loc = _location(old), _location(new)
    old_shape, new_shape = _table_shape(old), _table_shape(new)
    yield _observation("structure", "table_shape", base_anchor, old_shape, new_shape, old_loc, new_loc,
                       same=table_shape_preserved(old_shape, new_shape))
    left_columns = (old or {}).get("columns", [])
    right_columns = (new or {}).get("columns", [])
    old_column_anchors, new_column_anchors = _column_anchors(left_columns), _column_anchors(right_columns)
    _, _, column_map = _column_matches(old, new, column_cache)
    col_steps = list(_index_steps(left_columns, right_columns, column_map))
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
                           old_loc if a else None, new_loc if b else None, output_form=b["header"] if b else None)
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
                           {"label": _label(b_row["label"])} if b_row else None, row_old_loc, row_new_loc,
                           output_form=b_row["label"] if b_row else None)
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
            if not (a_col or b_col).get("period"):
                contexts = (lambda block: _cell_context(old, a_row, block),
                            lambda block: _cell_context(new, b_row, block))
                yield from _period_items(a_cell, b_cell, anchor, glossary, contexts, cell=True)
            a_token = _value_cell(a_cell, a_col, old, label, names)
            b_token = _value_cell(b_cell, b_col, new, label, names)
            if not any(t and t["status"] in ("value", "marker") for t in (a_token, b_token)):
                continue
            av, bv = _num_value(a_token), _num_value(b_token)
            yield _observation("number", "table_cell", anchor, av, bv, a_loc, b_loc, same=_num_equal(av, bv),
                               output_form=b_txt if b_cell is not None else None)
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
    active = {}
    occurrences = Counter()
    ordered = sorted([*doc["paragraphs"], *doc["tables"]], key=lambda block: block["order"])
    for block in ordered:
        story, section = block["story"], tuple(block["section"])
        previous = active.get(story, ())
        depth = 0
        prefix_limit = len(section) - int(block.get("role") == "heading")
        while depth < min(len(previous), prefix_limit) and previous[depth][0] == section[depth]:
            depth += 1
        path = previous[:depth]
        result.setdefault((story, ()), {"paragraphs": [], "all_paragraphs": [], "tables": []})
        for i in range(depth, len(section)):
            occurrences[story, section[:i + 1]] += 1
            path += ((section[i], occurrences[story, section[:i + 1]]),)
            result[(story, path)] = {"paragraphs": [], "all_paragraphs": [], "tables": []}
        active[story] = path
        group = result[(story, path)]
        if "rows" in block:
            group["tables"].append(block)
        else:
            group["all_paragraphs"].append(block)
            if block["text"].strip():
                group["paragraphs"].append(block)
    return result


def repeated_sibling_evidence(before, after, before_paragraphs, after_paragraphs, *, full_titles=None):
    """Resolve repeated sibling titles by distinct paragraphs within eligible sections."""
    duplicates = {t for seq in (before, after) for t, n in Counter(seq).items() if n > 1}
    if not duplicates:
        return {}

    def witnesses(sections):
        owners = defaultdict(list)
        for i, paragraphs in enumerate(sections):
            for block in paragraphs:
                value = _norm(block["text"])
                if block.get("role") not in {"heading", "toc"} and len(value) >= MIN_SENTENCE_CHARS:
                    owners[value].append((i, block.get("role") == "paragraph"))
        return {value: rows[0] for value, rows in owners.items() if len(rows) == 1}

    old_texts, new_texts = witnesses(before_paragraphs), witnesses(after_paragraphs)
    support = Counter()
    shared_body = set()
    for text, (i, old_body) in old_texts.items():
        if text not in new_texts:
            continue
        j, new_body = new_texts[text]
        support[i, j] += 1
        if old_body and new_body:
            shared_body.add((i, j))
    matched = {}
    if full_titles is not None:
        old_titles, new_titles = full_titles
        old_counts, new_counts = Counter(old_titles), Counter(new_titles)
        # A section number can change on a move. Its complete caption and a
        # unique unchanged body paragraph distinguish it from numeric lookalikes.
        matched = {i: j for i, j in sorted(shared_body) if old_titles[i] and old_titles[i] == new_titles[j]
                   and old_counts[old_titles[i]] == new_counts[new_titles[j]] == 1}
    used = set(matched.values())
    candidates = [(i, j) for (i, j), n in support.items() if n >= 2
                  and i not in matched and j not in used
                  and (before[i] in duplicates or after[j] in duplicates)
                  and SequenceMatcher(None, before[i], after[j], autojunk=False).ratio() >= SECTION_THRESHOLD]
    by_old = Counter(i for i, _ in candidates)
    by_new = Counter(j for _, j in candidates)
    matched.update((i, j) for i, j in candidates if by_old[i] == 1 and by_new[j] == 1)
    return matched


def _fill_section_pairs(before, after, resolved):
    if not resolved:
        return _pairs(before, after, SECTION_THRESHOLD)
    used = set(resolved.values())
    old_free = [i for i in range(len(before)) if i not in resolved]
    new_free = [j for j in range(len(after)) if j not in used]
    rest = _pairs([before[i] for i in old_free], [after[j] for j in new_free], SECTION_THRESHOLD)
    resolved.update((old_free[i], new_free[j]) for i, j in rest.items())
    return resolved


def _document_body_evidence(left, right):
    def unique(groups):
        owners = {}
        for key, group in groups.items():
            for index, block in enumerate(group["paragraphs"]):
                value = _norm(block["text"])
                if len(value) >= MIN_SENTENCE_CHARS:
                    owners[value] = (key, index) if value not in owners and block.get("role") == "paragraph" else None
        for group in groups.values():
            for table in group["tables"]:
                for row in table["rows"]:
                    for cell in row["cells"]:
                        for line in cell["text"].splitlines():
                            value = _norm(line)
                            if value in owners:
                                owners[value] = None
        return owners

    before, after = unique(left), unique(right)
    locations = defaultdict(list)
    for text, old in before.items():
        new = after.get(text)
        if old is not None and new is not None:
            locations[old[0], new[0]].append((old[1], new[1]))
    outgoing = Counter(a for a, _ in locations)
    incoming = Counter(b for _, b in locations)
    exclusive = {}
    for (a, b), positions in locations.items():
        if outgoing[a] == incoming[b] == 1:
            order = [j for _, j in sorted(positions)]
            if order == sorted(order):
                exclusive[a] = (b, len(order))
    return exclusive, set(locations)


def _bracketed_renames(old_nodes, new_nodes, titles, matches, evidence):
    """Use ordered, one-to-one body evidence inside an independently established sibling interval."""
    before, after = titles
    exclusive, shared = evidence
    ranks = {node: j for j, node in enumerate(new_nodes)}
    inverse = {j: i for i, j in matches.items()}
    def similar(i, j):
        return SequenceMatcher(None, before[i], after[j], autojunk=False).ratio() >= SECTION_THRESHOLD
    verified = [(i, j) for i, j in matches.items() if old_nodes[i] in exclusive
                and exclusive[old_nodes[i]][0] == new_nodes[j] and exclusive[old_nodes[i]][1] >= 2 and similar(i, j)]
    if len(verified) < 2:
        return {}
    def bounds(index, axis):
        ordered = sorted(verified, key=lambda pair: pair[axis])
        lower = next((p for p in reversed(ordered) if p[axis] < index), None)
        upper = next((p for p in ordered if p[axis] > index), None)
        return lower, upper
    repairs = {}
    for i, node in enumerate(old_nodes):
        target, count = exclusive.get(node, (None, 0))
        j = ranks.get(target)
        if count < 4 or j is None or matches.get(i) == j:
            continue
        if before[i] in after or after[j] in before or not similar(i, j):
            continue
        if ((i in matches and (node, new_nodes[matches[i]]) in shared) or
                (j in inverse and (old_nodes[inverse[j]], target) in shared)):
            continue
        flanks = bounds(i, 0)
        if None not in flanks and flanks == bounds(j, 1):
            repairs[i] = j
    return repairs


def sibling_pairs(before, after, before_paragraphs, after_paragraphs, nodes=None, evidence=None):
    titles = before, after
    before, after = ([re.sub(r"\d+", "#", title) for title in side] for side in titles)
    resolved = repeated_sibling_evidence(before, after, before_paragraphs, after_paragraphs, full_titles=titles)
    matches = _fill_section_pairs(before, after, resolved)
    repairs = _bracketed_renames(*nodes, titles, matches, evidence) if nodes is not None and evidence is not None else {}
    if repairs:
        corrected = set(repairs.values())
        kept = {i: j for i, j in matches.items() if i not in repairs and j not in corrected}
        matches = _fill_section_pairs(before, after, {**kept, **repairs})
    return matches


def _sections(left, right):
    def titles(nodes):
        return [_norm(node[1][-1][0]) for node in nodes]

    children = []
    for groups in (left, right):
        tree = defaultdict(list)
        for story, section in groups:
            if section:
                tree[(story, section[:-1])].append((story, section))
        children.append(tree)
    matches = {node: node for node in left if not node[1] and node in right}
    evidence = _document_body_evidence(left, right)
    for old in left:
        if old not in matches:
            continue
        a, b = children[0][old], children[1][matches[old]]
        pairs = sibling_pairs(titles(a), titles(b), (left[n]["paragraphs"] for n in a),
                              (right[n]["paragraphs"] for n in b), (a, b), evidence)
        for i, j in pairs.items():
            matches[a[i]] = b[j]
    return matches


def _paragraph_matches(old, new, glossary, names):
    def key(p):
        return _masked(p["text"], glossary, names).replace("<期>", "").replace("<数>", "")
    return _pairs([key(x) for x in old], [key(x) for x in new], PARAGRAPH_THRESHOLD)


def _section_observations(old, new, story, section, matches, table_map, glossary, names, column_cache):
    def paragraph_context(group):
        paragraphs = group["all_paragraphs"]
        positions = {id(block): i for i, block in enumerate(paragraphs)}
        return lambda block: _paragraph_context(paragraphs, positions[id(block)])

    contexts = (paragraph_context(old), paragraph_context(new))
    a, b = old["paragraphs"], new["paragraphs"]
    for i, paragraph in enumerate(a):
        j = matches.get(i)
        anchor = _anchor(story, section, old_paragraph=paragraph["ordinal"])
        yield from _paragraph_items(paragraph, b[j] if j is not None else None, anchor, glossary, names, contexts)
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
        yield from _paragraph_items(None, paragraph, anchor, glossary, names, contexts)
    a, b = old["tables"], new["tables"]
    for before, after in _steps(a, b, table_map):
        yield from _table_items(before, after, section, glossary, names, column_cache)


def _gaps(size, matched):
    """Report unmatched indexes between neighboring historical positions."""
    seen = sorted(matched)
    for i in range(size):
        if i not in matched:
            cut = bisect_left(seen, i)
            yield i, (matched[seen[cut - 1]] if cut else None,
                      matched[seen[cut]] if cut < len(seen) else None)


def _gap_members(left, right, matches):
    before, after = defaultdict(list), defaultdict(list)
    for i, gap in _gaps(len(left), {i: i for i in matches}):
        before[gap].append(i)
    for j, gap in _gaps(len(right), {j: i for i, j in matches.items()}):
        after[gap].append(j)
    return before, after


def _single_replacements(left, right, matches, compatible):
    before, after = _gap_members(left, right, matches)
    pairs = dict(matches)
    for gap, old in before.items():
        new = after.get(gap, ())
        if len(old) == len(new) == 1 and compatible(left[old[0]], right[new[0]]):
            pairs[old[0]] = new[0]
    return pairs


def _text_pairs(left_keys, right_keys, usual, left_witnesses, right_witnesses):
    """Use unique matched-column or table-body evidence to distinguish repeated labels."""
    left_counts, right_counts = Counter(left_keys), Counter(right_keys)
    pairs = {i: j for i, j in usual.items()
             if left_keys[i] and left_keys[i] == right_keys[j]
             and left_counts[left_keys[i]] == right_counts[right_keys[j]] == 1}

    def owners(free, witnesses):
        seen = {}
        for index in free:
            for value in set(witnesses(index)):
                seen[value] = index if value not in seen else None
        return seen

    before = owners(set(range(len(left_keys))) - pairs.keys(), left_witnesses)
    after = owners(set(range(len(right_keys))) - set(pairs.values()), right_witnesses)
    votes = Counter((i, after[value]) for value, i in before.items()
                    if i is not None and after.get(value) is not None)
    choices, reverse = defaultdict(Counter), defaultdict(Counter)
    for (i, j), count in votes.items():
        choices[i][j] = reverse[j][i] = count

    def unique_best(options):
        top = options.most_common(2)
        return top[0][0] if top and (len(top) == 1 or top[0][1] > top[1][1]) else None

    for i, options in choices.items():
        j = unique_best(options)
        if j is not None and unique_best(reverse[j]) == i:
            pairs[i] = j
    used = set(pairs.values())
    pairs.update((i, j) for i, j in usual.items() if i not in pairs and j not in used)
    return pairs


def _insert_ids(values, pairs, identity, *, historical_neighbors=False):
    result, counts = {}, Counter()
    for j, gap in _gaps(len(values), {j: i for i, j in pairs.items()}):
        signature = hashlib.sha256(_json(identity(j)).encode("utf-8")).hexdigest()
        scope = gap if historical_neighbors else ()
        counts[scope, signature] += 1
        result[j] = {"inserted": signature, "occurrence": counts[scope, signature]}
        if historical_neighbors:
            result[j]["between_old"] = list(gap)
    return result


def _text_context(fields):
    return "\n".join(label + "：" + value for label, value in fields if value)


_FIELD_LABEL = re.compile(
    r"(?:.*[：:]|.*(?:姓名|名称|简称|法定代表人|法人代表|董事长|董事|监事|经理|负责人|经办人|联系人|签字人|签署人|评级机构|信用评级|职务|岗位|职称|角色|身份)"
    r"|[\u3400-\u9fff]{0,8}(?:任职|任期|履职|生效|有效期|任免|聘任|上任|就任|离任|卸任)"
    r"(?:起始|开始|起止|结束|终止|截止|届满)?(?:日期|时间|年份|期限|期间|日)?|起止时间)$")
_ROLE_COLUMN = re.compile(r"(?:职务|岗位|职称|角色|身份|与发行人的关系)$")
_ROW_HEADER = {"项目", "科目", "指标", "类别", "类型", "职务", "岗位", "身份", "角色", "职称", "事项", "字段", "称谓"}


def _paragraph_context(paragraphs, index):
    if index is None:
        return ""
    block = paragraphs[index]
    fields = [("章节", " / ".join(block["section"]))]
    for label, i in (("前置标签", index - 1), ("后置标签", index + 1)):
        if 0 <= i < len(paragraphs):
            neighbor = paragraphs[i]
            value = neighbor["text"].strip()
            if (abs(block["order"] - neighbor["order"]) == 1 and neighbor.get("role") != "heading"
                    and len(value) <= 40 and _FIELD_LABEL.fullmatch(value)):
                fields.append((label, value))
                break
    return _text_context(fields)


def _cell_context(table, row, cell):
    if cell is None:
        return ""
    columns = table["columns"]
    first_header = _norm(columns[0].get("header"))
    row_title = row["label"].strip()
    fields = [("章节", " / ".join(table["section"])), ("表题", table.get("title") or table["caption"]),
              ("列标题", columns[cell["col_start"]]["header"])]
    if not row["is_header"]:
        if row_title and (first_header in _ROW_HEADER or len(row_title) <= 40 and _FIELD_LABEL.fullmatch(row_title)):
            fields.append(("行标题", row_title))
        for neighbor in row["cells"]:
            header = columns[neighbor["col_start"]]["header"]
            if neighbor is not cell and _ROLE_COLUMN.search(_norm(header)) and len(neighbor["text"]) <= 80:
                fields.append(("岗位", neighbor["text"].strip()))
    return _text_context(fields)


def _raw_block(anchor, old, new, old_context, new_context):
    return {"anchor": anchor, "old": old["text"] if old is not None else None,
            "new": new["text"] if new is not None else None,
            "old_locator": _location(old), "new_locator": _location(new),
            "old_context": old_context, "new_context": new_context,
            "context": old_context if old is not None else new_context}


def _audit_rows(old_rows, new_rows, column_map):
    """Pair rows using the same original label column even when it moved."""
    left = [_cells(r) for r in old_rows]
    right = [_cells(r) for r in new_rows]
    label_column = column_map.get(0, 0)

    def row_key(row, cells, col):
        label = (cells.get(col) or {}).get("text", row["label"])
        return row["is_header"], _label(label)

    def tokens(row, cells, indices):
        return [(row["is_header"], i, value) for i, j in indices
                if (value := _norm((cells.get(j) or {}).get("text")))]

    old_keys = [row_key(row, cells, 0) for row, cells in zip(old_rows, left)]
    new_keys = [row_key(row, cells, label_column) for row, cells in zip(new_rows, right)]
    usual = _pairs(old_keys, new_keys, 1)
    pairs = _text_pairs(old_keys, new_keys, usual,
                        lambda i: tokens(old_rows[i], left[i], ((c, c) for c in column_map)),
                        lambda j: tokens(new_rows[j], right[j], column_map.items()))
    return _single_replacements(old_rows, new_rows, pairs, lambda x, y: x["is_header"] == y["is_header"])


def _column_tokens(rows):
    tokens = defaultdict(set)
    for row in rows:
        if not row["is_header"]:
            for cell in row["cells"]:
                value = _norm(cell["text"])
                if value:
                    tokens[cell["col_start"]].add(value)
    return tokens


def _audit_cells(old, new, table_id, scope, column_cache):
    old_columns, new_columns = (old or {}).get("columns", []), (new or {}).get("columns", [])
    old_rows, new_rows = (old or {}).get("rows", []), (new or {}).get("rows", [])
    old_keys, new_keys, usual = _column_matches(old, new, column_cache)
    before_tokens, after_tokens = _column_tokens(old_rows), _column_tokens(new_rows)
    # A coincident value cannot join columns from different financial periods.
    matches = _text_pairs(old_keys, new_keys, usual,
                          lambda i: () if old_columns[i].get("period") else before_tokens[i],
                          lambda j: () if new_columns[j].get("period") else after_tokens[j])
    column_map = _single_replacements(old_columns, new_columns, matches,
                                      lambda c, d: not c.get("period") and not d.get("period"))
    column_steps = list(_index_steps(old_columns, new_columns, column_map))
    key_counts = Counter(new_keys)

    def column_signature(j):
        return [new_keys[j], sorted(after_tokens[j]) if key_counts[new_keys[j]] > 1 else None]

    def row_signature(j):
        row = new_rows[j]
        return [row["is_header"], sorted((new_keys[c["col_start"]], c["text"]) for c in row["cells"])]

    row_map = _audit_rows(old_rows, new_rows, column_map)
    added_columns = _insert_ids(new_columns, column_map, column_signature)
    added_rows = _insert_ids(new_rows, row_map, row_signature)
    for old_index, new_index in _index_steps(old_rows, new_rows, row_map):
        old_row = old_rows[old_index] if old_index is not None else None
        new_row = new_rows[new_index] if new_index is not None else None
        old_cells, new_cells = _cells(old_row), _cells(new_row)
        for i, j in column_steps:
            before, after = old_cells.get(i), new_cells.get(j)
            if not any(cell and cell["text"] for cell in (before, after)):
                continue
            anchor = {**scope, "block_kind": "table_cell"}
            if before is not None:
                anchor["historical_locator"] = _location(before)
            else:
                anchor.update(table_identity=table_id,
                              row_identity={"old": old_index} if old_index is not None else added_rows[new_index],
                              column_identity={"old": i} if i is not None else added_columns[j])
            yield _raw_block(anchor, before, after, _cell_context(old, old_row, before),
                             _cell_context(new, new_row, after))


def _audit_paragraph_pairs(old, new, matches):
    """Map nonempty paragraph matches into all physical paragraphs, including whitespace."""
    old_text, new_text = old["paragraphs"], new["paragraphs"]
    same_role = lambda x, y: x.get("role") == y.get("role")
    pairs = _single_replacements(old_text, new_text, matches, same_role)
    left, right = old["all_paragraphs"], new["all_paragraphs"]
    if len(left) == len(old_text) and len(right) == len(new_text):
        return pairs
    old_indexes = {id(p): i for i, p in enumerate(left)}
    new_indexes = {id(p): i for i, p in enumerate(right)}
    pairs = {old_indexes[id(old_text[i])]: new_indexes[id(new_text[j])] for i, j in pairs.items()}
    old_gaps, new_gaps = _gap_members(left, right, pairs)
    for gap, old_indexes in old_gaps.items():
        new_indexes = new_gaps.get(gap, ())
        same_spacing = defaultdict(deque)
        for j in new_indexes:
            if not right[j]["text"].strip():
                same_spacing[right[j]["text"]].append(j)
        for i in old_indexes:
            if same_spacing.get(left[i]["text"]):
                pairs[i] = same_spacing[left[i]["text"]].popleft()
    # Inside a shared boundary, equal-sized remaining sequences let an actual
    # empty paragraph carry its counterpart's text and both physical addresses.
    old_gaps, new_gaps = _gap_members(left, right, pairs)
    for gap, old_indexes in old_gaps.items():
        new_indexes = new_gaps.get(gap, ())
        if len(old_indexes) == len(new_indexes):
            for i, j in zip(old_indexes, new_indexes):
                if same_role(left[i], right[j]) and not (left[i]["text"].strip() and right[j]["text"].strip()):
                    pairs[i] = j
    return pairs


def _section_text_blocks(old, new, scope, matches, usual_tables, column_cache):
    left, right = old["all_paragraphs"], new["all_paragraphs"]
    pairs = _audit_paragraph_pairs(old, new, matches)
    inserted = _insert_ids(right, pairs, lambda j: right[j]["text"], historical_neighbors=True)
    for i, j in _index_steps(left, right, pairs):
        before = left[i] if i is not None else None
        after = right[j] if j is not None else None
        if not any(p and p["text"] for p in (before, after)):
            continue
        anchor = {**scope, "block_kind": "paragraph"}
        if before is not None:
            anchor["historical_locator"] = _location(before)
        else:
            insertion = inserted[j]
            anchor["insertion"] = {**insertion, "between_old": [_location(left[k]) if k is not None else None
                                                                for k in insertion["between_old"]]}
        yield _raw_block(anchor, before, after, _paragraph_context(left, i), _paragraph_context(right, j))

    def witnesses(table):
        return (_norm(c["text"]) for row in table["rows"] for c in row["cells"] if c["text"].strip())

    def caption(table):
        return _norm(table.get("title") or table["caption"])

    old_tables, new_tables = old["tables"], new["tables"]
    table_map = _text_pairs([caption(t) for t in old_tables], [caption(t) for t in new_tables], usual_tables,
                            lambda i: witnesses(old_tables[i]), lambda j: witnesses(new_tables[j]))

    def table_signature(j):
        table = new_tables[j]
        return [caption(table), sorted(_column_key(c) for c in table["columns"]),
                sorted(_norm(r["label"]) for r in table["rows"] if not r["is_header"])]

    added_tables = _insert_ids(new_tables, table_map, table_signature)
    for i, j in _index_steps(old_tables, new_tables, table_map):
        before = old_tables[i] if i is not None else None
        after = new_tables[j] if j is not None else None
        table_id = {"old": _location(before)} if before is not None else added_tables[j]
        yield from _audit_cells(before, after, table_id, scope, column_cache)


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
            yield _observation("structure", kind, anchor, av, bv, _location(a), _location(b), same=same,
                               output_form=b.get("text") if b else None)
    a, b = base["sections"], other["sections"]
    for i in range(max(len(a), len(b))):
        left = a[i] if i < len(a) else None
        right = b[i] if i < len(b) else None
        av, bv = left["format"] if left else None, right["format"] if right else None
        yield _observation("format", "section_format", _anchor("body", (), section_ordinal=i + 1),
                           av, bv, _location(left), _location(right),
                           same=av == bv or bool(left and right and docx_format.equivalent("section_format", av, bv)))


def _comparison_sections(base, other, glossary, names):
    left, right = _groups(base), _groups(other)
    section_map = _sections(left, right)
    empty = {"paragraphs": [], "all_paragraphs": [], "tables": []}
    used = set(section_map.values())
    groups = [(key, section_map.get(key)) for key in left] + [(None, key) for key in right if key not in used]
    for key, counterpart in groups:
        a, b = left.get(key, empty), right.get(counterpart, empty)
        story, path = key or counterpart
        section = [title for title, _ in path]
        occurrences = [number for _, number in path]
        matches = _paragraph_matches(a["paragraphs"], b["paragraphs"], glossary, names)
        table_map = _pairs([_norm(t["caption"]) for t in a["tables"]],
                           [_norm(t["caption"]) for t in b["tables"]], TABLE_THRESHOLD)
        scope = _anchor(story, section, section_occurrences=occurrences)
        if key is None:
            scope["inserted_section"] = True
        yield a, b, scope, matches, table_map


def compare_documents(base, other, *, target, glossary_terms=None, metrics=()):
    """Return both the established observations and the raw, locally bound display text."""
    glossary = glossary_terms or {}
    names = _metric_names(metrics)
    aligned, total = 0, 0
    by_section, observations, text_blocks = [], [], []
    for a, b, scope, matches, table_map in _comparison_sections(base, other, glossary, names):
        story, section, occurrences = scope.get("story", "body"), scope["section"], scope["section_occurrences"]
        aligned += len(matches)
        total += len(a["paragraphs"])
        if a["paragraphs"]:
            by_section.append({"story": story, "section": section, "section_occurrences": occurrences,
                               "historical_paragraphs": len(a["paragraphs"]), "aligned": len(matches)})
        column_cache = {}
        for observation in _section_observations(a, b, story, section, matches, table_map, glossary, names, column_cache):
            if any(n > 1 for n in occurrences) and "after_old_paragraph" in observation["anchor"]:
                observation["anchor"]["section_occurrences"] = occurrences
            observations.append(observation)
        text_blocks.extend(_section_text_blocks(a, b, scope, matches, table_map, column_cache))
    observations.extend(_outline_items(base, other))
    return {"alignment": {"historical_paragraphs": total, "aligned": aligned, "rate": aligned / total if total else 0.0},
            "alignment_by_section": by_section, "observations": observations, "text_blocks": text_blocks,
            "period_alignment": "separate_tenure"}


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
    if "_core_title" in anchor:
        if tuple(map(_norm, table["section"])) != tuple(map(_norm, anchor.get("section", ()))):
            return False
        physical = numbers.caption_key(table["caption"])
        # A standalone currency note can hide a substantive title held in the disclosure ledger.
        # The caller checks that recovered title after the issuer filter has supplied it.
        return not physical or physical == anchor["_core_title"]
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


_ACCOUNT_ENUM = r"(?:[一二三四五六七八九十百〇零]+|[0-9]+)"
_ACCOUNT_PREFIX = re.compile(rf"^(?:(?:其中|加|减):|\({_ACCOUNT_ENUM}\)|{_ACCOUNT_ENUM}[、.)])+")
_ACCOUNT_SIGN_NOTE = re.compile(
    r"""\((?:净亏损|亏损总额|亏损|净损失|损失)(?:以|用)?[“‘"']?[-−—–][”’"']?号?(?:填列|填报|列示|表示)\)$"""
)


def _account_label(text):
    """Remove row numbering and loss-sign instructions without changing the account itself."""
    label = _ACCOUNT_PREFIX.sub("", _label(numbers.without_currency_note(text)))
    return _ACCOUNT_SIGN_NOTE.sub("", label)


def _core_metric_rows(rows, aliases, period_columns):
    """Distinguish a category label from the later total of its numbered component rows."""
    def numeric_period(row):
        return any(cell["col_start"] in period_columns and
                   numbers.parse_number(cell["text"], context="cell")["status"] == "value"
                   for cell in row["cells"])

    def heading_cue(row):
        return (_norm(row["label"]).endswith(":") or
                any(c["col_start"] == 0 and c.get("col_span", 1) > 1 for c in row["cells"]))

    def has_data(row):
        return any(c["text"].strip() for c in row["cells"] if c["col_start"] > 0)

    aliases = {_account_label(alias) for alias in aliases}
    selected = []
    for i, row in enumerate(rows):
        label = _account_label(row["label"])
        if label not in aliases:
            continue
        is_heading = False
        if not label.endswith(("合计", "总计", "小计")) and not has_data(row):
            detail = False
            for other in rows[i + 1:]:
                name = _account_label(other["label"])
                if name in aliases:
                    is_heading = (name.endswith(("合计", "总计", "小计")) and numeric_period(other)
                                  and (heading_cue(row) or detail))
                    break
                if heading_cue(other) and not has_data(other):
                    break
                if name and not detail:
                    detail = numeric_period(other)
        if not is_heading:
            selected.append(row)
    return selected


def cell_narratives(doc, labels=()):
    """Expose dated cell paragraphs with reversible table, row, column and text coordinates."""
    def relevant(text):
        if not _DATE_CUE.search(text):
            return False
        folded = _norm(text)
        return not labels or any(label in folded for label in labels)

    groups = [(t["story"], tuple(t["section"]), _norm(t.get("title", t["caption"]))) for t in doc["tables"]]
    sizes, seen_tables = Counter(groups), Counter()
    for table, group in zip(doc["tables"], groups):
        seen_tables[group] += 1
        matching = {}
        for i, row in enumerate(table["rows"]):
            for cell in row["cells"]:
                text = cell["text"]
                if relevant(text):
                    matching.setdefault(i, []).append(cell)
        if not matching:
            continue
        row_keys = [mask_text(r["label"]) if _DATE_CUE.search(r["label"]) else _norm(r["label"])
                    for r in table["rows"]]
        row_sizes, seen_rows = Counter(row_keys), Counter()
        column_keys = [_column_key(c) for c in table["columns"]]
        column_sizes, seen_columns = Counter(column_keys), Counter()
        columns = {}
        for column, key in zip(table["columns"], column_keys):
            seen_columns[key] += 1
            columns[column["index"]] = (column, seen_columns[key], column_sizes[key])
        for i, row_key in enumerate(row_keys):
            seen_rows[row_key] += 1
            for cell in matching.get(i, ()):
                column, column_occurrence, column_count = columns[cell["col_start"]]
                parts = cell["text"].split("\n")
                offset = 0
                for ordinal, text in enumerate(parts, 1):
                    if relevant(text):
                        anchor = {**_table_anchor(table, None, table["section"]),
                                  "table_occurrence": seen_tables[group], "table_occurrences": sizes[group],
                                  "row_label": table["rows"][i]["label"], "cell_row_key": row_key,
                                  "row_occurrence": seen_rows[row_key], "row_occurrences": row_sizes[row_key],
                                  "column": _column_spec(column), "column_occurrence": column_occurrence,
                                  "column_occurrences": column_count, "cell_paragraph": ordinal,
                                  "cell_paragraphs": len(parts)}
                        yield {"role": "cell_prose", "text": text, "locator": cell["locator"], "cell_offset": offset,
                               "section": table["section"], "story": table["story"], "ordinal": ordinal,
                               "scope_context": [*table["section"], table["caption"], column["header"]],
                               "cell_anchor": anchor}
                    offset += len(text) + 1


def cell_anchor_matches(actual, wanted):
    """A missing or duplicated row, column, or paragraph cannot stand in for its sibling."""
    if "cell_paragraph" not in wanted:
        return not any(k in wanted for k in ("table_ordinal", "old_paragraph", "metric_label", "row_label", "column"))
    fields = ("cell_row_key", "table_occurrence", "table_occurrences", "row_occurrence", "row_occurrences",
              "column_occurrence", "column_occurrences", "cell_paragraph", "cell_paragraphs")
    return (actual.get("story", "body") == wanted.get("story", "body")
            and _section_fit(actual["section"], wanted.get("section"))
            and _norm(actual["table_caption"]) == _norm(wanted["table_caption"])
            and _column_key(actual["column"]) == _column_key(wanted["column"])
            and all(actual[k] == wanted[k] for k in fields))


def narrative_locator(paragraph, start, end):
    offset = paragraph.get("cell_offset", 0)
    return _location(paragraph, offset + start, offset + end)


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


def core_scope_context(paragraph):
    """A heading naming attributable profit does not declare parent-only statements."""
    context = paragraph.get("scope_context", paragraph["section"])
    return [re.sub(r"归属(?:于)?(?:上市公司|母公司)(?:所有者|股东)?(?:的)?净利润", "", value) for value in context]


def find_metric_positions(doc, *, labels, period, scope=None, anchor=None, glossary_terms=None, unit=None,
                          metrics=(), candidate_filter=None, quote_key=_norm, cell_match=cell_anchor_matches):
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
        def table_group(table):
            return (table["story"], tuple(table["section"]),
                    numbers.caption_key(table.get("title") or table["caption"]))

        table_groups = defaultdict(list)
        for table in doc["tables"]:
            group = table_group(table)
            table_groups[group].append(table)
        for table in doc["tables"]:
            if not _table_fit(table, hint):
                continue
            group = table_group(table)
            members = table_groups[group]
            occurrence = next(n for n, member in enumerate(members, 1) if member is table)
            if "table_occurrences" in hint:
                if len(members) != hint["table_occurrences"] or occurrence != hint["table_occurrence"]:
                    continue
            elif "table_ordinal" in hint and table["ordinal"] != hint["table_ordinal"]:
                # Older anchors carry no evidence that the caption was unique.
                continue
            target_columns = [c for c in table["columns"] if _column_period_matches(c, period, table, glossary)]
            if scope:
                target_columns = [c for c in target_columns if (_column_scope(table, c) or "consolidated") == scope]
            metric_unit = unit or next((_metric_unit(name, names) for name in aliases if _metric_unit(name, names)), None)
            wanted_measure = "share" if metric_unit == "PERCENT" else "amount"
            target_columns = [c for c in target_columns if c.get("measure") in (None, wanted_measure)]
            ranked_columns = _core_axis_positions(
                table["columns"], target_columns, hint, "column", _column_key,
                _column_key(hint["column"]) if hint.get("column") else None)
            columns = {c["index"]: (index, c, count) for index, c, count in ranked_columns}
            if not columns:
                continue
            body_rows = [r for r in table["rows"] if not r["is_header"]]
            period_columns = {c["index"] for c in table["columns"] if c.get("period") or c.get("periods")}
            target_rows = _core_metric_rows(body_rows, aliases, period_columns | columns.keys())
            ranked_rows = _core_axis_positions(
                body_rows, target_rows, hint, "row", lambda r: _account_label(r["label"]),
                _account_label(hint["row_label"]) if hint.get("row_label") else None)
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
                    if number["status"] == "value":
                        declared, display_unit = numbers.location_unit(row["label"], col["header"],
                                                                      table["caption"], metric_unit)
                        if declared and display_unit != number.get("unit"):
                            number = numbers.parse_number(cell["text"], context="cell", unit=display_unit)
                    results.append({"kind": "table_cell", "anchor": pos, "locator": _location(cell), "number": number})
    cell_hint = "cell_paragraph" in hint
    if cell_hint or not any(k in hint for k in ("table_caption", "table_ordinal", "row_label", "column")):
        paragraphs = [] if cell_hint else list(doc["paragraphs"])
        if cell_hint or not any(k in hint for k in ("metric_label", "old_paragraph")):
            virtual = doc["cell_narratives"] if "cell_narratives" in doc else cell_narratives(doc, aliases)
            paragraphs.extend(p for p in virtual if cell_match(p["cell_anchor"], hint))
        for paragraph in paragraphs:
            if paragraph.get("role") in ("toc", "heading", "formula_note"):
                continue
            text = paragraph["text"]
            if not any(name in _norm(text) for name in aliases):
                continue
            if hint.get("_core_exact") and tuple(map(_norm, paragraph["section"])) != tuple(map(_norm, hint.get("section", ()))):
                continue
            if not _section_fit(paragraph["section"], hint.get("section")):
                continue
            if hint.get("story", paragraph["story"]) != paragraph["story"]:
                continue
            hits = [h for h in _narrative_tokens(text, glossary, names, unit=unit, core_accounts=True,
                                                 section=core_scope_context(paragraph))
                    if h["label"] in aliases and h["period"] == period and (not scope or h["scope"] == scope)]
            if cell_hint and hint.get("cell_metric_occurrences", len(hits)) != len(hits):
                continue
            for ordinal, hit in enumerate(hits, 1):
                if cell_hint and hint.get("ordinal", ordinal) != ordinal:
                    continue
                pos = _anchor(paragraph["story"], paragraph["section"], old_paragraph=paragraph["ordinal"],
                              metric_label=hit["label"], period=period, ordinal=ordinal,
                              quote_hint=hit["sentence"])
                if "cell_anchor" in paragraph:
                    pos.update(paragraph["cell_anchor"], cell_metric_occurrences=len(hits))
                number, end = hit["number"], hit["end"]
                suffix = numbers.unsupported_amount_suffix(text[end:]) if number["status"] == "value" else ""
                if suffix:
                    end += len(suffix)
                    number = dict(number, unit=None, raw=number["raw"] + suffix, end=number["end"] + len(suffix))
                results.append({"kind": "narrative_number", "anchor": pos,
                                "locator": narrative_locator(paragraph, hit["start"], end), "number": number})
    # The paragraph immediately before a table can contain just its units. Keep the
    # reader's substantive title for new ledgers, including non-statement tables.
    printed_titles = {}
    for table in doc["tables"]:
        loc = table.get("locator", {})
        title = table.get("title", "")
        if "table" in loc and numbers.caption_key(title) and not numbers.caption_key(table["caption"]):
            printed_titles[loc.get("part"), loc["table"]] = {"text": title, "locator": loc}
    for result in results:
        loc = result["locator"]
        title = printed_titles.get((loc.get("part"), loc.get("table")))
        if title:
            result["disclosure_title"] = title
    if candidate_filter is not None:
        results = [r for r in results if candidate_filter(r)]
    # A self-contained disclosure can occupy an ordinary target-period cell.
    # Its amount(s) already describe that cell; a failed whole-cell parse adds no position.
    prose_cells = {_json({k: v for k, v in r["locator"].items() if k not in ("start", "end")})
                   for r in results if "cell_paragraph" in r["anchor"]}
    if prose_cells:
        results = [r for r in results if not (r["kind"] == "table_cell" and r["number"]["status"] == "unsupported"
                                              and _json(r["locator"]) in prose_cells)]
    if len(results) > 1 and hint:
        if hint.get("row_label"):
            exact = [r for r in results if _label(r["anchor"].get("row_label", "")) == _label(hint["row_label"])]
            if exact:
                results = exact
        if hint.get("quote_hint"):
            ranked = [(SequenceMatcher(None, quote_key(hint["quote_hint"]), quote_key(r["anchor"].get("quote_hint")),
                                       autojunk=False).ratio(), r) for r in results]
            best = max(score for score, _ in ranked)
            results = [r for score, r in ranked if score == best]
        for field in ("table_ordinal", "column_occurrence", "row_occurrence", "old_paragraph", "ordinal"):
            if field in hint and len(results) > 1:
                exact = [r for r in results if r["anchor"].get(field) == hint[field]]
                if exact:
                    results = exact
    return results
