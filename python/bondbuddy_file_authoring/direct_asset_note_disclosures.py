"""Reconcile dated restricted-asset schedules and land carrying-value disclosures."""
import re
from datetime import date

from . import direct_carrying_component as carrying
from . import direct_restricted_assets as restrictions
from .direct_component_note import AmbiguousNote, reference, require
from .direct_narrative_series import agrees
from .direct_obligations_narrative import MONEY, TARGET, disclosure_text, field_lookup, numeric
from .direct_source_facts import DATE, UNIT_SCALE, compact, label_key, periods


SUBJECT=r'(?:发行人|本集团)(?:的)?(?:合并(?:口径)?)?'
RESTRICTED=re.compile(SUBJECT+r'(?:及(?:其)?(?:下属|合并范围内的)?子公司)?受限(?:制)?资产(?:账面价值)?(?:为|是)')
LAND='土地使用权'
INTANGIBLE='无形资产'
LAND_AMOUNT=re.compile(SUBJECT+r'无形资产中土地使用权(?:的)?账面价值(?:为|是)')
LAND_MIX=re.compile(SUBJECT+r'无形资产主要由(?P<classes>[\u3400-\u9fff、]+?)构成,其中土地使用权占(?:全部)?无形资产(?:的)?')
SUBCLASS=re.compile(r'[,，]\s*(?P<tail>其中(?P<name>划拨地|划拨土地)(?:的)?账面价值(?:为|是))')
RATE=re.compile(r'(\d+(?:\.\d+)?)\s*[%％]')


def opening(end):
    return f'{date.fromisoformat(end).year-1}-12-31'


def current_balances(sources,label,end):
    cells=[sources.principal(label,d) for d in (end,opening(end))]
    require(all(cells))
    refs=sources.book_headers(cells,end)
    require(refs)
    return list(map(numeric,cells)),set(refs)


def restricted_proof(sources,before,end):
    balances,refs=current_balances(sources,'货币资金',end)
    old,old_refs=restrictions.historical_cash(sources,before,whole_table=True)
    new,new_refs=restrictions.note_amount(sources,end,*balances,whole_table=True)
    return old,new,{*refs,*old_refs,*new_refs,TARGET}


def bind_tables(builder):
    from .direct_obligations import relabel, shown
    sources=builder.facts.component_shares
    sources.restricted_schedules={}
    titles=[b for b in sources.blocks.values() if 'text' in b
            and restrictions.HISTORY_TITLE.fullmatch(compact(b['text']).replace(sources.issuer,'发行人'))]
    for block in titles:
        day=periods(block['text'])
        if len(day)!=1:
            continue
        before=day[0][0]
        end=sources.series.pairs.get(('consolidated',before))
        if not end or end==before or before in sources.restricted_schedules:
            continue
        try:
            old,new,refs=restricted_proof(sources,before,end)
        except AmbiguousNote:
            continue
        # A pledged loan amount or a restricted balance may differ from the
        # book value of the pledged property, even when the cash rows agree.
        if old['basis']!='期末账面价值' or new['basis']!='期末账面价值':
            builder.limits.append(dict(location=f'docx/p/{old["caption"]}',reason='restricted_carrying_basis_unverified',
                                       original_basis=old['basis'],current_basis=new['basis'],old_period=before,
                                       period=end,evidence=sorted(refs)))
            continue
        rolled=set()
        sources.restricted_schedules[before]=(old,new,refs,rolled)
        table=old['table']
        caption=old['caption']
        old_caption=sources.blocks[caption]['text']
        table_loc=f'docx/t/{table["index"]}'
        if ({name:row['reason'] for name,row in old['rows'].items()}
                !={name:row['reason'] for name,row in new['rows'].items()}):
            builder.limits.append(dict(location=table_loc,reason='restricted_schedule_categories_or_reasons_changed',
                                       old_period=before,period=end,evidence=sorted(refs)))
            continue
        staged=[('period_header',f'docx/p/{caption}',old_caption,relabel(old_caption,before,end,'point'))]
        for lhs,rhs in [*((row,new['rows'][name]) for name,row in old['rows'].items()),(old['total'],new['total'])]:
            r,c=lhs['row'],old['column']
            sample=table['rows'][r][c]
            loc=reference(sources.base,table,r,c).split('#',1)[1]
            value=shown(dict(value=rhs['value'],unit='元'),old['unit'],sample)
            staged.append(('table_cell',loc,sample,value))
        printed_by_location={loc:printed for _,loc,printed,_ in staged}
        occupied=[x for x in builder.obligations if x['location'] in printed_by_location]
        # A generic "period-end" header cannot choose its year. Its provisional
        # retained cells can be replaced only after the external caption, all
        # categories, total, reasons and independent cash controls reconcile.
        if (any(x['reason']!='historic_column_preserved' or not x.get('retain_verified')
                or x['old']!=x.get('expected') or x['old']!=printed_by_location[x['location']] for x in occupied)
                or any(op['location'] in printed_by_location for op in builder.operations)):
            builder.limits.append(dict(location=table_loc,reason='restricted_schedule_has_existing_obligation',
                                       old_period=before,period=end,evidence=sorted(refs)))
            continue
        replaced={x['id'] for x in occupied}
        builder.obligations[:]=[x for x in builder.obligations if x['id'] not in replaced]
        for kind,loc,printed,value in staged:
            builder.add('unchanged' if printed==value else 'ready',kind,loc,printed,'published_restricted_asset_schedule',
                        refs=sorted(refs),new=value,extra=dict(statement_schedule='受限资产'))
        rolled.update(old['introductions'])


def carrying_proof(sources,before,end):
    cache=sources.__dict__.setdefault('land_carrying_balances',{})
    if (before,end) not in cache:
        old=sources.principal(INTANGIBLE,before,True)
        require(old)
        old_statement=sources.historical_statement_refs(old)
        require(old_statement)
        current,sheet=current_balances(sources,INTANGIBLE,end)
        previous,original_total,old_refs=carrying.historical(sources,INTANGIBLE,LAND,before)
        amounts,totals,new_refs=carrying.note_values(sources,INTANGIBLE,LAND,end)
        require(original_total==numeric(old) and totals==current and totals[0]>0 and original_total>0)
        cache[before,end]=(previous,original_total,amounts[0],totals[0],old_refs,new_refs,
                           {*sheet,*old_statement,*old_refs,*new_refs,TARGET})
    return cache[before,end]


def net_classes(rel,blocks,refs):
    """Read the proved net section across tables, excluding unrelated schedules."""
    tables={int(ref.split('#docx/t/')[1].split('/')[0]) for ref in refs if ref.startswith(rel+'#docx/t/')}
    in_net=False
    result=set()
    for b in blocks:
        if b['index'] not in tables:
            continue
        for r,row in enumerate(b['rows'][1:],1):
            label=label_key(row[0])
            section=next((k for k,p in carrying.HEADINGS.items() if p.fullmatch(label)),None)
            if section:
                in_net=section=='net'
            elif in_net and reference(rel,b,r,0) in refs:
                result.add(label)
    return result


def subclass_disclosure(builder,block,local_items,child,child_value,rate,end,refs):
    loc=f'docx/p/{block["index"]}'
    anchor=builder.facts.component_shares.base+'#'+loc
    slot=dict(label=INTANGIBLE+'中'+child+'账面价值',scope='consolidated',period=end,period_kind='point',topic='balance',
              display_unit=child_value[2],precision_example=child_value[1],anchor_sources=[anchor])
    fields=[slot,dict(slot,display_unit='%',precision_example=rate[1],measure='share',denominator='资产总计',denominator_label='总资产')]
    bindings,gaps=[],[]
    for field in fields:
        bound,gap=field_lookup(builder.facts,field)
        if bound:
            bindings.append(bound)
        else:
            gaps.append(gap)
    superseded=set()
    for item in local_items:
        if item['reason']=='current_facts_at_historical_anchor':
            old_gaps=item.get('documentary_gaps',[])
            unmatched=[g for g in old_gaps if g['label']!=LAND or g.get('measure') or g['period']!=end or g['scope']!='consolidated']
            if len(unmatched)!=len(old_gaps):
                superseded.add(item['id'])
                gaps.extend(unmatched)
                bindings.extend(item['fact_bindings'])
        elif item['reason']=='narrative_business_binding_unverified' and item.get('business_questions'):
            # Only supersede a review if every field is the very same proved-or-disclosed subclaim.
            if (set(item.get('unbound_fields',{}))=={'总资产'} and all(q['reason']=='ratio_or_change_not_bound' and
                    q['measure']=='其中'+child+'账面价值占总资产的比例' and q['periods']==[end] for q in item['business_questions'])):
                superseded.add(item['id'])
    builder.obligations[:]=[x for x in builder.obligations if x['id'] not in superseded]
    builder.groups[:]=[x for x in builder.groups if x['id'] not in superseded]
    builder.operations[:]=[x for x in builder.operations if x['obligation_id'] not in superseded]
    builder.limits[:]=[x for x in builder.limits if x.get('obligation_id') not in superseded]
    evidence={*refs,anchor,*(r for g in gaps for r in g['evidence']),
              *(r for b in bindings for r in [*b['sources'],*b['anchor_sources'],*b.get('statement_refs',[])])}
    text=disclosure_text(bindings,gaps)
    builder.add('ready','narrative',loc,block['text'],'asset_subclass_at_historical_anchor',refs=sorted(evidence),
                new=text,op='insert_after',extra=dict(issuer=builder.facts.issuer,fact_bindings=bindings,
                    documentary_gaps=gaps,suggested_insert=text))
    for gap in gaps:
        builder.limits.append(dict(location=loc,obligation_id=builder.obligations[-1]['id'],**gap))


def edits(builder,block,local_items):
    from .direct_obligations import percentage,relabel,shown
    raw=block['text']
    if not any(w in raw for w in ('受限资产','受限制资产',LAND)):
        return [],set()
    day=DATE.search(raw)
    if not day or not re.fullmatch(r'(?:\d+[、.])?(?:截至|截止至|截止)',compact(raw[:day.start()])):
        return [],set()
    stamp=periods(day[0])
    if len(stamp)!=1 or stamp[0][1]!='point':
        return [],set()
    before=stamp[0][0]
    sources=builder.facts.component_shares
    end=sources.series.pairs.get(('consolidated',before))
    if not end or end==before or block.get('entity_section',{}).get('name') not in (None,sources.issuer):
        return [],set()
    qualifier='按截至'+day[0]+'的原披露，'
    changes=[(*day.span(),relabel(day[0],before,end,'point'))]
    tail=raw[day.end():]
    money=MONEY.search(tail)
    rate=RATE.search(tail)
    first=money or rate
    if not first:
        return [],set()
    subject=compact(tail[:first.start()]).removeprefix(',').replace(sources.issuer,'发行人')
    offset=day.end()
    if not sources.scope_refs and '合并' not in subject and '及下属子公司' not in subject:
        return [],set()
    refs={sources.para(block['index']),*sources.scope_refs}
    try:
        if money and RESTRICTED.fullmatch(subject):
            proof=getattr(sources,'restricted_schedules',{}).get(before)
            require(proof)
            old,new,evidence,rolled=proof
            previous,latest=old['total']['value'],new['total']['value']
            boundary=money.end()
            remaining=tail[boundary:]
            qual=re.match(r'[,，]\s*(?P<label>主要为|具体情况如下)',remaining)
            if qual:
                if qual['label']!='具体情况如下' or block['index'] not in rolled:
                    pos=offset+boundary+qual.start('label')
                    changes.append((pos,pos,qualifier))
            else:
                require(not remaining.strip('。:： '))
            following=re.match(r'[^。]*。\s*(?P<next>此外[，,]\s*发行人存在融资租赁物受限)',remaining)
            if following:
                pos=offset+boundary+following.start('next')
                changes.append((pos,pos,qualifier))
        elif money and LAND_AMOUNT.fullmatch(subject):
            child=SUBCLASS.match(tail,money.end())
            require(child)
            child_value=MONEY.match(tail,child.end())
            require(child_value and rate and re.fullmatch(r',占(?:发行人)?总资产(?:的)?',compact(tail[child_value.end():rate.start()])))
            previous,_,latest,_,_,_,evidence=carrying_proof(sources,before,end)
            require(agrees(previous/UNIT_SCALE[money[2]],money[1]))
            pos=offset+child.start('tail')
            changes.append((pos,pos,qualifier))
            subclass_disclosure(builder,block,local_items,child['name'],child_value,rate,end,evidence)
        elif not money and rate and (mix:=LAND_MIX.fullmatch(subject)):
            require(not tail[rate.end():].strip('。 '))
            values=carrying_proof(sources,before,end)
            previous,original_total,latest,current_total,old_refs,new_refs,evidence=values
            classes=re.split('[、及和与]',mix['classes'])
            require(len(set(classes))==len(classes) and len(classes)>=2 and LAND in classes)
            require(net_classes(sources.base,sources.blocks.values(),old_refs)==set(classes))
            note_classes=[net_classes(rel,blocks,new_refs) for rel,blocks in sources.notes]
            require([v for v in note_classes if v]==[set(classes)])
            require(agrees(previous*100/original_total,rate[1]))
            changes.append((offset+rate.start(1),offset+rate.end(1),percentage(latest,current_total,rate[1])))
            return changes,refs|evidence
        else:
            return [],set()
        require(agrees(previous/UNIT_SCALE[money[2]],money[1]))
        value=shown(dict(value=latest,unit='元'),money[2],money[1])
        changes.append((offset+money.start(1),offset+money.end(1),value))
        return changes,refs|evidence
    except AmbiguousNote:
        return [],set()
