"""Reconcile intangible-asset carrying classes, amortization and impairment across the four accounting sections."""
import re
from .direct_asset_note_disclosures import current_balances,disclose_source_period,opening
from .direct_carrying_component import HEADINGS
from .direct_closed_statement_details import DASH,exact_money
from .direct_component_note import AmbiguousNote,reference,require
from .direct_component_share import REPORT_WINDOW,SCHEDULE_PREFIX
from .direct_financial_ratio_schedules import attached_basis,schedule_context
from .direct_narrative_series import agrees
from .direct_note_backed_series import note_item_authority
from .direct_note_schedule_rollforward import actual_sources,existing_period_gap,header_basis_safe
from .direct_source_facts import CONTINUATION,NOTE_ITEM,NOTE_CHAPTER,UNIT,UNIT_SCALE,amount,compact,label_key,periods

TOPIC='无形资产'
OTHER_MEASURE=re.compile(r'公允价值|评估(?:值|价|口径)|逐宗|单宗|土地面积')
SCOPE_DECLARATION=re.compile(r'^(?:(?:附注|说明)[:.]?)?(?:本附注|本章|本节|(?:以下|下列)(?:各项?|各表|报表|所有|分类)|'
                             r'本(?:报告|次|份)(?:的)?(?:各项|所有|附注|分类)|无形资产(?:项目|附注|分类|明细))')

def positions(tables):
    result={}; axis=None; labels={}
    for tab in tables:
        for i,row in enumerate(tab['rows'][1:],1):
            require(row and len(row)==len(tab['rows'][0]))
            name=label_key(row[0]); heading=next((k for k,p in HEADINGS.items() if p.fullmatch(name)),None)
            if heading:
                axis=heading;name='total';require(axis not in labels);labels[axis]=set()
            require(axis and name and name not in labels[axis])
            labels[axis].add(name);result[axis,name]=(tab,i)
    require(set(labels)==set(HEADINGS) and len(labels['net'])>=3 and all(group==labels['net'] for group in labels.values()))
    return result

def close_rows(values,control,operands=None):
    names={k for role,k in values if role=='net'}-{'total'}
    require(values['net','total']==control)
    for role in ('cost','depreciation','net'):
        total=values[role,'total']
        require(total is not None)
        missing=[k for k in names if values[role,k] is None]
        require(not missing or role=='depreciation' and len(missing)==1)
        if missing:
            absent=missing[0]
            values[role,absent]=total-sum(values[role,k] for k in names if k!=absent)
            if operands is not None:
                operands[role,absent]={k for k in values if k[0]==role and k[1]!=absent}
        require(all(values[role,k]>=0 for k in names) and sum(values[role,k] for k in names)==total)
    for k in names|{'total'}:
        loss=values['cost',k]-values['depreciation',k]-values['net',k]
        require(loss>=0 and values['impairment',k] in (None,loss))
        if operands is not None and values['impairment',k] is None:
            operands['impairment',k]={('cost',k),('net',k)}|operands.get(('depreciation',k),{('depreciation',k)})
        values['impairment',k]=loss
    require(sum(values['impairment',k] for k in names)==values['impairment','total'])
    return values

def signed_schedule(sources,day,balances,refs,*,date_classes=False):
    from .direct_note_table_declarations import attached_declaration_lines,qualified,verified_marker_meanings
    candidates=[]
    for rel,blocks in sources.notes:
        for start,b in enumerate(blocks):
            marker=NOTE_ITEM.match(compact(b.get('text')))
            if not marker or label_key(marker[2])!=TOPIC:continue
            if date_classes:
                # Declarations before the first item govern every classification in that chapter.
                cover=[];chapter=[];active=cover
                for prior in blocks[:start]:
                    line=compact(prior.get('text'))
                    if NOTE_CHAPTER.match(line):
                        chapter=[];active=chapter
                    elif NOTE_ITEM.match(line):
                        active=None
                    elif active is not None and SCOPE_DECLARATION.match(line):
                        active.append((prior['index'],line))
                for idx,line in (*cover,*chapter):
                    require(not qualified(line) and not OTHER_MEASURE.search(line))
                    refs.add(f'{rel}#docx/p/{idx}')
            tables=[];axes={};scale_by={};local_lines={}
            for item in blocks[start+1:]:
                line=compact(item.get('text'))
                if NOTE_ITEM.match(line) or NOTE_CHAPTER.match(line):break
                if 'rows' not in item:
                    if line and not CONTINUATION.fullmatch(line.strip('():')):
                        local_lines[item['index']]=line
                    continue
                hdr=list(map(compact,item['rows'][0]))
                require(hdr[0] in ('项目','类别') and hdr.count('期末余额')==1 and hdr.count('年初余额')==1)
                scale,policy=note_item_authority(blocks,item['index'],TOPIC,sources.issuer,day)
                if date_classes:
                    require(header_basis_safe([hdr],sources.issuer,'consolidated')
                            and not any(qualified(h) or OTHER_MEASURE.search(h) for h in hdr))
                    attached=attached_declaration_lines(blocks,[item],sources.issuer,balance_columns=True)
                    require(not any(OTHER_MEASURE.search(line) for line in attached.values()))
                    for column in ('opening','closing'):
                        meanings=verified_marker_meanings(attached,sources.issuer,day,'point',scale,balance_column=column)
                        require(all(v=='zero' for v in meanings.values()))
                    refs.update(f'{rel}#docx/p/{idx}' for idx in attached)
                refs.update(f'{rel}#docx/p/{idx}' for idx in policy)
                tables.append(item);axes[item['index']]=(hdr.index('期末余额'),hdr.index('年初余额'));scale_by[item['index']]=scale
            if date_classes:
                # Every caption in this note item must belong to the full issuer classification.
                for idx,line in local_lines.items():
                    require(not qualified(line) and not OTHER_MEASURE.search(line) and (f'{rel}#docx/p/{idx}' in refs or
                            re.fullmatch(r'无形资产(?:情况|构成|分类|明细)(?:表)?[:。]?',label_key(line))))
            data=positions(tables)
            solved=[]; dependencies={}; closing={}
            for axis,control in enumerate(balances):
                values={}
                for key,(tab,i) in data.items():
                    g=tab['index'];col=axes[g][axis];scale=scale_by[g];v=tab['rows'][i][col];n=amount(v)
                    require(exact_money(n,scale) if n is not None else compact(v) in DASH)
                    values[key]=None if n is None else n*scale
                    cell=reference(rel,tab,i,col)
                    if axis==0:closing[key]=cell
                    refs.update((reference(rel,tab,0,col,True),reference(rel,tab,i,0),cell))
                solved.append(close_rows(values,control,dependencies if axis==0 else None))
            candidates.append((solved,closing,dependencies))
    require(len(candidates)==1)
    return candidates[0]


def dated_net_classes(sources,day):
    """Corroborate only the physical net-class cells against both controls and the dated opening classification."""
    from .direct_liability_notes import principal_history
    from .direct_note_table_declarations import qualified
    cache=sources.__dict__.setdefault('intangible_net_class_dates',{})
    if day in cache:return cache[day]
    try:
        balances,refs=current_balances(sources,TOPIC,day)
        require(balances[0]!=balances[1])
        prior=opening(day)
        principal_history(sources,TOPIC,prior,refs,current_control=balances[1])
        (closing,opening_values),cells,_=signed_schedule(sources,day,balances,refs,date_classes=True)
        histories=[]
        for table in sources.blocks.values():
            if not table.get('simple') or table.get('entity_section',{}).get('name') not in (None,sources.issuer):continue
            context=schedule_context(sources,table)
            titles=[]
            for idx,line in context:
                text=REPORT_WINDOW.sub('',SCHEDULE_PREFIX.sub('',line.replace(sources.issuer,'发行人'),count=1),count=1)
                if re.fullmatch(r'发行人(?:合并)?(?:的)?无形资产(?:情况)?(?:明细|构成|分类)(?:情况|表)?',text):titles.append(idx)
            if not titles:continue
            rows=table['rows']; dates=[c for c,v in enumerate(rows[0]) if [(d,k) for d,k,_ in periods(v)]==[(prior,'point')]]
            if not dates:continue
            require(len(titles)==len(dates)==1)
            units=[u for idx,line in context if idx>=titles[0] for u in UNIT.findall(line)]
            context+=list(attached_basis(sources,table,through_section=True))
            require(len(units)==1 and header_basis_safe([rows[0],*[[s] for _,s in context]],sources.issuer,'consolidated',units[0])
                    and not any(qualified(s) or OTHER_MEASURE.search(s) for _,s in context))
            dest=positions([table]);require(dest.keys()==opening_values.keys())
            col=dates[0]
            history={sources.cell(table,0,col),*(sources.para(i) for i,_ in context)}
            for key,(_,r) in dest.items():
                raw=rows[r][col]
                require(agrees(opening_values[key]/UNIT_SCALE[units[0]],raw) if compact(raw) not in DASH else opening_values[key]==0)
                history.update(sources.cell(table,r,c) for c in (0,col))
            histories.append(history)
        require(len(histories)==1)
        refs.update(histories[0]);require(None not in refs);actual_sources(sources,refs)
        cache[day]=({cell:(k,closing[role,k]) for (role,k),cell in cells.items() if role=='net' and k!='total'},refs)
    except AmbiguousNote:
        cache[day]=({},set())
    return cache[day]

def proof(sources,table,r,c,meta):
    from .direct_liability_notes import principal_history
    try:
        day=meta['period']; before=meta['old_period']; unit=meta['unit']; rows=table['rows']
        require(meta['scope']=='consolidated' and meta['period_kind']=='point' and table.get('simple')
                and meta['topic']==TOPIC and table.get('entity_section',{}).get('name') in (None,sources.issuer))
        context=[*schedule_context(sources,table),*attached_basis(sources,table,through_section=True)]
        titles={i for i,s in context if '发行人' in s.replace(sources.issuer,'发行人') and
                re.search(r'无形资产(?:情况)?(?:明细|构成)(?:表)?$',s)}
        require(len(titles)==1 and header_basis_safe([rows[0],*[[s] for _,s in context]],sources.issuer,'consolidated',unit))
        dates={}
        for i,v in enumerate(rows[0][1:],1):
            ds=periods(v);require(len(ds)==1 and ds[0][1]=='point' and ds[0][0] not in dates)
            dates[ds[0][0]]=i
        require(dates.get(before)==c and day not in dates and opening(day) in dates)
        dest=positions([table]); target=next(k for k,(_,i) in dest.items() if i==r)
        require(target[0] in ('depreciation','impairment'))
        refs={sources.para(i) for i,_ in context};balances,book=current_balances(sources,TOPIC,day);refs.update(book)
        historic=principal_history(sources,TOPIC,before,refs)
        principal_history(sources,TOPIC,opening(day),refs,current_control=balances[1])
        require(agrees(historic/UNIT_SCALE[unit],rows[dest['net','total'][1]][c]))
        solved,closing,dependencies=signed_schedule(sources,day,balances,refs)
        require(dest.keys()==solved[1].keys())
        for key,(_,i) in dest.items():
            prior=rows[i][dates[opening(day)]]
            require(agrees(solved[1][key]/UNIT_SCALE[unit],prior) if compact(prior) not in DASH else solved[1][key]==0)
            refs.update(sources.cell(table,i,col) for col in (0,c,dates[opening(day)]))
        require(None not in refs);actual_sources(sources,refs)
        used=dependencies.get(target,{target})-{('net','total')}
        amount_refs={closing[key] for key in used}
        role,name=target
        metric='累计摊销' if role=='depreciation' else '减值准备'
        label=metric+'合计' if name=='total' else name+metric
        return solved[0][target],label,amount_refs,target in dependencies,refs,titles.pop()
    except AmbiguousNote:
        return None


def publish(builder,loc,old,info,result):
    from .direct_note_period_limits import source_columns
    from .direct_obligations import shown
    value,label,cells,derived,refs,title=result
    sources=builder.facts.component_shares
    day,before=info['period'],info['old_period']
    affected=cells & source_columns(sources,day).keys()
    display=shown(dict(value=value,unit='元'),info['unit'],old)
    reason='verified_intangible_carrying_bridge'
    if affected:
        text=(f'无形资产附注的{label}原格未列金额，按表列构成暂算为{value:,.2f}元。' if derived else
              f'无形资产附注列示{label}{value:,.2f}元。')
        disclose_source_period(builder,sources.blocks[title],day,affected,text,refs,label,
                               reason='intangible_bridge_period_unverified',statement_can_date_fields=False)
        display=existing_period_gap(old,before)
        reason='intangible_bridge_period_unverified'
    builder.add('unchanged' if old==display else 'ready','table_cell',loc,old,reason,
                refs=sorted(refs),new=display,extra={**info,'statement_schedule':TOPIC,'disclosed_gap':bool(affected)})
    if affected and display!=old:
        builder.operations[-1].update(host_authorized=True,field_binding=dict(kind='historical_gap',old=old,new=display,period=before))
