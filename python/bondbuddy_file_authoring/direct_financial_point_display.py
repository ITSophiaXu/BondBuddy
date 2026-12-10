"""Pure display equivalence for unclassified original rows, never financial keys."""
import re,calendar
from datetime import date
from .financial.primitives import periods,entity_literal
from .financial.semantic_rules import REVIEW_RULES


def normalized_headers(record,raw):
    """Remove one closing-number display only after an exact absolute point.

    Return new literal headers or None. Every other word, measure, membership
    and column claim survives. The caller still proves row/root lineage and
    fresh source counterevidence; this function grants no write authority.
    """
    rule=REVIEW_RULES['original_point_number_display']
    period=tuple(record.get('period_claim',()))
    headers=record.get('header_claim',())
    if record.get('key') is not None or len(period)!=2 or period[0] is not None:
        return None
    if not headers or any(not isinstance(value,str) for value in headers):return None
    found=[(i,d) for i,value in enumerate(headers) for d in periods(value)]
    if len(found)!=1:return None
    index,dt=found[0]
    if dt.get('start') is not None or dt.get('end')!=period[1]:return None
    try:point=date.fromisoformat(period[1])
    except (ValueError,TypeError):return None
    text=headers[index];lo,hi=dt['span']
    if entity_literal(text[lo:hi])!=entity_literal(dt['raw']):return None
    opaque=raw.get('column_claim');closing_in_date=entity_literal(dt['raw']).endswith(rule['closing_word'])
    # The raw reader already recognizes some absolute-point closing displays.
    # In that case the opaque remainder is empty, but the complete literal
    # header still carries the display. Require a whole display token; every
    # following word (including ratio/measure labels) stays in the full claim.
    if opaque=='':
        display=re.match(rule['closing_tail']+r'(?=$|\s|[（(])',text[hi:])
        if display:opaque=entity_literal(display.group(0))
    if opaque==rule['number_word'] and closing_in_date:
        pattern=rule['number_tail']
    elif isinstance(opaque,str) and re.fullmatch(rule['closing_number'],opaque):
        if opaque.startswith('年末') and (point.month,point.day)!=(12,31):return None
        if opaque.startswith('月末') and point.day!=calendar.monthrange(point.year,point.month)[1]:return None
        pattern=rule['closing_tail']
    else:return None
    result=list(headers);match=re.match(pattern,text[hi:])
    if match:
        if entity_literal(match.group(0))!=opaque:return None
        result[index]=text[:hi]+text[hi+match.end():]
        return tuple(result)
    # A separate exact display header is removable, not an arbitrary phrase.
    candidates=[i for i,value in enumerate(headers) if i!=index and entity_literal(value)==opaque]
    if len(candidates)!=1:return None
    return tuple(value for i,value in enumerate(headers) if i!=candidates[0])
