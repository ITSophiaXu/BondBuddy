"""Verify the quantified explanation of a balance change against its cited, two-period note."""
import re
from decimal import Decimal

from .direct_component_note import AmbiguousNote, reference, require
from .direct_note_backed_series import note_item_authority
from .direct_note_schedule_rollforward import actual_sources, header_basis_safe
from .direct_note_table_declarations import attached_note_declarations
from .direct_referenced_note_conflicts import cited_item
from .direct_source_facts import NOTE_CHAPTER, NOTE_ITEM, amount, compact, label_key

EMPTY={'','-','—','–'}
CLOSING={'期末余额','期末数','期末金额','期末公允价值'}
OPENING={'年初余额','期初余额','年初数','期初数','年初公允价值','上年末余额'}
FIELDS={'项目','类别','款项性质','账龄','债务类别','借款类别','分类'}

def money_pair(line,unit,c,d):
    a,b=amount(line[c]),amount(line[d])
    return (None if a is None else a*unit,None if b is None else b*unit)

def axis(head,keys):
    choices=[i for i,v in enumerate(head) if v in keys]
    require(len(choices)==1)
    return choices[0]

def table_reading(table,metric,scale,current,opening,rel):
    rows=table['rows']
    require(len(rows)>=3 and len(rows[0])>=3 and all(len(r)==len(rows[0]) for r in rows))
    head=[compact(v) for v in rows[0]]
    require(head[0] in FIELDS and compact(rows[-1][0]) in ('合计','总计'))
    c=axis(head,CLOSING);d=axis(head,OPENING)
    first=1
    if not compact(rows[1][0]):
        sub=[compact(v) for v in rows[1]]
        require(sub[c] in {'金额',metric} and sub[d]==sub[c])
        first=2
    require(money_pair(rows[-1],scale,c,d)==(current,opening))
    labels=[compact(r[0]) for r in rows[first:-1]]
    require(labels and all(labels) and len(labels)==len(set(labels)))
    changes=[]
    additions=[j for j,v in enumerate(head) if re.fullmatch(r'本(?:期|年)增加(?:额|金额)?',v)]
    decreases=[j for j,v in enumerate(head) if re.fullmatch(r'(?:本(?:期|年)(?:摊销|减少)|其他减少)(?:额|金额)?',v)]
    if additions and decreases:
        require(len(additions)==1)
        total=Decimal(0)
        operations=[]
        operands=set()
        for j in [*additions,*decreases]:
            value=amount(rows[-1][j])
            if value is None:
                require(compact(rows[-1][j]) in EMPTY and all(compact(r[j]) in EMPTY for r in rows[first:-1]))
                continue
            printed=[amount(r[j]) for r in rows[first:-1] if compact(r[j]) not in EMPTY]
            require(printed and None not in printed and sum(printed)==value)
            total+=value*scale*(1 if j in additions else -1)
            if value:
                operations.append(f'{head[j]}{value*scale:,.2f}元')
                operands.add(reference(rel,table,len(rows)-1,j,True))
        require(total==current-opening and operations)
        if len(operations)==1 and len(labels)>1:
            components=[(v*scale,name,r,j) for r,(row,name) in enumerate(zip(rows[first:-1],labels),first)
                        for j in (decreases if total<0 else additions)
                        if (v:=amount(row[j])) is not None and v>0]
            if components:
                value,name,r,j=max(components)
                operations.append(f'其中{name}{"减少" if total<0 else "增加"}{value:,.2f}元')
                operands.add(reference(rel,table,r,j,True))
                # The member movement spans this row's endpoints. A dated account
                # total does not independently date the named component.
                operands.add(reference(rel,table,r,c,True))
        return 2,'附注列示'+ '、'.join(operations)+'。',operands
    # A one-account "其中" can explain its named parent only when it is also
    # the complete amount at both ends. Never sum the child and its parent.
    if len(labels)==2 and labels[1].startswith('其中:') and all(money_pair(r,scale,c,d)==(current,opening) for r in rows[first:-1]):
        name=labels[1].removeprefix('其中:')
        return 1,f'附注列示，两期余额均为{name}。',{reference(rel,table,first+1,c,True)}
    control=(current,opening)
    if len(labels)>2 and labels[-2]=='小计' and labels[-1].startswith('减:'):
        subtotal=money_pair(rows[-3],scale,c,d)
        deductions=money_pair(rows[-2],scale,c,d)
        require(None not in subtotal and None not in deductions and
                tuple(x-y for x,y in zip(subtotal,deductions))==control)
        control=subtotal
        labels=labels[:-2]
    require(not any(re.search('其中|小计|合计|总计|减:|加:',name) for name in labels))
    sums=[Decimal(0),Decimal(0)]
    for row,name in zip(rows[first:-1],labels):
        x,y=money_pair(row,scale,c,d)
        for k,pos,v in ((0,c,x),(1,d,y)):
            require(v is not None or compact(row[pos]) in EMPTY)
            if v is not None:sums[k]+=v
        if x is not None and y is not None and (x-y)*(current-opening)>0 and label_key(name)!=metric:
            changes.append((abs(x-y),name,x,y))
    require(tuple(sums)==control)
    new_only=[(amount(row[c])*scale,name) for row,name in zip(rows[first:-1],labels)
              if amount(row[c]) is not None and compact(row[d]) in EMPTY]
    if current>opening and new_only and max(new_only)[0]>abs(current-opening) and (
            not changes or max(changes)[0]<abs(current-opening)/2):
        x,member=max(new_only)
        return 1,f'按附注列示，{member}期末余额为{x:,.2f}元，年初该栏未列示金额。',{reference(rel,table,first+labels.index(member),c,True)}
    require(changes)
    _,member,x,y=max(changes)
    return 1,f'按附注列示的构成，{member}由{y:,.2f}元变为{x:,.2f}元。',{reference(rel,table,first+labels.index(member),c,True)}

def dated_members(table,scale,rel):
    rows=table['rows']
    if len(rows)<4 or len(rows[0])<3 or compact(rows[0][0]) not in FIELDS or compact(rows[1][0]):
        return
    axis_names={compact(v) for v in rows[0][1:] if compact(v)}
    if len(axis_names)!=1 or not axis_names<=(OPENING|CLOSING):
        return
    head=[compact(v) for v in rows[1]]
    require(head.count('账面价值')==1 and head.count('账面余额')==1 and
            compact(rows[-1][0]) in ('总计','合计'))
    c=head.index('账面价值')
    names=[compact(row[0]) for row in rows[2:-1]]
    require(all(names) and len(names)==len(set(names)) and not any(re.search('小计|其中|合计|总计',v) for v in names))
    values={}
    cells={}
    for r,(row,name) in enumerate(zip(rows[2:-1],names),2):
        require(len(row)>c)
        value=amount(row[c])
        require(value is not None or compact(row[c]) in EMPTY)
        if value is not None:
            values[name]=value*scale
            cells[name]=reference(rel,table,r,c,True)
    total=amount(rows[-1][c])
    require(total is not None and sum(values.values())==total*scale)
    return 'opening' if axis_names<=OPENING else 'closing',total*scale,values,cells

def paired_parts(parts,current,opening):
    require(len(parts)==2)
    ends={part[0]:part[1:] for part,refs in parts}
    require('closing' in ends and 'opening' in ends and ends['closing'][0]==current and ends['opening'][0]==opening)
    after,before=ends['closing'][1],ends['opening'][1]
    common=[(abs(after[k]-before[k]),k) for k in after.keys() & before.keys() if (after[k]-before[k])*(current-opening)>0]
    if common:
        _,name=max(common)
        return f'按附注列示的构成，{name}由{before[name]:,.2f}元变为{after[name]:,.2f}元。',{ends['closing'][2][name]}
    newly_listed=[(v,k) for k,v in after.items() if k not in before and v>0]
    require(newly_listed and current>opening)
    value,name=max(newly_listed)
    return f'按附注的分项清单，期末列示{name}{value:,.2f}元，年初清单未列此项。',{ends['closing'][2][name]}

def carrying_axes(table,scale,rel):
    rows=table['rows']
    if not rows or compact(rows[0][0]) not in FIELDS:
        return {}
    headers=list(map(compact,rows[0]))
    if len(set(headers)&OPENING)!=1 or len(set(headers)&CLOSING)!=1:
        return {}
    c=axis(headers,CLOSING)
    d=axis(headers,OPENING)
    titles={'原价合计':'cost','累计摊销额合计':'amortization','账面价值合计':'carrying','减值准备金额合计':'impairment'}
    sections={}
    section=None
    cells={}
    for r,row in enumerate(rows[1:],1):
        title=label_key(row[0])
        if title in titles:
            section=titles[title]
            require(section not in sections)
            sections[section]=[money_pair(row,scale,c,d),[]]
            cells[section]=reference(rel,table,r,c,True)
        elif section:
            sections[section][1].append(money_pair(row,scale,c,d))
    for control,detail in sections.values():
        require(detail and all((v is None and all(pair[j] is None for pair in detail)) or
                v is not None and sum(x[j] for x in detail if x[j] is not None)==v for j,v in enumerate(control)))
    return {k:(v,cells[k]) for k,(v,_) in sections.items()}

def carrying_explanation(parts,current,opening):
    values={}
    cells={}
    for axes,_ in parts:
        require(not (values.keys() & axes.keys()))
        values.update((key,entry[0]) for key,entry in axes.items())
        cells.update((key,entry[1]) for key,entry in axes.items())
    require({'cost','amortization','carrying'}<=values.keys() and values['carrying']==(current,opening)
            and all(v in (None,0) for v in values.get('impairment',())))
    cost,amort=values['cost'],values['amortization']
    require(None not in cost and None not in amort and tuple(x-y for x,y in zip(cost,amort))==(current,opening))
    pieces=[]
    for label,(x,y) in (('原价',cost),('累计摊销',amort)):
        if x!=y:pieces.append(f'{label}较上年末{"增加" if x>y else "减少"}{abs(x-y):,.2f}元')
    require(pieces)
    return '按附注列示，'+'，'.join(pieces)+'。',{cells[k] for k in ('cost','amortization') if values[k][0]!=values[k][1]}

def explanation(sources,fact,metric,end,current,opening,*,equity=False):
    refs=set()
    try:
        chapter,number=cited_item(sources,fact,metric,refs)
    except AmbiguousNote:
        return '',[],'',[],None,set()
    versions=[]
    causes=[]
    for rel,blocks in sources.notes:
        active=''
        for pos,b in enumerate(blocks):
            line=compact(b.get('text'))
            if NOTE_CHAPTER.match(line):
                active=re.split('[、.]',line,maxsplit=1)[0]
            item=NOTE_ITEM.match(line)
            if not (item and active==chapter and item[1]==number and metric in label_key(item[2])):
                continue
            readings=[]
            statements={}
            split=[]
            carrying=[]
            for table in blocks[pos+1:]:
                text=compact(table.get('text'))
                if NOTE_CHAPTER.match(text) or NOTE_ITEM.match(text):break
                if 'rows' not in table:
                    from .direct_balance_change_coverage import direct_business_cause
                    cause=direct_business_cause(text,metric,end,sources.issuer,current-opening,dated_note=True)
                    if cause:
                        try:
                            _,positions=note_item_authority(blocks,table['index'],label_key(item[2]),sources.issuer,end)
                            evidence={*refs,*(f'{rel}#docx/p/{j}' for j in [*positions,table['index']])}
                            actual_sources(sources,evidence,check_paragraphs=True)
                            statements.setdefault(cause,set()).update(evidence)
                        except AmbiguousNote:
                            pass
                    continue
                try:
                    scale,where=note_item_authority(blocks,table['index'],label_key(item[2]),sources.issuer,end)
                    extra,legend=attached_note_declarations(blocks,[table],sources.issuer,end,'point',scale)
                    head=table['rows'][:2] if len(table['rows'])>1 and not compact(table['rows'][1][0]) else table['rows'][:1]
                    require(header_basis_safe(head,sources.issuer,'consolidated') and
                            (not legend or not any(compact(v) in EMPTY for row in table['rows'][len(head):] for v in row[1:])))
                    local={*refs,*(f'{rel}#docx/p/{j}' for j in [*where,*extra])}
                    local.update(reference(rel,table,r,c,r<len(head)) for r,row in enumerate(table['rows']) for c in range(len(row)))
                    actual_sources(sources,local)
                    if equity:
                        from .direct_equity_change_analysis import endpoint_limits, note_movements
                        try:
                            limits=endpoint_limits(blocks,set(where),extra,end)
                            gross=note_movements(table,rel,scale,current,opening,limits)
                            operands={src for *_,src in gross.members}
                            readings.append((3,gross.description(operands),local,gross,operands))
                            continue
                        except AmbiguousNote:
                            pass
                    segment=dated_members(table,scale,rel)
                    if segment:
                        split.append((segment,local))
                        continue
                    axes=carrying_axes(table,scale,rel)
                    if axes:
                        carrying.append((axes,local))
                        continue
                    level,result,operands=table_reading(table,metric,scale,current,opening,rel)
                    readings.append((level,result,local,None,operands))
                except AmbiguousNote:
                    continue
            if split:
                try:
                    summary,operands=paired_parts(split,current,opening)
                    readings.append((1,summary,set().union(*(refs for part,refs in split)),None,operands))
                except AmbiguousNote:
                    pass
            if carrying:
                try:
                    summary,operands=carrying_explanation(carrying,current,opening)
                    readings.append((2,summary,set().union(*(refs for part,refs in carrying)),None,operands))
                except AmbiguousNote:
                    pass
            versions.append(readings)
            causes.append(statements)
    if len(versions)!=1:
        return '',[],'',[],None,set()
    stated,source=next(iter(causes[0].items())) if len(causes[0])==1 else ('',set())
    if not versions[0]:
        return '',[],stated,sorted(source),None,set()
    items=versions[0]
    level=max(x[0] for x in items)
    best=[x for x in items if x[0]==level]
    if len({x[1] for x in best})!=1:return '',[],stated,sorted(source),None,set()
    amounts={x[3] for x in best if x[3] is not None}
    gross=amounts.pop() if len(amounts)==1 else None
    return best[0][1],sorted(set().union(*(x[2] for x in best))),stated,sorted(source),gross,set().union(*(x[4] for x in best))
