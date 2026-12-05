"""Reconcile a composite tax row and explicitly disclosed investment-income members."""
import re
from decimal import Decimal
from .direct_asset_note_disclosures import current_balances,opening
from .direct_component_note import AmbiguousNote,require
from .direct_financial_ratio_schedules import attached_basis,schedule_context
from .direct_narrative_series import agrees
from .direct_receivable_concentration import compatible_rounded_sum
from .direct_source_facts import UNIT_SCALE,amount,compact

TAX='应交税费'
SHORT='教育费附加'
COMPOSITE='教育费附加及地方教育费附加'
DASH={'','-','—','–','－'}


def tax_component(rows,source,current,prior,unit,controls,historic):
    labels=[compact(row[0]) for row in rows[1:]]
    require(labels[-1]=='合计' and len(labels)==len(set(labels)) and SHORT in labels and COMPOSITE not in labels
            and '地方教育费附加' not in labels and SHORT not in source)
    keys=[COMPOSITE if name==SHORT else name for name in labels]
    require(set(keys)==source.keys())
    scale=UNIT_SCALE[unit]
    for axis in (0,1):
        require(all(pair[axis] is not None for pair in source.values()))
        require(sum(source[key][axis] for key in keys[:-1])==source['合计'][axis]==controls[axis])
    require(all(agrees(source[key][1]/scale,row[prior]) for key,row in zip(keys,rows[1:])))
    old=[amount(row[current]) for row in rows[1:]]
    require(all(x is not None for x in old) and compatible_rounded_sum(old[:-1],old[-1])
            and agrees(historic/scale,rows[-1][current]))
    return source[COMPOSITE][0]


def tax_proof(sources,table,r,c,meta):
    from .direct_liability_notes import dates_of,note_groups,printed_rows,principal_history
    from .direct_note_schedule_rollforward import actual_sources,header_basis_safe
    from .direct_obligations import shown
    try:
        day=meta['period']; before=meta['old_period']; unit=meta['unit']
        dates=dates_of(table); near=schedule_context(sources,table)
        notes=list(attached_basis(sources,table,through_section=True))
        require(meta['scope']=='consolidated' and meta['period_kind']=='point' and meta['topic']==TAX
                and table.get('entity_section',{}).get('name') in (None,sources.issuer)
                and len([t for _,t in near if re.search(r'发行人(?:的)?应交税费(?:明细|构成)(?:情况)?表?$',t.replace(sources.issuer,'发行人'))])==1
                and dates.get(before)==c and day not in dates and opening(day) in dates and compact(table['rows'][r][0])==SHORT)
        require(header_basis_safe([table['rows'][0],*[ [line] for _,line in (*near,*notes)]],sources.issuer,'consolidated',unit))
        refs={sources.para(i) for i,_ in (*near,*notes)}
        actual,book=current_balances(sources,TAX,day); refs.update(book)
        rel,g,sections=note_groups(sources,TAX,day);refs.update(sections)
        printed=printed_rows(rel,g['summary'][0],refs)
        historic=principal_history(sources,TAX,before,refs)
        principal_history(sources,TAX,opening(day),refs,current_control=actual[1])
        value=tax_component(table['rows'],printed,c,dates[opening(day)],unit,actual,historic)
        for i in range(len(table['rows'])):
            refs.update(sources.cell(table,i,col) for col in (0,c,dates[opening(day)]))
        require(None not in refs)
        actual_sources(sources,refs)
        return tax_disclosure(value,unit,table['rows'][r],c),sorted(refs)
    except AmbiguousNote:
        return None


def tax_disclosure(value,unit,row,column):
    from .direct_obligations import shown
    cells=[COMPOSITE+'（本期合并列示）',*['原表未单列' for _ in row[1:]]]
    cells[column]=shown(dict(value=value,unit='元'),unit,row[column])
    return cells


def classification_heading(topic,row):
    if not row or any(compact(v) for v in row[1:]) or not compact(row[0]).endswith(':'):
        return False
    key=re.sub(r'^\([一二三四五六七八九十]+\)','',compact(row[0])).rstrip(':')
    return (topic=='income' and key in ('按经营持续性分类','按所有权归属分类') or
            topic=='balance' and key=='所有者权益(或股东权益)')


def exact_money(value,scale=1):
    return (value is not None and value>=0 and value*scale % Decimal('0.01')==0 and
            Decimal(1).scaleb(value.as_tuple().exponent)*scale<=Decimal('0.01'))


def intangible_proof(sources,table,r,c,meta):
    from .direct_closed_intangibles import proof
    return proof(sources,table,r,c,meta)


def primary_proof(sources,table,r,c,cols,meta):
    from .direct_closed_primary import proof
    return proof(sources,table,r,c,cols,meta)


def security_class(name):
    allowed={'信用','保证','抵押','质押'}
    name=compact(name)
    if not name.endswith('借款'):
        return None
    terms=[part.removesuffix('借款') for part in name.split('、')]
    if not set(terms)<=allowed or len(terms)!=len(set(terms)):
        return None
    return tuple(sorted(terms))


def loan_component(rows,source,current,prior,unit,controls,historic):
    row_keys=[security_class(row[0]) for row in rows[1:-1]]
    keys=[security_class(name) for name in source if name!='合计']
    require(len(keys)==len(set(keys)) and None not in keys and None not in row_keys
            and len(row_keys)==len(set(row_keys)) and set(keys)==set(row_keys))
    amounts={security_class(k):list(pair) for k,pair in source.items() if k!='合计'}
    for axis in (0,1):
        require(all(exact_money(v[axis]) for v in amounts.values() if v[axis] is not None))
        total=source['合计'][axis]
        require(exact_money(total) and total==controls[axis] and total==sum(v[axis] for v in amounts.values() if v[axis] is not None))
        missing=[key for key,v in amounts.items() if v[axis] is None]
        require(len(missing)<=1)
        if missing:
            amounts[missing[0]][axis]=Decimal(0)
    require(all(agrees(amounts[key][1]/UNIT_SCALE[unit],row[prior]) for key,row in zip(row_keys,rows[1:-1])))
    former=[amount(row[current]) for row in rows[1:]]
    require(all(v is not None for v in former) and compatible_rounded_sum(former[:-1],former[-1])
            and agrees(historic/UNIT_SCALE[unit],rows[-1][current]))
    return amounts


def loan_proof(sources,table,r,c,meta):
    from .direct_liability_notes import dates_of,note_groups,printed_rows,principal_history
    from .direct_note_schedule_rollforward import actual_sources,header_basis_safe
    from .direct_obligations import shown
    try:
        day=meta['period']; before=meta['old_period']; unit=meta['unit'];topic='长期借款'
        dates=dates_of(table); near=schedule_context(sources,table)
        notes=list(attached_basis(sources,table,through_section=True))
        require(meta['scope']=='consolidated' and meta['period_kind']=='point' and meta['topic']==topic
                and table.get('entity_section',{}).get('name') in (None,sources.issuer)
                and len([t for _,t in near if '发行人' in t.replace(sources.issuer,'发行人') and
                         re.search(r'长期借款分类(?:情况|明细)?表?$',t)])==1 and
                dates.get(before)==c and day not in dates and opening(day) in dates)
        require(header_basis_safe([table['rows'][0],*[[s] for _,s in (*near,*notes)]],sources.issuer,'consolidated',unit))
        refs={sources.para(i) for i,_ in (*near,*notes)}
        act,book=current_balances(sources,topic,day);refs.update(book)
        rel,g,refs0=note_groups(sources,topic,day);refs.update(refs0)
        chunks=g['summary'][0]
        require(all(scale==1 for _,scale,_ in chunks))
        printed=printed_rows(rel,chunks,refs); old=principal_history(sources,topic,before,refs)
        principal_history(sources,topic,opening(day),refs,current_control=act[1])
        values=loan_component(table['rows'],printed,c,dates[opening(day)],unit,act,old)
        for i in range(len(table['rows'])):
            refs.update(sources.cell(table,i,col) for col in (0,c,dates[opening(day)]))
        require(None not in refs);actual_sources(sources,refs)
        return shown(dict(value=values[security_class(table['rows'][r][0])][0],unit='元'),unit,table['rows'][r][c]),sorted(refs)
    except AmbiguousNote:
        return None


def investment_rows(table,first,dates,before,end,unit,members):
    from .direct_obligations import shown
    rows=table['rows']; c=dates[before]['amount']; labels=[compact(row[0]) for row in rows[first:-1]]
    require(table.get('simple',True) and first==1 and end not in dates and all(set(cols)=={'amount'} for cols in dates.values())
            and len(dates)==len(rows[0])-1 and all(len(row)==len(rows[0]) for row in rows)
            and len(labels)==len(set(labels)) and set(labels)<=members.keys())
    for fields in dates.values():
        col=fields['amount']; raw=[row[col] for row in rows[first:-1]]
        nums=[amount(v) for v in raw if compact(v) not in DASH]
        total=amount(rows[-1][col])
        require(nums and all(v is not None for v in nums) and total is not None and compatible_rounded_sum(nums,total))
    added=[]
    for label,value in members.items():
        if label in labels or value in (None,0):
            continue
        # A newly printed investment class is a separate line; the earlier
        # annuals cannot be filled using the note's prior interim period.
        require(len(label)<=75 and '收益' in label and not re.search('小计|合计|其中|[=<>]',label))
        new=[label,*['原表未单列' for _ in rows[0][1:]]]
        new[c]=shown(dict(value=value,unit='元'),unit,rows[-1][c])
        added.append(new)
    return added


def add_investment_rows(builder,sources,table,first,dates,before,end,unit,members,refs):
    from .direct_note_schedule_rollforward import actual_sources,header_basis_safe
    try:
        context=[*schedule_context(sources,table),*attached_basis(sources,table,through_section=True)]
        require(header_basis_safe([table['rows'][0],*[[s] for _,s in context]],sources.issuer,'consolidated',unit))
        proof=refs|{sources.para(i) for i,_ in context}
        actual_sources(sources,proof)
        new_rows=investment_rows(table,first,dates,before,end,unit,members)
        for r,row in enumerate(table['rows']):
            proof.update(sources.cell(table,r,c) for c in range(len(row)))
        require(None not in proof)
    except AmbiguousNote:
        return
    anchor=len(table['rows'])-2
    for cells in new_rows:
        builder.add('ready','missing_row',sources.cell(table,anchor,0).split('#',1)[1],table['rows'][anchor][0],
                    'verified_current_investment_income_member_missing',refs=sorted(proof),new=cells[0],op='insert_row',
                    extra=dict(row_label=cells[0],cells=cells,verified_note_added_row=True,period=end,old_period=before))
