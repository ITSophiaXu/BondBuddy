"""Verify the latest pair in a dated series whose earliest printed statement amount is empty."""
from datetime import date
import re

from .direct_component_note import (AmbiguousNote, CHAPTER, DEFINITION, SUBJECT, authority, cover_refs,
                                    currency, other_subject, reference)
from .direct_narrative_series import agrees
from .direct_source_facts import NOTE_CHAPTER, NOTE_ITEM, UNIT_SCALE, amount, compact, label_key


def note_item_authority(blocks,idx,label,issuer,day):
    cover=cover_refs(blocks,issuer,day)
    if not cover:
        raise AmbiguousNote()
    policies=[[],[],[]]
    chapter=item=None
    for b in blocks:
        if b['index']>=idx:
            break
        line=compact(b.get('text',''))
        if NOTE_CHAPTER.match(line):
            chapter=(b['index'],label_key(line))
            item=None
            policies[1:]=[[],[]]
        elif m:=NOTE_ITEM.match(line):
            item=(b['index'],label_key(m[2]))
            policies[2]=[]
        elif line and (currency(line) or DEFINITION.search(line) or SUBJECT.search(line) or other_subject(line,issuer)):
            policies[2 if item else 1 if chapter else 0].append((b['index'],line))
    if not chapter or not item or not CHAPTER.fullmatch(chapter[1]) or item[1]!=label:
        raise AmbiguousNote()
    scale,positions=authority(policies,issuer,day)
    return scale,sorted({*cover,*positions,chapter[0],item[0]})


def note_refs(series,label,scope,day):
    """Tie both note endpoints and their components to the same primary-statement line."""
    from .direct_obligations_narrative import numeric
    note_index=series.index.component_shares
    start=f'{date.fromisoformat(day).year-1}-12-31'
    selected=[]
    refs=set()
    for when in (day,start):
        primary=series.formal_current(label,scope,when,'point','balance')
        notes=[f for f in series.index.by_topic[label] if f['key'] in ('合计','总计') and '#docx/t/' in f['source']
               and series.index.bound(f,scope,when,'point') and not f.get('axis')]
        if not primary or len(notes)!=1 or not notes[0].get('component_sources'):
            return None
        total=notes[0]
        if any(numeric(f)!=numeric(total) for f in primary):
            return None
        rel,coord=total['source'].split('#docx/t/')
        table,r,c=map(int,coord.split('/'))
        selected.append((rel,table,r,c,total))
        refs.update([total['source'],*total['component_sources']])
        for f in primary:
            refs.update([f['source'],*f['issuer_statement_evidence']])
    rel,idx,row,col,close=selected[0]
    if selected[1][:3]!=(rel,idx,row) or selected[1][3]==col:
        return None
    blocks=next((bb for path,bb in note_index.notes if path==rel),None)
    if not blocks:
        return None
    if scope!='consolidated':
        return None
    try:
        scale,positions=note_item_authority(blocks,idx,label,series.index.issuer,day)
        if scale!=UNIT_SCALE[close['unit']]:
            return None
        table=next(b for b in blocks if b['index']==idx)
        for _,_,r,c,entry in selected:
            refs.update([reference(rel,table,0,c,True),reference(rel,table,r,0)])
            for source_ref in entry['component_sources']:
                component_row=int(source_ref.rsplit('/',2)[1])
                refs.add(reference(rel,table,component_row,0))
        refs.update(f'{rel}#docx/p/{p}' for p in positions)
    except (AmbiguousNote,StopIteration):
        return None
    return sorted(refs)


def historical_blank(series,label,scope,absent,latest,denominator):
    """Locate the literal blank at the intersection of the line and the missing date."""
    latest_rows=series.cells(label,scope,latest,'point','balance')
    earlier_denominator=series.cells(denominator,scope,absent,'point','balance')
    if not latest_rows or not earlier_denominator:
        return None
    base=series.data['baseline_path']+'#docx/t/'
    blocks=series.index.component_shares.blocks
    refs=set()
    for top in latest_rows:
        if not top['source'].startswith(base):
            return None
        idx,row,_=map(int,top['source'][len(base):].split('/'))
        found=False
        for bottom in earlier_denominator:
            if not bottom['source'].startswith(base+str(idx)+'/'):
                continue
            _,den_row,den_physical=map(int,bottom['source'][len(base):].split('/'))
            table=blocks[idx]
            where=[c for c,v in enumerate(table['coords'][den_row]) if v==den_physical]
            if len(where)!=1 or where[0]>=len(table['rows'][row]) or compact(table['rows'][row][where[0]])!='':
                return None
            blank_col=table['coords'][row][where[0]]
            if blank_col is None:
                return None
            found=True
            refs.update([base+f'{idx}/{row}/{blank_col}',bottom['source'],*bottom['issuer_statement_evidence']])
        if not found:
            return None
    return sorted(refs) if refs else None


def current_pair(series,spec,scope_constraint):
    from .direct_obligations_narrative import numeric
    n=len(spec['amounts'])
    if (n<3 or len(spec['shares'])!=n or not hasattr(series.index,'component_shares')
            or not any(amount(v)==0 and amount(r)==0 for (v,_),r in zip(spec['amounts'],spec['shares']))):
        return None
    proofs=[]
    for scope in [scope_constraint] if scope_constraint else ['consolidated','parent']:
        days=sorted(p for s,p in series.pairs if s==scope)
        if len(days)!=n or any(series.pairs[scope,p]!=p for p in days[:-1]) or series.pairs[scope,days[-1]]==days[-1]:
            continue
        absent,latest=days[0],days[-1]
        label,den=spec['label'],spec['denominator']
        if series.cells(label,scope,absent,'point','balance'):
            continue
        blank=historical_blank(series,label,scope,absent,latest,den)
        if not blank:
            continue
        for ordered in (days,list(reversed(days))):
            metadata=[]
            for p,(printed,unit),rate in zip(ordered,spec['amounts'],spec['shares']):
                if p==absent:
                    if amount(printed)!=0 or amount(rate)!=0:
                        break
                    metadata.append(dict(period=p,numerator_sources=[],denominator_sources=[],scope_sources=blank))
                    continue
                top=series.cells(label,scope,p,'point','balance')
                bottom=series.cells(den,scope,p,'point','balance')
                if (not top or not bottom or any(not agrees(numeric(f)/UNIT_SCALE[unit],printed) for f in top)
                        or any(numeric(d)<=0 or not agrees(numeric(f)*100/numeric(d),rate) for d in bottom for f in top)):
                    break
                metadata.append(dict(period=p,numerator_sources=sorted({f['source'] for f in top}),
                                     denominator_sources=sorted({f['source'] for f in bottom}),
                                     scope_sources=sorted({r for f in [*top,*bottom] for r in f['issuer_statement_evidence']})))
            if len(metadata)!=n:
                continue
            target=series.pairs[scope,latest]
            refs=note_refs(series,label,scope,target)
            if not refs:
                # Another legal scope matching all historical positions still
                # makes this paragraph ambiguous, even without its current note.
                proofs.append(None)
                continue
            updated=next(m for m in metadata if m['period']==latest)
            updated['scope_sources']=sorted({*updated['scope_sources'],*refs})
            proofs.append(dict(spec=spec,measure='share',scope_constraint=scope_constraint,scope=scope,topic='balance',
                               period=target,period_kind='point',periods=metadata,unprinted_period=absent))
    return proofs[0] if len(proofs)==1 else None


def printed_pair_slots(fields, clauses, issuer):
    """Bind the host's verified pair to the two consecutive clauses that actually print it."""
    from .direct_narrative_series import parse

    slots={}
    labels={field['series_proof']['spec'][key] for field in fields for key in ('label','denominator_label')}
    names=re.compile('|'.join(re.escape(label) for label in sorted(labels)))
    for left,right in zip(clauses,clauses[1:]):
        spec=parse(compact(left[0]),compact(right[0]),names,issuer)
        if not spec:
            continue
        for field in fields:
            proof=field['series_proof']
            if proof['spec']==spec:
                ratio=field.get('measure')=='share'
                position=right.start() if ratio else left.start()
                slots.setdefault(position,[]).append(field)
    return slots


def current_printed_slot(fields, sources, scope, window, explicit, values, previous):
    """Only the rolling position changes. The blank fixed-year cell never attests a zero."""
    from .direct_rolling_disclosures import formal_value
    from .direct_obligations import shown

    days,before,end=window
    candidates=[]
    for field in fields:
        proof=field['series_proof']
        ordered=[p['period'] for p in proof['periods']]
        if ((proof['scope'],proof['topic'],proof['period'])!=(scope,'balance',end)
                or sorted(ordered)!=days or len(values)!=len(ordered)
                or explicit and (ordered!=explicit[0] or explicit[1]!='point')):
            continue
        label=field['label']
        top=formal_value(sources,label,scope,end,True,'balance')
        if not top:
            continue
        value,refs=top
        refs=refs.union(field['anchor_sources'])
        sample,unit,start,stop=values[ordered.index(before)]
        if field.get('measure')=='share':
            if previous!=label or unit!='%':
                continue
            bottom=formal_value(sources,field['denominator'],scope,end,True,'balance')
            if not bottom or bottom[0]<=0:
                continue
            value=value*100/bottom[0]
            refs.update(bottom[1])
        elif unit in UNIT_SCALE:
            value/=UNIT_SCALE[unit]
        else:
            continue
        replacement=shown(dict(value=value,unit='元'),'元',sample)
        candidates.append((label,(start,stop,replacement),refs,None))
    return candidates[0] if len(candidates)==1 else None
