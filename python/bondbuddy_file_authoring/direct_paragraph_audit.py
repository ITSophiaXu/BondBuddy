"""Period-aware narrative audit for direct DOCX updates (paragraph level).

A data-only update may change numbers, periods and comparison words, but must
keep every other narrative character. Rejecting this run's revisions must
reproduce the source, so comparing each physical paragraph before and after
accepting them identifies deleted, rewritten and inserted narrative without
trusting the model's own edit plan.
"""
from __future__ import annotations

import argparse
import copy
import json
from pathlib import Path

from bondbuddy_word_delivery.writer import Q
from .check import package, parse_xml, resolve_revisions, stories
from .data_only_policy import check_rewrite, match_period, period_mentions, residual, valid_policy

MAX_ISSUES = 80


def visible_text(node) -> str:
    return ''.join(part.text or '' for part in node.iter(Q('t')))


def audit(baseline_path: Path, tracked_path: Path, author: str, policy: dict):
    if not valid_policy(policy):
        raise ValueError('WORD_PARAGRAPH_POLICY_INVALID')
    baseline = package(baseline_path)
    tracked = package(tracked_path)
    # Already checked by the delivery path; kept so a standalone audit cannot
    # silently align unrelated documents.
    if stories(tracked, False, author) != stories(baseline, True):
        raise ValueError('WORD_REJECT_MISMATCH')
    counts = {'source_paragraphs': 0, 'modified': 0, 'deleted': 0, 'inserted': 0}
    issues, issue_total, removed_chars = [], 0, 0

    def record(issue, chars=0):
        nonlocal issue_total, removed_chars
        issue_total += 1
        removed_chars += chars
        if len(issues) < MAX_ISSUES:
            issues.append(issue)

    body = parse_xml(tracked['word/document.xml']).find(Q('body'))
    for index, block in enumerate(body):
        if block.tag != Q('p'):
            continue
        rejected = visible_text(resolve_revisions(copy.deepcopy(block), False, author)).strip()
        accepted = visible_text(resolve_revisions(copy.deepcopy(block), True, author)).strip()
        location = f'docx/p/{index}'
        if not rejected:
            if accepted:
                counts['inserted'] += 1
                violations = check_rewrite('', accepted, policy)
                if violations:
                    record({'paragraph_id': location, 'kind': 'inserted',
                            'excerpt': accepted[:200], 'violations': violations[:5]})
            continue
        counts['source_paragraphs'] += 1
        if not accepted:
            counts['deleted'] += 1
            mentions = period_mentions(rejected)
            if not (mentions and all(match_period(m, policy.get('dropped_period_ends') or []) for m in mentions)):
                record({'paragraph_id': location, 'kind': 'deleted', 'excerpt': rejected[:200]},
                       len(residual(rejected)))
        elif accepted != rejected:
            counts['modified'] += 1
            violations = check_rewrite(rejected, accepted, policy)
            if violations:
                record({'paragraph_id': location, 'kind': 'rewritten', 'excerpt': rejected[:200],
                        'violations': violations[:5]},
                       max(len(residual(rejected)) - len(residual(accepted)), 0))
    return {'version': 'direct-paragraph-audit-v1', **counts,
            'issue_total': issue_total, 'removed_narrative_chars': removed_chars, 'issues': issues}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--baseline', required=True)
    parser.add_argument('--tracked', required=True)
    parser.add_argument('--author', required=True)
    parser.add_argument('--policy', required=True)
    args = parser.parse_args()
    policy = json.loads(Path(args.policy).read_text(encoding='utf-8'))
    print(json.dumps(audit(Path(args.baseline), Path(args.tracked), args.author, policy), ensure_ascii=False))


if __name__ == '__main__':
    main()
