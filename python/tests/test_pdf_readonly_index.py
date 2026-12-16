import hashlib
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from bondbuddy_file_authoring import pdf_readonly_index as index


class ReadonlyIndexTests(unittest.TestCase):
    def test_explicit_scope_does_not_guess_parent(self):
        self.assertIsNone(index.explicit_scope("资产负债表"))
        self.assertIsNone(index.explicit_scope("合并与母公司资产负债表"))
        self.assertEqual(index.explicit_scope("合并资产负债表"), "consolidated")
        self.assertEqual(index.explicit_scope("母公司资产负债表"), "parent")

    def test_blank_dash_are_not_zero(self):
        for raw in ["", "—", "-", "不适用", "1,000*", "(1,000)"]:
            self.assertIsNone(index.number(raw))
        self.assertEqual(index.number("1,234.50"), "1234.50")

    def test_explicit_period_validation(self):
        self.assertEqual(index.periods("2025年1—6月")[0], {"raw":"2025年1—6月", "start":"2025-01-01", "end":"2025-06-30"})
        self.assertEqual(index.periods("2025年2月30日"), [])

    def test_failure_is_separate_diagnostic_not_a_plan(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/"a.pdf";p.write_bytes(b"not a PDF")
            m={"version":index.VERSION,"materials":[{"path":"a.pdf","sha256":index.digest(p)}]}
            r=index.inventory(m,d)
            self.assertEqual(r["status"],"partial")
            self.assertFalse(r["financial_writeback"])
            self.assertNotIn("positions",r)
            self.assertEqual(p.read_bytes(),b"not a PDF")

    def test_hash_and_traversal_rejected_before_parser(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/"a.pdf";p.write_bytes(b"pdf")
            for path,sha in [("../a.pdf",index.digest(p)),("a.pdf","0"*64)]:
                with patch.object(index,"extract") as extract:
                    r=index.inventory({"version":index.VERSION,"materials":[{"path":path,"sha256":sha}]},d)
                    self.assertEqual(r["status"],"partial");extract.assert_not_called()

    def test_nonpdf_does_not_enter_extractor(self):
        with patch.object(index,"extract") as extract:
            self.assertEqual(index.inventory({"version":index.VERSION,"materials":[{"path":"a.docx"}]},".")["status"],"no_pdf")
            extract.assert_not_called()

    def test_native_table_cells_roundtrip_and_source_unchanged(self):
        from pypdf import PdfWriter
        from pypdf.generic import DictionaryObject, NameObject, DecodedStreamObject
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/"a.pdf";writer=PdfWriter();page=writer.add_blank_page(width=400,height=760)
            font=DictionaryObject({NameObject("/Type"):NameObject("/Font"),NameObject("/Subtype"):NameObject("/Type1"),NameObject("/BaseFont"):NameObject("/Helvetica")})
            page[NameObject("/Resources")]=DictionaryObject({NameObject("/Font"):DictionaryObject({NameObject("/F1"):font})})
            stream=DecodedStreamObject();stream.set_data(b"0.5 w 50 700 m 250 700 l S 50 680 m 250 680 l S 50 660 m 250 660 l S 50 660 m 50 700 l S 150 660 m 150 700 l S 250 660 m 250 700 l S BT /F1 10 Tf 55 685 Td (Account) Tj 100 0 Td (2025) Tj ET BT /F1 10 Tf 55 665 Td (Cash) Tj 100 0 Td (1,234.50) Tj ET")
            page[NameObject("/Contents")]=writer._add_object(stream)
            with p.open("wb") as handle:writer.write(handle)
            before=index.digest(p);m={"version":index.VERSION,"materials":[{"path":"a.pdf","sha256":before}]}
            r=index.inventory(m,d);self.assertEqual(r["status"],"indexed")
            cell=r["materials"][0]["tables"][0]["rows"][1][1]
            self.assertEqual(cell["raw_text"],"1,234.50");self.assertEqual(cell["locator"],"pdf/1/table/0/row/1/cell/1")
            self.assertEqual(index.digest(p),before)

    def test_blank_pdf_is_a_gap_not_successful_financial_extraction(self):
        from pypdf import PdfWriter
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/"blank.pdf";writer=PdfWriter();writer.add_blank_page(width=400,height=500)
            with p.open("wb") as handle:writer.write(handle)
            r=index.inventory({"version":index.VERSION,"materials":[{"path":"blank.pdf","sha256":index.digest(p)}]},d)
            self.assertEqual(r["status"],"partial")
            self.assertEqual(r["materials"][0]["pages"][0]["status"],"ocr_required")

    def test_output_must_be_separate_and_exclusive(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d)/"input";root.mkdir();manifest=root/"manifest.json"
            manifest.write_text(json.dumps({"version":index.VERSION,"materials":[]}))
            with self.assertRaisesRegex(ValueError,"OUTPUT_OVERLAPS_INPUT"):
                index.main(["--manifest",str(manifest),"--root",str(root),"--output-dir",str(root/"out")])
            out=Path(d)/"output";args=["--manifest",str(manifest),"--root",str(root),"--output-dir",str(out)]
            index.main(args)
            with self.assertRaises(FileExistsError):index.main(args)


if __name__ == "__main__":
    unittest.main()
