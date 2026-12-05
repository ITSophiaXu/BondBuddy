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
from .direct_protection_plan import comparative_gap_text, printed_comparative
from . import direct_segment_note
from .direct_source_facts import (CONTINUATION, FOREIGN, HEADERS, NOTE_CHAPTER, NOTE_ITEM, UNIT, UNIT_SCALE,
                                  amount, compact, headers, label_key, metadata, periods, scopes)


TOTAL = {'合计','总计'}
DASH = {'','—','–','-','－'}
RATIO = {'占比','比例','占比(%)','比例(%)'}
ASSETS = {'货币资金','存货','固定资产'}
LIABILITIES = '负债合计'
LIABILITY_ROWS = {'流动负债':'流动负债合计','非流动负债':'非流动负债合计',
                  '流动负债合计':'流动负债合计','非流动负债合计':'非流动负债合计',LIABILITIES:LIABILITIES}
POINT_METRICS = ASSETS | {LIABILITIES}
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
    if re.fullmatch(r'负债结构(?:情况)?表?',head):
        return LIABILITIES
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
    if not dated_cols or first>=len(rows) or any(not row for row in rows[h:]):
        return None
    if metric==LIABILITIES:
        labels=[LIABILITY_ROWS.get(compact(row[0])) for row in rows[first:]]
        if len(labels)!=3 or labels[-1]!=LIABILITIES or set(labels)!=set(LIABILITY_ROWS.values()):
            return None
    elif compact(rows[-1][0]) not in TOTAL:
        return None
    by_day={}
    for col,(day,kind) in dated_cols.items():
        if kind!=('point' if metric in POINT_METRICS else 'flow') or any(col>=len(row) for row in rows[h:]):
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
    value,_=read_fact(sources,metric,scope,day,day,current,refs,topic='balance' if metric in POINT_METRICS else 'income')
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


def statement_comparator(sources,metric,end,kind,refs,scope='consolidated',*,fact=None):
    """Read the comparative amount from the very same printed statement row as the target amount."""
    fact=statement_comparator_fact(sources,metric,end,kind,refs,scope,fact=fact)
    return amount(fact['value'])*UNIT_SCALE[fact['unit']]


def statement_comparator_fact(sources,metric,end,kind,refs,scope='consolidated',*,fact=None,conflict=None):
    """Keep the original cell, period and currency when the display precision is material."""
    from .direct_income_formulas import OPEN
    from .direct_statement_comparative_axis import actual_flow_header, comparable_columns, select_point_comparative
    topic='balance' if kind=='point' else 'income'
    facts=sources.series.formal_current(metric,scope,end,kind,topic)
    if fact is None:
        require(len(facts)==1)
        fact,=facts
    else:
        require(fact in facts)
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
    allowed=OPEN if kind=='point' else {'上期金额','上期发生额','上年同期','上年同期金额'}
    end_of_axis=next((c for c in range(label+1,len(rows[h])) if compact(rows[h][c]) in HEADERS),len(rows[h]))
    require(col<end_of_axis)
    previous_year=int(end[:4])-1
    prior_day=f'{previous_year}-12-31' if kind=='point' else str(previous_year)+end[4:]
    comparisons=[c for c in range(label+1,end_of_axis) if compact(rows[h][c]) in allowed or
                 [(d,k) for d,k,_ in periods(rows[h][c])]==[(prior_day,kind)]]
    require(comparisons and col not in comparisons and max(comparisons)<len(rows[row]))
    prefix=fact['source'].rsplit('/',1)[0]
    meta=dict(issuer=sources.issuer,scope=scope,unit=fact['unit'])
    comparable_columns(rows,h,row,label,end_of_axis,(col,*comparisons),comparisons,meta,prefix,refs)
    if len(comparisons)==1:
        c,=comparisons
    else:
        require(kind=='point')
        c=select_point_comparative(sources,rows,h,label,col,comparisons,fact,end,refs,conflict)
    value=amount(rows[row][c])
    require(value is not None)
    refs.update([cell(prefix,row,c),cell(prefix,h,c)])
    comparison={**fact,'source':cell(prefix,row,c),'period':prior_day,'value':str(value)}
    if kind=='flow':
        comparison['actual_flow_pair']=(actual_flow_header(rows[h][c],prior_day,fact['unit'],allowed) and
            actual_flow_header(rows[h][col],end,fact['unit'],{'本期','本期金额','本期发生额'}))
    return comparison


def proof_of_members(rel,blocks,start,sources,metric,end,total,*,zero_evidence=None):
    header=None
    signed=Decimal(0)
    prior_sum=Decimal(0)
    details={}
    previous_amounts={}
    current_cells={}
    unprinted={}
    refs=set()
    exact=True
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
            if metric=='营业外收入' and value is not None:
                from .direct_closed_statement_details import exact_money
                exact=exact and exact_money(value,scale)
            prior=amount(row[p])
            refs.update(reference(rel,table,r,k) for k in (0,col,p))
            if label in TOTAL:
                require(r==len(rows)-1 and value is not None and signed==value*scale and abs(signed-total)<Decimal('.005'))
                other=statement_comparator(sources,metric,end,'point' if metric in ASSETS else 'flow',refs)
                require(prior is not None and prior_sum==prior*scale and abs(prior_sum-other)<Decimal('.005') and prior_sum!=signed)
                missing=[k for k,v in details.items() if v is None]
                if metric=='营业外收入' and exact and len(missing)==1 and all(not k.startswith('减:') for k in details):
                    from .direct_note_schedule_rollforward import actual_sources
                    actual_sources(sources,refs)
                    key=missing[0]
                    if zero_evidence is not None:
                        raw,gap_cell=unprinted[key]
                        operands={reference(rel,table,r,col),gap_cell}
                        operands.update(cell for refs_for_row in current_cells.values() for cell in refs_for_row)
                        known='、'.join(f'{name}{v:,.2f}元' for name,v in details.items() if v is not None)
                        marker='空白' if not compact(raw) else '短横线'
                        description=(f'{key}本期栏原列{marker}。按附注本期合计{signed:,.2f}元扣除'
                                     f'{known}，该项差额为0.00元')
                        zero_evidence[key]=(operands,description)
                    details[key]=Decimal(0)
                return details,refs,previous_amounts,current_cells
            if metric=='货币资金' and label=='现金':
                label='库存现金'
            require(label and label not in details and not re.search('其中|小计|合计',label))
            require(value is not None or compact(row[col]) in DASH)
            require(prior is not None or compact(row[p]) in DASH)
            if value is not None:
                signed+=(-value if label.startswith('减:') else value)*scale
                current_cells[label]=(reference(rel,table,r,col),)
            elif metric=='营业外收入':
                unprinted[label]=(row[col],reference(rel,table,r,col))
            if prior is not None:
                prior_sum+=(-prior if label.startswith('减:') else prior)*scale
            details[label]=None if value is None else value*scale
            if prior is not None:
                previous_amounts[label]=prior*scale
    raise AmbiguousNote()


def note_members(sources,metric,day,total,*,amount_refs=None,withheld_details=None):
    matches=[]
    for rel,blocks in sources.notes:
        for i,b in enumerate(blocks):
            match=NOTE_ITEM.match(compact(b.get('text','')))
            if match and label_key(match[2])==metric:
                try:
                    zeros={}
                    if metric in ('存货','固定资产'):
                        refs=set()
                        previous=statement_comparator(sources,metric,day,'point',refs)
                        closing_cells={}
                        detail,evidence=carrying_members(rel,blocks,i,sources.issuer,metric,day,total,previous,
                                                        zero_evidence=zeros,amount_refs=closing_cells)
                        matches.append((detail,refs|evidence,{},closing_cells,zeros))
                    else:
                        matches.append((*proof_of_members(rel,blocks,i,sources,metric,day,total,zero_evidence=zeros),zeros))
                except AmbiguousNote:
                    continue
    if len(matches)!=1:
        return {},set(),{}
    details,refs,previous,cells,zeros=matches[0]
    if zeros:
        from .direct_note_period_limits import source_columns
        columns=source_columns(sources,day)
        for label,(operands,description) in zeros.items():
            if columns.keys() & operands:
                details[label]=None
                if withheld_details is not None:
                    withheld_details[label]=(operands,description)
    if amount_refs is not None:
        amount_refs.update(cells)
    return details,refs,previous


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
                if metric==LIABILITIES and day==sources.series.pairs[scope,old]:
                    continue
                value,rate=statement_total(sources,metric,scope,day,False,evidence)
                printed=table[-1][fields['amount']]
                if metric==LIABILITIES:
                    printed=printed_comparative(printed,day)
                if not agrees(value/UNIT_SCALE[unit],printed):
                    require(metric=='营业毛利润及毛利率')
                    _,sales=read_fact(sources,'营业收入',scope,day,day,False,evidence)
                    _,cost=read_fact(sources,'营业成本',scope,day,day,False,evidence)
                    require(compatible_difference(sales,cost,printed,unit))
                for measure,col in fields.items():
                    if measure!='amount':
                        sample=printed_comparative(table[-1][col],day) if metric==LIABILITIES else table[-1][col]
                        require(rate is not None and agrees(rate,compact(sample).rstrip('%')))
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
            if numerator in (None,0) and raw in DASH:
                continue
            if numerator is None or not denominator or amount(raw) is None or not agrees(numerator*100/denominator,raw):
                break
            verified=True
        else:
            if verified:
                matches.append(candidate)
    return matches[0] if len(matches)==1 else None


def liability_rows(sources,block,first,dates,scope,end,unit):
    """Resolve the short labels only after both parts and their percentage basis reconcile."""
    from .direct_note_schedule_rollforward import actual_sources
    rows=block['rows'][first:]
    refs=set()
    require(end not in dates and all(set(cols)=={'amount','share'} for cols in dates.values()))
    for day in [*dates,end]:
        values={}
        precision=Decimal(0)
        for offset,row in enumerate(rows):
            printed=compact(row[0])
            value,fact=read_fact(sources,LIABILITY_ROWS[printed],scope,day,day,day==end,refs,topic='balance')
            values[printed]=value
            precision+=Decimal(1).scaleb(amount(fact['value']).as_tuple().exponent)*UNIT_SCALE[fact['unit']]/2
            label_ref=sources.cell(block,first+offset,0)
            require(label_ref)
            refs.add(label_ref)
        total=values[LIABILITIES]
        tolerance=Decimal('.01') if day==end else precision
        require(total>0 and abs(sum(values.values())-2*total)<=tolerance)
        if day!=end:
            cols=dates[day]
            for offset,row in enumerate(rows):
                numerator=values[compact(row[0])]
                require(agrees(numerator/UNIT_SCALE[unit],printed_comparative(row[cols['amount']],day)) and
                        agrees(numerator*100/total,compact(printed_comparative(row[cols['share']],day)).rstrip('%')))
                cells=[sources.cell(block,first+offset,c) for c in cols.values()]
                require(all(cells))
                refs.update(cells)
    actual_sources(sources,refs)
    return values,refs


def check_existing_liability_column(builder,block,first,fields,end,unit,members,refs):
    from .direct_note_schedule_rollforward import existing_period_gap, stage
    sources=builder.facts.component_shares
    entries=[]
    require(set(fields)=={'amount','share'})
    for metric,c in fields.items():
        for r,row in enumerate(block['rows'][first:],first):
            old=row[c]
            ref=sources.cell(block,r,c)
            require(ref)
            loc=ref.split('#',1)[1]
            matches=False
            if members:
                value=members[compact(row[0])]
                expected=value/UNIT_SCALE[unit] if metric=='amount' else value*100/members[LIABILITIES]
                matches=agrees(expected,compact(old).rstrip('%'))
            new=old if matches else existing_period_gap(old,end)
            entries.append(('table_cell',loc,old,new,None if matches else end))
    stage(builder,LIABILITIES,entries,refs)


def flag_comparative_differences(builder,block,first,dates,scope,end,unit,refs):
    """Keep the original comparative figures and identify differences in the same-date workbook column."""
    from .direct_asset_note_disclosures import opening
    from .direct_note_schedule_rollforward import actual_sources
    prior=opening(end)
    if prior not in dates:
        return
    sources=builder.facts.component_shares
    proof=set(refs)
    try:
        values={k:statement_comparator(sources,k,end,'point',proof,scope) for k in sorted(set(LIABILITY_ROWS.values()))}
        total=values[LIABILITIES]
        require(total>0 and abs(values['流动负债合计']+values['非流动负债合计']-total)<=Decimal('.01'))
        actual_sources(sources,proof)
    except AmbiguousNote:
        return
    for r,row in enumerate(block['rows'][first:],first):
        label=LIABILITY_ROWS[compact(row[0])]
        for measure,c in dates[prior].items():
            old=row[c]
            raw=printed_comparative(old,prior)
            expected=values[label]/UNIT_SCALE[unit] if measure=='amount' else values[label]*100/total
            mismatch=not agrees(expected,compact(raw).rstrip('%'))
            if not mismatch and old==raw:
                continue
            loc=sources.cell(block,r,c).split('#',1)[1]
            evidence=sorted({*proof,sources.cell(block,r,c),sources.cell(block,r,0),sources.cell(block,0,c)})
            new=comparative_gap_text(raw,prior) if mismatch else raw
            builder.add('unchanged' if old==new else 'ready','table_cell',loc,old,'comparative_statement_check',
                        refs=evidence,new=new,extra=dict(statement_schedule=LIABILITIES,disclosed_gap=mismatch))
            if old!=new:
                builder.operations[-1].update(host_authorized=True,field_binding=dict(
                    kind='retained_comparative_difference',period=prior,old=old,new=new))
            if mismatch:
                builder.limits.append(dict(location=loc,obligation_id=builder.obligations[-1]['id'],period=prior,label=label,
                                           reason='comparative_statement_difference',original=raw,reported=str(expected),evidence=evidence))


def correct_cash_comparative(builder,block,plan,end,unit,previous,refs,caption):
    """Repair a single transcribed closing component only when the old total and the new opening agree."""
    from .direct_amount_display import original_grouping
    from .direct_asset_note_disclosures import opening
    from .direct_financial_ratio_schedules import attached_basis
    from .direct_note_schedule_rollforward import actual_sources, header_basis_safe
    from .direct_obligations import shown
    from .direct_statement_comparative_axis import report_cash_comparative

    h,first,dates=plan
    day=opening(end)
    if set(dates.get(day,{}))!={'amount'}:
        return
    sources=builder.facts.component_shares
    rows=block['rows']
    column=dates[day]['amount']
    labels=[compact(row[0]) for row in rows[first:-1]]
    proof=set(refs)
    conflict={}
    verified=False
    try:
        comparison=statement_comparator_fact(sources,'货币资金',end,'point',proof,conflict=conflict)
        closing=amount(comparison['value'])*UNIT_SCALE[comparison['unit']]
        require(len(labels)>=2 and len(set(labels))==len(labels) and set(labels)==set(previous))
        total=amount(rows[-1][column])
        require(total is not None and sum(previous.values())==closing and agrees(closing/UNIT_SCALE[unit],rows[-1][column]))
        local=[*schedule_context(sources,block),*attached_basis(sources,block)]
        proof.update(sources.para(i) for i,_ in local)
        require(header_basis_safe([*rows[:first],*[[s] for _,s in local]],sources.issuer,'consolidated',unit))
        following=(sources.blocks[i] for i in sorted(sources.blocks) if i>block['index'])
        declarations=[*[s for _,s in local],*[v for row in rows[:first] for v in row],*following_schedule_notes(following)]
        require(same_comparative_basis(sources,proof,declarations,end))
        actual_sources(sources,proof)
        for r in [h,*range(first,len(rows))]:
            for c in (0,column):
                ref=sources.cell(block,r,c)
                require(ref)
                proof.add(ref)
        printed=[amount(row[column]) for row in rows[first:-1]]
        require(all(v is not None for v in printed))
        verified=True
        tolerance=sum(Decimal(1).scaleb(v.as_tuple().exponent)/2 for v in [total,*printed])
        require(abs(sum(printed)-total)>tolerance)
        mismatch=[(r,previous[label]) for r,label in enumerate(labels,first)
                  if not agrees(previous[label]/UNIT_SCALE[unit],rows[r][column])]
        require(len(mismatch)==1)
    except AmbiguousNote:
        return
    finally:
        if conflict:
            report_cash_comparative(builder,caption,day,proof,conflict,verified)
    (r,value),=mismatch
    old=rows[r][column]
    new=shown(dict(value=value,unit='元'),unit,old)
    new,style=original_grouping(block,r,column,first,{f['amount'] for f in dates.values()},new,sources.base)
    loc=sources.cell(block,r,column).split('#',1)[1]
    builder.add('ready','table_cell',loc,old,'reconciled_cash_comparative_component',
                refs=sorted(proof|set(style)),new=new,extra=dict(statement_schedule='货币资金',period=day))


def following_schedule_notes(blocks):
    """A table's closing notes extend to the next table or numbered section, across blank paragraphs."""
    for b in blocks:
        line=compact(b.get('text',''))
        if ('rows' in b or b.get('heading_level') is not None or NOTE_CHAPTER.match(line) or NOTE_ITEM.match(line)
                or re.match(r'^(?:表\d+(?:[-.]\d+)*|第[一二三四五六七八九十\d]+[章节]|\d+[、.]|\(\d+\))',line)):
            break
        if line:
            yield line


def same_comparative_basis(sources,refs,original,end):
    """Disallow moving a restated or reclassified opening balance back into a published year-end."""
    from .direct_asset_note_disclosures import opening
    from .direct_component_note import DEFINITION
    basis=re.compile(r'重述|追溯|重分类|调整(?:前|后)|(?:年初|期初|比较数|上年末)(?:余额|数)?调整')
    if any(basis.search(compact(s)) for s in original):
        return False
    sheet_bounds={}
    for ref in refs:
        if '#xlsx/' in ref:
            path,coord=ref.split('#xlsx/',1)
            sheet,address=coord.rsplit('/',1)
            sheet=unquote(sheet)
            row,_=coordinate_to_tuple(address)
            sheet_bounds[path,sheet]=max(row,sheet_bounds.get((path,sheet),0))
    for (path,sheet),row in sheet_bounds.items():
        if any(basis.search(compact(v)) for record in workbook_rows(sources,path,sheet)[sheet][:row] for v in record):
            return False
    for rel,blocks in sources.notes:
        tables={int(ref.split('#docx/t/',1)[1].split('/')[0]) for ref in refs if ref.startswith(rel+'#docx/t/')}
        if not tables:
            continue
        # A note can declare a different basis above the item, in its header or in its trailing footnote.
        chapter,item,global_basis=False,False,False
        in_chapter=in_item=False
        for i,b in enumerate(blocks):
            line=compact(b.get('text',''))
            if NOTE_CHAPTER.match(line):
                in_chapter,chapter,in_item,item=True,False,False,False
            elif NOTE_ITEM.match(line):
                in_item,item=True,False
            elif basis.search(line) or any(
                not any(k=='point' and d in {opening(end),end[:4]+'-01-01'} for d,k,_ in periods(phrase))
                for term,phrase in DEFINITION.findall(line) if term in ('年初','期初')
            ):
                if in_item:
                    item=True
                elif in_chapter:
                    chapter=True
                else:
                    global_basis=True
            if b['index'] in tables:
                if global_basis or chapter or item or any(basis.search(compact(v)) for v in b['rows'][0]):
                    return False
                if any(basis.search(text) for text in following_schedule_notes(blocks[i+1:])):
                    return False
    return True


def preserve_schedule(builder,block,metric,plan,refs,reason='original_schedule_controls_unverified'):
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
                builder.add('unchanged',kind,loc,old,reason,new=old,refs=sorted({*refs,physical}),
                            extra=dict(statement_schedule=metric,disclosed_gap=reason=='original_schedule_controls_unverified'))
    if seen and reason=='original_schedule_controls_unverified':
        builder.limits.append(dict(location=sorted(seen)[0],reason=reason,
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
        if metric==LIABILITIES:
            from .direct_note_schedule_rollforward import PROJECTED
            unsafe = unsafe or bool(PROJECTED.search(line))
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
    if metric in direct_segment_note.METRICS|{'存货','固定资产','营业外收入'}:
        from .direct_financial_ratio_schedules import attached_basis
        from .direct_note_schedule_rollforward import header_basis_safe
        attached=list(attached_basis(sources,block,through_section=True))
        local_refs.update(sources.para(n) for n,_ in attached)
        if not header_basis_safe([*block['rows'][:first],*[[s] for _,s in (*nearby,*attached)]],
                                 sources.issuer,meta['scope'],unit):
            return preserve_schedule(builder,block,metric,plan,local_refs)
    if metric==LIABILITIES:
        from .direct_note_schedule_rollforward import header_basis_safe
        if not header_basis_safe(block['rows'][:first],sources.issuer,meta['scope'],unit):
            return preserve_schedule(builder,block,metric,plan,local_refs)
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
    withheld_products={}
    withheld_details={}
    members,detail_refs,previous_amounts={},set(),{}
    current_cells={}
    if metric==LIABILITIES:
        try:
            history={d:cols for d,cols in dates.items() if d!=end}
            members,detail_refs=liability_rows(sources,block,first,history,scope,end,unit)
            flag_comparative_differences(builder,block,first,history,scope,end,unit,local_refs|refs|detail_refs)
        except AmbiguousNote:
            if end not in dates:
                return preserve_schedule(builder,block,metric,plan,local_refs)
            members=None
        if end in dates:
            try:
                check_existing_liability_column(builder,block,first,dates[end],end,unit,members,
                                                {*local_refs,*refs,*detail_refs})
            except AmbiguousNote:
                return preserve_schedule(builder,block,metric,plan,local_refs)
            return preserve_schedule(builder,block,metric,plan,local_refs,'existing_current_period_preserves_history')
    elif scope=='consolidated':
        if metric in direct_segment_note.METRICS:
            labels=[row[0] for row in rows[first:-1]]
            segments,detail_refs=direct_segment_note.verified_rows(sources,end,labels,withheld=withheld_products)
        else:
            members,detail_refs,previous_amounts=note_members(sources,metric,end,total,amount_refs=current_cells,
                                                             withheld_details=withheld_details)
            if metric=='财务费用' and '其他' in members:
                # A note's named Other line can be narrower than the template's residual row.
                destination={compact(row[0]) for row in rows[first:-1]}
                if any(name not in destination and value!=0 for name,value in members.items()):
                    members['其他']=None
    refs.update(local_refs)
    if metric=='货币资金' and scope=='consolidated':
        correct_cash_comparative(builder,block,plan,end,unit,previous_amounts,refs|detail_refs,i)
    coords=block['coords']
    prefix=f'docx/t/{block["index"]}'
    from .direct_note_period_limits import segment_fields, source_columns, independently_dated
    fields_by_cell=source_columns(sources,end) if detail_refs else {}
    primary_members={}
    done=set()
    for measure,c in fields.items():
        header=f'{prefix}/{h}/{coords[h][c]}'
        header_refs={*refs,f'{sources.base}#{header}'}
        if header not in done:
            old=rows[h][c]
            new=relabel(old,before,end,'point' if metric in POINT_METRICS else 'flow')
            builder.add('ready','period_header',header,old,'matched_statement_schedule_period',
                        refs=sorted(header_refs),new=new,extra=dict(statement_schedule=metric))
            done.add(header)
        for r in range(first,len(rows)):
            loc=f'{prefix}/{r}/{coords[r][c]}'
            old=rows[r][c]
            label=compact(rows[r][0])
            evidence={*header_refs,sources.cell(block,r,0),sources.cell(block,r,c)}
            limited=set()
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
                    if value is None and metric=='营业毛利润及毛利率' and owner is not None:
                        path=(compact(rows[first+owner][0]),label.removeprefix('其中:'))
                        proof=withheld_products.get(path,{})
                        if '收入' in proof and (measure=='margin' or '成本' in proof):
                            basis='附注口径不适用（收入为零）' if measure=='margin' else '按附注收入减成本暂算0.00'
                            new=f'{basis}；本期归属未核实（原{before}列示{old if old else "空白"}）'
                            builder.add('ready','table_cell',loc,old,'schedule_component_calendar_unverified',
                                        refs=sorted(evidence),new=new,extra=dict(statement_schedule=metric,
                                        disclosed_gap=True,row_label=label,period=end))
                            builder.operations[-1].update(host_authorized=True,field_binding=dict(kind='note_period_table_cell',old=old,new=new))
                            continue
                else:
                    value=members.get(label)
                    if measure!='amount':
                        value=value*100/total if value is not None and total and measure=='share' else None
                if value is not None and fields_by_cell:
                    limited={fields_by_cell[ref] for ref in current_cells.get(label,()) if ref in fields_by_cell}
                    if segments is not None:
                        row_name=label.removeprefix('其中:')
                        field=metric.removeprefix('营业')
                        path=(compact(rows[first+owner][0]),row_name) if owner is not None else (row_name,)
                        limited.update(segment_fields(sources,dict(end=end,path=path,field=field,current=dict(refs=detail_refs))))
                    if metric in ('投资收益','营业外收入'):
                        from .direct_primary_income_members import corroboration
                        for printed in limited:
                            if primary:=corroboration(builder.facts,printed,end):
                                primary_members[printed]=primary
                                evidence.update(primary.refs)
                    limited={f for f in limited if not independently_dated(builder.facts,f,end)}
                    if limited:
                        sources.__dict__.setdefault('withheld_table_periods',{}).setdefault(i,set()).update(limited)
                        evidence.update(ref for f in limited for ref in f.refs)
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
                if limited:
                    source='按列示金额暂算' if measure!='amount' or metric=='营业毛利润及毛利率' else '附注列示'
                    new=f'{source}{new}；本期归属未核实（原{before}列示{old if old else "空白"}）'
                    builder.add('ready','table_cell',loc,old,'schedule_component_calendar_unverified',refs=sorted(evidence),
                                new=new,extra=dict(statement_schedule=metric,disclosed_gap=True,row_label=label,period=end))
                    builder.operations[-1].update(host_authorized=True,field_binding=dict(kind='note_period_table_cell',old=old,new=new))
                    continue
                if amount(sample)==amount(compact(new).rstrip('%')):
                    new=old
                builder.add('unchanged' if new==old else 'ready','table_cell',loc,old,'matched_statement_schedule_fact',
                            refs=sorted(evidence),new=new,extra=dict(statement_schedule=metric))
    if metric=='存货' and scope=='consolidated' and detail_refs:
        from .direct_referenced_note_conflicts import bind_inventory_components
        bind_inventory_components(builder,block,i,first,end,dates)
    if withheld_details:
        from .direct_asset_note_disclosures import disclose_source_period
        from .direct_schedule_period_evidence import SchedulePeriod
        period=SchedulePeriod(sources,end)
        for row in rows[first:-1]:
            label=compact(row[0])
            if label in withheld_details:
                period.derived(*withheld_details[label])
        if period.details:
            asset=metric in ASSETS
            statement='合并资产负债表' if asset else '合并利润表'
            field='账面价值' if asset else '本期金额'
            names=('上述分项' if asset else
                   '、'.join(compact(row[0]) for row in rows[first:-1] if compact(row[0]) in withheld_details))
            text=(f'截至{end}，{statement}列示{metric}总额{total:,.2f}元。'
                  +'；'.join(period.details)+f'。{names}在目标期的{field}仍待核实。')
            disclose_source_period(builder,sources.blocks[i],end,period.cited,text,refs|detail_refs,
                                   metric+field+'分项',statement_can_date_fields=False,
                                   pending_subject=names+'的附注差额' if not asset else '上述附注数据',
                                   reason='carrying_component_period_unverified' if asset else 'income_component_period_unverified')
    if primary_members:
        from .direct_primary_income_members import disclose
        for field,primary in primary_members.items():
            disclose(builder,sources.blocks[i],end,primary,field)
    if metric=='投资收益' and scope=='consolidated' and detail_refs:
        from .direct_closed_statement_details import add_investment_rows
        add_investment_rows(builder,sources,block,first,dates,before,end,unit,members,refs|detail_refs)
    if metric in direct_segment_note.METRICS:
        if withheld_products:
            direct_segment_note.disclose_product_period(builder,sources.blocks[i],metric,end,withheld_products,
                                                       refs|detail_refs)
        from .direct_segment_disclosure_records import register
        register(sources,block,metric,unit,plan,witness,segments,detail_refs)
    elif scope=='consolidated' and metric not in POINT_METRICS and previous_amounts:
        from .direct_note_flow_narrative import register
        register(sources,block,metric,unit,plan,witness,members,previous_amounts,current_cells,detail_refs)
    return True
