"""Update context: the report-period plan and the variables used by every prompt, derived at run time.

Nothing here is a fixed value. The structure ("最近两年及一期" = 3 periods) and the concrete periods come from:
  1. the user (target.report_periods, optional: "第五节报告期需要用户主动告知")
  2. the base prospectus (periods detected in the financial chapter's table headers) -- preferred for the
     same issuer + same offering, because the update keeps the original layout
  3. the target combo's knowledge (knowledge/<combo>/profile.json report_period) -- preferred otherwise
  4. the uploaded financial statements (coverage check), and the knowledge's validity rule
Conflicts never stop silently: they become `issues` (error / warning / info) shown in the check report.

Mapping: base and target periods are paired newest-first, position by position, which covers
cross-year updates, quarterly rolling, year-end latest periods and updates without any overlap.
"""
from __future__ import annotations

import calendar
import re
from datetime import date

from .periods import _entry, detect_base_periods

CN = "零一二三四五六七八九十"
VAR_RE = re.compile(r"\{\{\s*(?!obj:)([^{}]+?)\s*\}\}")


def _issue(level: str, code: str, message: str) -> dict:
    return {"level": level, "code": code, "message": message}


def _cn(n: int) -> str:
    return "两" if n == 2 else CN[n]          # 最近两年 / 最近三年


def structure_label(n: int, latest_month: int) -> str:
    return f"最近{_cn(n)}年" if latest_month == 12 else f"最近{_cn(n - 1)}年及一期"


def periods_for(year: int, month: int, n: int) -> list[dict]:
    """n report periods ending at year/month, newest first. A year-end latest period is itself an annual period."""
    if month == 12:
        return [_entry("annual", year - i) for i in range(n)]
    return [_entry("interim", year, month)] + [_entry("annual", year - 1 - i) for i in range(n - 1)]


def decide_structure(project: dict, detected: list[dict], profile: dict) -> tuple[int, dict, list[dict]]:
    """How many report periods (3 = 最近两年及一期). Returns (n, decision record, issues)."""
    t, b = project["target"], project["base"]
    issues: list[dict] = []
    rp = profile.get("report_period") or {}
    know = rp.get("default_periods")
    allowed = [know] + [a["periods"] for a in rp.get("alternatives", [])] if know else []
    det = len(detected) or None
    if t.get("report_periods"):
        n, by = int(t["report_periods"]), "user"
    elif det and b.get("same_issuer") and b.get("same_offering"):
        n, by = det, "base"                          # same issuer + same offering: keep the original layout
        if allowed and det not in allowed:
            issues.append(_issue("warning", "PERIOD_STRUCTURE_DIFFERS",
                                 f"原稿报告期为 {det} 期，与本品种知识（{rp.get('label')}）不一致，按原稿结构更新，请确认"))
    elif know:
        n, by = know, "knowledge"
        if det and det != know:
            issues.append(_issue("info", "PERIOD_STRUCTURE_FROM_KNOWLEDGE",
                                 f"原稿报告期为 {det} 期；因{'不同企业' if not b.get('same_issuer') else '跨品种'}，按本品种知识采用 {know} 期（{rp.get('label')}）"))
    elif det:
        n, by = det, "base"
        issues.append(_issue("warning", "NO_PERIOD_KNOWLEDGE", "本品种知识未定义报告期结构，按原稿结构更新，请确认"))
    else:
        n, by = 3, "fallback"
        issues.append(_issue("error", "PERIOD_STRUCTURE_UNKNOWN",
                             "无法从用户输入、原稿或品种知识确定报告期结构，暂按 3 期处理，请在项目信息中填写报告期"))
    month = int(t["latest_period"]["month"])
    if month == 12 and by != "user" and rp.get("alternatives"):
        issues.append(_issue("info", "YEAR_END_LATEST",
                             f"最新一期为年末，按{structure_label(n, 12)}处理；本品种知识注明也可能为"
                             + "、".join(a["label"] for a in rp["alternatives"]) + "，如不同请在项目信息中指定"))
    return n, {"n_periods": n, "label": structure_label(n, month), "decided_by": by,
               "knowledge_default": know, "detected_in_base": det,
               "evidence": rp.get("evidence", []) if by == "knowledge" else []}, issues


def base_periods(project: dict, detected: list[dict], n: int) -> tuple[list[dict], dict, list[dict]]:
    """The original's periods: detected from its tables; the user's declaration is a cross-check / fallback."""
    lp = project["base"]["latest_period"]
    declared = f"{lp['year']}-{int(lp['month']):02d}"
    issues = []
    if detected:
        latest = detected[0]
        found = f"{latest['year']}-{int(latest['month']):02d}"
        if found != declared:
            issues.append(_issue("warning", "BASE_PERIOD_MISMATCH",
                                 f"填写的原稿最新报告期 {declared} 与原稿表头识别结果 {found} 不一致，按原稿识别结果处理，请核对原稿信息"))
        return detected, {"declared_latest": declared, "detected_latest": found, "source": "detected"}, issues
    issues.append(_issue("warning", "BASE_PERIOD_NOT_DETECTED", "未能从原稿财务表头识别报告期，按填写的原稿最新报告期推算"))
    return periods_for(lp["year"], int(lp["month"]), n), {"declared_latest": declared, "detected_latest": None,
                                                          "source": "declared"}, issues


def build_mapping(base: list[dict], target: list[dict], reuse_allowed: bool) -> tuple[str, list[dict]]:
    """Pair base and target periods newest-first. A target period that also exists in the base (same kind and
    period end) reuses the base values when allowed (same issuer); otherwise its data must be looked up."""
    keys = {(p["kind"], p["end"]): p for p in base}
    mapping = []
    for i, t in enumerate(target):
        s = base[i] if i < len(base) else None
        same = keys.get((t["kind"], t["end"]))
        if s is None:
            mapping.append({"from": None, "to": t, "action": "add_new_data", "values_from": None})
        elif same and reuse_allowed:
            mapping.append({"from": s, "to": t, "action": "reuse_base", "values_from": same})
        else:
            mapping.append({"from": s, "to": t, "action": "new_data", "values_from": None})
    for s in base[len(target):]:
        mapping.append({"from": s, "to": None, "action": "remove", "values_from": None})
    overlap = any((t["kind"], t["end"]) in keys for t in target)
    if not overlap:
        mode = "no_overlap"
    elif target[0]["kind"] == "interim" and base[0]["kind"] == "interim" and target[0]["year"] == base[0]["year"]:
        mode = "rolling"
    else:
        mode = "cross_year"
    return mode, mapping


# ------------------------------------------------------------------ variables
def _join(items: list[str]) -> str:
    return items[0] if len(items) == 1 else "、".join(items[:-1]) + "及" + items[-1]


def period_variables(periods: list[dict], n: int) -> dict[str, str]:
    """Text forms used in prospectuses, e.g. 报告期 = 2024年、2025年及2026年1-6月."""
    latest = periods[0]
    annual = sorted((p for p in periods if p["kind"] == "annual"), key=lambda p: p["year"])
    y, m = latest["year"], latest["month"]
    d = calendar.monthrange(y, m)[1]
    interim = latest["kind"] == "interim"
    items = [f"{p['year']}年" for p in annual] + ([f"{y}年1-{m}月"] if interim else [])
    ends = [f"{p['year']}年末" for p in annual] + ([f"{y}年{m}月末"] if interim else [])
    return {
        "报告期": _join(items), "报告期各期末": _join(ends),
        "最近一期": f"{y}年1-{m}月" if interim else f"{y}年度",
        "最近一期末": f"{y}年{m}月末" if interim else f"{y}年末",
        "最近一期末日": f"{y}年{m}月{d}日",
        "最近一年": f"{y - 1}年" if interim else f"{y}年",
        "上年同期": f"{y - 1}年1-{m}月" if interim else f"{y - 1}年度",
        "报告期结构": structure_label(n, m),
    }


def render(text: str, variables: dict[str, str]) -> tuple[str, list[str]]:
    """Replace {{变量}} (and {{原稿.变量}}); DocIR tokens {{obj:…}} are left alone. Returns (text, unknown names)."""
    unknown: list[str] = []

    def sub(m):
        name = m.group(1).strip()
        if name in variables:
            return variables[name]
        unknown.append(name)
        return m.group(0)
    return VAR_RE.sub(sub, text), unknown


# ------------------------------------------------------------------ materials
def required_materials(mapping: list[dict], ledger: dict) -> tuple[list[dict], list[dict]]:
    """Periods whose data must come from the uploaded statements, and whether the ledger covers them."""
    inst = {f["period"]["end"] for f in ledger["facts"] if f["scope"] == "合并" and f["period"]["type"] == "instant"}
    dur = {(f["period"]["start"], f["period"]["end"]) for f in ledger["facts"]
           if f["scope"] == "合并" and f["period"]["type"] == "duration"}
    need, issues = [], []
    for m in mapping:
        t = m["to"]
        if t is None or m["action"] == "reuse_base":
            continue
        start = f"{t['year']}-01-01"
        ok_i, ok_d = t["end"] in inst, (start, t["end"]) in dur
        what = f"{t['year']}年度经审计财务报告" if t["kind"] == "annual" else f"{t['year']}年1-{t['month']}月财务报表"
        need.append({"period": t["labels"][0], "end": t["end"], "material": what,
                     "balance_sheet": ok_i, "income_and_cash_flow": ok_d})
        if not (ok_i and ok_d):
            missing = "、".join(x for x, ok in (("资产负债表时点数", ok_i), ("利润表/现金流量表期间数", ok_d)) if not ok)
            issues.append(_issue("error", "MATERIAL_MISSING", f"{t['labels'][0]}缺少{missing}，请上传{what}"))
    return need, issues


def validity_issue(profile: dict, target_latest: dict, today: date) -> list[dict]:
    rp = profile.get("report_period") or {}
    months = rp.get("validity_months")
    if not months:
        return []
    y, m = target_latest["year"], target_latest["month"] + months
    y, m = y + (m - 1) // 12, (m - 1) % 12 + 1
    until = date(y, m, calendar.monthrange(y, m)[1])
    if today > until:
        return [_issue("warning", "FINANCIALS_EXPIRED",
                       f"最近一期（截至 {target_latest['end']}）财务报表有效期至 {until.isoformat()}，已过期；"
                       "新申报需使用最新一期，在审项目延期须经交易所同意（依据：" + "、".join(rp.get("validity_evidence", [])) + "）")]
    return []


def build_context(project: dict, header_cells: list[str], knowledge: dict, ledger: dict,
                  today: date | None = None) -> tuple[dict, dict]:
    """Returns (update_context, period_mapping)."""
    t, b = project["target"], project["base"]
    detected = detect_base_periods(header_cells)
    det = detected["periods"]
    n, structure, issues = decide_structure(project, det, knowledge["target_profile"])
    bper, base_info, more = base_periods(project, det, n)
    issues += more
    lp = t["latest_period"]
    tper = periods_for(lp["year"], int(lp["month"]), n)
    if tper[0]["end"] <= bper[0]["end"]:
        issues.append(_issue("error", "TARGET_NOT_LATER", f"新版最新报告期 {tper[0]['end']} 不晚于原稿 {bper[0]['end']}"))
    reuse = bool(b.get("same_issuer"))
    mode, mapping = build_mapping(bper, tper, reuse)
    need, more = required_materials(mapping, ledger)
    issues += more + validity_issue(knowledge["target_profile"], tper[0], today or date.today())
    for side in ("target", "base"):
        if knowledge[side]["status"] == "placeholder":
            issues.append(_issue("warning", "KNOWLEDGE_PLACEHOLDER",
                                 f"{'新版' if side == 'target' else '原稿'}品种（{knowledge[side]['label']}）的知识尚未整理，"
                                 "运行时只使用通用知识和原稿"))
    if not b.get("same_issuer"):
        issues.append(_issue("info", "DIFFERENT_ISSUER", "原稿与本次为不同企业：原稿只作为结构参考，其中的数字和企业信息一律不沿用"))
    tv = period_variables(tper, n)
    tv.update({"发行人": t["issuer_name"], "市场": knowledge["target_profile"]["market_label"],
               "品种": knowledge["target_profile"]["offering_label"],
               "期次": ((t.get("issue_params") or {}).get("scale_and_arrangement") or {}).get("series", "") or ""})
    bv = period_variables(bper, len(bper))
    ctx = {
        "schema_version": "1.0",
        "target": {"combo": knowledge["target"]["combo"], "latest_period": lp, "periods": [p["labels"][0] for p in tper]},
        "base": {"combo": knowledge["base"]["combo"], **base_info, "periods": [p["labels"][0] for p in bper]},
        "structure": structure,
        "scenario": {"same_issuer": bool(b.get("same_issuer")), "same_offering": bool(b.get("same_offering")),
                     "mode": mode, "reuse_base_values": reuse},
        "variables": tv, "base_variables": bv,
        "required_materials": need,
        "issues": issues,
        "knowledge": {k: knowledge[k] for k in ("target", "base", "files")},
    }
    period_mapping = {"schema_version": "1.0", "mode": mode, "base_periods": bper, "target_periods": tper,
                      "mapping": mapping,
                      "keep_values_for": [m["to"]["labels"][0] for m in mapping if m["action"] == "reuse_base"],
                      "evidence": detected.get("evidence", {})}
    return ctx, period_mapping


def all_variables(ctx: dict) -> dict[str, str]:
    """Flat variable table for templates: {{报告期}} and {{原稿.报告期}}."""
    return {**ctx["variables"], **{f"原稿.{k}": v for k, v in ctx["base_variables"].items()}}
