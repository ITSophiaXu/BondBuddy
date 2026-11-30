"""Convert the archived financial policy and its source coordinates to a private ruler."""

import json
from pathlib import Path
import re
import sys

if __package__:
    from . import draft_core as core
else:
    import draft_core as core


def bound_source(index, digest, binding, target):
    source = index.by_locator(digest, binding["locator"])
    if not source or source["material_sha256"] != digest or source["scope"] != binding["scope"]:
        return None
    expected_period = core.metric_period(target, {"period_kind": "stock" if binding["stock"] else "flow"})
    if source.get("period") != expected_period or source.get("unit") != binding["unit"]:
        return None
    return core.plain(source)


def apply_policy(document, policy, index, positions):
    """Keep the other catalog items as drafted; replace only policy-bound observations."""
    digest = policy["source_sha256"]
    target = document["periods"]["stock_target"]
    if document["case_id"] not in {policy["case_id"], "upd-" + policy["case_id"]}:
        raise ValueError("CORE_POLICY_CASE_MISMATCH")
    role_ids = policy["required_role_ids"]
    if len(role_ids) != len(set(role_ids)) or len(role_ids) != policy["required_occurrences"] or set(role_ids) != set(positions):
        raise ValueError("CORE_POLICY_OCCURRENCES_INVALID")
    catalog = {m["key"]: m for m in core.read_json(core.CATALOG)["metrics"]}
    grouped = {key: [] for key in catalog}
    for role in role_ids:
        _, _, scope, metric = role.split(":")
        key = scope + "." + metric
        if key not in grouped:
            raise ValueError("CORE_POLICY_METRIC_INVALID")
        grouped[key].append(dict(positions[role], policy_role=role, target_projected_from_history=True))
    rules = {b["scope"] + "." + b["metric"]: b for b in policy["metrics"]}
    if len(rules) != len(policy["metrics"]) or not set(rules) <= catalog.keys() or any(
        values and key not in rules for key, values in grouped.items()
    ):
        raise ValueError("CORE_POLICY_METRIC_INVALID")
    for n, original in enumerate(document["metrics"]):
        key = original["key"]
        if key not in rules:
            continue
        rule = rules[key]
        observations = grouped[key]
        if not observations:
            raise ValueError("CORE_POLICY_OCCURRENCES_INVALID")
        row = {"key": key, "applicability": "applicable", "verification_status": "verified",
               "positions": observations, "gold_check": {"result": "unavailable"},
               "policy_version": policy["version"], "occurrence_policy": policy.get("occurrence_policy")}
        document["metrics"][n] = row
        numerator = bound_source(index, digest, rule, target)
        if not numerator:
            core.mark_unresolved(row, "政策绑定的财务材料哈希、单元格、单位或期间未核实")
            continue
        if rule.get("derived") == "ratio_percent":
            denominator = bound_source(index, digest, rule["denominator"], target)
            row["components"] = {rule["scope"] + ".bonds_payable": numerator}
            row["formula"] = {"from": "policy", "expr": catalog[key]["default_formula"]}
            if not denominator:
                core.mark_unresolved(row, "政策绑定的分母未在指定财务材料及目标期单元格核实")
                continue
            row["components"][rule["scope"] + ".noncurrent_liabilities"] = denominator
            if core.amount(denominator) <= 0:
                row.update(applicability="not_derivable", expected_behavior="pending_marker", reason="政策绑定的分母为零或负数")
                continue
            value = core.amount(numerator) * 100 / core.amount(denominator)
            unit, places = "PERCENT", 2
        else:
            row["source"] = numerator
            displays = [{"number": p["old_number"]} for p in observations if p.get("old_number")
                        and core.usable_number(p["old_number"])]
            display = core.display_format(displays, catalog[key])
            if not display:
                core.mark_unresolved(row, "已核实政策绑定，未取得历史披露的单位或显示精度")
                continue
            unit, places = display
            value = core.amount(numerator) / core.UNITS[unit]
        sources = list(row.get("components", {}).values()) or [numerator]
        row.update(source_grade=max(s.get("grade", "B") for s in sources),
                   expected={"value": core.round_exact(value, places), "unit": unit, "decimal_places": places})
    core.assign_position_ids(document)
    return document


def archive_positions(path, policy, target, doc):
    """Resolve the original policy's physical coordinates with its own audited reader."""
    sys.path.insert(0, str(core.ROOT / "python"))
    from scripts import prospectus_acceptance_inspect as legacy
    from scripts.eval.scorers.update.numbers import parse_number, scan_numbers

    reader = legacy.Reader(source=str(path), issuer=policy["issuer"])
    if not reader.authorized_source:
        raise ValueError("CORE_POLICY_HISTORY_MISMATCH")
    original = reader.occurrence_document(str(path))
    q, text = legacy.q, reader.text
    catalog = {m["key"]: m for m in core.read_json(core.CATALOG)["metrics"]}
    positions = {}
    section_counts = {}
    ordinals = {}
    for element, context in original["contexts"].items():
        if element.tag not in (q("p"), q("tbl")):
            continue
        if element.tag == q("p") and not text(element).strip():
            continue
        key = (element.tag, context)
        section_counts[key] = section_counts.get(key, 0) + 1
        ordinals[element] = section_counts[key]
    body_tables = {t["locator"]["table"] + 1: t for t in doc.get("tables", [])
                   if t.get("story") == "body" and t.get("locator", {}).get("part") == "word/document.xml"}
    body_paragraphs = {p["locator"]["paragraph"] + 1: p for p in doc.get("paragraphs", [])
                       if p.get("story") == "body" and p.get("locator", {}).get("part") == "word/document.xml"}
    for table_no, row_no, scope, name in legacy.RQ_TABLE_ROLES:
        role = f"table:{table_no}:{scope}:{name}"
        metric = catalog[scope + "." + name]
        tbl = original["tables"][table_no - 1]
        row = tbl.findall(q("tr"))[row_no - 1]
        cells = row.findall(q("tc"))
        row_label = "".join(text(p) for p in cells[0].iter(q("p")))
        if not legacy.metric_ok(row_label, name, cell=True):
            raise ValueError("CORE_POLICY_ANCHOR_INVALID")
        caption_p = reader.caption(tbl)
        table_caption = text(caption_p).strip()
        section = [s for _, s in original["contexts"][tbl]]
        anchor = {"section": section, "table_caption": table_caption, "table_ordinal": ordinals[tbl],
                  "row_label": row_label, "scope": scope, "column": {"period": core.metric_period(target, metric)}}
        model = body_tables.get(table_no)
        if model and any(core.compact(r.get("label")) == core.compact(row_label) for r in model["rows"]):
            anchor.update(section=model["section"], table_ordinal=model["ordinal"],
                          table_caption=model.get("caption") or table_caption)
        locator = f"word/document.xml#table={table_no},row={row_no},cell=2"
        unit = None
        preceding = tbl.getprevious()
        for _ in range(5):
            if preceding is None or preceding.tag != q("p"):
                break
            match = re.search(r"单位[：:]?(?:人民币)?(亿元|万元|元)", core.compact(text(preceding)))
            if match:
                unit = legacy.MONEY_UNIT[match[1]]
                break
            preceding = preceding.getprevious()
        raw = "".join(text(p) for p in cells[1].iter(q("p")))
        number = parse_number(raw, context="cell", unit=unit)
        positions[role] = {"kind": "table_cell", "anchor": anchor, "locator": locator, "policy_table_caption": table_caption,
                           "old_number": core.plain(number)}
    for pno, scope, name in (*legacy.RQ_NARRATIVE_ROLES, *legacy.RQ_RATIO_ROLES):
        metric = catalog[scope + "." + name]
        ratio = name == legacy.RATIO_METRIC
        role = f'{"narrative_ratio" if ratio else "narrative"}:{pno}:{scope}:{name}'
        p = original["paragraphs"][pno - 1]
        value = text(p)
        clause_metric = "bonds_payable" if ratio else name
        spans = reader.metric_list_clauses(value, clause_metric)
        if len(spans) != 1 or p not in ordinals:
            raise ValueError("CORE_POLICY_ANCHOR_INVALID")
        start, end = spans[0]
        clause = value[start:end]
        section = [s for _, s in original["contexts"][p]]
        anchor = {"section": section, "old_paragraph": ordinals[p], "metric_label": metric["label"], "scope": scope,
                  "period": core.metric_period(target, metric), "quote_hint": clause}
        model = body_paragraphs.get(pno)
        if model and core.compact(model["text"]) == core.compact(value):
            anchor.update(section=model.get("section", section), old_paragraph=model["ordinal"])
        if name in legacy.EXTENDED or ratio:
            parsed = legacy.extended_lists(value, clause_metric)[0]
            entry = parsed["percentages" if ratio else "amounts"][-1]
            raw_number = entry["value"] + ("%" if ratio else entry["unit"])
            number = parse_number(raw_number, context="narrative")
        else:
            amounts = [v for v in scan_numbers(clause, context="narrative") if v.get("unit") in core.MONEY
                       and core.usable_number(v)]
            number = amounts[-1] if amounts else {"status": "unsupported"}
        positions[role] = {"kind": "narrative_number", "anchor": anchor,
                           "locator": f"word/document.xml//w:p[{pno}]", "old_number": core.plain(number)}
    return positions


def convert(home, case, materials, gold_path, policy):
    from scripts.eval.scorers.update.align import find_metric_positions

    if case.get("gold") or gold_path:
        raise ValueError("CORE_POLICY_CASE_MISMATCH")
    historical = next(m for m in materials if m["role"] == "historical")
    old, _, index = core.material_context(case, materials, None, home)
    identities, coverage = core.entity_evidence(home, case, materials)
    if policy.get("issuer"):
        if identities.get("issuer") and core.compact(identities["issuer"]) != core.compact(policy["issuer"]):
            raise ValueError("CORE_ENTITY_EVIDENCE_INVALID")
        identities = dict(identities, issuer=policy["issuer"])
    draft = core.build_draft(case, index, old, None, find_metric_positions,
                             identities, coverage)
    positions = archive_positions(historical["path"], policy, draft["periods"]["stock_target"], old)
    return apply_policy(draft, policy, index, positions)


def main():
    parser = core.args_parser()
    parser.add_argument("--policy", type=Path, default=core.ROOT / "scripts/prospectus-financial-policy.json")
    args = parser.parse_args()
    home, case, materials, gold = core.case_inputs(args.case, args.case_dir, args.home)
    policy = core.read_json(args.policy)
    result = convert(home, case, materials, gold, policy)
    core.write_draft(result, core.artifact_dir(home, case), args.version)
    print(json.dumps({"case_id": args.case, "revision": args.version, "policy_metrics": len(policy["metrics"]),
                      "policy_positions": sum("policy_role" in p for r in result["metrics"] for p in r["positions"]),
                      "additional_metrics": len(result["metrics"]) - len(policy["metrics"])}))


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        print(str(exc) if re.fullmatch(r"[A-Z][A-Z_]{3,70}", str(exc)) else "CORE_POLICY_FAILED", file=sys.stderr)
        raise SystemExit(1) from None
