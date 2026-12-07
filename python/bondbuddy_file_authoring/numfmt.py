"""Strict, reversible display formats for monetary cells and indicators."""
from dataclasses import dataclass
from decimal import Decimal, ROUND_HALF_UP, localcontext
import re


DASHES = frozenset(("-", "－", "—", "–", "——"))
POW = {"元": 0, "千元": 3, "万元": 4, "百万元": 6, "亿元": 8}
DIGITS = re.compile(r"(?P<sign>-?)(?P<int>[0-9]{1,3}(?:,[0-9]{3})+|[0-9]+)(?:\.(?P<frac>[0-9]+))?")


@dataclass(frozen=True)
class Fmt:
    thousands: bool | None
    places: int
    neg: str | None
    pct: bool


def parse(text):
    s = str(text).strip()
    if s in DASHES:
        return "DASH", s
    if not s or len(s) > 80:
        return None
    negative, pct = None, False
    if s.endswith("%"):
        pct, s = True, s[:-1]
    if s.startswith("(") and s.endswith(")"):
        negative, s = ("paren_outer_pct" if pct else "paren"), s[1:-1]
        if s.endswith("%") and not pct:
            pct, s = True, s[:-1]
    match = DIGITS.fullmatch(s)
    if not match or (negative and match["sign"]):
        return None
    if match["sign"]:
        negative = "minus"
    digits = match["int"].replace(",", "")
    value = Decimal(digits + ("." + match["frac"] if match["frac"] else ""))
    grouping = "," in match["int"] if len(digits) >= 4 else None
    fmt = Fmt(grouping, len(match["frac"] or ""), negative, pct)
    return (value.copy_negate() if negative else value), fmt


def numeric(text, *, amount_column):
    p = parse(text)
    if p is None:
        return None
    if p[0] == "DASH":
        return Decimal(0) if amount_column else None
    return p[0]


def column_fmt(cells, table_cells=()):
    formats = [p[1] for cell in cells if (p := parse(cell)) and p[0] != "DASH"]
    styles = {(f.places, f.pct) for f in formats}
    grouping = {f.thousands for f in formats if f.thousands is not None}
    negatives = {f.neg for f in formats if f.neg}
    if len(styles) != 1 or len(grouping) > 1 or len(negatives) > 1:
        return None
    places, pct = styles.pop()
    if not negatives:
        negatives = {p[1].neg for cell in table_cells if (p := parse(cell))
                     and p[0] != "DASH" and p[1].pct == pct and p[1].neg}
    return Fmt(next(iter(grouping), None), places, next(iter(negatives)) if len(negatives) == 1 else None, pct)


def target_fmt(cell_text, col):
    p = parse(cell_text)
    if p is None:
        return None, "NUM_UNPARSEABLE"
    if p[0] == "DASH":
        return (col, None) if col else (None, "NUM_FMT_UNKNOWN")
    f = p[1]
    if col is None:
        return f, None
    if f.places != col.places or f.pct != col.pct or (
            f.thousands is not None and col.thousands is not None and f.thousands != col.thousands):
        return None, "NUM_FMT_INCONSISTENT"
    return Fmt(f.thousands if f.thousands is not None else col.thousands, f.places, f.neg or col.neg, f.pct), None


def zero_style(current, column):
    if (p := parse(current)) and (p[0] == "DASH" or p[0] == 0):
        return str(current).strip()
    styles = {str(cell).strip() for cell in column if (p := parse(cell)) and (p[0] == "DASH" or p[0] == 0)}
    return next(iter(styles)) if len(styles) == 1 else None


def at_display(value, places):
    with localcontext() as ctx:
        ctx.prec = max(32, len(value.as_tuple().digits) + places + 2, value.adjusted() + places + 2)
        return value.quantize(Decimal(1).scaleb(-places), rounding=ROUND_HALF_UP)


def render(value, fmt, zero_token):
    if fmt is None or not value.is_finite():
        return None
    rounded = at_display(value, fmt.places)
    if not rounded:
        return zero_token
    if fmt.thousands is None and abs(rounded) >= 1000 or rounded < 0 and not fmt.neg:
        return None
    body = format(abs(rounded), ("," if fmt.thousands else "") + f".{fmt.places}f")
    suffix = "%" if fmt.pct else ""
    if rounded < 0 and fmt.neg == "paren_outer_pct":
        return "(" + body + ")" + suffix
    if rounded < 0 and fmt.neg == "paren":
        return "(" + body + suffix + ")"
    return ("-" if rounded < 0 else "") + body + suffix


def convert(value, unit_from, unit_to):
    return value.scaleb(POW[unit_from] - POW[unit_to])


def close(a, b, places):
    return abs(a - b) <= Decimal(5).scaleb(-places - 1)
