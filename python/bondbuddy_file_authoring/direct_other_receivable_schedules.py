"""Reconcile the impairment-combination and ranked-party schedules of other receivables."""
import re
from urllib.parse import quote
from pathlib import Path

from openpyxl import load_workbook

from . import direct_note_schedule_rollforward as schedule
from . import direct_receivable_concentration as ranked
from .direct_asset_note_disclosures import current_balances, opening
from .direct_component_note import AmbiguousNote, EMPTY, cover_refs, reference, relevant_schedules, require
from .direct_narrative_series import agrees
from .direct_obligations import relabel, shown
from .direct_other_receivable_disclosures import component_net
from .direct_source_facts import FINANCIAL_ROLES, UNIT_SCALE, amount, checked_path, compact, periods

TOPIC = '其他应收款'
COMBINATION = '采用其他组合方法计提坏账准备的其他应收款'
AGE_METHOD = '采用账龄分析法计提坏账准备的其他应收款'
CLASSIFICATION = '按坏账准备计提方法分类披露其他应收款'
RANK = re.compile(r'(?:按欠款方归集的)?(?:期末余额)?前(?:五|5)名(?:的)?其他应收款(?:情况|明细)?')
RATE = re.compile(r'占其他应收款(?:期末)?(?:账面)?余额(?:合计数)?(?:的)?(?:比例|比重)(?:\(%\))?')
LOSS = {'坏账准备', '坏账准备期末余额', '期末坏账准备'}


def controls(sources, end, refs):
    pair, book = current_balances(sources, TOPIC, end)
    rel, group, scope = schedule.note_groups(sources, TOPIC, end, 'aging')
    require(len(group['summary']) == len(group['detail']) == 1)
    refs.update(book | scope)
    net = component_net(rel, group['detail'][0], *pair, refs)
    age = group['summary'][0]
    gross, loss = ranked.aging_balances(rel, age, *net, refs)
    head, scale, rows = ranked.schedule_rows(rel, age, refs)
    c = ranked.select_column(head, schedule.OPEN.__contains__)
    return rel, [(gross, loss), (amount(rows[-3][2][c])*scale, amount(rows[-2][2][c])*scale)]


def source_tables(sources, rel, end, title, refs):
    blocks, = [blocks for path, blocks in sources.notes if path == rel]
    # These numbered subheadings are sometimes printed as "2采用…" without a delimiter.
    # Restore the delimiter solely for structural matching, keeping every physical coordinate.
    normalized = []
    for b in blocks:
        line = compact(b.get('text',''))
        match = re.fullmatch(r'(\d+)(采用.+?)。?', line)
        normalized.append({**b, 'text':match[1]+'、'+match[2]} if match else b)
    groups = relevant_schedules(normalized, sources.issuer, TOPIC, None, end,
                                classify=lambda s:'detail' if title(s.rstrip('。:')) else None)
    require(len(groups)==1 and len(groups[0]['detail'])==1)
    refs.update(f'{rel}#docx/p/{i}' for i in [*cover_refs(blocks,sources.issuer,end), *groups[0]['refs']])
    entries = groups[0]['detail'][0]
    require(entries)
    for _, _, policy in entries:
        refs.update(f'{rel}#docx/p/{i}' for i in policy)
    return entries


def cite_row(rel, tab, r, refs):
    refs.update(reference(rel,tab,r,c,True) for c in range(len(tab['rows'][r])))


def class_controls(rel, tables, ledger, refs,closing_cells):
    categories = [{}, {}]
    continuation = None
    for tab, scale, _ in tables:
        rows=tab['rows']
        require(len(rows)>=4 and all(len(row)==5 for row in rows))
        h, measures, amounts=[list(map(compact,r)) for r in rows[:3]]
        require(h[0]=='类别' and len(h)==5 and measures[1]=='账面余额' and measures[3] in LOSS
                and amounts[1]==amounts[3]=='金额' and all(v in ('','账面余额') for v in measures[2:3])
                and all(v in ('',measures[3]) for v in measures[4:]) and all(v.startswith('比例') for v in amounts[2::2]))
        closing = h[1] in schedule.CLOSE
        require(closing or h[1] in schedule.OPEN)
        require(all(v in ('',h[1]) for v in h[2:]))
        period=0 if closing else 1
        for r in range(3): cite_row(rel,tab,r,refs)
        for r,row in enumerate(rows[3:],3):
            name=compact(row[0]).removeprefix('其中:')
            cite_row(rel,tab,r,refs)
            if continuation:
                old_period,old_name,old_scale=continuation
                require(r==3 and not name and (period,scale)==(old_period,old_scale))
                name=old_name
                continuation=None
            require(name in ('账龄组合','其他组合','合计','单项计提坏账准备的其他应收款',
                             '按信用风险特征组合计提坏账准备的其他应收款') and name not in categories[period])
            if all(compact(value) in EMPTY for value in row[1:]):
                if name=='单项计提坏账准备的其他应收款':
                    categories[period][name]=(0,0)
                    continue
                require(r==len(rows)-1 and name in ('账龄组合','其他组合'))
                continuation=period,name,scale
                continue
            gross,loss=amount(row[1]),amount(row[3])
            require(gross is not None and loss is not None and gross>=loss>=0)
            categories[period][name]=gross*scale,loss*scale
            if closing and name=='其他组合':
                closing_cells.update(reference(rel,tab,r,c) for c in (1,3))
    require(continuation is None)
    for period,values in enumerate(categories):
        require({'账龄组合','其他组合','合计'}<=values.keys())
        components=tuple(sum(values[name][i] for name in ('账龄组合','其他组合')) for i in (0,1))
        require(values.get('单项计提坏账准备的其他应收款',(0,0))==(0,0)
                and values.get('按信用风险特征组合计提坏账准备的其他应收款',components)==components
                and components==values['合计']==ledger[period])
    return categories


def check_age_method(rel,tables,classes,refs):
    collected=[]
    for tab,scale,_ in tables:
        rows=tab['rows'];require(len(rows)>=4)
        h,axis,sub=[list(map(compact,r)) for r in rows[:3]]
        require(len(h)==len(axis)==len(sub)==7 and h[0]=='账龄')
        order=[0 if h[c] in schedule.CLOSE else 1 if h[c] in schedule.OPEN else None for c in (1,4)]
        require(set(order)=={0,1})
        for c in (1,4):
            require(axis[c]=='账面余额' and axis[c+2] in LOSS and sub[c]=='金额'
                    and all(v in ('',h[c]) for v in h[c+1:c+3]))
        for r in range(3): cite_row(rel,tab,r,refs)
        for r,row in enumerate(rows[3:],3):
            require(len(row)==7)
            values=[]
            for period in (0,1):
                c=1+3*order.index(period)
                raw=[row[c],row[c+2]]
                pair=[amount(v) for v in raw]
                require(all(n is not None and n>=0 or compact(v) in EMPTY for n,v in zip(pair,raw)))
                values.extend(n*scale if n is not None else None for n in pair)
            collected.append((compact(row[0]),values))
            cite_row(rel,tab,r,refs)
    labels=[name for name,_ in collected]
    require(labels and labels[-1]=='合计' and len(set(labels))==len(labels)
            and all(re.search('年|月|日|天',name) for name in labels[:-1]))
    for i,total in enumerate(collected[-1][1]):
        printed=[row[i] for _,row in collected[:-1] if row[i] is not None]
        require(total is not None and sum(printed)==total==classes[i//2]['账龄组合'][i%2])


def combinations(sources,end,rel,ledger,refs,opening_prints,unit,closing_cells):
    classes=class_controls(rel,source_tables(sources,rel,end,lambda s:s==CLASSIFICATION,refs),ledger,refs,closing_cells)
    check_age_method(rel,source_tables(sources,rel,end,lambda s:s==AGE_METHOD,refs),classes,refs)
    tables=source_tables(sources,rel,end,lambda s:s==COMBINATION,refs)
    head,scale,rows=ranked.schedule_rows(rel,tables,refs)
    require(len(head)==7 and head[0] in ('款项性质','组合名称') and head[1:4]==head[4:7]
            and head[1]=='账面余额' and re.fullmatch(r'预期信用损失率(?:\(%\))?',head[2]) and head[3] in LOSS)
    names=[compact(row[0]) for _,_,row in rows]
    require(len(names)>=2 and names[-1]=='合计' and all(names) and len(set(names))==len(names))
    groups=[]
    for start in (1,4):
        balances={}
        for (tab,r,row),name in zip(rows,names):
            gross,loss=amount(row[start]),amount(row[start+2])
            require(gross is not None and loss is not None and gross>=loss>=0)
            if name!='合计':
                rate=compact(row[start+1]).rstrip('%')
                require(gross>0 and agrees(loss*100/gross,rate) or
                        gross==loss==0 and (rate in EMPTY or amount(rate)==0))
            balances[name]=(gross*scale,loss*scale)
            cite_row(rel,tab,r,refs)
        total=balances['合计']
        require(tuple(sum(v[i] for k,v in balances.items() if k!='合计') for i in (0,1))==total)
        groups.append(balances)
    # Identical control totals cannot label the two undated groups by position.
    # Use the dated opening comparative, including every individual category.
    candidates=[]
    require(set(names)==opening_prints.keys())
    for current,prior in (groups,groups[::-1]):
        if (current['合计']!=classes[0]['其他组合'] or prior['合计']!=classes[1]['其他组合'] or
                not all(agrees((g-l)/UNIT_SCALE[unit],opening_prints[n]) for n,(g,l) in prior.items())):
            continue
        if any(not agrees(g/UNIT_SCALE[unit],opening_prints[n]) for n,(g,_) in prior.items()):
            candidates.append({n:g-l for n,(g,l) in current.items()})
    require(candidates and all(candidate==candidates[0] for candidate in candidates))
    for tab,_,_ in tables: cite_row(rel,tab,0,refs)
    # A directly attached date on the detail itself can establish its period independently of the class totals.
    from .direct_note_period_limits import definitions
    from .direct_note_table_declarations import attached_declaration_lines,dated_basis
    blocks=dict(sources.notes)[rel]
    dated_tables=0
    for tab,_,_ in tables:
        attached=attached_declaration_lines(blocks,[tab],sources.issuer,balance_columns=True)
        dates=[(n,d) for n,line in attached.items() if (d:=definitions(line).get('期末'))]
        if dates and all(dated_basis(d,end,'point') for _,d in dates):
            dated_tables+=1
            refs.update(f'{rel}#docx/p/{n}' for n,_ in dates)
    if dated_tables==len(tables):
        closing_cells.clear()
    return candidates[0]


def identity_evidence(sources,name):
    from openpyxl.utils import get_column_letter
    refs=set()
    for item in sources.data['materials']:
        rel=item['path']
        if item.get('role') not in FINANCIAL_ROLES or not rel.lower().endswith(('.xlsx','.xlsm')):
            continue
        book=load_workbook(checked_path(sources.root,rel,item['sha256']),read_only=True,data_only=False)
        try:
            for sheet in book:
                # Even a historic directory can attest the full spelling. It supplies no amounts or rank.
                for r,values in enumerate(sheet.values,1):
                    for c,value in enumerate(values,1):
                        if isinstance(value,str) and compact(value)==name:
                            refs.add(f'{rel}#xlsx/{quote(sheet.title,safe="")}/{get_column_letter(c)}{r}')
        finally:
            book.close()
    require(refs)
    return refs


def rank_columns(head,source=False):
    columns=[ranked.select_column(head,test) for test in ({'单位名称','欠款单位','欠款方名称'}.__contains__,
             {'款项性质'}.__contains__,{'期末余额','期末账面余额','账面余额'}.__contains__,RATE.fullmatch,LOSS.__contains__)]
    require(set(head)-{head[i] for i in columns}<={'账龄'})
    if not source: require(len(head)==5)
    return columns


def rank_rows(tables,rel,gross,loss_limit,refs,sources=None,closing_cells=None):
    head,scale,rows=ranked.schedule_rows(rel,tables,refs)
    columns=rank_columns(head,source=sources is not None)
    name,nature,money,share,allowance=columns
    records=[]
    previous=None
    for tab,r,row in rows:
        text=compact(row[name])
        values=[amount(compact(row[c]).rstrip('%')) for c in (money,share,allowance)]
        if text and all(not compact(row[c]) for c in (nature,money,share,allowance)):
            require(sources is not None and previous is not None and r==1 and tab is not previous[0]
                    and previous[1]==len(previous[0]['rows'])-1 and records and records[-1][0]!='合计')
            full=records[-1][0]+text
            refs.update(identity_evidence(sources,full))
            records[-1][0]=full
            previous=None
        else:
            require(text and all(v is not None for v in values))
            v,p,a=values
            require(v>0 and 0<=a<=v and 0<=p<=100 and agrees(v*scale*100/gross,compact(row[share]).rstrip('%')))
            require(text=='合计' or compact(row[nature]) not in EMPTY)
            records.append([text,compact(row[nature]),v*scale,p,a*scale])
            if closing_cells is not None:
                closing_cells.update(reference(rel,tab,r,c) for c in (money,share,allowance))
            previous=tab,r
        cite_row(rel,tab,r,refs)
    for tab,_,_ in tables: cite_row(rel,tab,0,refs)
    require(len(records)==6 and records[-1][0]=='合计' and len({r[0] for r in records})==6)
    amounts=[r[2] for r in records[:-1]]
    require(amounts==sorted(amounts,reverse=True) and records[-1][2]<=gross and records[-1][4]<=loss_limit)
    for c in (2,4):
        vals=[row[c]/scale for row in records]
        require(ranked.compatible_rounded_sum(vals[:-1],vals[-1]) if sources is None else sum(vals[:-1])==vals[-1])
    return columns,records


def combo_values(sources,table,unit,idx,dates,end,refs):
    title=sources.blocks[idx]['text']
    if not any(w in compact(title).replace(sources.issuer,'发行人') for w in ('发行人','本集团','本公司')):
        text=compact(sources.blocks.get(idx-1,{}).get('text','')).replace(sources.issuer,'发行人')
        require(re.match(r'(?:发行人|本集团|本公司)(?:的)?其他应收款',text)
                and schedule.header_basis_safe([[text]],sources.issuer,'consolidated'))
        refs.add(sources.para(idx-1))
    require(opening(end) in dates)
    prev=dates[opening(end)]
    rows=table['rows']
    names=[compact(row[0]) for row in rows[1:]]
    require(names and names[-1]=='合计' and all(names) and len(set(names))==len(names))
    for r in range(1,len(rows)):
        refs.update(reference(sources.base,table,r,k) for k in (0,prev))
    rel,ledger=controls(sources,end,refs)
    closing_cells=set()
    amounts=combinations(sources,end,rel,ledger,refs,dict(zip(names,[row[prev] for row in rows[1:]])),unit,closing_cells)
    schedule.actual_sources(sources,refs)
    return [amounts[name]/UNIT_SCALE[unit] for name in names],closing_cells


def preserve_undated_table(builder,sources,table,idx,end,closing_cells,refs,text,label,checks=None,*,lists_each_field=False):
    from .direct_asset_note_disclosures import disclose_source_period
    from .direct_note_period_limits import independently_dated,source_columns
    fields=source_columns(sources,end)
    if not any(c in fields and not independently_dated(builder.facts,fields[c],end) for c in closing_cells):
        return False
    if checks is None:
        schedule.retain_table(builder,table,idx,'receivable_note_period_unverified',refs,period=end)
    else:
        existing_table(builder,sources,table,idx,refs,end,checks)
    return disclose_source_period(builder,sources.blocks[idx],end,closing_cells,text,refs,label,
                                  lists_each_field=lists_each_field)


def qualified_combinations(builder,sources,table,idx,unit,end,values,closing_cells,refs,current_col=None):
    # The two unlabelled detail groups acquired their period solely from the classification above.
    listing='、'.join(f'{compact(row[0])}{v*UNIT_SCALE[unit]:,.2f}元' for row,v in zip(table['rows'][1:],values))
    text=(f'其他应收款附注的组合明细表未单列两组列的日期。根据年初比较栏及坏账准备分类表核对，'
          f'与分类表期末栏对应的一组账面余额逐项扣除坏账准备后为{listing}。')
    checks=None if current_col is None else {(r,current_col):False for r in range(1,len(table['rows']))}
    return preserve_undated_table(builder,sources,table,idx,end,closing_cells,refs,text,'其他应收款组合净额',checks)


def rank_values(sources,end,refs):
    rel,ledger=controls(sources,end,refs)
    rank=source_tables(sources,rel,end,RANK.fullmatch,refs)
    identity,closing_cells=set(),set()
    _,records=rank_rows(rank,rel,*ledger[0],identity,sources,closing_cells)
    # Historical directories attest only the spelling of a name split across pages.
    refs.update(r for r in identity if '#xlsx/' not in r)
    schedule.actual_sources(sources,refs)
    refs.update(identity)
    return records,closing_cells


def qualified_ranking(builder,sources,table,idx,end,records,closing_cells,refs,checks=None):
    fields=[]
    for name,nature,balance,rate,loss in records:
        label=f'{name}（{nature}）' if name!='合计' else name
        fields.append(f'{label}余额{balance:,.2f}元、占比{rate:.2f}%、坏账准备{loss:,.2f}元')
    text='其他应收款附注列示的前五名欠款方及合计如下。'+'；'.join(fields)+'。'
    return preserve_undated_table(builder,sources,table,idx,end,closing_cells,refs,text,'其他应收款前五名',checks,
                                  lists_each_field=True)


def existing_table(builder,sources,table,idx,refs,end,checks):
    """Keep the original current labels and displays, explicitly marking each unproved field."""
    rows=table['rows']
    addresses={(r,c):reference(sources.base,table,r,c) for r,row in enumerate(rows) for c in range(len(row))}
    title=sources.blocks[idx]['text']
    title_loc=f'docx/p/{idx}'
    failed={addresses[cell] for cell,agreed in checks.items() if not agreed}
    reason='note_existing_target_unverified' if failed else 'note_existing_target_verified'
    schedule.retain_table(builder,table,idx,reason,refs,
                          replace_locations={title_loc,*(a.split('#')[1] for a in addresses.values())},
                          period=end,unverified_cells=sorted(failed))
    builder.add('unchanged','period_header',title_loc,title,'existing_other_receivable_schedule',
                refs=sorted(refs|{sources.para(idx)}),new=title,extra=dict(statement_schedule=TOPIC))
    for (r,c),address in addresses.items():
        old=rows[r][c]
        gap=address in failed
        new=schedule.existing_period_gap(old,end) if gap else old
        builder.add('ready' if old!=new else 'unchanged','table_cell',address.split('#')[1],old,
                    'existing_other_receivable_schedule',refs=sorted(refs|{address}),new=new,
                    extra=dict(statement_schedule=TOPIC,period=end,disclosed_gap=gap))
        if old!=new:
            builder.operations[-1].update(host_authorized=True,field_binding=dict(kind='other_receivable_cell',
                                          old=old,new=new))


def bind(builder,sources,table,unit,refs,idx,kind):
    rows=table['rows']
    title=sources.blocks[idx]['text']
    require(len(rows)>=3 and rows[0] and all(len(row)==len(rows[0]) for row in rows))
    # The latest requested consolidated close defines the current table. Other years are comparisons.
    require(builder.targets['consolidated'])
    end=max(builder.targets['consolidated'])
    entries=[]
    def cell(r,c,new,role='table_cell'):
        address=reference(sources.base,table,r,c)
        refs.add(address)
        entries.append((role,address.split('#',1)[1],rows[r][c],new,None))
    stamp=[(d,k) for d,k,_ in periods(title)]
    if kind=='other_combinations':
        require(compact(rows[0][0]) in ('项目','款项性质','组合名称'))
        days=[periods(cell) for cell in rows[0][1:]]
        dates={d[0][0]:c for c,d in enumerate(days,1) if len(d)==1 and d[0][1]=='point'}
        require(len(dates)==len(days))
        if end in dates:
            c=dates[end]
            checks={(r,c):False for r in range(1,len(rows))}
            try:
                require(not stamp or stamp==[(end,'point')])
                values,closing_cells=combo_values(sources,table,unit,idx,dates,end,refs)
                if qualified_combinations(builder,sources,table,idx,unit,end,values,closing_cells,refs,c):
                    return
                checks.update({(r,c):agrees(value,rows[r][c]) for r,value in enumerate(values,1)})
            except AmbiguousNote:
                pass
            return existing_table(builder,sources,table,idx,refs,end,checks)
        originals=[d for d in dates if sources.series.pairs.get(('consolidated',d))==end]
        require(len(originals)==1)
        before=originals[0]
        require(before!=opening(end) and (not stamp or stamp==[(before,'point')]))
        c=dates[before]
        old_gross,old_loss=schedule.historical_receivable_balances(sources,before,refs,TOPIC)
        printed=[amount(r[c]) for r in rows[1:]]
        require(all(v is not None and v>=0 for v in printed) and ranked.compatible_rounded_sum(printed[:-1],printed[-1])
                and printed[-1]*UNIT_SCALE[unit]<=old_gross-old_loss)
        values,closing_cells=combo_values(sources,table,unit,idx,dates,end,refs)
        if qualified_combinations(builder,sources,table,idx,unit,end,values,closing_cells,refs):
            return
        cell(0,c,relabel(rows[0][c],before,end,'point'),'period_header')
        if stamp:
            entries.append(('period_header',f'docx/p/{idx}',title,relabel(title,before,end,'point'),None))
        for r,value in enumerate(values,1):
            cell(r,c,shown(dict(value=value,unit='元'),'元',rows[r][c]))
    else:
        require(len(stamp)==1 and stamp[0][1]=='point')
        before=stamp[0][0]
        cols=rank_columns(list(map(compact,rows[0])))
        require(compact(rows[-1][cols[0]])=='合计')
        if before==end:
            checks={(r,c):False for r in range(1,len(rows)) for c in (cols if r<len(rows)-1 else cols[2:])}
            try:
                records,closing_cells=rank_values(sources,end,refs)
                require(len(records)==len(rows)-1)
                if qualified_ranking(builder,sources,table,idx,end,records,closing_cells,refs,checks):
                    return
                for r,(name,nature,value,rate,charge) in enumerate(records,1):
                    same_name=compact(rows[r][cols[0]])==name
                    if r<len(records):
                        checks[r,cols[0]]=same_name
                        checks[r,cols[1]]=same_name and compact(rows[r][cols[1]])==nature
                    for c,v in zip(cols[2:],(value/UNIT_SCALE[unit],rate,charge/UNIT_SCALE[unit])):
                        raw=compact(rows[r][c])
                        checks[r,c]=same_name and agrees(v,raw.rstrip('%') if c==cols[3] else raw)
            except AmbiguousNote:
                pass
            return existing_table(builder,sources,table,idx,refs,end,checks)
        require(sources.series.pairs.get(('consolidated',before))==end)
        old_gross,old_loss=schedule.historical_receivable_balances(sources,before,refs,TOPIC)
        rank_rows([(table,UNIT_SCALE[unit],[])],sources.base,old_gross,old_loss,refs)
        records,closing_cells=rank_values(sources,end,refs)
        if qualified_ranking(builder,sources,table,idx,end,records,closing_cells,refs):
            return
        entries.append(('period_header',f'docx/p/{idx}',title,relabel(title,before,end,'point'),None))
        for r,(name,nature,value,rate,charge) in enumerate(records,1):
            if name!='合计':
                cell(r,cols[0],rows[r][cols[0]] if compact(rows[r][cols[0]])==name else name)
                cell(r,cols[1],rows[r][cols[1]] if compact(rows[r][cols[1]])==nature else nature)
            for c,v,u in ((cols[2],value,unit),(cols[3],rate,'元'),(cols[4],charge,unit)):
                raw=rows[r][c].strip();suffix=raw[-1:] if c==cols[3] and raw.endswith(('%','％')) else ''
                cell(r,c,shown(dict(value=v,unit='元'),u,raw[:-1] if suffix else raw)+suffix)
    schedule.stage(builder,TOPIC,entries,refs)
    if kind=='other_ranked':
        labels={reference(sources.base,table,r,c).split('#')[1] for r in range(1,len(rows)-1) for c in cols[:2]}
        for op in builder.operations:
            if op['location'] in labels:
                op.update(host_authorized=True,field_binding=dict(kind='ranked_other_receivable_text',old=op['old'],new=op['new']))


def writer_authority(baseline,operations):
    """Rebuild operations whose text or ownership cannot be checked from the target cell alone."""
    from .direct_obligations import classify_locked_inputs, load
    from .direct_protection_plan import REBUILT_FIELD_TAGS
    requested=isinstance(operations,list) and any(isinstance(o,dict) and isinstance(o.get('field_binding'),dict)
                  and o['field_binding'].get('kind') in REBUILT_FIELD_TAGS for o in operations)
    if not requested:
        return {}
    source=Path(baseline).resolve()
    for root in source.parents:
        config=root/'input.json'
        if not config.is_file():
            continue
        data=load(config)
        if not isinstance(data,dict) or not isinstance(data.get('baseline_path'),str) or (root/data['baseline_path']).resolve()!=source:
            continue
        builder,*_=classify_locked_inputs(root,data)
        return {op['location']:op for op in builder.operations
                if op.get('field_binding',{}).get('kind') in REBUILT_FIELD_TAGS}
    return {}
