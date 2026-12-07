"""Recognize dates and reporting intervals while keeping offsets into the original text."""

import calendar
from datetime import date
from functools import lru_cache
import re


_YEAR = r"[12][0-9]{3}"
_MD = r"[0-9]{1,2}"
_TO = r"(?:至|到|[-—–−~])"
_CN_DAY = rf"{_YEAR}年{_MD}月{_MD}[日号]"
_ISO_DAY = rf"{_YEAR}[-./]{_MD}[-./]{_MD}(?![0-9])"
_STOCK_SUFFIX = r"(?:末|底|初)"
_QUARTER = r"[一二三四1-4]"
_FORMS = (
    ("days", rf"(?:{_CN_DAY}|{_ISO_DAY})(?:起)?{_TO}(?:{_CN_DAY}|{_ISO_DAY}|{_MD}月{_MD}[日号])"),
    ("from_year_start", rf"(?:{_YEAR}年?)?年初至(?:{_CN_DAY}|{_ISO_DAY}|(?:{_YEAR}年)?{_MD}月(?:{_MD}[日号]|末|底))"),
    ("months", rf"{_YEAR}年{_MD}月?{_TO}(?:{_YEAR}年)?{_MD}月份?(?:末|底)?"),
    ("years", rf"{_YEAR}年?{_TO}{_YEAR}年度?"),
    ("ytd", rf"(?:{_YEAR}年?)?年初至今"),
    ("day", rf"(?:{_CN_DAY}|{_ISO_DAY})"),
    ("month_edge", rf"{_YEAR}年{_MD}月{_STOCK_SUFFIX}"),
    ("year_edge", rf"{_YEAR}年{_STOCK_SUFFIX}"),
    ("quarter", rf"{_YEAR}年?(?:前{_QUARTER}(?:个)?季度|第?{_QUARTER}季度?|[Qq][1-4])(?:末|底)?"),
    ("half", rf"{_YEAR}年(?:上|下|前|后)半年(?:末|底)?"),
    ("month", rf"{_YEAR}年{_MD}月份?"),
    ("year", rf"{_YEAR}年度?"),
    # A missing year remains visible as an unresolved period instead of two amounts.
    ("no_year", rf"{_MD}月?{_TO}{_MD}月份?|{_MD}月(?:{_MD}[日号]|{_STOCK_SUFFIX})"),
    ("header_suffix", r"(?<=/)(?:年度|年末|年初)"),
)
_RELATIVE = {
    "最近一期", "最近一期末", "最近一期期末", "最新一期", "最新一期末", "近一期", "近一期末",
    "报告期", "报告期末", "报告期各期末", "报告各期末", "本期", "本期末", "上年同期",
}
_WIDTH = str.maketrans({c: c - 0xFEE0 for c in range(0xFF01, 0xFF5F)})
_QUARTER_NUMBER = str.maketrans("一二三四", "1234")
_AS_OF = re.compile(r"^(?:截至到?|截止至?|截止到)")
_YEAR_LIST_PREFIX = re.compile(rf"(?<!\d)((?:{_YEAR}(?:、|,|和|及|以及))+)$")


@lru_cache(maxsize=32)
def _scanner(terms):
    forms = [rf"(?P<{kind}>{pattern})" for kind, pattern in _FORMS]
    alternatives = "|".join(re.escape(term) for term in sorted(_RELATIVE.union(terms), key=lambda t: (-len(t), t)))
    forms.append(rf"(?P<relative>{alternatives})")
    return re.compile(r"(?<![0-9])(?:截至到?|截止到|截止至?)?(?:" + "|".join(forms) + ")")


def _date_range(start, end):
    return {"start": start.isoformat(), "end": end.isoformat()} if start <= end else None


def _month_end(year, month):
    return date(year, month, calendar.monthrange(year, month)[1])


def _term_period(value, glossary, seen):
    if isinstance(value, dict) and "end" in value:
        try:
            end = date.fromisoformat(value["end"])
            if "start" in value:
                return _date_range(date.fromisoformat(value["start"]), end)
            return {"end": end.isoformat()}
        except (TypeError, ValueError):
            return None
    if not isinstance(value, str) or not value.strip():
        return None
    return _single(_scan(value, glossary, seen))


def _resolve(token, kind, glossary, seen, as_of):
    if kind == "relative":
        if token in seen:
            return None
        return _term_period(glossary.get(token), glossary, seen | {token})
    if kind == "quarter":
        # The ordinal can immediately follow the four-digit year, as in "2024一季度".
        ordinal = re.search(_QUARTER, token[4:])[0]
        values = [int(token[:4]), int(ordinal.translate(_QUARTER_NUMBER))]
    else:
        values = [int(x) for x in re.findall("[0-9]+", token)]
    if kind == "ytd":
        for key in ("年初至今", "最近一期末", "报告期末"):
            if key not in seen and key in glossary:
                cutoff = _term_period(glossary[key], glossary, seen | {key})
                if cutoff is not None:
                    end = date.fromisoformat(cutoff["end"])
                    if not values or values[0] == end.year:
                        return _date_range(date(end.year, 1, 1), end)
        return None
    if kind in {"no_year", "header_suffix"}:
        return None
    year = values[0]
    try:
        if kind == "days":
            start = date(*values[:3])
            end = date(*values[3:]) if len(values) == 6 else date(year, *values[3:])
            return _date_range(start, end)
        if kind == "from_year_start":
            first, last = token.split("至")
            year_prefix = re.match(_YEAR, first)
            end_parts = [int(part) for part in re.findall("[0-9]+", last)]
            if re.match(_YEAR, last):
                end_year = end_parts.pop(0)
            elif year_prefix:
                end_year = int(year_prefix[0])
            else:
                return None
            start_year = int(year_prefix[0]) if year_prefix else end_year
            end = date(end_year, *end_parts) if len(end_parts) == 2 else _month_end(end_year, end_parts[0])
            return _date_range(date(start_year, 1, 1), end)
        if kind == "months":
            start = date(year, values[1], 1)
            end_year = values[2] if len(values) == 4 else year
            end = _month_end(end_year, values[-1])
            if token.endswith(("末", "底")):
                return {"end": end.isoformat()} if start <= end else None
            return _date_range(start, end)
        if kind == "years":
            return _date_range(date(year, 1, 1), date(values[1], 12, 31))
        if kind == "day":
            return {"end": date(*values).isoformat()}
        if kind == "month_edge":
            edge = date(year, values[1], 1) if token.endswith("初") else _month_end(year, values[1])
            return {"end": edge.isoformat()}
        if kind == "year_edge":
            edge = date(year, 1, 1) if token.endswith("初") else date(year, 12, 31)
            return {"end": edge.isoformat()}
        if kind == "quarter":
            quarter = values[1]
            start_month = 1 if "前" in token else (quarter - 1) * 3 + 1
            end_month = quarter * 3
        elif kind == "half":
            start_month = 1 if "上" in token or "前" in token else 7
            end_month = start_month + 5
        elif kind == "month":
            start_month = end_month = values[1]
        else:
            start_month, end_month = 1, 12
        end = _month_end(year, end_month)
        if token.endswith(("末", "底")) or as_of:
            return {"end": end.isoformat()}
        return _date_range(date(year, start_month, 1), end)
    except ValueError:
        # Keep malformed observations such as a non-leap February 29 unresolved.
        return None


def _scan(text, glossary, seen):
    if not text:
        return []
    folded = text.translate(_WIDTH)
    offsets = None
    if any(c.isspace() for c in folded):
        offsets = [i for i, c in enumerate(folded) if not c.isspace()]
        folded = "".join(folded[i] for i in offsets)

    def observation(start, end, period):
        if offsets is not None:
            start, end = offsets[start], offsets[end - 1] + 1
        return {"raw": text[start:end], "start": start, "end": end, "period": period}

    # A case glossary can contain issuer names and definitions outside the period domain.
    terms = tuple(sorted(k for k in glossary if k and any(c in k for c in "年月期季")))
    result = []
    previous_end = 0
    for match in _scanner(terms).finditer(folded):
        kind = match.lastgroup
        token = match[kind]
        period = _resolve(token, kind, glossary, seen, bool(_AS_OF.match(match[0])))
        if kind in {"no_year", "header_suffix"} and result and folded[previous_end:match.start()] == "/":
            # A common mixed income/balance-sheet heading is "2026年1-6月/6月末".
            previous = result[-1]["period"]
            if previous:
                year = previous["end"][:4]
                expanded = year + ("" if token.startswith("年") else "年") + token
                full = _scanner(()).fullmatch(expanded)
                if full:
                    period = _resolve(expanded, full.lastgroup, glossary, seen, False)
        if kind in {"year", "year_edge"}:
            # In "2023、2024和2025年末" the suffix applies to all listed years.
            prefix = _YEAR_LIST_PREFIX.search(folded, previous_end, match.start())
            if prefix:
                for year in re.finditer(_YEAR, prefix[0]):
                    start = prefix.start() + year.start()
                    inherited = _resolve(year[0] + token[4:], kind, glossary, seen, False)
                    result.append(observation(start, start + 4, inherited))
        result.append(observation(match.start(), match.end(), period))
        previous_end = match.end()
    return result


def _single(observations):
    if not observations:
        return None
    first = observations[0]["period"]
    return first if all(o["period"] == first for o in observations) else None


def scan_periods(text, *, glossary_terms=None):
    """Return each period mention in document order, with half-open source offsets."""
    return _scan(text or "", glossary_terms or {}, frozenset())


def parse_period(text, *, glossary_terms=None):
    """Return one unambiguous period. Keep conflicting table-header periods separate."""
    return _single(scan_periods(text, glossary_terms=glossary_terms))
