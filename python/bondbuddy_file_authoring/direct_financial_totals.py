"""Independent lexical forms of formal balance-sheet aggregate headings.

The immutable forms carry no values, financial keys or primary proposals.
"""
import re
from collections import defaultdict
from .financial.primitives import account,semantic_text,compact,scope
from .financial.semantic_rules import REVIEW_RULES,STATEMENT_ACCOUNTS,MEASURES,LIMITS,VOCABULARY


def _forms():
    rule=REVIEW_RULES['formal_total_citation'];claims=defaultdict(set)
    for heading in STATEMENT_ACCOUNTS[rule['statement_family']]:
        canonical=account(heading)
        for ending in rule['heading_endings']:
            if canonical.endswith(ending) and len(canonical)>len(ending):
                for noun in rule['nominal_endings']:claims[canonical[:-len(ending)]+noun].add(canonical)
    return tuple(sorted(((literal,next(iter(names))) for literal,names in claims.items() if len(names)==1),key=lambda x:(-len(x[0]),x)))


FORMAL_TOTAL_CITATIONS=_forms()

FORMAL_TOTAL_ACCOUNTS=frozenset(canonical for _,canonical in FORMAL_TOTAL_CITATIONS)


def incomplete_claim(owner,canonical,qualifier,declaration,dates,unit,clause):
    """Possible counterevidence only; never a key, source value or approval."""
    annotations=re.findall(r'[（(]([^）)]*)[）)]',declaration)
    evidence=compact(semantic_text(' '.join((qualifier,*annotations)),(owner,)))
    populations={scope(word) for word in VOCABULARY['reporting_scope_labels']['values'] if word in evidence}
    populations.discard(None)
    measures={name for name,pattern,_,_ in MEASURES if re.search(pattern,evidence)}
    measure=next(iter(measures)) if len(measures)==1 else None if annotations or measures else 'carrying'
    limits=tuple(sorted(name for name,pattern,_,_ in LIMITS if re.search(pattern,evidence)))
    periods=tuple(sorted({d['end'] for d in dates}))
    view=semantic_text(clause,(owner,));ranges=[]
    for match in re.finditer(REVIEW_RULES['point_year_series']['pattern'],view):
        lo,hi=match.span()
        if any(d.get('span') and d['span'][0]<hi and lo<d['span'][1] for d in dates):ranges.append((int(match['first']),int(match['last'])))
    return {'version':REVIEW_RULES['formal_total_citation']['version'],'owner':owner,'account':canonical,
            'scope':next(iter(populations)) if len(populations)==1 else None,'measure':measure,
            'limits':None if annotations and not measures else limits,'whole_account':not annotations,
            'currency':'ratio' if unit in ('%','倍') else 'RMB' if unit in ('元','万元','亿元') else None,
            'ends':periods,'ranges':tuple(ranges),'any_period':not dates}


def possible_claim(claim,key):
    if not key or claim['account']!=key[2]:return False
    # Unknown publishers remain possible counterevidence, never authority.
    if claim['owner'] and claim['owner']!=key[0]:return False
    for name,index in (('scope',1),('measure',6),('limits',8),('currency',11)):
        value=claim[name]
        if value is not None and value!=key[index]:return False
    if claim['whole_account'] and (key[3] or key[4]!='whole' or key[5]!='whole_account' or key[7]!='account'):return False
    if claim['any_period'] or key[10] in claim['ends']:return True
    if key[10][4:]!='-12-31':return False
    return any(min(first,last)<=int(key[10][:4])<=max(first,last) for first,last in claim['ranges'])


def unquoted_predicate(clause,start,owner):
    """Closed earlier quotes do not lend a deictic issuer to a quoted claim."""
    prefix=semantic_text(clause[:start],(owner,))
    for opening,closing in REVIEW_RULES['formal_total_citation']['quotation_pairs']:
        if opening==closing:
            if prefix.count(opening)%2:return False
        elif prefix.count(opening)!=prefix.count(closing):return False
    return True
