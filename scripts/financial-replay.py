"""Offline replay of a private, hash-pinned authoring capture.

No provider calls, database access or service mutations. Customer files stay in
the user-supplied evidence directory; only sanitized summaries belong in Git.
"""
import argparse
import hashlib
import json
import shutil
import sys
import time
from pathlib import Path
from zipfile import ZipFile, ZIP_DEFLATED

REPO=Path(__file__).resolve().parents[1]


def sha(path):return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def replay(source, destination, implementation_root=REPO):
    sys.path.insert(0,str(implementation_root.resolve()/'python'))
    from bondbuddy_file_authoring import financial_occurrences as financial, direct_batch
    from bondbuddy_file_authoring.check import package, stories, clean
    from bondbuddy_file_authoring.word_patch import xml, serialized
    code_hash=sha(Path(financial.__file__))
    source=source.resolve();destination=destination.resolve()
    if source==destination or source in destination.parents:
        raise ValueError('replay_destination_must_be_separate')
    destination.mkdir(parents=True,exist_ok=True)
    inputs=list(source.glob('*input.json'))
    if len(inputs)!=1:raise ValueError('capture_input_ambiguous')
    data=json.loads(inputs[0].read_text(encoding='utf-8'))
    fetched=json.loads((source/'fetched-index.json').read_text(encoding='utf-8'))
    locked=[]
    for material in data['materials']:
        matches=[item for item in fetched if item['sha256']==material['sha256']]
        if not matches:raise ValueError('capture_material_missing')
        original=source/matches[0]['save']
        if sha(original)!=material['sha256']:raise ValueError('capture_material_hash_mismatch')
        target=(destination/material['path']).resolve()
        if destination not in target.parents:raise ValueError('capture_material_path_unsafe')
        target.parent.mkdir(parents=True,exist_ok=True);shutil.copyfile(original,target)
        locked.append(material['sha256'])
    # Financial replay intentionally excludes knowledge lookup. Preserve the
    # capture itself and report the boundary, rather than altering its bytes.
    (destination/'input.json').write_text(json.dumps({**data,'knowledge':[]},ensure_ascii=False),encoding='utf-8')
    started=time.perf_counter()
    layouts=[record['financial_layout'] for record in direct_batch._records(destination) if record.get('financial_layout')]
    read_seconds=time.perf_counter()-started
    started=time.perf_counter();plan=financial.build_plan(data,layouts);plan_seconds=time.perf_counter()-started
    before=package(source/'model-before-repair.docx');root=xml(before['word/document.xml'])
    pre=financial.audit(plan,financial.layout_document(root.find(financial.q('body'))))
    started=time.perf_counter();report=financial.repair_document(root,plan,data['revision_author']);repair_seconds=time.perf_counter()-started
    parts={**before,'word/document.xml':serialized(root)}
    with ZipFile(destination/'tracked.docx','w',ZIP_DEFLATED) as archive:
        for name,raw in parts.items():archive.writestr(name,raw)
    clean(destination/'tracked.docx',destination/'clean.docx')
    original=package(source/'original.docx')
    rejected=stories(parts,False,data['revision_author'])==stories(original,True)
    accepted=stories(parts,True)==stories(package(destination/'clean.docx'),True)
    body_signature=serialized(root)
    again=financial.repair_document(root,plan,data['revision_author'])
    idempotent=serialized(root)==body_signature and not again['corrected']
    if not idempotent:
        (destination/'second-audit.json').write_text(json.dumps(again,ensure_ascii=False),encoding='utf-8')
        (destination/'second-document.xml').write_bytes(serialized(root))
    if sha(Path(financial.__file__))!=code_hash:raise ValueError('candidate_code_changed_during_replay')
    (destination/'plan.json').write_text(json.dumps(plan,ensure_ascii=False),encoding='utf-8')
    (destination/'audit.json').write_text(json.dumps(report,ensure_ascii=False),encoding='utf-8')
    outcome=lambda value:{key:value[key] for key in ('total','covered','correct','missing','wrong','uncovered','unresolved')}
    summary={'source_input_sha256':sha(inputs[0]),'material_sha256':locked,'model_sha256':sha(source/'model-before-repair.docx'),
             'tracked_sha256':sha(destination/'tracked.docx'),'clean_sha256':sha(destination/'clean.docx'),
             'candidate_code_sha256':code_hash,'self_audit_before':outcome(pre),'self_audit_after':outcome(report),
             'rejection_restores_baseline':rejected,'clean_equals_accepted':accepted,'idempotent':idempotent,
             'read_seconds':read_seconds,'plan_seconds':plan_seconds,'repair_seconds':repair_seconds,
             'independent_quality':'not_executed','new_model_generation':'not_executed','knowledge_lookup':'excluded_from_financial_replay'}
    (destination/'summary.json').write_text(json.dumps(summary,ensure_ascii=False,indent=2),encoding='utf-8')
    return summary


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--capture',type=Path,required=True);parser.add_argument('--output',type=Path,required=True)
    parser.add_argument('--implementation-root',type=Path,default=REPO,help='Pinned repository source for same-model host comparison')
    args=parser.parse_args();result=replay(args.capture,args.output,args.implementation_root)
    print(json.dumps(result,ensure_ascii=False),flush=True)
    raise SystemExit(0 if result['rejection_restores_baseline'] and result['clean_equals_accepted'] and result['idempotent'] else 1)
