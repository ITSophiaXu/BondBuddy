"""Offline replay of saved model artifacts. No model, database or network client."""
import argparse
import hashlib
import json
import shutil
import time
from pathlib import Path
from zipfile import ZipFile
from lxml import etree
from bondbuddy_file_authoring.direct_delivery import deliver

W='{http://schemas.openxmlformats.org/wordprocessingml/2006/main}'
PID='{http://schemas.microsoft.com/office/word/2010/wordml}paraId'

def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()

def texts(path):
    with ZipFile(path) as archive:
        root=etree.fromstring(archive.read('word/document.xml'))
    values={}
    for paragraph in root.iter(W+'p'):
        identity=paragraph.get(PID)
        if not identity:
            continue
        parts=[]
        for node in paragraph.iter():
            if node.tag==W+'t' and not any(p.tag in {W+'del',W+'moveFrom'} for p in node.iterancestors()):
                parts.append(node.text or '')
        values[identity]=(''.join(parts),any(p.tag==W+'tc' for p in paragraph.iterancestors()))
    return values

def main():
    parser=argparse.ArgumentParser(description=__doc__)
    for name in ('baseline','model','plan','author','output'):
        parser.add_argument('--'+name,required=True)
    parser.add_argument('--prior-delivery')
    args=parser.parse_args()
    baseline,model,plan=map(Path,(args.baseline,args.model,args.plan))
    output=Path(args.output)
    output.mkdir(parents=True,exist_ok=False)
    original=texts(baseline);generated=texts(model)
    affected=[]
    if args.prior_delivery:
        prior=texts(Path(args.prior_delivery))
        affected=[key for key,(old,cell) in original.items() if cell and key in generated and key in prior
                  and generated[key][0]!=old and prior[key][0]==old]
    result={'model_sha256':sha(model),'baseline_sha256':sha(baseline),'plan_sha256':sha(plan),
            'model_calls':0,'prior_reverted_cells':len(affected),'runs':{}}
    for enabled in (True,False):
        name='writeback-on' if enabled else 'writeback-off'
        area=output/name;area.mkdir()
        tracked=area/'tracked.docx';shutil.copyfile(model,tracked)
        audit_path=area/'financial-audit.json'
        started=time.monotonic()
        report=deliver(tracked,baseline,None,args.author,0.7,plan,audit_path,financial_writeback=enabled)
        accepted=texts(tracked)
        preserved=[key for key in affected if accepted.get(key)==generated.get(key)]
        entry={'writeback_enabled':enabled,'elapsed_seconds':round(time.monotonic()-started,3),
               'sha256':sha(tracked),'byte_identical_to_model':sha(tracked)==sha(model),
               'prior_reverted_cells_preserved':len(preserved),'checks':report}
        result['runs'][name]=entry
        if not enabled:
            assert entry['byte_identical_to_model'],'Read-only check changed Word bytes'
            assert len(preserved)==len(affected),'Previously reverted model cells were not preserved'
            assert report['financial_check']['corrected']==0,'Read-only check reported a write'
        (area/'checks.json').write_text(json.dumps(entry,ensure_ascii=False,indent=2),encoding='utf8')
    (output/'summary.json').write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf8')
    print(json.dumps(result,ensure_ascii=False))

if __name__=='__main__':
    main()
