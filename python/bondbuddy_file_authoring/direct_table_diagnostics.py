"""Explain the existing F1 decision without contributing writes to the host plan."""
from collections import Counter, defaultdict
from decimal import Decimal
from functools import lru_cache

from . import numfmt
from .finance_labels import account, account_matches, compact, normalize_label, rulepack
from .finance_rules import f1
from .host_actions import mode
from .period_terms import rewrite_period


CONDITIONS = {
    "F1_SCOPE_UNDECLARED": "c1", "F1_UNIT_UNDECLARED": "c1", "F1_FORMAT_MISMATCH": "c1",
    "F1_ENTITY_NOT_ISSUER": "c1", "F1_ENTITY_UNCONFIRMED": "c1",
    "F1_LABEL_UNMATCHED": "c2", "F1_LABEL_AMBIGUOUS": "c2", "F1_PERIOD_SEMANTICS": "c3",
    "F1_NO_RECORD": "c4", "F1_MULTI_SAME_VALUE": "c4", "F1_MULTI_CONFLICT": "c4",
    "F1_NO_HISTORY": "c5", "F1_HISTORY_MISMATCH": "c5", "F1_SIGN_MIXED": "c6",
    "F1_NOT_WRITABLE": "c7", "F1_GROUP_ATOMIC": "c8", "F1_PRIOR_YEAR_COLUMN": "c9",
}
LEGACY_REASONS = {
    "F1_SOURCE_NOT_UNIQUE": ("F1_FORMAT_MISMATCH", "F1_LABEL_UNMATCHED", "F1_LABEL_AMBIGUOUS", "F1_NO_RECORD",
                             "F1_MULTI_SAME_VALUE", "F1_MULTI_CONFLICT"),
    "F1_NOT_ISSUER_STATEMENT": ("F1_TYPE_NOT_APPLICABLE:*", "F1_ENTITY_NOT_ISSUER", "F1_ENTITY_UNCONFIRMED"),
}
STATEMENTS = {"balance_sheet", "income_statement", "cash_flow"}


def ledger_record(row, ident):
    return {"id": ident, "material": row["material"], "carrier": row["source"],
            "at": row["loc"], "scope": row["scope"], "kind": row["kind"], "period": row["period"],
            "section": row.get("statement_section"), "parent_label": row.get("parent_label"),
            "unit": row["unit"], "value": row["value"], "value_yuan": row["value_yuan"]}


def display_step(row):
    places = row.get("display_places")
    if places is None:
        places = max(0, -Decimal(row["value"]).as_tuple().exponent)
    return numfmt.convert(Decimal(1).scaleb(-places), row["unit"], "元")


class DuplicateLedger:
    def __init__(self, facts, metadata=None):
        self.facts = facts
        self.metadata = metadata or {}
        self.groups = []
        self.by_key = {}
        self.ids = {id(row): "L" + str(i) for i, row in enumerate(facts.records, 1)}
        for key, rows in facts.by_key.items():
            if len(rows) < 2:
                continue
            values = [Decimal(r["value_yuan"]) for r in rows]
            equal = max(values) - min(values) <= max(display_step(r | self.metadata.get(r["loc"], {})) for r in rows) / 2
            ident = "D" + str(len(self.groups) + 1)
            self.by_key[key] = ("F1_MULTI_SAME_VALUE" if equal else "F1_MULTI_CONFLICT", ident)
            self.groups.append({"id": ident, "format": key[0], "scope": key[1], "account": key[2],
                                "kind": key[3], "period": key[4], "equal": equal,
                                "records": [self.record(r) for r in rows]})

    def record(self, row):
        return ledger_record(row | self.metadata.get(row["loc"], {}), self.ids[id(row)])

    def code(self, key):
        return self.by_key.get(key, ("F1_NO_RECORD", None))

    def candidates(self, key, label):
        rows = self.facts.by_key.get(key, ()) or self.facts.by_label.get(normalize_label(label), ())
        return [self.record(r) for r in sorted(rows, key=lambda r:
                (r["scope"] != key[1], r["period"] != key[-1], r["loc"]))[:5]]


@lru_cache(maxsize=1)
def rule_types():
    return {entry["type"]: entry for entry in rulepack("tables")}


def table_type(t):
    if t["kind"] in STATEMENTS:
        return "account_rows"
    title = compact(t["caption"])
    labels = [normalize_label(r[0]["text"]) for r in t["rows"][t["header_rows"]:] if r and r[0]["text"]]
    headers = [c["text"] for r in t["rows"][:t["header_rows"]] for c in r]
    if any(w in title for w in ("前五名", "前五大", "前5名", "前5大")):
        return "top_n"
    if any(w in title for w in ("期限结构", "担保方式")):
        return "derived_structure"
    if any(n in labels for v in rulepack("indicators").values() if isinstance(v, dict) for n in v["names"]):
        return "indicators"
    if any(w in h for h in headers for w in rule_types()["change_analysis"]["detect"]["header_any"]):
        return "change_analysis"
    if {"amount", "ratio"} <= {c["sub"] for c in t["columns"]}:
        return "share_structure"
    if any(w in title for v in rulepack("notes").values() for w in v["caption"]):
        return "keyed_detail"
    if labels and sum(bool(account(s, t["format"])) for s in labels) / len(labels) >= rule_types()["account_rows"]["detect"]["row_match_ratio"]:
        return "account_rows"
    return "other"


def context_reason(table, shape, applicability, formats):
    if not table["issuer_statement"]:
        if any(s in " ".join([table["caption"], *table["section_path"]]) for s in
               ("担保人", "增信机构", "收购标的", "被合并方", "子公司")):
            return "F1_ENTITY_NOT_ISSUER"
        return "F1_ENTITY_UNCONFIRMED" if table["kind"] in STATEMENTS else "F1_TYPE_NOT_APPLICABLE:" + shape
    failures = applicability.get("verify_failures", ())
    if "ISSUER_MISMATCH" in failures:
        return "F1_ENTITY_NOT_ISSUER"
    if not applicability.get("same_issuer"):
        return "F1_ENTITY_UNCONFIRMED"
    if not table["scope"]:
        return "F1_SCOPE_UNDECLARED"
    if not table["unit"]:
        return "F1_UNIT_UNDECLARED"
    if not table["format"] or table["format"] not in formats:
        return "F1_FORMAT_MISMATCH"
    if not applicability.get("host_rules"):
        return "F1_PERIOD_SEMANTICS"
    return None


def cell_reason(t, row, col, history, target, ledger, display, write_check, common):
    cell = row.get(col["gc"])
    label = row.get(0, {}).get("text", "")
    match = account(label, t["format"])
    key = (t["format"], t["scope"], match[0] if match else None, col["kind"], target)
    result = {"loc": cell["loc"] if cell else None, "label": label, "account": key[2]}
    code = common
    if not code and not match:
        code = "F1_LABEL_AMBIGUOUS" if len(account_matches(label, t["format"])) > 1 else "F1_LABEL_UNMATCHED"
    if not code and col["kind"] != ("point" if match[1] == "balance_sheet" else "flow"):
        code = "F1_PERIOD_SEMANTICS"
    if not code and (not cell or cell["span"] != 1 or 0 not in row or col["sub"] != "amount"):
        code = "F1_NOT_WRITABLE"
    if not code:
        anchors = [(h["period"], row[h["gc"]]["text"]) for h in history if h["gc"] in row and h["kind"] == col["kind"]]
        value, proof = f1(label, t, anchors, target, ledger.facts, cell["text"], display)
        if value is None:
            if proof == "F1_SOURCE_NOT_UNIQUE":
                code, dup = ledger.code(key)
                if dup:
                    result["dup_group"] = dup
                elif ledger.facts.by_key.get(key):
                    code = "F1_NOT_WRITABLE"
                    result["detail"] = "RESTATED_RECORD"
            else:
                code = {"F1_HISTORY_MISSING": "F1_NO_HISTORY", "F1_HISTORY_MISMATCH": "F1_HISTORY_MISMATCH",
                        "F1_INVALID_HISTORY": "F1_HISTORY_MISMATCH", "F1_SIGN_UNPROVEN": "F1_SIGN_MIXED"}.get(proof, "F1_NOT_WRITABLE")
                result["detail"] = proof
        elif t["protected"] or write_check(cell, value):
            code = "F1_NOT_WRITABLE"
    if not code and t["comparative"]:
        code = "F1_PRIOR_YEAR_COLUMN"
    if code:
        result.update(code=code, fail=CONDITIONS.get(code, "type"), ledger=ledger.candidates(key, label))
    return result


def table_reasons(groups):
    counts = Counter()
    reason = None
    for group in groups:
        codes = Counter(c["code"] for c in group["cells"] if "code" in c)
        counts.update(codes)
        codes.pop("F1_GROUP_ATOMIC", None)
        if not reason and codes:
            reason = codes.most_common(1)[0][0]
    return reason, dict(counts)


def explain(table, term, ledger, write_check, applicable, formats, priority, decision, legacy):
    shape = table_type(table)
    common = context_reason(table, shape, applicable, formats)
    old, new = (term.old_end.isoformat(), term.new_end.isoformat()) if term else (None, None)
    targets = defaultdict(list)
    for c in table["columns"]:
        if old and c["period"] == old:
            targets[c["header"]].append(c)
    history = [c for c in table["columns"] if c["period"] != old and c["sub"] == "amount"]
    body = [{c["gc"]: c for c in row} for row in table["rows"][table["header_rows"]:]]
    cells = {c["loc"]: c for row in table["rows"][:table["header_rows"]] for c in row}
    groups = []
    for loc, columns in targets.items():
        group = {"gid": table["id"] + "/g" + str(columns[0]["gc"]), "period": old,
                 "header": loc, "cols": [c["gc"] for c in columns], "cells": []}
        groups.append(group)
        for col in columns:
            display = [r[col["gc"]]["text"] for r in body if col["gc"] in r]
            for row in body:
                if col["gc"] in row and not row[col["gc"]]["text"].strip():
                    continue
                group["cells"].append(cell_reason(table, row, col, history, new, ledger, display, write_check, common))
        value, _ = rewrite_period(cells[loc]["text"], term)
        if value is None or write_check(cells[loc], value) or mode("F2") != "write" or mode("F1") != "write":
            group["cells"].append({"loc": loc, "code": common or "F1_NOT_WRITABLE", "fail": CONDITIONS.get(common, "type") if common else "c7"})
        first = next((e["code"] for e in group["cells"] if "code" in e), None)
        if first:
            for entry in group["cells"]:
                if "code" not in entry:
                    entry.update(code="F1_GROUP_ATOMIC", fail="c8", first_blocker=first)
    reason, counts = table_reasons(groups)
    if decision != "final" and not reason:
        reason = common or ("F1_PERIOD_SEMANTICS" if not targets else "F1_NOT_WRITABLE")
        counts[reason] = counts.get(reason, 0) + 1
    rules = rule_types().get(shape, {}).get("rules", [])
    return {"table": table["id"], "type": shape, "kind": table["kind"], "priority": priority,
            "scope": {"value": table["scope"], "source": table.get("scope_source")},
            "unit": {"value": table["unit"], "source": table.get("unit_source")},
            "decision": decision, "reason": reason or "FINAL", "legacy_reason": legacy,
            "reason_counts": counts, "groups": groups, "rules": rules,
            "rule_modes": {r: mode(r) for r in rules if r != "prefill"}}
