"""Conservative observations of a private reviewed cohort using an external scorer.

No candidate checker or repair plan is imported. The frozen ledger is never
rewritten. Ambiguous/lost alignments remain uncovered in the full denominator.
Automatic alignment is evidence for review, not professional quality approval.
"""
import argparse
import hashlib
import json
import re
import sys
from collections import Counter
from decimal import Decimal, InvalidOperation
from pathlib import Path


def sha(path):return hashlib.sha256(path.read_bytes()).hexdigest()


def key(locator):return json.dumps({k:v for k,v in (locator or {}).items() if k not in {'start','end'}},sort_keys=True)


def value(text):
    raw=str(text).strip().replace(',','').replace('，','').replace('−','-').replace('－','-').rstrip('%')
    try:return Decimal(raw)
    except InvalidOperation:return None


def amounts(text):
    dates=[m.span() for m in re.finditer(r'20\d{2}年(?:\d{1,2}(?:[-—–－至]\d{1,2})?月(?:\d{1,2}日|末)?|度|末)?|20\d{2}[-—–－]20\d{2}(?:年度|年)?',text)]
    number=r'[-−－]?(?:\d{1,3}(?:[,，]\d{3})+|\d+)(?:[.．]\d+)?'
    result=[]
    for match in re.finditer(number,text):
        if any(lo<=match.start()<hi for lo,hi in dates):continue
        tail=text[match.end():]
        unit=re.match(r'\s*(亿元|万元|元|%|倍)',tail) or re.match(r'(?:\s*[、，,和及]'+number+r')*\s*(亿元|万元|元|%|倍)',tail)
        if unit:result.append({'value':value(match[0]),'span':match.span(),'unit':unit.groups()[-1]})
    return result


def observe(args):
    if sha(args.ledger)!=args.ledger_sha256:raise ValueError('frozen_ledger_hash_mismatch')
    sys.path.insert(0,str(args.scorer))
    from scripts.eval.scorers.update import align, docx_model
    metrics=json.loads((args.scorer/'scripts/eval/core/metric-set-core-27-v1.json').read_text(encoding='utf8'))['metrics']
    names=align._metric_names(metrics)
    reference=docx_model.read_docx(args.reference_document)
    candidate=docx_model.read_docx(args.candidate)
    comparison=align.compare_documents(reference,candidate,target={},metrics=metrics)
    blocks={}
    for block in comparison['text_blocks']:
        if block.get('old_locator'):blocks.setdefault(key(block['old_locator']),[]).append(block)
    paragraphs={key(p['locator']):p for p in candidate['paragraphs']}
    tables={t['locator']['table']:t for t in candidate['tables']}
    rows=[]
    for expected in json.loads(args.ledger.read_text(encoding='utf8')):
        row={'id':expected['id'],'reference_verdict':expected['verdict'],'verdict':'uncovered','value':None,'reason':'alignment_unresolved'}
        if expected['verdict']=='待核':row.update(verdict='source_conflict',reason='frozen_source_conflict');rows.append(row);continue
        locator=expected.get('output_locator');matched=blocks.get(key(locator),[]) if locator else []
        if len(matched)!=1 or not matched[0].get('new_locator'):rows.append(row);continue
        block=matched[0];target=block['new_locator'];observed=None;period=None;scope=None;unit=None
        if 'table' in target:
            table=tables[target['table']]
            cells=[c for r in table['rows'] for c in r['cells'] if c['locator']==target]
            if len(cells)==1:
                cell=cells[0];observed=value(cell['text'])
                columns=[c for c in table['columns'] if c['index']==cell['col_start']]
                if len(columns)==1:
                    col=columns[0];period=(col.get('period') or {}).get('end');scope=align._column_scope(table,col)
                    label=next(r['label'] for r in table['rows'] if cell in r['cells'])
                    parsed=align._value_cell(cell,col,table,label,names);unit=parsed.get('unit') if parsed else None
        else:
            old=amounts(block.get('old') or '');new=amounts(block.get('new') or '');ordinal=None
            if expected['kind']=='narrative_number':
                # Bind to the reviewed reference only. Candidate values never
                # choose their own matching requirement. An old-baseline N
                # ordinal is not stable after a model has rewritten a paragraph.
                reviewed_value=value(expected.get('output'))
                if reviewed_value is None and expected['verdict']=='改对':reviewed_value=Decimal(expected['expected'])
                indices=[i for i,n in enumerate(old) if n['value']==reviewed_value]
                if len(indices)==1:ordinal=indices[0]
            elif locator.get('start') is not None:
                matches=[i for i,n in enumerate(old) if n['span'][0]<=locator['start']<n['span'][1]]
                if len(matches)==1:ordinal=matches[0]
            if ordinal is not None and len(old)==len(new) and ordinal<len(new):
                token=new[ordinal];observed=token['value'];unit={'元':'CNY','万元':'CNY_10K','亿元':'CNY_100M','%':'PERCENT','倍':'TIMES'}.get(token['unit'])
                paragraph=paragraphs.get(key(target))
                if paragraph:
                    mentions=align._narrative_tokens(paragraph['text'],{},names,unit=None,section=align.core_scope_context(paragraph),core_accounts=True)
                    found=[m for m in mentions if m['start']<=token['span'][0]<m['end']]
                    if len(found)==1:
                        period=found[0]['period'];scope=found[0]['scope']
                        if isinstance(period,dict):period=period.get('end')
        if observed is not None:
            identity=[(expected.get(field),observed_value) for field,observed_value in [('period',period),('scope',scope),('unit',unit)]]
            identity_known=all(not wanted or actual is not None for wanted,actual in identity)
            identity_ok=all(not wanted or wanted==actual for wanted,actual in identity)
            row.update(value=str(observed),period=period,scope=scope,unit=unit,locator=target,
                       verdict='uncovered' if not identity_known else 'correct' if identity_ok and observed==Decimal(expected['expected']) else 'wrong',
                       reason='aligned_value_and_identity' if identity_ok else 'identity_mismatch_or_unresolved')
        rows.append(row)
    summary={'denominator':len(rows),'counts':dict(Counter(r['verdict'] for r in rows)),
             'previously_correct':sum(r['reference_verdict']=='改对' for r in rows),
             'previously_correct_now_wrong':[r['id'] for r in rows if r['reference_verdict']=='改对' and r['verdict']=='wrong'],
             'previously_correct_uncovered':[r['id'] for r in rows if r['reference_verdict']=='改对' and r['verdict']=='uncovered'],
             'quality_approval':'not_granted','alignment':'automatic_requires_review'}
    args.output.mkdir(parents=True,exist_ok=True)
    (args.output/'observations.json').write_text(json.dumps({'summary':summary,'rows':rows},ensure_ascii=False,indent=2),encoding='utf8')
    scorer_hashes={str(p.relative_to(args.scorer)):sha(p) for p in (args.scorer/'scripts/eval/scorers/update').glob('*.py')}
    (args.output/'binding.json').write_text(json.dumps({'ledger_sha256':sha(args.ledger),'reference_sha256':sha(args.reference_document),
        'candidate_sha256':sha(args.candidate),'scorer_files_sha256':scorer_hashes},indent=2),encoding='utf8')
    print(json.dumps({**{k:v for k,v in summary.items() if not isinstance(v,list)},
        'previously_correct_now_wrong_count':len(summary['previously_correct_now_wrong']),
        'previously_correct_uncovered_count':len(summary['previously_correct_uncovered'])},ensure_ascii=False))


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    for flag in ['ledger','reference-document','candidate','scorer','output']:parser.add_argument('--'+flag,type=Path,required=True)
    parser.add_argument('--ledger-sha256',required=True)
    observe(parser.parse_args())
