"""Batch search and tracked Word edits for a direct DOCX authoring workspace.

This is a convenience tool, not a source of facts. Search results retain source
locations; the author must inspect the relevant original material before editing.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
from collections import Counter, defaultdict
from pathlib import Path
from zipfile import ZipFile

try:  # workspace copy and package test both use this module
    from .word_patch import Patcher, paragraph_text, q, serialized, xml
except ImportError:
    from word_patch import Patcher, paragraph_text, q, serialized, xml


MAX_INDEX_BYTES = 64 * 1024 * 1024
MAX_OPERATIONS = 5000
MAX_SEARCH_OUTPUT = 48_000
PERIOD_MENTION = re.compile(r'20(?:1[5-9]|2[0-9])年(?:[1-9]|1[0-2])?(?:月(?:末|度)?|[-—–至][1-9]?[0-9]月)?|最近[一二三四五六七八九十两0-9]+年(?:及一期)?')
CHAPTER_HEADING = re.compile(r'^第[一二三四五六七八九十百0-9]+[章节]\s*[^。；]{0,80}')


def candidates(root: Path):
    """Produce locations to review, never approved facts or automatic edits."""
    data = json.loads((root / 'input.json').read_text(encoding='utf-8'))
    baseline = data.get('baseline_path')
    source = root / 'direct-material-index.jsonl'
    if not source.is_file():
        source = root / 'scratch' / 'direct-material-index.jsonl'
    if not source.is_file() or not isinstance(baseline, str):
        raise ValueError('先建立材料索引并指定 DOCX 编辑基线')
    with source.open(encoding='utf-8') as stream:
        rows = [json.loads(line) for line in stream]
    original = [row for row in rows if row.get('file') == baseline]
    chapter = '封面与前置部分'
    groups = defaultdict(list)
    tables = defaultdict(list)
    location_chapter = {}
    for row in original:
        location, value = row.get('location', ''), row.get('text', '')
        if not isinstance(location, str) or not isinstance(value, str):
            continue
        if location.startswith('docx/p/'):
            heading = CHAPTER_HEADING.match(value.strip())
            if heading:
                chapter = heading.group(0)
            location_chapter[location] = chapter
            mentions = sorted(set(PERIOD_MENTION.findall(value)))
            if mentions:
                groups[chapter].append({'id': hashlib.sha256((baseline + location).encode()).hexdigest()[:16],
                                        'kind': 'period_text', 'location': location, 'mentions': mentions[:12],
                                        'preview': value[:180], 'status': 'pending_review'})
        elif location.startswith('docx/t/'):
            parts = location.split('/')
            if len(parts) == 5:
                location_chapter['/'.join(parts[:3])] = chapter
                tables[(chapter, '/'.join(parts[:3]))].append(row)
    for (chapter, location), cells in tables.items():
        matches = [row for row in cells if PERIOD_MENTION.search(row.get('text', ''))]
        if not matches:
            continue
        mentions = sorted({match for row in matches for match in PERIOD_MENTION.findall(row['text'])})
        groups[chapter].append({'id': hashlib.sha256((baseline + location).encode()).hexdigest()[:16],
                                'kind': 'period_table', 'location': location, 'mentions': mentions[:12],
                                'preview': ' | '.join(row.get('text', '')[:60] for row in cells[:5])[:180],
                                'cells': len(cells), 'status': 'pending_review'})
    report_path = root / 'scratch' / 'financial-map.json'
    if report_path.is_file():
        report = json.loads(report_path.read_text(encoding='utf-8'))
        for table in report.get('tables', []):
            body_index = table.get('body_index')
            if not isinstance(body_index, int) or body_index < 0 or table.get('status') in ('proposed', 'no_change'):
                continue
            location = f'docx/t/{body_index}'
            if location not in location_chapter:
                continue
            chapter = location_chapter.get(location, '待定位财务表')
            existing = next((item for item in groups[chapter] if item['location'] == location), None)
            if existing:
                existing['financial_review'] = table.get('status')
            else:
                groups[chapter].append({'id': hashlib.sha256((baseline + location).encode()).hexdigest()[:16],
                                        'kind': 'financial_review_table', 'location': location,
                                        'preview': str(table.get('title') or '')[:180],
                                        'financial_review': table.get('status'), 'status': 'pending_review'})
    finance_path = root / 'scratch' / 'financial-plan.json'
    if finance_path.is_file():
        finance = json.loads(finance_path.read_text(encoding='utf-8'))
        proposals = Counter()
        for operation in finance.get('operations', []):
            location = operation.get('location', '')
            match = re.match(r'^docx/t/\d+', location)
            if match:
                proposals[match.group(0)] += 1
        for location, count in proposals.items():
            chapter = location_chapter.get(location, '待定位财务表')
            existing = next((item for item in groups[chapter] if item['location'] == location), None)
            if existing:
                existing['financial_proposals'] = count
            else:
                groups[chapter].append({'id': hashlib.sha256((baseline + location).encode()).hexdigest()[:16],
                                        'kind': 'financial_proposal_table', 'location': location,
                                        'preview': '财务数据候选修改，须对照 financial-map.json 和原件',
                                        'financial_proposals': count, 'status': 'pending_review'})
    result = {'version': 'direct-candidate-map-v1', 'input_hash': data.get('input_hash'),
              'baseline_path': baseline, 'index_sha256': hashlib.sha256(source.read_bytes()).hexdigest(),
              'claims': 'Candidate positions only; periods, evidence and edits require review.',
              'chapters': [{'name': name, 'candidates': items} for name, items in groups.items()],
              'counts': {'chapters': len(groups), 'candidates': sum(map(len, groups.values())),
                         'by_kind': dict(Counter(item['kind'] for items in groups.values() for item in items))}}
    target = root / 'candidate-map.json'
    temporary = target.with_suffix('.tmp')
    try:
        temporary.write_text(json.dumps(result, ensure_ascii=False, separators=(',', ':')), encoding='utf-8')
        temporary.replace(target)
    finally:
        temporary.unlink(missing_ok=True)
    print(json.dumps({'candidate_map': target.name, **result['counts']}, ensure_ascii=False))


def _workspace_path(root: Path, relative: str) -> Path:
    if not isinstance(relative, str) or not relative or Path(relative).is_absolute():
        raise ValueError('工作台相对路径无效')
    target = (root / relative).resolve()
    if not target.is_relative_to(root.resolve()):
        raise ValueError('路径越出工作台')
    return target


def _records(root: Path):
    data = json.loads((root / 'input.json').read_text(encoding='utf-8'))
    sources = [*data['materials'], *({'path': item['local_path']} for item in data.get('knowledge', []))]
    for material in sources:
        path = _workspace_path(root, material['path'])
        suffix = path.suffix.lower()
        if suffix == '.docx':
            with ZipFile(path) as package:
                if sum(member.file_size for member in package.infolist()) > 250_000_000:
                    raise ValueError(f'Office 文件展开后超出读取限制：{material["path"]}')
                document = xml(package.read('word/document.xml'))
                if any(member.filename.startswith('word/media/') for member in package.infolist()):
                    yield {'file': material['path'], 'location': 'embedded-images', 'text': '',
                           'note': '含内嵌图片，须检查图中信息'}
            body = document.find(q('body'))
            for body_index, node in enumerate(body):
                if node.tag == q('p'):
                    value = paragraph_text(node)
                    if value.strip():
                        yield {'file': material['path'], 'location': f'docx/p/{body_index}', 'text': value}
                elif node.tag == q('tbl'):
                    for row_index, row in enumerate(node.findall(q('tr'))):
                        for col_index, cell in enumerate(row.findall(q('tc'))):
                            value = '\n'.join(paragraph_text(p) for p in cell.findall(q('p')))
                            if value.strip():
                                yield {'file': material['path'], 'location': f'docx/t/{body_index}/{row_index}/{col_index}', 'text': value}
        elif suffix == '.pdf':
            from pypdf import PdfReader
            pdf = PdfReader(str(path), strict=False)
            for page_no, page in enumerate(pdf.pages, 1):
                value = page.extract_text() or ''
                yield {'file': material['path'], 'location': f'pdf/{page_no}', 'text': value,
                       **({} if value.strip() else {'note': '该页无可提取文字，须检查原页或 OCR'})}
        elif suffix == '.xlsx':
            from openpyxl import load_workbook
            from urllib.parse import quote
            workbook = load_workbook(path, read_only=True, data_only=True)
            try:
                for sheet in workbook:
                    for row_no, row in enumerate(sheet, 1):
                        cells = [f'{cell.coordinate}={cell.value}' for cell in row if cell.value is not None]
                        if cells:
                            yield {'file': material['path'], 'location': f'xlsx/{quote(sheet.title, safe="")}/{row_no}', 'text': ' | '.join(cells)}
            finally:
                workbook.close()
        elif suffix in {'.txt', '.md', '.csv'}:
            value = path.read_text(encoding='utf-8-sig', errors='replace')
            for line_no, line in enumerate(value.splitlines(), 1):
                if line.strip():
                    yield {'file': material['path'], 'location': f'text/{line_no}-{line_no}', 'text': line}
        else:
            yield {'file': material['path'], 'location': 'unindexed', 'text': '',
                   'note': '此格式未建立文字索引，须直接检查原件'}


def index(root: Path, output: str = 'scratch/direct-material-index.jsonl'):
    target = _workspace_path(root, output)
    target.parent.mkdir(exist_ok=True)
    temporary = target.with_suffix('.tmp')
    count = size = 0
    needs_original = []
    needs_original_count = 0
    try:
        with temporary.open('w', encoding='utf-8') as out:
            for record in _records(root):
                if record.get('note'):
                    needs_original_count += 1
                    if len(needs_original) < 30:
                        needs_original.append({key: record[key] for key in ('file', 'location', 'note')})
                line = json.dumps(record, ensure_ascii=False) + '\n'
                size += len(line.encode('utf-8'))
                if size > MAX_INDEX_BYTES:
                    raise ValueError('材料索引超过 64 MiB；请按文件分批处理原件')
                out.write(line)
                count += 1
        temporary.replace(target)
    finally:
        temporary.unlink(missing_ok=True)
    print(json.dumps({'index': str(target.relative_to(root)), 'records': count, 'bytes': size,
                      'needs_original_review_count': needs_original_count,
                      'needs_original_review': needs_original}, ensure_ascii=False))


def search(root: Path, terms: list[str], per_term: int):
    if not terms or len(terms) > 40 or any(not term.strip() or len(term) > 120 for term in terms):
        raise ValueError('一次提供 1–40 个检索词，每词不超过 120 字符')
    target = root / 'direct-material-index.jsonl'
    if not target.is_file():
        target = root / 'scratch' / 'direct-material-index.jsonl'
    if not target.is_file():
        raise ValueError('先运行 index 建立一次性材料索引')
    hits = {term: [] for term in terms}
    with target.open(encoding='utf-8') as stream:
        for line in stream:
            record = json.loads(line)
            value = record['text']
            for term in terms:
                if len(hits[term]) >= per_term:
                    continue
                match = re.search(re.escape(term), value, re.IGNORECASE)
                if match:
                    start = max(0, match.start() - 150)
                    end = min(len(value), match.end() + 250)
                    hits[term].append({'file': record['file'], 'location': record['location'], 'excerpt': value[start:end]})
            if all(len(values) >= per_term for values in hits.values()):
                break
    rendered = json.dumps({'results': hits}, ensure_ascii=False)
    if len(rendered.encode('utf-8')) > MAX_SEARCH_OUTPUT:
        raise ValueError('检索结果过长；缩小关键词或每词条数')
    print(rendered)


def apply(root: Path, plan_path: str):
    data = json.loads((root / 'input.json').read_text(encoding='utf-8'))
    plan = json.loads(_workspace_path(root, plan_path).read_text(encoding='utf-8'))
    if plan.get('version') != 'direct-batch-v1' or not isinstance(plan.get('operations'), list):
        raise ValueError('编辑计划须为 direct-batch-v1 operations 数组')
    operations = plan['operations']
    if not operations or len(operations) > MAX_OPERATIONS:
        raise ValueError('编辑计划须包含 1–5000 项修改')
    source = _workspace_path(root, data['baseline_path'])
    if source.suffix.lower() != '.docx':
        raise ValueError('直接编辑基线必须是 DOCX')
    with ZipFile(source) as package:
        document = xml(package.read('word/document.xml'))
        body = document.find(q('body'))
        if body is None:
            raise ValueError('原稿缺少 Word 正文')
        patcher = Patcher(document, revision=True, author=data['revision_author'])
        used = set()
        for operation in operations:
            if not isinstance(operation, dict) or set(operation) != {'location', 'old', 'new'}:
                raise ValueError('每项修改只接受 location、old、new')
            location, old, new = (operation[key] for key in ('location', 'old', 'new'))
            if not all(isinstance(value, str) for value in (location, old, new)) or old == new or len(old) > 100_000 or len(new) > 100_000:
                raise ValueError('修改文字无效或过长')
            if location in used:
                raise ValueError('同一位置须合并为一次修改')
            used.add(location)
            match = re.fullmatch(r'docx/(p|t)/(\d+)(?:/(\d+)/(\d+))?', location)
            if not match or int(match[2]) >= len(body):
                raise ValueError(f'原稿位置无效：{location}')
            node = body[int(match[2])]
            if match[1] == 'p' and match[3] is None and node.tag == q('p'):
                target = node
            elif match[1] == 't' and match[3] is not None and node.tag == q('tbl'):
                row, col = int(match[3]), int(match[4])
                rows = node.findall(q('tr'))
                if row >= len(rows):
                    raise ValueError(f'原稿表格位置无效：{location}')
                cells = rows[row].findall(q('tc'))
                if col >= len(cells):
                    raise ValueError(f'原稿表格位置无效：{location}')
                target = cells[col]
            else:
                raise ValueError(f'原稿位置类型不匹配：{location}')
            patcher.patch(target, old, new)
        output = root / 'output' / 'tracked.docx'
        output.parent.mkdir(exist_ok=True)
        temporary = output.with_suffix('.tmp')
        try:
            with ZipFile(temporary, 'w') as result:
                for member in package.infolist():
                    result.writestr(member, serialized(document) if member.filename == 'word/document.xml' else package.read(member.filename))
            temporary.replace(output)
        finally:
            temporary.unlink(missing_ok=True)
    print(json.dumps({'tracked': str(output.relative_to(root)), 'operations': len(operations)}, ensure_ascii=False))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=['index', 'candidates', 'search', 'apply'])
    parser.add_argument('--root', default='.')
    parser.add_argument('--terms', help='JSON array of search terms')
    parser.add_argument('--per-term', type=int, default=3)
    parser.add_argument('--plan', default='scratch/edit-plan.json')
    parser.add_argument('--output', default='scratch/direct-material-index.jsonl')
    args = parser.parse_args()
    root = Path(args.root).resolve()
    if args.action == 'index':
        index(root, args.output)
    elif args.action == 'candidates':
        candidates(root)
    elif args.action == 'search':
        if not 1 <= args.per_term <= 10:
            parser.error('--per-term must be 1–10')
        search(root, json.loads(args.terms or '[]'), args.per_term)
    else:
        apply(root, args.plan)


if __name__ == '__main__':
    main()
