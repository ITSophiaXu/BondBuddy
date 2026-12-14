"""Host-only acceptance of a model-authored tracked DOCX and rendered page check."""
from __future__ import annotations

import argparse
import copy
import hashlib
from zipfile import ZipFile
import json
import os
import shutil
import subprocess
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from .check import REV, STORY, clean, package, parse_xml, stories, signature, resolve_revisions
from bondbuddy_word_delivery.writer import Q


def render_pages(source: Path, area: Path, executable: str) -> int:
    area.mkdir()
    profile = (area / 'profile').as_uri()
    completed = subprocess.run([executable, '-env:UserInstallation=' + profile, '--headless',
                                '--norestore', '--convert-to', 'pdf', '--outdir', str(area), str(source)],
                               capture_output=True, timeout=300, check=False)
    target = area / (source.stem + '.pdf')
    if completed.returncode or not target.is_file() or target.stat().st_size == 0:
        raise RuntimeError('WORD_PAGE_COUNT_UNAVAILABLE')
    from pypdf import PdfReader
    count = len(PdfReader(str(target)).pages)
    if not count:
        raise RuntimeError('WORD_PAGE_COUNT_UNAVAILABLE')
    return count


def financial_writeback_enabled():
    value = os.environ.get('BB_DIRECT_FINANCIAL_WRITEBACK', '1')
    if value not in {'0', '1'}:
        raise ValueError('DIRECT_FINANCIAL_WRITEBACK_INVALID')
    return value == '1'


def deliver(tracked_path: Path, baseline_path: Path, clean_path: Path | None, author: str, minimum: float, financial_plan=None, financial_audit=None, financial_writeback=None):
    writeback = financial_writeback_enabled() if financial_writeback is None else financial_writeback
    if not isinstance(writeback, bool):
        raise ValueError('DIRECT_FINANCIAL_WRITEBACK_INVALID')
    original_tracked = tracked_path.read_bytes() if not writeback else None
    tracked, baseline = package(tracked_path), package(baseline_path)
    revisions = [node for name, raw in tracked.items() if STORY.fullmatch(name)
                 for node in parse_xml(raw).iter() if node.tag in REV and node.get(Q('author')) == author]
    if not revisions:
        raise ValueError('WORD_NO_REVISIONS')
    finance=None
    restored_content=False
    rejection_checked=False
    if financial_plan is not None:
        from .financial_occurrences import audit,layout_document,repair_document,summary,VERSION
        from .word_patch import serialized
        plan=json.loads(Path(financial_plan).read_text(encoding='utf-8'))
        if plan.get('version')!=VERSION or plan.get('baseline_sha256')!=hashlib.sha256(baseline_path.read_bytes()).hexdigest():
            raise ValueError('INPUT_REVISION_CONFLICT')
        root=parse_xml(tracked['word/document.xml'])
        try:
            if writeback:
                report=repair_document(root,plan,author,parse_xml(baseline['word/document.xml']))
                if report.get('corrected') or report.get('restored'):
                    revised=serialized(root)
                else:
                    observed=resolve_revisions(copy.deepcopy(root),True)
                    original=resolve_revisions(parse_xml(tracked['word/document.xml']),True)
                    if signature(observed)!=signature(original):raise ValueError('financial_repair_unlogged_change')
                    revised=tracked['word/document.xml']
            else:
                report=audit(plan,layout_document(root.find(Q('body'))))
                report['corrected']=[]
                from .financial_consistency import inspect_output
                report['consistency']=inspect_output(root,plan)
                revised=tracked['word/document.xml']
            candidate={**tracked,'word/document.xml':revised}
            if stories(candidate,False,author)!=stories(baseline,True):
                raise ValueError("financial_repair_rejection_mismatch")
            rejection_checked=True
        except (ValueError,KeyError,IndexError,TypeError,ArithmeticError):
            # Local checker failure must preserve a deliverable model artifact.
            # Coverage stays attached to the frozen denominator, never passed.
            report={"version":VERSION,"total":len(plan.get("positions",[])),"covered":0,
                    "correct":0,"missing":0,"wrong":0,"uncovered":len(plan.get("positions",[])),
                    "unresolved":0,"positions":[{**p,"verdict":"uncovered","target":None,"reason":"financial_repair_rolled_back"} for p in plan.get("positions",[])],"corrected":[],
                    "unresolved_sources":["financial_repair_rolled_back" if writeback else "financial_read_only_check_failed"]}
            candidate=tracked;revised=tracked['word/document.xml']
        restored_content=bool(report.get('restored'))
        report['writeback_enabled']=writeback
        if financial_audit is not None:
            Path(financial_audit).write_text(json.dumps(report,ensure_ascii=False),encoding='utf-8')
        finance=summary(report)
        if revised!=tracked['word/document.xml']:
            temporary=tracked_path.with_suffix('.financial.tmp')
            try:
                with ZipFile(tracked_path) as source,ZipFile(temporary,'w') as output:
                    for member in source.infolist():output.writestr(member,candidate[member.filename])
                temporary.replace(tracked_path)
            finally:
                temporary.unlink(missing_ok=True)
            tracked=candidate
    if not rejection_checked and stories(tracked, False, author) != stories(baseline, True):
        raise ValueError('WORD_REJECT_MISMATCH')
    if clean_path is not None:
        clean(tracked_path, clean_path)
        accepted = package(clean_path)
        if stories(tracked, True) != stories(accepted):
            raise ValueError('WORD_ACCEPT_MISMATCH')
    if stories(tracked, True) == stories(baseline, True) and not restored_content:
        raise ValueError('WORD_ACCEPT_MISMATCH')
    executable = shutil.which('libreoffice') or shutil.which('soffice')
    if not executable:
        raise RuntimeError('WORD_PAGE_COUNT_UNAVAILABLE')
    version = subprocess.run([executable, '--version'], capture_output=True, text=True, timeout=10, check=True).stdout.strip()
    with tempfile.TemporaryDirectory(prefix='bb-direct-pages-') as name:
        root = Path(name)
        render_source=clean_path
        if render_source is None:
            # LibreOffice needs a file; this disposable read-only view is never an output artifact.
            render_source=root/'accepted-view.docx'
            clean(tracked_path,render_source)
        with ThreadPoolExecutor(max_workers=2) as executor:
            original = executor.submit(render_pages, baseline_path, root / 'original', executable)
            result = executor.submit(render_pages, render_source, root / 'result', executable)
            before, after = original.result(), result.result()
    ratio = after / before
    if not writeback and tracked_path.read_bytes() != original_tracked:
        raise ValueError('WORD_READ_ONLY_CHECK_MUTATED')
    return {'version': 'direct-docx-page-v1', 'status': 'passed' if ratio >= minimum else 'mismatch',
            'baseline_pages': before, 'result_pages': after, 'ratio': round(ratio, 6),
            'minimum_ratio': minimum, 'libreoffice_version': version, **({'financial_check':finance} if finance else {})}


def main():
    parser = argparse.ArgumentParser()
    for arg in ('tracked', 'baseline', 'author'):
        parser.add_argument('--' + arg, required=True)
    parser.add_argument('--clean')
    parser.add_argument('--revision-only', action='store_true')
    parser.add_argument('--minimum-ratio', type=float, required=True)
    parser.add_argument('--financial-plan')
    parser.add_argument('--financial-audit')
    parser.add_argument('--financial-writeback', choices=('0', '1'))
    args = parser.parse_args()
    if not 0 < args.minimum_ratio <= 1:
        raise ValueError('WORD_PAGE_THRESHOLD_INVALID')
    if args.revision_only == bool(args.clean):
        raise ValueError('WORD_DELIVERY_POLICY_INVALID')
    report = deliver(Path(args.tracked), Path(args.baseline), Path(args.clean) if args.clean else None, args.author, args.minimum_ratio,args.financial_plan,args.financial_audit,
                     None if args.financial_writeback is None else args.financial_writeback == '1')
    print(json.dumps(report, ensure_ascii=False))


if __name__ == '__main__':
    main()
