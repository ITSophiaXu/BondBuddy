"""Host-produced, reversible Word edits and independent source-relative delivery checks."""
from __future__ import annotations

import argparse
import copy
import json
import re
import tempfile
from pathlib import Path

from lxml import etree as ET

from .check import REV, STORY, package, resolve_revisions
from .direct_protection_plan import bind, fail
from .fixed_edit import ReplayPatcher, write_package
from .format_diff import canonical
from .word_patch import Patcher, paragraph_run_reference, paragraph_text, q, run_with_text, serialized, text_diff, xml


DOCUMENT = 'word/document.xml'


def _props(node, tag):
    child = node.find(q(tag))
    if child is None:
        child = ET.Element(q(tag))
        node.insert(0, child)
    return child


def _marker(patcher, tag):
    run = ET.Element(q('r'))
    marker = patcher.revision_node(run, tag)
    marker.remove(run)
    return marker


def _mark_block(node, patcher, tag):
    if node.tag == q('tbl'):
        for row in node.findall(q('tr')):
            _mark_block(row, patcher, tag)
    elif node.tag == q('tr'):
        _props(node, 'trPr').append(_marker(patcher, tag))
    else:
        ppr = _props(node, 'pPr')
        props = ppr.find(q('rPr'))
        if props is None:
            props = ET.SubElement(ppr, q('rPr'))
        props.append(_marker(patcher, tag))
        for run in list(node.iter(q('r'))):
            parent, index = run.getparent(), run.getparent().index(run)
            if tag == 'del':
                for t in run.iter(q('t')):
                    t.tag = q('delText')
            parent.insert(index, patcher.revision_node(run, tag))


def _typed_paragraph(donor, value):
    if donor.find(q('pPr') + '/' + q('sectPr')) is not None:
        fail('SECTION_ANCHOR')
    p = ET.Element(q('p'))
    props = donor.find(q('pPr'))
    if props is not None:
        p.append(copy.deepcopy(props))
    p.append(run_with_text(paragraph_run_reference(donor), value))
    return p


def _typed_cell(donor, value):
    cell = ET.Element(q('tc'))
    props = donor.find(q('tcPr'))
    if props is not None:
        cell.append(copy.deepcopy(props))
    cell.append(_typed_paragraph(donor.find(q('p')), value))
    return cell


def _row(anchor, values):
    row = ET.Element(q('tr'))
    props = anchor.find(q('trPr'))
    if props is not None:
        row.append(copy.deepcopy(props))
    for cell, value in zip(anchor.findall(q('tc')), values):
        row.append(_typed_cell(cell, value))
    return row


def _adjacent(node, added, tails, position='after'):
    if position not in {'before', 'after'}:
        fail('POSITION')
    if position == 'before':
        node.addprevious(added)
    else:
        tails.get(node, node).addnext(added)
        tails[node] = added


def _fit(weights, total):
    if not weights or min(weights) <= 0 or total < len(weights):
        fail('COLUMN_WIDTH')
    denominator = sum(weights)
    widths = [v * total // denominator for v in weights]
    for i in sorted(range(len(weights)), key=lambda i: (-(weights[i] * total % denominator), i))[:total - sum(widths)]:
        widths[i] += 1
    if min(widths) <= 0:
        fail('COLUMN_WIDTH')
    return widths


def _snapshot(node, previous, patcher, kind):
    marker = _marker(patcher, kind)
    if kind == 'tblGridChange':
        marker.attrib.pop(q('author'), None)
        marker.attrib.pop(q('date'), None)
    marker.append(previous)
    node.append(marker)


def _columns(table, actions, patcher):
    grid = table.find(q('tblGrid'))
    cols = grid.findall(q('gridCol'))
    try:
        widths = [int(col.get(q('w'))) for col in cols]
    except (TypeError, ValueError):
        fail('COLUMN_WIDTH')
    rows = table.findall(q('tr'))
    cells = [r.findall(q('tc')) for r in rows]
    # Bind inserted values to original column objects. An edit list can contain
    # several periods at the same anchor, or simultaneously retire an old one.
    before, after, removed = {}, {}, set()
    for action in actions:
        i = cells[0].index(action.node)
        if action.kind == 'delete_column':
            removed.add(i)
        else:
            pos = action.op.get('position', 'after')
            if pos not in {'before', 'after'}:
                fail('POSITION')
            (after if pos == 'after' else before).setdefault(i, []).append(action.op['cells'])
    layout = []
    for i in range(len(cols)):
        layout.extend((i, values) for values in before.get(i, []))
        if i not in removed:
            layout.append((i, None))
        layout.extend((i, values) for values in after.get(i, []))
    fitted = _fit([widths[i] for i, _ in layout], sum(widths))
    original_grid = copy.deepcopy(grid)
    for col in cols:
        grid.remove(col)
    for (i, _), width in zip(layout, fitted):
        col = copy.deepcopy(cols[i])
        col.set(q('w'), str(width))
        grid.append(col)
    if patcher.revision:
        _snapshot(grid, original_grid, patcher, 'tblGridChange')
    for r, row in enumerate(rows):
        tails = {}
        # Build every added cell from the untouched donor. A donor already
        # resized for the new grid may itself carry a tcPrChange with an ID.
        additions = [_typed_cell(cells[r][i], values[r]) if values is not None else None
                     for i, values in layout]
        for (i, values), width, addition in zip(layout, fitted, additions):
            cell = cells[r][i]
            if values is not None:
                original = cell
                cell = addition
                _adjacent(original, cell, tails, 'before' if any(values is v for v in before.get(i, [])) else 'after')
            props = _props(cell, 'tcPr')
            prior = copy.deepcopy(props)
            w = props.find(q('tcW'))
            if w is None:
                w = ET.Element(q('tcW'))
                props.insert(0, w)
            w.set(q('type'), 'dxa')
            w.set(q('w'), str(width))
            if patcher.revision:
                if values is not None:
                    props.append(_marker(patcher, 'cellIns'))
                elif canonical(props) != canonical(prior):
                    _snapshot(props, prior, patcher, 'tcPrChange')
        for i in removed:
            cell = cells[r][i]
            if patcher.revision:
                _props(cell, 'tcPr').append(_marker(patcher, 'cellDel'))
            else:
                row.remove(cell)


def _edit_document(root, ops, author, tracked, revision_start=1, ranked_fields=None):
    body = root.find(q('body'))
    if body is None:
        fail('BODY')
    changes, actions = bind(body, ops, ranked_fields)
    patcher = ReplayPatcher(root, author, None) if tracked else Patcher(root, False, author)
    patcher.next_id = max(patcher.next_id, revision_start)
    for p, spans in changes.items():
        original = paragraph_text(p)
        for start, end, new in spans:
            cursor, segments = start, []
            old = original[start:end]
            # SequenceMatcher's exact character diff is quadratic on repeated
            # prose. Bound it to the changed middle of an ordinary field or
            # paragraph and use a single reversible span for large rewrites.
            a, b = 0, min(len(old), len(new))
            while a < b and old[a] == new[a]:
                a += 1
            suffix = 0
            while suffix < b-a and old[-suffix-1] == new[-suffix-1]:
                suffix += 1
            old = old[a:len(old)-suffix]
            new = new[a:len(new)-suffix]
            cursor += a
            diffs = (text_diff(old, new) if len(old) * len(new) <= 1_000_000 else
                     [{'type': 'replace', 'old': old, 'new': new}])
            for diff in diffs:
                stop = cursor + len(diff['old'])
                if diff['type'] != 'equal':
                    segments.append((cursor, stop, diff['new']))
                cursor = stop
            for a, b, text in reversed(segments):
                patcher.replace(p, a, b, text)
    column_actions, row_actions = {}, set()
    tails = {}
    for action in actions:
        node, op, kind = action.node, action.op, action.kind
        if kind in {'insert_column', 'delete_column'}:
            column_actions.setdefault(node.getparent().getparent(), []).append(action)
            continue
        if kind == 'insert_after':
            added, anchor = _typed_paragraph(node, op['new']), node
        elif kind == 'insert_row':
            anchor = node.getparent()
            row_actions.add(anchor.getparent())
            added = _row(anchor, op['cells'])
        else:
            if node.tag == q('tr'):
                row_actions.add(node.getparent())
            if kind == 'move':
                added, anchor = copy.deepcopy(node), action.anchor
                # Word paragraph identities must be unique while the old and
                # relocated copies coexist in the tracked document.
                for p in added.iter(q('p')):
                    for attr in list(p.attrib):
                        if ET.QName(attr).localname in {'paraId', 'textId'}:
                            del p.attrib[attr]
            if tracked:
                _mark_block(node, patcher, 'del')
            else:
                node.getparent().remove(node)
            if kind == 'delete':
                continue
        if tracked:
            _mark_block(added, patcher, 'ins')
        _adjacent(anchor, added, tails, op.get('position', 'after'))
    if row_actions.intersection(column_actions):
        fail('ROW_COLUMN_INTERSECTION_UNSPECIFIED')
    for table, grouped in column_actions.items():
        _columns(table, grouped, patcher)
    return root


def _resolved(raw, accept, author=False):
    root = xml(raw)
    if any(n.tag in REV for n in root.iter()):
        resolve_revisions(root, accept, only_new=author)
    return root


def _meaning(root):
    # Marking an originally unformatted paragraph/row creates property
    # containers. Empty containers after resolution have no formatting effect.
    for tag in ('rPr', 'pPr', 'trPr', 'tcPr'):
        for node in list(root.iter(q(tag))):
            if not len(node) and not node.attrib and not (node.text or '').strip():
                node.getparent().remove(node)
    return canonical(root)


def _verified(original, revised, clean, author, ops, ranked_fields=None):
    if set(original) != set(revised) or set(original) != set(clean):
        fail('PACKAGE_PARTS')
    for part, raw in original.items():
        if not STORY.fullmatch(part):
            if raw != revised[part] or raw != clean[part]:
                fail('RESOURCE_CHANGE')
            continue
        if part != DOCUMENT and raw != revised[part]:
            # No approved location addresses headers, footers or note stories.
            # Even hidden or visually neutral markup there must stay original.
            fail('UNAUTHORIZED_STORY')
        baseline = xml(raw)
        if any(n.tag in REV and n.get(q('author')) == author for n in baseline.iter()):
            fail('AUTHOR_COLLISION')
        delivered = xml(clean[part])
        if any(n.tag in REV for n in delivered.iter()):
            fail('CLEAN_HAS_REVISIONS')
        if part != DOCUMENT and raw == revised[part] == clean[part]:
            continue
        # Reject and compare all content, style, structure and embedded
        # references. Then independently replay only the approved operations
        # onto the original without manufacturing or resolving revision marks.
        if _meaning(_resolved(revised[part], False, author)) != _meaning(copy.deepcopy(baseline)):
            fail('REJECT_MISMATCH')
        if part == DOCUMENT:
            _edit_document(baseline, ops, author, False, ranked_fields=ranked_fields)
        if any(n.tag in REV for n in baseline.iter()):
            resolve_revisions(baseline, True)
        if _meaning(_resolved(revised[part], True)) != _meaning(copy.deepcopy(delivered)):
            fail('ACCEPT_MISMATCH')
        if _meaning(baseline) != _meaning(delivered):
            fail('UNAPPROVED_DIFF')
    return {'version': 'direct-protection-v1', 'status': 'passed', 'operations': len(ops)}


def _author(author):
    if not isinstance(author, str) or not author.strip() or len(author) > 256:
        fail('AUTHOR')


def verify_protected_edits(baseline, tracked, clean, author, operations):
    from .direct_other_receivable_schedules import writer_authority
    _author(author)
    return _verified(package(Path(baseline)), package(Path(tracked)), package(Path(clean)), author, operations,
                     writer_authority(baseline,operations))


def bind_protected_edits(baseline, author, operations):
    """Dry-apply on a fresh XML tree; return a bounded, actionable diagnostic."""
    _author(author)
    from .direct_other_receivable_schedules import writer_authority
    ranked_fields=writer_authority(baseline,operations) if isinstance(operations,list) else {}
    original=package(Path(baseline))[DOCUMENT]
    def problem(ops):
        try:
            _edit_document(xml(original),ops,author,False,ranked_fields=ranked_fields)
        except ValueError as exc:
            return str(exc) if re.fullmatch(r'WORD_[A-Z_]+',str(exc)) else 'WORD_PROTECTION_UNSUPPORTED'
        return None
    code=problem(operations)
    count=len(operations) if isinstance(operations,list) else 0
    result={'version':'direct-protection-v1','status':'passed','operations':count}
    if not code:return result
    first,last=0,count
    while first+1<last and code!='WORD_PROTECTION_OPERATION_COUNT':
        mid=(first+last)//2
        if problem(operations[:mid]):last=mid
        else:first=mid
    op=operations[last-1] if count and code!='WORD_PROTECTION_OPERATION_COUNT' else {}
    ident=op.get('obligation_id') if isinstance(op,dict) else None
    selected_code=problem(operations[:last]) or code if isinstance(operations,list) else code
    errors=[{'obligation_id':ident,'code':selected_code}]
    if selected_code=='WORD_PROTECTION_CONTENT_LOSS' and isinstance(op,dict) and op.get('kind')=='replace' and op.get('old')==op.get('new'):
        # A same-text replacement can never become valid through a sibling
        # edit. Check the rest against one unmodified tree for the single repair.
        body=xml(original).find(q('body'))
        seen={ident}
        for other in operations[last:]:
            if not isinstance(other,dict) or other.get('kind')!='replace' or other.get('new')!=other.get('old'):
                continue
            sibling=other.get('obligation_id')
            if not isinstance(sibling,str) or not sibling.strip() or sibling in seen:
                continue
            try:
                bind(body,[other])
            except ValueError as exc:
                if re.fullmatch(r'WORD_[A-Z_]+',str(exc)):
                    errors.append({'obligation_id':sibling,'code':str(exc)})
                    seen.add(sibling)
    result.update(status='failed',errors=errors)
    return result


def apply_protected_edits(baseline, tracked, clean, author, operations):
    from .direct_other_receivable_schedules import writer_authority
    _author(author)
    baseline, tracked, clean = map(Path, (baseline, tracked, clean))
    if len({p.resolve() for p in (baseline, tracked, clean)}) != 3:
        fail('OUTPUT_PATH')
    original = package(baseline)
    revised = original.copy()
    revision_start = 1 + max((int(n.get(q('id'))) for part, raw in original.items()
                              if STORY.fullmatch(part) and part != DOCUMENT for n in xml(raw).iter()
                              if n.tag in REV and (n.get(q('id')) or '').isdigit()), default=0)
    ranked_fields=writer_authority(baseline,operations)
    revised[DOCUMENT] = serialized(_edit_document(xml(original[DOCUMENT]), operations, author, True, revision_start, ranked_fields))
    accepted = revised.copy()
    for part, raw in revised.items():
        if STORY.fullmatch(part):
            root = xml(raw)
            if any(n.tag in REV for n in root.iter()):
                accepted[part] = serialized(resolve_revisions(root, True))
    result = _verified(original, revised, accepted, author, operations,ranked_fields)
    for p in (tracked, clean):
        p.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=tracked.parent) as a, tempfile.TemporaryDirectory(dir=clean.parent) as b:
        temp_tracked, temp_clean = Path(a) / 'tracked.docx', Path(b) / 'clean.docx'
        write_package(temp_tracked, revised)
        write_package(temp_clean, accepted)
        temp_tracked.replace(tracked)
        temp_clean.replace(clean)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=('bind','apply', 'verify'))
    for flag in ('baseline', 'plan'):
        parser.add_argument('--' + flag, type=Path, required=True)
    for flag in ('tracked','clean'):
        parser.add_argument('--' + flag,type=Path)
    parser.add_argument('--author', required=True)
    args = parser.parse_args()
    plan = json.loads(args.plan.read_text(encoding='utf-8-sig'))
    operations = plan['operations'] if isinstance(plan, dict) else plan
    if args.action=='bind':
        result=bind_protected_edits(args.baseline,args.author,operations)
        print(json.dumps(result))
        return 0 if result['status']=='passed' else 1
    if args.tracked is None or args.clean is None:
        parser.error('apply and verify require --tracked and --clean')
    function = apply_protected_edits if args.action == 'apply' else verify_protected_edits
    print(json.dumps(function(args.baseline, args.tracked, args.clean, args.author, operations)))


if __name__ == '__main__':
    raise SystemExit(main())
