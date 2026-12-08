"""Independent literal temporal series; no primary plan, identity or expected."""
import re
from .financial.primitives import compact,within_declared_name
from .financial.semantic_rules import REVIEW_RULES


def _ranges(text,dates,owners):
    rule=REVIEW_RULES['point_year_series']
    for match in re.finditer(rule['pattern'],text):
        lo,hi=match.span()
        if within_declared_name(text,(lo,hi),owners):continue
        if not any(d.get('span') and d['span'][0]<hi and lo<d['span'][1] for d in dates):continue
        yield match


def respectively_dates(text,dates,count,owners=(),point=True):
    """Return a fully observed ordered series, or None without a last-date guess."""
    if not dates or count<1:return None
    result=list(dates)
    if point or any(m['right']=='年度' for m in _ranges(text,dates,owners)):
        expanded=[];spans=[];rule=REVIEW_RULES['point_year_series']
        for match in _ranges(text,dates,owners):
            endings=rule['point_endings'] if point else ('年度',)
            if match['right'] not in endings or match['left'] not in (None,'年',*endings):continue
            first,last=int(match['first']),int(match['last'])
            if first<1 or last<first or last-first+1>count:return None
            lo,hi=match.span();spans.append((lo,hi))
            expanded.extend({'start':None if point else f'{year:04d}-01-01','end':f'{year:04d}-12-31','raw':match[0],'span':[lo,hi]} for year in range(first,last+1))
        if expanded:
            result=[d for d in result if not any(d.get('span') and d['span'][0]<hi and lo<d['span'][1] for lo,hi in spans)]+expanded
            result.sort(key=lambda d:tuple(d.get('span',(0,0))))
    identity=lambda d:d.get('end') if point else (d.get('start'),d.get('end'))
    if len(result)!=count or len({identity(d) for d in result})!=count:return None
    return result


def binding_claim(text,dates,owners=()):
    """Retain ambiguous literal dates, including a range's uncaptured first year."""
    return (tuple(compact(m[0]) for m in _ranges(text,dates,owners)),
            tuple((d.get('start'),d.get('end'),compact(d.get('raw',''))) for d in dates))


def identity_core(key):
    return (*key[:9],key[11])


def uncertain_identity(key,text,dates,owners=()):
    if not key:return None
    ranges=tuple((int(m['first']),int(m['last']),m['right']) for m in _ranges(text,dates,owners))
    return {'core':identity_core(key),'periods':tuple((d.get('start'),d.get('end')) for d in dates),
            'ranges':ranges,'any_period':any(first<1 or last<1 for first,last,_ in ranges)}


def possible_claim(claim,key):
    if claim['core']!=identity_core(key):return False
    if claim['any_period']:return True
    if any(end==key[10] and (key[6]!='flow' or not start or start==key[9]) for start,end in claim['periods']):return True
    year=int(key[10][:4])
    if key[10][4:]!='-12-31':return False
    return any(min(first,last)<=year<=max(first,last) and
               (key[6]!='flow' or kind!='年度' or key[9]==f'{year:04d}-01-01') for first,last,kind in claim['ranges'])
