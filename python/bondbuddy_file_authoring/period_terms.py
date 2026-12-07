"""Detect reporting periods broadly, but write only complete unambiguous templates."""
from calendar import monthrange
from dataclasses import dataclass
from datetime import date
from functools import lru_cache
import re
import unicodedata


CN = {1: "一", 2: "二", 3: "三", 4: "四", 6: "六", 9: "九", 12: "十二", 30: "三十", 31: "三十一"}
SEASONS = {3: ("第一季度", "一季度"), 6: ("上半年", "半年度"), 9: ("前三季度",), 12: ("全年", "年度")}
RELATIVE_TERMS = re.compile(r"((?:最近|近)[一二两三]年及一期|(?:最近|近)一期|报告期|(?:最近|近)[一二两三]年)(各期末|各期|期末|末|内|度)?")
RANGE_LEFT = re.compile(r"(?:[至到~～—–自从于-]|[0-9])\s{0,2}$")
RANGE_RIGHT = re.compile(r"^\s{0,2}(?:[0-9至到~～—–起前后-]|以来|之前|之后|个月|报告|报表|止)")
CONDITIONAL = re.compile(r"如(?:果|遇)|若|不超过|不低于|不少于|不高于|不得|应当|须|孰低|孰高|假设|测算|预计|约定|按照|以.{0,8}为条件")
YEAR_SERIES = re.compile(r"(?<![0-9,.])(?:19|20)[0-9]{2}(?:年(?:度|末)?)?(?:\s*[、，,及和]\s*(?:19|20)[0-9]{2}(?:年(?:度|末)?)?)+(?![0-9.])")


@dataclass(frozen=True)
class PeriodTerms:
    src: tuple
    tgt: tuple
    old_end: date
    new_end: date
    transition: str


def periods(entries):
    if not isinstance(entries, list):
        return ()
    result = set()
    for entry in entries:
        if not isinstance(entry, dict) or not isinstance(entry.get("end"), str):
            return ()
        try:
            end = date.fromisoformat(entry["end"])
        except ValueError:
            return ()
        if end.month not in (3, 6, 9, 12) or end.day != monthrange(end.year, end.month)[1]:
            return ()
        result.add(end)
    return tuple(sorted(result))


def transition(src, tgt):
    if not src or not tgt or tgt[-1] <= src[-1]:
        return "other"
    if src[:-1] == tgt[:-1] and src[-1].year == tgt[-1].year and src[-1].month < tgt[-1].month < 12:
        return "replace_latest"
    if tgt[:-1] == src:
        return "append"
    if set(tgt[:-1]) <= set(src) and tgt[-1].month == 12 and src[-1].year == tgt[-1].year:
        return "window_shift"
    return "other"


def terms(data):
    src = periods(data.get("source_reporting_periods"))
    tgt = periods(((data.get("target") or {}).get("details") or {}).get("target_reporting_periods"))
    if not src or not tgt:
        raise ValueError("PERIOD_UNVERIFIED")
    return PeriodTerms(src, tgt, src[-1], tgt[-1], transition(src, tgt))


def _n(old, value):
    return str(value).zfill(len(old)) if old.isascii() and old.isdigit() else CN[value]


@lru_cache(maxsize=24)
def _templates(d):
    y, m, day = d.year, d.month, d.day
    month = rf"(?P<m>0?{m})"
    ymd = rf"{y}年{month}月(?P<d>{day})日"
    quarter = CN[m // 3]
    season = "|".join(SEASONS[m])
    patterns = (
        ("ended", rf"截至{ymd}止(?P<n>[0-9一二两三四六九十]+)个月(?:期间)?"),
        ("date_range", rf"{y}年1月1日至(?:{y}年)?{month}月(?P<d>{day})日"),
        ("flow", rf"{y}年1(?:月)?(?:至|[-—–~～]){month}月份?"),
        ("day", ymd), ("end", rf"{y}年{month}月(?:末|底)"),
        ("numeric", rf"{y}(?P<sep>[./-]){month}(?P=sep)(?P<d>{day})"),
        ("quarter", rf"{y}年(?P<prefix>第?){quarter}季度末"),
        ("season", rf"{y}年(?P<s>{season})"),
    )
    return tuple((name, re.compile(pat)) for name, pat in patterns)


@lru_cache(maxsize=24)
def _detection(d):
    y, m = d.year, d.month
    cn_year = "".join("〇一二三四五六七八九"[int(x)] for x in str(y)).replace("〇", "[〇零○]")
    broad = rf"(?:{y}|{cn_year})\s*年\s*(?:(?:1|一)\s*月?\s*[-—–~～至]\s*)?(?:0?{m}|{CN[m]})\s*月(?:份|末|底|(?:[0-9]{{1,2}}|[一二三四五六七八九十]+)日)?"
    other = rf"{y}年(?:上半年末|半年末|年中|年末|年底)" if m in (6, 12) else r"(?!)"
    if m == 6:
        other = rf"{y}年(?:上半年末|半年末)|{y}年中"
    elif m == 12:
        other = rf"{y}年(?:末|底|度|全年)"
    return tuple(pattern for _, pattern in _templates(d)) + (re.compile(broad), re.compile(other))


def detect_old(text, t):
    # Keep offsets in the original string. Compatibility characters expanding to
    # multiple code points cannot participate in a write template.
    normalized = "".join(v if len(v := unicodedata.normalize("NFKC", ch)) == 1 else ch for ch in text)
    spans = sorted({m.span() for pat in _detection(t.old_end) for m in pat.finditer(normalized)},
                   key=lambda a: (a[0], -a[1]))
    result = []
    for start, end in spans:
        if not result or start >= result[-1][1]:
            result.append((start, end))
        elif end > result[-1][1]:
            result[-1] = (result[-1][0], end)
    return result


def moved_out(t):
    """Source periods dropped from the window, excluding the previous latest period."""
    return frozenset(t.src) - frozenset(t.tgt) - {t.old_end}


_UNMATCHED_PERIOD = re.compile(
    r"(?:19|20)[0-9]{2}(?=\s*(?:年|[./-]\d|[、及和]))|[〇零○一二三四五六七八九]{4}\s*年"
    r"|[0-9一二三四五六七八九十]+\s*(?:月份?|季度|年(?:度|末|底)?)|上半年|下半年|全年"
)
_DAY_SUFFIX = re.compile(r"月\s*([0-9]{1,2}|[一二三四五六七八九十]+)日$")


def period_window_ok(text, t):
    """Require evidence for every period in the original text or column heading."""
    text = unicodedata.normalize("NFKC", text)
    if RELATIVE_TERMS.search(text):
        return False
    spans = []
    for end in moved_out(t):
        for pattern in _detection(end):
            for match in pattern.finditer(text):
                # DETECT deliberately recognizes arbitrary days of the month
                # for review. Only the actual period end authorizes deletion.
                day = _DAY_SUFFIX.search(match[0])
                if day and day[1] not in {str(end.day), CN.get(end.day)}:
                    return False
                spans.append(match.span())
    if not spans:
        return False
    # Mask all recognized spans. A second, unknown or still-current period
    # cannot authorize deletion even when it follows a genuinely obsolete one.
    remaining = list(text)
    for start, stop in spans:
        remaining[start:stop] = " " * (stop - start)
    return not _UNMATCHED_PERIOD.search("".join(remaining))


def _replacement(kind, match, t):
    new = t.new_end
    if kind == "quarter":
        return f"{new.year}年{match['prefix']}{CN[new.month // 3]}季度末"
    if kind == "season":
        return f"{new.year}年{SEASONS[new.month][0]}"
    changes = {"m": new.month, "d": new.day}
    if kind == "ended":
        if match["n"] not in (str(t.old_end.month), CN[t.old_end.month]):
            return None
        changes["n"] = new.month
    result = match[0]
    for key in reversed(tuple(match.groupdict())):
        if key in changes:
            start, end = match.span(key)
            result = result[:start] + _n(match[key], changes[key]) + result[end:]
    return result


def rewrite_period(text, t):
    if t.transition != "replace_latest":
        return None, "PERIOD_TRANSITION"
    spans = detect_old(text, t)
    if not spans:
        return None, "NO_OLD_PERIOD"
    result, position = [], 0
    for start, end in spans:
        left, right = text[:start], text[end:]
        if ((RANGE_LEFT.search(left) and not left.rstrip().endswith("截至")) or RANGE_RIGHT.match(right)):
            return None, "PERIOD_BOUNDARY"
        original = text[start:end]
        for kind, pattern in _templates(t.old_end):
            if match := pattern.fullmatch(original):
                new = _replacement(kind, match, t)
                if new is not None:
                    break
        else:
            return None, "PERIOD_FORM_NOT_IN_TEMPLATES"
        result.extend((text[position:start], new))
        position = end
    return "".join(result) + text[position:], None


def strip_years(text):
    return YEAR_SERIES.sub(" ", text)


def explicit_old(text, t, definitions, labels=(), *, protected=False):
    """Return original text plus an unresolved count for unsupported relative slots."""
    unresolved = 0
    clauses = re.split(r"([，,；;：:。！!？?])", text)
    for index in range(0, len(clauses), 2):
        clause = clauses[index]
        context = "".join(clauses[:index])
        def replace(m):
            nonlocal unresolved
            left, right = clause[:m.start()], clause[m.end():]
            quoted = any((context + left).rfind(opening) > (context + left).rfind(closing)
                         for opening, closing in (("“", "”"), ("「", "」"), ("《", "》"))) or (context + left).count('"') % 2
            time_adverb = left.strip() in ("", "截至", "截止", "于", "在") and not right.strip() and index+1<len(clauses) and clauses[index+1] in ("，",",")
            metric_slot = any(right.startswith(label) for label in labels if label)
            if protected or quoted or CONDITIONAL.search(clause) or not (time_adverb or metric_slot):
                unresolved += 1
                return m[0]
            stem, suffix = m.groups()
            point = (suffix or "").endswith("末")
            def label(d):
                if d.month == 12:
                    return f"{d.year}年末" if point else f"{d.year}年度"
                return f"{d.year}年{d.month}月末" if point else f"{d.year}年1-{d.month}月"
            if stem in ("最近一期", "近一期"):
                return label(t.old_end)
            dates = t.src
            if stem != "报告期":
                n = next((v for ch, v in {"一": 1, "二": 2, "两": 2, "三": 3}.items() if ch in stem), None)
                annual = [d for d in dates if d.month == 12]
                if n is None or len(annual) < n:
                    unresolved += 1
                    return m[0]
                dates = annual[-n:] + ([t.old_end] if "及一期" in stem and t.old_end.month != 12 else [])
            values = [label(d) for d in dates]
            return "、".join(values[:-1]) + ("及" if len(values) > 1 else "") + values[-1]
        clauses[index] = RELATIVE_TERMS.sub(replace, clause)
    return "".join(clauses), unresolved
