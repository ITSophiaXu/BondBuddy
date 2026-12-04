"""Reconcile the interest-bearing component of a printed total-debt definition."""
from decimal import Decimal

from . import direct_debt_disclosures as debt
from .direct_component_note import AmbiguousNote, require
from .direct_narrative_series import NON_STATUTORY, OTHER_COMPANY, agrees
from .direct_narrative_subjects import issuer_named
from .direct_obligations_narrative import THIRD_PARTY
from .direct_source_facts import UNIT_SCALE, amount, compact, periods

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


def debt_basis(builder,sources,before,day,scope):
    from .direct_financial_ratio_schedules import account
    require(scope=='consolidated')
    tables,names=debt._tables(list(sources.blocks.values()),before)
    candidates=[]
    for table,kind,unit,_,context in tables:
        if kind!='overall' or unit not in UNIT_SCALE:
            continue
        captions=[(p,compact(t).replace(sources.issuer,'发行人')) for p,t in context if
                  '有息' in t and issuer_named(t,sources.issuer) and
                  not any(pat.search(t.replace(sources.issuer,'')) for pat in (NON_STATUTORY,OTHER_COMPANY,THIRD_PARTY))]
        if captions:
            candidates.append((table,unit,captions))
    require(len(candidates)==1)
    table,unit,captions=candidates[0]
    dates=[c for c,v in enumerate(table['rows'][0]) if [(d,k) for d,k,_ in periods(v)]==[(before,'point')] and
           c<len(table['rows'][1]) and compact(table['rows'][1][c])=='金额']
    require(len(dates)==1)
    col=dates[0]
    refs={sources.cell(table,0,col),sources.cell(table,1,col),*(sources.para(p) for p,_ in captions)}
    original={}
    for r,row in enumerate(table['rows'][1:],1):
        label=compact(row[0])
        if label not in (*BALANCES,LEASE,'合计'):
            continue
        require(label not in original and amount(row[col]) is not None)
        original[label]=amount(row[col])*UNIT_SCALE[unit]
        refs.update((sources.cell(table,r,col),sources.cell(table,r,0)))
        if label in BALANCES:
            value=account(sources,label,scope,before,before,False,refs)
            if label=='一年内到期的非流动负债':
                # The issuer's interest-bearing breakdown can exclude accrued interest and nondebt payables.
                require(0<=original[label]<=value)
            else:
                require(agrees(value/UNIT_SCALE[unit],row[col]))
    require(set(original)==set((*BALANCES,LEASE,'合计')) and None not in refs)
    prior=sum(original[k] for k in (*BALANCES,LEASE))
    # Each input and the total were independently rounded for display.
    precision=[amount(row[col]).as_tuple().exponent for row in table['rows'][1:] if compact(row[0]) in original]
    require(abs(prior-original['合计'])<=sum(Decimal(1).scaleb(e)/2 for e in precision)*UNIT_SCALE[unit])
    control=debt._controls(builder,day)
    indexes=[debt.loan_index(blocks,rel,sources.issuer,day,control) for rel,blocks in sources.notes]
    indexes=[index for index in indexes if index['short'] or index['long']]
    require(len(indexes)==1)
    totals=debt._totals(indexes[0],control,names,sources.base)
    require('lease_net' in totals and 'current_noncurrent' in totals)
    value,note_refs=totals['lease_net']
    current_refs=set(note_refs)
    due,due_refs=totals['current_noncurrent']
    require(0<=due<=account(sources,'一年内到期的非流动负债',scope,day,day,True,current_refs))
    current_refs.update(due_refs)
    total=value+due+sum(account(sources,k,scope,day,day,True,current_refs) for k in BALANCES
                        if k!='一年内到期的非流动负债')
    prior_refs,type_total,type_refs=by_financing_type(sources,tables,before,original['合计'],totals)
    require(abs(total-type_total)<Decimal('.01'))
    refs.update(prior_refs)
    current_refs.update(type_refs)
    return (original['合计'],refs),(total,current_refs)


def bind_basis(builder,sources,definitions,before,day,scope):
    forms=definitions.get('全部债务',[])
    if len(forms)!=1 or forms[0][0]!=FORMULA:
        return
    try:
        old,current=debt_basis(builder,sources,before,day,scope)
    except AmbiguousNote:
        return
    cache=sources.__dict__.setdefault('_metric_total_debt',{})
    for period,out in [(before,old),(day,current)]:
        cache[scope,period]=(out[0],{*out[1],forms[0][1]})
