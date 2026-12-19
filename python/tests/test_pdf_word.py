import json
import tempfile
import unittest
from unittest.mock import patch
from pathlib import Path
from docx import Document
from pypdf import PdfReader, PdfWriter
from pypdf.generic import DictionaryObject, NameObject, DecodedStreamObject
from PIL import Image, ImageDraw
from bondbuddy_pdf_word import VERSION, LayoutHTML, checked_table, inspect, extract_page, remote_page, compose, prepare_page


def sample(root):
    writer = PdfWriter()
    page = writer.add_blank_page(width=595, height=842)
    font = DictionaryObject({NameObject('/Type'): NameObject('/Font'), NameObject('/Subtype'): NameObject('/Type1'), NameObject('/BaseFont'): NameObject('/Helvetica')})
    page[NameObject('/Resources')] = DictionaryObject({NameObject('/Font'): DictionaryObject({NameObject('/F1'): writer._add_object(font)})})
    stream = DecodedStreamObject()
    stream.set_data(b'BT /F1 12 Tf 60 780 Td (Synthetic cash flow, 2025, unit CNY) Tj ET\n60 700 m 480 700 l S\n60 670 m 480 670 l S\n60 640 m 480 640 l S\n60 640 m 60 700 l S\n320 640 m 320 700 l S\n480 640 m 480 700 l S\nBT /F1 12 Tf 70 680 Td (Item) Tj ET\nBT /F1 12 Tf 330 680 Td (2025) Tj ET\nBT /F1 12 Tf 70 650 Td (Operating cash flow) Tj ET\nBT /F1 12 Tf 330 650 Td (-125,600.00) Tj ET')
    page[NameObject('/Contents')] = writer._add_object(stream)
    writer.write(root / 'native.pdf')
    image = Image.new("RGB", (900, 1200), "white")
    ImageDraw.Draw(image).text((100, 100), "Synthetic scanned audit", fill="black")
    image.save(root / "scan.pdf", "PDF")
    writer = PdfWriter()
    writer.append(root / "native.pdf")
    writer.append(root / "scan.pdf")
    writer.write(root / "mixed.pdf")


def receipt(text, finish="stop"):
    return {"object": "ocr.result", "page_count": 1, "pages": [{"index": 0, "finish_reason": finish, "text": text}]}


class PdfWordTests(unittest.TestCase):
    def test_native_table_is_editable_with_negative_amount_and_scans_are_separate(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            sample(root)
            self.assertEqual(inspect(root / "mixed.pdf", 500)["page_count"], 2)
            first = extract_page(root / "mixed.pdf", 1, root / "p1.json")
            self.assertFalse(first["needs_ocr"])
            self.assertEqual(first["blocks"][1]["type"], "table")
            table = first["blocks"][1]
            self.assertEqual((table["rows"], table["columns"]), (2, 2))
            self.assertIn("-125,600.00", [c["text"] for c in table["cells"]])
            second = extract_page(root / "mixed.pdf", 2, root / "p2.json")
            self.assertTrue(second["needs_ocr"])
            self.assertEqual(len(PdfReader(root / "p2.pdf").pages), 1)
            (root / "p1.json").write_text(json.dumps(first), encoding="utf-8")
            compose({"pages": [{"page": 1, "path": str(root / "p1.json")}, {"page": 2}]}, root / "result.docx")
            doc = Document(root / "result.docx")
            self.assertEqual(doc.tables[0].cell(1, 1).text, "-125,600.00")
            self.assertIn("未完成识别", "\n".join(p.text for p in doc.paragraphs))

    def test_rich_layout_preserves_merged_headers_empty_zero_dash_and_sign(self):
        raw = '<｜ref｜>title<｜/ref｜><｜box｜>[[0,0,500,40]]<｜/box｜>Cash flow\n<｜ref｜>table<｜/ref｜><table><tr><th rowspan="2">Item</th><th colspan="2">2025</th></tr><tr><th>Consolidated</th><th>Parent</th></tr><tr><td>Operating</td><td>-74,475,101.53</td><td></td></tr><tr><td>Other</td><td>0</td><td>—</td></tr></table>'
        page = remote_page("unused.pdf", 7, receipt(raw))
        self.assertEqual([b["type"] for b in page["blocks"]], ["paragraph", "table"])
        t = page["blocks"][1]
        self.assertEqual((t["rows"], t["columns"]), (4, 3))
        self.assertEqual(t["cells"][0]["row_span"], 2)
        self.assertEqual(t["cells"][1]["column_span"], 2)
        self.assertEqual(t["cells"][-5]["text"], "-74,475,101.53")
        self.assertEqual([c["text"] for c in t["cells"]][-4:], ["", "Other", "0", "—"])
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            page["page"] = 1
            (root / "p.json").write_text(json.dumps(page), encoding="utf-8")
            compose({"pages": [{"page": 1, "path": str(root / "p.json")}]}, root / "result.docx")
            doc = Document(root / "result.docx")
            self.assertEqual(doc.tables[0].cell(2, 1).text, "-74,475,101.53")
            self.assertEqual(doc.tables[0].cell(2, 2).text, "")
            self.assertIn('gridSpan', doc.tables[0]._tbl.xml)
            self.assertIn('vMerge', doc.tables[0]._tbl.xml)
            self.assertEqual(len(doc.tables[0]._tbl.xpath('.//w:tblHeader')), 2)

    def test_native_layout_failure_exports_only_that_page_for_ocr(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            sample(root)
            with patch('bondbuddy_pdf_word.extract_page', side_effect=ValueError('unsupported grid')):
                result = prepare_page(root/'mixed.pdf', 2, root/'fallback.json')
            self.assertTrue(result['needs_ocr'])
            self.assertEqual(len(PdfReader(root/'fallback.pdf').pages), 1)

    def test_markdown_table_is_native_structure_and_missing_cells_are_rejected(self):
        result = remote_page('unused.pdf', 1, receipt('<｜ref｜>table<｜/ref｜>\n| Item | Amount |\n| --- | --- |\n| Cash | -1.25 |\n| Other | |'))
        self.assertEqual(result['blocks'][0]['type'], 'table')
        self.assertEqual([c['text'] for c in result['blocks'][0]['cells']][-3:], ['-1.25','Other',''])
        with self.assertRaises(ValueError):
            remote_page('unused.pdf', 1, receipt('<table><tr><th>A</th><th>B</th></tr><tr><td>Missing second cell</td></tr></table>'))

    def test_malformed_truncated_html_and_oversized_merges_are_not_success(self):
        for text, finish in [("hello", "length"), ('<table><tr><td>unfinished', "stop"), ('<table><tr><td colspan="4000">bad</td></tr></table>', "stop"), ('level\tpage_num\tleft\ttext', "stop")]:
            with self.subTest(text=text), self.assertRaises((ValueError, KeyError)):
                remote_page("unused.pdf", 1, receipt(text, finish))

    def test_html_is_not_executed_and_remote_images_are_not_fetched(self):
        parser = LayoutHTML()
        parser.feed('<script>secret()</script><p>Keep this</p><img src="https://invalid.test/a">')
        self.assertEqual(parser.finish(), [{"type": "paragraph", "text": "Keep this"}])

    def test_page_limit_checks_entire_source_before_any_conversion(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            writer = PdfWriter()
            for _ in range(328):
                writer.add_blank_page(width=595, height=842)
            writer.write(root / "large.pdf")
            self.assertEqual(inspect(root / "large.pdf", 500)["page_count"], 328)
            with self.assertRaises(ValueError):
                inspect(root / "large.pdf", 200)


if __name__ == "__main__":
    unittest.main()
