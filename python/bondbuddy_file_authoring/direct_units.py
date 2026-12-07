"""Shared paragraph, table and numeric deletion units in original document coordinates."""
from collections import Counter
from dataclasses import dataclass
from difflib import SequenceMatcher
from functools import lru_cache
import json
import re
import unicodedata

from . import numfmt, period_terms
from .finance_labels import RULEPACK, compact, normalize_label, rulepack
from .finance_ledger import explicit_end
from .word_patch import q


@dataclass(frozen=True)
class UnitContext:
    terms: period_terms.PeriodTerms | None = None
    tau: float = 0.6
    row_label: str = ""
    table_title: str = ""


_SENT_END = frozenset("。！？；;!?")
_PAIRS = dict(zip("“‘（(《「『【", "”’）)》」』】"))
_PERIOD = re.compile(
    r"(?<!\d)(?:19|20)\d{2}[-./](?:0?[1-9]|1[0-2])[-./](?:0?[1-9]|[12]\d|3[01])(?!\d)"
    r"|(?:19|20)\d{2}\s*[-—–至]\s*(?:19|20)\d{2}年"
    r"|(?:19|20)\d{2}\s*年度?\s*(?:(?:1|一)月?\s*[-—–~～至]\s*)?"
    r"(?:(?:\d{1,2}|[一二三四五六七八九十]+)\s*月(?:份|末|底|(?:\d{1,2}|[一二三四五六七八九十]+)日)?"
    r"|上半年末?|下半年末?|半年度|前[一二三四]季度|第?[一二三四1-4]季度末?|年度|全年|度|末|底|初)?"
    r"|上年(?:末|同期)|年初"
)
_NUMBER = re.compile(r"[-+]?(?:[0-9]{1,3}(?:,[0-9]{3})+|[0-9]+)(?:\.[0-9]+)?%?")
BLANKISH = frozenset({"", "/", "／", "\\", "无", "不适用", "N/A", "n/a", "*"}) | numfmt.DASHES
PLACEHOLDER = re.compile(r"\[待[^\]]*\]|【待[^】]*】|×{2,}|[Xx]{2,}|待补充|待更新|待填|待定")
_T = "⟨T⟩"
_N = "⟨N⟩"


def split_sentences(text):
    """Return original half-open intervals, including the terminating punctuation."""
    spans, closers, start = [], [], 0
    for pos, char in enumerate(text):
        if char in _PAIRS:
            closers.append(_PAIRS[char])
        elif closers and char == closers[-1]:
            closers.pop()
        if char == "\n" or (char in _SENT_END and not closers):
            if text[start:pos + 1].strip():
                spans.append((start, pos + 1))
            start = pos + 1
    if text[start:].strip():
        spans.append((start, len(text)))
    return spans


def is_content(text):
    return any(c.isdigit() for c in text) or sum(c.isalnum() for c in text) >= 4


def _normalized(text):
    # A compatibility character can expand into several characters. Keep its
    # original width so ranges always address the tracked paragraph directly.
    return "".join(norm if len(norm := unicodedata.normalize("NFKC", c)) == 1 else c for c in text)


def _period_spans(normalized, terms):
    patterns = [_PERIOD, period_terms.RELATIVE_TERMS]
    if terms is not None:
        for end in sorted(set(terms.src + terms.tgt)):
            patterns.extend(period_terms._detection(end))
    hits = sorted({m.span() for pat in patterns for m in pat.finditer(normalized)})
    selected = []
    for start, end in hits:
        if selected and start < selected[-1][1]:
            selected[-1] = (selected[-1][0], max(end, selected[-1][1]))
        else:
            selected.append((start, end))
    return selected


def period_spans(text, terms=None):
    """Identify original reporting-period ranges before looking for monetary values."""
    return _period_spans(_normalized(text), terms)


_AUDIT_POLARITY = r"(?:尚未(?:经过?|接受)?|未经过?|未接受|未|已(?:经过?|接受)?|业经|经)"
_AUDIT_AGENT = r"(?:(?:独立|外部)?(?:会计师事务所|注册会计师|审计机构))?"
_AUDIT_STATUS = re.compile(
    rf"(?P<polarity>{_AUDIT_POLARITY}){_AUDIT_AGENT}(?P<first>审计|审阅)"
    rf"(?:(?P<join>以及|和|及|与|、|但|且|并)(?P<other>{_AUDIT_POLARITY})?"
    rf"{_AUDIT_AGENT}(?P<second>审计|审阅))?")
_REPORT_NOUN = r"(?:合并|母公司|发行人|公司|中期|半年度|财务|会计|报表|报告|数据|的)"
_AUDIT_BRIDGE = re.compile(rf"[，,\s]*(?:{_REPORT_NOUN}\s*)*(?:\(\s*)?")
_AUDIT_OBJECT = re.compile(rf"(?:的\s*)?(?:{_REPORT_NOUN}\s*)*(?:报告|报表|数据)")


def audit_qualifications(sentence):
    """Locate affirmative or negative audit/review disclosures tied to an explicit period."""
    if "审计" not in sentence and "审阅" not in sentence:
        return []
    normalized = _normalized(sentence)
    periods = [(a, b) for a, b in period_spans(normalized)
               if re.search(r"(?:19|20)\d{2}", normalized[a:b])]
    result = []
    for status in _AUDIT_STATUS.finditer(normalized):
        prefix = normalized[:status.start()]
        context = re.split(r"[。；;！？!?]", prefix)[-1]
        tail_clause = re.split(r"[。；;]", normalized[status.end():], maxsplit=1)[0]
        if (re.search(r"(?:须|应当|应|必须|如|需|是否|可能|尚待|拟|不必|无须)\s*$", prefix)
                or re.search(r"(?:^|[,，:：])\s*(?:假设|倘若|如果|若|如(?=\d)|尚不确定|无法确认)", context)
                or re.match(r"(?:的(?:情况|状态|事实))?(?:尚待|有待|待)(?:核实|确认)", tail_clause)
                or re.match(r"(?:的(?:情况|状态))?(?:是否属实|[？?])", tail_clause)):
            continue
        prior = [(a, b) for a, b in periods if b <= status.start()]
        following = [(a, b) for a, b in periods if a >= status.end()]
        if prior and _AUDIT_BRIDGE.fullmatch(normalized[prior[-1][1]:status.start()]):
            dates = [prior.pop()]
            while prior and re.fullmatch(r"[\s、及和与]+", normalized[prior[-1][1]:dates[0][0]]):
                dates.insert(0, prior.pop())
            start, end = dates[0][0], status.end()
        elif following and re.fullmatch(r"的?\s*", normalized[status.end():following[0][0]]):
            dates = [following[0]]
            start, end = status.start(), dates[0][1]
        else:
            continue
        if "(" in normalized[start:status.start()] and normalized[end:].lstrip().startswith(")"):
            end += len(normalized[end:]) - len(normalized[end:].lstrip()) + 1
        if tail := _AUDIT_OBJECT.match(normalized, end):
            end = tail.end()
        # Include the grammatical subject when it immediately qualifies the period.
        subject = re.search(r"(母公司|合并|子公司)(?:的)?$", normalized[:start])
        if subject:
            start = subject.start()
        scope = tuple(re.findall("合并|母公司|子公司", normalized[start:end]))
        keys = []
        for a, b in dates:
            label = normalized[a:b].strip()
            date = explicit_end(label)
            semantic = "point" if re.search(r"末|月底|日$", label) else "period"
            keys.append((str(date) if date else label, semantic))
        engagements = [(status["polarity"], status["first"])]
        if status["second"] and (status["other"] or status["join"] in {"和","及","以及","与","、"}):
            engagements.append((status["other"] or status["polarity"], status["second"]))
        for polarity, engagement in engagements:
            answer = ("未" if "未" in polarity else "已") + engagement
            result.append(dict(start=start, end=end, period="、".join(sentence[a:b] for a, b in dates),
                               periods=tuple(keys), status=answer, scope=scope))
    return result


def missing_audit_qualifications(old, after):
    """The same status for a different date, scope or engagement cannot satisfy the fact."""
    kept = {(p, f["status"], f["scope"]) for f in audit_qualifications(after) for p in f["periods"]}
    return [(i, f) for i, f in enumerate(audit_qualifications(old), 1)
            if any((p, f["status"], f["scope"]) not in kept for p in f["periods"])]


@lru_cache(maxsize=1)
def _subject_index():
    data = json.loads((RULEPACK / "topics.yaml").read_text(encoding="utf-8"))
    topics = {name: tuple({name, *words}) for name, words in data["topics"].items()}
    accounts = {}
    for statements in rulepack("accounts").values():
        for rows in statements.values():
            for _, aliases in rows:
                names = [normalize_label(n) for n in aliases.split("|")]
                for name in names:
                    if name and name not in data["stopwords"]:
                        accounts.setdefault(name, names[0])
    # Lookahead also finds overlapping labels, e.g. 其他应收款 and 应收款.
    pattern = re.compile("(?=(" + "|".join(re.escape(s) for s in sorted(accounts, key=len, reverse=True)) + "))")
    return topics, accounts, pattern, frozenset(data["stopwords"])


@lru_cache(maxsize=4096)
def _text_subjects(text):
    topics, accounts, pattern, stop = _subject_index()
    text = compact(text)
    found = {name for name, words in topics.items() if any(word in text for word in words)}
    found.update(accounts[m[1]] for m in pattern.finditer(text))
    return frozenset(found - stop)


def subjects(text, *, row_label="", table_title=""):
    found = _text_subjects(text) | _text_subjects(table_title) | _text_subjects(row_label)
    if row_label:
        label = normalize_label(row_label).strip("。，:;")
        stop = _subject_index()[3]
        if label and label not in stop and any(c.isalpha() for c in label) and not period_spans(label):
            found = found | {label}
    return sorted(found)


def skeleton(text, terms=None):
    """Mask periods and numbers while retaining source coordinates and slot labels."""
    normalized = _normalized(text)
    intervals = _period_spans(normalized, terms)
    slots, pieces = [], []
    label_tail = ""
    cursor = 0
    for start, end in [*intervals, (len(text), len(text))]:
        for match in _NUMBER.finditer(normalized, cursor, start):
            a, b = match.span()
            parsed = numfmt.parse(match[0].removeprefix("+"))
            if parsed is None:
                continue
            prefix = "".join(normalized[cursor:a].split())
            pieces.append(prefix)
            label = (label_tail + prefix)[-8:]
            label_tail = ""
            key = "".join(c for c in label if c.isalpha())
            for stop in sorted(_subject_index()[3] | {"分别为", "为"}, key=len, reverse=True):
                key = key.replace(stop, "")
            slots.append({"idx": len(slots) + 1, "label": label, "key": key[-4:], "value": text[a:b],
                          "start": a, "end": b, "numeric": (parsed[0], parsed[1].pct)})
            pieces.append(_N)
            cursor = b
        tail = "".join(normalized[cursor:start].split())
        pieces.append(tail)
        label_tail = (label_tail + tail)[-8:]
        if start != end:
            pieces.append(_T)
        cursor = end
    return "".join(pieces), slots


def _relative_score(a, b, tau):
    if a == b:
        return 1.0
    match = SequenceMatcher(None, a, b, autojunk=False)
    if match.real_quick_ratio() < tau or match.quick_ratio() < tau:
        return 0.0
    return match.ratio()


def _align(old, new, tau):
    """Maximum-weight ordered matching, with a feasible score bounding the DP band."""
    if not 0 <= tau <= 1:
        raise ValueError("tau must be in [0,1]")
    pairs = dict.fromkeys(range(len(old)))
    # Matching identical end elements scores 1, the largest possible contribution.
    a = 0
    while a < min(len(old), len(new)) and old[a] == new[a]:
        pairs[a] = a
        a += 1
    end_old, end_new = len(old), len(new)
    while end_old > a and end_new > a and old[end_old - 1] == new[end_new - 1]:
        pairs[end_old - 1] = end_new - 1
        end_old -= 1
        end_new -= 1
    left, right = old[a:end_old], new[a:end_new]
    m, n = len(left), len(right)
    if not m or not n:
        return pairs
    lower = sum(size for _, _, size in SequenceMatcher(None, left, right, autojunk=False).get_matching_blocks())
    # Through (i,j) a path can earn at most min(i,j) + min(m-i,n-j).
    # Fewer than 'lower' cannot improve on the known exact subsequence.
    old_gaps, new_gaps = m - lower, n - lower
    previous_lo = 0
    previous = [0.0] * (new_gaps + 1)
    back = []
    score = lru_cache(maxsize=8192)(_relative_score)
    for i, (old_kind, old_sk, old_topics) in enumerate(left, 1):
        lo, hi = max(0, i - old_gaps), min(n, i + new_gaps)
        current = [float("-inf")] * (hi - lo + 1)
        directions = bytearray(len(current))
        for j in range(lo, hi + 1):
            k, up = j - lo, j - previous_lo
            if 0 <= up < len(previous):
                current[k] = previous[up]
            if k and current[k - 1] > current[k]:
                current[k], directions[k] = current[k - 1], 1
            if not j or not 0 < up <= len(previous):
                continue
            new_kind, new_sk, new_topics = right[j - 1]
            if old_kind != new_kind or (old_topics and new_topics and old_topics.isdisjoint(new_topics)):
                continue
            similarity = score(old_sk, new_sk, tau)
            candidate = previous[up - 1] + similarity
            if similarity >= tau and candidate > current[k]:
                current[k], directions[k] = candidate, 2
        back.append((lo, directions))
        previous_lo, previous = lo, current
    i, j = m, n
    while i and j:
        lo, dirs = back[i - 1]
        step = dirs[j - lo]
        if step == 2:
            pairs[a + i - 1] = a + j - 1
            i -= 1
            j -= 1
        elif step == 1:
            j -= 1
        else:
            i -= 1
    return pairs


def align(old_sk, new_sk, old_txt, new_txt, tau=0.6):
    def entries(skeletons, texts):
        return [("p", sk, _text_subjects(text)) for sk, text in zip(skeletons, texts, strict=True)]
    return _align(entries(old_sk, old_txt), entries(new_sk, new_txt), tau)


def _block_entry(block):
    if isinstance(block, dict):
        kind = block["kind"]
        data = block["text"] if kind in {"p", "paragraph"} else block["rows"]
    else:
        kind, data = block
    if kind in {"p", "paragraph"}:
        text = data
        kind = "p"
    elif kind in {"t", "table", "tbl"}:
        text = "\n".join("\t".join(row) for row in data)
        kind = "t"
    else:
        raise ValueError(f"Unknown document block: {kind}")
    sk, _ = skeleton(text)
    return kind, sk, _text_subjects(text)


def align_elements(base_blocks, other_blocks, tau=0.6):
    return _align([_block_entry(x) for x in base_blocks], [_block_entry(x) for x in other_blocks], tau)

_LIST_LABEL = re.compile(r"(亿元|万元|元|次|个)?(?:、|,|，|及|以及|和|与)")
_MOVEMENT = re.compile(r"(增加|增长|上升|减少|降低|下降|增幅|降幅)(?:了|为|约)?$")
_MEASURE_END = re.compile(r"(账面余额|账面价值|净额|余额|金额)?(?:分别)?(?:为)?$")
_AMOUNT_UNIT = re.compile(r"\s*(亿元|万元|元|次|个)")


def _named_amount(prefix, text, slot):
    """A chart-of-accounts name directly governs this amount, with an explicit unit."""
    unit = _AMOUNT_UNIT.match(text, slot["end"])
    if not unit or slot["numeric"][1]:
        return None
    prefix = compact(prefix)
    ending = _MEASURE_END.search(prefix)
    stem = prefix[:ending.start()]
    accounts = _subject_index()[1]
    for start in range(max(0,len(stem)-28), len(stem)-1):
        if stem[start:] in accounts:
            basis = ending[1] if ending[1] in {"账面余额","账面价值","净额"} else ""
            return accounts[stem[start:]], basis, unit[1]
    return None


def _named_roles(text, slots):
    amounts, roles = [], []
    scope = tuple(dict.fromkeys(re.findall("母公司|子公司|担保人", text)))
    if len(scope) > 1 or scope and slots and scope[0] not in text[:slots[0]["start"]]:
        return [None] * len(slots)
    for i, slot in enumerate(slots):
        prefix = text[slots[i-1]["end"] if i else 0:slot["start"]]
        role = _named_amount(prefix, text, slot)
        if role and "占" not in re.split(r"[，。；;、]|(?<!\d),|,(?!\d)",prefix)[-1]:
            amounts.append(role)
            roles.append(("amount",scope,role))
        elif slot["numeric"][1] and amounts:
            # A disclosed denominator value can appear between its name and
            # the percentage, e.g. 占同期流动资产80万元的41%.
            clause = re.split(r"[，。；;、]|(?<!\d),|,(?!\d)",text[:slot["start"]])[-1]
            denominator = re.search(r"占(?:当期|同期)?(?:期末)?([\u4e00-\u9fff]{2,18}?)"
                                    r"(?:[\d,.]+(?:亿元|万元|元))?(?:的比例为|的比重为|的|比重为|比例为)$",clause)
            roles.append(("share",scope,tuple(amounts),denominator[1]) if denominator else None)
        else:
            roles.append(None)
    return roles


def _comparable_dates(old, new, terms):
    def dates(text):
        return [d for a,b in period_spans(text,terms) if (d:=explicit_end(text[a:b]))]
    before, after = dates(old), dates(new)
    return (len(before) == len(after) == 1 and
            (before == after or before[0].year == after[0].year and before[0] < after[0]
             and (terms is None or before[0] == terms.old_end and after[0] == terms.new_end)))


def _pure_series(text, slots, *, original):
    """Yield named, ordered amount series. An original must contain only that fact."""
    if not slots or original and ("审计" in text or "审阅" in text):
        return
    starts = [i for i,s in enumerate(slots) if not _LIST_LABEL.fullmatch(s["label"])]
    for a,b in zip(starts, starts[1:]+[len(slots)]):
        if b-a < (3 if original else 2) or original and (a or b != len(slots)):
            continue
        lead = text[slots[a-1]["end"] if a else 0:slots[a]["start"]]
        # A series label may follow the listed years, or precede the years.
        neutral = lead
        for lo,hi in reversed(period_spans(lead)):
            neutral = neutral[:lo] + neutral[hi:]
        neutral = re.sub(r"[\s，,、及和与]", "", neutral).replace("在分别为","分别为")
        role = _named_amount(neutral, text, slots[a])
        if not role:
            continue
        if original:
            if not re.fullmatch(r"(?:截至)?(?:发行人|公司)?(?:的)?(?:合并口径)?"+re.escape(role[0])+
                                r"(?:账面余额|账面价值|净额|余额|金额)?分别为",neutral):
                continue
            if not re.fullmatch(r"\s*"+re.escape(role[2])+r"[。；;]?\s*",text[slots[b-1]["end"]:]):
                continue
        if all((m:=_AMOUNT_UNIT.match(text,s["end"])) and m[1]==role[2] for s in slots[a:b]):
            scope = tuple(dict.fromkeys(re.findall("母公司|子公司|担保人",lead)))
            yield (scope,role),slots[a:b]


def _series_slots(text, slots):
    """Identify a continued numeric series by metric and its two preceding amounts."""
    head = 0
    for i, slot in enumerate(slots):
        separator = _LIST_LABEL.fullmatch(slot["label"])
        if not separator:
            head = i
        elif i - head >= 2:
            prefix = text[slots[head-1]["end"] if head else 0:slots[head]["start"]]
            names = _text_subjects(prefix)
            metric = max(names, key=lambda x: (len(x), x)) if names else slots[head]["key"]
            if slot["numeric"][1] and re.search(r"占|比例|比重", prefix):
                metric = "占比"
            scope = "母公司" if "母公司" in prefix else ""
            key = (metric, scope, separator[1], slots[i-2]["numeric"],
                   slots[i-1]["numeric"], slot["numeric"][1])
            yield i, key


def _movement_key(slot):
    movement = _MOVEMENT.search(slot["label"])
    if movement:
        return ("rate" if movement[1].endswith("幅") else "amount", slot["numeric"][1])
    return None


def _latest_only_series(old, slots, texts, numbers, terms):
    """Bind the final period of each comparable series to an explicitly dated single-period disclosure."""
    window = re.match(r"(?:最近|近)([两二三23])年(?:及|和|又及)(?:一|1)期(?:末)?[，,]", old)
    if not window or not slots:
        return None
    width = 4 if window[1] in "三3" else 3
    starts = [i for i, s in enumerate(slots) if not _LIST_LABEL.fullmatch(s["label"])]
    ends = starts[1:] + [len(slots)]
    if not starts or starts[0] != 0 or any(b-a != width for a,b in zip(starts, ends)):
        return None
    if not re.fullmatch(r"(?:亿元|万元|元)?[。；;]?\s*", old[slots[-1]["end"]:]):
        return None  # A separate disclosure can follow the final value.
    kinds = [slots[a]["numeric"][1] for a in starts]
    if len(set(kinds)) != len(kinds):
        return None  # Two amounts of the same kind require their individual labels.
    prefix = old[window.end():slots[0]["start"]]
    metric = re.fullmatch(r"(?:发行人的?|本公司的?)?([\u4e00-\u9fff]{2,18}?)(?:账面价值|余额|金额)?分别为", prefix)
    if not metric:
        return None
    candidates = []
    for j, (text, (_, new_slots)) in enumerate(zip(texts, numbers)):
        if [s["numeric"][1] for s in new_slots] != kinds:
            continue
        lead = text[:new_slots[0]["start"]]
        if not re.search(r"(?:^|[，,]|发行人(?:的)?|公司(?:的)?)" + re.escape(metric[1])
                         + r"(?:的?(?:账面价值|余额|金额))?(?:为|合计为)?$", lead):
            continue
        dates = [explicit_end(text[a:b]) for a,b in period_spans(text, terms)]
        if len(dates) == 1 and dates[0] and (terms is None or dates[0] == terms.new_end):
            candidates.append(j)
    if len(candidates) == 1:
        return candidates[0], [idx for a,b in zip(starts, ends) for idx in range(a,b-1)]
    return None


def _lost_slots(old_slots, new_slots, new_text, present, series=None, old_text="", terms=None):
    """Match ordered slot labels, then resolve shortened labels and numbers moved to nearby sentences."""
    matcher = SequenceMatcher(None, [s["label"] for s in old_slots],
                              [s["label"] for s in new_slots], autojunk=False)
    matched = set()
    for a, _, size in matcher.get_matching_blocks():
        matched.update(range(a, a + size))
    old_keys = Counter(s["key"] for s in old_slots)
    new_keys = Counter(s["key"] for s in new_slots)
    scope_changes = set()
    if series:
        matched.update(i for i, key in _series_slots(old_text, old_slots) if series[key] == 1)
    if old_text and _comparable_dates(old_text,new_text,terms):
        source_roles = _named_roles(old_text,old_slots)
        target_roles = _named_roles(new_text,new_slots)
        originals, targets = Counter(source_roles), Counter(target_roles)
        matched.update(i for i,role in enumerate(source_roles) if role and originals[role] == targets[role] == 1)
        scope_changes = {i for i, role in enumerate(source_roles) if role and role not in targets
                         and any(r and r[0] == role[0] and r[2:] == role[2:] and r[1] != role[1]
                                 for r in target_roles)}
    if len(old_slots) == len(new_slots):
        # A change in the final list conjunction is common in a same-order
        # update. Keep the metric and measurement type constraints in place.
        for i, (old, new) in enumerate(zip(old_slots, new_slots)):
            a, b = _LIST_LABEL.fullmatch(old["label"]), _LIST_LABEL.fullmatch(new["label"])
            if a and b and a[1] == b[1] and old["numeric"][1] == new["numeric"][1]:
                matched.add(i)
    old_movements = Counter(_movement_key(s) for s in old_slots)
    new_movements = Counter(_movement_key(s) for s in new_slots)
    for i, slot in enumerate(old_slots):
        if i in scope_changes:
            yield slot
            continue
        if i in matched or slot["numeric"] in present:
            continue
        key = slot["key"]
        if key and key in new_text and (len(new_slots) >= len(old_slots) or new_keys[key] >= old_keys[key]):
            continue
        # A change in sign or wording can preserve a unique change amount/rate
        # in the same paired sentence. Repeated measures require stronger evidence.
        movement = _movement_key(slot)
        if movement and old_movements[movement] == new_movements[movement] == 1:
            continue
        yield slot


def _unit(loc, suffix, kind, before, after, span, new_span, ctx, slot=None):
    a, b = span
    c, d = new_span or (None, None)
    old = before[a:b]
    return {"unit": loc + suffix, "loc": loc, "kind": kind, "text": old, "new": after[c:d] if c is not None else "",
            "start": a + slot["start"] if slot else a, "end": a + slot["end"] if slot else b,
            "sentence_start": a, "sentence_end": b, "new_start": c, "new_end": d,
            "value": slot["value"] if slot else "", "slot_label": slot["label"] if slot else "",
            "slot_idx": slot["idx"] if slot else None,
            "subjects": subjects(old, row_label=ctx.row_label, table_title=ctx.table_title)}


def deleted_units(before, after, *, loc, kind="paragraph", ctx=None):
    """Return original sentence and number ranges lost in the accepted view of an element."""
    ctx = ctx or UnitContext()
    if before == after or not before.strip():
        return []
    if kind == "cell":
        old_cell, new_cell = before.strip(), after.strip()
        if old_cell in BLANKISH or PLACEHOLDER.fullmatch(old_cell):
            return []
        _, old_slots = skeleton(before, ctx.terms)
        # A narrative cell may contain amounts as well as independent sentences.
        # Numeric cells start with their value and end it at a measurement boundary.
        numeric_cell = (old_slots and len(split_sentences(before)) == 1 and not audit_qualifications(before)
                        and re.fullmatch(r"\s*(?:约|人民币|[¥￥$（(])*\s*",before[:old_slots[0]["start"]])
                        and re.match(r"\s*(?:亿元|万元|元|次|个)?\s*(?:$|[（(【\[，,/%％）)])",
                                     before[old_slots[0]["end"]:]))
        if numeric_cell:
            _, new_slots = skeleton(after, ctx.terms)
            full = (0, len(before))
            target = (0, len(after))
            if new_cell in BLANKISH or (not new_slots and PLACEHOLDER.search(new_cell)):
                return [_unit(loc, "", "cell", before, after, full, target, ctx)]
            if len(old_slots) > 1:
                present = {s["numeric"] for s in new_slots}
                return [_unit(loc, "", "cell_number", before, after, full, target, ctx, slot)
                        for slot in _lost_slots(old_slots, new_slots, new_cell, present)]
            # A single monetary value replaced by another is a numeric update.
            if new_slots:
                return []
    elif kind not in {"paragraph", "p"}:
        raise ValueError(f"Unknown deletion unit context: {kind}")

    old_spans, new_spans = split_sentences(before), split_sentences(after)
    old_texts = [before[a:b] for a, b in old_spans]
    new_texts = [after[a:b] for a, b in new_spans]
    old = [skeleton(t, ctx.terms) for t in old_texts]
    new = [skeleton(t, ctx.terms) for t in new_texts]
    pairs = align([sk for sk, _ in old], [sk for sk, _ in new], old_texts, new_texts, ctx.tau)
    present = {slot["numeric"] for _, slots in new for slot in slots}
    series = Counter(key for text, (_, slots) in zip(new_texts, new) for _, key in _series_slots(text, slots))
    named_series = {}
    for j, (text, (_, slots)) in enumerate(zip(new_texts, new)):
        for key, group in _pure_series(text,slots,original=False):
            named_series.setdefault(key, []).append((j,group))
    original_series = [next(_pure_series(t, slots, original=True), None)
                       for t, (_, slots) in zip(old_texts, old)]
    source_counts = Counter(pure[0] for pure in original_series if pure)
    # A paragraph rewrite can absorb a whole sentence into a longer one.
    # Reserve verbatim occurrences already accounted for by paired originals,
    # so deleting one of two identical sentences still reports exactly one.
    remaining = {}
    out = []
    for i, j in pairs.items():
        collapsed = _latest_only_series(old_texts[i], old[i][1], new_texts, new, ctx.terms)
        if collapsed:
            latest, historical = collapsed
            for idx in historical:
                slot = old[i][1][idx]
                if slot["numeric"] not in present:
                    out.append(_unit(loc, f"#s{i + 1}n{slot['idx']}", "number", before, after,
                                     old_spans[i], new_spans[latest], ctx, slot))
            continue
        pure = original_series[i]
        if pure and source_counts[pure[0]] == len(named_series.get(pure[0],())) == 1:
            target, group = named_series[pure[0]][0]
            old_values = [s["numeric"] for s in pure[1]]
            target_values = [s["numeric"] for s in group]
            if old_values[:-1] == target_values[:-1]:
                continue  # Same named series, unchanged historical slots, updated last period.
            if len(group) < len(pure[1]) and set(old_values[:-1]).intersection(target_values):
                absent = Counter(old_values) - Counter(target_values)
                if target_values[-1] not in old_values:
                    absent[old_values[-1]] -= 1
                for slot in pure[1]:
                    if absent[slot["numeric"]] > 0:
                        out.append(_unit(loc, f"#s{i + 1}n{slot['idx']}", "number", before, after,
                                         old_spans[i], new_spans[target], ctx, slot))
                        absent[slot["numeric"]] -= 1
                continue
        if j is None:
            text = old_texts[i].strip()
            if text not in remaining:
                used = sum(min(old_texts[k].count(text), new_texts[v].count(text))
                           for k, v in pairs.items() if v is not None)
                remaining[text] = after.count(text) - used
            if remaining[text] > 0:
                remaining[text] -= 1
            elif is_content(old_texts[i]):
                out.append(_unit(loc, f"#s{i + 1}", "sentence", before, after, old_spans[i], None, ctx))
        elif old_texts[i] != new_texts[j]:
            for idx, fact in missing_audit_qualifications(old_texts[i], after):
                unit = _unit(loc, f"#s{i + 1}a{idx}", "audit_qualification", before, after,
                             old_spans[i], new_spans[j], ctx)
                a, b = fact["start"], fact["end"]
                unit.update(start=old_spans[i][0]+a, end=old_spans[i][0]+b, value=old_texts[i][a:b],
                            original_period=fact["period"], status=fact["status"])
                out.append(unit)
            for slot in _lost_slots(old[i][1], new[j][1], new_texts[j], present, series, old_texts[i], ctx.terms):
                out.append(_unit(loc, f"#s{i + 1}n{slot['idx']}", "number", before, after,
                                 old_spans[i], new_spans[j], ctx, slot))
    return out


def _row_mark(tr, kind, author):
    return any(mark.get(q("author")) == author for mark in tr.findall(q("trPr") + "/" + q(kind)))


def row_is_inserted(tr, author):
    return _row_mark(tr, "ins", author)


def row_deleted(tr, author):
    """Count original non-continuation rows deleted structurally or entirely in authored runs."""
    original = False
    retained = False
    structurally_deleted = _row_mark(tr, "del", author)
    if row_is_inserted(tr, author):
        return False
    for cell in tr.findall(q("tc")):
        merge = cell.find(q("tcPr") + "/" + q("vMerge"))
        if merge is not None and merge.get(q("val"), "continue") == "continue":
            continue
        for node in cell.iter(q("t"), q("delText")):
            if not (node.text or "").strip():
                continue
            before = after = True
            under_deletion = False
            for ancestor in node.iterancestors():
                if ancestor is tr:
                    break
                if ancestor.tag in {q("txbxContent"), q("drawing"), q("pict")}:
                    before = after = False
                    break
                if ancestor.tag in {q("del"), q("moveFrom")}:
                    under_deletion = True
                    after = False
                    if ancestor.get(q("author")) != author:
                        before = False
                elif ancestor.tag in {q("ins"), q("moveTo")} and ancestor.get(q("author")) == author:
                    before = False
            if node.tag == q("delText") and not under_deletion:
                continue
            original |= before
            retained |= after
            if original and (structurally_deleted or retained):
                return structurally_deleted
    return original and not retained
