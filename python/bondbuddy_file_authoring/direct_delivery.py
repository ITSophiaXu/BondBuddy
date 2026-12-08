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


def deliver(tracked_path: Path, baseline_path: Path, clean_path: Path | None, author: str, minimum: float, financial_plan=None, financial_audit=None, scope_input=None, scope_records=None, scope_ledger=None, scope_audit=None):
    tracked, baseline = package(tracked_path), package(baseline_path)
    revisions = [node for name, raw in tracked.items() if STORY.fullmatch(name)
                 for node in parse_xml(raw).iter() if node.tag in REV and node.get(Q('author')) == author]
    if not revisions and scope_input is None:
        raise ValueError('WORD_NO_REVISIONS')
    scope_data=None;scope_report=None;scope_original=tracked
    if scope_input is not None:
        from .direct_scope import audit_document,read_records,POLICY_PATH
        scope_data=json.loads(Path(scope_input).read_text('utf-8'))
        if scope_data.get('baseline_sha256')!=hashlib.sha256(baseline_path.read_bytes()).hexdigest() or scope_data.get('scope_policy_sha256')!=hashlib.sha256(POLICY_PATH.read_bytes()).hexdigest():
            raise ValueError('INPUT_REVISION_CONFLICT')
        ledger=json.loads(Path(scope_ledger).read_text('utf-8')) if scope_ledger else {}
        scope_evidence=read_records(scope_records) if scope_records else []
        scope_report=audit_document(scope_data,baseline,tracked,ledger,scope_evidence)
        if scope_audit:Path(scope_audit).write_text(json.dumps(scope_report,ensure_ascii=False),encoding='utf-8')
        if scope_report['status']!='passed':
            raise ValueError('WORD_SCOPE_REJECTED:'+json.dumps(scope_report,ensure_ascii=False))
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
    if scope_data is not None and tracked!=scope_original:
        # Distinguish model edits from host numerical repair: do not make a correct
        # model patch fail just because its final number was repaired by the host.
        host_report=audit_document(scope_data,scope_original,tracked,{"version":"direct-batch-v2","operations":[]},scope_evidence,json.loads(Path(financial_plan).read_text('utf-8')) if financial_plan else None)
        scope_report={**scope_report,"status":host_report["status"],"changed":scope_report["changed"]+host_report["changed"],
                      "host_changes":host_report["changed"],"problems":scope_report["problems"]+host_report["problems"]}
        if scope_audit:Path(scope_audit).write_text(json.dumps(scope_report,ensure_ascii=False),encoding='utf-8')
        if scope_report['status']!='passed':
            raise ValueError('WORD_SCOPE_REJECTED:'+json.dumps(scope_report,ensure_ascii=False))
    if not rejection_checked and stories(tracked, False, author) != stories(baseline, True):
        raise ValueError('WORD_REJECT_MISMATCH')
    if clean_path is not None:
        clean(tracked_path, clean_path)
        accepted = package(clean_path)
        if stories(tracked, True) != stories(accepted):
            raise ValueError('WORD_ACCEPT_MISMATCH')
    if scope_input is None and stories(tracked, True) == stories(baseline, True):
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
    return {'version': 'direct-docx-page-v1', 'status': 'passed' if ratio >= minimum else 'mismatch',
            'baseline_pages': before, 'result_pages': after, 'ratio': round(ratio, 6),
            'minimum_ratio': minimum, 'libreoffice_version': version, **({'financial_check':finance} if finance else {}), **({'scope_check':scope_report} if scope_report else {})}


def main():
    parser = argparse.ArgumentParser()
    for arg in ('tracked', 'baseline', 'author'):
        parser.add_argument('--' + arg, required=True)
    parser.add_argument('--clean')
    parser.add_argument('--revision-only', action='store_true')
    parser.add_argument('--minimum-ratio', type=float, required=True)
    parser.add_argument('--financial-plan')
    parser.add_argument('--financial-audit')
    parser.add_argument('--scope-input')
    parser.add_argument('--scope-records')
    parser.add_argument('--scope-ledger')
    parser.add_argument('--scope-audit')
    args = parser.parse_args()
    if not 0 < args.minimum_ratio <= 1:
        raise ValueError('WORD_PAGE_THRESHOLD_INVALID')
    if args.revision_only == bool(args.clean):
        raise ValueError('WORD_DELIVERY_POLICY_INVALID')
    report = deliver(Path(args.tracked), Path(args.baseline), Path(args.clean) if args.clean else None, args.author, args.minimum_ratio,args.financial_plan,args.financial_audit,args.scope_input,args.scope_records,args.scope_ledger,args.scope_audit)
    print(json.dumps(report, ensure_ascii=False))


if __name__ == '__main__':
    main()
