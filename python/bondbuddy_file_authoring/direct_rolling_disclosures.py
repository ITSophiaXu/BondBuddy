"""Reproduce the full dated series in a sentence before updating its rolling position."""
import re
from decimal import Decimal

from .direct_component_note import AmbiguousNote
from .direct_income_formulas import read_fact
from .direct_narrative_series import NON_STATUTORY, OTHER_COMPANY, agrees
from .direct_obligations_narrative import BALANCE_TOTALS, CLAUSES, CONDITIONAL, MONEY, THIRD_PARTY
from .direct_source_facts import DATE, FOREIGN, UNIT_SCALE, amount, compact, label_key, periods, scopes


WINDOW = re.compile(r'(?:最近|近)([一二两三四五六七八九十\d]+)年(?:及|和|又|与)一期(?:末)?|报告期(?:内|各期(?:末)?|末)')
COUNT = dict(zip('一二两三四五六七八九十',(1,2,2,3,4,5,6,7,8,9,10)))
HISTORICAL = re.compile(r'前次(?:发行|募集|协议)|前期(?:协议|报告)|原合同|引述|曾披露|据当时')
YEAR = re.compile(r'(?:19|20)\d{2}年')
# Preserve doubled percent signs printed in the source while treating them as one unit.
RATE = re.compile(r'([-−]?(?:\d{1,3}(?:[,，]\d{3})+|\d+)(?:\.\d+)?)\s*([%％])[%％]?')
MULTIPLE = re.compile(r'([-−]?\d+(?:\.\d+)?)\s*(倍|次|)')
NAMED_SHARE = re.compile(r'(.+?)占(?:当期|同期|各期)?(?:期末|末)?(.+?)(?:的)?(?:比例|比重|占比)$')
JOIN = re.compile(r'[、,，及和与]+')
CONNECTOR = re.compile(r'分别(?:为|是|实现|达到)|依次(?:为|是)')
SHARE = re.compile(r'^占(?:当期|同期|各期)?(?:期末|末)?(?:发行人)?(.+?)(?:的)?(?:比例|比重|占比)$')
REVERSE_SHARE = re.compile(r'^分别占(?:当期|同期|各期)?(?:期末|末)?(?:发行人)?(.+?)(?:规模)?的')
COMPONENT = re.compile(r'^(?:发行人|公司|本集团|本公司)(?:的)?(?:资产|负债)中以(.+?)为主$')
DATED_TOKEN = re.compile(r'(?:'+DATE.pattern+r')|(?:19|20)\d{2}年')
LIST_JOIN = re.compile(r'(?:\s*(?:、|以及|及|和|与)\s*)')
INCEPTION = re.compile(r'(?:^|[。；;])(?:发行人|本公司|本集团)([^，,。；;]{2,28}?业务)(?:为|系)(\d{4})年新增业务板块(?=[，,。；;]|$)')
DISPUTED_START = re.compile(r'已?(?:撤回|撤销|作废)|有误|不属实|不准确|更正为|尚待核实')
START_SUBJECT = re.compile(r'新增|开办|开展|开始|起始|投产|设立')
PRIOR_CLAIM = re.compile(r'^(?:(?:更正(?:说明)?|补充说明|说明|注)[:：])?(?:上述|前述|以上|刚才|该)'
                         r'(?:关于)?(?:新增业务板块|业务(?:板块|起始|开办)|表述|判断|说明|认定|说法|年份|年度|声明)')
QUOTED = re.compile(r'“[^”]*(?:”|$)|「[^」]*(?:」|$)|『[^』]*(?:』|$)|"[^"]*(?:"|$)')
QUOTE_END = {'“':'”','「':'」','『':'』','‘':'’','"':'"'}
QUOTE_MARKS = re.compile('['+re.escape(''.join(QUOTE_END)+''.join(QUOTE_END.values()))+']')
QUOTE_INTRO = re.compile(r'(?:[：:]|原文(?:如下)?|引述(?:如下)?|条款(?:如下)?|记载(?:如下)?)\s*$')
SCENARIO = re.compile(r'预算|预估|假设|预测|模拟|备考|情景|预计|若|如(?:果|发行人|公司)')
SUBJECT_INTRO=re.compile(r'^(?:以下|下列|下文|本节|本章|该节|本部分).{0,80}(?:财务|报表|口径|资料|数据)')
STATEMENT=r'(?:合并|母公司)?(?:财务报表|资产负债表|利润表|现金流量表)'
ACTUALS=re.compile(r'(?:发行人|本集团|本公司)(?:的)?(?:实际'+STATEMENT+'|'+STATEMENT+r'(?:列示|实绩|实际))')
NEGATED_ACTUAL=re.compile(r'并非|不代表|不属于|不取自|非实际')
ALIASES = {**BALANCE_TOTALS,'负债总额':'负债合计','资产总额':'资产总计','所有者权益总额':'所有者权益合计',
           '归属母公司所有者的净利润':'归属于母公司所有者的净利润'}


def formal_value(sources,label,scope,day,current,topic):
    cache=sources.__dict__.setdefault('_rolling_statement_amounts',{})
    key=(label,scope,day,current,topic)
    if key not in cache:
        refs=set()
        try:
            value,_=read_fact(sources,label,scope,day,day,current,refs,topic=topic)
            cache[key]=(value,refs)
        except AmbiguousNote:
            cache[key]=None
    return cache[key]


def account_names(text):
    label=re.sub(r'^(?:其中[:：]?)?(?:发行人|本集团|本公司|公司)?(?:的)?(?:合并(?:口径)?|母公司(?:口径)?)?','',text)
    forms=[label,re.sub(r'(?:的)?(?:期末余额|账面余额|账面价值|余额|金额)$','',label)]
    # This alternative still has to reproduce every dated value and row hierarchy.
    forms.extend(s.replace('房地产销售业务','房产销售业务') for s in tuple(forms) if s.startswith('房地产销售业务'))
    return list(dict.fromkeys(ALIASES.get(s,label_key(s)) for s in forms if s))


def dated_list(text):
    """Return only an entire chronological list with known dates and one reporting kind."""
    hits=list(DATED_TOKEN.finditer(text))
    if len(hits)<2 or text[:hits[0].start()].strip() or text[hits[-1].end():].strip():
        return None
    if any(not LIST_JOIN.fullmatch(text[a.end():b.start()]) for a,b in zip(hits,hits[1:])):
        return None
    parsed=[]
    kinds=set()
    for token in hits:
        day=periods(token[0])
        if not day:
            if not YEAR.fullmatch(token[0]):
                return None
            parsed.append(token[0][:4]+'-12-31')
        elif len(day)==1:
            parsed.append(day[0][0])
            kinds.add(day[0][1])
        else:
            return None
    if len(kinds)!=1 or len(set(parsed))!=len(parsed) or parsed not in (sorted(parsed),sorted(parsed,reverse=True)):
        return None
    return parsed,kinds.pop(),hits


def print_series(phrase):
    reversed_share=REVERSE_SHARE.match(phrase)
    connector=CONNECTOR.search(phrase) if not reversed_share else reversed_share
    if not connector:
        connector=re.search(r'(?:为|是)(?=\s*[-−]?\d)',phrase)
    if not connector:
        return None
    start=connector.end()
    head='占'+connector[1]+'的比例' if reversed_share else compact(phrase[:connector.start()])
    if connector[0]=='分别实现':
        name=re.match(r'([^，,。；;\d]+?)(?:为|是)?(?=[-−]?\d)',phrase[start:])
        if not name:
            return None
        head+=compact(name[1])
        start+=name.end()
    if reversed_share:
        suffix=re.match(r'(?:比例|比重|占比)(?:分别)?(?:为|是)',phrase[start:])
        if suffix:
            start+=suffix.end()
    tail=phrase[start:]
    from .direct_financial_ratio_schedules import TURNOVER, SOLVENCY
    labels = account_names(head) if head else []
    patterns = (MONEY,RATE,MULTIPLE) if any(label in TURNOVER or label in SOLVENCY for label in labels) else (MONEY,RATE)
    for pattern in patterns:
        hits=list(pattern.finditer(tail))
        if len(hits)<2 or tail[:hits[0].start()].strip() or tail[hits[-1].end():].strip():
            continue
        if any(not JOIN.fullmatch(compact(tail[a.end():b.start()])) for a,b in zip(hits,hits[1:])):
            continue
        values=[(m[1],compact(m[2]),start+m.start(1),start+m.end(1)) for m in hits]
        return head,values
    return None


def historical_percentage_clause(text):
    part=CLAUSES.match(text)
    parsed=print_series(part[0]) if part else None
    if parsed:
        head,values=parsed
        if all(v[1]=='%' for v in values) and (SHARE.fullmatch(head) or head=='毛利率'):
            return part[0]
    return None


def scenario_after(text, active):
    """Apply an explicit forecast introduction or a return to the issuer's actual statements."""
    for clause in re.split('[，,]',text):
        if SCENARIO.search(clause):
            if (re.search(r'(?:如下|为例|假设下|预测中)\s*$',clause) or
                    re.search(r'(?:以下|下列|下文|本段|本节|数据|金额|资料|财务信息)',clause)):
                active=True
        elif ACTUALS.search(clause) and not NEGATED_ACTUAL.search(text):
            active=False
    return active


def quote_mark(stack,ch,at):
    if stack and ch==stack[-1][0]:
        return stack.pop()[1]
    if ch in QUOTE_END:
        stack.append((QUOTE_END[ch],at))
    return None


def paired_paragraph_quotes(blocks):
    """Find real cross-paragraph pairs without treating a later, separately paired quote as the closer."""
    pairs=set()
    stack=[]
    for n,b in sorted(blocks.items()):
        for mark in QUOTE_MARKS.finditer(b.get('text') or ''):
            start=quote_mark(stack,mark[0],(n,mark.start()))
            if start and start[0]!=n:
                pairs.add(start)
    return pairs


def unquoted_text(text,opened,index=None):
    """Mask a quotation without moving offsets, including one opened in an earlier Word paragraph."""
    if not opened and not any(c in text for c in QUOTE_END):
        return text,opened
    closing=list(opened)
    visible=[]
    for pos,ch in enumerate(text):
        inside=bool(closing)
        if ch in QUOTE_END or inside and ch==closing[-1][0]:
            quote_mark(closing,ch,(index,pos))
        visible.append(' ' if inside or closing else ch)
    return ''.join(visible),tuple(closing)


def reporting_frame(sources,index):
    cache=sources.__dict__.get('_narrative_reporting_basis')
    if cache is None:
        cache={}
        current=None
        scenario=False
        opened=()
        paired=paired_paragraph_quotes(sources.blocks)
        for n,b in sorted(sources.blocks.items()):
            if b.get('heading_level') is not None:
                current=None
                scenario=False
                opened=tuple(mark for mark in opened if mark[1] in paired)
            cache[n]=current,scenario,opened
            raw=b.get('text') or ''
            visible,next_open=unquoted_text(raw,opened,n)
            opened=tuple(mark for mark in next_open if mark[1] in paired or mark in opened
                         or QUOTE_INTRO.search(raw[:mark[1][1]]))
            text=compact(visible).replace(sources.issuer,'发行人')
            intro=SUBJECT_INTRO.search(text)
            if SCENARIO.search(text) or ACTUALS.search(text):
                for sentence in re.split('[。；;！？!?]',text):
                    if (re.search(r'(?:^|[,，:：])\s*(?:以下|下列|下文|本段|本节|本章|该节|本部分)',sentence) or ACTUALS.search(sentence)
                            or re.fullmatch(r'[^。；;]{0,40}(?:预算|假设|预测|模拟)(?:数据|条件)?如下[:：]?',sentence)):
                        scenario=scenario_after(sentence,scenario)
            if not intro:
                continue
            other=bool(THIRD_PARTY.search(text) or OTHER_COMPANY.search(text))
            marked=scopes(text)
            if other or '发行人' in text or marked:
                current=(other,next(iter(marked)) if len(marked)==1 and not other else None,sources.para(n))
        sources._narrative_reporting_basis=cache
    return cache.get(index,(None,False,()))


def prior_reporting_basis(sources,index):
    return reporting_frame(sources,index)[:2]


def dates_for(sources,scope,count=None,size=None):
    days=sorted(p for s,p in sources.series.pairs if s==scope)
    changes=[p for p in days if sources.series.pairs[scope,p]!=p]
    if size is not None and len(days)!=size or count is not None and count!=size or len(changes)!=1:
        return None
    old,=changes
    if old!=days[-1]:
        return None
    return days,old,sources.series.pairs[scope,old]


def match_statement(sources,scope,name,values,old,end,orders,denominator=None,kind=None):
    matches=[]
    for topic in ('balance','income','cashflow'):
        if kind and kind!=('point' if topic=='balance' else 'flow'):
            continue
        for order in orders:
            refs=set()
            for day,(printed,unit,*_) in zip(order,values):
                top=formal_value(sources,name,scope,day,False,topic)
                if not top:
                    break
                value,proof=top
                refs.update(proof)
                if denominator:
                    lower=formal_value(sources,denominator,scope,day,False,topic)
                    if not lower or lower[0]<=0:
                        break
                    value=value*100/lower[0]
                    refs.update(lower[1])
                elif unit not in UNIT_SCALE:
                    break
                else:
                    value/=UNIT_SCALE[unit]
                if not agrees(value,printed):
                    break
            else:
                # Resolve ambiguity from historical disclosures before consulting the current report.
                matches.append((order.index(old),topic,refs))
    if len(matches)!=1:
        return None
    pos,topic,refs=matches[0]
    top=formal_value(sources,name,scope,end,True,topic)
    if not top:
        return None
    value,proof=top
    refs=refs|proof
    if denominator:
        lower=formal_value(sources,denominator,scope,end,True,topic)
        if not lower or lower[0]<=0:
            return None
        value=value*100/lower[0]
        refs.update(lower[1])
    else:
        value/=UNIT_SCALE[values[pos][1]]
    return pos,value,refs,topic


def under_inception(record,samples,business,year):
    """Keep earlier printed zeroes as fixed history only when the issuer dates the inception."""
    if record is None or record['path'][-1]!=business or record['before'][:4]<year:
        return None
    kept={}
    later=[]
    for day,text,unit in samples:
        cell=record['history'].get(day)
        if cell is None:
            return None
        if cell['value'] is None:
            if day[:4]>=year or amount(text)!=0:
                return None
        else:
            kept[day]=cell
            later.append((day,text,unit))
    if len(kept)==len(samples) or len(kept)<2:
        return None
    return dict(record,history=kept),later


def segment_value(record,pos,values):
    current=record['current']
    unit=values[pos][1]
    scale=Decimal(1) if unit=='%' else Decimal(UNIT_SCALE[current['unit']])/UNIT_SCALE[unit]
    refs=set(current['refs'])
    for cell in record['history'].values():
        refs.update(cell['refs'])
    return pos,current['value']*scale,refs


def match_segment(sources,scope,name,values,old,end,orders,starts):
    rows=getattr(sources,'segment_disclosure_records',())
    if not rows:
        return None
    from .direct_segment_disclosure_records import matches,merged
    candidates=[]
    for order in orders:
        samples=[(d,v,u) for d,(v,u,*_) in zip(order,values)]
        record=matches(rows,alias=name,scope=scope,kind='flow',before=old,end=end,dated_printed=samples)
        if not record and starts:
            possible=merged([r for r in rows if name in r['aliases'] and r['scope']==scope and
                             r['kind']=='flow' and r['before']==old and r['end']==end])
            if possible:
                business=possible['path'][-1]
                years=starts.get(business,set())
                remainder=under_inception(possible,samples,business,next(iter(years))) if len(years)==1 else None
                if remainder:
                    reduced,dated_values=remainder
                    if matches([reduced],alias=name,scope=scope,kind='flow',before=old,end=end,dated_printed=dated_values):
                        record=possible
        if record:
            candidates.append((*segment_value(record,order.index(old),values),'segment',record))
    return candidates[0] if len(candidates)==1 else None


def effective_inception(sources,block,business,scope,cutoff,withdrawn=None):
    """Return issuer inception witnesses still effective at this disclosure."""
    index=block['index']
    first=next((i+1 for i in range(index-1,-1,-1) if sources.blocks.get(i,{}).get('heading_level')==0),0)
    last=next((i for i in range(index+1,max(sources.blocks)+1) if sources.blocks.get(i,{}).get('heading_level')==0),
              max(sources.blocks)+1)
    starts={}
    previous_claim=False
    for i in range(first,last):
        source=sources.blocks.get(i,{})
        if source.get('toc_entry') or (source.get('entity_section') or {}).get('name',sources.issuer)!=sources.issuer:
            previous_claim=False
            continue
        raw=source.get('text','')
        # A subsequent correction can withdraw the evidence. A subsequent new claim cannot
        # by itself establish the context of an earlier sentence.
        pieces=[(raw,i<index)] if i!=index else [(raw[:cutoff],True),(raw[cutoff:],False)]
        for piece,admit_claim in pieces:
            clean=QUOTED.sub('引文',compact(piece).replace(sources.issuer,'发行人'))
            for sentence in re.split('[。;]',clean):
                if not sentence:
                    continue
                relative_ref=previous_claim and PRIOR_CLAIM.match(sentence)
                relevant=business in sentence or relative_ref
                previous_claim=False
                if not relevant or HISTORICAL.search(sentence) or SCENARIO.search(sentence):
                    continue
                basis,scenario=prior_reporting_basis(sources,i)
                if scenario or basis and (basis[0] or basis[1] not in (None,scope)):
                    continue
                claim=INCEPTION.search(sentence)
                if DISPUTED_START.search(sentence) and (START_SUBJECT.search(sentence) or PRIOR_CLAIM.search(sentence)):
                    if withdrawn is not None and (starts or claim):
                        withdrawn.update(ref for evidence in starts.values() for ref in evidence)
                        withdrawn.add(sources.para(i))
                    starts.clear()
                elif admit_claim and claim and claim[1]==business:
                    starts.setdefault(claim[2],set()).add(sources.para(i))
                    previous_claim=True
    return starts


def short_segment_clause(sources,block,scope,head,values,explicit,inception_gaps=None):
    from .direct_obligations import shown
    from .direct_segment_disclosure_records import match_short_history

    issuer_head=re.fullmatch(r'(?:发行人|本公司|本集团)(?:的)?(?:合并(?:口径)?)?(.+)',head)
    if scope!='consolidated' or not issuer_head or not explicit or explicit[1]!='flow' or len(explicit[0])!=len(values):
        return None,None
    calendar=dates_for(sources,scope)
    if not calendar or len(calendar[0])<=len(values):
        return None,None
    records=getattr(sources,'segment_disclosure_records',())
    index=block['index']
    heading=next((sources.blocks[n] for n in range(index-1,-1,-1)
                  if sources.blocks.get(n,{}).get('heading_level') is not None),None)
    if not heading or heading.get('toc_entry'):
        return None,None
    business=label_key(heading['text'])
    if not business.endswith('业务') or not any(r['path'][-1]==business for r in records):
        return None,None

    # The issuer may date inception in the earlier operating overview in the same chapter.
    # A later assertion, a TOC entry or a quoted/forecast history is not an inception witness.
    withdrawn=set()
    starts=effective_inception(sources,block,business,scope,explicit[3],withdrawn)
    if len(starts)!=1:
        if withdrawn and inception_gaps is not None:
            inception_gaps.setdefault((business,calendar[2]),set()).update(
                withdrawn|{sources.para(heading['index']),sources.para(index)})
        return None,None
    year,inception_refs=next(iter(starts.items()))
    samples=[(day,value,unit) for day,(value,unit,*_) in zip(explicit[0],values)]
    alias=issuer_head[1]
    record=match_short_history(records,sources.issuer,business,alias,year,calendar,samples)
    if not record:
        return None,None
    pos,value,refs=segment_value(record,explicit[0].index(calendar[1]),values)
    printed,unit,start,stop=values[pos]
    replacement=shown(dict(value=value,unit='元'),'元',printed)
    return calendar,(alias,(start,stop,replacement),refs|inception_refs|{sources.para(heading['index'])},
                     dict(segment_record=record,printed=printed,unit=unit))


def schedule_ratio(sources, table, scope, label, values, old, end, orders, kind):
    from .direct_financial_ratio_schedules import TURNOVER
    row=getattr(sources,'_rolling_ratio_tables',{}).get(table,{}).get(label)
    if not row or (scope,old,end)!=(row['scope'],row['before'],row['day']) or kind and row['kind']!=kind:
        return None
    allowed={'%'} if label=='资产负债率' else {'','次'} if label in TURNOVER else {'','倍'}
    if not all(unit in allowed for _,unit,*_ in values):
        return None
    history=dict(row['history'])
    matched=[order for order in orders if set(order)==set(history) and len(order)==len(history) and
             all(amount(printed)==history[day] for day,(printed,*_) in zip(order,values))]
    if len(matched)!=1:
        return None
    position=matched[0].index(old)
    latest=amount(row['new'])
    # A two-decimal table result cannot establish an extra decimal in prose.
    if latest.as_tuple().exponent>amount(values[position][0]).as_tuple().exponent:
        return None
    return position,latest,set(row['refs'])


def prove_clause(sources,scope,head,values,window,previous,explicit,starts,table=None):
    from .direct_obligations import shown
    days,old,end=window
    if explicit and (days!=sorted(explicit[0]) or len(days)!=len(explicit[0])):
        return None
    orders=[explicit[0]] if explicit else [days,days[::-1]]
    kind=explicit[1] if explicit else None
    percent=all(v[1]=='%' for v in values)
    share=SHARE.fullmatch(head) if percent else None
    aliases=account_names(head)
    named=NAMED_SHARE.fullmatch(head) if percent and not share else None
    if percent and head=='毛利率' and previous and previous.endswith(('毛利润','毛利')):
        aliases=[re.sub('毛利润?$','毛利率',previous)]
    candidates=[]
    for label in aliases:
        numerator=label
        denominator=None
        if named:
            tops,bottoms=account_names(named[1]),account_names(named[2])
            proof=match_statement(sources,scope,tops[0],values,old,end,orders,bottoms[0],kind) if tops and bottoms else None
            if proof:
                numerator,denominator=tops[0],bottoms[0]
        elif share:
            denominators=account_names(share[1])
            proof=match_statement(sources,scope,previous,values,old,end,orders,denominators[0],kind) if previous and denominators else None
            if proof:
                numerator,denominator=previous,denominators[0]
        else:
            proof=schedule_ratio(sources,table,scope,label,values,old,end,orders,kind)
            if not proof and percent and kind!='point':
                proof=profit_ratio(sources,scope,label,values,old,end,orders)
            if not proof and not percent:
                proof=match_statement(sources,scope,label,values,old,end,orders,kind=kind)
            if not proof and kind!='point':
                proof=match_segment(sources,scope,label,values,old,end,orders,starts)
        if proof:
            pos,value,refs,*topic=proof
            sample,unit,start,stop=values[pos]
            replacement=shown(dict(value=value,unit='元'),'元',sample)
            field=None
            if topic and topic[0] in ('income','cashflow'):
                field=dict(label=numerator,denominator=denominator,topic=topic[0],scope=scope,before=old,
                           period=end,unit=unit,printed=sample)
            elif topic and topic[0]=='segment':
                field=dict(segment_record=topic[1],printed=sample,unit=unit)
            candidates.append((previous if share else label,(start,stop,replacement),refs,field))
    return candidates[0] if len(candidates)==1 else None


def profit_ratio(sources,scope,label,values,old,end,orders):
    from .direct_income_formulas import evaluate
    records=getattr(sources,'_printed_profit_series',{}).get((scope,old,end,label),())
    relevant=[(history,refs) for history,refs in records if set(history)==set(orders[0])]
    if not relevant:
        return None
    matched=[order for order in orders if all(
        all(agrees(history[day],printed) for day,(printed,*_) in zip(order,values)) for history,_ in relevant)]
    if len(matched)!=1:
        return None
    position=matched[0].index(old)
    prior=evaluate(sources,label,scope,old,current=False)
    current=evaluate(sources,label,scope,end,current=True)
    if not prior or not current or not agrees(prior[0],values[position][0]):
        return None
    refs=prior[1]|current[1]|{ref for _,witnesses in relevant for ref in witnesses}
    return position,current[0],refs,'income'


def edits(builder,block,ratio_cells=None,flow_fields=None,inception_gaps=None,period_qualifiers=None):
    from .direct_obligations import relabel
    from .direct_obligations_narrative import dated
    from .direct_protection_plan import LEGAL_CLAUSE
    from . import direct_note_backed_series

    sources=builder.facts.component_shares
    old=block['text']
    if (not CONNECTOR.search(old) or not (WINDOW.search(old) or YEAR.search(old)) or
            (block.get('entity_section') or {}).get('name',sources.issuer)!=sources.issuer):
        return [],set()
    declared=(builder.document_scope or {}).get('scope') or ('consolidated' if sources.scope_refs else None)
    nearby,scenario_intro,opened=reporting_frame(sources,block['index'])
    if nearby and nearby[1]:
        declared=nearby[1]
    visible,_=unquoted_text(old,opened)
    # Full-length series may also rely on the same inception to explain a pre-operating dash.
    businesses={m[1] for m in INCEPTION.finditer(visible)}
    starts={name:set(effective_inception(sources,block,name,declared,len(old))) for name in businesses}
    active=False
    window_term=None
    needs_issuer=bool(nearby and nearby[0])
    count=None
    explicit=None
    scope=declared
    previous=None
    component=None
    note_parents=getattr(sources,'note_flow_series',{})
    next_note_parent=None
    pair_names=getattr(builder,'series_names',None)
    result=[]
    witnesses=set()
    last_retained_stop=None
    table=next((i for i in range(block['index']-1,-1,-1) if 'rows' in sources.blocks.get(i,{})),None)
    def restore_snapshot(window):
        del result[window[4]:]
        witnesses.clear()
        witnesses.update(window[5])

    for sentence in re.finditer(r'[^。；;！？!?]+',old):
        prior_scenario=scenario_intro
        scenario_intro=scenario_after(visible[sentence.start():sentence.end()],scenario_intro)
        in_scenario=prior_scenario and scenario_intro
        if HISTORICAL.search(sentence[0]):
            active=False
            previous=None
            continue
        if explicit:
            active=False
            explicit=None
        parts=list(CLAUSES.finditer(sentence[0]))
        paired_slots=(direct_note_backed_series.printed_pair_slots(parts,pair_names,sources.issuer)
                      if pair_names and '占' in sentence[0] and '分别' in sentence[0] else {})
        for part in parts:
            phrase=part[0]
            note_parent=next_note_parent
            next_note_parent=None
            offset=sentence.start()+part.start()
            text=compact(phrase).replace(sources.issuer,'发行人')
            if not text:
                continue
            if SCENARIO.search(text):
                in_scenario=True
            if THIRD_PARTY.search(text) or OTHER_COMPANY.search(text):
                needs_issuer=True
            if (in_scenario or visible[offset:offset+len(phrase)]!=phrase or
                    any(p.search(text) for p in (FOREIGN,NON_STATUTORY,THIRD_PARTY,OTHER_COMPANY,CONDITIONAL,LEGAL_CLAUSE))):
                if explicit and re.search(r'\d',text) and not YEAR.search(text):
                    restore_snapshot(explicit)
                active=False
                previous=component=explicit=None
                continue
            calendar=dated_list(phrase) if YEAR.search(text) else None
            if calendar:
                active=True
                scope=declared
                explicit=(*calendar,offset,len(result),set(witnesses))
                count=len(calendar[0])
                previous=component=None
                continue
            if YEAR.search(text):
                active=False
                previous=component=explicit=None
                continue
            window=WINDOW.search(phrase)
            if window:
                prefix=compact(phrase[:window.start()])
                if prefix and not re.fullmatch(r'\d+[、.]',prefix):
                    active=False
                    previous=component=explicit=None
                    continue
                count=None
                if window[1]:
                    n=int(window[1]) if window[1].isdigit() else COUNT.get(window[1])
                    count=n+1 if n else -1
                active=True
                window_term=window[0]
                scope=declared
                previous=component=explicit=None
                offset+=window.end()
                phrase=phrase[window.end():]
                text=compact(phrase).replace(sources.issuer,'发行人')
                if not text:
                    continue
            if not active:
                # Neutral intervening prose cannot end governance of an explicit
                # date list while another numeric assertion follows in this sentence.
                if explicit and re.search(r'\d',text):
                    restore_snapshot(explicit)
                    explicit=None
                continue
            if needs_issuer:
                if not re.match(r'^(?:其中[:：]?)?发行人',text):
                    active=False
                    continue
                needs_issuer=False
            marks=scopes(text)
            if marks:
                scope=next(iter(marks)) if len(marks)==1 else None
            if not scope:
                active=False
                continue
            if text=='其中' and previous in note_parents:
                # The next clause qualifies the immediately preceding, independently proved parent account.
                next_note_parent=previous
                continue
            if text.startswith('其中') and previous in note_parents:
                note_parent=previous
            subject=COMPONENT.fullmatch(text)
            if subject:
                previous=None
                component=subject[1]
                continue
            parsed=print_series(phrase)
            if not parsed:
                if (not explicit and previous and period_qualifiers is not None and
                        re.search(r'主要(?:是|系|为|由|构成|原因)',text) and not periods(phrase)):
                    from .direct_note_period_limits import independently_dated,source_columns
                    days=dates_for(sources,scope,count,count) if count else dates_for(sources,scope)
                    if days:
                        matched={f for f in source_columns(sources,days[2]).values() if f.topic==previous and
                                 len(f.row)>1 and f.row in text and not independently_dated(builder.facts,f,days[2])}
                        if matched:
                            edit=(offset,offset,'按截至'+dated(days[1],'point')+'的原报告期披露，')
                            result.append(edit)
                            period_qualifiers.append(edit)
                            witnesses.update(ref for f in matched for ref in f.refs)
                # This same date header governs every following monetary or
                # quantified subclaim, even when the clause uses another verb.
                if explicit and (re.search(r'\d',text) or text.startswith(('其中','占','较同期'))):
                    restore_snapshot(explicit)
                    explicit=None
                previous=component=None
                active=False
                continue
            head,values=parsed
            head=(head or component or '').replace(sources.issuer,'发行人')
            component=None
            if ratio_cells is None and all(v[1] in ('','倍','次') for v in values):
                if explicit:
                    restore_snapshot(explicit)
                previous=component=explicit=None
                active=False
                continue
            from .direct_narrative_subjects import following_basis_matches
            if not following_basis_matches(sources,block,old[offset+len(phrase):],scope,account_names(head)):
                if explicit:
                    restore_snapshot(explicit)
                previous=component=explicit=None
                active=False
                continue
            calendar=dates_for(sources,scope,count,len(values))
            # A second dated assertion following the ratio may qualify the same schedule.
            witnessed_table=None if explicit and YEAR.search(sentence[0][part.end():]) else table
            if not calendar:
                calendar,found=short_segment_clause(sources,block,scope,head,values,explicit,inception_gaps)
            elif note_parent:
                from .direct_note_flow_narrative import prove
                found=prove(sources,note_parent,scope,head,values,calendar,explicit)
            else:
                found=prove_clause(sources,scope,head,values,calendar,previous,explicit,starts,witnessed_table)
                if not found and part.start() in paired_slots:
                    found=direct_note_backed_series.current_printed_slot(
                        paired_slots[part.start()],sources,scope,calendar,explicit,values,previous)
            if not found and not explicit and window_term and calendar and scope=='consolidated' and period_qualifiers is not None:
                # The original reporting glossary can date a quoted series even when a dash or
                # residual in its source table cannot establish either a zero or a current rate.
                unavailable=getattr(sources,'undated_product_aliases',{})
                labels=account_names(head)
                if head=='毛利率' and previous and previous.endswith(('毛利润','毛利')):
                    labels=[re.sub('毛利润?$','毛利率',previous)]
                eligible=[(label,path,proof) for label in labels if len(paths:=unavailable.get((calendar[2],label),{}))==1
                          for path,proof in paths.items()]
                if len(eligible)==1:
                    from .direct_retained_reporting_series import original_windows
                    original=original_windows(builder.obligations).get(window_term)
                    if original and original[0][1:]==(calendar[1],calendar[2],'flow'):
                        previous,path,proof=eligible[0]
                        if previous.endswith(('毛利率','毛利润','毛利')) and (calendar[2],path) in getattr(sources,'note_zero_margin_basis',{}):
                            sources.__dict__.setdefault('note_zero_margin_paragraphs',set()).add((calendar[2],path,block['index']))
                        date_text='按截至'+dated(calendar[1],'point')+'的原报告期披露，'
                        if last_retained_stop is None or old[last_retained_stop:offset].strip() not in ('，',','):
                            # The date qualifies the whole relative window where it is immediately attached.
                            start=offset-window.end() if window and window.end()<=offset else offset
                            edit=(start,start,date_text)
                            result.append(edit)
                            period_qualifiers.append(edit)
                        last_retained_stop=offset+len(phrase)
                        witnesses.update(original[1]|proof)
                        continue
            if found and found[3]:
                from .direct_note_period_limits import segment_fields,source_columns
                field=found[3]
                uncertain=set()
                if 'segment_record' in field:
                    uncertain=segment_fields(sources,field['segment_record'])
                    found=(*found[:3],None)
                elif 'limited_period_cells' in field:
                    fields=source_columns(sources,calendar[2])
                    uncertain={fields[ref] for ref in field['limited_period_cells'] if ref in fields}
                if uncertain:
                    sources.__dict__.setdefault('withheld_segment_periods',{}).setdefault(block['index'],set()).update(uncertain)
                    if 'segment_record' in field:
                        from .direct_note_period_limits import retain_segment_calculation
                        retain_segment_calculation(sources,block['index'],field['segment_record'],uncertain,
                                                   field['printed'],field['unit'],values)
                    if not explicit:
                        # The signed history identifies every printed position. Keep the sequence and date it
                        # locally, even when another series in this sentence advances with the primary statement.
                        cutoff=dated(calendar[1],'point')
                        edit=(offset,offset,'按截至'+cutoff+'的原报告期披露，')
                        if last_retained_stop is None or old[last_retained_stop:offset].strip() not in ('，',','):
                            result.append(edit)
                            if period_qualifiers is not None:
                                period_qualifiers.append(edit)
                        last_retained_stop=offset+len(phrase)
                        if 'segment_record' in field and period_qualifiers is not None:
                            # A new relative window can reopen the same segment's qualitative composition.
                            segment=re.escape(field['segment_record']['path'][-1])
                            issuer=re.escape(sources.issuer)
                            tail=re.match(rf'[，,]\s*(报告期内)\s*[，,]?\s*(?:发行人|本集团|本公司|{issuer})(?:的)?{segment}'
                                          r'(?:营业)?(?:收入|成本|毛利润|毛利率)(?:的构成)?主要(?:为|是|由|包括)',
                                          old[last_retained_stop:])
                            if tail:
                                start=last_retained_stop+tail.start(1)
                                edit=(start,start,'截至'+cutoff+'的原')
                                result.append(edit)
                                period_qualifiers.append(edit)
                        witnesses.update(found[2])
                        witnesses.update(ref for f in uncertain for ref in f.refs)
                        previous=found[0]
                        continue
                    found=None
            if not found:
                if explicit:
                    # Multiple facts governed by one explicit date must roll together.
                    restore_snapshot(explicit)
                    active=False
                elif previous and calendar and (SHARE.fullmatch(head) or head=='毛利率'):
                    cutoff=dated(calendar[1],'point')
                    result.append((offset,offset,'按截至'+cutoff+'的原报告期披露，'))
                previous=None
                continue
            label,(start,stop,value),refs,field=found
            result.append((offset+start,offset+stop,value))
            if flow_fields is not None and field:
                flow_fields.append(dict(field,span=result[-1],phrase=compact(phrase)))
            if ratio_cells is not None and all(v[1] in ('','倍','次') for v in values):
                row=getattr(sources,'_rolling_ratio_tables',{}).get(witnessed_table,{}).get(label)
                if row and value!=phrase[start:stop]:
                    ratio_cells.append(dict(start=offset+start,end=offset+stop,value=value,cell=row['loc']))
            if explicit:
                dates,kind,tokens,base,*_=explicit
                old_day,new_day=calendar[1:]
                token=tokens[dates.index(old_day)]
                change=(base+token.start(),base+token.end(),relabel(token[0],old_day,new_day,kind))
                if change not in result:
                    result.append(change)
            previous=label
            witnesses.update(refs)
    if result and declared:
        witnesses.update(sources.scope_refs)
        if builder.document_scope:
            witnesses.add(builder.document_scope['source'])
        if nearby:
            witnesses.add(nearby[2])
    if ratio_cells is not None:
        ratio_cells[:]=[c for c in ratio_cells if (c['start'],c['end'],c['value']) in result]
    if flow_fields is not None:
        flow_fields[:]=[f for f in flow_fields if f['span'] in result]
    return result,witnesses
