"""Financial number parsing and comparison for the update evaluator."""

from decimal import Decimal, InvalidOperation, ROUND_HALF_UP, localcontext
from functools import lru_cache
import re
import unicodedata

from .periods import scan_periods
from .config import CELL_ZERO_SYMBOLS, CURRENCY_SCALE, UNIT_LABELS


_SCALE_UNIT = r"(?:亿元|万元|元|%|倍)"
_MARKER = r"【(?:X|待人工确认|待确认|待补充)】"
_INTEGER = r"(?:[0-9]{1,3}(?:,[0-9]{3})+|[0-9]+)"
_VALUE = rf"(?:{_INTEGER}(?:\.[0-9]+)?|\.[0-9]+)"
_SINGLE = re.compile(
    rf"(?:(?P<signed>[+-]?{_VALUE})|\((?P<negative>{_VALUE})(?P<inner>{_SCALE_UNIT})?\))"
    rf"(?P<outer>{_SCALE_UNIT})?"
)
_PENDING = re.compile(rf"(?P<marker>{_MARKER})(?P<unit>{_SCALE_UNIT})?")
_WIDTH = str.maketrans({**{c: c - 0xFEE0 for c in range(0xFF01, 0xFF5F)}, ord("−"): ord("-")})
# Keep delimiters outside the returned source span. Do not join numbers across lines.
_SPACE = r"[^\S\r\n]*"
_DIGITS = rf"[0-9](?:{_SPACE}[0-9])*"
_GROUPED = rf"[0-9]{{1,3}}(?:{_SPACE},{_SPACE}[0-9]{{3}})+"
_SCAN_VALUE = rf"(?:(?:{_GROUPED}|{_DIGITS})(?:{_SPACE}\.{_SPACE}{_DIGITS})?|\.{_DIGITS})"
_SUFFIX = rf"(?:{_SPACE}{_SCALE_UNIT})?"
_SCAN_TOKEN = re.compile(
    rf"(?<![A-Za-z0-9_.])(?:{_MARKER}{_SUFFIX}|\({_SPACE}{_SCAN_VALUE}{_SUFFIX}{_SPACE}\){_SUFFIX}"
    rf"|(?:[+-]{_SPACE})?{_SCAN_VALUE}{_SUFFIX})(?![A-Za-z0-9_]|\.[0-9])"
)
_LIST_LINK = re.compile(r"\s*(?:、|,|，|和|及|以及|与|或)\s*")


_CURRENCY = r"(?:人民币)?(?:亿元|万元|元)"
_CURRENCY_NOTE = re.compile(
    rf"(?:\((?:(?:金额|货币)?单位:?)?{_CURRENCY}\)|(?:金额|货币)?单位:?{_CURRENCY})[。.，,]?$"
)


@lru_cache(maxsize=2048)
def without_currency_note(text):
    """Remove only an explicit, supported currency declaration from a title or axis label."""
    compact = "".join(unicodedata.normalize("NFKC", text or "").split())
    return _CURRENCY_NOTE.sub("", compact).rstrip("，,")


@lru_cache(maxsize=2048)
def caption_key(text):
    """Distinguish a table title from a standalone line of supported display units."""
    title = without_currency_note(text)
    note = title.strip("().。")
    note = re.sub(r"^(?:金额|货币)?单位:?", "", note)
    if note and all(word.removeprefix("人民币") in UNIT_LABELS for word in re.split(r"[、,/和及]", note)):
        return ""
    return title


@lru_cache(maxsize=2048)
def _unit_note(text, allow_bare):
    compact = "".join(unicodedata.normalize("NFKC", text or "").split()).rstrip("。.")
    match = re.search(r"\(([^()]*)\)$|((?:金额|货币)?单位):?([^():]+)$", compact)
    if not match and not allow_bare:
        return None
    if match:
        spelling = match[1] if match[1] is not None else match[3]
        explicit = bool(match[2]) or bool(re.match(r"^(?:金额|货币)?单位", spelling))
        spelling = re.sub(r"^(?:金额|货币)?单位:?", "", spelling)
        stem = compact[:match.start()].rstrip("，,")
    else:
        spelling, stem, explicit = compact, "", False
    words = [word.removeprefix("人民币") for word in re.split(r"[、,/和及]", spelling)]
    if not explicit:
        # Only a recognisable unit can make unlabelled parentheses a unit declaration.
        foreign = {"USD", "HKD", "EUR", "JPY", "GBP", "AUD", "CAD", "CHF", "SGD", "NZD", "CNY", "RMB",
                   "$", "US$", "HK$", "€", "£", "¥"}
        if not all(word in UNIT_LABELS or word.upper() in foreign or
                   re.fullmatch(r"[十百千万亿]*(?:美|港|澳|欧|日|加|新台)?元|[十百千万亿]*(?:人民币|港币|外币)", word)
                   for word in words):
            return None
    return stem, frozenset(UNIT_LABELS.get(word) for word in words)


@lru_cache(maxsize=2048)
def location_unit(row_label, header, caption, metric_unit):
    """Read the most specific printed unit, preserving unknown denominations."""
    for index, text in enumerate((row_label, header, caption)):
        note = _unit_note(text, index == 2)
        if note is None:
            continue
        _, units = note
        if index == 2 and metric_unit in ("PERCENT", "TIMES") and metric_unit not in units:
            continue
        if len(units) > 1 and None not in units:
            units = units & ({metric_unit} if metric_unit in ("PERCENT", "TIMES") else CURRENCY_SCALE.keys())
        return True, next(iter(units)) if len(units) == 1 else None
    return False, None


_UNSUPPORTED_SUFFIX = re.compile(
    r"\s*(?:[十百千万亿]*(?:(?:美|港|澳|欧|日|加|新台)元|港币|外币)"
    r"|(?:[十百千][十百千万亿]*|[万亿][十百千万亿]+)(?:人民币)?元"
    r"|(?:USD|HKD|EUR|JPY|GBP|AUD|CAD|CHF|SGD|NZD|CNY|RMB)(?![A-Za-z])|US\$|HK\$|\$|€|£|¥)",
    re.IGNORECASE,
)


def unsupported_amount_suffix(text):
    """Return a printed denomination the numeric scanner left after a bare amount."""
    match = _UNSUPPORTED_SUFFIX.match(text)
    return match[0] if match else ""


def unparsed_caption_title(caption, metric_unit):
    note = _unit_note(caption, True)
    if note is not None and location_unit("", "", caption, metric_unit) == (True, None):
        return note[0]
    return None


def unit_from_text(text):
    """Resolve a unit code, a Chinese unit, or a label naming one unambiguous unit."""
    if not text:
        return None
    if text in UNIT_LABELS.values():
        return text
    label = unicodedata.normalize("NFKC", text)
    options = {UNIT_LABELS[match[0]] for match in re.finditer(_SCALE_UNIT, label)}
    return options.pop() if len(options) == 1 else None


def column_measure(header):
    """The measure printed below a period, independent of the spelling of that period."""
    for level in reversed(unicodedata.normalize("NFKC", header).split(" / ")):
        text = re.sub(r"\s+|\([^)]*\)$", "", level)
        if text in {"金额", "余额", "数额", "账面余额", "账面价值"}:
            return "amount"
        if (text in {"占比", "占比率", "比例", "比重", "占比重", "百分比"}
                or re.fullmatch(r"占[\u3400-\u9fffA-Za-z0-9]{1,32}(?:比例|比重|百分比)", text)):
            return "share"
    return None


def _record(text, start, end, status, **fields):
    return {"status": status, "raw": text[start:end], "start": start, "end": end, **fields}


def parse_number(text, *, context, unit=None):
    """Parse a complete token, retaining the decimal precision and its displayed unit."""
    if context not in ("cell", "narrative"):
        raise ValueError("number context must be 'cell' or 'narrative'")
    text = "" if text is None else str(text)
    start = len(text) - len(text.lstrip())
    end = len(text.rstrip())
    if start >= end:
        return _record(text, 0, len(text), "blank")
    raw = re.sub(r"\s+", "", text[start:end].translate(_WIDTH))
    marker = _PENDING.fullmatch(raw)
    if marker:
        return _record(text, start, end, "marker", marker=marker["marker"],
                       unit=UNIT_LABELS.get(marker["unit"]) or unit_from_text(unit))
    if context == "cell" and text[start:end] in CELL_ZERO_SYMBOLS:
        return _record(text, start, end, "value", value=Decimal(0),
                       decimal_places=0, unit=unit_from_text(unit))

    match = _SINGLE.fullmatch(raw)
    if not match or (match["negative"] and context == "narrative") or (match["inner"] and match["outer"]):
        return _record(text, start, end, "unsupported")
    literal = match["signed"] or "-" + match["negative"]
    value = Decimal(literal.replace(",", ""))
    explicit = match["inner"] or match["outer"]
    return _record(text, start, end, "value", value=value, decimal_places=-value.as_tuple().exponent,
                   unit=UNIT_LABELS.get(explicit) or unit_from_text(unit))


def scan_numbers(text, *, context, unit=None):
    """Scan amounts, rates, bare numeric candidates and pending marks, excluding periods."""
    text = "" if text is None else str(text)
    if context not in ("cell", "narrative"):
        raise ValueError("number context must be 'cell' or 'narrative'")
    periods = scan_periods(text)
    if context == "cell":
        whole = parse_number(text, context=context, unit=unit)
        if whole["status"] != "unsupported":
            return [whole]
        # A malformed numeric cell is one unresolved position.
        if not periods and re.fullmatch(r"[0-9\s,.()+%\-−—万元亿倍]+", text.translate(_WIDTH)):
            return [whole]
    folded = text.translate(_WIDTH)
    period_index = 0
    result = []
    for match in _SCAN_TOKEN.finditer(folded):
        start, end = match.span()
        while period_index < len(periods) and periods[period_index]["end"] <= start:
            period_index += 1
        if period_index < len(periods) and periods[period_index]["start"] < end:
            continue
        token = parse_number(text[start:end], context=context)
        token["start"] += start
        token["end"] += start
        result.append(token)

    # Propagate a trailing unit only over the separators of the same enumeration.
    # Preserve nearer explicit units in mixed lists.
    next_unit = None
    next_start = len(text)
    fallback = unit_from_text(unit)
    for token in reversed(result):
        if not _LIST_LINK.fullmatch(text[token["end"]:next_start]):
            next_unit = None
        if token["status"] in ("value", "marker"):
            next_unit = token.get("unit") or next_unit
            token["unit"] = next_unit or fallback
        else:
            next_unit = None
        next_start = token["start"]
    return result


def equal_value(expected, actual):
    """Compare in the output's unit and round the reference once at output precision."""
    if not expected or not actual or expected.get("status", "value") != "value" or actual.get("status", "value") != "value":
        return False
    src, dst = expected.get("unit"), actual.get("unit")
    shift = 0
    if src != dst:
        if src not in CURRENCY_SCALE or dst not in CURRENCY_SCALE:
            return False
        shift = CURRENCY_SCALE[src] - CURRENCY_SCALE[dst]
    try:
        reference = Decimal(str(expected["value"]))
        observed = Decimal(str(actual["value"]))
        if not reference.is_finite() or not observed.is_finite():
            return False
        parts = reference.as_tuple()
        reference = Decimal((parts.sign, parts.digits, parts.exponent + shift))
        if reference == observed:
            return True
        places = actual.get("decimal_places", max(0, -observed.as_tuple().exponent))
        if not isinstance(places, int) or places < 0:
            return False
        with localcontext() as ctx:
            ctx.prec = max(len(parts.digits), reference.adjusted() + places + 2, 1)
            return reference.quantize(Decimal((0, (1,), -places)), rounding=ROUND_HALF_UP) == observed
    except (KeyError, InvalidOperation, ValueError):
        return False
