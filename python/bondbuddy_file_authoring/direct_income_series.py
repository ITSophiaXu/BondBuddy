"""Bind historical profit-statement series, disclosed ratios and fixed annual comparisons."""
import re
from decimal import Decimal, ROUND_HALF_UP

from .direct_narrative_series import OTHER_COMPANY, agrees, parse as paired_share, sequence
from .direct_narrative_subjects import cites_actual_statement, following_basis_matches, issuer_named
from .direct_obligations_narrative import CLAUSES, CONDITIONAL, MONEY, SCOPE, TARGET, THIRD_PARTY, dated, numeric
from .direct_source_facts import UNIT_SCALE, amount, compact, periods, scopes


FORMULAS={'营业毛利率','平均总资产收益率','加权平均净资产收益率'}
ATTRIBUTED=re.compile(r'归属(?:于)?母公司(?:所有者|股东)(?:的)?净利润')
DIRECT_RATIO=re.compile(r'(.+?)占(.+?)(?:的)?(?:比例|比重)')
OLD_TREND=re.compile(r'((?:19|20)\d{2})年(?:度)?(?:公司|发行人|本公司)?(.+?)较((?:19|20)\d{2})年(?:度)?(?:有所|略有|明显)?(增加|增长|上升|减少|下降|降低)')
FALLING={'减少','下降','降低'}
PERCENT=re.compile(r'([-−]?(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?)%')


def canonical(name):
    return '归属于母公司所有者的净利润' if ATTRIBUTED.fullmatch(name) else name


def income_keys(series):
    return {f['key'] for f in series.index.by_topic.get('income',()) if f.get('issuer_statement_evidence')}


def income_values(series,keys,label,scope,day,current):
    formal=series.formal_current if current else series.cells
    cells=[f for key in keys if canonical(key)==label for f in formal(key,scope,day,'flow','income')]
    values={numeric(f) for f in cells}
    refs={r for f in cells for r in [f['source'],*f.get('issuer_statement_evidence',()),*f.get('operands',())]}
    return values,refs


def measure(sources,keys,metric,scope,day,current):
    if metric in FORMULAS:
        from .direct_income_formulas import evaluate
        result=evaluate(sources,metric,scope,day,current=current)
        return ({result[0]},set(result[1])) if result else (set(),set())
    ratio=DIRECT_RATIO.fullmatch(metric)
    if ratio:
        a,ar=income_values(sources.series,keys,canonical(ratio[1]),scope,day,current)
        b,br=income_values(sources.series,keys,canonical(ratio[2]),scope,day,current)
        if not b or min(b)<=0:
            return set(),set()
        return {n*100/d for n in a for d in b},ar|br
    return income_values(sources.series,keys,canonical(metric),scope,day,current)


def parse(segment,issuer,keys):
    s=compact(segment).replace(issuer,'发行人')
    prefix=re.match(r'(?:发行人|本公司|公司|本集团)?(?:合并(?:口径)?|母公司(?:口径)?)?(?:分别实现)?',s)
    head=s[prefix.end():]
    first=re.search(r'[-−]?\d',head)
    if not first:
        return None
    metric=re.sub(r'(?:分别)?(?:为|是)$','',head[:first.start()])
    normalized=canonical(metric)
    ratio=DIRECT_RATIO.fullmatch(metric)
    percentage=metric in FORMULAS or ratio and {canonical(ratio[1]),canonical(ratio[2])}<={canonical(k) for k in keys}
    if not percentage and normalized not in {canonical(k) for k in keys}:
        return None
    printed=sequence(head[first.start():],PERCENT if percentage else MONEY)
    if not printed:
        return None
    return normalized,[(p[0], '%' if percentage else p[1]) for p in printed]


def prove_series(sources,keys,metric,reported,scope,explicit):
    winners=[]
    for subject in [scope] if scope else SCOPE:
        days=sorted(start for s,start in sources.series.pairs if s==subject)
        for i in range(len(days)-len(reported)+1):
            window=days[i:i+len(reported)]
            changed=[d for d in window if sources.series.pairs[subject,d]!=d]
            if len(changed)!=1:
                continue
            old=changed[0]
            for ordered in (window,list(reversed(window))):
                if explicit and [(day,'flow') for day in ordered]!=explicit:
                    continue
                refs=set()
                matched=True
                for day,(printed,unit) in zip(ordered,reported):
                    vals,witness=measure(sources,keys,metric,subject,day,False)
                    if not vals and metric in FORMULAS and day!=old:
                        # The oldest annual base may precede the historical manuscript.
                        # A missing fixed period cannot attest to the rolling-period value.
                        continue
                    scale=UNIT_SCALE.get(unit,Decimal(1))
                    if not vals or not all(agrees(v/scale,printed) for v in vals):
                        matched=False
                        break
                    refs.update(witness)
                if matched:
                    winners.append((subject,old,reported[ordered.index(old)],refs))
    if len(winners)!=1:
        return None
    subject,old,(sample,unit),refs=winners[0]
    day=sources.series.pairs[subject,old]
    vals,current_refs=measure(sources,keys,metric,subject,day,True)
    if len(vals)!=1:
        return None
    precision=Decimal(1).scaleb(amount(sample).as_tuple().exponent)
    value=(next(iter(vals))/UNIT_SCALE.get(unit,Decimal(1))).quantize(precision,rounding=ROUND_HALF_UP)
    return (dict(label=metric,scope=subject,period=day,unit=unit,value=format(value,'f')),refs|current_refs)


def fixed_comparison(sources,keys,match,scope):
    end=f'{match[1]}-12-31'
    base=f'{match[3]}-12-31'
    if base>=end:
        return None
    label=canonical(match[2])
    pair=sources.series.pairs
    if pair.get((scope,end))!=end or pair.get((scope,base))!=base:
        return None
    later,lr=income_values(sources.series,keys,label,scope,end,False)
    prior,pr=income_values(sources.series,keys,label,scope,base,False)
    if not later or not prior:
        return None
    differences={n-d for n in later for d in prior}
    verified=max(differences)<0 if match[4] in FALLING else min(differences)>0
    return dict(label=label,period=end,base_period=base,verified=verified),lr|pr


def prove(sources,block,remaining,default_scope,names):
    keys=income_keys(sources.series)
    if not keys or not re.search(r'分别|归属',remaining):
        return None
    old=compact(remaining)
    section=block.get('entity_section')
    issuer=sources.issuer
    claims=[]
    claim_phrases=[]
    checks=[]
    spans=[]
    refs=set()
    foreign=bool(section and section['name']!=issuer)
    conditional=False
    explicit=[]
    local_scope=default_scope
    for sentence in re.finditer(r'[^；;。！？!?]+',old):
        segment=sentence[0]
        if conditional and cites_actual_statement(segment,issuer):
            conditional=False
        if sentence.start() and old[sentence.start()-1] in '。！？!?':
            conditional=False
            explicit=[]
            if section:
                foreign=section['name']!=issuer
            local_scope=default_scope
        pieces=list(CLAUSES.finditer(segment))
        for i,piece in enumerate(pieces):
            phrase=piece[0].replace(issuer,'发行人')
            if OTHER_COMPANY.search(phrase) or THIRD_PARTY.search(phrase):
                foreign=True
            elif issuer_named(phrase,issuer):
                foreign=False
            conditional=conditional or bool(CONDITIONAL.search(phrase))
            marks=scopes(phrase)
            if len(marks)==1:
                local_scope=next(iter(marks))
            stated=[(day,kind) for day,kind,_ in periods(piece[0])]
            if stated and not OLD_TREND.fullmatch(phrase):
                explicit=stated
            if foreign or conditional or len(marks)>1:
                continue
            if names and i+1<len(pieces) and paired_share(piece[0],pieces[i+1][0],names,issuer):
                # The existing amount/share reconciliation checks both operands.
                continue
            spec=parse(piece[0],issuer,keys)
            result=prove_series(sources,keys,*spec,local_scope,explicit) if spec else None
            if result:
                claim,evidence=result
                original=compact(block['text'])
                if original==old:
                    tail=original[sentence.start()+piece.end():]
                elif original.count(piece[0])==1:
                    tail=original.split(piece[0],1)[1]
                else:
                    continue
                if not following_basis_matches(sources,block,tail,claim['scope'],[claim['label']]):
                    continue
                local_scope=claim['scope']
                claims.append(claim)
                claim_phrases.append(piece[0])
                refs.update(evidence)
            else:
                marker=OLD_TREND.fullmatch(piece[0].replace(issuer,'发行人'))
                if not marker or not local_scope or not any(c['label']==canonical(marker[2]) and c['scope']==local_scope for c in claims):
                    continue
                history=fixed_comparison(sources,keys,marker,local_scope)
                if not history:
                    continue
                check,evidence=history
                check['evidence']=sorted(evidence)
                checks.append(check)
                refs.update(evidence)
            spans.append((sentence.start()+piece.start(),sentence.start()+piece.end()))
    if not claims:
        return None
    for a,b in reversed(spans):
        old=old[:a]+old[b:]
    return dict(claims=claims,checks=checks,text=disclosure(claims,checks),remaining=old,evidence=sorted(refs),
                claim_phrases=claim_phrases)


def disclosure(claims,checks):
    sentences=[f'{dated(c["period"],"flow")}，{SCOPE[c["scope"]]}{c["label"]}为{c["value"]}{c["unit"]}。' for c in claims]
    for c in checks:
        if not c['verified']:
            sentences.append(f'原文所列{c["period"][:4]}年度{c["label"]}较{c["base_period"][:4]}年度的变动方向与两期报表不符，待人工确认。')
    return ''.join(sentences)


def bind(builder,block,remaining,scope,names):
    sources=builder.facts.component_shares
    proof=prove(sources,block,remaining,scope,names)
    if not proof:
        return remaining
    loc=f'docx/p/{block["index"]}'
    anchor=sources.para(block['index'])
    refs=sorted({*proof['evidence'],TARGET,anchor})
    gaps=[dict(reason='historical_trend_conflict',label=c['label']+'历史年度变动方向',
               period=c['period'],base_period=c['base_period'],evidence=sorted({anchor,*c['evidence']}))
          for c in proof['checks'] if not c['verified']]
    builder.add('ready','narrative',loc,block['text'],'current_income_series',refs=refs,new=proof['text'],op='insert_after',
                extra=dict(issuer=sources.issuer,flow_series=proof['claims'],fixed_year_comparisons=proof['checks'],
                           suggested_insert=proof['text'],fact_bindings=[],documentary_gaps=gaps))
    for gap in gaps:
        builder.limits.append(dict(location=loc,obligation_id=builder.obligations[-1]['id'],**gap))
    if not hasattr(builder.facts,'income_series_witnesses'):
        builder.facts.income_series_witnesses={}
    builder.facts.income_series_witnesses[loc]=(block['text'],proof['text'],proof['claims'],proof['checks'],gaps,refs)
    builder.facts.__dict__.setdefault('income_series_phrases',{})[loc]=proof['claim_phrases']
    return proof['remaining']


def verifies(index,group,op,text):
    witness=getattr(index,'income_series_witnesses',{}).get(group['location'])
    if not witness:
        return False
    old,expected,claims,checks,gaps,refs=witness
    return (group.get('issuer')==index.issuer and group.get('old')==op.get('old')==old and
            group.get('location')==op.get('location') and op.get('kind')=='insert_after' and
            group.get('flow_series')==claims and group.get('fixed_year_comparisons')==checks and group.get('documentary_gaps')==gaps and
            op.get('new')==text==expected and set(refs)==set(op.get('evidence',()))==set(group.get('evidence',())))
