"""Reconcile cash-flow opening balances with the separately printed cash composition note."""
import re

from .direct_closed_primary import CASH
from .direct_component_note import AmbiguousNote,cover_refs,reference,require
from .direct_financial_metric_ebitda import note_cells,schedules
from .direct_flow_changes import aligned_pair
from .direct_note_schedule_rollforward import actual_sources,header_basis_safe
from .direct_note_table_declarations import attached_declaration_lines,attached_note_declarations
from .direct_obligations_narrative import dated
from .direct_referenced_note_conflicts import RULE,formal_display,printed_margin,source_name
from .direct_source_facts import NOTE_ITEM,amount,compact,label_key,periods


NET,OPENING,CLOSING=CASH[-3:]
TOPIC='现金流量表补充资料'
COMPOSITION='现金和现金等价物的构成'
AXES=('期末余额','年初余额')
WITHDRAWN=re.compile(r'撤回|撤销|作废|有误|已更正|停止使用|不再适用|(?:尚待|仍待)核实')
UNPRINTED={'','-','—','–'}


def retracted(line):
    return any(not re.search(r'(?:未(?:曾|被|予以)?|没有|并非|不会|不曾)$',line[:m.start()])
               for m in WITHDRAWN.finditer(line))


def statement_site(sources,end,blocks):
    """Choose the issuer's original statement that actually printed the opening-balance row."""
    records=[f for f in sources.series.original.get(OPENING,()) if f['topic']=='cashflow'
             and f['scope']=='consolidated' and f['issuer']==sources.issuer and f['period_kind']=='flow'
             and f['period']<=end and f.get('issuer_statement_evidence')]
    locations={int(f['source'].split('#docx/t/')[1].split('/')[0]) for f in records}
    require(len(locations)==1)
    table,=locations
    before=[b for b in blocks if b['index']<table]
    candidates=[]
    refs={f['source'] for f in records}
    refs.update(r for f in records for r in f['issuer_statement_evidence'])
    for b in reversed(before):
        if 'rows' in b or b.get('toc_entry') or (b.get('entity_section') or {}).get('name',sources.issuer)!=sources.issuer:
            break
        line=compact(b.get('text',''))
        if '现金流量表' in line and len(line)<80 and line.endswith('合并现金流量表'):
            if not header_basis_safe([[line]],sources.issuer,'consolidated'):
                break
            candidates.append((line.startswith('表'),b))
        elif b.get('heading_level') is not None:
            break
    require(candidates)
    anchor=min(candidates,key=lambda v:v[0])[1]
    refs.add(sources.para(anchor['index']))
    return anchor,refs


def checked_tables(blocks,rel,sources,end,subheading,kind,refs):
    tables,positions=schedules(blocks,sources.issuer,TOPIC,end,subheading)
    require(tables)
    refs.update(f'{rel}#docx/p/{p}' for p in positions)
    for table,scale,_ in tables:
        attached=attached_declaration_lines(blocks,[table],sources.issuer)
        require(not any(retracted(line) for line in attached.values()))
        positions,_=attached_note_declarations(blocks,[table],sources.issuer,end,kind,scale)
        refs.update(f'{rel}#docx/p/{p}' for p in positions)
    return tables


def equivalent_values(tables,rel,label,refs):
    """Keep unknown note cells distinct from an explicitly reported cash equivalent."""
    pairs=[]
    for table,scale,unit_refs in tables:
        rows=table['rows']
        head=list(map(compact,rows[0]))
        for r,row in enumerate(rows[1:],1):
            if not row or label_key(row[0])!=label:
                continue
            values=[]
            for name in ('本期金额','上期金额'):
                require(head.count(name)==1)
                c=head.index(name)
                require(c<len(row))
                value=amount(row[c])
                require(value is not None or compact(row[c]) in UNPRINTED)
                values.append(value*scale if value is not None else None)
                refs.update((reference(rel,table,0,c,True),reference(rel,table,r,c,True)))
            refs.add(reference(rel,table,r,0,True))
            refs.update(f'{rel}#docx/p/{p}' for p in unit_refs)
            pairs.append(values)
    require(len(pairs)<=1)
    return pairs[0] if pairs else (None,None)


def composition_row(tables,rel,label,refs):
    hits=[]
    for table,scale,unit_refs in tables:
        rows=table['rows']
        head=list(map(compact,rows[0]))
        for r,row in enumerate(rows[1:],1):
            if not row or label_key(row[0])!=label:
                continue
            require(head.count(AXES[0])==head.count(AXES[1])==1)
            now,old=(head.index(x) for x in AXES)
            require(max(now,old)<len(row))
            values=(amount(row[now]),amount(row[old]))
            require(None not in values)
            refs.update(reference(rel,table,index,c,index==0) for index in (0,r) for c in (0,now,old))
            refs.update(f'{rel}#docx/p/{p}' for p in unit_refs)
            hits.append((values[0]*scale,values[1]*scale,printed_margin(row[old],scale)))
    require(len(hits)==1)
    return hits[0]


def comparison(sources,end):
    main={key:aligned_pair(sources,key,'cashflow',end) for key in (OPENING,NET,CLOSING)}
    opening,closing=main[OPENING],main[CLOSING]
    require(len({v.source for v in main.values()})==1)
    for period in ('now','before'):
        require(getattr(opening,period)+getattr(main[NET],period)==getattr(closing,period))
    refs=set().union(*(v.refs for v in main.values()))
    candidates=[]
    for rel,blocks in sources.notes:
        cover=cover_refs(blocks,sources.issuer,end)
        if cover and any((m:=NOTE_ITEM.match(compact(b.get('text')))) and label_key(m[2])==TOPIC for b in blocks):
            candidates.append((rel,blocks,cover))
    require(len(candidates)==1)
    rel,blocks,cover=candidates[0]
    require(any((day,kind)==(end,'flow') for b in blocks if b['index'] in cover for day,kind,_ in periods(b.get('text'))))
    for block in blocks:
        line=compact(block.get('text'))
        if (TOPIC in line or COMPOSITION in line) and not re.search('担保人|母公司口径|子公司附注|上期旧表|往年',line):
            require(not retracted(line))
    refs.update(f'{rel}#docx/p/{p}' for p in cover)
    cash=checked_tables(blocks,rel,sources,end,TOPIC,'flow',refs)
    includes_equivalents=False
    for key,label in ((OPENING,'现金的期初余额'),(CLOSING,'现金的期末余额'),(NET,NET)):
        values=note_cells(cash,rel,label,('本期金额','上期金额'),refs)
        equivalents=equivalent_values(cash,rel,label.replace('现金的','现金等价物的'),refs) if key!=NET else (None,None)
        for value,equivalent,control in zip(values,equivalents,(main[key].now,main[key].before)):
            # A blank is not assigned a value. The printed cash row may still independently equal the primary balance.
            require(value==control if equivalent is None else value+equivalent==control)
            if key==OPENING and equivalent:
                includes_equivalents=True
    comp=checked_tables(blocks,rel,sources,end,COMPOSITION,'point',refs)
    close,prior,uncertainty=composition_row(comp,rel,CLOSING,refs)
    _,cash_only,_=composition_row(comp,rel,'现金',refs)
    require(close==closing.now)
    fact,=sources.series.formal_current(OPENING,'consolidated',end,'flow','cashflow')
    _,statement_margin=formal_display(sources,fact)
    require(abs(prior-opening.now)>uncertainty+statement_margin)
    actual_sources(sources,refs)
    prior_period=dated(str(int(end[:4])-1)+end[4:],'flow')
    title=source_name(sources,rel)
    bridge='现金及现金等价物的期初数' if includes_equivalents else '现金的期初余额'
    detail=(f'{dated(end,"flow")}合并现金流量表列示，期初现金及现金等价物余额为{opening.now:,.2f}元，'
            f'上年同期（{prior_period}）期初为{opening.before:,.2f}元。两期分别与净增加额、期末余额勾稽。'
            f'附注《{title}》的现金流量表补充资料中，两期{bridge}与上述两数相符。'
            f'同一附注“{COMPOSITION}”的“年初余额”栏，“{CLOSING}”行列示{prior:,.2f}元，'
            f'“现金”行列示{cash_only:,.2f}元。')
    if prior==opening.before:
        detail+='该栏合计与主表上年同期期初数值相同。'
    detail+='构成表比较栏实际对应的时点、现金与现金等价物的组成及其与本期期初数的差异待核实。'
    return detail,refs


def bind(builder,blocks):
    days=builder.targets.get('consolidated',())
    rules=[r for r in builder.knowledge if RULE.search(compact(r['text']))]
    if not days or not rules:
        return
    end=max(days)
    sources=builder.facts.component_shares
    try:
        anchor,refs=statement_site(sources,end,blocks)
        detail,proof=comparison(sources,end)
    except AmbiguousNote:
        return
    refs.update(proof)
    old_pos=anchor['index']
    existing=next((b for b in blocks if b['index']==old_pos+1 and b.get('text')==detail),None)
    at=existing or anchor
    refs.add(sources.para(at['index']))
    builder.add('unchanged' if existing else 'ready','referenced_note_conflict',f'docx/p/{at["index"]}',at['text'],
                'cash_opening_composition_conflict',refs=sorted(refs),rules=rules,op='insert_after',new=detail,
                extra=dict(row_label=OPENING,disclosed_gap=True,gap_summary=detail))
