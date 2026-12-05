"""Verify parallel opening and year-end workbook columns against signed historical statement rows."""
import re
from openpyxl.utils.cell import coordinate_to_tuple

from .direct_component_note import AmbiguousNote, require
from .direct_income_formulas import book_proof, cell, read_fact
from .direct_narrative_series import agrees
from .direct_source_facts import (HEADERS, MEASURE_HEADERS, UNIT_SCALE, admitted_column_basis, amount,
                                  basis_heading, compact, label_key, periods)


OPENING={'期初余额','年初余额','年初数','期初数'}
YEAR_END={'上年末余额','上年年末余额'}


def actual_flow_header(value,day,unit,relative=()):
    token=compact(value)
    token=re.sub(r'\((?:累计金额|实际发生额|未经审计|经审计|(?:单位:)?(?:人民币)?'
                 +re.escape(unit)+r')\)$','',token)
    return token in relative or periods(token)==[(day,'flow',token)]


def comparable_columns(rows,header,row,label,stop,columns,measure_columns,meta,prefix,refs):
    """Prove each chosen column through any currency, scope and measure headers above this row."""
    for i,record in enumerate(rows[header+1:row],header+1):
        axis=record[label:stop]
        if basis_heading(axis):
            for c in columns:
                require(admitted_column_basis(axis,c-label,meta))
                refs.add(cell(prefix,i,c))
            refs.add(cell(prefix,i,label))
        elif axis and compact(axis[0]) in HEADERS|{''} and any(compact(v) in MEASURE_HEADERS for v in axis[1:]):
            for c in measure_columns:
                require(c<len(record) and compact(record[c]) in {'金额','余额','账面余额','账面价值'})
                refs.add(cell(prefix,i,c))


def historical_column_witnesses(sources,rows,header,label,current,opening,year_end,fact,end,refs):
    """Two distinct statement rows must each identify both years on the same physical axes."""
    prefix=fact['source'].rsplit('/',1)[0]
    stamp=int(end[:4])-1
    years=(f'{stamp}-12-31',f'{stamp-1}-12-31')
    scope=fact['scope']
    cache=sources.__dict__.setdefault('_dated_comparative_columns',{})
    key=(prefix,header,label,current,opening,year_end,scope,end)
    if key not in cache:
        witnesses={}
        stop=next((c for c in range(label+1,len(rows[header])) if compact(rows[header][c]) in HEADERS),len(rows[header]))
        for metric in ('货币资金','资产总计','短期借款','长期借款','负债合计','存货','应付债券','流动资产合计','应付账款'):
            now=[f for f in sources.series.formal_current(metric,scope,end,'point','balance')
                 if f['source'].rsplit('/',1)[0]==prefix and f['unit']==fact['unit']]
            if len(now)!=1:
                continue
            physical=now[0]
            row,c=(v-1 for v in coordinate_to_tuple(physical['source'].rsplit('/',1)[1]))
            if c!=current or row<=header or max(opening,year_end)>=len(rows[row]) or label_key(rows[row][label])!=metric:
                continue
            if any(compact(v[label]) in HEADERS for v in rows[header+1:row] if label<len(v)):
                continue
            values=(amount(rows[row][opening]),amount(rows[row][year_end]))
            if None in values or values[0]==values[1]:
                continue
            try:
                proof=book_proof(sources,physical,metric,end,'point','balance')
                comparable_columns(rows,header,row,label,stop,(current,opening,year_end),(opening,year_end),
                                   dict(issuer=sources.issuer,scope=scope,unit=fact['unit']),prefix,proof)
                matches=[]
                for day in years:
                    _,old=read_fact(sources,metric,scope,day,end,False,proof,topic='balance')
                    matches.append(tuple(agrees(value*UNIT_SCALE[fact['unit']]/UNIT_SCALE[old['unit']],old['value'])
                                         for value in values))
            except AmbiguousNote:
                continue
            if matches==[(False,True),(True,False)]:
                # Another independently signed row assigns the two dates in the opposite order.
                witnesses.clear()
                break
            if matches==[(True,False),(False,True)] and len(witnesses)<2:
                witnesses.setdefault(values,proof|{cell(prefix,row,k) for k in (label,opening,year_end)})
        cache[key]=set().union(*witnesses.values()) if len(witnesses)>=2 else None
    require(cache[key])
    refs.update(cache[key])


def select_point_comparative(sources,rows,header,label,current,comparisons,fact,end,refs,conflict):
    # Explicitly dated contradictory columns cannot be reassigned to an earlier year.
    require(len(comparisons)==2)
    headings=[compact(rows[header][c]) for c in comparisons]
    op=[c for c,t in zip(comparisons,headings) if t in OPENING]
    previous=[c for c,t in zip(comparisons,headings) if t in YEAR_END]
    ordered=[op[0],previous[0]] if len(op)==len(previous)==1 else comparisons
    row=coordinate_to_tuple(fact['source'].rsplit('/',1)[1])[0]-1
    values=[amount(rows[row][c]) for c in ordered]
    require(None not in values)
    prefix=fact['source'].rsplit('/',1)[0]
    refs.update(cell(prefix,r,c) for r in (row,header) for c in ordered)
    if conflict is not None and values[0]!=values[1]:
        conflict.update(headings=[compact(rows[header][c]) for c in ordered],values=values,unit=fact['unit'])
    require(len(op)==len(previous)==1)
    a,b=ordered
    if values[0]==values[1]:
        # Both headings can designate the same closing balance. A corroborated common
        # amount needs no assignment of either column to a second historical year.
        for i,record in enumerate(rows[header+1:row],header+1):
            if label<len(record) and re.search('口径|基础|计量|币种|单位|重述|调整(?:前|后)',compact(record[label])):
                require(max(a,b)<len(record) and compact(record[a])==compact(record[b]))
                refs.update(cell(prefix,i,c) for c in (label,a,b))
        day=f'{int(end[:4])-1}-12-31'
        _,old=read_fact(sources,label_key(rows[row][label]),fact['scope'],day,end,False,refs,topic='balance')
        require(agrees(values[0]*UNIT_SCALE[fact['unit']]/UNIT_SCALE[old['unit']],old['value']))
        return a
    historical_column_witnesses(sources,rows,header,label,current,a,b,fact,end,refs)
    return a


def report_cash_comparative(builder,caption,day,proof,conflict,verified):
    """Report what each heading actually says without assigning a different date to either source cell."""
    from .direct_relationship_disclosures import attached_disclosure
    sources=builder.facts.component_shares
    anchor=sources.blocks[caption]
    preceding=sources.blocks.get(caption-1,{})
    if (preceding.get('text') and not preceding.get('toc_entry') and preceding.get('heading_level') is None
            and '。' in preceding['text'] and preceding.get('entity_section')==anchor.get('entity_section')):
        anchor=preceding
    labels=conflict['headings']
    entries=[f'“{name}”列为{v:,f}{conflict["unit"]}' for name,v in zip(labels,conflict['values'])]
    text='货币资金比较期间需核实。合并资产负债表中'+ '，'.join(entries)+'。'
    if verified:
        text+=(f'原稿两年合并主表的不同科目分别与两列核对，其中{day[:4]}年末货币资金与附注年初各项合计均支持'
               f'“{labels[0]}”列金额，本表按附注同口径明细复核该年末数。')
    else:
        text+='现有原稿、工作簿及附注未能共同确认这两列的期间和明细口径，本表保留原年度数。'
    text+='工作簿的比较列表头含义仍待编制方确认。'
    if anchor['text']==text:
        existing=anchor
    else:
        allowed=[op['new'] for op in builder.operations if op['location']==f'docx/p/{anchor["index"]}' and op['kind']=='insert_after']
        existing=attached_disclosure(sources,allowed,anchor,text)
    at=existing or anchor
    builder.add('unchanged' if existing else 'ready','referenced_note_conflict',f'docx/p/{at["index"]}',at['text'],
                'cash_comparative_column_headings_conflict',refs=sorted(proof|{sources.para(caption),sources.para(at['index'])}),
                new=text,op='insert_after',extra=dict(row_label='货币资金比较期间',disclosed_gap=True,gap_summary=text))
