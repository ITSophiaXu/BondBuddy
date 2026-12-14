"""Independent semantic write guards and arithmetic checks on visible Word tables.

These checks do not read expected values to decide whether an equation balances.
Uncertain scope is a reason to leave a field unresolved, never to force a total.
"""
import copy
from collections import defaultdict
from decimal import Decimal
import re


def guarded_positions(plan, blocks, selection, f):
    matched, fields = selection
    reasons = {}
    note_index = defaultdict(list)
    position_index = defaultdict(list)
    for pos in plan["positions"]:position_index[pos.get("table")].append(pos)
    for fact in plan.get("source_facts", []):
        if fact.get("account") in {"其他应付款", "应付账款"} and str(fact.get("family", "")).startswith("analysis:"):
            if f.aggregate_account({"title":str(fact["family"]).removeprefix("analysis:")}) == fact["account"]:
                note_index[(fact["scope"],fact["period"],fact["account"])].append(fact)
    for spec in plan.get("tables", []):
        target = matched.get(spec["id"])
        if target is None:
            continue
        context = spec["title"] + " " + target["title"]
        if not target["title"]:context += " " + target.get("context", "")
        labels = " ".join(c["text"] for row in target["rows"][:3] for c in row)
        restricted = re.search(r"关联交易|关联方|交易对手|受限|受到限制|抵质押|融资租赁|账龄|坏账|款项性质|按性质", context + " " + labels)
        source_rows = fields.get(spec["id"], [])
        table_positions = position_index[spec["id"]]
        # The same frozen account cannot identify both a component and its
        # aggregate. A main-statement total proves only the aggregate.
        aggregate_keys = {p["account"] for p in table_positions if f.account(p.get("label", "")) in {"合计", "总计"}}
        baseline_labels = {f.account(p.get("label", "")) for p in table_positions}
        replacement_labels = {f.account(r[0]["text"]) for r in target["rows"] if r} - baseline_labels - {"项目", "类别", "金额", "占比", "比例"}
        for pos in table_positions:
            source = pos.get("source") or {}
            # A separate note can prove that a liability component and its
            # total coincide. Require both rows in one ordinary account note,
            # not a same-name main-statement value or an unrelated subset.
            notes = note_index.get((pos.get("scope"),pos.get("period"),pos["account"]), [])
            contexts = defaultdict(set)
            for fact in notes:contexts[(fact["source"],fact.get("table_context"))].add(fact.get("order"))
            same = notes and all(f.display(x["value"],pos["unit"],pos["precision"]) == f.display(source.get("value",pos.get("expected") or "0"),pos["unit"],pos["precision"]) for x in notes)
            liability_note = pos["account"] in {"其他应付款", "应付账款"} and same and any(len(rows)>=2 for rows in contexts.values())
            full_payable_age_total = pos["account"] == "应付账款" and f.account(pos.get("label", "")) in {"合计", "总计"} and "账龄" in context and not re.search(r"关联|受限|抵质押|坏账|超过|以上|重要|前[五十百0-9]",context+labels)
            scoped_restriction = restricted and not (full_payable_age_total or liability_note and not re.search(r"关联|受限|抵质押|融资租赁|坏账|超过|重要|前[五十百0-9]",context+labels))
            interest_subset = "有息" in context + " " + labels and pos["account"] in {"长期应付款", "其他应付款", "其他非流动负债", "合计"}
            if (scoped_restriction or interest_subset) and source.get("family") in {"balance", "income", "cash"}:
                reasons[pos["id"]] = "financial_identity_scope_unproven"
            if source.get("family") in {"balance", "income", "cash"} and not liability_note and pos["account"] in aggregate_keys and f.account(pos.get("label", "")) not in {"合计", "总计"}:
                reasons[pos["id"]] = "financial_identity_scope_unproven"
            # A missing historical category is not evidence that the model
            # omitted it: a new partition may already represent that category.
            if pos.get("action") == "retain" and not source and spec["family"] not in {"balance", "income", "cash"}:
                present = any(x["account"] == pos["account"] and x["unit"] == pos["unit"] for x in source_rows)
                values = [x for x in source_rows if x["account"] == pos["account"] and x["unit"] == pos["unit"] and x.get("period") == pos.get("period")]
                changed_partition = replacement_labels and values and any(f.decimal(x.get("value")) != f.decimal(pos.get("expected")) for x in values)
                if not present or changed_partition:
                    reasons[pos["id"]] = "financial_classification_restore_unproven"
    for pos in plan["positions"]:
        if pos["kind"] != "prose":
            continue
        source = pos.get("source") or {}
        text = pos.get("text", "")
        if source.get("family") in {"balance", "income", "cash"}:
            if pos["account"] == "长期应付款" and "融资租赁" in text and not re.search(r"含专项|包括专项|含融资租赁和专项", text):
                reasons[pos["id"]] = "financial_identity_scope_unproven"
            if re.search(r"受限|关联方|有息部分|有息长期应付款|经营性应收", text):
                reasons[pos["id"]] = "financial_identity_scope_unproven"
    return reasons


def table_equations(table, f):
    """Return observed residuals and rounding tolerances, keyed by period/role.

    Blanks and dashes are unknown. '其中' rows are children, not extra members.
    Merged data cells and ambiguous partitions are deliberately unevaluated.
    """
    measure = table.get("unit") or f.unit(table.get("context", ""))
    if measure not in {"元", "万元", "亿元"}:
        return {}
    cols, head = f.numeric_columns(table, default_scope=table.get("scope") or "consolidated", default_unit=measure)
    rows = [r for r in table["rows"][head:] if r]
    if any(c.get("span", 1) != 1 or c.get("vmerge") for row in rows for c in row):
        return {}
    result = {}
    def amount(row, col):
        cell = next((c for c in row if c["col"] == col), None)
        if cell is None:
            return None
        value = f.decimal(cell["text"])
        row_measure = re.search(r"\((亿元|万元|元)\)", f.compact(row[0]["text"]))
        scale = f.SCALES[row_measure[1] if row_measure else measure]
        if value is None or re.search(r"%|每股|比率|占比", row[0]["text"]):
            return None
        return value * scale, Decimal(1).scaleb(value.as_tuple().exponent) * scale
    def add(key, left, right):
        terms = [(coefficient, amount(row, col)) for coefficient, row, col in left + right]
        if any(value is None for coefficient, value in terms):
            return
        residual = sum((coefficient * value[0] for coefficient, value in terms), Decimal(0))
        tolerance = sum((abs(coefficient) * value[1] / 2 for coefficient, value in terms), Decimal(0))
        result[key] = {"residual": str(abs(residual)), "tolerance": str(tolerance), "passed": abs(residual) <= tolerance}
    by_label = defaultdict(list)
    for row in rows:
        by_label[f.account(row[0]["text"])].append(row)
    for col, meta in cols.items():
        if col == 0 or meta["unit"] not in {"元", "万元", "亿元"}:
            continue
        period = meta["period"]
        slot = sum(c < col and m["period"] == period and m["unit"] in {"元","万元","亿元"} for c,m in cols.items() if c > 0)
        for name, lhs, rhs in [
            ("balance", "资产总计", ["负债合计", "所有者权益合计"]),
            ("assets_partition", "资产总计", ["流动资产合计", "非流动资产合计"]),
            ("liabilities_partition", "负债合计", ["流动负债合计", "非流动负债合计"]),
        ]:
            if all(len(by_label[label]) == 1 for label in [lhs] + rhs):
                add((name, period, slot), [(1, by_label[lhs][0], col)], [(-1, by_label[label][0], col) for label in rhs])
        # Ordinary breakdowns only. Statement lines are hierarchical, not an
        # exhaustive flat partition; don't sum every asset and liability row.
        if table["family"] not in {"balance", "income", "cash", "metrics", "solvency", "proforma"} and len(rows) >= 3:
            last = f.account(rows[-1][0]["text"])
            aggregate = f.aggregate_account(table)
            if last in {"合计", "总计", "资产总计", "负债合计", aggregate}:
                members = [r for r in rows[:-1] if not f.compact(r[0]["text"]).startswith("其中")]
                if len(members) >= 2 and not any(re.search(r"合计|小计|总计|比率|占比|比例|其中", r[0]["text"]) for r in members):
                    add(("breakdown_sum", period, slot), [(1, rows[-1], col)], [(-1, r, col) for r in members])
    # Gross - allowance = carrying value within the same explicit period.
    roles = defaultdict(lambda: defaultdict(list))
    for col, meta in cols.items():
        header = " ".join(c["text"] for row in table["rows"][:head] for c in row if c["col"] <= col < c["col"] + c["span"])
        role = "gross" if "账面余额" in header else "allowance" if re.search(r"坏账准备|减值准备", header) else "net" if re.search(r"账面价值|账面净额", header) else None
        if role and meta["unit"] != "%":
            roles[meta["period"]][role].append(col)
    for period, group in roles.items():
        if all(len(group[role]) == 1 for role in ["gross", "allowance", "net"]):
            for row in rows:
                add(("gross_less_allowance", period, f.account(row[0]["text"])),
                    [(1, row, group["gross"][0])],
                    [(-1, row, group["allowance"][0]), (-1, row, group["net"][0])])
    return result


def introduced_violations(before, after, f):
    prior = table_equations(before, f)
    current = table_equations(after, f)
    violations = []
    for key, check in current.items():
        old = prior.get(key)
        if not check["passed"] and (old is None or old["passed"] or Decimal(check["residual"]) > Decimal(old["residual"]) + Decimal(check["tolerance"])):
            violations.append({"equation": key[0], "period": key[1], **check})
    # Blanking a cell or destroying a header must not erase a previously
    # checkable equation. A legitimate period roll may remove the whole period.
    remaining_periods = {meta["period"] for meta in f.numeric_columns(after, default_scope=after.get("scope") or "consolidated", default_unit=after.get("unit"))[0].values()}
    for key, old in prior.items():
        compatible = any(k[0] == key[0] and k[2:] == key[2:] for k in current)
        if old["passed"] and key not in current and (key[1] in remaining_periods or not compatible):
            violations.append({"equation": key[0], "period": key[1], "reason": "financial_equation_lost"})
    return violations, len(current)


def rollback_period_values(before_node, after_node, before, after, periods, f):
    """Restore changed values in existing period bands, preserving other bands.

    Structural/ambiguous changes require the caller's whole-table fallback.
    Keep the new cell properties (width/revision snapshots) when an unrelated
    period was inserted; only restore the original cell contents.
    """
    def columns(table):
        cols, head = f.numeric_columns(table, default_scope=table.get("scope") or "consolidated", default_unit=table.get("unit"))
        slots = defaultdict(list)
        for col, meta in sorted(cols.items()):
            if col > 0:slots[(meta["period"], meta["scope"], meta["unit"])].append(col)
        return slots, head
    old_cols, old_head = columns(before)
    new_cols, new_head = columns(after)
    old_rows = defaultdict(list)
    for row in before["rows"][old_head:]:
        if row:old_rows[f.compact(row[0]["text"])].append(row)
    changes = []
    for row in after["rows"][new_head:]:
        if not row:continue
        candidates = old_rows.get(f.compact(row[0]["text"]), [])
        if len(candidates) != 1:return False
        prior = candidates[0]
        for key, cols in new_cols.items():
            if key[0] not in periods:continue
            original = old_cols.get(key, [])
            if len(original) != len(cols):return False
            for col, old_col in zip(cols, original):
                cells = [c for c in row if c["col"] == col and c["span"] == 1 and not c.get("vmerge")]
                old_cells = [c for c in prior if c["col"] == old_col and c["span"] == 1 and not c.get("vmerge")]
                if len(cells) != 1 or len(old_cells) != 1:return False
                cell, old_cell = cells[0], old_cells[0]
                if cell["text"] == old_cell["text"]:continue
                current_node = after_node.findall(f.q("tr"))[cell["row"]].findall(f.q("tc"))[cell["cell"]]
                original_node = before_node.findall(f.q("tr"))[old_cell["row"]].findall(f.q("tc"))[old_cell["cell"]]
                changes.append((current_node, original_node))
    if not changes:return False
    for current, original in changes:
        for child in list(current):
            if child.tag != f.q("tcPr"):current.remove(child)
        for child in original:
            if child.tag != f.q("tcPr"):current.append(copy.deepcopy(child))
    return True
