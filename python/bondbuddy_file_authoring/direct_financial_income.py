"""Independent original income-format proof; no plan, expected or primary mapping."""
import re
from .financial.primitives import account,compact,semantic_text,periods
from .financial.semantic_rules import ROLE_EQUIVALENCE,VOCABULARY


def format_evidence(caption,rows,label_column,owner,outline):
    rule=ROLE_EQUIVALENCE['ordinary_income_topline_total']
    caption=semantic_text(caption,(owner,))
    for date in reversed(periods(caption)):caption=caption[:date['span'][0]]+caption[date['span'][1]:]
    for name in ('caption_number','caption_owner','caption_unit'):caption=re.sub(VOCABULARY[name]['pattern'],'',caption)
    if re.sub(r'[^\w\u4e00-\u9fff]','',caption)!=rule['caption']:return None
    labels=[value for row in rows for col,_,value in row if col==label_column and value.strip()]
    claims=[(account(raw),*outline(raw,owner),raw) for raw in labels]
    sources=[r for r in claims if r[0]==rule['source']]
    if not sources or any(r[0]==rule['target'] for r in claims):return None
    for canonical,rank,prefix,raw in claims:
        if canonical==rule['source']:continue
        tail=compact(raw[prefix:])
        if tail.startswith(VOCABULARY['subset_prefix']['value']) or re.search(rule['outside_operating'],canonical):continue
        if re.search(rule['revenue_component'],canonical):return None
    ranks=[rank for _,rank,_,_ in claims if rank is not None]
    top=min(ranks) if ranks else None
    flat=not ranks
    closing=[r for r in claims if r[0]==rule['closing'] and (flat or r[1] is not None and r[1]==top)]
    proven=(len(sources)==1 and (flat or sources[0][1] is not None and sources[0][1]==top) and len(closing)==1 and
            any(re.fullmatch(rule['subtraction'],compact(raw)) for raw in labels))
    return 'proven' if proven else 'possible'


def expand_source_evidence(records):
    """Keep raw facts and possible conflicts alongside a proven role equivalent."""
    from .direct_financial_periods import uncertain_identity
    rule=ROLE_EQUIVALENCE['ordinary_income_topline_total'];result=[]
    for record in records:
        status=record.get('ordinary_income_format');key=record.get('key')
        if not status:result.append(record);continue
        if key and (key[3] or key[4]!='whole' or key[6]!='flow' or key[7]!='account'):
            result.append(record);continue
        alternate=tuple((*key[:2],rule['target'],*key[3:])) if key else None
        if status=='possible' and alternate:
            start,end=record.get('period_claim',(None,None))
            record={**record,'uncertain_identity':uncertain_identity(alternate,'',[{'start':start,'end':end}])}
        result.append(record)
        if status=='proven' or not alternate:
            result.append({**record,'key':alternate,'account':rule['target'],
                           'literal_statement_item':True,'equivalence_rule':rule['version']})
    return result
