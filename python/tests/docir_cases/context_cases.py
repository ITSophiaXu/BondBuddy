"""Update context: report-period structure, base/target periods, mapping, variables, knowledge layering.

Synthetic inputs only (no real data): header cells stand in for the original's financial table headers."""
from datetime import date
from pathlib import Path

from docir_cases import pytest_shim as pytest

from bondbuddy_docir import knowledge as kn
from bondbuddy_docir.context import build_context, render, all_variables, periods_for, structure_label

ROOT = Path(__file__).resolve().parent
from bondbuddy_docir.util import ROOT as PACKAGE


def headers(latest: str, years: list[int]) -> list[str]:
    """Header rows like the original's financial tables, repeated so the detector trusts them."""
    row = ["项目", latest] + [f"{y}年末" for y in years]
    return row * 4


def project(target_latest, base_latest, same_issuer=True, market="sse", offering="private",
            base_market="sse", base_offering="private", report_periods=None):
    t = {"issuer_name": "测试发行人", "market": market, "offering": offering,
         "latest_period": {"year": target_latest[0], "month": target_latest[1]},
         "issue_params": {"scale_and_arrangement": {"series": "2026年第一期"}}}
    if report_periods:
        t["report_periods"] = report_periods
    return {"target": t,
            "base": {"prospectus": "x.docx", "same_issuer": same_issuer, "market": base_market, "offering": base_offering,
                     "same_offering": (market, offering) == (base_market, base_offering),
                     "latest_period": {"year": base_latest[0], "month": base_latest[1]}},
            "config": str(PACKAGE / "knowledge"), "metrics": None}


def ledger_for(*ends_and_starts) -> dict:
    """Consolidated facts covering the given (start, end) periods."""
    facts = []
    for start, end in ends_and_starts:
        facts.append({"scope": "合并", "period": {"type": "instant", "start": None, "end": end}})
        facts.append({"scope": "合并", "period": {"type": "duration", "start": start, "end": end}})
    return {"facts": facts}


def ctx_of(p, hdr, ledger=None, today=date(2025, 8, 1)):
    k = kn.resolve(p)
    return build_context(p, hdr, k, ledger or {"facts": []}, today=today)


def pairs(mapping):
    return [((m["from"] or {}).get("labels", [None])[0], (m["to"] or {}).get("labels", [None])[0], m["action"])
            for m in mapping["mapping"]]


def test_cross_year_same_issuer_keeps_original_structure():
    p = project((2025, 6), (2024, 9))
    ctx, m = ctx_of(p, headers("2024年9月末", [2023, 2022]),
                    ledger_for(("2025-01-01", "2025-06-30"), ("2024-01-01", "2024-12-31")))
    assert ctx["structure"]["decided_by"] == "base" and ctx["structure"]["label"] == "最近两年及一期"
    assert m["mode"] == "cross_year"
    assert pairs(m) == [("2024年1-9月", "2025年1-6月", "new_data"), ("2023年度", "2024年度", "new_data"),
                        ("2022年度", "2023年度", "reuse_base")]
    v = ctx["variables"]
    assert v["报告期"] == "2023年、2024年及2025年1-6月" and v["报告期各期末"] == "2023年末、2024年末及2025年6月末"
    assert v["最近一期末日"] == "2025年6月30日" and v["上年同期"] == "2024年1-6月" and v["期次"] == "2026年第一期"
    assert ctx["base_variables"]["报告期"] == "2022年、2023年及2024年1-9月"
    assert not [i for i in ctx["issues"] if i["level"] == "error"]


def test_quarterly_rolling():
    p = project((2025, 9), (2025, 6))
    ctx, m = ctx_of(p, headers("2025年6月末", [2024, 2023]), ledger_for(("2025-01-01", "2025-09-30")))
    assert m["mode"] == "rolling"
    assert [x[2] for x in pairs(m)] == ["new_data", "reuse_base", "reuse_base"]


def test_different_issuer_without_overlap_reuses_nothing():
    # the screenshot case: original 2023-06 of another company, new version 2026-06
    p = project((2026, 6), (2023, 6), same_issuer=False)
    ctx, m = ctx_of(p, headers("2023年6月末", [2022, 2021]), today=date(2026, 12, 10))
    assert m["mode"] == "no_overlap" and ctx["scenario"]["reuse_base_values"] is False
    assert ctx["structure"]["decided_by"] == "knowledge"
    assert all(x[2] == "new_data" for x in pairs(m))
    assert ctx["variables"]["报告期"] == "2024年、2025年及2026年1-6月"
    codes = {i["code"] for i in ctx["issues"]}
    assert {"DIFFERENT_ISSUER", "MATERIAL_MISSING"} <= codes          # no statements uploaded in this test


def test_year_end_latest_period():
    p = project((2025, 12), (2025, 6))
    ctx, m = ctx_of(p, headers("2025年6月末", [2024, 2023]))
    assert ctx["variables"]["报告期"] == "2023年、2024年及2025年" and ctx["structure"]["label"] == "最近三年"
    assert pairs(m) == [("2025年1-6月", "2025年度", "new_data"), ("2024年度", "2024年度", "reuse_base"),
                        ("2023年度", "2023年度", "reuse_base")]
    assert "YEAR_END_LATEST" in {i["code"] for i in ctx["issues"]}


def test_declared_base_period_mismatch_and_user_override():
    p = project((2025, 6), (2025, 3), report_periods=2)                 # user says 2 periods, declares 2025-03
    ctx, m = ctx_of(p, headers("2024年9月末", [2023, 2022]))
    assert ctx["structure"]["decided_by"] == "user" and len(m["target_periods"]) == 2
    assert "BASE_PERIOD_MISMATCH" in {i["code"] for i in ctx["issues"]}
    assert [x[2] for x in pairs(m)][-1] == "remove"                      # 3 base periods -> 2 target periods


def test_placeholder_combo_and_undetectable_base():
    p = project((2025, 6), (2024, 12), market="nafmii", offering="mtn", base_market="nafmii", base_offering="mtn")
    ctx, m = ctx_of(p, [])                                               # nothing detectable in the original
    codes = {i["code"]: i["level"] for i in ctx["issues"]}
    assert codes["KNOWLEDGE_PLACEHOLDER"] == "warning" and codes["PERIOD_STRUCTURE_UNKNOWN"] == "error"


def test_financial_validity_from_knowledge():
    p = project((2025, 6), (2024, 9))
    hdr = headers("2024年9月末", [2023, 2022])
    assert "FINANCIALS_EXPIRED" not in {i["code"] for i in ctx_of(p, hdr, today=date(2025, 12, 31))[0]["issues"]}
    assert "FINANCIALS_EXPIRED" in {i["code"] for i in ctx_of(p, hdr, today=date(2026, 1, 1))[0]["issues"]}


def test_variables_render_and_unknown_names():
    p = project((2026, 6), (2025, 6))
    ctx, _ = ctx_of(p, headers("2025年6月末", [2024, 2023]))
    text, unknown = render("报告期为{{报告期}}，原稿为{{原稿.报告期}}，{{不存在}}，{{obj:p0001-1}}", all_variables(ctx))
    assert text.startswith("报告期为2024年、2025年及2026年1-6月，原稿为2023年、2024年及2025年1-6月")
    assert unknown == ["不存在"] and "{{obj:p0001-1}}" in text


def test_market_offering_pairing_and_layering():
    with pytest.raises(kn.KnowledgeError):
        kn.combo_id("nafmii", "private")
    p = project((2025, 6), (2024, 9))
    p["metrics"] = str(ROOT / "fixtures" / "renqiu06-metrics.md")
    k = kn.resolve(p)
    paths = [f["path"] for f in k["files"]["metrics"]]
    assert paths[:2] == ["knowledge/common/metrics.md", "knowledge/sse-private/metrics.md"]
    assert len(paths) == 3 and paths[2].replace("\\", "/").endswith("fixtures/renqiu06-metrics.md")
    outline = kn.load_outline("sse-private")
    std = kn.match_outline(outline, [{"key": "c00", "title": "封面、目录及释义"}, {"key": "c05", "title": "第五节财务会计信息"}])
    assert std["c05"]["id"] == "financial" and std["c00"]["id"] == "front"
    g = kn.chapter_guide(k["_paths"]["guide"], std["c05"], "第五节财务会计信息", "上交所 · 普通私募公司债")
    assert "## 通用" in g and "## 第五节 财务会计信息" in g and "## 第四节" not in g


def test_periods_for_shapes():
    assert [p["labels"][0] for p in periods_for(2026, 6, 3)] == ["2026年1-6月", "2025年度", "2024年度"]
    assert [p["labels"][0] for p in periods_for(2025, 12, 2)] == ["2025年度", "2024年度"]
    assert structure_label(4, 6) == "最近三年及一期" and structure_label(2, 12) == "最近两年"


# Not ported: test_project_paths_expand_environment_variables covered the POC project.json loader.
# In BondBuddy the host builds the project from the locked input (host.project_from_input).
