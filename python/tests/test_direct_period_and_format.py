import unittest
from decimal import Decimal
from pathlib import Path
from tempfile import TemporaryDirectory

from docx import Document


class DirectSpecRegressionTests(unittest.TestCase):
    def test_calendar_boundaries_and_partial_phrase(self):
        from bondbuddy_file_authoring.period_terms import terms, rewrite_period
        data = {"source_reporting_periods": [{"end": "2032-03-31"}],
                "target": {"details": {"target_reporting_periods": [{"end": "2032-06-30"}]}}}
        t = terms(data)
        for before, after in [
                ("2032年3月31日", "2032年6月30日"), ("2032-03-31", "2032-06-30"),
                ("2032年1月至3月", "2032年1月至6月"),
                ("截至2032年3月31日止三个月期间", "截至2032年6月30日止六个月期间")]:
            with self.subTest(before=before):
                self.assertEqual(rewrite_period(before, t), (after, None))
        for value in ("2032年一季度报告", "自2032年3月31日起", "2032年3月31日至2032年9月30日",
                      "2032年3月末及２０３２年３月", "截至2032年3月31日止两个月期间"):
            with self.subTest(value=value):
                self.assertIsNone(rewrite_period(value, t)[0])

    def test_numeric_display_rules(self):
        from bondbuddy_file_authoring import numfmt as fmt
        for value in ("12,34", "(9", "(-9)", "２３.４", "2.01*", "1,23,456"):
            with self.subTest(value=value):
                self.assertIsNone(fmt.parse(value))
        self.assertEqual(fmt.convert(Decimal("12500"), "元", "万元"), Decimal("1.25"))
        f = fmt.column_fmt(["1,234.50", "(4,567.80)", "—"])
        self.assertEqual(fmt.render(Decimal("-1234.565"), f, "—"), "(1,234.57)")
        self.assertIsNone(fmt.column_fmt(["12.00", "12.0"]))
        self.assertIsNone(fmt.render(Decimal("0"), f, None))

    def test_year_only_cannot_be_a_prose_amount(self):
        from bondbuddy_file_authoring import direct_financial as f
        doc = Document()
        doc.add_paragraph("示例制造有限公司 合并资产负债表 单位：万元")
        doc.add_paragraph("资产总计的可比期间为2031、2030年度。")
        with TemporaryDirectory() as name:
            path = Path(name) / "old.docx"
            doc.save(path)
            self.assertFalse(dict(f.docx_facts(path, "示例制造有限公司")[1]))

    def test_real_grid_span_excludes_percentages(self):
        from bondbuddy_file_authoring import direct_financial as f
        doc = Document()
        doc.add_paragraph("示例制造有限公司 合并资产负债表 单位：万元")
        tbl = doc.add_table(rows=3, cols=5)
        tbl.cell(0, 0).text = "项目"
        tbl.cell(0, 1).merge(tbl.cell(0, 2)).text = "2030年末"
        tbl.cell(0, 3).merge(tbl.cell(0, 4)).text = "2029年末"
        for i, s in enumerate(("", "金额", "占比", "金额", "占比")):
            tbl.cell(1, i).text = s
        for i, s in enumerate(("资产总计", "42.20", "100%", "33.30", "100%")):
            tbl.cell(2, i).text = s
        with TemporaryDirectory() as name:
            path = Path(name) / "grouped.docx"
            doc.save(path)
            facts, _, unchecked = f.docx_facts(path, "示例制造有限公司")
            self.assertNotIn("grouped_amount_ratio_header_unchecked", unchecked)
            self.assertEqual(facts["consolidated", "2030-12", "assets"][0][0], Decimal("422000"))
            self.assertEqual(facts["consolidated", "2029-12", "assets"][0][0], Decimal("333000"))


if __name__ == "__main__":
    unittest.main()
