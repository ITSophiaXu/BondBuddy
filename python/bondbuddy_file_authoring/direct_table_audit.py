"""Read-only table lineage for direct DOCX updates.

Every original table remains in a valid tracked package: rejecting this run's
revisions must reproduce the source.  Inspecting each physical table before
and after accepting those revisions therefore identifies an entire-table
deletion without relying on page count or fuzzy text matching.
"""
from __future__ import annotations

import argparse
import copy
import json
import re
from pathlib import Path

from bondbuddy_word_delivery.writer import Q
from .check import package, parse_xml, resolve_revisions, stories

SECTION = re.compile(r'^第[一二三四五六七八九十百]+节\s')


def visible_text(node):
    return ''.join(part.text or '' for part in node.iter(Q('t'))).strip()


def rows(table):
    return table.findall(Q('tr'))


def table_summary(table, index, section):
    table_rows = rows(table)
    head = [visible_text(cell) for row in table_rows[:2]
            for cell in row.findall(Q('tc'))]
    return {
        'source_table_id': f'docx/t/{index}',
        'source_table_index': index,
        'section': section,
        'rows': len(table_rows),
        'header': head[:20],
        'sample': [visible_text(row)[:200] for row in table_rows[1:3]],
    }


def source_sections(root):
    """The table order and section lookup use only top-level body blocks."""
    result = []
    section = '前置'
    for block in root.find(Q('body')):
        if block.tag == Q('p'):
            value = visible_text(block)
            props = block.find(Q('pPr'))
            style = props.find(Q('pStyle')) if props is not None else None
            style_name = style.get(Q('val'), '') if style is not None else ''
            if SECTION.match(value) and not style_name.startswith('toc') and len(value) < 90:
                section = value
        elif block.tag == Q('tbl'):
            result.append(section)
    return result


def audit(baseline_path: Path, tracked_path: Path, author: str):
    baseline = package(baseline_path)
    tracked = package(tracked_path)
    # This invariant is already checked by the delivery path. Keep it here so
    # a standalone audit cannot silently align unrelated documents.
    if stories(tracked, False, author) != stories(baseline, True):
        raise ValueError('WORD_REJECT_MISMATCH')
    source = resolve_revisions(parse_xml(baseline['word/document.xml']), True)
    original_tables = source.find(Q('body')).findall(Q('tbl'))
    sections = source_sections(source)
    physical = parse_xml(tracked['word/document.xml']).find(Q('body')).findall(Q('tbl'))
    deleted = []
    source_index = 0
    added = 0
    retained = 0
    for table in physical:
        rejected = resolve_revisions(copy.deepcopy(table), False, author)
        accepted = resolve_revisions(copy.deepcopy(table), True, author)
        if not rows(rejected):
            if rows(accepted):
                added += 1
            continue
        if source_index >= len(original_tables):
            raise ValueError('WORD_TABLE_LINEAGE_MISMATCH')
        if not rows(accepted):
            deleted.append(table_summary(original_tables[source_index], source_index, sections[source_index]))
        else:
            retained += 1
        source_index += 1
    if source_index != len(original_tables):
        raise ValueError('WORD_TABLE_LINEAGE_MISMATCH')
    return {
        'version': 'direct-table-audit-v1',
        'source_tables': len(original_tables),
        'retained_source_tables': retained,
        'deleted_source_tables': deleted,
        'inserted_tables': added,
        'accepted_tables': retained + added,
    }


def review(audit_result: dict, ledger: dict | None):
    """Check that every actual whole-table deletion has a specific explanation.

    The ledger is a model assertion, not evidence that the underlying business
    decision is correct. Missing or malformed entries remain visible to users.
    """
    decisions = ledger.get('decisions', []) if isinstance(ledger, dict) and ledger.get('version') == 'direct-table-decisions-v1' else []
    if not isinstance(decisions, list):
        decisions = []
    by_id = {}
    for item in decisions:
        if isinstance(item, dict) and isinstance(item.get('source_table_id'), str):
            by_id.setdefault(item['source_table_id'], []).append(item)
    issues = []
    for table in audit_result['deleted_source_tables']:
        table_id = table['source_table_id']
        entries = by_id.get(table_id, [])
        if len(entries) != 1:
            issues.append({'source_table_id': table_id, 'reason': 'missing_or_duplicate_decision'})
            continue
        item = entries[0]
        refs = item.get('evidence_refs')
        replacements = item.get('replacement_locations')
        reason = item.get('reason_text')
        if not isinstance(reason, str) or not reason.strip() or not isinstance(refs, list) or not refs or not all(isinstance(x, str) and x.strip() for x in refs):
            issues.append({'source_table_id': table_id, 'reason': 'reason_or_evidence_missing'})
            continue
        if not isinstance(replacements, list) or not all(isinstance(x, str) and x.strip() for x in replacements):
            issues.append({'source_table_id': table_id, 'reason': 'replacement_invalid'})
            continue
        if not replacements and not str(item.get('no_replacement_reason') or '').strip():
            issues.append({'source_table_id': table_id, 'reason': 'replacement_explanation_missing'})
            continue
        if replacements and any(not re.fullmatch(r'docx/t/\d+', x) or int(x.rsplit('/', 1)[1]) >= audit_result['accepted_tables'] for x in replacements):
            issues.append({'source_table_id': table_id, 'reason': 'replacement_location_missing'})
    deleted_ids = {t['source_table_id'] for t in audit_result['deleted_source_tables']}
    for table_id in by_id.keys() - deleted_ids:
        issues.append({'source_table_id': table_id, 'reason': 'decision_without_deletion'})
    return {**audit_result, 'ledger_version': ledger.get('version') if isinstance(ledger, dict) else None,
            'reviewed_deletions': len(audit_result['deleted_source_tables']) - sum(i['source_table_id'] in deleted_ids for i in issues),
            'issues': issues}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--baseline', required=True)
    parser.add_argument('--tracked', required=True)
    parser.add_argument('--author', required=True)
    parser.add_argument('--ledger')
    args = parser.parse_args()
    result = audit(Path(args.baseline), Path(args.tracked), args.author)
    ledger = json.loads(Path(args.ledger).read_text(encoding='utf-8')) if args.ledger else None
    print(json.dumps(review(result, ledger), ensure_ascii=False))


if __name__ == '__main__':
    main()
