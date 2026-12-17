"""Page-bound QA evidence. Local OCR only; remote fallback belongs to the host journal."""
import hashlib
import json
import re
import sys
import tempfile
from pathlib import Path

import pdfplumber

VERSION = 'qa-pdf-ocr-v1'
MAX_PAGES = 1000


def span(identity, text, location):
    return dict(id=identity, text=text, location=location,
                sha256=hashlib.sha256(text.encode('utf8')).hexdigest())


def spans(text, prefix, location):
    result = []
    for line in text.splitlines():
        for start in range(0, len(line), 6000):
            part = line[start:start+6000]
            if part.strip():
                result.append(span(f'{prefix}-{len(result)}', part, location))
    return result


def index(source):
    source = Path(source)
    if source.stat().st_size > 100 * 1024 * 1024:
        raise ValueError('QA_PDF_SIZE_LIMIT')
    evidence, pending = [], []
    paragraph = 0
    with pdfplumber.open(source) as document:
        if not 1 <= len(document.pages) <= MAX_PAGES:
            raise ValueError('QA_PDF_PAGE_LIMIT')
        for number, page in enumerate(document.pages, 1):
            # Keep the existing pN identities (including Word page-break paragraphs)
            # so existing answers' citations to native PDF text survive a resume.
            if number > 1:
                evidence.append(span(f'p{paragraph}', '', f'第 {number} 页 / 分页'))
                paragraph += 1
            text = page.extract_text() or ''
            for line in text.splitlines():
                if len(line) > 12000:
                    raise ValueError('QA_PDF_LINE_LIMIT')
                evidence.append(span(f'p{paragraph}', line, f'第 {number} 页 / 文字层 / 段落 {paragraph+1}'))
                paragraph += 1
            area = max(1, page.width * page.height)
            image_coverage = sum(abs((i['x1']-i['x0'])*(i['bottom']-i['top'])) / area for i in page.images)
            # Native text remains available even when a page also needs OCR.
            if image_coverage >= .65 or (not text.strip() and (page.images or page.curves or page.rects)) or (image_coverage >= .5 and len(re.sub(r'\s', '', text)) < 80):
                pending.append(number)
        count = len(document.pages)
    return dict(version=VERSION, page_count=count, pending_pages=pending,
                snapshot=dict(version='project-file-text-v1', sha256=hashlib.sha256(source.read_bytes()).hexdigest(),
                              format='pdf', spans=evidence, warnings=[], coverage='partial' if pending else 'complete'))


def recognize(source, number):
    from .pdf_pages import render_ocr_page
    try:
        metadata, records = render_ocr_page(source, number, 'chi_sim+eng')
        missing, blank = False, False
        if 'width' in metadata:
            try:
                records, missing, blank = recover_missing_lines(source, number, metadata, records)
            except Exception:
                missing = True  # Preserve the first pass when sparse recovery fails.
        texts = [r for r in records if r['text'].strip()]
        confidence = min((r['confidence'] or 0 for r in texts), default=0)
        # A low-confidence cell anywhere can contain the decisive amount/date.
        fallback = not blank and (missing or sum(len(re.sub(r'\s', '', r['text'])) for r in texts) < 8 or confidence < .70 or any('unreadable_cell' in r['uncertainty'] for r in records))
        result = []
        for record in records:
            cell = record.get('cell')
            location = f'第 {number} 页 / 本地 OCR / 置信度 {record["confidence"]}'
            if cell:
                table = number * 1000 + int(cell['table_id'].split('-')[-1])
                location = f'表格 {table} / 行 {cell["row"]} / 列 {cell["column"]} / 合并范围 {cell["row_span"]}×{cell["column_span"]} / {location}'
            if not record['text'].strip() and cell:
                result.append(span(f'ocr-p{number}-r{len(result)}', '', location))
            else:
                result.extend(spans(record['text'], f'ocr-p{number}-r{len(result)}', location))
        return dict(version=VERSION, page=number, spans=result, needs_fallback=fallback,
                    warning='local_low_confidence' if fallback else 'ocr_requires_review')
    except Exception:
        # Do not expose paths or subprocess output in public evidence warnings.
        return dict(version=VERSION, page=number, spans=[], needs_fallback=True, warning='local_ocr_failed')


def recover_missing_lines(source, number, metadata, records):
    """Detect substantial unrecognized ink, then try sparse-text segmentation.

    Page-level Tesseract segmentation can silently omit a short heading while
    reporting high confidence for the body. Confidence alone is insufficient.
    """
    import numpy as np
    from .pdf_pages import render_rgb_page
    from bondbuddy_ocr.engine import _tsv
    with render_rgb_page(source, number) as original:
        image = original.rotate(-metadata['rotation_clockwise'], expand=True)
        try:
            ink = np.asarray(image.convert('L')) < 160
            edge = max(1, min(image.width, image.height)//100)
            ink[:edge, :] = False; ink[-edge:, :] = False
            ink[:, :edge] = False; ink[:, -edge:] = False
            total = int(ink.sum())
            if total < 100:
                return records, False, True
            def missing_ratio():
                remaining = ink.copy()
                for record in records:
                    # Empty cells preserve structure but cannot prove text coverage.
                    if not record['text'].strip():
                        continue
                    x0,y0,x1,y1 = record['bbox']
                    remaining[max(0,y0-3):min(image.height,y1+3),max(0,x0-3):min(image.width,x1+3)] = False
                return int(remaining.sum())/total
            if missing_ratio() <= .15:
                return records, False, False
            with tempfile.TemporaryDirectory(prefix='bb-qa-sparse-') as directory:
                words = _tsv(image, 'chi_sim+eng', directory, number, '11')
            lines = {}
            for word in words:
                lines.setdefault(word['line'], []).append(word)
            for line in lines.values():
                box = [min(w['bbox'][0] for w in line),min(w['bbox'][1] for w in line),max(w['bbox'][2] for w in line),max(w['bbox'][3] for w in line)]
                def same_region(record):
                    a,b,c,d = record['bbox']; x,y,z,t = box
                    overlap = max(0,min(c,z)-max(a,x))*max(0,min(d,t)-max(b,y))
                    return overlap/max(1,min((c-a)*(d-b),(z-x)*(t-y))) > .5
                if not any(same_region(r) for r in records if r['text'].strip()):
                    records.append(dict(text=' '.join(w['text'] for w in line),bbox=box,
                                        confidence=min(w['confidence'] for w in line),cell=None,uncertainty=['ocr_requires_review']))
            records.sort(key=lambda r:(r['bbox'][1],r['bbox'][0]))
            return records, missing_ratio() > .15, False
        finally:
            image.close()


def export_page(source, number, output):
    from pypdf import PdfReader, PdfWriter
    reader = PdfReader(source)
    if not 1 <= number <= len(reader.pages):
        raise ValueError('QA_PDF_PAGE_INVALID')
    writer = PdfWriter()
    writer.add_page(reader.pages[number-1])
    with Path(output).open('wb') as stream:
        writer.write(stream)


if __name__ == '__main__':
    command, source = sys.argv[1:3]
    if command == 'pdf-index':
        Path(sys.argv[3]).write_text(json.dumps(index(source), ensure_ascii=False), encoding='utf8')
    elif command == 'pdf-ocr':
        Path(sys.argv[4]).write_text(json.dumps(recognize(source, int(sys.argv[3])), ensure_ascii=False), encoding='utf8')
    elif command == 'pdf-page':
        export_page(source, int(sys.argv[3]), sys.argv[4])
    else:
        raise ValueError('QA_PDF_COMMAND_INVALID')
