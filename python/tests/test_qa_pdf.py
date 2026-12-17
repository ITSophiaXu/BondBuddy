import hashlib
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from PIL import Image, ImageDraw, ImageFont
from pypdf import PdfReader, PdfWriter
from bondbuddy_file_authoring.qa_pdf import index, recognize, export_page


def scanned(path, chinese=False):
    image = Image.new('RGB', (1600, 2100), 'white')
    font = next((p for p in (['/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc'] if chinese else []) + ['/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf',
                            'C:/Windows/Fonts/arial.ttf'] if Path(p).exists()), None)
    draw = ImageDraw.Draw(image)
    draw.text((120, 300), '公司章程 第一条' if chinese else 'Company charter Article 1', fill='black', font=ImageFont.truetype(font, 58) if font else ImageFont.load_default(size=58))
    draw.text((120, 470), '注册资本 125.50 万元' if chinese else 'Funding amount 125.50 million', fill='black', font=ImageFont.truetype(font, 58) if font else ImageFont.load_default(size=58))
    image.save(path, 'PDF', resolution=150)


class QaPdfTests(unittest.TestCase):
    def test_mixed_pdf_preserves_native_text_and_ocr_only_targets_the_scanned_page(self):
        from test_project_qa import pdf_fixture
        with tempfile.TemporaryDirectory() as td:
            root = Path(td); pdf_fixture(root/'native.pdf', ['Native amount 800.25'])
            scanned(root/'scan.pdf')
            writer = PdfWriter()
            for name in ['native.pdf', 'scan.pdf']:
                writer.append(root/name)
            writer.write(root/'mixed.pdf')
            result = index(root/'mixed.pdf')
            self.assertEqual(result['pending_pages'], [2])
            self.assertEqual(result['snapshot']['spans'][0]['id'], 'p0')
            self.assertIn('800.25', result['snapshot']['spans'][0]['text'])

    def test_scanned_page_is_pending_with_no_invented_text_and_original_hash(self):
        with tempfile.TemporaryDirectory() as td:
            path = Path(td)/'scan.pdf'; scanned(path); before = path.read_bytes()
            result = index(path)
            self.assertEqual(result['pending_pages'], [1])
            self.assertEqual(result['snapshot']['spans'], [])
            self.assertEqual(result['snapshot']['sha256'], hashlib.sha256(before).hexdigest())
            self.assertEqual(before, path.read_bytes())
            export_page(path, 1, Path(td)/'single.pdf')
            self.assertEqual(len(PdfReader(Path(td)/'single.pdf').pages), 1)

    def test_low_confidence_and_engine_failure_request_fallback(self):
        record = dict(text='125.50', confidence=.45, uncertainty=['low_confidence'], cell=None)
        with patch('bondbuddy_file_authoring.pdf_pages.render_ocr_page', return_value=({}, [record])):
            result = recognize('unused.pdf', 4)
            self.assertTrue(result['needs_fallback']); self.assertEqual(result['spans'][0]['text'], '125.50')
            self.assertIn('第 4 页', result['spans'][0]['location'])
        with patch('bondbuddy_file_authoring.pdf_pages.render_ocr_page', side_effect=RuntimeError('private path or secret')):
            result = recognize('unused.pdf', 4)
            self.assertEqual(result['spans'], []); self.assertTrue(result['needs_fallback'])
            self.assertNotIn('private', str(result))

    @unittest.skipUnless(shutil.which('tesseract'), 'requires installed local OCR engine')
    def test_real_local_ocr_reads_image_only_pdf(self):
        with tempfile.TemporaryDirectory() as td:
            path = Path(td)/'scan.pdf'; scanned(path)
            result = recognize(path, 1)
            text = ' '.join(s['text'] for s in result['spans'])
            self.assertIn('125.50', text); self.assertIn('Article', text)
            self.assertTrue(all('第 1 页' in s['location'] for s in result['spans']))

    @unittest.skipUnless(shutil.which('tesseract') and Path('/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc').exists(), 'requires local Chinese OCR and a CJK font')
    def test_real_chinese_charter_and_decimal(self):
        with tempfile.TemporaryDirectory() as td:
            path = Path(td)/'chinese.pdf'; scanned(path, chinese=True)
            result = recognize(path, 1)
            text = ''.join(s['text'] for s in result['spans']).replace(' ', '')
            self.assertIn('公司章程', text); self.assertIn('125.50', text)

    def test_table_blanks_zero_and_dash_are_distinct_with_row_column_locators(self):
        records = [dict(text=text, confidence=.99, uncertainty=[], cell=dict(table_id='table-1',row=1,column=i+1,row_span=1,column_span=1)) for i,text in enumerate(['', '0', '—'])]
        with patch('bondbuddy_file_authoring.pdf_pages.render_ocr_page', return_value=({},records)):
            result = recognize('unused.pdf', 3)
            self.assertEqual([s['text'] for s in result['spans']], ['', '0', '—'])
            self.assertTrue(all(s['location'].startswith('表格 3001 / 行 1 / 列 ') for s in result['spans']))


if __name__ == '__main__':
    unittest.main()
