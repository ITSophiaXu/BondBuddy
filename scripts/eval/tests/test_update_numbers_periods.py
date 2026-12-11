import unittest
from decimal import Decimal

from scripts.eval.scorers.update.numbers import equal_value, parse_number, scan_numbers
from scripts.eval.scorers.update.periods import parse_period, scan_periods


class NumberTests(unittest.TestCase):
    def test_numeric_spellings_and_display_precision(self):
        examples = [
            ("1,234.56", "CNY", "1234.56", "CNY", 2),
            ("１，２３４．５６", "CNY", "1234.56", "CNY", 2),
            ("1 234.5 6", "CNY", "1234.56", "CNY", 2),
            ("1,234.56万元", "CNY", "1234.56", "CNY_10K", 2),
            ("12.34亿元", None, "12.34", "CNY_100M", 2),
            ("（1,234.56）", "CNY", "-1234.56", "CNY", 2),
            ("（1,234.56万元）", None, "-1234.56", "CNY_10K", 2),
            ("（1,234.56）万元", None, "-1234.56", "CNY_10K", 2),
            ("-12.50%", None, "-12.50", "PERCENT", 2),
            ("−12.50%", None, "-12.50", "PERCENT", 2),
            ("－12.50％", None, "-12.50", "PERCENT", 2),
            ("1.52倍", None, "1.52", "TIMES", 2),
            ("1.52", "TIMES", "1.52", "TIMES", 2),
        ]
        for raw, hint, value, unit, places in examples:
            with self.subTest(raw=raw):
                result = parse_number(raw, context="cell", unit=hint)
                self.assertEqual((result["status"], result["value"], result["unit"], result["decimal_places"]),
                                 ("value", Decimal(value), unit, places))
                self.assertEqual(result["raw"], raw[result["start"]:result["end"]])

    def test_only_the_configured_zero_forms_are_numeric_cells(self):
        for raw in ("0", "0.00", "零", "-", "—", "－"):
            with self.subTest(raw=raw):
                self.assertEqual(parse_number(raw, context="cell", unit="万元")["value"], Decimal(0))
        for raw in ("", "　 \n"):
            self.assertEqual(parse_number(raw, context="cell", unit="万元")["status"], "blank")
        for raw in ("−", "—万元", "--", "1,23", "不适用"):
            self.assertEqual(parse_number(raw, context="cell")["status"], "unsupported", raw)
        self.assertEqual(scan_numbers("风险—收益。", context="narrative"), [])

    def test_narrative_parentheses_and_pending_markers(self):
        for raw in ("（1,234.56）", "（1,234.56万元）", "（1,234.56）万元"):
            self.assertEqual(parse_number(raw, context="narrative")["status"], "unsupported")
            hit, = scan_numbers("发生额为" + raw + "。", context="narrative")
            self.assertEqual((hit["status"], hit["raw"]), ("unsupported", raw))
        for raw in ("【X】", "【待人工确认】", "【待确认】", "【待补充】"):
            self.assertEqual(parse_number(raw, context="cell")["marker"], raw)
        hit, = scan_numbers("实际余额为【X】万元。", context="narrative")
        self.assertEqual((hit["status"], hit["marker"], hit["unit"]), ("marker", "【X】", "CNY_10K"))

    def test_shared_tail_unit_and_source_offsets(self):
        raw = "截至２０２６年６月３０日，余额分别为１．２０、3.40和 5.60亿元。"
        hits = scan_numbers(raw, context="narrative")
        self.assertEqual([x["value"] for x in hits], [Decimal("1.20"), Decimal("3.40"), Decimal("5.60")])
        self.assertEqual([x["unit"] for x in hits], ["CNY_100M"] * 3)
        self.assertEqual([x["raw"] for x in hits], ["１．２０", "3.40", "5.60亿元"])
        self.assertTrue(all(x["raw"] == raw[x["start"]:x["end"]] for x in hits))
        mixed = scan_numbers("共3项，金额分别为3、4万元和5亿元。", context="narrative")
        self.assertEqual([x["unit"] for x in mixed], [None, "CNY_10K", "CNY_10K", "CNY_100M"])

    def test_periods_do_not_become_financial_values(self):
        raw = "2023年末、2024年末及2025年末分别为1.00、2.00和3.00万元。"
        self.assertEqual([v["value"] for v in scan_numbers(raw, context="narrative")],
                         [Decimal("1"), Decimal("2"), Decimal("3")])
        for raw in ("截至2026年2月30日", "2024、2025和2026年末", "2026年1月至6月", "2026-06-30"):
            self.assertEqual(scan_numbers(raw, context="narrative"), [], raw)
            self.assertEqual(scan_numbers(raw, context="cell"), [], raw)

    def test_comparison_converts_units_and_rounds_once_to_actual_precision(self):
        def number(text, unit=None):
            return parse_number(text, context="cell", unit=unit)

        for expected, actual, verdict in [
            ("1,234.56万元", "12,345,600元", True), ("12.34亿元", "123400万元", True),
            ("12.34万元", "12.34元", False), ("12.34%", "12.34倍", False),
            ("1.25元", "1.3元", True), ("1.25元", "1.2元", False),
            ("−1.25元", "-1.3元", True), ("−1.25元", "-1.2元", False),
            ("12345元", "1.23万元", True), ("12345元", "1.24万元", False),
            ("123456789012345678901234567890.05元", "123456789012345678901234567890.1元", True),
            ("50.00%", "50.01%", False),
        ]:
            with self.subTest(expected=expected, actual=actual):
                self.assertEqual(equal_value(number(expected), number(actual)), verdict)
        self.assertTrue(equal_value({"value": "15200", "unit": "CNY"}, number("1.52万元")))
        for raw in ("【X】", "", "未知"):
            self.assertFalse(equal_value(number("0元"), number(raw)))


class PeriodTests(unittest.TestCase):
    def test_stock_equivalence_and_leap_dates(self):
        for raw in ("2026年6月末", "2026年6月30日", "截至2026年6月30日", "２０２６ 年 ６ 月 末",
                    "2026-06-30", "2026/6/30", "2026.06.30"):
            with self.subTest(raw=raw):
                self.assertEqual(parse_period(raw), {"end": "2026-06-30"})
        self.assertEqual(parse_period("2024年2月底"), {"end": "2024-02-29"})
        for raw in ("2026年13月末", "2026年2月29日", "2026/9/31"):
            self.assertEqual(parse_period(raw), None)
            self.assertEqual(scan_periods(raw)[0]["raw"], raw)

    def test_flow_equivalence_and_ranges(self):
        for raw in ("2026年1-6月", "2026年1—6月", "2026年1~6月", "2026年1～6月",
                    "2026年1月至6月", "2026年1月至2026年6月", "2026年上半年",
                    "2026年1月1日至6月30日", "2026-01-01至2026-06-30"):
            with self.subTest(raw=raw):
                self.assertEqual(parse_period(raw), {"start": "2026-01-01", "end": "2026-06-30"})
        self.assertIsNone(parse_period("2026年6-1月"))
        self.assertEqual(parse_period("2025年12月至2026年2月"), {"start": "2025-12-01", "end": "2026-02-28"})
        for raw in ("2026年初至9月末", "年初至2026年9月30日", "2026年年初至2026年9月底"):
            self.assertEqual(parse_period(raw), {"start": "2026-01-01", "end": "2026-09-30"}, raw)
        self.assertIsNone(parse_period("年初至9月末"))

    def test_annual_and_quarterly_periods(self):
        samples = {
            "2025年度": {"start": "2025-01-01", "end": "2025-12-31"}, "2025年末": {"end": "2025-12-31"},
            "2025年初": {"end": "2025-01-01"}, "2025年一季度末": {"end": "2025-03-31"},
            "2024年第四季度": {"start": "2024-10-01", "end": "2024-12-31"},
            "2026Q2": {"start": "2026-04-01", "end": "2026-06-30"},
            "2026年前三季度": {"start": "2026-01-01", "end": "2026-09-30"},
            "2025年下半年": {"start": "2025-07-01", "end": "2025-12-31"},
        }
        for raw, period in samples.items():
            with self.subTest(raw=raw):
                self.assertEqual(parse_period(raw), period)

    def test_quarters_without_year_separator(self):
        quarters = (
            ("一", "2024-01-01", "2024-03-31"),
            ("二", "2024-04-01", "2024-06-30"),
            ("三", "2024-07-01", "2024-09-30"),
            ("四", "2024-10-01", "2024-12-31"),
        )
        for number, (ordinal, start, end) in enumerate(quarters, 1):
            expected = {"start": start, "end": end}
            for label in (f"2024{ordinal}季度", f"2024{number}季度", f"2024年{ordinal}季度"):
                with self.subTest(label=label):
                    self.assertEqual(parse_period(label), expected)

        for label, expected in (
            ("2024前3个季度", {"start": "2024-01-01", "end": "2024-09-30"}),
            ("截至2024二季度", {"end": "2024-06-30"}),
            ("2024四季度末", {"end": "2024-12-31"}),
            ("2024一季报", {"start": "2024-01-01", "end": "2024-03-31"}),
        ):
            with self.subTest(label=label):
                self.assertEqual(parse_period(label), expected)

        label = "２０２４ ２季"
        self.assertEqual(scan_periods("见" + label + "报"), [
            {"raw": label, "start": 1, "end": 1 + len(label),
             "period": {"start": "2024-04-01", "end": "2024-06-30"}},
        ])

    def test_reference_glossary_ambiguity_and_unresolved_terms(self):
        glossary = {"最近一期末": "2026年6月末", "本期末": "最近一期末", "最近一期": "2026年上半年"}
        self.assertEqual(parse_period("最近一期末", glossary_terms=glossary), {"end": "2026-06-30"})
        self.assertEqual(parse_period("本期末", glossary_terms=glossary), {"end": "2026-06-30"})
        self.assertEqual(parse_period("年初至今", glossary_terms=glossary),
                         {"start": "2026-01-01", "end": "2026-06-30"})
        self.assertIsNone(parse_period("2024年年初至今", glossary_terms=glossary))
        self.assertIsNone(parse_period("最近一期末"))
        self.assertIsNone(parse_period("本期末", glossary_terms={"本期末": "最近一期末", "最近一期末": "本期末"}))
        self.assertIsNone(parse_period("报告期", glossary_terms={"报告期": "2025年度和2026年上半年"}))
        self.assertIsNone(parse_period("2025年度/2025年末"))
        self.assertEqual(scan_periods("近一期末")[0]["period"], None)
        for raw in ("2025年末/年度", "2026年1-6月/6月末"):
            hints = [hit["period"] for hit in scan_periods(raw)]
            self.assertEqual(len(hints), 2)
            self.assertEqual(hints[0]["end"], hints[1]["end"])
            self.assertNotEqual("start" in hints[0], "start" in hints[1])
            self.assertIsNone(parse_period(raw))

    def test_multi_period_offsets_and_shared_year_suffix(self):
        raw = "２０２４ 年末、2025年末、截至2026年6月30日分别为"
        found = scan_periods(raw)
        self.assertEqual([p["period"]["end"] for p in found], ["2024-12-31", "2025-12-31", "2026-06-30"])
        self.assertEqual([raw[p["start"]:p["end"]] for p in found], [p["raw"] for p in found])
        shared = scan_periods("2023、2024和2025年末")
        self.assertEqual([p["period"] for p in shared], [{"end": f"{y}-12-31"} for y in (2023, 2024, 2025)])


if __name__ == "__main__":
    unittest.main()
