"""Reconcile current debt maturity and long-term payable detail without changing historical comparatives."""
import re
from decimal import Decimal
from . import direct_note_schedule_rollforward as schedule
from . import direct_receivable_concentration as ranked
from .direct_asset_note_disclosures import current_balances,opening
from .direct_component_note import AmbiguousNote,EMPTY,cent,cover_refs,reference,relevant_schedules,require
from .direct_narrative_series import agrees
from .direct_obligations_narrative import numeric
from .direct_source_facts import UNIT_SCALE,amount,compact,periods

DUE='一年内到期的非流动负债'
LONG='长期应付款'
LOAN='一年内到期的长期借款'
TOTAL='合计'
BORROWING=re.compile(r'(?:信用|保证|抵押|质押)(?:借款)?(?:、(?:信用|保证|抵押|质押)(?:借款)?)*')
COMPANY_LEASE=re.compile(r'.+(?:公司|厂|中心|集团|合作社)(?:(?:固定资产)?融资租赁)?')


def key(text):
    return compact(text).replace('－','-')


def dates_of(table):
    rows=table['rows']
    require(table['simple'] and len(rows)>=3 and compact(rows[0][0])=='项目' and
            all(len(row)==len(rows[0]) for row in rows) and key(rows[-1][0])==TOTAL)
    dates={}
    for col,text in enumerate(rows[0][1:],1):
        hits=periods(text)
        require(len(hits)==1 and hits[0][1]=='point' and hits[0][0] not in dates)
        dates[hits[0][0]]=col
    return dates


def note_groups(sources,topic,end,*,required_columns=('closing','opening')):
    from .direct_note_table_declarations import attached_declaration_lines,verified_marker_meanings
    found=[]
    for rel,blocks in sources.notes:
        covers=cover_refs(blocks,sources.issuer,end)
        if not covers:
            continue
        data=[];descriptors={}
        preceding=None
        for b in blocks:
            text=compact(b.get('text',''))
            if (topic==LONG and text=='长期应付款按性质列示' and preceding and
                    re.fullmatch(r'(?:\d+[、.]|\(\d+\))长期应付款',preceding[1])):
                descriptors[preceding[0]]=b['index']
                continue
            data.append(b)
            if text or b.get('rows'):
                preceding=b['index'],text
        groups=relevant_schedules(data,sources.issuer,topic,None,end,item_schedule='summary',
                                   classify=lambda title:'detail' if topic==LONG and title==LONG else None)
        for group in groups:
            require(len(group['summary'])==1 and len(group['detail'])==(1 if topic==LONG else 0))
            refs={f'{rel}#docx/p/{p}' for p in [*covers,*group['refs']]}
            if topic==LONG:
                used=[desc for heading,desc in descriptors.items() if heading in group['refs']]
                require(len(used)==1)
                refs.add(f'{rel}#docx/p/{used[0]}')
            if topic in (DUE,LONG):
                eligible={'closing','opening'}
                for parts in [*group['summary'],*group['detail']]:
                    for table,scale,_ in parts:
                        declarations=attached_declaration_lines(blocks,[table],sources.issuer,balance_columns=True)
                        refs.update(f'{rel}#docx/p/{p}' for p in declarations)
                        for column in tuple(eligible):
                            try:
                                verified_marker_meanings(declarations,sources.issuer,end,'point',scale,balance_column=column)
                            except AmbiguousNote:
                                eligible.remove(column)
                group['verified_columns']=eligible
                require(set(required_columns)<=group['verified_columns'])
            found.append((rel,group,refs))
    require(len(found)==1)
    return found[0]


def printed_rows(rel,parts,refs,closing_cells=None):
    head,scale,lines=ranked.schedule_rows(rel,parts,refs)
    require(len(head)==3 and head[0]=='项目')
    close=ranked.select_column(head,schedule.CLOSE.__contains__)
    prior=ranked.select_column(head,(schedule.OPEN|{'上年年末余额','上年末余额'}).__contains__)
    ranked.cite(rel,parts,lines,[0,close,prior],refs)
    rows={}
    for table,r,raw in lines:
        label=key(raw[0])
        require(label and label not in rows)
        pair=[]
        for c in (close,prior):
            v=amount(raw[c])
            require(v is not None and v>=0 or compact(raw[c]) in EMPTY)
            pair.append(v*scale if v is not None else None)
        rows[label]=pair
        if closing_cells is not None:
            closing_cells[label]=reference(rel,table,r,close)
    require(list(rows)[-1]==TOTAL and all(v is not None for v in rows[TOTAL]))
    return rows


def hierarchy(rows):
    parents=[];children=[]
    active=False
    for label in rows:
        if label==TOTAL:
            break
        if label.startswith('一年内到期的') or label=='应付利息':
            active=label==LOAN
            parents.append(label)
            continue
        child=label.removeprefix('其中:')
        require(active and child.endswith('借款') and BORROWING.fullmatch(child) and
                (bool(children) or child!=label))
        children.append(child)
    require(LOAN in parents and len(parents)>=2 and len(children)==len(set(children)) and children)
    return parents,children


def sum_published(values):
    entries=[v for v in values if v is not None]
    require(entries)
    return sum(entries)


def same_printed(wanted,text,unit):
    return wanted is not None and agrees(wanted/UNIT_SCALE[unit],text)


def principal_history(sources,topic,day,refs,current_control=None):
    cell=sources.principal(topic,day,True)
    require(cell)
    evidence=sources.historical_statement_refs(cell)
    require(evidence)
    refs.update(evidence)
    if current_control is not None:
        require(agrees(current_control/UNIT_SCALE[cell['unit']],cell['value']))
    return numeric(cell)


def due_values(sources,table,unit,refs,dates,before,end,*,prove_contract_classes=False,period=None):
    old=[key(r[0]) for r in table['rows'][1:]]
    require(len(old)==len(set(old)))
    old_parents,old_children=hierarchy(old)
    rel,g,provenance=note_groups(sources,DUE,end,required_columns=())
    refs.update(provenance)
    closing_ok='closing' in g['verified_columns']
    opening_ok='opening' in g['verified_columns']
    positions={}
    published=printed_rows(rel,g['summary'][0],refs,positions)
    parents,children=hierarchy(published)
    require(set(parents)<=set(old_parents) and set(children)<=set(old_children))
    normalized=lambda name:name.removeprefix('其中:')
    values={normalized(k):v for k,v in published.items()}
    require(len(values)==len(published))
    balances,book=current_balances(sources,DUE,end)
    refs.update(book)
    old_control=principal_history(sources,DUE,before,refs)
    principal_history(sources,DUE,opening(end),refs,current_control=balances[1])
    for i,(control,eligible) in enumerate(zip(balances,(closing_ok,opening_ok))):
        if not eligible:
            continue
        require(sum_published(values[k][i] for k in children)==values[LOAN][i])
        require(cent(sum_published(values[k][i] for k in parents))==cent(control))
    if closing_ok:
        require(cent(values[TOTAL][0])==cent(balances[0]))
    rows=table['rows']; c=dates[before]; prev=dates[opening(end)]
    raw={normalized(key(row[0])):row for row in rows[1:]}
    require(len(raw)==len(old) and same_printed(old_control,raw[TOTAL][c],unit))
    for col in (c,prev):
        require(all(amount(row[col]) is not None and amount(row[col])>=0 or compact(row[col]) in EMPTY for row in raw.values()))
        group=[amount(raw[k][col]) for k in old_children if amount(raw[k][col]) is not None]
        loan=amount(raw[LOAN][col])
        require(group and loan is not None and ranked.compatible_rounded_sum(group,loan))
    former=[amount(raw[k][c]) for k in old_parents if amount(raw[k][c]) is not None]
    require(ranked.compatible_rounded_sum(former,amount(raw[TOTAL][c])))
    if opening_ok:
        for name,row in raw.items():
            prior=values.get(name,[None,None])[1]
            require(same_printed(prior,row[prev],unit) if prior is not None else compact(row[prev]) in EMPTY)
    schedule.actual_sources(sources,refs)
    difference=None
    from .direct_closed_statement_details import exact_money
    absent=[k for k in children if values[k][0] is None]
    if (closing_ok and opening_ok and len(absent)==1 and values[absent[0]][1] is not None
            and all(scale==1 for _,scale,_ in g['summary'][0])
            and all(exact_money(values[k][0]) for k in [LOAN,*children] if values[k][0] is not None)):
        values[absent[0]][0]=0
    missing=[k for k in old_children if k not in children]
    if closing_ok and prove_contract_classes and missing and all(scale==1 for _,scale,_ in g['summary'][0]):
        from .direct_closed_statement_details import security_class
        from .direct_debt_disclosures_source import loan_index
        try:
            formal,book_refs=current_balances(sources,'长期借款',end)
        except AmbiguousNote:
            formal,book_refs=None,set()
        notes=next(blocks for path,blocks in sources.notes if path==rel)
        loans=loan_index(notes,rel,sources.issuer,end,{'长期借款':(formal[0],list(book_refs))}) if formal else {'long':[],'verified':{'long':False}}
        contracts=loans['long']
        present={security_class(k):values[k][0] for k in children}
        if (loans['verified']['long'] and contracts and None not in present and len(present)==len(children)
                and all(v is not None and (v==0 or exact_money(v)) for v in present.values())
                and all(security_class(loan.get('category','')) in present for loan in contracts)
                and all(sum(loan.get('current',0) for loan in contracts if security_class(loan['category'])==k)==v
                        for k,v in present.items())):
            from .direct_debt_tenor import loan_headers
            contract_refs={*book_refs,*(ref for loan in contracts for ref in loan['evidence'])}
            schedule.actual_sources(sources,contract_refs,header_reader=loan_headers)
            for name in missing:
                token=security_class(name)
                if token and token not in present:
                    values[name]=[0,None]
            refs.update(contract_refs)
    if opening_ok and cent(values[TOTAL][1])!=cent(balances[1]):
        difference=dict(published_opening_total=str(cent(values[TOTAL][1])),statement_opening_total=str(cent(balances[1])),
                        parent_opening_total=str(cent(sum_published(values[k][1] for k in parents))))
    current={name:values.get(normalized(name),[None,None])[0] if closing_ok else None for name in old}
    current[TOTAL]=balances[0]
    if period is not None and closing_ok:
        cells={normalized(k):v for k,v in positions.items()}
        labels={normalized(k):k for k in published}
        loan_cells=[cells[k] for k in [LOAN,*children]]
        parent_cells=[cells[k] for k in [TOTAL,*parents]]
        for old_name in old:
            name=normalized(old_name)
            if name==TOTAL:
                continue
            if name in cells and period.printed(cells[name],labels[name]):
                current[old_name]=None
            elif name in children and name in absent:
                detail=name+'的期末余额为空白'
                if current[old_name]==0:
                    detail+='，按到期长期借款小计与其余借款类别的差额推得0.00元'
                if period.derived(loan_cells,detail):
                    current[old_name]=None
            elif name not in cells:
                if name in old_children:
                    detail=name+'在到期长期借款分类中未单列'
                    if current[old_name]==0:
                        detail+='，按逐笔长期借款合同与列示分类核对推得0.00元'
                    if period.derived(loan_cells,detail):
                        current[old_name]=None
                elif name in old_parents and period.columns.keys() & set(parent_cells):
                    from .direct_disclosure_status import OTHER_DUE,replacement
                    detail=name+'在到期负债明细中未单列'
                    if name==OTHER_DUE:
                        try:
                            replacement(sources,table,old.index(old_name)+1,c,DUE,end,before,refs,allow_undated_due=True)
                        except AmbiguousNote:
                            pass
                        else:
                            detail+='，按到期负债合计与各已列类别的差额推得0.00元'
                    period.derived(parent_cells,detail)
    return current,[],difference


def original_long_components(sources,before,end,refs):
    hits=[]
    for table in sources.blocks.values():
        if not table.get('rows'):
            continue
        try:
            topic,kind,unit,extra,_=schedule.historical_context(sources,table)
        except AmbiguousNote:
            continue
        if (topic,kind)!=(LONG,'liability_component'):
            continue
        cols=dates_of(table)
        days=(before,opening(end))
        require(all(day in cols for day in days))
        rows=table['rows']; keys=[key(row[0]) for row in rows[1:]]
        require(len(set(keys))==len(keys) and set(keys)=={LONG,'专项应付款',TOTAL})
        refs.update(extra)
        components=[]
        for day in days:
            col=cols[day]
            main=principal_history(sources,LONG,day,refs)
            v=[amount(row[col]) for row in rows[1:]]
            require(all(x is not None for x in v) and ranked.compatible_rounded_sum(v[:-1],v[-1]) and
                    same_printed(main,rows[-1][col],unit))
            refs.add(reference(sources.base,table,0,col,True))
            refs.update(reference(sources.base,table,r,c) for r in range(1,len(rows)) for c in (0,col))
            components.append(v[keys.index(LONG)]*UNIT_SCALE[unit])
        hits.append(components)
    require(len(hits)==1)
    return hits[0]


def lease_values(sources,table,unit,refs,dates,before,end,*,period=None):
    rel,g,proof=note_groups(sources,LONG,end)
    refs.update(proof)
    split=printed_rows(rel,g['summary'][0],refs)
    positions={}
    details=printed_rows(rel,g['detail'][0],refs,positions)
    balances,book=current_balances(sources,LONG,end)
    refs.update(book)
    require(set(split)=={LONG,'专项应付款',TOTAL} and all(v is not None for pair in split.values() for v in pair))
    for i,control in enumerate(balances):
        require(split[LONG][i]+split['专项应付款'][i]==split[TOTAL][i] and cent(split[TOTAL][i])==cent(control))
        require(sum_published(pair[i] for k,pair in details.items() if k!=TOTAL)==details[TOTAL][i]==split[LONG][i])
    require(all(COMPANY_LEASE.fullmatch(k) and k.endswith('融资租赁') for k in details if k!=TOTAL))
    previous=original_long_components(sources,before,end,refs)
    rows=table['rows']
    names=[key(row[0]) for row in rows[1:]]
    require(len(names)==len(set(names)) and all(COMPANY_LEASE.fullmatch(k) for k in names if k!=TOTAL))
    for old_amount,day in zip(previous,(before,opening(end))):
        col=dates[day];old=[amount(row[col]) for row in rows[1:]]
        require(all(v is not None and v>=0 or compact(row[col]) in EMPTY for v,row in zip(old,rows[1:])) and
                old[-1] is not None and ranked.compatible_rounded_sum([v for v in old[:-1] if v is not None],old[-1]) and
                same_printed(old_amount,rows[-1][col],unit))
    require(same_printed(details[TOTAL][1],rows[-1][dates[opening(end)]],unit))
    for name,row in zip(names,rows[1:]):
        if name in details and details[name][1] is not None:
            require(same_printed(details[name][1],row[dates[opening(end)]],unit))
    require(any(k in details for k in names if k!=TOTAL))
    schedule.actual_sources(sources,refs)
    values={k:details[k][0] if k in details else None for k in names}
    aliases={}
    covered=set(names)
    nearby=schedule.schedule_context(sources,table)
    if nearby:
        lead=sources.blocks.get(nearby[0][0]-1,{})
        if ('text' in lead and not lead.get('heading_level') and
                lead.get('entity_section',{}).get('name') in (None,sources.issuer)):
            nearby=[(lead['index'],compact(lead['text'])),*nearby]
    for r,name in enumerate(names,1):
        complete=name+'融资租赁'
        if not (name.endswith(('公司','集团')) and name not in details and complete in details and complete not in names
                and len([n for n in details if n.startswith(name)])==1 and details[complete][0] is not None
                and same_printed(details[complete][1],rows[r][dates[opening(end)]],unit)):
            continue
        # A nearby issuer sentence must identify this exact company's lease
        # within the same long-term-payables schedule, without an asset subset.
        hits=[i for i,s in nearby if '发行人长期应付款' in s.replace(sources.issuer,'发行人') and
              '固定资产融资租赁' not in s and not schedule.PROJECTED.search(s) and
              any(before in {d for d,_,_ in periods(clause)} and LONG in clause and
                  re.search(r'主要系[^。;]*'+re.escape(complete)+r'(?:增加|减少)(?:所致|导致)',clause)
                  for clause in re.split(r'[。；;]',s))]
        if hits:
            values[name]=details[complete][0]
            aliases[name]=complete
            covered.add(complete)
            refs.update(sources.para(i) for i in hits)
    added=[(k,v[0]) for k,v in details.items() if k not in covered and v[0] is not None]
    if period is not None:
        for name in names:
            source=aliases.get(name,name)
            if source in positions and period.printed(positions[source],'融资租赁款项合计' if name==TOTAL else source):
                values[name]=None
        added=[(k,v) for k,v in added if not period.printed(positions[k],k)]
    return values,added,None


def disclose_opening_difference(builder,sources,table,caption,end,difference,evidence,prior_loc):
    from .direct_obligations_narrative import dated
    from .direct_referenced_note_conflicts import RULE,formal_display,printed_margin,source_name
    from .direct_statement_schedules import statement_comparator_fact

    refs=set(evidence)
    try:
        rel,group,comparative_refs=note_groups(sources,DUE,end,required_columns=('opening',))
        refs.update(comparative_refs)
        parts=group['summary'][0]
        formal_fact=statement_comparator_fact(sources,DUE,end,'point',refs)
        reported,uncertainty=formal_display(sources,formal_fact)
        exact=amount(formal_fact['value'])*UNIT_SCALE[formal_fact['unit']]
        require(cent(exact)==Decimal(difference['statement_opening_total'])==
                Decimal(difference['parent_opening_total']))
        header,note_scale,lines=ranked.schedule_rows(rel,parts,refs)
        prior=ranked.select_column(header,(schedule.OPEN|{'上年年末余额','上年末余额'}).__contains__)
        last_row=lines[-1][-1]
        require(key(last_row[0])==TOTAL)
        printed=Decimal(difference['published_opening_total'])
        require(abs(reported-printed)>uncertainty+printed_margin(last_row[prior],note_scale))
    except AmbiguousNote:
        return
    builder.limits.append(dict(location=prior_loc,reason='due_opening_printed_total_conflicts_with_statement',
                               period=opening(end),evidence=sorted(refs),**difference))
    rules=[r for r in builder.knowledge if RULE.search(compact(r['text']))]
    if not rules:
        return
    formal=formal_fact['source'].split('#xlsx/')[0]
    when=dated(opening(end),'point')
    message=(f'{when}，发行人{DUE}的比较期金额存在差异。'
             f'合并资产负债表《{source_name(sources,formal)}》的年初余额为{reported:,.2f}元，'
             f'财务报表附注《{source_name(sources,rel)}》同一科目的独立分项合计为{cent(exact):,.2f}元，'
             f'附注比较列的合计行列示{printed:,.2f}元，差异原因待发行人核实。')
    if any(item.get('reason')=='opening_components_and_published_total_disagree' and
           item.get('expected')==message for item in builder.obligations):
        return
    anchor=sources.blocks[caption]
    for pos in range(caption-1,-1,-1):
        previous=sources.blocks.get(pos,{})
        if 'rows' in previous or previous.get('heading_level') is not None:
            break
        line=previous.get('text','')
        if DUE in line and ('发行人' in line or sources.issuer in line) and not line.startswith('表'):
            anchor=previous
            break
    for pos in range(anchor['index'],table['index']):
        block=sources.blocks.get(pos,{})
        if message in block.get('text',''):
            anchor=block
            break
    loc=f"docx/p/{anchor['index']}"
    refs.add(sources.base+'#'+loc)
    present=message in anchor['text']
    builder.add('unchanged' if present else 'ready','referenced_note_conflict',loc,anchor['text'],
                'opening_components_and_published_total_disagree',refs=sorted(refs),rules=rules,
                op='insert_after',new=anchor['text'] if present else message,extra=dict(row_label=DUE,disclosed_gap=True))


def bind(builder,sources,table,unit,refs,idx,topic):
    from .direct_obligations import relabel, shown
    from .direct_schedule_period_evidence import SchedulePeriod
    dates=dates_of(table)
    moving=[d for d in dates if sources.series.pairs.get(('consolidated',d)) not in (None,d)]
    require(len(moving)==1)
    before=moving[0];end=sources.series.pairs['consolidated',before]
    period=SchedulePeriod(sources,end)
    require(opening(end) in dates and end!=before)
    rows=table['rows'];title=sources.blocks[idx]['text'];stamp=[(d,k) for d,k,_ in periods(title)]
    conflict=bool(stamp and stamp!=[(before,'point')] and not (end in dates and stamp==[(end,'point')]))
    if conflict and end not in dates:
        schedule.retain_table(builder,table,idx,'note_schedule_caption_period_conflict',refs,caption_periods=stamp)
        return
    require(not any(o['kind']=='insert_row' and o['location'].startswith(f'docx/t/{table["index"]}/') for o in builder.operations))
    for col in dates.values():
        refs.add(reference(sources.base,table,0,col,True))
        refs.update(reference(sources.base,table,r,c) for r in range(1,len(rows)) for c in (0,col))
    if end in dates:
        # A previous delivery may already contain the target date. Keep the two
        # separate axes; only use supported values to validate the existing one.
        col=dates[end]
        try:
            require(not conflict)
            arguments=(sources,table,unit,refs,dates,before,end)
            values,added,difference=(due_values(*arguments,prove_contract_classes=True,period=period) if topic==DUE
                                     else lease_values(*arguments,period=period))
        except AmbiguousNote:
            values={};added=[];difference=None
        mismatches=[];missing=[]
        for r,row in enumerate(rows[1:],1):
            v=values.get(key(row[0]));addr=reference(sources.base,table,r,col)
            if v is None or amount(row[col]) is None: missing.append(addr)
            elif not same_printed(v,row[col],unit): mismatches.append(addr)
        schedule.verify_existing_column(builder,sources,table,idx,topic,refs,end,col,mismatches,missing)
    else:
        arguments=(sources,table,unit,refs,dates,before,end)
        values,added,difference=(due_values(*arguments,prove_contract_classes=True,period=period) if topic==DUE
                                 else lease_values(*arguments,period=period))
        col=dates[before]
        where=lambda r:reference(sources.base,table,r,col).split('#',1)[1]
        entries=[('period_header',where(0),rows[0][col],relabel(rows[0][col],before,end,'point'),None)]
        if stamp:
            entries.append(('period_header',f'docx/p/{idx}',title,relabel(title,before,end,'point'),None))
        for r,row in enumerate(rows[1:],1):
            k=key(row[0]);old=row[col];v=values[k]
            display=(shown(dict(value=v,unit='元'),unit,old) if v is not None else
                     schedule.existing_period_gap(old,before))
            entries.append(('table_cell',where(r),old,display,before if v is None else None))
        schedule.stage(builder,topic,entries,refs)
    if topic==DUE:
        period.disclose(builder,idx,DUE,topic,refs)
    else:
        period.disclose(builder,idx,'长期应付款融资租赁明细',topic,refs,account_label='长期应付款（含专项应付款）')
    if difference:
        prior_loc=reference(sources.base,table,len(rows)-1,dates[opening(end)]).split('#',1)[1]
        disclose_opening_difference(builder,sources,table,idx,end,difference,refs,prior_loc)
    for name,v in added:
        anchor=len(rows)-2
        loc=reference(sources.base,table,anchor,0).split('#',1)[1]
        cells=[name,*['原表未单列']*(len(rows[0])-1)]
        cells[col]=shown(dict(value=v,unit='元'),unit,rows[-1][col])
        builder.add('ready','missing_row',loc,rows[anchor][0],'verified_current_lease_disclosure_missing',
                    refs=sorted(refs),new=name,op='insert_row',extra=dict(row_label=name,cells=cells,
                        verified_note_added_row=True,period=end,old_period=before))
