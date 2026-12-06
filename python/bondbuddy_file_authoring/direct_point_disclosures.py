"""Update a dated assertion at its printed position after rechecking both reporting periods."""
import re

from . import direct_narrative_aggregate as aggregate
from . import direct_other_receivable_disclosures as aged
from . import direct_restricted_assets as restricted
from .direct_narrative_series import agrees
from .direct_obligations_narrative import MONEY, TARGET
from .direct_source_facts import DATE, UNIT_SCALE, compact, periods, scopes


REASON = 'in_place_dated_balance_disclosure'
DAY = r'(?:截至|截止至|截止|于)?'
SUBJECT = r'(?:发行人|本公司|本集团|公司)(?:的)?(?:合并(?:口径)?|母公司(?:口径)?)?'
ACCOUNT = re.compile(r'^'+SUBJECT+r'(?P<label>[\u3400-\u9fff]{2,30}?)(?:账面价值|余额|金额|总额)(?:分别)?(?:为|是)$')
NUMBERED = re.compile(r'^(?:\d+[、.]\s*)?')
HISTORICAL_TAIL = re.compile(r'[,，]\s*(?:主要[为是]|发行人.{0,12}主要[为是])')


def new_money(series, label, scope, before, after, sample):
    """A primary statement total cannot stand in for a component of that account."""
    from .direct_obligations import shown
    old = aggregate.operand(series.cells(label, scope, before, 'point', 'balance'))
    new = aggregate.operand(series.formal_current(label, scope, after, 'point', 'balance'))
    if not old or not new or not agrees(old[0]/UNIT_SCALE[sample[2]], sample[1]):
        return None
    return shown(dict(value=new[0], unit='元'), sample[2], sample[1]), [*old[1], *new[1]]


def dated_amounts(series, phrase, issuer, scope):
    """Parse only a complete issuer assertion, including every explicit date in an ordered list."""
    from .direct_obligations import relabel
    dates = list(DATE.finditer(phrase))
    money = list(MONEY.finditer(phrase))
    if not dates or len(dates)!=len(money):
        return None
    head = compact(phrase[:dates[0].start()])
    if not re.fullmatch(DAY, head):
        return None
    if any(not re.fullmatch('[、,和及与]', compact(phrase[a.end():b.start()])) for a,b in zip(dates, dates[1:])):
        return None
    if any(not re.fullmatch('[、,和及与]', compact(phrase[a.end():b.start()])) for a,b in zip(money, money[1:])):
        return None
    intro = compact(phrase[dates[-1].end():money[0].start()]).removeprefix(',').replace(issuer,'发行人')
    field = ACCOUNT.fullmatch(intro)
    if not field or ('分别' in intro)!=(len(money)>1):
        return None
    tail = phrase[money[-1].end():]
    if tail.strip() and (len(money)==1 or not HISTORICAL_TAIL.match(tail)):
        return None
    witnesses, changes, days = set(), [], []
    for day,sample in zip(dates,money):
        stamp = periods(day[0])
        if len(stamp)!=1 or stamp[0][1]!='point':
            return None
        before = stamp[0][0]
        after = series.pairs.get((scope,before))
        if not after or before in days:
            return None
        days.append(before)
        if after==before:
            cells=series.cells(field['label'],scope,before,'point','balance')
            # A printed historical statement and a higher-precision comparative
            # can both prove the same unchanged amount at the prospectus's precision.
            if not cells or not all(agrees(aggregate.numeric(f)/UNIT_SCALE[sample[2]],sample[1]) for f in cells):
                return None
            witnesses.update(r for f in cells for r in [f['source'],*f['issuer_statement_evidence']])
        else:
            proof = new_money(series, field['label'], scope, before, after, sample)
            if not proof or changes:
                return None
            changes = [(*day.span(),relabel(day[0],before,after,'point')), (*sample.span(1),proof[0])]
            witnesses.update(proof[1])
            bound=dict(label=field['label'],denominator=None,scope=scope,period=after,period_kind='point',
                       topic='balance',unit=sample[2],printed=sample[1],span=changes[-1],sources=set(proof[1]))
    if not changes or (len(days)>1 and days not in (sorted(days),sorted(days,reverse=True))):
        return None
    if tail.strip():
        if re.search(r'\d|若|承诺|应当|不得',tail):
            return None
        # Qualitative information still describes the historical window.
        original_cutoff = next(day[0] for day in dates if periods(day[0])[0][0]==max(days))
        pos=money[-1].end()+1
        changes.append((pos,pos,'按截至'+original_cutoff+'的原披露，'))
    return changes, witnesses, bound


def matched_values(phrase, values, before, after):
    from .direct_obligations import relabel
    dates = list(DATE.finditer(phrase))
    amounts = list(MONEY.finditer(phrase))
    if len(dates)!=1 or [(d,k) for d,k,_ in periods(dates[0][0])]!=[(before,'point')] or len(amounts)!=len(values):
        return None
    changes = [(*dates[0].span(),relabel(dates[0][0],before,after,'point'))]
    for old,value in zip(amounts,values):
        target=MONEY.fullmatch(value)
        if not target or target[2]!=old[2]:
            return None
        changes.append((*old.span(1),target[1]))
    return changes


def aggregate_changes(series, phrase, claim):
    spec=claim['spec']
    values=[]
    matches=list(MONEY.finditer(phrase))
    rates=list(re.finditer(r'([-−]?\d+(?:\.\d+)?)\s*[%％]',phrase))
    if spec['mode']=='individual':
        if matches or [compact(r[1]) for r in rates]!=spec['rates'] or len(rates)!=len(claim['values']):
            return None
        dates=matched_values(phrase,[],spec['period'],claim['period'])
        if dates:
            return dates+[(*r.span(1),value) for r,value in zip(rates,claim['values'])]
        return None
    if len(matches)!=len(spec['labels']) or len(rates)!=1 or compact(rates[0][1])!=spec['rates'][0]:
        return None
    for sample,label in zip(matches,spec['labels']):
        proof=new_money(series,label,claim['scope'],spec['period'],claim['period'],sample)
        if not proof:
            return None
        values.append(proof[0]+sample[2])
    changes=matched_values(phrase,values,spec['period'],claim['period'])
    if changes:
        changes.append((*rates[0].span(1),claim['values'][0]))
    return changes


def bind(builder, block, local_items, *, allow_ratio_cells=True):
    from . import direct_asset_note_disclosures, direct_rolling_disclosures
    old=block['text']
    sources=builder.facts.component_shares
    ratio_cells=[]
    flow_fields=[]
    period_qualifiers=[]
    point_fields=[]
    consumed_deduction=None
    section=block.get('entity_section')
    if not old or section and section['name']!=sources.issuer:
        return
    inception_gaps={}
    rolled,roll_refs=direct_rolling_disclosures.edits(builder,block,ratio_cells if allow_ratio_cells else None,
                                                       flow_fields,inception_gaps,period_qualifiers)
    for (business,end),evidence in inception_gaps.items():
        from .direct_relationship_disclosures import attached_disclosure
        text=(f'{business}的开办年份已有更正或撤回说明。原段沿用历史期间和金额，'
              f'截至{end}的可比期间及该段收入的归属仍待经营台账核实。')
        loc=f'docx/p/{block["index"]}'
        siblings=[op['new'] for op in builder.operations if op['location']==loc and op['kind']=='insert_after']
        existing=attached_disclosure(sources,siblings,block,text)
        at=existing or block
        builder.add('unchanged' if existing else 'ready','retained_reporting_series',f'docx/p/{at["index"]}',
                    at['text'],'withdrawn_segment_inception',refs=sorted(evidence|{sources.para(at['index'])}),
                    new=text,op='insert_after',extra=dict(row_label=business,period=end,disclosed_gap=True,gap_summary=text))
    carrying_cells=set()
    note_edits,note_refs=direct_asset_note_disclosures.edits(builder,block,local_items,carrying_value_cells=carrying_cells)
    found={item['reason']:item for item in local_items}
    aggregates={claim['sentence']:claim for claim in found.get(aggregate.REASON,{}).get('aggregate_claims',[])}
    individual=any(claim['spec']['mode']=='individual' for claim in aggregates.values())
    if not (rolled or note_edits or individual) and (not DATE.search(old) or not MONEY.search(old) or not local_items):
        return
    loc=f'docx/p/{block["index"]}'
    moved_shares=[]
    details=found.get('current_other_receivable_detail',{})
    is_aged=details.get('other_receivable_detail',{}).get('kind')=='aging_collections'
    aged_proof=(aged.prove(sources,old,loc,section) if is_aged else None)
    deduction=found.get('current_restricted_asset_deduction',{})
    refs={sources.base+'#'+loc,TARGET,*roll_refs,*note_refs}
    if section:
        refs.add(sources.base+'#docx/p/'+str(section['index']))
    edits=[]
    last_period=None
    for ordinal,(part,actual) in enumerate(aggregate.disclosure_sentences(sources,block)):
        # Absolute offsets are taken from the locked Word text, including whitespace throughout.
        if not part[1] or not actual:
            last_period=None
            continue
        numbering=NUMBERED.match(part[1]).end()
        phrase=part[1][numbering:]
        base=part.start()+numbering
        changes=None
        qualifier_day=None
        if ordinal in aggregates:
            changes=aggregate_changes(sources.series, phrase, aggregates[ordinal])
            if changes:
                refs.update(found[aggregate.REASON]['evidence'])
                if aggregates[ordinal]['spec']['mode']=='individual':
                    moved_shares.append(aggregates[ordinal])
        elif deduction and restricted.CLAIM.fullmatch(compact(phrase).replace(sources.issuer,'发行人')):
            d=deduction['restricted_assets']
            changes=matched_values(phrase,d['values'],d['before'],d['period'])
            if changes:
                refs.update(deduction['evidence'])
                consumed_deduction=deduction
        elif aged_proof:
            tail=HISTORICAL_TAIL.search(phrase)
            financial=phrase[:tail.start()] if tail else phrase
            if compact(part[1][:numbering]+financial).replace(sources.issuer,'发行人')==aged_proof['financial_clause']:
                changes=matched_values(financial,aged_proof['current_values'],aged_proof['summary']['before'],aged_proof['summary']['period'])
                if changes and tail:
                    old_day=DATE.search(financial)[0]
                    pos=tail.start()+1
                    changes.append((pos,pos,'按截至'+old_day+'的原披露，'))
            elif (compact(phrase).replace(sources.issuer,'发行人')==aged_proof['receipt_sentence']
                  and re.match('截至(?:报告期末|最近一期末)',phrase)):
                dated=DATE.search(old)
                if last_period and dated and periods(dated[0])[0][0]==aged_proof['summary']['before']:
                    changes=[(0,0,'按截至'+dated[0]+'的原披露，')]
            if changes:
                refs.update(details['evidence'])
        else:
            marked=scopes(phrase)
            declared=(builder.document_scope or {}).get('scope') or ('consolidated' if sources.scope_refs else None)
            scope=next(iter(marked)) if len(marked)==1 else declared if not marked else None
            simple=dated_amounts(sources.series,phrase,sources.issuer,scope) if scope else None
            if simple:
                changes,witnesses,field=simple
                point_fields.append(field)
                refs.update(witnesses)
                if not marked:
                    refs.update([builder.document_scope['source']] if builder.document_scope else sources.scope_refs)
        if changes:
            qualifier_day=next((phrase[a:b] for a,b,v in changes if DATE.fullmatch(phrase[a:b])),None)
        elif last_period and re.match(r'(?:其中|虽然目前|发行人[^。；;，,]{0,12}主要[为是]|截至(?:报告期末|最近一期末))',phrase):
            # Keep dependent claims under the old reporting period. A later
            # independent assertion, legal commitment or dated sentence ends it.
            from .direct_protection_plan import LEGAL_CLAUSE
            if not DATE.search(phrase) and not LEGAL_CLAUSE.search(phrase) and '承诺' not in phrase:
                changes=[(0,0,'按截至'+last_period+'的原披露，')]
                qualifier_day=last_period
        if changes:
            edits.extend((base+a,base+b,value) for a,b,value in changes)
        last_period=qualifier_day
    spans={}
    for a,b,value in [*edits,*rolled,*note_edits]:
        if (a,b) in spans:
            if spans[a,b]!=value:
                return
        else:
            if any(max(a,x)<min(b,y) or a==b and x<a<y or x==y and a<x<b for x,y in spans):
                return
            spans[a,b]=value
    share_period_only=False
    if not any(a<b and old[a:b]!=value for (a,b),value in spans.items()):
        # A separate reconciliation already dates these exact shares. When the current balance rounds to
        # the same text, the original paragraph needs no amendment solely to repeat that qualification.
        from .direct_obligations_narrative import dated
        for item in local_items:
            for gap in item.get('documentary_gaps',()) if item.get('historical_share_conflict') else ():
                field=gap.get('historical_share_field')
                if field and compact(old[field['start']:field['end']])==gap['historical_share_clause']:
                    at=field['start'],field['start']
                    if spans.get(at)=='按截至'+dated(field['before'],'point')+'的原报告期披露，':
                        del spans[at]
        inserted=[(a,b,value) for (a,b),value in spans.items() if old[a:b]!=value]
        share_period_only=bool(inserted) and all(a==b and (a,b,value) in rolled and value.endswith('的原报告期披露，')
                                                 and direct_rolling_disclosures.historical_percentage_clause(old[a:])
                                                 for a,b,value in inserted)
    if not spans:
        return
    new=old
    for (start,end),value in sorted(spans.items(),reverse=True):
        new=new[:start]+value+new[end:]
    note_fields=[dict(parent=f['note_parent'],label=f['label'],scope=f['scope'],period=f['period'],amount_refs=f['amount_refs'],
                      unit=f['unit'],start=f['span'][0],end=f['span'][1],value=f['span'][2])
                 for f in flow_fields if f.get('note_parent')]
    if new!=old:
        qualifiers=any(a==b for a,b in spans)
        other_spans=[]
        if ratio_cells:
            from .direct_ratio_prose_protection import projected
            atoms=[((f['start'],f['end'],f['value']),f['cell']) for f in ratio_cells]
            bare={a for a,_ in atoms}
            other=[(a,b,v) for (a,b),v in spans.items() if a<b and old[a:b]!=v and (a,b,v) not in bare]
            tables={tuple(map(int,f['cell'].split('/')[2::2])) for f in ratio_cells}
            table_rows=[(tid,sources.blocks[tid]['rows'],c) for tid,c in tables]
            companion={o['location']:o for o in builder.operations if o['kind']=='replace' and o['location'].startswith('docx/t/')}
            try:
                projected(old,other,table_rows,companion,atoms,sources.blocks,block['index'])
            except ValueError:
                # Preserve the ordinary amendment path when the co-edit has no table witness.
                return bind(builder,block,local_items,allow_ratio_cells=False)
            other_spans=[dict(start=a,end=b,value=v) for a,b,v in other]
        builder.add('ready','narrative',loc,old,REASON,refs=sorted(refs),new=new,
                    extra=dict(point_disclosure=True,historical_qualifiers=qualifiers,issuer=sources.issuer,documentary_gaps=[],
                               **({'individual_shares':moved_shares} if moved_shares else {}),
                               **({'carrying_value_cells':sorted(carrying_cells)} if carrying_cells else {}),
                               **({'restricted_assets':consumed_deduction['restricted_assets']} if consumed_deduction else {}),
                               **({'note_flow_fields':note_fields} if note_fields else {}),
                               **({'ratio_cells':ratio_cells,'other_spans':other_spans} if ratio_cells else {})))
        if qualifiers or ratio_cells:
            binding=dict(kind='historical_point_qualifiers' if qualifiers else 'verified_ratio_series',old=old,new=new)
            if any((start,end) in spans for start,end,_ in period_qualifiers):
                binding['kind']='note_period_narrative'
                builder.obligations[-1]['note_period_narrative']=True
            elif share_period_only:
                binding['kind']='retained_statement_share_period'
                builder.obligations[-1]['retained_statement_share_period']=True
            if ratio_cells:
                binding['ratio_cells']=ratio_cells
                binding['other_spans']=other_spans
            builder.operations[-1].update(host_authorized=True,field_binding=binding)
        if moved_shares:
            aggregate.consume_in_place(builder,found[aggregate.REASON],moved_shares)
    elif note_fields:
        builder.add('unchanged','narrative',loc,old,'current_note_flow_at_printed_value',refs=sorted(refs),new=old,
                    extra=dict(note_flow_fields=note_fields))
    if new!=old:
        flow_fields.extend(point_fields)
    if flow_fields or new!=old and consumed_deduction:
        # Every accepted span survived both the dated-window rollback and the overlap checks above.
        from .direct_flow_reconciliation import remove_duplicates
        remove_duplicates(builder,loc,old,flow_fields,local_items,consumed_deduction if new!=old else None)


def approved(physical, stored, op, baseline, actual):
    if physical and (physical.get('historical_qualifiers') or physical.get('ratio_cells')):
        fields=physical.get('ratio_cells')
        binding=dict(kind='historical_point_qualifiers' if physical.get('historical_qualifiers') else 'verified_ratio_series',
                     old=baseline,new=actual,**({'ratio_cells':fields,'other_spans':physical['other_spans']} if fields else {}))
        if physical.get('note_period_narrative'):
            binding['kind']='note_period_narrative'
        elif physical.get('retained_statement_share_period'):
            binding['kind']='retained_statement_share_period'
        if (not op or op.get('host_authorized') is not True or op.get('field_binding')!=binding or fields!=stored.get('ratio_cells')
                or physical.get('other_spans')!=stored.get('other_spans')):
            return False
    return bool(physical and physical.get('point_disclosure') and physical['reason']==REASON and op
                and stored.get('point_disclosure') is True and physical['issuer']==stored.get('issuer')
                and physical.get('individual_shares')==stored.get('individual_shares')
                and physical.get('note_flow_fields')==stored.get('note_flow_fields')
                and physical.get('restricted_assets')==stored.get('restricted_assets')
                and physical.get('note_period_narrative')==stored.get('note_period_narrative')
                and physical.get('retained_statement_share_period')==stored.get('retained_statement_share_period')
                and physical.get('historical_qualifiers')==stored.get('historical_qualifiers')
                and physical['old']==stored.get('old')==op.get('old')==baseline
                and physical['location']==stored.get('location')==op.get('location') and op.get('kind')=='replace'
                and physical['expected']==stored.get('expected')==op.get('new')==actual
                and set(physical['evidence'])==set(stored.get('evidence',()))==set(op.get('evidence',())))
