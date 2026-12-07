"""Host-only acceptance of a model-authored tracked DOCX and rendered page check."""
from __future__ import annotations

import argparse
import hashlib
from zipfile import ZipFile
import json
import shutil
import subprocess
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from .check import REV, STORY, clean, package, parse_xml, stories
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


def deliver(tracked_path: Path, baseline_path: Path, clean_path: Path | None, author: str, minimum: float, financial_plan=None, financial_audit=None):
    tracked, baseline = package(tracked_path), package(baseline_path)
    revisions = [node for name, raw in tracked.items() if STORY.fullmatch(name)
                 for node in parse_xml(raw).iter() if node.tag in REV and node.get(Q('author')) == author]
    if not revisions:
        raise ValueError('WORD_NO_REVISIONS')
    finance=None
    rejection_checked=False
    if financial_plan is not None:
        from .financial_occurrences import repair_document,summary,VERSION
        from .word_patch import serialized
        plan=json.loads(Path(financial_plan).read_text(encoding='utf-8'))
        if plan.get('version')!=VERSION or plan.get('baseline_sha256')!=hashlib.sha256(baseline_path.read_bytes()).hexdigest():
            raise ValueError('INPUT_REVISION_CONFLICT')
        root=parse_xml(tracked['word/document.xml'])
        try:
            report=repair_document(root,plan,author)
            revised=serialized(root)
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
                    "unresolved_sources":["financial_repair_rolled_back"]}
            candidate=tracked;revised=tracked['word/document.xml']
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
    if stories(tracked, True) == stories(baseline, True):
        raise ValueError('WORD_ACCEPT_MISMATCH')
    if financial_plan is not None:
        from .financial_occurrences import audit,independent_plan,layout_document,q
        # Audit the final ZIP readback, after all host edits and clean-view checks.
        final_parts=package(tracked_path)
        trusted,_=independent_plan(plan)
        try:
            actual=audit(trusted,layout_document(parse_xml(final_parts['word/document.xml']).find(q('body'))))
        except (ValueError,KeyError,IndexError,TypeError,ArithmeticError):
            actual={**report,'unresolved_sources':[*report.get('unresolved_sources',[]),'final_financial_audit_unavailable']}
        actual.update({k:report[k] for k in ('corrected','write_guard') if k in report})
        if 'financial_repair_rolled_back' in report.get('unresolved_sources',[]):
            actual['unresolved_sources'].append('financial_repair_rolled_back')
        actual['final_artifact_sha256']=hashlib.sha256(tracked_path.read_bytes()).hexdigest()
        actual['accepted_view_sha256']=hashlib.sha256(json.dumps(stories(final_parts,True),ensure_ascii=False,sort_keys=True,default=lambda value:{'bytes_sha256':hashlib.sha256(value).hexdigest()}).encode()).hexdigest()
        actual['baseline_sha256']=hashlib.sha256(baseline_path.read_bytes()).hexdigest()
        if financial_audit is not None:
            Path(financial_audit).write_text(json.dumps(actual,ensure_ascii=False),encoding='utf-8')
        finance=summary(actual)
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
    args = parser.parse_args()
    if not 0 < args.minimum_ratio <= 1:
        raise ValueError('WORD_PAGE_THRESHOLD_INVALID')
    if args.revision_only == bool(args.clean):
        raise ValueError('WORD_DELIVERY_POLICY_INVALID')
    report = deliver(Path(args.tracked), Path(args.baseline), Path(args.clean) if args.clean else None, args.author, args.minimum_ratio,args.financial_plan,args.financial_audit)
    print(json.dumps(report, ensure_ascii=False))


if __name__ == '__main__':
    main()
