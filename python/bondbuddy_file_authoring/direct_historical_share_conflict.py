"""Report a current primary-statement ratio separately from a conflicting fixed-year disclosure."""
import re
from decimal import Decimal, ROUND_HALF_UP

from .direct_component_note import AmbiguousNote, require
from .direct_income_formulas import book_proof, historic_proof
from .direct_narrative_series import OTHER_COMPANY, agrees, parse
from .direct_narrative_subjects import following_basis_matches,issuer_named
from .direct_obligations_narrative import CLAUSES, CONDITIONAL, RELATIVE, SCOPE, TARGET, THIRD_PARTY, dated, numeric
from .direct_source_facts import UNIT_SCALE, amount, compact, periods, scopes

SEPARATE_COVENANT=re.compile(r'[,，](?=\s*(?:'+THIRD_PARTY.pattern+r')(?:承诺|承担|应当|须|不得))')


def one_statement(sources,key,scope,day,current,refs):
    series=sources.series
    if current:
        hits=series.formal_current(key,scope,day,'point','balance')
    else:
        hits=[f for f in series.original.get(key,()) if f['topic']=='balance' and series.index.bound(f,scope,day,'point')]
    require(len(hits)==1)
    f,=hits
    refs.update(book_proof(sources,f,key,day,'point') if current else historic_proof(sources,f,key,'point'))
    return numeric(f)


def render_rate(value,printed):
    rounding=Decimal(1).scaleb(amount(printed).as_tuple().exponent)
    return format(value.quantize(rounding,rounding=ROUND_HALF_UP),'f')+'%'


def compare(sources,spec,scope,explicit):
    series=sources.series
    require(len(spec['shares'])==len(spec['amounts'])>=3)
    history=series.reconcile(spec,scope,'amount')
    require(history and history['topic']=='balance')
    subject,day=history['scope'],history['period']
    ordered=[p['period'] for p in history['periods']]
    require(not explicit or [(d,'point') for d in ordered]==explicit)
    changed=[i for i,d in enumerate(ordered) if series.pairs[subject,d]==day and d!=day]
    require(len(changed)==1)
    latest,=changed
    refs=set()
    conflicts=[]
    for i,(before,(printed,unit),rate) in enumerate(zip(ordered,spec['amounts'],spec['shares'])):
        evidence=set()
        top=one_statement(sources,spec['label'],subject,before,False,evidence)
        bottom=one_statement(sources,spec['denominator'],subject,before,False,evidence)
        require(bottom>0 and agrees(top/UNIT_SCALE[unit],printed))
        value=top*100/bottom
        if not agrees(value,rate):
            require(i!=latest and series.pairs[subject,before]==before)
            conflicts.append(dict(period=before,printed=rate+'%',recalculated=render_rate(value,rate),evidence=sorted(evidence)))
        refs.update(evidence)
    require(conflicts)
    top=one_statement(sources,spec['label'],subject,day,True,refs)
    bottom=one_statement(sources,spec['denominator'],subject,day,True,refs)
    require(bottom>0)
    from .direct_obligations import shown
    printed,unit=spec['amounts'][latest]
    current=shown(dict(value=top,unit='元'),unit,printed)+unit
    rate=render_rate(top*100/bottom,spec['shares'][latest])
    text=(f'截至{dated(day,"point")}，按{SCOPE[subject]}资产负债表列示金额计算，{spec["label"]}为{current}，'
          f'占{spec["denominator_label"]}的比例为{rate}。')
    if not explicit:
        original_dates='、'.join(dated(period,'point') for period in ordered)
        text=(f'原段所列{spec["label"]}占{spec["denominator_label"]}的比例，'
              f'依次对应{original_dates}。')+text
    for gap in conflicts:
        text+=(f'{dated(gap["period"],"point")}原列比例为{gap["printed"]}，按该期报表同口径重算为'
               f'{gap["recalculated"]}，历史披露差异待核实。')
    return text,conflicts,refs,subject,ordered[latest]


def printed_share_positions(text):
    """Keep offsets in locked Word text, including whitespace removed by the evidence parser."""
    found={}
    for sentence in re.finditer(r'[^；;。！？!?]+',text):
        pieces=list(CLAUSES.finditer(sentence[0]))
        for numerator,share in zip(pieces,pieces[1:]):
            key=compact(numerator[0]),compact(share[0])
            found.setdefault(key,[]).append((sentence.start()+share.start(),sentence.start()+share.end()))
    return found


def bind_rolling_sentences(builder,block,remaining,names):
    """Keep an independent contract date outside the proven running balance and its retained shares."""
    from .direct_rolling_disclosures import WINDOW,edits
    old=block['text']
    if not ('占' in old and '分别' in old and RELATIVE.search(old)):
        return
    spans,_=edits(builder,block)
    retained={start for start,end,value in spans if start==end and value.endswith('的原报告期披露，')}
    if not retained:
        return
    available=compact(remaining)
    selected=[]
    for sentence in re.finditer(r'[^；;。！？!?]+',SEPARATE_COVENANT.sub(';',old)):
        body=compact(sentence[0])
        pieces=list(CLAUSES.finditer(sentence[0]))
        if (body not in available or len(pieces)!=3 or not WINDOW.fullmatch(compact(pieces[0][0]))
                or sentence.start()+pieces[2].start() not in retained):
            continue
        amount_start=sentence.start()+pieces[1].start()
        amount_end=sentence.start()+pieces[1].end()
        if any(amount_start<=a<b<=amount_end for a,b,_ in spans):
            selected.append(body)
    if selected:
        bind(builder,block,'。'.join(selected),names,(builder.document_scope or {}).get('scope'))


def bind(builder,block,remaining,names,scope):
    normalized=compact(remaining)
    sources=builder.facts.component_shares
    section=block.get('entity_section')
    if not names or '占' not in normalized or '分别' not in normalized:
        return remaining
    deletions=[]
    claims=[]
    gaps=[]
    refs=set()
    from .direct_rolling_disclosures import HISTORICAL,QUOTED,SCENARIO,prior_reporting_basis
    nearby,scenario=prior_reporting_basis(sources,block['index'])
    if scenario:
        return remaining
    positions=printed_share_positions(block['text'])
    external=bool(nearby and nearby[0])
    # A separately named party's undertaking governs its own clause. Preserve the original offsets.
    for sentence in re.finditer(r'[^；;。！？!?]+',SEPARATE_COVENANT.sub(';',normalized)):
        body=sentence[0]
        subjects=body.replace(sources.issuer,'发行人')
        if OTHER_COMPANY.search(subjects) or THIRD_PARTY.search(subjects):
            external=True
            continue
        if any(pattern.search(body) for pattern in (CONDITIONAL,HISTORICAL,QUOTED,SCENARIO)):
            continue
        parts=list(CLAUSES.finditer(body))
        explicit=[]
        relative=False
        for i,piece in enumerate(parts[:-1]):
            found=[(d,k) for d,k,_ in periods(piece[0])]
            if found:
                explicit=found
            relative=relative or bool(RELATIVE.search(piece[0]))
            if not (relative or explicit):
                continue
            spec=parse(piece[0],parts[i+1][0],names,sources.issuer)
            if not spec or (external or section and section['name']!=sources.issuer) and not issuer_named(piece[0],sources.issuer):
                continue
            marks=scopes(body)
            if len(marks)>1:
                continue
            try:
                text,issues,evidence,subject,before=compare(sources,spec,next(iter(marks),scope),explicit)
            except AmbiguousNote:
                continue
            share=parts[i+1][0]
            located=positions.get((piece[0],share),[])
            if not located or not all(following_basis_matches(sources,block,block['text'][end:],subject,[spec['label']])
                                      for _,end in located):
                continue
            external=False
            field={}
            if len(located)==1:
                start,end=located[0]
                field=dict(historical_share_field=dict(start=start,end=end,numerator=spec['label'],
                                                       denominator=spec['denominator'],scope=subject,before=before))
            claims.append(text)
            refs.update(evidence)
            gaps.extend(dict(**issue,label=spec['label']+'占'+spec['denominator_label']+'的历史比例',
                             historical_share_clause=share,**field,
                             reason='historical_share_conflict',disclosure=text) for issue in issues)
            deletions.append((sentence.start()+piece.start(),sentence.start()+parts[i+1].end()))
    if not claims:
        return remaining
    loc=f'docx/p/{block["index"]}'
    anchor=sources.para(block['index'])
    refs.update([anchor,TARGET])
    for gap in gaps:
        gap['evidence']=sorted({anchor,*gap['evidence']})
    text=''.join(claims)
    builder.add('ready','narrative',loc,block['text'],'current_ratio_with_historical_conflict',
                refs=sorted(refs),new=text,op='insert_after',extra=dict(issuer=sources.issuer,
                historical_share_conflict=True,documentary_gaps=gaps,suggested_insert=text,fact_bindings=[]))
    for gap in gaps:
        builder.limits.append(dict(location=loc,obligation_id=builder.obligations[-1]['id'],**gap))
    for start,end in reversed(deletions):
        normalized=normalized[:start]+normalized[end:]
    return normalized
