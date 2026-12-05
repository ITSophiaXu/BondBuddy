"""Use a reconciled income-note detail only under its actual parent account in prose."""
from .direct_component_note import AmbiguousNote
from .direct_financial_ratio_schedules import attached_basis,schedule_context
from .direct_note_schedule_rollforward import actual_sources,header_basis_safe
from .direct_segment_disclosure_records import matches,origins
from .direct_source_facts import UNIT_SCALE,amount,compact,periods
from .direct_note_period_limits import column_definition, independently_dated, source_columns


def register(sources,table,parent,unit,plan,witness,members,previous_amounts,current_cells,detail_refs):
    header,first,dated=plan
    scope,before,end,_,_,proof=witness
    rows=table['rows']
    local=[line for _,line in [*schedule_context(sources,table),*attached_basis(sources,table)]]
    if (not table.get('simple') or end in dated or not detail_refs or
            not header_basis_safe([local,*rows[header:first]],sources.issuer,scope,unit)):
        return
    try:
        actual_sources(sources,detail_refs)
    except AmbiguousNote:
        return
    refs=proof|detail_refs
    source_ids=origins(sources,refs)
    if not source_ids:
        return
    columns={day:fields['amount'] for day,fields in dated.items()}
    for day,c in columns.items():
        cell=compact(rows[header][c])
        stamped=periods(cell)
        if len(stamped)!=1 or stamped[0][:2]!=(day,'flow') or stamped[0][2]!=cell:
            return
    names=[compact(row[0]) for row in rows[first:-1]]
    for r,label in enumerate(names,first):
        current=members.get(label)
        cells=current_cells.get(label)
        if names.count(label)!=1 or current is None or label not in previous_amounts or not cells or not set(cells)<=detail_refs:
            continue
        row_ref=sources.cell(table,r,0)
        history={}
        for day,c in columns.items():
            value=amount(rows[r][c])
            positions={row_ref,sources.cell(table,r,c),*(sources.cell(table,i,c) for i in range(header,first))}
            if value is None or None in positions:
                break
            history[day]=dict(value=value,unit=unit,printed=rows[r][c],refs=tuple(sorted(positions)))
        if len(history)!=len(columns):
            continue
        fields=source_columns(sources,end)
        printed={fields[ref] for ref in cells if ref in fields}
        limited={f for f in printed if not independently_dated(sources.series.index,f,end)}
        current_refs=refs|{ref for f in limited for ref in f.refs}
        from .direct_primary_income_members import corroboration
        primary_cells=set()
        for field in printed-limited:
            if primary:=corroboration(sources.series.index,field,end):
                current_refs.update(primary.refs)
                primary_cells.add(primary.source)
        records=sources.__dict__.setdefault('note_flow_series',{})
        records.setdefault(parent,[]).append(dict(aliases=(label,),issuer=sources.issuer,scope=scope,kind='flow',
            field='amount',before=before,end=end,path=(parent,label),row_ref=row_ref,row_refs=(row_ref,),
            source_identity=source_ids,history=history,
            current=dict(value=current,unit='元',refs=tuple(sorted(current_refs)),amount_refs=tuple(sorted(set(cells)|primary_cells)),
                         period_definitions=sorted({column_definition(f) for f in limited}))))


def prove(sources,parent,scope,head,values,window,explicit):
    from .direct_obligations import shown
    from .direct_rolling_disclosures import account_names
    dates,before,end=window
    if explicit and (explicit[1]!='flow' or sorted(explicit[0])!=dates):
        return None
    if not all(unit in UNIT_SCALE for _,unit,*_ in values):
        return None
    inputs=sources.note_flow_series[parent]
    results=[]
    for label in account_names(head):
        for order in [explicit[0]] if explicit else [dates,dates[::-1]]:
            printed=[(date,v,u) for date,(v,u,*_) in zip(order,values)]
            record=matches(inputs,alias=label,parent=parent,scope=scope,kind='flow',
                           before=before,end=end,dated_printed=printed)
            if not record:
                continue
            sample,unit,start,stop=values[order.index(before)]
            current=record['current']
            value=shown(current,unit,sample)
            refs=set(current['refs'])
            refs.update(ref for cell in record['history'].values() for ref in cell['refs'])
            field=dict(label=label,denominator=None,topic=parent,note_parent=parent,scope=scope,before=before,
                       period=end,unit=unit,printed=sample,amount_refs=list(current['amount_refs']))
            if current.get('period_definitions'):
                field['limited_period_cells']=current['amount_refs']
            results.append((label,(start,stop,value),refs,field))
    return results[0] if len(results)==1 else None
