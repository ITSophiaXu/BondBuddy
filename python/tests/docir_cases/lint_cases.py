"""Lint rules on a small synthetic chapter (no real data needed)."""
from bondbuddy_docir.lint import Sources, lint

BASE = """<!-- b:h0001 heading level=1 -->
# 第五节财务会计信息

<!-- b:p0002 -->
2024年1-9月，发行人营业收入为80,000.00万元。

<!-- b:t0003 table rows=2 cols=2 -->
| 项目 | 2024年9月末 |
|---|---|
| 资产总计 | 1,600,000.00 |

<!-- b:p0004 -->
详见{{obj:p0004-1}}。

<!-- b:x0005 locked -->
"""

LEDGER = {"facts": [
    {"fact_id": "F0001", "value": 413068449.37, "unit": "元", "value_state": "value"},
    {"fact_id": "F0002", "value": 501995509.05, "unit": "元", "value_state": "value"},
    {"fact_id": "F0003", "value": 1.0, "unit": "元", "value_state": "conflict"},
]}
NOTES = {"tables": [{"table_id": "T5", "unit": "元", "rows": [["项目", "期末余额"], ["现金", "252,409.26"]]}]}
SRC = Sources(LEDGER, NOTES)


def rules(new, scope=None):
    return sorted({e["rule"] for e in lint(BASE, new, scope, SRC)})


def test_unchanged_is_clean():
    assert rules(BASE) == []


def test_correct_citations_pass():
    new = BASE.replace("2024年1-9月，发行人营业收入为80,000.00万元。",
                       "2025年1-6月，发行人营业收入为[[41,306.84|F0001]]万元，同比[[-17.71%|calc:F0001/F0002-1]]，现金[[25.24|note:T5R1C1]]万元。")
    assert rules(new) == []


def test_wrong_value_uncited_number_and_unavailable_source():
    assert "L09" in rules(BASE.replace("80,000.00万元", "[[41,306.85|F0001]]万元"))   # rounding wrong
    assert "L09" in rules(BASE.replace("80,000.00万元", "41,306.84万元"))             # not cited
    assert "L09" in rules(BASE.replace("80,000.00万元", "[[1.00|F0003]]万元"))        # conflict source


def test_structure_rules():
    assert "L01" in rules(BASE.replace("<!-- b:p0004 -->\n详见{{obj:p0004-1}}。\n", ""))      # deleted block
    assert "L03" in rules(BASE.replace("{{obj:p0004-1}}", "图表"))                            # protected object
    assert "L05" in rules(BASE.replace("| 资产总计 | 1,600,000.00 |", "| 资产总计 | 1,600,000.00 |\n| 负债合计 | 1 |"))
    assert "L06" in rules(BASE.replace("# 第五节财务会计信息", "# 第五节 财务信息"))
    assert "L01" in rules(BASE.replace("<!-- b:x0005 locked -->", "<!-- b:x0005 locked -->\n写入锁定块"))
    assert "L02" in rules(BASE + "\n<!-- b:p9999 -->\n自造的 ID\n")
    assert "L04" in rules(BASE.replace("营业收入为80,000.00万元。", "营业收入为80,000.00万元。\n第二行"))


def test_scope_rule():
    new = BASE.replace("80,000.00万元", "80,000.00万元（未变）")
    assert "L07" in rules(new, scope={"p0004"})
    assert "L07" not in rules(new, scope={"p0002"})
    assert rules(BASE + "\n<!-- b:new -->\n新增段落\n", scope={"x0005"}) == []


def test_citation_inside_table_cell_keeps_column_count():
    new = BASE.replace("| 资产总计 | 1,600,000.00 |", "| 资产总计 | [[41,306.84|F0001]] |")
    assert rules(new) == []


# ---------------------------------------------------------------- L10: table columns whose period changed
from bondbuddy_docir.lint import check_report  # noqa: E402

TBASE = """<!-- b:t0001 table rows=3 cols=4 -->
| 项目 | 2024年9月末 | 2023年末 | 2022年末 |
|---|---|---|---|
| 应收票据 | 152.48 | 89.24 | 43.40 |
| 货币资金 | 82,883.66 | 74,343.19 | 60,000.00 |
"""
TSRC = Sources({"facts": [
    {"fact_id": "F0009", "value": None, "unit": "元", "value_state": "nil", "period": {"end": "2025-06-30"}},
    {"fact_id": "F0010", "value": None, "unit": "元", "value_state": "nil", "period": {"end": "2024-12-31"}},
    {"fact_id": "F0021", "value": 709_366_000.0, "unit": "元", "value_state": "value", "period": {"end": "2025-06-30"}},
    {"fact_id": "F0022", "value": 828_890_000.0, "unit": "元", "value_state": "value", "period": {"end": "2024-12-31"}},
]}, None)
HDR = "| 项目 | 2025年6月末 | 2024年末 | 2023年末 |"


def trules(rows):
    new = TBASE.replace("| 项目 | 2024年9月末 | 2023年末 | 2022年末 |", HDR)
    new = new.replace("| 应收票据 | 152.48 | 89.24 | 43.40 |", rows[0]).replace("| 货币资金 | 82,883.66 | 74,343.19 | 60,000.00 |", rows[1])
    return lint(TBASE, new, None, TSRC)


def test_l10_correct_update_passes():
    ok = ["| 应收票据 | [[-|F0009]] | [[-|F0010]] | 89.24 |",                       # nil cited as "-", 2023 reused
          "| 货币资金 | [[70,936.60|F0021]] | [[82,889.00|F0022]] | 74,343.19 |"]
    assert trules(ok) == []


def test_l10_placeholder_needs_pending():
    rows = ["| 应收票据 | 待补 | 待补 | 89.24 |", "| 货币资金 | [[70,936.60|F0021]] | [[82,889.00|F0022]] | 74,343.19 |"]
    assert trules(rows) == []
    new = TBASE.replace("| 应收票据 | 152.48 | 89.24 | 43.40 |", rows[0])
    assert [e["rule"] for e in check_report(new, {"pending": []})] == ["R01"]
    assert check_report(new, {"pending": [{"block_id": "t0001"}]}) == []


def test_l10_old_values_text_and_wrong_period_fail():
    stale = ["| 应收票据 | 152.48 | 89.24 | 89.24 |", "| 货币资金 | [[70,936.60|F0021]] | [[82,889.00|F0022]] | 74,343.19 |"]
    assert {e["rule"] for e in trules(stale)} == {"L10"}                          # old 2024年9月末 value kept
    noted = ["| 应收票据 | 2024年9月末原值：152.48 | [[-|F0010]] | 89.24 |", stale[1]]
    assert any("原值" in e["message"] for e in trules(noted))
    swapped = [stale[0].replace("152.48 | 89.24 |", "[[-|F0009]] | [[-|F0010]] |"),
               "| 货币资金 | [[82,889.00|F0022]] | [[70,936.60|F0021]] | 74,343.19 |"]  # 2024 value under 2025 column
    errs = trules(swapped)
    assert errs and all(e["rule"] == "L10" and "引用的期间" in e["message"] for e in errs)
    bad_dash = ["| 应收票据 | [[0.01|F0009]] | [[-|F0010]] | 89.24 |", stale[1].replace("[[70,936.60|F0021]] | [[82,889.00|F0022]]", "[[70,936.60|F0021]] | [[82,889.00|F0022]]")]
    assert any(e["rule"] == "L09" for e in trules(bad_dash))


# ---------------------------------------------------------------- L11 units
def test_l11_table_and_paragraph_units():
    src = Sources({"facts": [{"fact_id": "F0001", "value": 413068449.37, "unit": "元", "value_state": "value",
                              "period": {"end": "2025-06-30"}}]},
                  {"tables": [{"table_id": "T15", "unit": "元", "rows": [["单位", "期末余额", "比例(%)"], ["财政局", "974,337,400.00", "84.90"]],
                               "columns": [{"label": "单位"}, {"label": "期末余额"}, {"label": "比例(%)"}]}]})
    base = """<!-- b:p0001 -->
单位：万元

<!-- b:t0002 table rows=2 cols=3 -->
| 单位名称 | 期末余额 | 占比 |
|---|---|---|
| 财政局 | 1.00 | 2.00 |

<!-- b:p0003 -->
营业收入为1.00亿元。
"""
    good = base.replace("| 财政局 | 1.00 | 2.00 |", "| 财政局 | [[97,433.74|note:T15R1C1]] | [[84.90|note:T15R1C2]] |") \
               .replace("营业收入为1.00亿元", "营业收入为[[4.13|F0001]]亿元")
    assert [e for e in lint(base, good, None, src) if e["rule"] == "L11"] == []
    bad = good.replace("[[97,433.74|note:T15R1C1]]", "[[974,337,400.00|note:T15R1C1]]") \
              .replace("[[4.13|F0001]]亿元", "[[41,306.84|F0001]]亿元")
    errs = [e for e in lint(base, bad, None, src) if e["rule"] == "L11"]
    assert {e["block_id"] for e in errs} == {"t0002", "p0003"}           # yuan under 万元; 万元 value before 亿元


def test_calc_units_and_percent_conventions():
    from bondbuddy_docir.lint import display_matches
    v = 7_173_345_086.67                                         # calc of amounts, in yuan
    assert display_matches("717,334.51", v, is_calc=True)       # shown in 万元 (docfacts calc --unit 万元)
    assert display_matches("71.73", v, is_calc=True)            # 亿元
    assert not display_matches("717,334.52", v, is_calc=True)   # wrong rounding still fails
    r = 0.534514                                                 # ratio
    assert display_matches("53.45%", r, is_calc=True) and display_matches("53.45", r, is_calc=True)
    assert display_matches("53.45%", 53.4514, is_calc=True, scaled=True)     # expression already *100
    assert not display_matches("53.45%", 53.4514, is_calc=True)              # ... but only when it says so
    assert display_matches("93.25%", 93.25, is_calc=False, scaled=True)      # note "比例(%)" column


def test_l13_unit_aware_consistency():
    from bondbuddy_docir.lint import consistency_issues
    ch1 = "<!-- b:p0001 -->\n有息债务为[[36,552.36|note:T65R8C1]]万元。\n"
    ch2 = "<!-- b:p0002 -->\n有息债务为[[3.66|note:T65R8C1]]亿元。\n"            # other unit: consistent
    ch3 = "<!-- b:p0003 -->\n有息债务为[[36,552.4|note:T65R8C1]]万元。\n"         # same unit, other value
    assert consistency_issues([ch1, ch2]) == []
    iss = consistency_issues([ch1, ch2, ch3])
    assert len(iss) == 1 and iss[0]["unit"] == "万元" and iss[0]["displays"] == ["36,552.36", "36,552.4"]


def test_l13_percent_with_and_without_sign():
    from bondbuddy_docir.lint import consistency_issues
    para = "<!-- b:p0001 -->\n同比下降[[-1.29%|calc:F1/F2-1]]。\n"
    table = """<!-- b:t0002 table rows=2 cols=2 -->
| 项目 | 变动比例（%） |
|---|---|
| 货币资金 | [[-1.29|calc:F1/F2-1]] |
"""
    assert consistency_issues([para, table]) == []
