"""Host-only chapter documents for a locked, same-issuer Direct DOCX update."""
from __future__ import annotations

import hashlib
import json
import re
from collections import defaultdict
from contextlib import contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory

from . import financial_occurrences as finance
from .check import REV, STORY, package
from .direct_batch import MAX_OPERATIONS, _workspace_path, material_records
from .source_outline import paragraph_roles, style_map
from .word_patch import paragraph_text, q, xml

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
            if not re.search(r'(?:\t|[.．·…]{2,}|\s{2,})\s*(?:\d+|[ivxlcdm]+)$', text, re.I):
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
    layouts.extend(r['financial_layout'] for r in material_records(root, sheets, literal_xlsx=True)
                   if 'financial_layout' in r)
    return finance.build_plan(data, layouts)


def preview(document, data, plan):
    """Use the existing Direct roll-forward in memory, never a task's proposed evidence."""
    if any(p['action'] == 'insert' for p in plan['positions']):
        raise ValueError('CHAPTER_STRUCTURAL_EDIT')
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
