"""Read carrying values by asset class, with opening and closing primary-statement controls."""
import re
from .direct_component_note import EMPTY, reference, require
from .direct_note_backed_series import note_item_authority
from .direct_source_facts import CONTINUATION,FOREIGN,NOTE_CHAPTER,NOTE_ITEM,UNIT,amount,compact,label_key


OPEN={'年初数','年初余额','期初数','期初余额'}
CLOSE={'期末余额','期末数'}
SECTIONS={
    'cost':{'固定资产原值合计','固定资产原价合计','原值合计'},
    'depreciation':{'固定资产折旧合计','累计折旧合计'},
    'before_impairment':{'固定资产账面净值','固定资产账面净值合计'},
    'impairment':{'固定资产减值准备合计','减值准备合计'},
    'carrying':{'固定资产账面价值','固定资产账面价值合计','账面价值合计'},
}


def cells(rel,table,row,columns,refs,scale):
    refs.add(reference(rel,table,row,0))
    result=[]
    for c in columns:
        raw=compact(table['rows'][row][c])
        number=amount(raw)
        require(number is not None or raw in EMPTY)
        refs.add(reference(rel,table,row,c))
        result.append(None if number is None else number*scale)
    return result


def zero_origin(raw, formula):
    if amount(raw) is not None:
        return '原列0元'
    marker='空白' if not compact(raw) else '短横线'
    return f'原列{marker}，{formula}，按该表勾稽为0.00元'


def inventory(rel,table,scale,refs,*,zero_evidence=None,amount_refs=None):
    rows=table['rows']
    if len(rows)<4 or not rows[0] or compact(rows[0][0]) not in ('项目','类别'):
        return None
    labels=list(map(compact,rows[1]))
    if not {'账面余额','跌价准备','账面价值'}<=set(labels):
        return None
    periods={compact(v) for v in rows[0][1:] if compact(v)}
    require(len(periods)==1 and (periods<=OPEN or periods<=CLOSE))
    columns=[]
    for title in ('账面余额','跌价准备','账面价值'):
        require(labels.count(title)==1)
        c=labels.index(title)
        refs.add(reference(rel,table,1,c,True))
        columns.append(c)
    refs.update(reference(rel,table,0,c,True) for c in range(1,len(rows[0])) if compact(rows[0][c]))
    entries={}
    subtotal=[0,0,0]
    exact=True
    for r in range(2,len(rows)):
        require(len(rows[r])>max(columns))
        name=compact(rows[r][0])
        require(name and name not in entries)
        values=cells(rel,table,r,columns,refs,scale)
        gross,allowance,carrying=values
        from .direct_closed_statement_details import exact_money
        printed=amount(rows[r][columns[2]])
        exact=exact and (printed is None or exact_money(printed,scale))
        if any(v is not None for v in values):
            require(gross is not None and carrying is not None and gross-(allowance or 0)==carrying)
        if name in ('合计','总计'):
            require(r==len(rows)-1 and subtotal==[v or 0 for v in values] and carrying is not None)
            if exact and periods<=CLOSE:
                # Inventory carrying amounts are nonnegative. Every outstanding
                # component must be zero once the other items exhaust the total.
                entries={k:(v if v is not None else 0) for k,v in entries.items()}
            if zero_evidence is not None and periods<=CLOSE:
                # This table has one dated group spanning gross, allowance and net carrying amounts.
                operands={reference(rel,table,i,c) for i in range(2,len(rows)) for c in columns
                          if amount(rows[i][c]) is not None}
                for i,row in enumerate(rows[2:-1],2):
                    key=compact(row[0])
                    if entries[key]==0:
                        raw=row[columns[2]]
                        origin=zero_origin(raw,'其余非负账面价值项目已用尽合计')
                        printed={reference(rel,table,i,c) for c in columns if amount(row[c]) is not None}
                        used=printed if amount(raw) is not None else operands|{reference(rel,table,i,columns[2])}
                        zero_evidence[key]=(used,f'{key}账面价值{origin}')
            return ('opening' if periods<=OPEN else 'closing'),carrying,entries
        require(not re.search('小计|其中',name))
        subtotal=[s+(v or 0) for s,v in zip(subtotal,values)]
        entries[name]=carrying
        if amount_refs is not None and periods<=CLOSE and carrying is not None:
            amount_refs[name]=(reference(rel,table,r,columns[2]),)
    return None


def fixed_asset_table(rel,table,scale,sections,axis,refs):
    rows=table['rows']
    if not rows or not rows[0]:
        return None
    head=list(map(compact,rows[0]))
    if head[0] not in ('类别','项目') or len([v for v in head if v in OPEN])!=1 or len([v for v in head if v in CLOSE])!=1:
        return None
    columns=[next(i for i,v in enumerate(head) if v in role) for role in (OPEN,CLOSE)]
    if not axis and not any(r and label_key(r[0]) in SECTIONS['cost'] for r in rows[1:]):
        return None
    require(len(rows)>1 and all(len(r)>max(columns) for r in rows[1:]))
    refs.update(reference(rel,table,0,c,True) for c in columns)
    for r in range(1,len(rows)):
        label=label_key(rows[r][0])
        matched=next((k for k,terms in SECTIONS.items() if label in terms),None)
        values=cells(rel,table,r,columns,refs,scale)
        if matched:
            require(matched not in sections and all(v is not None for v in values))
            axis=matched
            sections[axis]=(values,{})
        else:
            name='房屋、建筑物' if label=='房屋及建筑物' else label
            require(axis and name and name not in sections[axis][1])
            sections[axis][1][name]=values
    return axis


def validate_fixed(sections,closing,opening):
    require(set(SECTIONS)<=set(sections))
    for totals,details in sections.values():
        require(details and totals==[sum((v[i] or 0) for v in details.values()) for i in (0,1)])
    require(sections['carrying'][0]==[opening,closing])
    for i in (0,1):
        require(sections['cost'][0][i]-sections['depreciation'][0][i]==sections['before_impairment'][0][i] and
                sections['before_impairment'][0][i]-sections['impairment'][0][i]==sections['carrying'][0][i])
    carrying=sections['carrying'][1]
    for axis in ('cost','depreciation','before_impairment','impairment'):
        require(set(sections[axis][1])==set(carrying))
    for name,pair in carrying.items():
        for i,value in enumerate(pair):
            gross,depreciation,net,loss=[sections[axis][1][name][i] for axis in ('cost','depreciation','before_impairment','impairment')]
            require((gross or 0)-(depreciation or 0)==(net or 0) and (net or 0)-(loss or 0)==(value or 0))
    return {name:values[1] for name,values in carrying.items()}


def fixed_summary(rel,b,scale,refs):
    from .direct_closed_statement_details import exact_money
    head=list(map(compact,b['rows'][0]))
    matches=[(i,role) for role,labels in [('closing',{'期末账面价值'}),('opening',{'期初账面价值','年初账面价值'})]
             for i,h in enumerate(head) if h in labels]
    if not matches or head[0]!='项目':
        return None
    require(len(matches)==1)
    col,role=matches[0];rows=b['rows'];names=[compact(row[0]) for row in rows[1:]]
    if len(names)!=3 or set(names)!={'固定资产','固定资产清理','合计'} or names[-1]!='合计':
        return None
    vals={k:amount(row[col]) for k,row in zip(names,rows[1:])}
    require(all(v is not None or compact(row[col]) in EMPTY for v,row in zip(vals.values(),rows[1:])))
    require(all(v is None or exact_money(v,scale) for v in vals.values()) and
            vals['合计'] is not None and vals['固定资产'] is not None)
    residual=(vals['合计']-vals['固定资产'])*scale
    require(residual>=0 and (vals['固定资产清理'] is None or vals['固定资产清理']*scale==residual))
    refs.add(reference(rel,b,0,col,True))
    refs.update(reference(rel,b,r,c) for r in range(1,len(rows)) for c in (0,col))
    raw=rows[names.index('固定资产清理')+1][col]
    return role,vals['合计']*scale,residual,raw


def carrying_members(rel,blocks,start,issuer,metric,end,closing,opening,*,zero_evidence=None,amount_refs=None):
    periods={}
    sections={}
    refs=set()
    axis=None
    in_schedule=True
    summary={};precise_net=True
    net_cells=set()
    net_classes={}
    cleanup_evidence=None
    for b in blocks[start+1:]:
        if 'rows' not in b:
            line=compact(b.get('text',''))
            if NOTE_ITEM.match(line) or NOTE_CHAPTER.match(line):
                break
            require(not (FOREIGN.search(line) and UNIT.search(line)))
            if line and not CONTINUATION.fullmatch(line.strip('():')) and not (line.startswith('单位') and UNIT.search(line)):
                in_schedule=(metric=='存货' and label_key(line)=='存货分类' or
                             metric=='固定资产' and label_key(line) in ('固定资产情况','固定资产明细','固定资产分类列示','固定资产'))
            continue
        rows=b['rows']
        if not in_schedule or not rows or not rows[0]:
            continue
        scale,positions=note_item_authority(blocks,b['index'],metric,issuer,end)
        local=set()
        if metric=='存货':
            result=inventory(rel,b,scale,local,zero_evidence=zero_evidence,amount_refs=amount_refs)
            if result is None:
                continue
            role,total,details=result
            require(role not in periods)
            periods[role]=(total,details)
        else:
            facts=fixed_summary(rel,b,scale,local)
            if facts:
                date_axis,total,cleanup_amount,raw=facts
                require(date_axis not in summary);summary[date_axis]=(total,cleanup_amount)
                if zero_evidence is not None and date_axis=='closing' and cleanup_amount==0:
                    origin=zero_origin(raw,'合计扣除同列固定资产后余额为零')
                    cleanup_evidence=(local.copy(),'固定资产清理账面价值'+origin)
                refs.update(local);refs.update(f'{rel}#docx/p/{i}' for i in positions)
                continue
            from .direct_closed_statement_details import exact_money
            current_axis=axis
            hdr=list(map(compact,b['rows'][0]));ending=[i for i,v in enumerate(hdr) if v in CLOSE]
            if len(ending)==1:
                for r,row in enumerate(b['rows'][1:],1):
                    short=label_key(row[0])
                    current_axis=next((k for k,terms in SECTIONS.items() if short in terms),current_axis)
                    if current_axis=='carrying':
                        n=amount(row[ending[0]])
                        precise_net=precise_net and (compact(row[ending[0]]) in EMPTY or exact_money(n,scale))
                        if zero_evidence is not None:
                            ref=reference(rel,b,r,ending[0])
                            if n is not None:
                                net_cells.add(ref)
                            if short not in SECTIONS['carrying']:
                                name='房屋、建筑物' if short=='房屋及建筑物' else short
                                net_classes[name]=(ref,row[ending[0]])
            section=fixed_asset_table(rel,b,scale,sections,axis,local)
            if section is None:
                continue
            axis=section
        refs.update(local)
        refs.update(f'{rel}#docx/p/{i}' for i in positions)
    if metric=='存货':
        require(set(periods)=={'opening','closing'} and periods['opening'][0]==opening and periods['closing'][0]==closing)
        return periods['closing'][1],refs
    values=validate_fixed(sections,closing,opening)
    if amount_refs is not None:
        amount_refs.update({name:(cell,) for name,(cell,raw) in net_classes.items() if amount(raw) is not None})
    if precise_net and sum(value for value in values.values() if value is not None)==closing:
        values={name:(v if v is not None else 0) for name,v in values.items()}
    if zero_evidence is not None:
        for name,(ref,raw) in net_classes.items():
            if values.get(name)==0:
                origin=zero_origin(raw,'其余非负类别账面价值已用尽合计')
                operands={ref} if amount(raw) is not None else net_cells|{ref}
                zero_evidence[name]=(operands,f'{name}的固定资产账面价值{origin}')
    if (set(summary)=={'closing','opening'} and summary['closing'][0]==closing and summary['opening'][0]==opening
            and '固定资产清理' not in values):
        values['固定资产清理']=summary['closing'][1]
        if cleanup_evidence is not None:
            zero_evidence['固定资产清理']=cleanup_evidence
    return values,refs
