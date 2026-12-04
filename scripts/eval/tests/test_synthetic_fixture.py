import importlib.util
import tempfile
import unittest
from decimal import Decimal
from pathlib import Path
from zipfile import ZipFile

from lxml import etree


MODULE = Path(__file__).resolve().parents[1] / "fixtures" / "synthetic" / "make_fixture.py"
SPEC = importlib.util.spec_from_file_location("phase1_fixture", MODULE)
fixture = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(fixture)
NS = {"w": fixture.W, "s": fixture.S}


def read_xml(archive, name):
    return etree.fromstring(archive.read(name))


class SyntheticFixtureTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.inputs = fixture.make_fixture(self.root / "case")

    def test_is_deterministic_and_preserves_existing_outputs(self):
        first = {name: path.read_bytes() for name, path in self.inputs.items()}
        fixture.make_fixture(self.root / "case")
        repeated = fixture.make_fixture(self.root / "another-case")
        self.assertEqual(first, {name: path.read_bytes() for name, path in repeated.items()})
        self.inputs["requirements.txt"].write_text("existing work", encoding="utf-8")
        with self.assertRaises(FileExistsError):
            fixture.make_fixture(self.root / "case")
        self.assertEqual(self.inputs["requirements.txt"].read_text(), "existing work")

    def test_opc_relationships_and_content_types_use_the_default_namespace(self):
        for name in ("historical.docx", "gold.docx", "financial.xlsx"):
            with ZipFile(self.inputs[name]) as archive:
                for part in archive.namelist():
                    if part.endswith(".rels") or part == "[Content_Types].xml":
                        with self.subTest(name=name, part=part):
                            root = read_xml(archive, part)
                            self.assertIsNone(root.prefix)
                            self.assertEqual(root.nsmap[None], etree.QName(root).namespace)

    def test_word_pair_contains_specified_changes_and_style_inheritance(self):
        for name, expected_cutoff in (("historical.docx", "2025年12月31日"), ("gold.docx", "2026年6月30日")):
            with self.subTest(name=name), ZipFile(self.inputs[name]) as archive:
                self.assertIsNone(archive.testzip())
                tree = read_xml(archive, "word/document.xml")
                tables = tree.xpath("w:body/w:tbl", namespaces=NS)
                self.assertEqual(len(tables), 8)
                labels = tables[0].xpath(".//w:t/text()", namespaces=NS)
                self.assertEqual(labels[labels.index("最近一期末") + 1], expected_cutoff)
                self.assertEqual(labels[labels.index("本期") + 1], labels[labels.index("最近一期") + 1])
                columns = tables[1].xpath("./w:tr[1]/w:tc/w:p/w:r/w:t/text()", namespaces=NS)
                self.assertEqual(columns, ["项目", "2024年末", "2025年末", "2026年6月末"]
                                 if name == "gold.docx" else ["项目", "2023年末", "2024年末", "2025年末"])
                paragraphs = tree.xpath("w:body/w:p/w:r/w:t/text()", namespaces=NS)
                self.assertIn("发行人不存在对外担保。", paragraphs)
                self.assertEqual(any("原合作安排" in text for text in paragraphs), name == "historical.docx")
                self.assertEqual(any("本次补充说明" in text for text in paragraphs), name == "gold.docx")
                self.assertEqual(sum("分别为" in text for text in paragraphs), 1)
                self.assertEqual(sum("=" in text for text in paragraphs), 5)
                self.assertIn("word/footer1.xml", archive.namelist())
                styles = read_xml(archive, "word/styles.xml")
                self.assertEqual(styles.xpath("w:style[@w:styleId='BodyText']/w:basedOn/@w:val", namespaces=NS), ["Normal"])

    def test_spreadsheet_supplies_raw_unrounded_components_and_missing_ebitda(self):
        with ZipFile(self.inputs["financial.xlsx"]) as archive:
            self.assertIsNone(archive.testzip())
            book = read_xml(archive, "xl/workbook.xml")
            self.assertEqual(book.xpath("s:sheets/s:sheet/@name", namespaces=NS), [
                "合并资产负债表", "合并利润表", "合并现金流量表", "母公司资产负债表", "母公司利润表", "母公司现金流量表",
            ])
            page = read_xml(archive, "xl/worksheets/sheet1.xml")
            raw = {}
            for row in page.xpath("s:sheetData/s:row[position()>3]", namespaces=NS):
                label = row.xpath("s:c[1]//s:t/text()", namespaces=NS)[0]
                raw[label] = Decimal(row.xpath("s:c[2]/s:v/text()", namespaces=NS)[0])
            self.assertEqual(raw["递延收益"], 0)
            self.assertEqual(fixture.display(raw["负债合计"] / raw["资产总计"] * 100), "50.00")
            assets = Decimal(fixture.display(raw["资产总计"] / 10_000))
            liabilities = Decimal(fixture.display(raw["负债合计"] / 10_000))
            self.assertEqual(fixture.display(liabilities / assets * 100), "50.01")
            strings = [s for n in archive.namelist() if n.startswith("xl/worksheets/")
                       for s in read_xml(archive, n).xpath(".//s:t/text()", namespaces=NS)]
            self.assertFalse(any("折旧" in s or "摊销" in s or "利息支出" in s for s in strings))
        with ZipFile(self.inputs["gold.docx"]) as archive:
            doc = read_xml(archive, "word/document.xml")
            values = doc.xpath("//w:tr[w:tc[1]//w:t='EBITDA利息保障倍数']/w:tc[last()]//w:t/text()", namespaces=NS)
            self.assertEqual(values, ["【待人工确认】"])
        variant = fixture.make_fixture(self.root / "ppn", pending_policy="ppn")
        with ZipFile(variant["gold.docx"]) as archive:
            doc = read_xml(archive, "word/document.xml")
            values = doc.xpath("//w:tr[w:tc[1]//w:t='EBITDA利息保障倍数']/w:tc[last()]//w:t/text()", namespaces=NS)
            self.assertEqual(values, ["【X】"])


if __name__ == "__main__":
    unittest.main()
