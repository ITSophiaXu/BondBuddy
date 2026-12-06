"""Reconcile a dated sum or an ordered list of balance-sheet shares at its own paragraph."""
import re
from decimal import Decimal, ROUND_HALF_UP

from .direct_narrative_series import agrees, contradicted, OTHER_COMPANY, PERCENT, sequence
from .direct_narrative_subjects import issuer_named
from .direct_obligations_narrative import (BALANCE_TOTALS, CLAUSES, CONDITIONAL, MONEY, SCOPE,
                                           TARGET, THIRD_PARTY, dated, numeric)
from .direct_source_facts import UNIT_SCALE, amount, compact, periods, scopes


SUBJECT = r'(?:(?:发行人|本集团|本公司|公司)(?:的)?)?(?:合并(?:口径)?|母公司(?:口径)?)?'
DENOM = r'(?:(?:发行人|公司)的?)?(?:(?:报告期|当期|同期)(?:期末|末)?|期末)?(?:(?:公司|发行人)的?)?(?P<denom>.+?)(?:的)?(?:比例|比重|占比)'
SUM = re.compile(r'^合计占'+DENOM+r'(?:为|是|达)(?P<rates>.+)$')
LIST = re.compile('^'+SUBJECT+r'(?:上述|以上|前述)(?P<count>[一二两三四五六七八九十\d]+)项(?:资产|负债|科目|项目)?'
                  r'(?:分别)?占'+DENOM+r'分别(?:为|是|达)(?P<rates>.+)$')
LIST_INTRO = re.compile('^'+SUBJECT+r'(.+?)(?:主要为|主要包括|主要由)(.+?)(?:组成|构成)?$')
SINGULAR = re.compile('^'+SUBJECT+r'(.+?)(?:的)?(?:账面价值|账面余额|余额|金额)?(?:为|是|达)(.+)$')
AMOUNT_CLAIM = re.compile(r'比例|比重|占比|变动|增幅|降幅|变化|增长|下降|增加|减少')
REASON = 'current_statement_aggregate_shares'
SENTENCES = re.compile(r'([^。；;！？]*)(?:[。；;！？]|$)')


def disclosure_sentences(sources,block):
    """Keep each financial claim and its subject list within actual, unquoted reporting text."""
    from .direct_rolling_disclosures import SCENARIO,reporting_frame,scenario_after,unquoted_text
    raw=block['text']
    _,scenario,opened=reporting_frame(sources,block['index'])
    visible,_=unquoted_text(raw,opened)
    for part in SENTENCES.finditer(raw):
        clear=visible[part.start(1):part.end(1)]
        scenario=scenario_after(clear.replace(sources.issuer,'发行人'),scenario)
        yield part,not (clear!=part[1] or scenario or SCENARIO.search(clear))


def without_nonactual_shares(sources,block,text,names):
    """Forecast and contract ratios do not create a request for current actuals."""
    if '合计占' not in text and not any(w in text for w in ('上述','前述','以上')):
        return text
    masked=[]
    previous=''
    for part,actual in disclosure_sentences(sources,dict(block,text=text)):
        if not actual and parse(part[1],names,sources.issuer,previous):
            masked.append(' '*len(part[1])+part[0][len(part[1]):])
        else:
            masked.append(part[0])
        previous=part[1]
    return ''.join(masked)


def number_of_items(text):
    if text.isdecimal():
        return int(text) if len(text)<4 else None
    digits='零一二三四五六七八九'
    text=text.replace('两','二')
    if text=='十':
        return 10
    if len(text)==1 and text in digits:
        return digits.index(text)
    if re.fullmatch('[一二三四五六七八九]?十[一二三四五六七八九]?',text):
        tens,ones=text.split('十')
        return (digits.index(tens) if tens else 1)*10+(digits.index(ones) if ones else 0)
    return None


def field_clause(clause,names):
    m=SINGULAR.fullmatch(clause)
    if not m or not names.fullmatch(m[1]):
        return None
    number=MONEY.fullmatch(m[2])
    return (m[1],list(number.groups())) if number else None


def parse(sentence,names,issuer,previous=''):
    raw=compact(sentence).replace(issuer,'发行人')
    if previous and LIST_INTRO.fullmatch(compact(previous).replace(issuer,'发行人')) and not LIST_INTRO.search(raw):
        raw=compact(previous).replace(issuer,'发行人')+','+raw
    if CONDITIONAL.search(raw) or THIRD_PARTY.search(raw) or OTHER_COMPANY.search(raw):
        return None
    days=periods(raw)
    if len(days)!=1 or days[0][1]!='point':
        return None
    pieces=[m[0] for m in CLAUSES.finditer(raw)]
    # Keep the date/subject in this sentence. A heading or another sentence's
    # money figures cannot fill an unnamed numerator in the following clause.
    marks=scopes(raw)
    if len(marks)>1 or not (issuer_named(raw,issuer) or '本公司' in raw or '本集团' in raw or marks):
        return None
    cleaned=[]
    for piece in pieces:
        normalized=piece.replace(days[0][2],'').strip()
        normalized=re.sub(r'^(?:截至|截止)(?:至)?','',normalized)
        if normalized:
            cleaned.append(normalized)
    for i,clause in enumerate(cleaned):
        form=LIST.fullmatch(clause) or SUM.fullmatch(clause)
        if not form or not names.fullmatch(form['denom']):
            continue
        if i!=len(cleaned)-1:
            return None
        prior=cleaned[:i]
        if 'count' in form.groupdict():
            if len(prior)!=1:
                return None
            intro=LIST_INTRO.fullmatch(prior[0])
            if not intro or intro[1]!=form['denom']:
                return None
            labels=re.split('[、及和与]',intro[2])
            rates=[r[0] for r in sequence(form['rates'],PERCENT)]
            if len(labels)<2 or len(labels)!=number_of_items(form['count']) or len(labels)!=len(rates):
                return None
            values=[]
            mode='individual'
        else:
            if not prior:
                return None
            fields=[field_clause(p,names) for p in prior]
            rate=PERCENT.fullmatch(form['rates'])
            if not all(fields) or not rate:
                return None
            labels=[field[0] for field in fields]
            values=[field[1] for field in fields]
            rates=[rate[1]]
            mode='sum'
        if (len(labels)!=len(set(labels)) or not all(names.fullmatch(label) for label in labels)
                or form['denom'] in labels):
            return None
        return dict(mode=mode,period=days[0][0],labels=labels,amounts=values,rates=rates,
                    denominator_label=form['denom'],denominator=BALANCE_TOTALS.get(form['denom'],form['denom']),
                    explicit_scope=next(iter(marks),None))
    return None


def operand(cells):
    vals={numeric(f) for f in cells}
    if len(vals)!=1:
        return None
    refs=sorted({ref for f in cells for ref in [f['source'],*f.get('issuer_statement_evidence',[]),
                *[f[k] for k in ('axis_source','column_source') if f.get(k)],*f.get('operands',[])]})
    return vals.pop(),refs


def fractions(mode,numerators,denominator):
    top=[sum(numerators)] if mode=='sum' else numerators
    return [v*100/denominator for v in top]


def reconcile(series,spec,scope):
    if scope and spec['explicit_scope'] and spec['explicit_scope']!=scope:
        return None
    scope=spec['explicit_scope'] or scope
    before=spec['period']
    keys=[*spec['labels'],spec['denominator']]
    found=[]
    for subject in ([scope] if scope else SCOPE):
        after=series.pairs.get((subject,before))
        if not after or after==before:
            continue
        old=[operand(series.cells(key,subject,before,'point','balance')) for key in keys]
        new=[operand(series.formal_current(key,subject,after,'point','balance')) for key in keys]
        if not all(old) or old[-1][0]<=0:
            continue
        amounts=[v for v,refs in old[:-1]]
        if not all(agrees(v/UNIT_SCALE[unit],printed) for v,(printed,unit) in zip(amounts,spec['amounts'])):
            continue
        ratios=fractions(spec['mode'],amounts,old[-1][0])
        if not all(agrees(a,b) for a,b in zip(ratios,spec['rates'])):
            continue
        # A second historical issuer scope remains ambiguous even when only
        # the first one has a current statement.
        if not all(new) or new[-1][0]<=0:
            found.append(None)
            continue
        ratios=fractions(spec['mode'],[v for v,refs in new[:-1]],new[-1][0])
        displayed=[format(value.quantize(Decimal(1).scaleb(amount(sample).as_tuple().exponent),
                         rounding=ROUND_HALF_UP),'f') for value,sample in zip(ratios,spec['rates'])]
        found.append(dict(spec=spec,scope=subject,period=after,values=displayed,
                          historical_sources=[r for v,r in old],current_sources=[r for v,r in new]))
    return found[0] if len(found)==1 else None


def sentence(proof):
    spec=proof['spec']
    labels='、'.join(spec['labels'])
    prefix=f'{dated(proof["period"],"point")}，{SCOPE[proof["scope"]]}{labels}'
    if spec['mode']=='sum':
        prefix+='合计' if len(spec['labels'])>1 else ''
    return (prefix+'占'+spec['denominator_label']+'的比例'+('分别' if spec['mode']=='individual' else '')+
            '为'+'、'.join(v+'%' for v in proof['values'])+'。')


def bind(builder,block,scope,names,unbound,context,entity_section):
    if entity_section and entity_section['name']!=builder.facts.issuer:
        return
    if any(contradicted(h,builder.facts.issuer) or
           (THIRD_PARTY.search(h) and len(h)<75 and not re.search('[。；;]',h)) for h in context):
        return
    original=block['text']
    if '合计占' not in original and not any(w in original for w in ('上述','前述','以上')):
        return
    claims=[]
    pending=set()
    existing={label for label,_ in unbound}
    previous=''
    for ordinal,(part,actual) in enumerate(disclosure_sentences(builder.facts.component_shares,block)):
        text=compact(part[1])
        if not text or not actual:
            previous=''
            continue
        spec=parse(text,names,builder.facts.issuer,previous)
        previous=part[1]
        proof=reconcile(builder.facts.statement_series,spec,scope) if spec else None
        if proof:
            claims.append(dict(sentence=ordinal,**proof))
        else:
            # Only suppress a question if every ratio/change assertion for the
            # same denominator is proved; nearby unrelated named amounts survive.
            if AMOUNT_CLAIM.search(text) and re.search(r'\d(?:\.\d+)?%|\d(?:万元|亿元|元)',text):
                for label in existing:
                    metric=re.escape(label)
                    if re.search(r'占(?:发行人|公司|期末|当期|同期|报告期|的)*'+metric, text) or re.search(
                            metric+r'(?:总额|余额|金额|合计)?(?:同比|环比|较|增长|下降|增加|减少)',text):
                        pending.add(label)
    if not claims:
        return
    for c in claims:
        label=c['spec']['denominator_label']
        if label not in pending:
            unbound.difference_update((label,reason) for reason in ('ratio_or_change_not_bound','stated_quantity_not_bound'))
    anchor=f'{builder.data["baseline_path"]}#docx/p/{block["index"]}'
    refs={anchor,TARGET}
    if builder.document_scope:
        refs.add(builder.document_scope['source'])
    if entity_section:
        refs.add(f'{builder.data["baseline_path"]}#docx/p/{entity_section["index"]}')
    for c in claims:
        refs.update(ref for side in ('historical_sources','current_sources') for operand_refs in c[side] for ref in operand_refs)
    text=''.join(sentence(c) for c in claims)
    location=f'docx/p/{block["index"]}'
    builder.add('ready','narrative',location,original,REASON,refs=sorted(refs),new=text,op='insert_after',
                extra=dict(issuer=builder.facts.issuer,aggregate_claims=claims,suggested_insert=text,fact_bindings=[],documentary_gaps=[]))
    # verification reclassifies all locked inputs, providing a fresh proof at
    # the physical paragraph instead of trusting packet/plan metadata.
    if not hasattr(builder.facts,'aggregate_witnesses'):
        builder.facts.aggregate_witnesses={}
    builder.facts.aggregate_witnesses[location]=(original,claims,text,sorted(refs))


def verifies(group,op,text,index):
    loc=group.get('location')
    fresh=getattr(index,'aggregate_witnesses',{}).get(loc)
    if not fresh:
        return False
    old,claims,expected,refs=fresh
    return (group.get('issuer')==index.issuer and group.get('old')==op.get('old')==old
            and group.get('aggregate_claims')==claims and loc==op.get('location') and op.get('kind')=='insert_after'
            and text==op.get('new')==group.get('suggested_insert')==expected
            and set(group.get('evidence',[]))==set(op.get('evidence',[]))==set(refs))


def consume_in_place(builder,item,moved):
    """Keep only sibling claims which still need their own supplemental paragraph."""
    ident,loc=item['id'],item['location']
    left=[claim for claim in item['aggregate_claims'] if claim not in moved]
    summary=''.join(sentence(claim) for claim in left)
    if left:
        item.update(aggregate_claims=left,expected=summary,suggested_insert=summary)
        operation=next(op for op in builder.operations if op['obligation_id']==ident)
        operation['new']=summary
        builder.facts.aggregate_witnesses[loc]=(item['old'],left,summary,item['evidence'])
    else:
        builder.obligations[:]=[o for o in builder.obligations if o['id']!=ident]
        builder.operations[:]=[o for o in builder.operations if o['obligation_id']!=ident]
        del builder.facts.aggregate_witnesses[loc]
    for group in [*builder.obligations,*builder.groups]:
        if group['location']==loc and group.get('prepared_disclosures_at_anchor'):
            group['prepared_disclosures_at_anchor']=[dict(o,text=summary) if o['obligation_id']==ident else o
                for o in group['prepared_disclosures_at_anchor'] if o['obligation_id']!=ident or left]
