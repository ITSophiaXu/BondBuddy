"""Primary-only literal period assignments for an explicit numeric series.

This produces location evidence, never financial keys, values or source truth.
The independent reviewer continues to read the accepted raw XML separately.
"""
import re
from collections import defaultdict
from .primitives import compact,semantic_text,PRIMARY_ACCOUNTS,FLOW
from .period_binding import date_roles
from .semantic_rules import LOCATOR_RULES,REVIEW_RULES


def annotate(references,text,names,issuer):
    view=semantic_text(text,(issuer,));labels=re.compile('|'.join(re.escape(n) for n in sorted(names,key=len,reverse=True)))
    groups=defaultdict(list);rule=LOCATOR_RULES['literal_series']
    for ref in references:
        if ref['account'] not in PRIMARY_ACCOUNTS or ref['account'] in FLOW or ref['unit'] not in ('元','万元','亿元') or ref['foreign'] or ref['value_type'] not in ('level','historical'):continue
        start=ref['span'][0];lo=max(view.rfind(mark,0,start) for mark in '。；;')+1
        hits=list(labels.finditer(view,lo,start))
        if hits:groups[(lo,hits[-1].start(),hits[-1].end(),ref['account'],ref['unit'])].append(ref)
    for (lo,_,label_end,name,_),group in groups.items():
        if len(group)<2:continue
        first=group[0]['span'][0];tail=view[label_end:first]
        local_dates=date_roles(view[lo:],entities=(issuer,))
        dates=[{**d,'span':[n+lo for n in d['span']]} for d in local_dates if d['role'] in ('data','interval') and d['span'][1]+lo<=first]
        inline=[d for d in dates if label_end<=d['span'][0]]
        selected=inline or dates
        for d in reversed(inline):a,b=d['span'];tail=tail[:a-label_end]+tail[b-label_end:]
        if not re.fullmatch(rule['predicate'],compact(tail)):continue
        if not all(re.fullmatch(rule['joiners'],view[a['span'][1]:b['span'][0]]) for a,b in zip(group,group[1:])):continue
        observed=list(selected)
        # A compressed range has no separate literal token for each member.
        # Leave it pending rather than borrowing frozen or requested dates.
        spans=[m.span() for m in re.compile(REVIEW_RULES['point_year_series']['pattern']).finditer(view,lo,first)]
        if any(d['span'][0]<b and a<d['span'][1] for d in selected for a,b in spans):continue
        if len(observed)!=len(group) or len({(d.get('start'),d['end']) for d in observed})!=len(group):continue
        if any(d.get('start') for d in observed):continue
        for index,(ref,date) in enumerate(zip(group,observed)):
            ref['period']=date['end']
            ref['_literal_series']=(index,len(group),date.get('start'),date['end'])
    return references
