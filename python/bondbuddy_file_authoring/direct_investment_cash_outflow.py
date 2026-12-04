"""Reconcile the prospectus's combined investment outflow against its separately printed siblings."""
from decimal import Decimal
from urllib.parse import unquote

from openpyxl.utils.cell import coordinate_to_tuple

from .direct_amount_display import original_grouping
from .direct_component_note import AmbiguousNote, require
from .direct_income_formulas import cell, read_fact, workbook_rows
from .direct_receivable_concentration import compatible_rounded_sum
from .direct_source_facts import HEADERS, UNIT_SCALE, amount, compact, label_key, periods

COMBINED='投资支付的现金等其他现金流出'
INVESTMENT='投资支付的现金'
CAPEX='购建固定资产、无形资产和其他长期资产支付的现金'
ACQUISITIONS='取得子公司及其他营业单位支付的现金净额'
OTHER='支付其他与投资活动有关的现金'
PLEDGES='质押贷款净增加额'
INFLOW='投资活动现金流入小计'
OUTFLOW='投资活动现金流出小计'
NET='投资活动产生的现金流量净额'
EMPTY={'','-','—','–','－'}


def column_basis(rows,first,stop,col,issuer,scope,unit):
    from .direct_note_schedule_rollforward import header_basis_safe
    header=rows[first:stop]
    return bool(header and all(len(row)>col for row in header) and
                header_basis_safe([[row[0],row[col]] for row in header],issuer,scope,unit))


def attached_table_basis(sources,table,scope,unit):
    from .direct_financial_ratio_schedules import attached_basis
    from .direct_note_schedule_rollforward import header_basis_safe
    notes=list(attached_basis(sources,table,through_section=True))
    return header_basis_safe([[line] for _,line in notes],sources.issuer,scope,unit),[sources.para(i) for i,_ in notes]


def section(rows,label,component,financial=False):
    keys=[label_key(row[label]).removeprefix('△') if len(row)>label else '' for row in rows]
    required={CAPEX,component,ACQUISITIONS,OTHER}
    require(all(keys.count(name)==1 for name in (*required,INFLOW,OUTFLOW,NET)))
    start,stop=keys.index(INFLOW),keys.index(OUTFLOW)
    require(start<stop and keys.index(NET)==stop+1)
    details=keys[start+1:stop]
    require(len(details)==len(set(details)) and required<=set(details)
            and set(details)<=required|({PLEDGES} if financial else set()))
    return {name:keys.index(name) for name in (INFLOW,*details,OUTFLOW,NET)}


def printed(rows,index,col,name,allow_blank=False):
    r=index[name]
    require(col<len(rows[r]))
    raw=rows[r][col]
    if allow_blank and compact(raw) in EMPTY:
        return Decimal(0)
    value=amount(raw)
    require(value is not None and (name==NET or value>=0))
    return value


def reconcile(sources,table,r,c,first,cols,meta):
    from .direct_obligations import shown

    scope,before,end,unit=(meta[k] for k in ('scope','old_period','period','unit'))
    require(meta['topic']=='cashflow' and meta['period_kind']=='flow' and unit in UNIT_SCALE
            and scope in ('consolidated','parent') and end and end!=before)
    rows=table['rows']
    title=table.get('caption_source')
    require(title)
    refs={title,'input.json#target/details/target_reporting_periods'}
    old=section(rows,0,COMBINED)
    require(old[COMBINED]==r)
    # The subtotal must be from this issuer's own historical statement, with the same scope and column.
    _,anchor=read_fact(sources,OUTFLOW,scope,before,before,False,refs,topic='cashflow')
    require(anchor['source']==sources.cell(table,old[OUTFLOW],c) and anchor['unit']==unit)
    for col,(day,kind) in cols.items():
        require(kind=='flow' and sum(d==(day,kind) for d in cols.values())==1)
        heads=[i for i in range(old[INFLOW]) if col<len(rows[i]) and
               [(d,k) for d,k,_ in periods(rows[i][col])]==[(day,kind)]]
        require(len(heads)==1)
        require(column_basis(rows,heads[0],first,col,sources.issuer,scope,unit))
        refs.update(sources.cell(table,i,col) for i in range(heads[0],first))
        amounts={name:printed(rows,old,col,name,name in (INFLOW,CAPEX,ACQUISITIONS,OTHER)) for name in old}
        parts=[amounts[k] for k in (COMBINED,CAPEX,ACQUISITIONS,OTHER) if compact(rows[old[k]][col]) not in EMPTY]
        net_parts=[-amounts[OUTFLOW]]
        if compact(rows[old[INFLOW]][col]) not in EMPTY:
            net_parts.append(amounts[INFLOW])
        require(compatible_rounded_sum(parts,amounts[OUTFLOW])
                and compatible_rounded_sum(net_parts,amounts[NET]))
        refs.update(sources.cell(table,i,k) for i in old.values() for k in (0,col))
    _,anchor=read_fact(sources,OUTFLOW,scope,end,end,True,refs,topic='cashflow')
    rel,suffix=anchor['source'].split('#xlsx/')
    sheet,address=suffix.rsplit('/',1)
    book=workbook_rows(sources,rel,unquote(sheet))[unquote(sheet)]
    row,col=(n-1 for n in coordinate_to_tuple(address))
    labels=[i for i,v in enumerate(book[row][:col]) if label_key(v)==OUTFLOW]
    require(len(labels)==1)
    label=labels[0]
    from .direct_note_schedule_rollforward import header_basis_safe
    header=[values for values in book[:row] if len(values)>col and compact(values[label]) in HEADERS]
    require(header and header_basis_safe([[unquote(sheet),header[-1][label],header[-1][col]]],
                                         sources.issuer,scope,anchor['unit']))
    current=section(book,label,INVESTMENT,financial=True)
    require(current[OUTFLOW]==row)
    values={name:printed(book,current,col,name,name in (CAPEX,ACQUISITIONS,OTHER,PLEDGES)) for name in current}
    # The original has no separate pledge-loan line. A nonzero amount would make assignment ambiguous.
    require(not values.get(PLEDGES))
    value=values[OUTFLOW]-sum(values[k] for k in (CAPEX,ACQUISITIONS,OTHER))
    scale=UNIT_SCALE[anchor['unit']]
    require(abs((value-values[INVESTMENT])*scale)<Decimal('.005')
            and abs((values[INFLOW]-values[OUTFLOW]-values[NET])*scale)<Decimal('.005'))
    refs.update(cell(anchor['source'].rsplit('/',1)[0],i,k) for i in current.values() for k in (label,col))
    require(None not in refs)
    value=shown(dict(value=values[INVESTMENT],unit=anchor['unit']),unit,rows[r][c])
    value,style=original_grouping(table,r,c,old[INFLOW]+1,set(cols),value,sources.base)
    if amount(value)==amount(rows[r][c]): value=rows[r][c]
    return value,sorted(refs|set(style))


def proved(sources,table,r,c,first,cols,meta):
    try:
        return reconcile(sources,table,r,c,first,cols,meta)
    except AmbiguousNote:
        return None
