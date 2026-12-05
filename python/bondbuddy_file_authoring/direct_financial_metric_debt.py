"""Reconcile the interest-bearing component of a printed total-debt definition."""
from decimal import Decimal, ROUND_HALF_UP

from . import direct_debt_disclosures as debt
from .direct_component_note import AmbiguousNote, require
from .direct_narrative_series import NON_STATUTORY, OTHER_COMPANY, agrees
from .direct_narrative_subjects import issuer_named
from .direct_obligations_narrative import THIRD_PARTY
from .direct_source_facts import FOREIGN, UNIT, UNIT_SCALE, amount, compact, periods, scopes

BALANCES=('短期借款','一年内到期的非流动负债','长期借款','应付债券')
LEASE='长期应付款中有息债务'
FORMULA='+'.join((*BALANCES,LEASE))


def by_financing_type(sources,tables,before,old_total,totals):
    results=[]
    for table,kind,unit,_,ctx in tables:
        if kind!='interest' or unit not in UNIT_SCALE:
            continue
        rows=table['rows']
        dated=[c for c,v in enumerate(rows[0]) if [(d,k) for d,k,_ in periods(v)]==[(before,'point')]
               and c<len(rows[1]) and compact(rows[1][c]) in ('金额','余额')]
        if len(dated)!=1:
            continue
        col=dated[0]
        refs={sources.cell(table,0,col),sources.cell(table,1,col)}
        captions=[(p,s) for p,s in ctx if issuer_named(s,sources.issuer) and ('有息债务' in s or '有息负债' in s) and
                  not any(rx.search(s.replace(sources.issuer,'')) for rx in (NON_STATUTORY,OTHER_COMPANY,THIRD_PARTY))]
        require(captions)
        refs.update(sources.para(p) for p,_ in captions)
        classes={}
        quant=[]
        for r,row in enumerate(rows[2:],2):
            key=debt._bucket(row[0])
            sample=amount(row[col])
            require(key and key not in classes and sample is not None)
            classes[key]=sample*UNIT_SCALE[unit]
            quant.append(Decimal(1).scaleb(sample.as_tuple().exponent)/2)
            refs.update([sources.cell(table,r,0),sources.cell(table,r,col)])
        signed_total=classes.pop('interest',None)
        require(None not in refs and signed_total==old_total and {'lease','bank'}<=classes.keys() and
                classes.keys()&{'公司债券','企业债券','债务融资工具'} and classes.keys()<=totals.keys())
        require(abs(sum(classes.values())-signed_total)<=sum(quant)*UNIT_SCALE[unit])
        target=sum(totals[k][0] for k in classes)
        current_refs={ref for k in classes for ref in totals[k][1]}
        results.append((refs,target,current_refs))
    require(len(results)==1)
    return results[0]


def historic_components(sources,tables,day):
    """The printed financing breakdown must have the issuer, amount column, unit and an independently footed total."""
    candidates=[]
    for table,kind,unit,_,context in tables:
        if (kind!='overall' or unit not in UNIT_SCALE or
                (table.get('entity_section') or {}).get('name',sources.issuer)!=sources.issuer):
            continue
        captions=[(p,compact(t).replace(sources.issuer,'发行人')) for p,t in context if
                  '有息' in t and issuer_named(t,sources.issuer) and
                  not any(pat.search(t.replace(sources.issuer,'')) for pat in (NON_STATUTORY,OTHER_COMPANY,THIRD_PARTY))]
        if captions:
            local=[(n,t) for n,t in context if n>=captions[-1][0]]
            if any(any(rx.search(t.replace(sources.issuer,'')) for rx in (NON_STATUTORY,FOREIGN,OTHER_COMPANY,THIRD_PARTY))
                   or scopes(t)-{'consolidated'} for _,t in local):
                continue
            units=[(n,u) for n,t in local for u in UNIT.findall(compact(t))]
            if {u for _,u in units}!={unit}:
                continue
            candidates.append((table,unit,[*captions,*units]))
    require(len(candidates)==1)
    table,unit,captions=candidates[0]
    dates=[c for c,v in enumerate(table['rows'][0]) if [(d,k) for d,k,_ in periods(v)]==[(day,'point')] and
           c<len(table['rows'][1]) and compact(table['rows'][1][c])=='金额']
    require(len(dates)==1)
    col=dates[0]
    refs={sources.cell(table,0,col),sources.cell(table,1,col),*(sources.para(p) for p,_ in captions)}
    original={}
    for r,row in enumerate(table['rows'][1:],1):
        label=compact(row[0])
        if label not in (*BALANCES,LEASE,'合计'):
            require(r==1 or not any(compact(v) for v in row))
            continue
        require(label not in original and amount(row[col]) is not None)
        original[label]=amount(row[col])*UNIT_SCALE[unit]
        refs.update((sources.cell(table,r,col),sources.cell(table,r,0)))
    require(set(original)==set((*BALANCES,LEASE,'合计')) and None not in refs)
    prior=sum(original[k] for k in (*BALANCES,LEASE))
    # Each input and the total were independently rounded for display.
    precision=[amount(row[col]).as_tuple().exponent for row in table['rows'][1:] if compact(row[0]) in original]
    require(abs(prior-original['合计'])<=sum(Decimal(1).scaleb(e)/2 for e in precision)*UNIT_SCALE[unit])
    return original,refs,unit,{compact(row[0]):row[col] for row in table['rows'][1:] if compact(row[0]) in original}


def historical_formula(sources,period,scope,components,unit,printed,refs):
    """Use the four complete statement rows plus the separately identified interest-bearing payable."""
    from .direct_financial_ratio_schedules import account
    total=components[LEASE]
    for label in BALANCES:
        value=account(sources,label,scope,period,period,False,refs)
        if label=='一年内到期的非流动负债':
            require(0<=components[label]<=value)
        else:
            require(agrees(value/UNIT_SCALE[unit],printed[label]))
        total+=value
    return total


def debt_basis(builder,sources,before,day,scope,comparison=None):
    from .direct_financial_ratio_schedules import account
    require(scope=='consolidated')
    tables,names=debt._tables(list(sources.blocks.values()),before)
    original,refs,unit,printed=historic_components(sources,tables,before)
    prior_formula=historical_formula(sources,before,scope,original,unit,printed,refs)
    maturities='一年内到期的非流动负债'
    control=debt._controls(builder,day)
    indexes=[debt.loan_index(blocks,rel,sources.issuer,day,control) for rel,blocks in sources.notes]
    indexes=[index for index in indexes if index['short'] or index['long']]
    require(len(indexes)==1)
    totals=debt._totals(indexes[0],control,names,sources.base)
    require('lease_net' in totals and 'current_noncurrent' in totals)
    value,note_refs=totals['lease_net']
    current_refs=set(note_refs)
    due,due_refs=totals['current_noncurrent']
    full_due=account(sources,maturities,scope,day,day,True,current_refs)
    require(0<=due<=full_due)
    current_refs.update(due_refs)
    principal=value+due+sum(account(sources,k,scope,day,day,True,current_refs) for k in BALANCES if k!=maturities)
    prior_refs,type_total,type_refs=by_financing_type(sources,tables,before,original['合计'],totals)
    require(abs(principal-type_total)<Decimal('.01'))
    interest=debt._one(indexes[0],maturities,'应付利息')
    difference=full_due-due
    if difference:
        require(interest and difference==interest[0])
        current_refs.update(interest[1])
    total=principal+difference
    refs.update(prior_refs)
    current_refs.update(type_refs)
    if comparison is not None:
        comparison['prior_principal']=original['合计']
        debt.component_periods.bind_operands(builder,indexes[0],totals,day)
        current_refs.update(totals['lease_net'][1])
        # The formula uses the *entire* formal maturity line. Its own date
        # depends on the noncurrent lease component, not the accrued-interest split.
        lease_periods=debt.component_periods.fields(totals,'lease_net')
        split_periods=debt.component_periods.fields(totals,'current_noncurrent')
        if difference:
            split_periods.update(debt.component_periods.fields(totals,'interest_payable'))
        if lease_periods or split_periods:
            comparison.update(lease_periods=lease_periods,split_periods=split_periods)
            if totals.get('dated_noncurrent_lease') and not lease_periods:
                comparison['noncurrent_lease']=totals['lease_net'][0]
        if difference or lease_periods or split_periods:
            comparison.update(maturities=full_due,interest=difference,principal=principal,total=total,refs=current_refs)
    return (prior_formula,refs),(total,current_refs)


def bind_basis(builder,sources,definitions,before,day,scope):
    cache=sources.__dict__.setdefault('_metric_total_debt',{})
    for period in (before,day):
        cache.pop((scope,period),None)
    forms=definitions.get('全部债务',[])
    if len(forms)!=1 or forms[0][0]!=FORMULA:
        return
    try:
        comparison={}
        old,current=debt_basis(builder,sources,before,day,scope,comparison)
    except AmbiguousNote:
        return
    for period,out in [(before,old),(day,current)]:
        if period!=day or not comparison.get('lease_periods'):
            cache[scope,period]=(out[0],{*out[1],forms[0][1]})
    sources.__dict__.setdefault('_metric_principal_comparators',{})[scope,before]=comparison['prior_principal']
    return comparison


def historical_metric_values(sources,table,tables,scope,col,period,unit,positions,refs):
    """Check both cells against the printed formula independently of whether they happen to agree with one another."""
    from .direct_financial_ratio_schedules import account
    from .direct_obligations import shown
    from .direct_obligations_narrative import dated
    rows=table['rows']
    printed_debt,printed_equity,printed_ratio=(rows[r][col] for r in positions)
    borrowings,equity=amount(printed_debt),amount(printed_equity)
    require(borrowings is not None and borrowings>=0)
    for r in positions:
        refs.update((sources.cell(table,r,0),sources.cell(table,r,col)))
    require(None not in refs)
    stamp=period[:4]+'年末' if period.endswith('-12-31') else dated(period,'point')
    try:
        history,control_refs,financing_unit,printed=historic_components(sources,tables,period)
        refs.update(control_refs)
        total=historical_formula(sources,period,scope,history,financing_unit,printed,refs)
        require(total>=0)
    except AmbiguousNote:
        if equity is not None and borrowings+equity>0 and agrees(100*borrowings/(borrowings+equity),printed_ratio):
            return {},''
        return {},f'{stamp}同列债务和权益与原列债务资本比率不一致，公式所需的原始金额待核实，保留原列比例。'
    debt_value=shown(dict(value=total,unit='元'),unit,printed_debt)
    changes={}
    different_rates=False
    if not agrees(total/UNIT_SCALE[unit],printed_debt):
        changes['全部债务']=debt_value
    try:
        confirmed_equity=account(sources,'所有者权益合计',scope,period,period,False,refs)
        require(agrees(confirmed_equity/UNIT_SCALE[unit],printed_equity) and total+confirmed_equity>0 and amount(printed_ratio) is not None)
        actual_rate=100*total/(total+confirmed_equity)
        rate_value=shown(dict(value=actual_rate,unit='元'),'元',printed_ratio)
        if not agrees(actual_rate,printed_ratio):
            changes['债务资本比率']=rate_value
        if not changes:
            return {},''
        ratio_text=(f'以同期所有者权益{printed_equity.strip()}{unit}复算债务资本比率为{rate_value}%'
                    f'（原列{printed_ratio.strip()}%）。')
        financing=history['合计']
        if financing!=total and financing+confirmed_equity>0:
            principal_rate=100*financing/(financing+confirmed_equity)
            printed_rate=shown(dict(value=principal_rate,unit='元'),'元',printed_ratio)
            different_rates=printed_rate!=rate_value
            ratio_text+=f'使用同一权益金额，按融资项目账面余额口径复算为{printed_rate}%。'
    except AmbiguousNote:
        ratio_text='同期权益或比率的原列口径待核实，保留原列比例。'
    principal=shown(dict(value=history['合计'],unit='元'),unit,printed_debt)
    if different_rates and amount(principal)==amount(debt_value):
        # A whole-unit display can hide the difference that produces distinct rates.
        principal=format((history['合计']/UNIT_SCALE[unit]).normalize(),',f')
        debt_value=format((total/UNIT_SCALE[unit]).normalize(),',f')
    text=(f'{stamp}融资项目账面余额合计{principal}{unit}。原表全部债务列示{printed_debt.strip()}{unit}，'
          f'按表下公式计入一年内到期的非流动负债全额，全部债务为{debt_value}{unit}。'+ratio_text)
    residual=history['合计']-sum(history[k] for k in (*BALANCES,LEASE))
    if residual:
        printed_residual=shown(dict(value=abs(residual),unit='元'),unit,printed_debt)
        text+=f'按已列各分项精度复算，融资项目账面余额之和与原表合计有{printed_residual}{unit}尾差。'
    if ('全部债务' in changes or different_rates) and agrees(history['合计']/UNIT_SCALE[unit],printed_debt):
        # The published debt agrees with the dated financing schedule. A calculation using
        # full current maturities explains another basis without restating the published measure.
        return {},text+'原列债务与同期融资项目合计一致，两种计量口径的差异需编制方确认；保留原披露的历史债务及比率。'
    text+='原列指标采用的口径待编制方确认。'
    return changes,text


def reconcile_summary(builder,sources,table,heads,scope,owner_refs,unit,definitions,before,day,comparison):
    from .direct_financial_ratio_schedules import row_label
    from .direct_obligations_narrative import dated
    from .direct_relationship_disclosures import attached_disclosure
    debt_form=definitions.get('全部债务',[])
    ratio_form=definitions.get('债务资本比率',[])
    if not (scope=='consolidated' and len(heads)==2 and len(debt_form)==len(ratio_form)==1 and
            debt_form[0][0]==FORMULA and ratio_form[0][0].removesuffix('×100%')=='全部债务/(全部债务+所有者权益)'):
        return
    rows=table['rows']
    positions=[]
    for label,metric_unit in [('全部债务',None),('所有者权益',None),('债务资本比率','%')]:
        units=(None,unit) if metric_unit is None else (metric_unit,)
        hits=[r for r,row in enumerate(rows) if row_label(row[0])[0]==label and row_label(row[0])[1] in units]
        if len(hits)!=1:
            return
        positions.append(hits[0])
    d,e,r=positions
    if not (heads[0]<d<heads[1] and heads[0]<e<heads[1]<r):
        return
    basis_refs={*owner_refs,debt_form[0][1],ratio_form[0][1]}
    all_refs=set(basis_refs)
    explanations=[]
    tables,_=debt._tables(list(sources.blocks.values()),before)
    axes=[[periods(cell) for cell in rows[h]] for h in heads]
    for col in range(1,len(rows[0])):
        point=axes[0][col]
        flow=axes[1][col]
        if len(point)!=1 or len(flow)!=1:
            continue
        period=point[0][0]
        retained=period.endswith('-12-31') and builder.pairs.get((scope,period))==period
        if (point[0][1]!='point' or flow[0][:2]!=(period,'flow') or not (retained or period==before)
                or any(sum(len(v)==1 and v[0][0]==period for v in axis)!=1 for axis in axes)):
            continue
        refs={*basis_refs,*(sources.cell(table,h,col) for h in heads)}
        try:
            changes,detail=historical_metric_values(sources,table,tables,scope,col,period,unit,positions,refs)
        except AmbiguousNote:
            continue
        if retained:
            for label,value in changes.items():
                row=d if label=='全部债务' else r
                loc=f'docx/t/{table["index"]}/{row}/{col}'
                if not any(item['location']==loc for item in builder.obligations):
                    builder.add('ready','table_cell',loc,rows[row][col],'financial_ratio_schedule',refs=sorted(refs),new=value,
                                extra=dict(ratio_schedule=dict(label=label,before=period,period=period,scope=scope,unverified=False)))
        if detail:
            explanations.append(detail)
            all_refs.update(refs)
    has_conflict=bool(explanations)
    if comparison and ('lease_periods' in comparison or 'split_periods' in comparison):
        from .direct_financial_ratio_schedules import evaluate
        def money(key):
            return f'{(comparison[key]/UNIT_SCALE[unit]).quantize(Decimal(".01"),rounding=ROUND_HALF_UP):,.2f}{unit}'
        fields=comparison['lease_periods']|comparison['split_periods']
        text=(f'{dated(day,"point")}合并资产负债表列示一年内到期的非流动负债全额{money("maturities")}。'
              +(f'截至{day}，非流动融资租赁款账面余额为{money("noncurrent_lease")}。' if 'noncurrent_lease' in comparison else '')+
              f'按附注列示金额拆分，其中应付利息为{money("interest")}，{debt.component_periods.LABELS["interest"]}为{money("principal")}。'
              f'按表下公式计入该利息后的全部债务为{money("total")}')
        try:
            equity,evidence=evaluate(sources,'所有者权益','',scope,day,True)
            combined=comparison['total']+equity
            require(combined>0)
            ratio=(100*comparison['total']/combined).quantize(Decimal('.01'),rounding=ROUND_HALF_UP)
            text+=f'，相应债务资本比率为{ratio:.2f}%'
            all_refs.update(evidence)
        except AmbiguousNote:
            pass
        text+='。'+debt.component_periods.printed_periods(fields)
        pending='融资租赁分项、全部债务及债务资本比率' if comparison['lease_periods'] else '到期债务账面余额与应付利息的拆分'
        explanations.append(text+f'上述附注分项在{day}的归属待核实，{pending}的目标期归属亦待核实。')
        all_refs.update(comparison['refs'])
        all_refs.update(ref for f in fields for ref in f.refs)
        has_conflict=True
    elif comparison and 'maturities' in comparison:
        updated=[item for item in builder.obligations if item['location'].startswith(f'docx/t/{table["index"]}/') and
                 item.get('ratio_schedule',{}).get('period')==day and not item.get('disclosed_gap')]
        debt_values=[item for item in updated if item['ratio_schedule']['label']=='全部债务']
        ratio_values=[item for item in updated if item['ratio_schedule']['label']=='债务资本比率']
        if len(debt_values)==1:
            def printed(key):
                rounded=(comparison[key]/UNIT_SCALE[unit]).quantize(Decimal('.01'),rounding=ROUND_HALF_UP)
                return f'{rounded:,.2f}{unit}'
            text=(f'{dated(day,"point")}全部债务按表下公式计入一年内到期的非流动负债全额{printed("maturities")}，'
                  f'其中应付利息为{printed("interest")}。已核融资项目账面余额合计为{printed("principal")}，'
                  f'计入该利息后的全部债务为{debt_values[0]["expected"]}{unit}')
            if len(ratio_values)==1:
                text+=f'，相应债务资本比率为{ratio_values[0]["expected"]}%'
            explanations.append(text+'。')
            all_refs.update(comparison['refs'])
            for item in [*debt_values,*ratio_values]:
                all_refs.update(item['evidence'])
    if not explanations:
        return
    last=max(int(ref.rsplit('/',1)[1]) for entries in definitions.values() for _,ref in entries)
    anchor=sources.blocks[last]
    text=''.join(explanations)
    siblings=[op['new'] for op in builder.operations if op['location']==f'docx/p/{last}' and op['kind']=='insert_after']
    existing=attached_disclosure(sources,siblings,anchor,text)
    at=existing or anchor
    all_refs.update((sources.para(last),sources.para(at['index'])))
    rules=[k for k in builder.knowledge if '保留相互冲突的值' in k['text'] or '全部债务和利息按适用模板定义' in k['text']]
    builder.add('unchanged' if existing else 'ready','narrative',f'docx/p/{at["index"]}',at['text'],
                'debt_metric_reconciliation',refs=sorted(all_refs),rules=rules,new=text,op='insert_after',
                extra=dict(ratio_schedule=dict(label='全部债务及债务资本比率',before=before,period=day,scope=scope),
                           disclosed_gap=has_conflict,suggested_insert=text,fact_bindings=[],documentary_gaps=[]))
