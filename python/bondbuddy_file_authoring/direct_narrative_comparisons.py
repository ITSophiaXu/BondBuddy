"""Verify year-end balance movements against both dated issuer statement cells."""
import re
from datetime import date
from decimal import Decimal, ROUND_HALF_UP
from typing import NamedTuple

from .direct_source_facts import DATE, UNIT_SCALE, amount, periods


YEAR_END = re.compile(r'(?:相较|相比|较|比)(?:上(?:一)?年(?:度)?末|上年年底|去年(?:末|年底)|年初|(?P<year>(?:19|20)\d{2})年(?:末|底))')
BARE_YEAR = re.compile(r'((?:19|20)\d{2})年(?![度末底\d])')
NUMBER = r'(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?'
DELTA = re.compile(r'(?P<direction>增加|增长|上升|减少|下降|降低)(?:了|为|额为)?(?P<value>'+NUMBER+r')(?P<unit>亿元|万元|千元|元)')
CHANGE_VERBS = {'增加','增长','上升','提高','上涨','减少','下降','降低','下滑','下跌','回落'}
RATE = re.compile(r'(?P<direction>增幅|增幅比例|增长率|增长幅度|增长比例|上升幅度|降幅|下降率|下降幅度|减少幅度|减少比例|下降比例|'
                  +'|'.join(sorted(CHANGE_VERBS))+r')(?P<link>为约|约为|了约|约|为|达|了)?(?P<value>'+NUMBER+r')%')
DECREASE = {'减少','下降','降低','下滑','下跌','回落','降幅','下降率','下降幅度','减少幅度','减少比例','下降比例'}


class Comparison(NamedTuple):
    label: str
    slots: list
    complete: bool
    uses_next: bool
    dates: list
    local_dates: list
    historical: dict | None = None
    pending: tuple = ()


def year_end(before):
    return f'{date.fromisoformat(before).year-1}-12-31'


def claim_cells(series, label, scope, day):
    return series.cells(label,scope,day,'point','balance')


def value(fact):
    return Decimal(fact['value'])*UNIT_SCALE[fact['unit']]


def agrees(delta, base, claim):
    printed=amount(claim['printed'])
    if claim['unit']=='%':
        if base<=0:
            return False
        changed=delta*100/base
    else:
        changed=delta/UNIT_SCALE[claim['unit']]
    signed=-printed if claim['decrease'] else printed
    return changed.quantize(Decimal(1).scaleb(printed.as_tuple().exponent),rounding=ROUND_HALF_UP)==signed


def historical_references(series, label, scope, before, claim):
    closing=claim_cells(series,label,scope,before)
    opening=claim_cells(series,label,scope,year_end(before))
    if not closing or not opening or not all(agrees(value(c)-value(o),value(o),claim) for c in closing for o in opening):
        return []
    return sorted({ref for f in [*closing,*opening] for ref in [f['source'],*f['issuer_statement_evidence']]})


def rate_change(text):
    match=RATE.fullmatch(text)
    if match and match['direction'] in CHANGE_VERBS and match['link'] in ('为','为约','约为','达'):
        # A level reached (下降为20%) is not a relative change (下降了20%).
        return None
    return match


def dated_pending(statements,label,scopes,day,base,claims):
    evidence=sorted({ref for sc in scopes for when in (day,base) for f in claim_cells(statements,label,sc,when)
                     for ref in [f['source'],*f['issuer_statement_evidence']]})
    return tuple(dict(label=label,scope=scopes[0] if len(scopes)==1 else None,period=day,base_period=base,
                      evidence=evidence,**claim) for claim in claims)


def historical_slots(builder, phrase, following, names, preceding, inherited_dates, sentence_dates, scope, due,prior_clause=''):
    """Consume only a complete financial comparison with an identified historical operand."""
    relative=YEAR_END.search(phrase)
    if not relative:
        return None
    prefix=phrase[:relative.start()].replace(builder.facts.issuer,'发行人')
    suffix=phrase[relative.end():]
    delta=DELTA.fullmatch(suffix)
    rate=rate_change(following if delta else suffix)
    if not delta and not rate:
        return None
    prefix_dates=periods(prefix)
    year=None if prefix_dates else BARE_YEAR.match(prefix) or BARE_YEAR.fullmatch(prior_clause)
    subject=DATE.sub('',prefix)
    if year and year.string==prefix:
        subject=prefix[year.end():]
    matches=list(names.finditer(subject))
    if len(matches)==1:
        match=matches[0]
        if (not re.fullmatch(r'(?:截至|截止至|至|于|发行人|公司|本公司|本集团|的|合并(?:口径)?|母公司(?:口径)?)*',subject[:match.start()]) or
                not re.fullmatch(r'(?:余额|期末余额|账面余额|金额|总额)?',subject[match.end():])):
            return None
        label=match[0]
    elif not subject and preceding and preceding['topic']=='balance' and preceding['period_kind']=='point':
        label,scope=preceding['label'],preceding['scope']
    else:
        return None
    named_dates=[(day,kind) for day,kind,_ in prefix_dates]
    if year:
        # A calendar year by itself can describe a flow. Only an explicitly
        # named preceding year-end plus two fixed reporting points may date a
        # year-end balance here; the statement figures are still checked below.
        close=year[1]+'-12-31'
        if (relative['year']==str(int(year[1])-1) and any(
                builder.pairs.get((sc,close))==close and builder.pairs.get((sc,year_end(close)))==year_end(close)
                for sc in ([scope] if scope else ['consolidated','parent']))):
            named_dates=[(close,'point')]
        else:
            return Comparison(label,[],False,bool(delta and rate),[],[])
    dates=named_dates or inherited_dates
    before=[day for day,kind in dates if day in due and kind=='point']
    statements=builder.facts.statement_series
    scopes=[scope] if scope else ['consolidated','parent']
    if (before and not delta and relative[0]=='较年初' and rate['direction'] in ('增幅','增长率') and
            not any(claim_cells(statements,label,s,year_end(day)) for day in before for s in scopes)):
        # The existing explicit year-opening-rate disclosure reports an absent
        # comparator as a dated source gap.
        return None
    claims=[]
    for operand in (delta,rate):
        if operand:
            claims.append(dict(printed=operand['value'],unit=operand['unit'] if operand is delta else '%',
                               decrease=operand['direction'] in DECREASE))
    local=named_dates or sentence_dates
    if len(local)==1 and local[0][1]=='point':
        day=local[0][0]
        base=relative['year']+'-12-31' if relative['year'] else year_end(day)
        fixed=[sc for sc in scopes if builder.pairs.get((sc,day))==day and builder.pairs.get((sc,base))==base]
        if fixed and not before:
            verified={}
            if base==year_end(day):
                for sc in fixed:
                    references=[historical_references(statements,label,sc,day,claim) for claim in claims]
                    if any(references):
                        verified[sc]=references
            possible=[sc for sc,refs in verified.items() if all(refs)] or list(verified)
            preserved=None
            remaining=claims
            if len(possible)==1:
                sc=possible[0]
                found=verified[sc]
                preserved=dict(reason='unchanged_reporting_period_comparison',label=label,scope=sc,period=day,
                    base_period=base,claims=[c for c,r in zip(claims,found) if r],
                    sources=sorted({ref for group in found for ref in group}))
                remaining=[c for c,r in zip(claims,found) if not r]
            pending=dated_pending(statements,label,possible or fixed,day,base,remaining) if remaining else ()
            return Comparison(label,[],not pending,bool(delta and rate),dates,local,preserved,pending)
    candidates=[]
    for day in sorted(set(before)):
        if relative['year'] and relative['year']+'-12-31'!=year_end(day):
            continue
        for sc in scopes:
            end=builder.pairs.get((sc,day))
            if not end or end==day:
                continue
            bound=[]
            for claim in claims:
                refs=historical_references(statements,label,sc,day,claim)
                if refs:
                    bound.append(dict(label=label,scope=sc,period=end,period_kind='point',topic='balance',
                        display_unit=claim['unit'],precision_example=claim['printed'],anchor_sources=refs,
                        comparison=dict(before=day,claim=claim)))
            if bound:
                candidates.append(bound)
    # Both printed measures describe one pair of statement cells. A matching
    # consolidated amount and a matching parent rate cannot describe one change.
    full=[candidate for candidate in candidates if len(candidate)==len(claims)]
    preferred=full or candidates
    slots=preferred[0] if len(preferred)==1 else []
    remaining=[c for c in claims if not any(s['comparison']['claim']==c for s in slots)]
    pending=()
    if remaining and len(set(before))==1:
        day=before[0]
        base=relative['year']+'-12-31' if relative['year'] else year_end(day)
        pending=dated_pending(statements,label,[slots[0]['scope']] if slots else scopes,day,base,remaining)
    return Comparison(label,slots,not remaining,bool(delta and rate),dates,local,pending=pending)


def verifies_history(index, slot):
    spec=slot['comparison']
    label,scope,end=slot['label'],slot['scope'],slot['period']
    series=index.statement_series
    before,claim=spec['before'],spec['claim']
    prior_refs=historical_references(series,label,scope,before,claim)
    return (series.pairs.get((scope,before))==end and bool(prior_refs) and set(prior_refs)<=set(slot['anchor_sources'])
            and slot['display_unit']==claim['unit'] and slot['precision_example']==claim['printed'])


def lookup(index, slot):
    from .direct_obligations_narrative import TARGET, evidence_positions
    label,scope,end=slot['label'],slot['scope'],slot['period']
    series=index.statement_series
    base=year_end(end)
    closing=series.formal_current(label,scope,end,'point','balance')
    opening=series.formal_current(label,scope,base,'point','balance') or claim_cells(series,label,scope,base)
    sources=[sorted({f['source'] for f in group}) for group in (closing,opening)]
    statement_refs=sorted({ref for f in [*closing,*opening] for ref in f['issuer_statement_evidence']})
    a,b={value(f) for f in closing},{value(f) for f in opening}
    rate=slot['display_unit']=='%'
    missing=[period for period,values in ((end,a),(base,b)) if len(values)!=1]
    invalid_base=rate and len(b)==1 and next(iter(b))<=0
    if missing or invalid_base:
        reason=('comparison_base_zero' if b=={0} else 'comparison_base_nonpositive') if invalid_base else 'comparison_period_input_unverified'
        evidence={*sources[0],*sources[1],*statement_refs,*slot['anchor_sources'],TARGET}
        for when in missing:
            evidence.update(evidence_positions(index,scope,when,'point','balance'))
        return None,dict(**slot,reason=reason,missing_periods=missing,base_period=base,evidence=sorted(evidence))
    initial=next(iter(b))
    delta=next(iter(a))-initial
    change=delta*100/initial if rate else delta/UNIT_SCALE[slot['display_unit']]
    rounded=change.quantize(Decimal(1).scaleb(amount(slot['precision_example']).as_tuple().exponent),rounding=ROUND_HALF_UP)
    return dict(**slot,base_period=base,unit=slot['display_unit'],value=format(rounded,'f'),
                sources=sorted(set(sources[0]+sources[1])),operand_sources=sources,statement_refs=statement_refs),None


def sentence(entry):
    from .direct_obligations_narrative import dated, SCOPE
    lead=f'{dated(entry["period"],"point")}，{SCOPE[entry["scope"]]}{entry["label"]}较上年末'
    rate=entry['display_unit']=='%'
    if 'value' not in entry:
        if entry['reason']=='comparison_base_zero':
            return lead+'变动率无法计算（比较期余额为零，分母为零）。'
        if entry['reason']=='comparison_base_nonpositive':
            return lead+'变动率待核实（比较期余额为负，需核对变动率的计算口径）。'
        return lead+('变动率' if rate else '变动额')+'待核实（需核对'+'、'.join(entry['missing_periods'])+'的同口径余额）。'
    number=amount(entry['value'])
    if not number:
        return lead+('变动率' if rate else '变动额')+'按披露精度为'+format(abs(number),'f')+entry['unit']+'。'
    direction=('降幅为' if number<0 else '增幅为') if rate else ('减少' if number<0 else '增加')
    return lead+direction+format(abs(number),'f')+entry['unit']+'。'
