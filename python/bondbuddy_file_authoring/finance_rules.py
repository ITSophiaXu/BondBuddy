"""Evidence checks for projected statement rows and keyed note tables."""
from collections import defaultdict
from decimal import Decimal

from . import numfmt
from .finance_labels import account, compact, rulepack
from .formula_fp import Column, fingerprint_and_compute


class Facts:
    def __init__(self, ledger):
        self.by_key = defaultdict(list)
        self.by_label = defaultdict(list)
        self.records = ledger["records"]
        for r in self.records:
            self.by_label[r["label"]].append(r)
            if r["account"] and r["kind"] != "quarter":
                self.by_key[r["format"], r["scope"], r["account"], r["kind"], r["period"]].append(r)

    def unique(self, form, scope, key, kind, period):
        entries = self.by_key.get((form, scope, key, kind, period), ())
        if not entries or any(r["restated"] for r in entries):
            return None
        # If both opening and prior reported end appear in the same statement,
        # use the reported end only when they agree. Never merge across sources.
        original = [r for r in entries if not r["opening"]]
        if original and len({(r["material"], r["sheet"], r["value_yuan"]) for r in entries}) == 1:
            entries = original
        return entries[0] if len(entries) == 1 else None


def f1(label, table, historical, target, facts, old_cell, column):
    match = account(label, table["format"])
    if not match or not table["unit"] or not table["scope"]:
        return None, "F1_CONTEXT"
    key, statement = match
    kind = "point" if statement == "balance_sheet" else "flow"
    src = facts.unique(table["format"], table["scope"], key, kind, target)
    if src is None:
        return None, "F1_SOURCE_NOT_UNIQUE"
    possible_signs, anchors = {1, -1}, []
    for period, text in historical:
        ref = facts.unique(table["format"], table["scope"], key, kind, period)
        if ref is None:
            continue
        parsed = numfmt.parse(text)
        if not parsed:
            return None, "F1_INVALID_HISTORY"
        shown = numfmt.numeric(text, amount_column=True)
        places = 0 if parsed[0] == "DASH" else parsed[1].places
        ref_value = numfmt.convert(Decimal(ref["value_yuan"]), "元", table["unit"])
        possible_signs &= {sign for sign in (1, -1) if numfmt.close(shown, ref_value * sign, places)}
        anchors.append(ref["loc"])
    if not anchors or not possible_signs:
        return None, "F1_HISTORY_MISMATCH" if anchors else "F1_HISTORY_MISSING"
    current = numfmt.convert(Decimal(src["value_yuan"]), "元", table["unit"])
    if len(possible_signs) != 1 and current != 0:
        return None, "F1_SIGN_UNPROVEN"
    style = numfmt.column_fmt(column)
    if style is None:
        return None, "NUM_FMT_INCONSISTENT"
    target_style, reason = numfmt.target_fmt(old_cell, style)
    if not target_style or target_style.pct:
        return None, reason or "F1_COLUMN_NOT_AMOUNT"
    sign = 1 if 1 in possible_signs else -1
    value = numfmt.render(current * sign, target_style, numfmt.zero_style(old_cell, column))
    if value is None:
        return None, "NUM_FMT_UNKNOWN"
    return value, {"account": key, "kind": kind, "format": table["format"], "scope": table["scope"],
                   "issuer": src["issuer"], "unit": table["unit"], "period": target, "loc": src["loc"],
                   "sign": sign, "history": anchors}


SHARE_DENOMS = ("@table_total", "BS.assets_total", "BS.liab_total", "BS.ca_total", "BS.nca_total",
                "BS.cl_total", "BS.ncl_total", "BS.equity_total", "IS.revenue", "IS.total_revenue", "IS.cost", "IS.profit_total")


def share_fingerprint(history, inputs, places):
    # Identifiers validated by the arithmetic parser are distinct from source labels.
    expressions = ["NUM / " + ("TABLE_TOTAL" if d == "@table_total" else d) + " * 100" for d in SHARE_DENOMS]
    return fingerprint_and_compute(expressions, history, inputs, places, minimum=1)


def change_fingerprint(history, inputs, places, rate):
    if rate and any(c.inputs.get("PREV", 0) <= 0 for c in history) or rate and inputs.get("PREV", 0) <= 0:
        return None, "F5_DENOM_UNPROVEN"
    variants = ["(CUR - PREV) / PREV * 100", "(CUR - PREV) / ABS(PREV) * 100"] if rate else ["CUR - PREV"]
    return fingerprint_and_compute(variants, history, inputs, places, minimum=1)


def indicator_fingerprint(label, form, history, inputs, places, interim):
    candidates = []
    for name, spec in rulepack("indicators").items():
        if name == "excluded" or label not in spec["names"] or spec.get("format", form) != form:
            continue
        for expr in spec["f"]:
            expanded = [expr]
            for alias in ("DEBT", "ASSETS"):
                if alias in spec:
                    expanded = [old.replace(alias, "(" + value + ")") for old in expanded for value in spec[alias]]
            if "average" in spec:
                # Each candidate sees a separately named prior balance. Missing
                # prior data invalidates that candidate for that column.
                for alias in ("BS.assets_total", "BS.equity_total", "BS.ar", "BS.inventory"):
                    if any(alias in old for old in expanded):
                        expanded += [old.replace(alias, "((" + alias + " + OPEN_" + alias + ") / 2)")
                                     for old in expanded if alias in old]
            if "months" in spec.get("annualize", ()):
                expanded += ["(" + old + ") * 12 / MONTHS" for old in expanded]
            candidates.extend(expanded)
    return fingerprint_and_compute(candidates, history, inputs, places, minimum=2, interim=interim)


def note_grid(rows, key_sets, value_names):
    """Validate keys, numeric column and total before offering an F6 mapping."""
    for h, row in enumerate(rows[:4]):
        cells = list(map(compact, row))
        keys = [[i for i, s in enumerate(cells) if s in group] for group in key_sets]
        vals = [i for i, s in enumerate(cells) if s in value_names]
        if all(len(matches) == 1 for matches in keys) and len(vals) == 1:
            break
    else:
        return None, "F6_COLUMN_UNMAPPED"
    if not keys:
        return None, "F6_ROW_KEY_NOT_UNIQUE"
    keycols, col = [indices[0] for indices in keys], vals[0]
    mapped, total = {}, None
    for r, row in enumerate(rows[h + 1:], h + 1):
        if not any(map(compact, row)):
            continue
        if len(row) <= max(col, *keycols):
            return None, "F6_NOTE_VALUE_UNPARSEABLE"
        key = tuple(compact(row[k]) for k in keycols)
        value = numfmt.numeric(row[col], amount_column=True)
        if value is None:
            return None, "F6_NOTE_VALUE_UNPARSEABLE"
        if any(s in {"合计", "总计"} for s in key):
            if total is not None:
                return None, "F6_NOTE_NOT_SELF_CONSISTENT"
            total = (value, r, col)
        else:
            if not all(key) or key in mapped:
                return None, "F6_ROW_KEY_NOT_UNIQUE"
            mapped[key] = (value, r, col)
    if not total or not mapped or sum(v[0] for v in mapped.values()) != total[0]:
        return None, "F6_NOTE_NOT_SELF_CONSISTENT"
    mapped[("@total",)] = total
    return mapped, None
