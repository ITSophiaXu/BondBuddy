"""Reconcile adjacent amount and share series against dated, issuer-scoped statement cells."""
import re
from decimal import Decimal, ROUND_HALF_UP
from functools import cached_property

from .direct_source_facts import DATE, UNIT_SCALE, PRIMARY, amount, compact, continues_table, metadata, scopes

PERCENT=re.compile(r'([-−]?\d+(?:\.\d+)?)%')
JOIN=re.compile('[、,及和与]+')
AMOUNT_PREFIX=re.compile(r'(?:发行人|公司|本公司|本集团)?(?:的)?(?:合并(?:口径)?|母公司(?:口径)?)?')
AMOUNT_SUFFIX=re.compile(r'(?:账面余额|账面价值|余额|金额|总额)?分别(?:为|是)')
SHARE=re.compile(r'^(?:分别)?占(?:当期末|各期末|期末|同期|当期)?(?:发行人|公司)?(.+?)(?:的)?(?:比例|比重|占比)(?:分别)?(?:为|是)(.+)$')
THIRD_PARTY=re.compile(r'子公司|担保人|担保方|被担保人|关联方')
NON_STATUTORY=re.compile(r'备考|模拟|假设|交易标的|重组标的|收购标的|拟合并|其他主体')
OTHER_COMPANY=re.compile(r'(?:有限责任公司|股份有限公司|有限公司|股份公司|集团公司|合伙企业)')
FORMAL_PREFIX=re.compile(r'(?:(?:表)?\d+(?:[-.－]\d+)*[.、:]?|[(][一二三四五六七八九十]+[)]|[一二三四五六七八九十]+[、.])*')
FORMAL_SUBJECT=re.compile(r'(?:发行人|本公司|本集团)?(?:最近[一二两三四五]+年(?:及|又|和)一期末?|报告期(?:内|各期末)?|近[一二两三四五]+年及一期末?)?'
                          r'(?:合并(?:口径)?|母公司(?:口径)?)?')


def sequence(tokens,pattern):
    matches=list(pattern.finditer(tokens))
    if (len(matches)<2 or matches[0].start()!=0 or matches[-1].end()!=len(tokens) or
            not all(JOIN.fullmatch(tokens[a.end():b.start()]) for a,b in zip(matches,matches[1:]))):
        return []
    return [m.groups() for m in matches]


def parse(amount_clause,share_clause,names,issuer):
    from .direct_obligations_narrative import MONEY,BALANCE_TOTALS
    share=SHARE.fullmatch(share_clause)
    report=AMOUNT_SUFFIX.search(amount_clause)
    if not (share and report and names.fullmatch(share[1])):
        return None
    prefix=amount_clause[:report.start()].replace(issuer,'发行人')
    label=AMOUNT_PREFIX.sub('',prefix,count=1)
    if not names.fullmatch(label):
        return None
    values=sequence(amount_clause[report.end():],MONEY)
    rates=sequence(share[2],PERCENT)
    if not values:
        return None
    return dict(label=label,denominator_label=share[1],denominator=BALANCE_TOTALS.get(share[1],share[1]),
                amounts=[list(m) for m in values],shares=[r[0] for r in rates])


def has_dated_rolling_amount(series,clause,following,names,label,scope):
    """Recheck the periods of an entire printed amount series before asking for a date."""
    from .direct_rolling_disclosures import ALIASES
    ratio=SHARE.fullmatch(following)
    if not ratio or ratio[1] not in ALIASES:
        return False
    start,end=ratio.span(1)
    normalized=following[:start]+ALIASES[ratio[1]]+following[end:]
    spec=parse(clause,normalized,names,series.index.issuer)
    if not spec or spec['label']!=label:
        return False
    proof=series.reconcile(spec,scope,'amount')
    if not proof or proof['topic']!='balance':
        return False
    current=series.formal_current(label,proof['scope'],proof['period'],'point','balance')
    return bool(current) and len({Decimal(f['value'])*UNIT_SCALE[f['unit']] for f in current})==1


def agrees(value,printed):
    expected=amount(printed)
    return expected is not None and value.quantize(Decimal(1).scaleb(expected.as_tuple().exponent),
                                                   rounding=ROUND_HALF_UP)==expected


def issuer_caption(history,issuer):
    """Accept an issuer's standalone primary statement heading, not a subsidiary or pro forma."""
    for raw in reversed(history):
        title=compact(raw).replace(issuer,'发行人')
        statement=next((heading for heading in PRIMARY if title.endswith(heading)),None)
        if not statement:
            continue
        prefix=FORMAL_PREFIX.sub('',title[:-len(statement)],count=1)
        prefix=DATE.sub('',prefix).strip('、及和-至')
        return bool(FORMAL_SUBJECT.fullmatch(prefix))
    return False


def contradicted(text,issuer):
    remaining=compact(text).replace(issuer,'发行人')
    if len(remaining)>120 or re.search('[。；！？]',remaining) or remaining.startswith(('审计单位','审计机构','会计师事务所')):
        return False
    title=bool(re.search('报表|资产负债表|利润表|损益表|现金流量表|权益变动表',remaining))
    subject=bool(re.search('编制单位|编报单位|报表主体|公司名称',remaining) or OTHER_COMPANY.search(remaining) and
                 (title or OTHER_COMPANY.search(remaining).end()==len(remaining)))
    return bool((title or len(remaining)<=12 or subject) and
                (NON_STATUTORY.search(remaining) or THIRD_PARTY.search(remaining) or subject and OTHER_COMPANY.search(remaining)))


def sheet_authority(title,intro,issuer,topic):
    """Keep the workbook tab and the printed pre-header together, with actual cell references."""
    texts=[(compact(v),ref) for v,ref in intro if compact(v)]
    headings=[(v,ref) for v,ref in texts if any(key in v for key in PRIMARY)]
    bad=[ref for v,ref in texts if contradicted(v,issuer)]
    if contradicted(title,issuer):
        bad.extend(ref for _,ref in texts[:1])
    scopes_seen=set().union(*(scopes(v) for v in [title,*[v for v,_ in headings]]))
    if len(scopes_seen)>1:
        bad.extend(ref for _,ref in headings)
    if len(scopes_seen)==1:
        from .direct_note_schedule_rollforward import header_basis_safe
        scope=next(iter(scopes_seen))
        bad.extend(ref for text,ref in texts if not text.startswith(('审计单位','审计机构','会计师事务所'))
                   and not header_basis_safe([[text]],issuer,scope))
    if bad:
        return sorted(set(bad)),[]
    issuer_refs=[ref for v,ref in texts if issuer in v]
    printing=all(issuer_caption([v],issuer) for v,_ in headings)
    labeled=issuer_caption([title],issuer) or bool(headings)
    if (not issuer_refs or not printing or not labeled or
            any(name!=topic for v,_ in headings for k,name in PRIMARY.items() if k in v)):
        return [],[]
    return [],sorted(set(issuer_refs+[ref for _,ref in headings]))


class StatementSeries:
    def __init__(self,data,index,pairs,blocks):
        self.data,self.index,self.pairs,self.blocks=data,index,pairs,blocks

    @cached_property
    def original(self):
        from .direct_obligations import Builder
        builder=Builder(self.data,self.index,[],self.pairs,{})
        history=[]
        positions=[]
        previous=None
        previous_context=[]
        previous_topic=None
        for block in self.blocks:
            if 'rows' not in block:
                if block.get('text','').strip():
                    history.append(block['text'])
                    positions.append(block['index'])
                continue
            if previous is not None and continues_table(previous,block,history,previous_topic):
                history=previous_context
                positions=previous_positions
            meta=metadata(history,self.index.issuer)
            local=[]
            for h,p in reversed(list(zip(history,positions))):
                if len(h)>100 or re.search('[。；！？]',h):
                    break
                local.append((h,p))
            foreign=any(contradicted(h,self.index.issuer) for h,p in local)
            if meta['issuer'] in (None,self.index.issuer) and not foreign and issuer_caption([h for h,p in reversed(local)],self.index.issuer):
                sizes={label:len(items) for label,items in builder.statement_history.items()}
                builder.index_historical(block,history)
                refs=[f'{self.data["baseline_path"]}#docx/p/{p}' for h,p in local if any(s in h for s in PRIMARY) or self.index.issuer in h]
                for label,items in builder.statement_history.items():
                    for f in items[sizes.get(label,0):]:
                        f['issuer_statement_evidence']=refs
            previous,previous_context,previous_positions,previous_topic=block,history,positions,meta['topic']
            history,positions=[],[]
        return builder.statement_history

    def formal_current(self,label,scope,day,kind,topic):
        # A primary topic alone does not distinguish an explicitly captioned
        # issuer statement from a pro forma schedule in the same workbook.
        if topic=='balance':
            from .direct_obligations_narrative import BALANCE_TOTALS
            label=BALANCE_TOTALS.get(label,label)
        eligible=[]
        for f in self.index.by_key.get(label,()):
            if f['topic']!=topic or f.get('axis') or not self.index.bound(f,scope,day,kind):
                continue
            if f.get('issuer_statement_evidence'):
                eligible.append(f)
        return eligible

    def cells(self,label,scope,day,kind,topic):
        if topic=='balance':
            from .direct_obligations_narrative import BALANCE_TOTALS
            label=BALANCE_TOTALS.get(label,label)
        return [f for f in [*self.original.get(label,()),*self.formal_current(label,scope,day,kind,topic)] if
                f['topic']==topic and not f.get('axis') and self.index.bound(f,scope,day,kind)]

    def reconcile(self,spec,scope_constraint,measure='share'):
        size=len(spec['amounts'])
        if measure=='share' and size!=len(spec['shares']):
            return None
        candidates=[]
        for scope in [scope_constraint] if scope_constraint else ['consolidated','parent']:
            dates=sorted(before for s,before in self.pairs if s==scope)
            for i in range(len(dates)-size+1):
                window=dates[i:i+size]
                changed=[p for p in window if self.pairs[scope,p]!=p]
                if len(changed)!=1:
                    continue
                for ordered in (window,list(reversed(window))):
                    for topic in set(PRIMARY.values()):
                        kind='point' if topic=='balance' else 'flow'
                        witness=[]
                        for seq,(day,(value,unit)) in enumerate(zip(ordered,spec['amounts'])):
                            top=self.cells(spec['label'],scope,day,kind,topic)
                            bottom=self.cells(spec['denominator'],scope,day,kind,topic) if measure=='share' else []
                            if not top or measure=='share' and not bottom:
                                break
                            a={Decimal(f['value'])*UNIT_SCALE[f['unit']] for f in top}
                            b={Decimal(f['value'])*UNIT_SCALE[f['unit']] for f in bottom}
                            if (not all(agrees(n/UNIT_SCALE[unit],value) for n in a) or measure=='share' and
                                (min(b)<=0 or not all(agrees(n*100/d,spec['shares'][seq]) for n in a for d in b))):
                                break
                            witness.append(dict(period=day,numerator_sources=sorted({f['source'] for f in top}),
                                                denominator_sources=sorted({f['source'] for f in bottom}),
                                                scope_sources=sorted({r for f in [*top,*bottom] for r in f['issuer_statement_evidence']})))
                        if len(witness)==size:
                            candidates.append(dict(spec=spec,measure=measure,scope_constraint=scope_constraint,scope=scope,topic=topic,
                                period=self.pairs[scope,changed[0]],period_kind=kind,periods=witness))
        if not candidates and measure=='share':
            from .direct_note_backed_series import current_pair
            return current_pair(self,spec,scope_constraint)
        return candidates[0] if len(candidates)==1 else None
