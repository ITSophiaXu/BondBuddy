"""Reconcile operating and asset schedules with their own primary statements and note details."""
import re
from decimal import Decimal
from urllib.parse import unquote
from openpyxl.utils.cell import coordinate_to_tuple

from .direct_component_note import AmbiguousNote, reference, require
from .direct_component_share import REPORT_WINDOW, SCHEDULE_PREFIX
from .direct_financial_ratio_schedules import LOCAL_DECLARATION, NAMED_SUBJECT, UNRESOLVED_BASIS, schedule_context
from .direct_income_formulas import book_proof,cell,read_fact,workbook_rows
from .direct_narrative_series import NON_STATUTORY, OTHER_COMPANY, THIRD_PARTY, agrees
from .direct_note_backed_series import note_item_authority
from .direct_note_carrying_schedules import carrying_members
from . import direct_segment_note
from .direct_source_facts import (CONTINUATION, FOREIGN, HEADERS, NOTE_ITEM, UNIT, UNIT_SCALE,
                                  amount, compact, headers, label_key, metadata, periods, scopes)


TOTAL = {'合计','总计'}
DASH = {'','—','–','-','－'}
RATIO = {'占比','比例','占比(%)','比例(%)'}
ASSETS = {'货币资金','存货','固定资产'}
METRICS = re.compile(r'(营业收入|营业成本|财务费用|投资收益|营业外收入|营业外支出|营业毛利润及毛利率|货币资金|存货|固定资产)'
                     r'(?:的)?(?:构成|分类|明细|情况)(?:情况|列示)?表?')
TARGET = 'input.json#target/details/target_reporting_periods'


def caption_metric(title, issuer):
    line=compact(title).replace(issuer,'发行人')
    if OTHER_COMPANY.search(line) or THIRD_PARTY.search(line) or NON_STATUTORY.search(line):
        return None
    head=SCHEDULE_PREFIX.sub('',line,count=1)
    head=REPORT_WINDOW.sub('',head,count=1)
    head=re.sub(r'^(?:发行人|本公司|本集团)(?:的)?','',head)
    head=REPORT_WINDOW.sub('',head,count=1)
    match=METRICS.fullmatch(head)
    return match[1] if match else None


def layout(block, meta, metric):
    rows=block['rows']
    ordinary=headers(rows,meta)
    if not ordinary:
        return None
    h,first,dated_cols,_=ordinary
    if metric=='营业毛利润及毛利率' and h+1<len(rows) and len(rows[h+1])>1 and compact(rows[h+1][1]) in ('毛利润','毛利'):
        first=h+2
    if not dated_cols or first>=len(rows) or any(not row for row in rows[h:]) or compact(rows[-1][0]) not in TOTAL:
        return None
    by_day={}
    for col,(day,kind) in dated_cols.items():
        if kind!=('point' if metric in ASSETS else 'flow') or any(col>=len(row) for row in rows[h:]):
            return None
        sub=compact(rows[h+1][col]) if first>h+1 else '金额'
        if sub in RATIO:
            measure='share'
        elif sub=='毛利率' and metric=='营业毛利润及毛利率':
            measure='margin'
        elif sub in ('金额','余额','毛利润','毛利'):
            measure='amount'
        else:
            return None
        fields=by_day.setdefault(day,{})
        if measure in fields or (block['coords'][h][col] is None):
            return None
        fields[measure]=col
    if len(by_day)<2 or any('amount' not in fields for fields in by_day.values()):
        return None
    return h,first,by_day


def statement_total(sources,metric,scope,day,current,refs):
    if metric=='营业毛利润及毛利率':
        revenue,_=read_fact(sources,'营业收入',scope,day,day,current,refs)
        cost,_=read_fact(sources,'营业成本',scope,day,day,current,refs)
        require(revenue>0)
        return revenue-cost,(revenue-cost)*100/revenue
    value,_=read_fact(sources,metric,scope,day,day,current,refs,topic='balance' if metric in ASSETS else 'income')
    return value,Decimal(100) if value else None


def compatible_difference(revenue,cost,printed,unit):
    """Compare independently rounded historical amounts at their actual published precision."""
    numbers=[(amount(f['value']),UNIT_SCALE[f['unit']]) for f in (revenue,cost)]
    numbers.append((amount(printed),UNIT_SCALE[unit]))
    if any(n is None for n,_ in numbers):
        return False
    revenue_value,cost_value,reported=(n*scale for n,scale in numbers)
    tolerance=sum(Decimal(1).scaleb(n.as_tuple().exponent)*scale/2 for n,scale in numbers)
    return abs(revenue_value-cost_value-reported)<tolerance


def first_tables(blocks,start):
    """A numbered note starts its main schedule. Later named sub-schedules have distinct meanings."""
    for block in blocks[start+1:]:
        if 'rows' in block:
            yield block
            continue
        line=compact(block.get('text',''))
        if not line or CONTINUATION.fullmatch(line.strip('():')) or UNIT.search(line) and line.startswith('单位'):
            continue
        return


def statement_comparator(sources,metric,end,kind,refs):
    """Read the comparative amount from the very same printed statement row as the target amount."""
    topic='balance' if kind=='point' else 'income'
    facts=sources.series.formal_current(metric,'consolidated',end,kind,topic)
    require(len(facts)==1)
    fact,=facts
    refs.update(book_proof(sources,fact,metric,end,kind,topic))
    rel,suffix=fact['source'].split('#xlsx/')
    sheet,address=suffix.rsplit('/',1)
    rows=workbook_rows(sources,rel,unquote(sheet))[unquote(sheet)]
    row,col=(n-1 for n in coordinate_to_tuple(address))
    labels=[i for i,v in enumerate(rows[row][:col]) if label_key(v)==metric]
    require(len(labels)==1)
    label,=labels
    headers=[i for i,record in enumerate(rows[:row]) if len(record)>col and compact(record[label]) in HEADERS]
    require(headers)
    h=headers[-1]
    allowed={'期初余额','年初余额','上年末余额','年初数','期初数'} if kind=='point' else {'上期金额','上期发生额','上年同期','上年同期金额'}
    end_of_axis=next((c for c in range(label+1,len(rows[h])) if compact(rows[h][c]) in HEADERS),len(rows[h]))
    require(col<end_of_axis)
    previous_year=int(end[:4])-1
    prior_day=f'{previous_year}-12-31' if kind=='point' else str(previous_year)+end[4:]
    comparisons=[c for c in range(label+1,end_of_axis) if compact(rows[h][c]) in allowed or
                 [(d,k) for d,k,_ in periods(rows[h][c])]==[(prior_day,kind)]]
    require(len(comparisons)==1)
    c,=comparisons
    require(c!=col and c<len(rows[row]))
    value=amount(rows[row][c])
    require(value is not None)
    prefix=fact['source'].rsplit('/',1)[0]
    refs.update([cell(prefix,row,c),cell(prefix,h,c)])
    return value*UNIT_SCALE[fact['unit']]


def proof_of_members(rel,blocks,start,sources,metric,end,total):
    header=None
    signed=Decimal(0)
    prior_sum=Decimal(0)
    details={}
    refs=set()
    for table in first_tables(blocks,start):
        scale,positions=note_item_authority(blocks,table['index'],metric,sources.issuer,end)
        refs.update(f'{rel}#docx/p/{i}' for i in positions)
        rows=table['rows']
        require(rows and all(rows))
        head=tuple(map(compact,rows[0]))
        require(head and head[0] in ('项目','类别',metric+'的来源','产生'+metric+'的来源'))
        require(header is None or head==header)
        header=head
        columns=[i for i,v in enumerate(head) if v in (
            ('期末余额','期末数','期末','期末账面价值') if metric in ASSETS else ('本期','本期金额','本期发生额'))]
        require(len(columns)==1)
        col,=columns
        comparison_labels={'年初数','年初余额','期初数','期初余额','上年年末余额'} if metric in ASSETS else {'上期金额','上期发生额','上年同期金额'}
        previous=[i for i,v in enumerate(head) if v in comparison_labels]
        require(len(previous)==1)
        p,=previous
        refs.add(reference(rel,table,0,col,True))
        refs.add(reference(rel,table,0,p,True))
        for r,row in enumerate(rows[1:],1):
            require(len(row)==len(head))
            label=compact(row[0])
            value=amount(row[col])
            prior=amount(row[p])
            refs.update(reference(rel,table,r,k) for k in (0,col,p))
            if label in TOTAL:
                require(r==len(rows)-1 and value is not None and signed==value*scale and abs(signed-total)<Decimal('.005'))
                other=statement_comparator(sources,metric,end,'point' if metric in ASSETS else 'flow',refs)
                require(prior is not None and prior_sum==prior*scale and abs(prior_sum-other)<Decimal('.005') and prior_sum!=signed)
                return details,refs
            if metric=='货币资金' and label=='现金':
                label='库存现金'
            require(label and label not in details and not re.search('其中|小计|合计',label))
            require(value is not None or compact(row[col]) in DASH)
            require(prior is not None or compact(row[p]) in DASH)
            if value is not None:
                signed+=(-value if label.startswith('减:') else value)*scale
            if prior is not None:
                prior_sum+=(-prior if label.startswith('减:') else prior)*scale
            details[label]=None if value is None else value*scale
    raise AmbiguousNote()


def note_members(sources,metric,day,total):
    matches=[]
    for rel,blocks in sources.notes:
        for i,b in enumerate(blocks):
            match=NOTE_ITEM.match(compact(b.get('text','')))
            if match and label_key(match[2])==metric:
                try:
                    if metric in ('存货','固定资产'):
                        refs=set()
                        previous=statement_comparator(sources,metric,day,'point',refs)
                        detail,evidence=carrying_members(rel,blocks,i,sources.issuer,metric,day,total,previous)
                        matches.append((detail,refs|evidence))
                    else:
                        matches.append(proof_of_members(rel,blocks,i,sources,metric,day,total))
                except AmbiguousNote:
                    continue
    return matches[0] if len(matches)==1 else ({},set())


def identify(sources,block,metric,meta,unit,periods_by_col):
    table=block['rows']
    possible=[meta['scope']] if meta['scope'] else ['consolidated','parent']
    winners=[]
    for scope in possible:
        evidence=set()
        try:
            changing=[d for d in periods_by_col if sources.series.pairs.get((scope,d)) not in (None,d)]
            require(len(changing)==1)
            old,=changing
            for day,fields in periods_by_col.items():
                value,rate=statement_total(sources,metric,scope,day,False,evidence)
                printed=table[-1][fields['amount']]
                if not agrees(value/UNIT_SCALE[unit],printed):
                    require(metric=='营业毛利润及毛利率')
                    _,sales=read_fact(sources,'营业收入',scope,day,day,False,evidence)
                    _,cost=read_fact(sources,'营业成本',scope,day,day,False,evidence)
                    require(compatible_difference(sales,cost,printed,unit))
                for measure,col in fields.items():
                    if measure!='amount':
                        require(rate is not None and agrees(rate,compact(table[-1][col]).rstrip('%')))
                evidence.update(sources.cell(block,len(table)-1,col) for col in fields.values())
            winners.append((scope,old,evidence))
        except AmbiguousNote:
            continue
    if len(winners)!=1:
        return None
    scope,old,evidence=winners[0]
    end=sources.series.pairs[scope,old]
    try:
        now,rate=statement_total(sources,metric,scope,end,True,evidence)
    except AmbiguousNote:
        return None
    return scope,old,end,now,rate,evidence


def share_denominator(rows, row, candidates, dates):
    """Reproduce each old share at its printed precision before rolling its denominator."""
    matches=[]
    for candidate in candidates:
        verified=False
        for fields in dates.values():
            if 'share' not in fields:
                break
            numerator=amount(rows[row][fields['amount']])
            raw=compact(rows[row][fields['share']]).rstrip('%')
            denominator=amount(rows[candidate][fields['amount']])
            if numerator is None and raw in DASH:
                continue
            if numerator is None or not denominator or amount(raw) is None or not agrees(numerator*100/denominator,raw):
                break
            verified=True
        else:
            if verified:
                matches.append(candidate)
    return matches[0] if len(matches)==1 else None


def preserve_schedule(builder,block,metric,plan,refs):
    """Keep the original dated column together when its issuer, scope or controls cannot be proved."""
    header,first,dates=plan
    changing={before for (_,before),end in builder.pairs.items() if before!=end}
    seen=set()
    for day,fields in dates.items():
        if day not in changing:
            continue
        for col in fields.values():
            for r in [header,*range(first,len(block['rows']))]:
                c=block['coords'][r][col]
                if c is None:
                    continue
                loc=f'docx/t/{block["index"]}/{r}/{c}'
                if loc in seen:
                    continue
                seen.add(loc)
                old=block['rows'][r][col]
                physical=builder.facts.component_shares.cell(block,r,col)
                kind='period_header' if r==header else 'table_cell'
                builder.add('unchanged',kind,loc,old,'original_schedule_controls_unverified',new=old,
                            refs=sorted({*refs,physical}),extra=dict(statement_schedule=metric,disclosed_gap=True))
    if seen:
        builder.limits.append(dict(location=sorted(seen)[0],reason='original_schedule_controls_unverified',
                                   label=metric,evidence=sorted(refs)))
    return True


def bind(builder,block,context):
    from .direct_obligations import relabel, shown

    sources=builder.facts.component_shares
    nearby=schedule_context(sources,block)
    captions=[(i,s,caption_metric(s,sources.issuer)) for i,s in nearby if caption_metric(s,sources.issuer)]
    if not captions or len({metric for _,_,metric in captions})!=1:
        return False
    i,_,metric=captions[-1]
    units=[(n,u) for n,s in nearby if n>=i for u in UNIT.findall(s)]
    meta=metadata(context,sources.issuer)
    plan=layout(block,meta,metric)
    if not plan:
        return False
    section=block.get('entity_section')
    local_refs={TARGET,sources.para(i),*(sources.para(n) for n,_ in units)}
    if section:
        local_refs.add(sources.para(section['index']))
    explicit=set()
    unsafe=bool(section and section['name']!=sources.issuer or meta['issuer'] not in (None,sources.issuer))
    for n,line in nearby:
        line=line.replace(sources.issuer,'发行人')
        marks=scopes(line)
        if n==i or marks or LOCAL_DECLARATION.match(line):
            local_refs.add(sources.para(n))
            explicit.update(marks)
        if (any(p.search(line) for p in (FOREIGN,NON_STATUTORY,OTHER_COMPANY,THIRD_PARTY,UNRESOLVED_BASIS)) or
                any(owner not in ('发行人','本集团','本公司') for owner in NAMED_SUBJECT.findall(line))):
            unsafe=True
    if unsafe or len(explicit)>1 or len({u for _,u in units})!=1:
        return preserve_schedule(builder,block,metric,plan,local_refs)
    if explicit:
        meta['scope']=next(iter(explicit))
    elif sources.scope_refs:
        meta['scope']='consolidated'
        local_refs.update(sources.scope_refs)
    else:
        meta['scope']=None
    unit=units[0][1]
    h,first,dates=plan
    witness=identify(sources,block,metric,meta,unit,dates)
    if not witness:
        return preserve_schedule(builder,block,metric,plan,local_refs)
    scope,before,end,total,rate,refs=witness
    rows=block['rows']
    fields=dates[before]
    for c in fields.values():
        if any(block['coords'][r][c] is None or amount(compact(rows[r][c]).rstrip('%')) is None and
               compact(rows[r][c]) not in DASH for r in range(first,len(rows))):
            return False
    segments=None
    members,detail_refs={},set()
    if scope=='consolidated':
        if metric in direct_segment_note.METRICS:
            labels=[row[0] for row in rows[first:-1]]
            segments,detail_refs=direct_segment_note.verified_rows(sources,end,labels)
        else:
            members,detail_refs=note_members(sources,metric,end,total)
    refs.update(local_refs)
    coords=block['coords']
    prefix=f'docx/t/{block["index"]}'
    done=set()
    for measure,c in fields.items():
        header=f'{prefix}/{h}/{coords[h][c]}'
        header_refs={*refs,f'{sources.base}#{header}'}
        if header not in done:
            old=rows[h][c]
            new=relabel(old,before,end,'point' if metric in ASSETS else 'flow')
            builder.add('ready','period_header',header,old,'matched_statement_schedule_period',
                        refs=sorted(header_refs),new=new,extra=dict(statement_schedule=metric))
            done.add(header)
        for r in range(first,len(rows)):
            loc=f'{prefix}/{r}/{coords[r][c]}'
            old=rows[r][c]
            label=compact(rows[r][0])
            evidence={*header_refs,sources.cell(block,r,0),sources.cell(block,r,c)}
            if r==len(rows)-1:
                value=total if measure=='amount' else rate
            else:
                evidence.update(detail_refs)
                if segments is not None:
                    row,owner=segments[r-first]
                    divisor=total
                    if measure=='share' and row is not None:
                        choices=[len(rows)-1]
                        if owner is not None:
                            choices.append(first+owner)
                        selected=share_denominator(rows,r,choices,dates)
                        divisor=None
                        if selected is not None:
                            divisor=total if selected==len(rows)-1 else direct_segment_note.value_for(
                                segments[selected-first][0],metric,'amount',None)
                            for periods_fields in dates.values():
                                for rr,cc in ((r,periods_fields['amount']),(r,periods_fields['share']),(selected,periods_fields['amount'])):
                                    evidence.add(sources.cell(block,rr,cc))
                    value=direct_segment_note.value_for(row,metric,measure,divisor)
                else:
                    value=members.get(label)
                    if measure!='amount':
                        value=value*100/total if value is not None and total and measure=='share' else None
            if value is None:
                new=f'本期未核实（原{before}列示{old if old else "空白"}）'
                builder.add('ready','table_cell',loc,old,'statement_schedule_detail_unverified',refs=sorted(evidence),
                            new=new,extra=dict(statement_schedule=metric,disclosed_gap=True))
                op=builder.operations[-1]
                op.update(host_authorized=True,field_binding=dict(kind='historical_gap',old=old,new=new,period=before))
                builder.limits.append(dict(location=loc,obligation_id=op['obligation_id'],label=label,period=end,
                                           reason='new_period_cell_disclosed_as_unverified',evidence=sorted(evidence)))
            else:
                sample=compact(old).rstrip('%')
                new=shown(dict(value=value,unit='元'),'元' if measure!='amount' else unit,sample)
                if measure=='amount':
                    from .direct_amount_display import original_grouping
                    new,style_refs=original_grouping(block,r,c,first,{f['amount'] for f in dates.values()},new,sources.base)
                    evidence.update(style_refs)
                if measure!='amount' and compact(old).endswith('%'):
                    new+='%'
                if amount(sample)==amount(compact(new).rstrip('%')):
                    new=old
                builder.add('unchanged' if new==old else 'ready','table_cell',loc,old,'matched_statement_schedule_fact',
                            refs=sorted(evidence),new=new,extra=dict(statement_schedule=metric))
    if metric in direct_segment_note.METRICS:
        from .direct_segment_disclosure_records import register
        register(sources,block,metric,unit,plan,witness,segments,detail_refs)
    return True
