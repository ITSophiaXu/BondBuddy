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


def deliver(tracked_path: Path, baseline_path: Path, clean_path: Path | None, author: str, minimum: float, financial_plan=None, financial_audit=None, financial_sources=None):
    tracked, baseline = package(tracked_path), package(baseline_path)
    revisions = [node for name, raw in tracked.items() if STORY.fullmatch(name)
                 for node in parse_xml(raw).iter() if node.tag in REV and node.get(Q('author')) == author]
    if not revisions:
        raise ValueError('WORD_NO_REVISIONS')
    finance=None
    report=None
    rejection_checked=False
    if financial_plan is not None:
        from .financial_occurrences import repair_document,summary,VERSION
        from .word_patch import serialized
        plan=json.loads(Path(financial_plan).read_text(encoding='utf-8'))
        if plan.get('version') not in (VERSION,'financial-occurrences-v1') or plan.get('baseline_sha256')!=hashlib.sha256(baseline_path.read_bytes()).hexdigest():
            raise ValueError('INPUT_REVISION_CONFLICT')
        root=parse_xml(tracked['word/document.xml'])
        try:
            if plan.get('version')!=VERSION:
                # Compatibility read preserves the frozen legacy denominator,
                # but its coarse identities never authorize another write.
                report={"version":VERSION,"total":len(plan.get("positions",[])),"covered":0,"correct":0,
                        "missing":0,"wrong":0,"uncovered":0,"unresolved":len(plan.get("positions",[])),
                        "positions":[{**p,"expected":None,"verdict":"unresolved","reason":"legacy_plan_identity_rebuild_required"} for p in plan.get("positions",[])],
                        "corrected":[],"unresolved_sources":["legacy_plan_identity_rebuild_required"]}
            else:
                originals=None
                if financial_sources is not None:
                    source_path=Path(financial_sources)
                    source_data=json.loads(source_path.read_text(encoding='utf-8'))
                    originals={'issuer_name':source_data.get('issuer_name',''),'materials':[],
                               'baseline':{'name':baseline_path.name,'content':baseline_path.read_bytes()},
                               'baseline_periods':source_data.get('baseline_periods',[]),
                               'unchecked':source_data.get('unchecked',[])}
                    for material in source_data.get('materials',[]):
                        local=(source_path.parent/material['path']).resolve()
                        if not local.is_relative_to(source_path.parent.resolve()):raise ValueError('independent_source_path_invalid')
                        raw=local.read_bytes()
                        if hashlib.sha256(raw).hexdigest()!=material['sha256']:raise ValueError('independent_source_hash_mismatch')
                        originals['materials'].append({'name':material['path'],'content':raw})
                report=repair_document(root,plan,author,originals)
            revised=serialized(root)
            candidate={**tracked,'word/document.xml':revised}
            if stories(candidate,False,author)!=stories(baseline,True):
                raise ValueError("financial_repair_rejection_mismatch")
            rejection_checked=True
        except (ValueError,KeyError,IndexError,TypeError,ArithmeticError):
            # Local checker failure must preserve a deliverable model artifact.
            # Coverage stays attached to the frozen denominator, never passed.
            from .financial.narrative_types import frozen_pending
            pending=[{**p,'verdict':'uncovered'} for p in frozen_pending(plan,'financial_repair_rolled_back')]
            report={"version":VERSION,"total":len(pending),"covered":0,
                    "correct":0,"missing":0,"wrong":0,"uncovered":len(pending),
                    "unresolved":0,"positions":pending,"corrected":[],
                    "unresolved_sources":["financial_repair_rolled_back"],"repair_status":"rolled_back"}
            candidate=tracked;revised=tracked['word/document.xml']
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
    if stories(tracked, True) == stories(baseline, True):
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
    pages={'version': 'direct-docx-page-v1', 'status': 'passed' if ratio >= minimum else 'mismatch',
            'baseline_pages': before, 'result_pages': after, 'ratio': round(ratio, 6),
            'minimum_ratio': minimum, 'libreoffice_version': version}
    hashes={'tracked':hashlib.sha256(tracked_path.read_bytes()).hexdigest()}
    if clean_path is not None:
        hashes['clean']=hashlib.sha256(clean_path.read_bytes()).hexdigest()
    if report is not None:
        report['delivered_sha256']=hashes
        finance['delivered_sha256']=hashes
        if financial_audit is not None:
            Path(financial_audit).write_text(json.dumps(report,ensure_ascii=False),encoding='utf-8')
    return {'version':'direct-docx-delivery-v2',
            'status':'work_draft',
            'page_check':pages,'financial_status':finance['status'] if finance else 'not_checked',
            'delivered_sha256':hashes,**({'financial_check':finance} if finance else {})}


def main():
    parser = argparse.ArgumentParser()
    for arg in ('tracked', 'baseline', 'author'):
        parser.add_argument('--' + arg, required=True)
    parser.add_argument('--clean')
    parser.add_argument('--revision-only', action='store_true')
    parser.add_argument('--minimum-ratio', type=float, required=True)
    parser.add_argument('--financial-plan')
    parser.add_argument('--financial-audit')
    parser.add_argument('--financial-sources')
    args = parser.parse_args()
    if not 0 < args.minimum_ratio <= 1:
        raise ValueError('WORD_PAGE_THRESHOLD_INVALID')
    if args.revision_only == bool(args.clean):
        raise ValueError('WORD_DELIVERY_POLICY_INVALID')
    report = deliver(Path(args.tracked), Path(args.baseline), Path(args.clean) if args.clean else None, args.author, args.minimum_ratio,args.financial_plan,args.financial_audit,args.financial_sources)
    print(json.dumps(report, ensure_ascii=False))


if __name__ == '__main__':
    main()
