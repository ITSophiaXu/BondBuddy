"""Infer unprinted intangible amortization and impairment from the four complete carrying-value sections."""
import re
from .direct_asset_note_disclosures import current_balances,disclose_source_period,opening
from .direct_carrying_component import HEADINGS
from .direct_closed_statement_details import DASH,exact_money
from .direct_component_note import AmbiguousNote,reference,require
from .direct_financial_ratio_schedules import attached_basis,schedule_context
from .direct_narrative_series import agrees
from .direct_note_backed_series import note_item_authority
from .direct_note_schedule_rollforward import actual_sources,existing_period_gap,header_basis_safe
from .direct_source_facts import NOTE_ITEM,NOTE_CHAPTER,UNIT_SCALE,amount,compact,label_key,periods

TOPIC='无形资产'

def positions(tables):
    result={}; axis=None; labels={}
    for tab in tables:
        for i,row in enumerate(tab['rows'][1:],1):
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
        candidates=[]
        for rel,blocks in sources.notes:
            for start,b in enumerate(blocks):
                marker=NOTE_ITEM.match(compact(b.get('text')))
                if not marker or label_key(marker[2])!=TOPIC:continue
                tables=[];axes={};scale_by={}
                for item in blocks[start+1:]:
                    line=compact(item.get('text'))
                    if NOTE_ITEM.match(line) or NOTE_CHAPTER.match(line):break
                    if 'rows' not in item:continue
                    hdr=list(map(compact,item['rows'][0]))
                    require(hdr[0] in ('项目','类别') and hdr.count('期末余额')==1 and hdr.count('年初余额')==1)
                    scale,policy=note_item_authority(blocks,item['index'],TOPIC,sources.issuer,day)
                    refs.update(f'{rel}#docx/p/{idx}' for idx in policy)
                    tables.append(item);axes[item['index']]=(hdr.index('期末余额'),hdr.index('年初余额'));scale_by[item['index']]=scale
                data=positions(tables);require(data.keys()==dest.keys())
                solved=[]; dependencies={}; closing={}
                for axis,control in enumerate(balances):
                    values={}
                    for key,(tab,i) in data.items():
                        g=tab['index'];col=axes[g][axis];scale=scale_by[g];v=tab['rows'][i][col];n=amount(v)
                        require(exact_money(n,scale) if n is not None else compact(v) in DASH)
                        values[key]=None if n is None else n*scale
                        cell=reference(rel,tab,i,col)
                        if axis==0:
                            closing[key]=cell
                        refs.update((reference(rel,tab,0,col,True),reference(rel,tab,i,0),cell))
                    solved.append(close_rows(values,control,dependencies if axis==0 else None))
                for key,(_,i) in dest.items():
                    prior=rows[i][dates[opening(day)]]
                    require(agrees(solved[1][key]/UNIT_SCALE[unit],prior) if compact(prior) not in DASH else solved[1][key]==0)
                    refs.update(sources.cell(table,i,col) for col in (0,c,dates[opening(day)]))
                # The closing net total is separately proved by the dated issuer statement.
                # A class balance, an original cost or an amortization amount has its own date.
                used=dependencies.get(target,{target})-{('net','total')}
                amount_refs={closing[key] for key in used}
                role,name=target
                metric='累计摊销' if role=='depreciation' else '减值准备'
                label=metric+'合计' if name=='total' else name+metric
                candidates.append((solved[0][target],label,amount_refs,target in dependencies))
        require(len(candidates)==1 and None not in refs);actual_sources(sources,refs)
        return (*candidates[0],refs,titles.pop())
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
