"""Reproduce edits governed by a witnessed ratio table against the untouched Word paragraph."""
import re
from types import SimpleNamespace

from .direct_component_share import SCOPE_CLAIM
from .direct_financial_ratio_schedules import FAMILY,TURNOVER,SOLVENCY,row_label,schedule_context
from .direct_narrative_series import NON_STATUTORY
from .direct_narrative_subjects import following_basis_matches
from .direct_obligations_narrative import CLAUSES
from .direct_rolling_disclosures import account_names,dated_list,print_series,WINDOW
from .direct_source_facts import UNIT_SCALE,amount,compact,periods,scopes


def series_fields(old, heads, row, column, changed, row_location, sources, block, default_scope, table_scope):
    """Prove the order from every table cell, with date fields tied to their own assertion."""
    from .direct_obligations import relabel, shown
    header,new_head=heads
    label,unit=row_label(row[0])
    dates=[periods(cell) for cell in header[1:]]
    values=[amount(v) for v in row[1:]]
    if (len(header)!=len(row) or not all(len(d)==1 for d in dates) or None in values or
            len({d[0][0] for d in dates})!=len(dates)):
        return []
    before,kind,_=dates[column-1][0]
    target=periods(new_head)
    if len(target)!=1 or target[0][1]!=kind or target[0][0]==before:
        return []
    after=target[0][0]
    days=[d[0][0] for d in dates]
    result=[]
    for sentence in re.finditer(r'[^。；;！？!?]+',old):
        state=None
        claim_scope=default_scope
        for clause in CLAUSES.finditer(sentence[0]):
            raw=clause[0]
            offset=sentence.start()+clause.start()
            marked=scopes(compact(raw))
            if marked:
                claim_scope=next(iter(marked)) if len(marked)==1 else None
            calendar=dated_list(raw)
            if calendar:
                date_order,date_kind,tokens=calendar
                state=(date_order,date_kind,[(offset+t.start(),offset+t.end(),t[0]) for t in tokens])
                continue
            window=WINDOW.match(raw)
            if window:
                state=(None,None,None)
                raw=raw[window.end():]
                offset+=window.end()
                if not raw:
                    continue
            parsed=print_series(raw)
            if not parsed or not state:
                state=None
                continue
            name,sequence=parsed
            if claim_scope!=table_scope or label not in account_names(name) or len(sequence)!=len(values):
                continue
            if label in TURNOVER or label in SOLVENCY:
                units={'%'} if label=='资产负债率' else {'','次'} if label in TURNOVER else {'','倍'}
            else:
                # An explicitly annotated money row can corroborate an amount in the same paragraph.
                units={unit} if unit in UNIT_SCALE else set()
            if any(u not in units for _,u,*_ in sequence):
                continue
            explicit,date_kind,tokens=state
            printed=[amount(x[0]) for x in sequence]
            choices=[(order.index(before),order) for order,vals in ((days,values),(days[::-1],values[::-1]))
                     if vals==printed and (not explicit or explicit==order and date_kind==kind)]
            if len(choices)!=1 or changed is None:
                continue
            if not following_basis_matches(sources,block,old[sentence.start()+clause.end():],claim_scope,[label]):
                continue
            i,order=choices[0]
            sample,_,a,b=sequence[i]
            target_value=shown(dict(value=changed,unit='元'),'元',sample)
            atom=(offset+a,offset+b,target_value)
            date_change=None
            if tokens:
                start,end,was=tokens[i]
                date_change=(start,end,relabel(was,before,after,kind))
            result.append((atom,date_change,row_location))
    return result


def projected(old, requested, tables, companion, ratio_cells, blocks, paragraph_index):
    """Return only exact source-backed spans and their associated date spans."""
    from .direct_protection_plan import fail
    proof={}
    dates={}
    sources=SimpleNamespace(blocks=blocks,issuer='发行人')
    block={'index':paragraph_index}
    default_scope=next(('consolidated' for b in blocks.values() for s in re.split('[。；]',compact(b.get('text','')))
                        if SCOPE_CLAIM.search(s) and scopes(s)=={'consolidated'} and not NON_STATUTORY.search(s)),None)
    preceding=next((i for i in range(paragraph_index-1,-1,-1) if 'rows' in blocks.get(i,{})),None)
    for table_id,rows,c in tables:
        if table_id!=preceding:
            fail('FIELD_AUTHORITY')
        context=schedule_context(sources,{'index':table_id})
        if not any(FAMILY.search(s) or '合并报表口径主要财务指标' in s for _,s in context):
            fail('FIELD_AUTHORITY')
        marks=set().union(*(scopes(s) for _,s in context))
        table_scope=next(iter(marks)) if len(marks)==1 else default_scope if not marks else None
        if table_scope is None:
            fail('FIELD_AUTHORITY')
        for r,row in enumerate(rows):
            loc=f'docx/t/{table_id}/{r}/{c}'
            edit=companion.get(loc)
            if not edit or len(row)<=c or edit['old']!=row[c]:
                continue
            for h in range(r-1,-1,-1):
                header=rows[h]
                hl=f'docx/t/{table_id}/{h}/{c}'
                current=companion.get(hl)
                if len(header)<=c or not current or header[c]!=current['old'] or not periods(header[c]):
                    continue
                for atom,date_atom,cell in series_fields(old,(header,current['new']),row,c,amount(edit['new']),loc,
                                                         sources,block,default_scope,table_scope):
                    proof.setdefault(atom,set()).add(cell)
                    if date_atom:
                        dates.setdefault(date_atom,set()).add(atom)
                break
    used=set()
    for atom,cell in ratio_cells:
        if cell not in proof.get(atom,set()):
            fail('FIELD_AUTHORITY')
        used.add(atom)
    for atom in requested:
        if atom in proof:
            used.add(atom)
    if any(atom not in used and not (dates.get(atom,set())&used) for atom in requested):
        fail('FIELD_AUTHORITY')
    text=old
    for a,b,v in sorted(set(requested)|used,reverse=True):
        text=text[:a]+v+text[b:]
    return text
