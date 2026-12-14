"""Host-only chapter documents for a locked, same-issuer Direct DOCX update."""
from __future__ import annotations

import argparse
import hashlib
import json
import re
from collections import defaultdict
from contextlib import contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import BadZipFile

from openpyxl.utils import column_index_from_string

from . import financial_occurrences as finance
from .check import REV, STORY, package, resolve_revisions, stories
from .direct_batch import MAX_OPERATIONS, _edit_target, _workspace_path, material_records, write_tracked
from .source_outline import paragraph_roles, style_map
from .word_patch import paragraph_text, paragraphs, q, xml

VERSION = 'chapter-docs-v1'
DOCUMENT = 'word/document.xml'
MARKDOWN_LIMIT = 256 * 1024


def digest(path):
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def write_json(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, separators=(',', ':')), encoding='utf-8')
    return digest(path)


@contextmanager
def fresh_directory(target):
    if target.exists() or target.is_symlink():
        raise ValueError('CHAPTER_DESTINATION_EXISTS')
    with TemporaryDirectory(dir=target.parent) as temporary:
        stage = Path(temporary) / 'stage'
        stage.mkdir()
        yield stage
        stage.rename(target)


def locked_inputs(root, input_hash):
    data = json.loads((root / 'input.json').read_bytes())
    if (data['version'] != 'codex-file-input-v1' or not re.fullmatch('[a-f0-9]{64}', input_hash)
            or data['input_hash'] != input_hash or not data['revision_author'].strip()):
        raise ValueError('INPUT_REVISION_CONFLICT')
    if data['requirements']:
        raise ValueError('CHAPTER_UNSUPPORTED_REQUIREMENTS')
    materials = data['materials']
    sources = [m for m in materials if m.get('editing_baseline')]
    if (len(sources) != 1 or data['baseline_kind'] != 'uploaded_source'
            or data.get('previous_output') or data.get('source_review') or data.get('format_tools')):
        raise ValueError('CHAPTER_UNSUPPORTED_BASELINE')
    source = sources[0]
    info = source.get('source_information') or {}
    target = data['target']
    confirmation = info.get('update_confirmation') or {}
    if (source['role'] != 'historical' or source['path'] != data['baseline_path']
            or not source['path'].lower().endswith('.docx') or source['sha256'] != data['baseline_sha256']
            or any(not source.get(k) or info.get(k) != source[k] for k in ('material_id', 'material_version', 'sha256'))
            or info.get('relation') != 'same_issuer' or confirmation.get('same_offering') is not True
            or any(not target.get(k) or info.get(k) not in (None, target[k]) or confirmation.get('target_' + k) != target[k]
                   for k in ('issuer_name', 'market', 'offering'))):
        raise ValueError('CHAPTER_UNSUPPORTED_SCOPE')
    old = data['source_reporting_periods']
    wanted = finance.requested_periods(data)
    if (not old or old != info.get('reporting_periods') or not wanted
            or any(p.get('status') != 'user_asserted' or not p.get('end')
                   for p in old + target['details']['target_reporting_periods'])
            or wanted[0] <= max(p['end'] for p in old)):
        raise ValueError('CHAPTER_UNCONFIRMED_PERIOD')
    sheets = [m for m in materials if m is not source]
    if not sheets or any(m['role'] not in ('financial', 'interimFinancial', 'audit')
                         or not m['path'].lower().endswith('.xlsx') for m in sheets):
        raise ValueError('CHAPTER_UNSUPPORTED_MATERIAL')
    for m in materials:
        path = _workspace_path(root, m['path'])
        if not path.is_file() or path.stat().st_nlink != 1 or digest(path) != m['sha256']:
            raise ValueError('INPUT_REVISION_CONFLICT')
    return data, list({m['path']: m for m in sheets}.values())


def plain_text(node):
    ps = paragraphs(node)
    return (len(ps) == 1 and all(c.tag in {q('pPr'), q('r')} for c in ps[0])
            and all(c.tag in {q('rPr'), q('t')} for r in ps[0].findall(q('r')) for c in r)
            and (node is ps[0] or all(c.tag in {q('tcPr'), q('p')} for c in node)))


def split_document(document, styles):
    body = document.find(q('body'))
    roles = {p: role for _, p, _, role in paragraph_roles(document, styles) if role}
    chapters = []
    for index, node in enumerate(body):
        role = roles.get(node)
        if role and role.get('level') == 0:
            text = paragraph_text(node).strip()
            # A pasted TOC may have neither a field nor a TOC style.
            if (finance.compact(text) != '目录'
                    and not re.search(r'(?:\t|[.．·…]{2,}|\s{2,})\s*(?:\d+|[ivxlcdm]+)$', text, re.I)):
                chapters.append({'task_id': f'c{len(chapters)+1:03}', 'title': text, 'blocks': []})
        if not chapters:
            continue  # Front matter stays in the baseline, outside every edit scope.
        blocks = chapters[-1]['blocks']
        if node.tag == q('p'):
            blocks.append({'id': f'docx/p/{index}', 'text': paragraph_text(node),
                           'protected': bool(role) or not plain_text(node)})
        elif node.tag == q('tbl'):
            for row, tr in zip(finance.table_layout(node), node.findall(q('tr')), strict=True):
                for cell, tc in zip(row, tr.findall(q('tc')), strict=True):
                    blocks.append({'id': f"docx/t/{index}/{cell['row']}/{cell['cell']}", 'text': cell['text'],
                                   'protected': cell['vmerge'] == 'continue' or not plain_text(tc)})
        else:
            blocks.append({'id': f'object/{index}', 'text': '', 'protected': True})
    if not chapters:
        raise ValueError('CHAPTER_OUTLINE_MISSING')
    return chapters


def financial_plan(root, data, sheets, parts, document, plan_sha256):
    if plan_sha256 is not None:
        path = root / 'financial-plan.json'
        if digest(path) != plan_sha256:
            raise ValueError('INPUT_REVISION_CONFLICT')
        plan = json.loads(path.read_bytes())
        if (plan['version'] != finance.VERSION or plan['input_hash'] != data['input_hash']
                or plan['baseline_sha256'] != data['baseline_sha256']):
            raise ValueError('INPUT_REVISION_CONFLICT')
        return plan
    auxiliary = [{'part': name, 'text': ' '.join(xml(raw).itertext())} for name, raw in parts.items()
                 if name != DOCUMENT and STORY.fullmatch(name)]
    headers = ' '.join(a['text'] for a in auxiliary if a['part'].startswith('word/header'))
    layouts = [{'file': data['baseline_path'], 'financial': False, 'auxiliary': auxiliary,
                'blocks': finance.layout_document(document.find(q('body')), headers)}]
    for record in material_records(root, sheets, literal_xlsx=True):
        layout = record.get('financial_layout')
        if layout is None:
            continue
        labels = {re.sub(r'^(?:编制单位|公司名称|单位名称)[:：]?', '', finance.compact(s))
                  for s in layout['header_cells']}
        if finance.compact(data['target']['issuer_name']) not in labels:
            raise ValueError('CHAPTER_XLSX_ISSUER_UNCONFIRMED')
        if len(set(finance.declared_units(layout['headers']))) != 1:
            raise ValueError('CHAPTER_XLSX_UNIT_UNCONFIRMED')
        layouts.append(layout)
    return finance.build_plan(data, layouts)


def check_column(source, position):
    match = re.fullmatch(r'xlsx/[^/]+/([A-Z]+)[1-9]\d*', source['location'])
    if not match:
        raise ValueError('CHAPTER_UNSUPPORTED_FACT')
    col = column_index_from_string(match[1]) - 1
    dates = [d for cell in source['header_evidence'] if cell['col'] == col
             for d in finance.periods(cell['text'])]
    if len(dates) != 1 or dates[0]['end'] != position['period']:
        raise ValueError('CHAPTER_XLSX_PERIOD_UNCONFIRMED')
    start = dates[0]['start'] or (position['period'][:4] + '-01-01' if '年度' in dates[0]['raw'] else None)
    if start != position['start']:
        raise ValueError('CHAPTER_XLSX_PERIOD_UNCONFIRMED')


def preview(document, data, plan):
    """Use the existing Direct roll-forward in memory, never a task's proposed evidence."""
    if any(p['action'] == 'insert' for p in plan['positions']):
        raise ValueError('CHAPTER_STRUCTURAL_EDIT')
    old = {p['end'] for p in data['source_reporting_periods']}
    for table in plan['tables']:
        if (not old.issuperset(table['baseline_periods']) or max(table['baseline_periods']) != max(old)
                or len(table['periods']) != len(table['baseline_periods'])):
            raise ValueError('CHAPTER_TABLE_PERIOD_UNCONFIRMED')
    report = finance.repair_document(document, plan, data['revision_author'])
    if any(n.tag in REV and n.getparent().tag != q('p') for n in document.iter()):
        raise ValueError('CHAPTER_STRUCTURAL_EDIT')
    if finance.summary(report)['status'] != 'passed':
        raise ValueError('CHAPTER_FINANCIAL_UNRESOLVED')
    evidence = defaultdict(list)
    hashes = {m['path']: m['sha256'] for m in data['materials']}
    periods = data['target']['details']['target_reporting_periods']
    for position in report['positions']:
        if position['action'] == 'retain':
            continue
        source = position.get('source') or {}
        target = position['target']
        if (position['action'] != 'update' or not source.get('location', '').startswith('xlsx/')
                or not source.get('source_sha256') or hashes.get(source['source']) != source['source_sha256']
                or position['unit'] not in ('元', '万元', '亿元')
                or not any(p['end'] == position['period'] and p.get('scope') in (None, position['scope'])
                           for p in periods)):
            raise ValueError('CHAPTER_UNSUPPORTED_FACT')
        check_column(source, position)
        index = target['block']
        if position['kind'] == 'cell':
            if plan['tables'][position['table']]['baseline_block'] != index:
                raise ValueError('CHAPTER_AMBIGUOUS_TARGET')
            location = f"docx/t/{index}/{target['row']}/{target['cell']}"
        else:
            if position['block'] != index:
                raise ValueError('CHAPTER_AMBIGUOUS_TARGET')
            location = f'docx/p/{index}'
        evidence[location].append({k: position[k] for k in ('account', 'scope', 'period', 'start', 'unit', 'expected')}
                                  | {k: source[k] for k in ('source', 'source_sha256', 'location')})
    return evidence


def bind_changes(chapters, document, evidence, plan):
    body = document.find(q('body'))
    tables = {s['baseline_block']: s for s in plan['tables']}
    editable = {}
    for chapter in chapters:
        for block in chapter['blocks']:
            if not block.pop('protected'):
                editable[block['id']] = block
    revisions = {n.getparent() for n in document.iter() if n.tag in REV}
    if not revisions:
        raise ValueError('CHAPTER_NO_VERIFIABLE_UPDATE')
    if len(revisions) > MAX_OPERATIONS:
        raise ValueError('CHAPTER_TOO_MANY_EDITS')
    for index, node in enumerate(body):
        if node.tag == q('p'):
            targets = [(f'docx/p/{index}', node)]
        elif node.tag == q('tbl'):
            targets = [(f'docx/t/{index}/{ri}/{ci}', cell.find(q('p')))
                       for ri, row in enumerate(node.findall(q('tr'))) for ci, cell in enumerate(row.findall(q('tc')))]
        else:
            continue
        for location, paragraph in targets:
            if paragraph not in revisions or location not in editable:
                continue
            revisions.remove(paragraph)
            new = paragraph_text(paragraph)
            facts = evidence.get(location)
            if not facts:
                # Only a period heading of a mapped table can change without an amount.
                spec = tables.get(index)
                dates = finance.periods(new)
                if not spec or len(dates) != 1 or dates[0]['end'] not in spec['periods']:
                    raise ValueError('CHAPTER_UNSUPPORTED_EDIT')
            editable[location].update(replacement=new, facts=facts or [])
    if revisions:
        raise ValueError('CHAPTER_PROTECTED_TARGET')


def block_line(block, text):
    mode = 'edit' if 'replacement' in block else 'locked'
    return f"<!-- b:{block['id']} {mode} --> " + json.dumps(text, ensure_ascii=False)


def markdown(card, card_hash, *, updated):
    lines = [f"<!-- {VERSION} {card_hash} -->"]
    for block in card['blocks']:
        text = block.get('replacement', block['text']) if updated else block['text']
        lines.append(block_line(block, text))
    if len(('\r\n'.join(lines) + '\r\n').encode('utf-8')) > MARKDOWN_LIMIT:
        raise ValueError(f"CHAPTER_MARKDOWN_TOO_LARGE:{card['task_id']}")
    return '\n'.join(lines) + '\n'


def prepare(root: Path, run_id: str, input_hash: str, plan_sha256: str | None = None):
    if not run_id.strip():
        raise ValueError('INPUT_REVISION_CONFLICT')
    data, sheets = locked_inputs(root, input_hash)
    parts = package(_workspace_path(root, data['baseline_path']))
    document = xml(parts[DOCUMENT])
    if any(n.tag in REV for name, raw in parts.items() if STORY.fullmatch(name)
           for n in (document if name == DOCUMENT else xml(raw)).iter()):
        raise ValueError('CHAPTER_BASELINE_REVISIONS')
    chapters = split_document(document, style_map(parts))
    plan = financial_plan(root, data, sheets, parts, document, plan_sha256)
    evidence = preview(document, data, plan)
    bind_changes(chapters, document, evidence, plan)
    binding = {'version': VERSION, 'run_id': run_id, 'input_hash': input_hash}
    manifest = {**binding, 'input_sha256': digest(root / 'input.json'), 'tasks': [],
                'evidence': 'direct_cached' if plan_sha256 else 'literal_xlsx'}
    with fresh_directory(root / 'chapters') as area:
        manifest['plan_sha256'] = write_json(area / 'financial-plan.json', plan)
        for chapter in chapters:
            task = area / chapter['task_id']
            task.mkdir()
            card = {**binding, **chapter}
            card_hash = write_json(task / 'input.json', card)
            markdown(card, card_hash, updated=True)
            original = markdown(card, card_hash, updated=False)
            (task / 'chapter.md').write_text(original, encoding='utf-8', newline='\n')
            manifest['tasks'].append({'task_id': chapter['task_id'], 'title': chapter['title'], 'sha256': card_hash})
        write_json(area / 'manifest.json', manifest)
    return manifest


def read_manifest(root, run_id, input_hash):
    manifest = json.loads((root / 'chapters' / 'manifest.json').read_bytes())
    tasks = manifest['tasks']
    if (manifest['version'] != VERSION or manifest['run_id'] != run_id or manifest['input_hash'] != input_hash
            or digest(root / 'input.json') != manifest['input_sha256'] or not tasks
            or any(t['task_id'] != f'c{i:03}' for i, t in enumerate(tasks, 1))):
        raise ValueError('INPUT_REVISION_CONFLICT')
    return manifest


def result_bytes(root, task_id, name):
    path = root / 'results' / task_id / 'output' / name
    if (path.resolve() != root.resolve() / 'results' / task_id / 'output' / name or not path.is_file()
            or path.stat().st_nlink != 1 or not 0 < path.stat().st_size <= MARKDOWN_LIMIT):
        raise ValueError(f'CHAPTER_INVALID_FILE:{task_id}:{name}')
    return path.read_bytes().decode('utf-8')


def unique_fields(pairs):
    fields = dict(pairs)
    if len(fields) != len(pairs):
        raise ValueError('CHAPTER_DUPLICATE_FIELD')
    return fields


def check_report(raw, task_id, changed):
    report = json.loads(raw, object_pairs_hook=unique_fields)
    required = {'task_id', 'result', 'summary', 'pending'}
    if not isinstance(report, dict) or not required <= report.keys() <= required | {'no_change_reason'}:
        raise ValueError(f'CHAPTER_INVALID_REPORT:{task_id}')
    if report['task_id'] != task_id or report['result'] != ('changed' if changed else 'no_change'):
        raise ValueError(f'CHAPTER_REPORT_MISMATCH:{task_id}')

    def line(text):
        return (isinstance(text, str) and 0 < len(text) <= 1000 and text.strip()
                and text.isprintable())

    reason = report.get('no_change_reason')
    if (not line(report['summary']) or not isinstance(report['pending'], list)
            or not all(line(item) for item in report['pending'])
            or (reason not in (None, '') if changed else not line(reason))):
        raise ValueError(f'CHAPTER_INVALID_REPORT:{task_id}')
    return report


def check_task(root, manifest, task):
    task_id = task['task_id']
    path = root / 'chapters' / task_id / 'input.json'
    if digest(path) != task['sha256']:
        raise ValueError('INPUT_REVISION_CONFLICT')
    card = json.loads(path.read_bytes())
    if card['task_id'] != task_id or any(card[k] != manifest[k] for k in ('version', 'run_id', 'input_hash')):
        raise ValueError('INPUT_REVISION_CONFLICT')
    # The only legal edits are literals precomputed by the host. Do not parse
    # replacement locations, citations or a new operation list from task output.
    actual = result_bytes(root, task_id, 'chapter.md').replace('\r\n', '\n').removesuffix('\n').split('\n')
    expected = markdown(card, task['sha256'], updated=True).removesuffix('\n').split('\n')
    if actual[0] != expected[0]:
        raise ValueError(f'CHAPTER_IDENTITY_MISMATCH:{task_id}')
    if len(actual) != len(expected):
        raise ValueError(f'CHAPTER_BLOCK_COUNT:{task_id}')
    operations = []
    for i, block in enumerate(card['blocks'], 1):
        location = block['id']
        if actual[i] != expected[i]:
            if actual[i].partition(' --> ')[0] != expected[i].partition(' --> ')[0]:
                raise ValueError(f'CHAPTER_BLOCK_ORDER:{task_id}:{location}')
            code = 'FACT_MISMATCH' if 'replacement' in block else 'LOCKED_BLOCK'
            raise ValueError(f'CHAPTER_{code}:{task_id}:{location}')
        if 'replacement' in block:
            operations.append({'location': location, 'old': block['text'], 'new': block['replacement']})
    report = check_report(result_bytes(root, task_id, 'report.json'), task_id, bool(operations))
    return {'report': report, 'operations': operations}


def validate(root: Path, run_id: str, input_hash: str, task_id: str):
    manifest = read_manifest(root, run_id, input_hash)
    task = next((t for t in manifest['tasks'] if t['task_id'] == task_id), None)
    if not task:
        raise ValueError('CHAPTER_UNKNOWN_TASK')
    return check_task(root, manifest, task)


def merge(root: Path, run_id: str, input_hash: str):
    manifest = read_manifest(root, run_id, input_hash)
    results = root / 'results'
    if not results.is_dir() or {d.name for d in results.iterdir()} != {t['task_id'] for t in manifest['tasks']}:
        raise ValueError('CHAPTER_INCOMPLETE_SET')
    reports, operations = [], []
    for task in manifest['tasks']:
        result = check_task(root, manifest, task)
        reports.append(result['report'])
        operations.extend(result['operations'])
    if not operations or len({op['location'] for op in operations}) != len(operations):
        raise ValueError('CHAPTER_INVALID_MERGE')
    return {'manifest': manifest, 'reports': reports, 'operations': operations}


def delivery(merged):
    lines = ['# 分章滚动更新候选', '', '## 待人工确认', '',
             '仅核对清单内的期间和金额。未核实全文事实、法规适用性或排版，待人工复核。']
    if merged['manifest']['evidence'] == 'direct_cached':
        lines.append('沿用 Direct 清单，未独立核验表头主体、单位歧义、公式缓存与工作表可见性。')
    lines.append('')
    for report in merged['reports']:
        lines.extend(f"    {report['task_id']} 待人工确认：{item}" for item in report['pending'])
    lines.extend(['', '## 章节自查（未经独立核实）', ''])
    for report in merged['reports']:
        lines.append(f"    {report['task_id']} [{report['result']}] {report['summary']}")
        if report.get('no_change_reason'):
            lines.append('    未改原因：' + report['no_change_reason'])
    raw = ('\n'.join(lines) + '\n').encode('utf-8')
    if len(raw) > MARKDOWN_LIMIT:
        raise ValueError('CHAPTER_DELIVERY_TOO_LARGE')
    return raw


def export(root: Path, run_id: str, input_hash: str):
    merged = merge(root, run_id, input_hash)
    manifest = merged['manifest']
    plan_path = root / 'chapters' / 'financial-plan.json'
    if digest(plan_path) != manifest['plan_sha256']:
        raise ValueError('INPUT_REVISION_CONFLICT')
    plan = json.loads(plan_path.read_bytes())
    data = json.loads((root / 'input.json').read_bytes())
    source = _workspace_path(root, data['baseline_path'])
    if digest(source) != data['baseline_sha256']:
        raise ValueError('INPUT_REVISION_CONFLICT')
    author = data['revision_author']
    operations = merged['operations']
    with fresh_directory(root / 'output') as stage:
        tracked = stage / 'tracked.docx'
        write_tracked(source, tracked, author, operations, 'chapter-docs')
        parts = package(tracked)
        if stories(parts, False, author) != stories(package(source), True):
            raise ValueError('WORD_REJECT_MISMATCH')
        body = resolve_revisions(xml(parts[DOCUMENT]), True).find(q('body'))
        used = set()
        for op in operations:
            target = _edit_target(body, op['location'], used)
            if '\n'.join(paragraph_text(p) for p in paragraphs(target)) != op['new']:
                raise ValueError('WORD_ACCEPT_MISMATCH')
        audit = finance.audit(plan, finance.layout_document(body))
        if finance.summary(audit)['status'] != 'passed':
            raise ValueError('CHAPTER_FINANCIAL_MISMATCH')
        (stage / 'delivery.md').write_bytes(delivery(merged))
    return {'chapters': len(merged['reports']), 'operations': len(operations),
            'compared_positions': audit['covered'], 'evidence': manifest['evidence'],
            'pending': sum(len(r['pending']) for r in merged['reports']),
            'content_review': 'not_performed', 'render': 'not_run'}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=('prepare', 'validate', 'merge', 'export'))
    parser.add_argument('--root', required=True, type=Path)
    parser.add_argument('--run-id', required=True)
    parser.add_argument('--input-hash', required=True)
    parser.add_argument('--task-id')
    parser.add_argument('--plan-sha256')
    args = parser.parse_args()
    if (args.action == 'validate') != bool(args.task_id) or (args.plan_sha256 and args.action != 'prepare'):
        parser.error('--task-id is required only for validate; --plan-sha256 is only for prepare')
    binding = args.root.resolve(), args.run_id, args.input_hash
    try:
        if args.action == 'prepare':
            result = prepare(*binding, args.plan_sha256)
        elif args.action == 'validate':
            checked = validate(*binding, args.task_id)
            result = {'task_id': args.task_id, 'result': checked['report']['result'],
                      'operations': len(checked['operations']), 'pending': len(checked['report']['pending'])}
        elif args.action == 'merge':
            merged = merge(*binding)
            result = {'chapters': len(merged['reports']), 'operations': len(merged['operations'])}
        else:
            result = export(*binding)
    except (ValueError, OSError, BadZipFile, KeyError, TypeError, ArithmeticError) as exc:
        error = str(exc) if re.fullmatch(r'(?:INPUT_|WORD_|CHAPTER_)[A-Z_]+(?::[a-z0-9./]+)*', str(exc)) else 'CHAPTER_INVALID_INPUT'
        print(json.dumps({'version': VERSION, 'ok': False, 'error': error}))
        raise SystemExit(1) from exc
    print(json.dumps({'version': VERSION, 'ok': True, **result}))


if __name__ == '__main__':
    main()
