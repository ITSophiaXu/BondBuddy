"""Batch search and tracked Word edits for a direct DOCX authoring workspace.

This is a convenience tool, not a source of facts. Search results retain source
locations; the author must inspect the relevant original material before editing.
"""
from __future__ import annotations

import argparse
import sys
import json
import re
from pathlib import Path
from tempfile import NamedTemporaryFile
from zipfile import ZipFile

try:  # workspace copy and package test both use this module
    from .word_patch import PatchError, Patcher, paragraph_text, paragraphs, q, serialized, xml
except ImportError:
    from word_patch import PatchError, Patcher, paragraph_text, paragraphs, q, serialized, xml


MAX_INDEX_BYTES = 64 * 1024 * 1024
MAX_OPERATIONS = 5000
MAX_SEARCH_OUTPUT = 48_000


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


def index(root: Path):
    target = root / 'scratch' / 'direct-material-index.jsonl'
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


class InvalidPlan(ValueError):
    def __init__(self, checked, errors):
        super().__init__(errors[0]['hint'])
        self.report = {'ok': False, 'checked': checked, 'errors': errors}


def _edit_target(body, location, used):
    match = re.fullmatch(r'docx/(p|t)/(\d+)(?:/(\d+)/(\d+))?', location) if len(location) <= 128 else None
    if not match or (match[1] == 't') != (match[3] is not None):
        raise PatchError('BAD_LOCATION', '请使用原稿的段落位置或物理单元格位置。')
    block = int(match[2])
    indices = (block,) if match[1] == 'p' else (block, int(match[3]), int(match[4]))
    key = (match[1], *indices)
    if key in used:
        raise PatchError('DUPLICATE_LOCATION', '同一位置须合并为一次修改。')
    used.add(key)
    if block >= len(body):
        raise PatchError('OUT_OF_RANGE', '原稿正文位置超出范围。')
    node = body[block]
    if node.tag != q('p' if match[1] == 'p' else 'tbl'):
        raise PatchError('BAD_LOCATION', '原稿位置类型不匹配。')
    if match[1] == 'p':
        return node
    _, row, col = indices
    rows = node.findall(q('tr'))
    cells = rows[row].findall(q('tc')) if row < len(rows) else []
    if col >= len(cells):
        raise PatchError('OUT_OF_RANGE', '原稿表格物理单元格超出范围。')
    target = cells[col]
    vertical = target.find(q('tcPr') + '/' + q('vMerge'))
    if vertical is not None and vertical.get(q('val'), 'continue') == 'continue':
        raise PatchError('VMERGE_CONTINUATION', '请使用 read_material 返回的 anchor 修改纵向合并起始单元格。')
    if target.find('.//' + q('tbl')) is not None:
        raise PatchError('NESTED_TABLE', '此位置含嵌套表，请列为待人工确认。')
    return target


def _apply_operations(body, patcher, operations, plan_path):
    used, errors = set(), []
    for i, operation in enumerate(operations):
        location = operation.get('location') if isinstance(operation, dict) else None
        target = None
        try:
            if not isinstance(operation, dict) or set(operation) != {'location', 'old', 'new'}:
                raise PatchError('BAD_OPERATION', '每项修改只接受 location、old、new。')
            old, new = operation['old'], operation['new']
            if not isinstance(location, str):
                raise PatchError('BAD_LOCATION', '原稿位置应为字符串。')
            if not all(isinstance(s, str) and len(s) <= 100_000 for s in (old, new)) or old == new:
                raise PatchError('BAD_OPERATION', '修改文字无效或过长。')
            target = _edit_target(body, location, used)
            patcher.patch(target, old, new)
        except ValueError as exc:
            code = exc.code if isinstance(exc, PatchError) else 'UNSUPPORTED_CONTENT'
            error = {'i': i, 'plan': plan_path, 'location': location[:128] if isinstance(location, str) else None,
                     'code': code, 'hint': str(exc)}
            if code == 'OLD_MISMATCH':
                error.update(expected=old[:120], actual='\n'.join(paragraph_text(p) for p in paragraphs(target))[:120])
            errors.append(error)
    if errors:
        raise InvalidPlan(len(operations), errors)


def apply(root: Path, plan_path: str):
    data = json.loads((root / 'input.json').read_text(encoding='utf-8'))
    path = _workspace_path(root, plan_path)
    if not path.is_file():
        raise InvalidPlan(0, [{'plan':plan_path, 'code':'PLAN_MISSING', 'hint':'找不到编辑计划。'}])
    try:
        plan = json.loads(path.read_text(encoding='utf-8'))
    except (ValueError, UnicodeError) as exc:
        raise InvalidPlan(0, [{'plan':plan_path, 'code':'BAD_PLAN', 'hint':'编辑计划不是有效的 UTF-8 JSON。'}]) from exc
    if not isinstance(plan, dict) or plan.get('version') != 'direct-batch-v1' or not isinstance(plan.get('operations'), list):
        raise InvalidPlan(0, [{'plan':plan_path, 'code':'BAD_PLAN', 'hint':'编辑计划须为 direct-batch-v1 operations 数组。'}])
    operations = plan['operations']
    if not operations or len(operations) > MAX_OPERATIONS:
        raise InvalidPlan(0, [{'plan':plan_path, 'code':'BAD_PLAN', 'hint':'编辑计划须包含 1–5000 项修改。'}])
    source = _workspace_path(root, data['baseline_path'])
    if source.suffix.lower() != '.docx':
        raise ValueError('直接编辑基线必须是 DOCX')
    with ZipFile(source) as package:
        document = xml(package.read('word/document.xml'))
        body = document.find(q('body'))
        if body is None:
            raise ValueError('原稿缺少 Word 正文')
        patcher = Patcher(document, revision=True, author=data['revision_author'])
        _apply_operations(body, patcher, operations, plan_path)
        output = root / 'output' / 'tracked.docx'
        output.parent.mkdir(exist_ok=True)
        with NamedTemporaryFile(dir=output.parent, suffix='.tmp', delete=False) as temp:
            temporary = Path(temp.name)
        try:
            with ZipFile(temporary, 'w') as result:
                for member in package.infolist():
                    result.writestr(member, serialized(document) if member.filename == 'word/document.xml' else package.read(member.filename))
            temporary.replace(output)
        finally:
            temporary.unlink(missing_ok=True)
    print(json.dumps({'tracked': str(output.relative_to(root)), 'operations': len(operations)}, ensure_ascii=False))


def main():
    if {"-h", "--help"}.intersection(sys.argv[1:]):
        check = argparse.ArgumentParser(add_help=False, allow_abbrev=False)
        check.add_argument("--root", type=Path, default=Path.cwd())
        options, rest = check.parse_known_args()
        inventory = options.root / "scratch/update-inventory.json"
        if inventory.is_file():
            from bondbuddy_file_authoring.direct_worklist import load
            if load(options.root.resolve(),"scratch/update-inventory.json").get("version") == "direct-inventory-summary-v1":
                from bondbuddy_file_authoring.prepared_commands import HELP
                action = next((arg for arg in rest if arg in HELP),None)
                print(HELP[action] if action else "\n".join(HELP.values()))
                return
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=['index', 'search', 'read', 'decide', 'check', 'apply', 'status'])
    parser.add_argument('--card', action='store_true')
    parser.add_argument('--full', action='store_true')
    parser.add_argument('--root', default='.')
    parser.add_argument('--terms', help='JSON array of search terms')
    parser.add_argument('--per-term', type=int, default=3)
    parser.add_argument('--plan', default='scratch/edit-plan.json')
    parser.add_argument('--plans', nargs='+')
    parser.add_argument('--dry-run', action='store_true')
    parser.add_argument('--post')
    parser.add_argument('--item')
    parser.add_argument('--table')
    parser.add_argument('--section')
    parser.add_argument('--loc')
    parser.add_argument('--material')
    parser.add_argument('--sheet')
    parser.add_argument('--cursor', type=int, default=0)
    parser.add_argument('--next-batch', action='store_true')
    parser.add_argument('--max-items', type=int, choices=range(1,61), default=30)
    parser.add_argument('--file', default='scratch/decisions.json')
    parser.add_argument('--rest',choices=['pending'])
    parser.add_argument('--reason')
    args = parser.parse_args()
    root = Path(args.root).resolve()
    if (root / 'scratch/update-inventory.json').is_file() and args.action not in ('index','search'):
        from bondbuddy_file_authoring.direct_worklist import Workspace, locked, status
        from bondbuddy_file_authoring.direct_batch import InvalidPlan as PreparedPlanError
        import subprocess
        try:
            with locked(root):
                work = Workspace(root)
                if work.read_guard or work.resume_enabled:
                    from bondbuddy_file_authoring.prepared_commands import execute
                    value = execute(work,args)
                elif args.action == 'status':
                    raise ValueError('RESUME_CARD_DISABLED')
                elif args.action == 'apply':
                    value = work.apply(args.plans or [args.plan], args.dry_run, args.post)
                elif args.action == 'decide':
                    value = work.decide(args.file,args.rest,args.reason)
                elif args.action == 'read':
                    value = work.read(args)
                else:
                    from bondbuddy_file_authoring.direct_guard import inspect_work
                    value = inspect_work(work)
                if not (work.read_guard or work.resume_enabled):
                    value['_status'] = status(root,work.items.values(),work.state)
            print(json.dumps(value,ensure_ascii=False,separators=(',',':')))
            if value.get('ok') is False:
                raise SystemExit(1)
        except PreparedPlanError as error:
            print(json.dumps(error.report,ensure_ascii=False))
            raise SystemExit(1)
        except (ValueError, KeyError, OSError, subprocess.SubprocessError) as error:
            print(json.dumps({'ok':False,'errors':[{'code':str(error)[:200]}]},ensure_ascii=False))
            raise SystemExit(1)
    elif args.action == 'index':
        index(root)
    elif args.action == 'search':
        if not 1 <= args.per_term <= 10:
            parser.error('--per-term must be 1–10')
        search(root, json.loads(args.terms or '[]'), args.per_term)
    elif args.action == 'apply':
        try:
            apply(root, args.plan)
        except InvalidPlan as exc:
            print(json.dumps(exc.report, ensure_ascii=False))
            raise SystemExit(1)
    else:
        parser.error('此操作需要宿主先准备直接更新清单。')


if __name__ == '__main__':
    main()
