"""Bind each narrative amount to a labeled fact, a dated scope and physical source."""
import re
from collections import defaultdict
from datetime import date

from .direct_source_facts import DATE, UNIT_SCALE, amount, compact, periods, scopes

MONEY=re.compile(r'([-−]?\d(?:\d|[,，](?=\d{3}(?:\D|$)))*(?:\.\d+)?)\s*(亿元|万元|千元|元)')
CLAUSES=re.compile(r'(?:[^，,；;。！？]|(?<=\d)[,，](?=\d{3}(?:\D|$)))+')
SCOPE={'consolidated':'合并口径','parent':'母公司口径'}


def dated(end,kind):
    day=date.fromisoformat(end)
    if kind=='flow':
        return f'{day.year}年度' if day.month==12 else f'{day.year}年1-{day.month}月'
    return f'{day.year}年{day.month}月{day.day}日'


def render(builder,old,scope,changes,matched,facts,source_refs):
    from .direct_obligations import shown,unique,relabel
    keyed=defaultdict(list)
    for f in facts:
        if f['key'] in matched and builder.facts.bound(f,scope or f['scope'],f['period'],f['period_kind']):
            keyed[f['scope'],f['period'],f['period_kind'],f['key']].append(f)
    bindings=[]
    conflicts=[]
    for (s,end,kind,label),available in sorted(keyed.items()):
        if not unique(available):
            conflicts.extend(f['source'] for f in available)
            continue
        bindings.append(dict(label=label,scope=s,period=end,period_kind=kind,available=available))
    old_dates=periods(old)
    windows={(before,kind,after) for before,kind,after in changes}
    safe=len(windows)==1 and len(old_dates)==1 and bool(bindings) and not conflicts
    if safe:
        first_date,kind,new_date=next(iter(windows))
        safe=old_dates[0][:2]==(first_date,kind) and bool(scope)
    replacements=[]
    used=set()
    seen_amounts=0
    for clause in CLAUSES.finditer(old):
        phrase=clause[0]
        numerals=list(MONEY.finditer(phrase))
        if not numerals:
            continue
        seen_amounts+=len(numerals)
        labels=list(dict.fromkeys(builder.facts.mentions.findall(compact(phrase))))
        if (len(labels)!=len(numerals) or len(numerals)>1 and '分别' not in phrase
                or any(s!=scope for s in scopes(phrase))):
            safe=False
            continue
        for label,m in zip(labels,numerals):
            relevant=[i for i,b in enumerate(bindings) if b['label']==label and b['scope']==scope]
            if len(relevant)!=1 or len(windows)!=1:
                safe=False
                continue
            idx=relevant[0]
            b=bindings[idx]
            before,kind,after=next(iter(windows))
            if b['period']!=after or b['period_kind']!=kind:
                safe=False
                continue
            historical=[f for f in builder.facts.by_key[label] if builder.facts.bound(f,scope,before,kind)]
            historical=historical or [f for f in builder.historical[label] if f['period']==before and
                                      f['period_kind']==kind and f['scope']==scope]
            if not unique(historical) or amount(shown(historical[0],m[2],m[1]))!=amount(m[1]):
                safe=False
                continue
            b['display_unit']=m[2]
            b['display_value']=shown(b['available'][0],m[2],m[1])
            replacements.append((clause.start()+m.start(1),clause.start()+m.end(1),b['display_value']))
            used.add(idx)
    # A range, an unbound percentage, or any other numeric assertion under the
    # date heading cannot silently acquire the new reporting date.
    numeric_skeleton=MONEY.sub('',DATE.sub('',old))
    safe &= seen_amounts==len(list(MONEY.finditer(old))) and not re.search(r'\d',numeric_skeleton)
    safe &= used==set(range(len(bindings))) and bool(used)
    controlled=None
    if safe:
        source_text=old
        for start,end,value in reversed(replacements):
            source_text=source_text[:start]+value+source_text[end:]
        controlled=relabel(source_text,first_date,new_date,kind)
    citations=[]
    sentences=[]
    for b in bindings:
        sample=b['available'][0]
        unit=b.get('display_unit',sample['unit'])
        value=b.get('display_value',sample['value'])
        citations.append(dict(label=b['label'],scope=b['scope'],period=b['period'],unit=unit,value=value,
                              sources=[f['source'] for f in b['available']]))
        sentences.append(f'{dated(b["period"],b["period_kind"])}，{SCOPE[b["scope"]]}{b["label"]}为{value}{unit}。')
    if conflicts or not sentences:
        labels='、'.join(matched)
        period_names='、'.join(dated(n,kind) for _,kind,n in sorted(windows))
        sentences.append(f'{period_names}涉及的{labels}尚有口径或来源差异，相关金额待核实。')
    if not old_dates and windows:
        historic='、'.join(dated(p,k) for p,k in sorted({(old,kind) for old,kind,_ in windows}))
        sentences.insert(0,f'上段所述最近一期数据沿用原稿的{historic}披露。')
    # Only current, scoped sources are eligible citations. Baseline references can
    # corroborate old anchors, but cannot certify a new disclosure.
    return dict(suggested_replace=controlled,suggested_insert=''.join(sentences),fact_bindings=citations,
                unresolved_evidence=sorted(set(conflicts or ([] if citations else source_refs))),
                allowed_actions=(['replace'] if controlled else [])+['insert_after','unresolved'])


def verifies(group,op,text):
    field={'replace':'suggested_replace','insert_after':'suggested_insert'}.get(op.get('kind'))
    if (not field or not group.get(field) or text!=group[field] or not isinstance(op.get('evidence'),list)
            or not op['evidence']):
        return False
    refs=set(op['evidence'])
    if not refs<=set(group['evidence']):
        return False
    bindings=group.get('fact_bindings',[])
    missing=group.get('unresolved_evidence',[])
    return (bool(bindings or missing) and all(refs.intersection(b['sources']) for b in bindings)
            and set(missing)<=refs)
