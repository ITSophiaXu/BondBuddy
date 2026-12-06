"""Anchor current financial facts and documentary gaps to a historical paragraph."""
import re
from collections import defaultdict
from datetime import date
from decimal import Decimal, ROUND_HALF_UP

from .direct_source_facts import UNIT_SCALE, amount, compact, periods, scopes
from . import direct_narrative_comparisons as comparisons
from .direct_narrative_subjects import cites_actual_statement, issuer_named

MONEY = re.compile(r'([-−]?\d(?:\d|[,，](?=\d{3}(?:\D|$)))*(?:\.\d+)?)\s*(亿元|万元|千元|元)')
CLAUSES = re.compile(r'(?:[^，,；;。！？]|(?<=\d)[,，](?=\d{3}(?:\D|$)))+')
SCOPE = {'consolidated':'合并口径','parent':'母公司口径'}
TARGET = 'input.json#target/details/target_reporting_periods'
RELATIVE = re.compile(r'报告期(?:内|各期|末)|最近[一二两三四五]+年(?:及|又|和)一期|最近一期(?:末)?')
THIRD_PARTY = re.compile(r'担保人|担保方|被担保人|子公司|关联方|其他主体')
CONDITIONAL = re.compile(r'(?:若|如果|如(?:果)?(?:发行人|公司|合并|母公司)|假设|预测|预计|承诺|触发|不得超过|不低于|不超过)')
VALUE_LINK = re.compile(r'(?:余额|的余额|金额|总额|账面价值|账面余额|期末余额|期末数|合计|累计|分别|合并口径|母公司口径|人民币|为|是|达|达到|约|共计|为负|[:：、\s])*')
PRIMARY_TOPICS = {'balance','income','cashflow','equity'}
BALANCE_TOTALS={'流动资产':'流动资产合计','非流动资产':'非流动资产合计','总资产':'资产总计',
                '流动负债':'流动负债合计','非流动负债':'非流动负债合计','总负债':'负债合计',
                '所有者权益':'所有者权益合计'}


def dated(end,kind):
    day=date.fromisoformat(end)
    if kind=='flow':
        return f'{day.year}年度' if day.month==12 else f'{day.year}年1-{day.month}月'
    return f'{day.year}年{day.month}月{day.day}日'


def numeric(fact):
    return Decimal(fact['value']) * UNIT_SCALE[fact['unit']]


def current_candidates(index, label, scope, end, kind, topic):
    if (label,topic,scope,end,kind) in index.section_headings:
        return []
    return [f for f in index.by_key.get(label, ()) if f['topic']==topic and not f.get('axis') and index.bound(f,scope,end,kind)]


def evidence_positions(index, scope, end, kind, topic):
    """One indexed physical position per locked sheet/table/page in the requested period."""
    locations = {}
    for f in index.by_topic.get(topic, ()):
        if index.bound(f,scope,end,kind):
            ref = f['source']
            if '#xlsx/' in ref or '#docx/t/' in ref or '#pdf/' in ref:
                locations.setdefault(ref.rsplit('/',2)[0] if '#docx/' in ref else ref.rsplit('/',1)[0],ref)
    return list(locations.values())


def _positions(builder, text, history, scope, due, context,names,entity_section=None):
    """Bind each amount in its own clause, including a dated historical series."""
    from .direct_obligations import shown
    slots, excluded = {}, {}
    comparison_issues=[]
    question_contexts={}
    def remember(label,reason):
        detail='，'.join(p[0] for p in pieces[max(0,clause_index-1):clause_index+1])
        context=(sentence,detail,tuple(sentence_dates))
        claims=question_contexts.setdefault((label,reason),[])
        if context not in claims:
            claims.append(context)
    active_dates = []
    active_scope = scope
    last_amount = None
    foreign_context = any(THIRD_PARTY.search(h) and len(h)<75 and not re.search('[。；]',h)
                          for h in context)
    other_entity = entity_section and entity_section['name']!=builder.facts.issuer
    external = bool(other_entity) or foreign_context
    issuer = False
    conditional = False
    for sentence_index,match in enumerate(re.finditer(r'[^；;。！？!?]+',text)):
        sentence = match[0]
        if conditional and cites_actual_statement(sentence,builder.facts.issuer):
            conditional=False
        # A semicolon often introduces figures for the subject just named.
        if match.start() and text[match.start()-1] in '。！？!?':
            conditional=False
            if other_entity or foreign_context:
                external,issuer=True,False
        if not compact(sentence).startswith('占'):
            last_amount = None
        pieces=list(CLAUSES.finditer(sentence))
        sentence_dates=[]
        consumed_share=None
        series_heading=False
        for clause_index,part in enumerate(pieces):
            if clause_index==consumed_share:
                continue
            phrase = compact(part[0])
            preceding=last_amount
            inherited_dates=active_dates
            previous_sentence_dates=sentence_dates
            if RELATIVE.search(phrase):
                series_heading=True
            # Only the immediately preceding, source-bound amount may be the
            # numerator of a following “占…” clause. An intervening amount,
            # including one absent from the source dictionary, starts a new claim.
            if MONEY.search(phrase) or not phrase.startswith('占'):
                last_amount = None
            subject_text = phrase.replace(builder.facts.issuer,'发行人')
            named_other = bool(re.search(r'[\u3400-\u9fff]{2,}(?:有限公司|有限责任公司|股份公司|集团公司|合伙企业)',subject_text))
            this_issuer = issuer_named(phrase,builder.facts.issuer) or (not other_entity and bool(re.search(r'本公司|本集团',subject_text)))
            if named_other or THIRD_PARTY.search(subject_text):
                external,issuer = True,this_issuer
            elif this_issuer:
                external,issuer = False,True
            conditional |= bool(CONDITIONAL.search(phrase))
            dates = [(d,k) for d,k,_ in periods(phrase)]
            if dates:
                active_dates = dates
                sentence_dates = dates
                last_amount = None
            marks = scopes(phrase)
            if marks:
                active_scope = next(iter(marks)) if len(marks)==1 else None
            if not (external or conditional):
                following=compact(pieces[clause_index+1][0]) if clause_index+1<len(pieces) else ''
                prior_clause=compact(pieces[clause_index-1][0]) if clause_index else ''
                comparison=comparisons.historical_slots(builder,phrase,following,names,preceding,inherited_dates,
                                                        previous_sentence_dates,active_scope,due,prior_clause)
                if comparison:
                    label=comparison.label
                    active_dates=comparison.dates
                    sentence_dates=comparison.local_dates
                    for slot in comparison.slots:
                        key=(label,slot['scope'],slot['period'],'comparison',slot['display_unit'])
                        slots[key]=slot
                    if comparison.historical:
                        excluded[f'{label}@{comparison.historical["period"]}:{len(excluded)}']=comparison.historical
                    if comparison.pending:
                        comparison_issues.extend(dict(issue,sentence_index=sentence_index,clause_index=clause_index)
                                                 for issue in comparison.pending)
                    elif not comparison.complete:
                        remember(label,'ratio_or_change_not_bound')
                    if comparison.uses_next:
                        consumed_share=clause_index+1
                    continue
            if series_heading and not (external or conditional) and clause_index+1<len(pieces) and '分别' in phrase:
                from .direct_narrative_series import parse
                spec=parse(phrase,compact(pieces[clause_index+1][0]),names,builder.facts.issuer)
                if spec:
                    consumed_share=clause_index+1
                    proof=builder.facts.statement_series.reconcile(spec,active_scope)
                    if not proof:
                        remember(spec['denominator_label'],'historical_series_not_reconciled')
                        proof=builder.facts.statement_series.reconcile(spec,active_scope,'amount')
                    if proof:
                        refs=sorted({r for p in proof['periods'] for r in p['numerator_sources']+p['denominator_sources']+p['scope_sources']})
                        subject,end,kind,topic=(proof[k] for k in ('scope','period','period_kind','topic'))
                        label=spec['label']
                        value,unit=spec['amounts'][-1]
                        slot=dict(label=label,scope=subject,period=end,period_kind=kind,topic=topic,display_unit=unit,
                                  precision_example=value,anchor_sources=refs,series_proof=proof)
                        slots[label,subject,end,kind,topic]=slot
                        if proof['measure']=='share':
                            slots[label,spec['denominator_label'],subject,end,'share']={
                                **slot,'measure':'share','denominator':spec['denominator'],'denominator_label':spec['denominator_label'],
                                'precision_example':spec['shares'][-1],'display_unit':'%'}
                        last_amount=None
                        continue
                    remember(spec['label'],'historical_series_not_reconciled')
                    continue
            found = list(names.finditer(phrase))
            collective = {}
            if len(found)>1 and '分别' in phrase[found[-1].end():]:
                values = list(MONEY.finditer(phrase[found[-1].end():]))
                coordinated = all(re.fullmatch('[、及和与或]*',phrase[a.end():b.start()]) for a,b in zip(found,found[1:]))
                direct = values and VALUE_LINK.fullmatch(phrase[found[-1].end():][:values[0].start()])
                if coordinated and direct and len(values)==len(found):
                    collective = {m.start():v for m,v in zip(found,values)}
            for i, match in enumerate(found):
                label = match[0]
                tail = phrase[match.end():found[i+1].start() if i+1<len(found) else len(phrase)]
                money = list(MONEY.finditer(tail))
                if other_entity and external and not issuer and not conditional and (money or re.search(r'\d[\d.]*[%％]',tail)):
                    remember(label,'section_entity_not_bound')
                    continue
                if external and not issuer or conditional:
                    excluded[label] = 'third_party_subject' if external else 'conditional_statement'
                    continue
                if external:
                    remember(label,'mixed_issuer_and_third_party')
                    continue
                if match.start() in collective:
                    money = [collective[match.start()]]
                if not money:
                    share=re.search(r'(?:占|占同期|占期末|占公司|占发行人)$',phrase[:match.start()])
                    percent=re.search(r'[-−]?\d+(?:\.\d+)?[%％]',tail)
                    if share and percent:
                        if last_amount is None:
                            remember(label,'ratio_or_change_not_bound')
                        else:
                            previous=last_amount
                            key=(previous['label'],label,previous['scope'],previous['period'],'share')
                            slots[key]={**previous,'measure':'share','denominator':BALANCE_TOTALS.get(label,label),
                                        'denominator_label':label,'precision_example':percent[0].rstrip('%％'),'display_unit':'%'}
                        continue
                    # An isolated reference to a line in an explanation does not
                    # assert its amount. Numeric ratios/change assertions need judgment.
                    if re.search(r'(?:占|较|同比|占比|增幅|降幅|率为|比例为).{0,30}\d',tail):
                        bound_here = False
                        # “较年初增幅” specifies an exact comparative period.
                        # Keep an independent measure even when the current amount
                        # of this account can be stated elsewhere in the paragraph.
                        if re.search(r'较年初.{0,8}(?:增幅|增长率)',tail):
                            for before,kind in active_dates:
                                end=builder.pairs.get((active_scope,before))
                                if not end or before not in due or kind!='point':
                                    continue
                                known=[f for f in history[label] if f['scope']==active_scope and
                                       f.get('issuer',builder.facts.issuer)==builder.facts.issuer and
                                       f.get('topic') in PRIMARY_TOPICS and f['period_kind']=='point']
                                topics={f['topic'] for f in known}
                                if len(topics)==1:
                                    topic=topics.pop()
                                    key=(label,active_scope,end,kind,topic,'growth_from_year_open')
                                    slots[key]=dict(label=label,scope=active_scope,period=end,period_kind=kind,topic=topic,
                                        display_unit='%',precision_example='0.00',measure='growth_from_year_open',
                                        base_period=f'{date.fromisoformat(end).year-1}-12-31',
                                        anchor_sources=sorted({f['source'] for f in known if f['period']==before}))
                                    bound_here = True
                        if not bound_here:
                            remember(label,'ratio_or_change_not_bound')
                    elif re.search(r'(?:金额|余额|总额|分别)[为是]|分别',tail):
                        remember(label,'stated_quantity_not_bound')
                    else:
                        excluded[label] = 'mention_without_current_amount'
                    continue
                if match.start() not in collective and not VALUE_LINK.fullmatch(tail[:money[0].start()]):
                    remember(label,'ratio_or_change_not_bound' if re.search('较|同比|增加|减少|下降|增幅|降幅|变动额',tail[:money[0].start()])
                             else 'amount_definition_not_bound')
                    continue
                if re.search(r'(?:受限|受限制|质押|抵押|逾期|已到期|新增|境外|其中的|平均)$',phrase[:match.start()]):
                    remember(label,'narrower_measure')
                    continue
                series = money if '分别' in tail[:money[0].start()] else money[:1]
                proofs = []
                for f in history[label]:
                    if (f.get('issuer',builder.facts.issuer)!=builder.facts.issuer or not f.get('scope')
                            or active_scope and f['scope']!=active_scope or not f.get('topic') or f.get('axis')
                            or not f.get('unique_column',True) or f.get('unit') not in UNIT_SCALE
                            or active_dates and (f['period'],f['period_kind']) not in active_dates):
                        continue
                    if any(amount(shown(f,m[2],m[1]))==amount(m[1]) for m in series):
                        proofs.append(f)
                windows = active_dates or sorted({(f['period'],f['period_kind']) for f in proofs})
                if not windows:
                    if series_heading and len(series)>1 and clause_index+1<len(pieces):
                        from .direct_narrative_series import has_dated_rolling_amount
                        if has_dated_rolling_amount(builder.facts.statement_series,phrase,compact(pieces[clause_index+1][0]),names,label,active_scope):
                            continue
                    remember(label,'reporting_period_not_bound')
                    continue
                for before,kind in windows:
                    if before not in due:
                        continue
                    historical = [f for f in proofs if (f['period'],f['period_kind'])==(before,kind)]
                    subject = active_scope
                    if not subject:
                        possible = {f['scope'] for f in historical}
                        if not possible and issuer:
                            # This is a separate, explicitly scoped current-period
                            # statement. The untouched historical amount is not relabeled.
                            possible = {f['scope'] for f in builder.facts.by_key[label]
                                        if f['topic'] in PRIMARY_TOPICS and (f['scope'],before) in builder.pairs and
                                        builder.facts.bound(f,f['scope'],builder.pairs[f['scope'],before],kind)}
                        if len(possible)==1:
                            subject = possible.pop()
                    target = builder.pairs.get((subject,before))
                    if not subject or not target or target==before:
                        remember(label,'issuer_scope_not_bound')
                        continue
                    topics = {f['topic'] for f in historical if f['scope']==subject}
                    if not topics:
                        candidates = [f for f in builder.facts.by_key[label] if builder.facts.bound(f,subject,target,kind)]
                        topics = {f['topic'] for f in candidates}
                        if not topics <= PRIMARY_TOPICS:
                            topics = set()
                    if len(topics)!=1:
                        remember(label,'accounting_topic_not_bound')
                        continue
                    topic = topics.pop()
                    sample = series[-1]
                    key = (label,subject,target,kind,topic)
                    position = slots.setdefault(key,dict(label=label,scope=subject,period=target,period_kind=kind,
                                                          topic=topic,display_unit=sample[2],precision_example=sample[1],
                                                          anchor_sources=[]))
                    position['anchor_sources'].extend(f['source'] for f in historical if f['scope']==subject)
                    last_amount=position if len(found)==1 else None
    return list(slots.values()),set(question_contexts),excluded,comparison_issues,question_contexts


def field_lookup(index, slot):
    binding,gap=_field_lookup(index,slot)
    if binding and binding.get('topic') in ('其他应付款','长期应付款') and binding.get('period_kind')=='point':
        from .direct_payable_classification_bridges import cited_receipts
        refs=cited_receipts(getattr(index,'component_shares',None),binding['period'],binding['sources'])
        if refs:
            binding['statement_refs']=sorted(refs|set(binding.get('statement_refs',())))
    return binding,gap


def _field_lookup(index, slot):
    if 'comparison' in slot:
        return comparisons.lookup(index,slot)
    label,scope,end,kind,topic = (slot[k] for k in ('label','scope','period','period_kind','topic'))
    if 'series_proof' in slot:
        found=index.statement_series.formal_current(label,scope,end,kind,topic)
    else:
        found=current_candidates(index,label,scope,end,kind,topic)
    from .direct_note_period_limits import column_definition,dated_candidates,field_text
    found,limited=dated_candidates(index,found,end)
    refs = sorted({f['source'] for f in found})
    if not found:
        from .direct_primary_income_members import narrative_binding
        primary=narrative_binding(index,slot)
        if primary:
            return primary,None
    if limited and not found:
        affected=slot.get('denominator_label')
        measure='及其占'+affected+'的比例' if affected else '及其较年初变动' if slot.get('measure') else ''
        reported='、'.join(sorted({field_text(f) for f in limited}))
        dates='；'.join(sorted({column_definition(f) for f in limited}))
        text=f'附注列示{reported}，并列明{dates}。{dated(end,kind)}的{label}{measure}待核实。'
        return None,dict(**slot,reason='note_calendar_unverified',disclosure=text,
                         evidence=sorted({*slot['anchor_sources'],TARGET,*(r for f in limited for r in f.refs)}))
    if slot.get('measure')=='share':
        denominator=slot['denominator']
        denom_topic='balance' if denominator in BALANCE_TOTALS.values() else topic
        bottom=(index.statement_series.formal_current(denominator,scope,end,kind,denom_topic) if 'series_proof' in slot
                else current_candidates(index,denominator,scope,end,kind,denom_topic))
        bottom,limited_bottom=dated_candidates(index,bottom,end)
        numerator={numeric(f) for f in found}
        divisor={numeric(f) for f in bottom}
        den_refs={f['source'] for f in bottom}
        if len(numerator)==len(divisor)==1 and next(iter(divisor))>0:
            places=max(0,-amount(slot['precision_example']).as_tuple().exponent)
            value=format((next(iter(numerator))*100/next(iter(divisor))).quantize(
                Decimal(1).scaleb(-places),rounding=ROUND_HALF_UP),'f')
            binding=dict(**slot,unit='%',value=value,sources=sorted(set(refs)|den_refs),
                         operand_sources=[refs,sorted(den_refs)])
            if 'series_proof' in slot:
                binding['statement_refs']=sorted({r for f in [*found,*bottom] for r in f['issuer_statement_evidence']})
            return binding,None
        missing=[s for s,v in ((label,numerator),(slot['denominator_label'],divisor)) if len(v)!=1]
        if len(divisor)==1 and next(iter(divisor))<=0:
            missing.append(slot['denominator_label'])
        trace=[*refs,*sorted(den_refs),*(r for f in limited_bottom for r in f.refs),*evidence_positions(index,scope,end,kind,denom_topic),*slot['anchor_sources'],TARGET]
        return None,dict(**slot,reason='same_period_ratio_inputs_unverified',missing_fields=missing,
                         evidence=list(dict.fromkeys(trace)))
    if slot.get('measure')=='growth_from_year_open':
        base=slot['base_period']
        prior=current_candidates(index,label,scope,base,kind,topic)
        values={numeric(f) for f in found}
        bases={numeric(f) for f in prior}
        refs=sorted({f['source'] for f in [*found,*prior]})
        if len(values)==len(bases)==1 and next(iter(bases))>0:
            initial=next(iter(bases))
            percent=(next(iter(values))-initial)*100/initial
            return dict(**slot,unit='%',value=format(percent,'.2f'),sources=refs,
                        operand_sources=[sorted({f['source'] for f in fs}) for fs in (found,prior)]),None
        missing=[]
        for day,amounts in [(end,values),(base,bases)]:
            if len(amounts)!=1 or day==base and next(iter(amounts))<=0:
                missing.append(day)
        trace=[*refs,*evidence_positions(index,scope,end,kind,topic),*slot['anchor_sources'],TARGET]
        return None,dict(**slot,reason='growth_inputs_unverified',missing_periods=missing,
                         evidence=list(dict.fromkeys(trace)))
    if len({numeric(f) for f in found})==1:
        fact = found[0]
        # Preserve the old paragraph's unit and precision without discarding
        # significant digits from the current source.
        unit = slot['display_unit']
        number = numeric(fact)/UNIT_SCALE[unit]
        places = max(0,-amount(slot['precision_example']).as_tuple().exponent,
                     -number.normalize().as_tuple().exponent)
        binding=dict(**slot,unit=unit,value=format(number,f'.{places}f'),sources=refs)
        if 'series_proof' in slot:
            binding['statement_refs']=sorted({r for f in found for r in f['issuer_statement_evidence']})
        return binding,None
    reason = 'conflicting_current_sources' if found else 'current_field_unverified'
    evidence = refs or sorted(index.section_headings.get((label,topic,scope,end,kind),())) or index.empty.get((label,topic,scope,end,kind),[]) or evidence_positions(index,scope,end,kind,topic)
    return None,dict(**slot,reason=reason,evidence=list(dict.fromkeys([*evidence,*slot['anchor_sources'],TARGET])))


def disclosure_text(bindings,gaps):
    sentences=[]
    for b in bindings:
        if 'comparison' in b:
            sentences.append(comparisons.sentence(b))
            continue
        measure={'share':'占'+b.get('denominator_label','')+'比例','growth_from_year_open':'较年初增幅'}.get(b.get('measure'),'')
        sentences.append(f'{dated(b["period"],b["period_kind"])}，{SCOPE[b["scope"]]}{b["label"]}{measure}为{b["value"]}{b["unit"]}。')
    for g in gaps:
        if g.get('reason')=='note_calendar_unverified':
            sentences.append(g['disclosure'])
            continue
        if 'comparison' in g:
            sentences.append(comparisons.sentence(g))
            continue
        if g.get('measure')=='share':
            missing='、'.join(g['missing_fields'])
            sentences.append(f'{dated(g["period"],g["period_kind"])}，{SCOPE[g["scope"]]}{g["label"]}占{g["denominator_label"]}比例待核实（需核对同期{missing}的同口径金额）。')
            continue
        if g.get('measure')=='growth_from_year_open':
            missing='、'.join(g['missing_periods'])
            sentences.append(f'{dated(g["period"],g["period_kind"])}，{SCOPE[g["scope"]]}{g["label"]}较年初增幅待核实（需核对{missing}的同口径余额）。')
            continue
        cause = '来源金额不一致' if g['reason']=='conflicting_current_sources' else '现有材料未能核实该项金额'
        sentences.append(f'{dated(g["period"],g["period_kind"])}，{SCOPE[g["scope"]]}{g["label"]}待核实（{cause}）。')
    return ''.join(sentences)


def discover(self,block):
    """Preserve the historical paragraph selection used by the direct-authoring contract."""
    from .direct_obligations import shown
    old=block['text']
    if not old or len(old)<8 or not re.search(r'[。；，,]|(?:余额|金额)为',old):
        return
    matched=list(dict.fromkeys(self.facts.mentions.findall(compact(old)))) if self.facts.mentions else []
    if not matched:
        return
    scope_info=scopes(old)
    scope=next(iter(scope_info)) if len(scope_info)==1 else None
    dates=periods(old)
    relative=bool(re.search(r'报告期(?:内|各期|末)|最近[一二三四五]+年(?:及|又|和)一期|最近一期(?:末)?',old))
    if not dates and not relative:
        return
    if re.search(r'担保人|担保方|被担保人|子公司|关联方',old) and not scope:
        return
    amounts=list(re.finditer(r'([-−]?\d[\d,，]*(?:\.\d+)?)\s*(亿元|万元|千元|元)',old))
    history=[f for k in matched for f in self.historical[k] if
             any(amount(shown(f,m[2],m[1]))==amount(m[1]) for m in amounts)
             and not (scope and f['scope']!=scope)]
    if not scope and len({f['scope'] for f in history})==1:
        scope=history[0]['scope']
    if not dates:
        dates=list({(f['period'],f['period_kind'],'') for f in history if f['scope']==scope})
    if not dates:
        return
    candidates=[(end,kind,self.pairs.get((scope,end))) for end,kind,_ in dates]
    changes=[(end,kind,new) for end,kind,new in candidates if new and end!=new]
    if not changes and scope is None:
        changes=[(end,kind,n) for end,kind,_ in dates for (_,o),n in self.pairs.items() if o==end and n!=end]
    if not changes:
        return
    relevant=[f for k in matched for f in self.facts.by_key[k] if f['issuer']==self.facts.issuer and
              (scope is None or f['scope']==scope) and any(f['period']==new and f['period_kind']==kind for _,kind,new in changes)]
    if not relevant:
        return
    return changes, history, scope


def controlled_replacement(builder,old,scope,changes,matched,facts):
    from collections import defaultdict
    from .direct_source_facts import DATE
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
    return controlled


def current_context(builder, old, unresolved, discovery, anchor):
    """Prepare a separate, explicitly scoped statement for a reviewable business location.

    The author must judge whether the supplemental statement belongs there. Its
    value, caption, period and subject are checked again against the host index.
    """
    if not discovery:
        return [],set(unresolved)
    changes,history,declared = discovery
    results,retained = [],set(unresolved)
    for label,reason in sorted(unresolved):
        if reason in ('mixed_issuer_and_third_party','section_entity_not_bound','narrower_measure','ratio_or_change_not_bound','historical_series_not_reconciled'):
            continue
        clauses=[compact(p[0]) for p in CLAUSES.finditer(old) if label in compact(p[0])]
        if not any(('发行人' in c or '本公司' in c or '本集团' in c or '公司' in c and not THIRD_PARTY.search(c)
                    or scopes(c)) and not CONDITIONAL.search(c) and not THIRD_PARTY.search(c) for c in clauses):
            continue
        found = [f for f in builder.facts.by_key[label] if f['topic'] in PRIMARY_TOPICS and
                 any(builder.facts.bound(f,f['scope'],end,kind) and builder.pairs.get((f['scope'],before))==end
                     for before,kind,end in changes)]
        explicit = set().union(*(scopes(c) for c in clauses))
        if len(explicit)==1:
            found=[f for f in found if f['scope'] in explicit]
        # An independently dated, explicitly scoped financial statement is
        # valuable context even when a prior ratio or change cannot be repeated.
        targets={(f['scope'],f['period'],f['period_kind'],f['topic']) for f in found}
        if len(targets)!=1:
            continue
        subject,end,kind,topic=targets.pop()
        slot=dict(label=label,scope=subject,period=end,period_kind=kind,topic=topic,display_unit=found[0]['unit'],
                  precision_example=found[0]['value'],anchor_sources=[anchor])
        if slot not in results:
            results.append(slot)
        retained.discard((label,reason))
    return results,retained


def build(builder, block, context):
    old = block['text']
    from . import direct_financial_ratio_schedules
    remaining=direct_financial_ratio_schedules.bind_narrative(builder,block,old)
    if not old or len(old)<8 or not re.search(r'[。；，,]|(?:余额|金额)为',old):
        return
    dates = periods(old)
    if not dates and not RELATIVE.search(old):
        return
    if not hasattr(builder,'narrative_names'):
        keys = set(builder.facts.by_key)|set(builder.historical)|set(builder.statement_history)
        keys.update(alias for alias,total in BALANCE_TOTALS.items() if total in keys)
        from .direct_source_facts import TOTALS
        names = sorted((k for k in keys if len(re.findall(r'[\u3400-\u9fff]',k))>=2 and k not in TOTALS),key=lambda k:(-len(k),k))
        builder.narrative_names = re.compile('|'.join(map(re.escape,names))) if names else None
        rejected=set(getattr(builder,'excluded_statement_refs',{}))
        rejected.update(alias for alias,total in BALANCE_TOTALS.items() if total in rejected)
        series_names=sorted(set(names)|rejected,key=lambda k:(-len(k),k))
        builder.series_names=re.compile('|'.join(map(re.escape,series_names))) if series_names else None
    names=builder.narrative_names
    if RELATIVE.search(old) and old.count('分别')>=2 and builder.series_names:
        from .direct_narrative_series import parse
        parts=[compact(p[0]) for p in CLAUSES.finditer(old)]
        if any(parse(a,b,builder.series_names,builder.facts.issuer) for a,b in zip(parts,parts[1:])):
            names=builder.series_names
    if not names:
        return
    # “两年及一期” is newly supported only for the paired series syntax.
    # Keep unrelated paragraphs on the predecessor's discovery conditions.
    old_relative=re.search(r'报告期(?:内|各期|末)|最近[一二三四五]+年(?:及|又|和)一期|最近一期(?:末)?',old)
    if not dates and not old_relative:
        from .direct_narrative_series import parse
        parts=[compact(p[0]) for p in CLAUSES.finditer(old)]
        if not any(parse(a,b,names,builder.facts.issuer) for a,b in zip(parts,parts[1:])):
            return
    matched = list(dict.fromkeys(names.findall(compact(old))))
    if not matched:
        return
    due = {before for (_,before),end in builder.pairs.items() if before!=end}
    if not due:
        return
    if dates and not any(d in due for d,_,_ in dates) and not (RELATIVE.search(old) and old.count('分别')>=2):
        from .direct_historical_share_conflict import bind_rolling_sentences
        bind_rolling_sentences(builder,block,remaining,names)
        return
    loc = f'docx/p/{block["index"]}'
    entity_section=block.get('entity_section')
    issuer=builder.facts.issuer
    head_sentence=re.split('[。；;！？]',old,maxsplit=1)[0]
    component=(builder.facts.component_shares.prove(loc) if not entity_section or entity_section['name']==issuer
               or issuer_named(head_sentence,issuer) else None)
    if component:
        builder.add('ready','narrative',loc,old,'current_note_component_share',refs=component['evidence'],
                    new=component['text'],op='insert_after',extra=dict(issuer=builder.facts.issuer,
                    component_share=builder.facts.component_shares.summary(component),fact_bindings=[],note_calendar_limited=component['note_calendar_limited'],
                    documentary_gaps=component['gaps'],suggested_insert=component['text'],
                    **({'carrying_value_cells':component['carrying_value_cells']} if component.get('carrying_value_cells') else {})))
        for gap in component['gaps']:
            builder.limits.append(dict(location=loc,obligation_id=builder.obligations[-1]['id'],**gap))
        remaining=component['remaining']
    if '流动资产' in remaining and ('扣除' in remaining or '剔除' in remaining):
        from .direct_restricted_assets import disclose_uncertain_deduction,prove
        restriction=prove(builder.facts.component_shares,remaining,loc,entity_section)
        if restriction:
            if not disclose_uncertain_deduction(builder,loc,restriction):
                builder.add('ready','narrative',loc,old,'current_restricted_asset_deduction',refs=restriction['evidence'],
                            new=restriction['text'],op='insert_after',extra=dict(issuer=issuer,fact_bindings=[],documentary_gaps=[],
                            suggested_insert=restriction['text'],restricted_assets={k:restriction[k] for k in ('period','before','values')}))
            remaining=restriction['remaining']
    if '长期应付款' in remaining and '融资租赁' in remaining:
        from .direct_payable_components import prove as prove_payable
        payable=prove_payable(builder.facts.component_shares,remaining,loc)
        if payable:
            builder.add('ready','narrative',loc,old,'current_payable_note_component',refs=payable['evidence'],
                        new=payable['text'],op='insert_after',extra=dict(issuer=issuer,fact_bindings=[],
                        suggested_insert=payable['text'],documentary_gaps=payable['gaps'],
                        note_calendar_limited=payable['note_calendar_limited'],payable_component={k:payable[k] for k in ('period','base_period','before')}))
            for gap in payable['gaps']:
                builder.limits.append(dict(location=loc,obligation_id=builder.obligations[-1]['id'],**gap))
            remaining=payable['remaining']
    concentration_pending=False
    if '应收账款' in remaining:
        from . import direct_receivable_concentration as ranked
        concentration=ranked.prove(builder.facts.component_shares,remaining,loc,entity_section) if ranked.RANK.search(remaining) else None
        if concentration:
            builder.add('ready','narrative',loc,old,'current_receivable_concentration',refs=concentration['evidence'],
                        new=concentration['text'],op='insert_after',extra=dict(issuer=issuer,fact_bindings=[],documentary_gaps=[],
                        suggested_insert=concentration['text'],note_calendar_limited=concentration['note_calendar_limited'],
                        receivable_concentration={k:concentration[k] for k in ('period','before','amount','share')}))
            remaining=concentration['remaining']
        elif ranked.RANK.search(remaining):
            remaining,concentration_pending=ranked.isolate_unproved(remaining)
    anchor = f'{builder.data["baseline_path"]}#{loc}'
    scope_refs = []
    scope = None
    if builder.document_scope:
        scope = builder.document_scope['scope']
        scope_refs.append(builder.document_scope['source'])
    history = {label:[*builder.facts.by_key[label],*builder.statement_history[label],*builder.historical[label]] for label in matched}
    discovery = discover(builder,block)
    from . import direct_other_receivable_disclosures
    remaining=direct_other_receivable_disclosures.bind(builder,block,remaining)
    from . import direct_income_series
    remaining=direct_income_series.bind(builder,block,remaining,scope,names)
    from . import direct_historical_share_conflict
    remaining=direct_historical_share_conflict.bind(builder,block,remaining,names,scope)
    from . import direct_narrative_aggregate as aggregate
    remaining=aggregate.without_nonactual_shares(builder.facts.component_shares,block,remaining,names)
    slots,unbound,excluded,comparison_issues,question_contexts = _positions(builder,remaining,history,scope,due,context,names,entity_section)
    aggregate.bind(builder,block,scope,names,unbound,context,entity_section)
    if not discovery:
        # A newly located missing amount still needs a labeled monetary position
        # and a historical source. A keyword alone cannot create a new judgment.
        slots = [slot for slot in slots if slot['anchor_sources']]
        comparative={(label,why) for label,why in unbound if why in ('historical_series_not_reconciled','section_entity_not_bound') or
                     why=='ratio_or_change_not_bound' and any(
                         f.get('issuer',builder.facts.issuer)==builder.facts.issuer and f['period'] in due for f in history[label])}
        excluded={key:entry for key,entry in excluded.items() if isinstance(entry,dict)}
        if not slots and not comparative and not excluded and not comparison_issues and not concentration_pending:
            return
        unbound=comparative
    bindings,gaps = [],[]
    for slot in slots:
        slot['anchor_sources'] = sorted({anchor,*scope_refs,*slot['anchor_sources']})
        binding,gap = field_lookup(builder.facts,slot)
        if binding:
            bindings.append(binding)
        else:
            gaps.append(gap)
    if bindings or gaps:
        text = disclosure_text(bindings,gaps)
        refs = {anchor,TARGET,*(r for b in bindings for r in [*b['sources'],*b['anchor_sources'],*b.get('statement_refs',[])]),*(r for g in gaps for r in g['evidence'])}
        builder.add('ready','narrative',loc,old,'current_facts_at_historical_anchor',refs=sorted(refs),rules=builder.rules(matched),
                    new=text,op='insert_after',extra=dict(issuer=builder.facts.issuer,fact_bindings=bindings,
                    documentary_gaps=gaps,suggested_insert=text))
        for gap in gaps:
            builder.limits.append(dict(location=loc,obligation_id=builder.obligations[-1]['id'],**gap))
    choices,unbound=current_context(builder,old,unbound,discovery,anchor)
    if concentration_pending:
        unbound.add(('前五名客户应收账款余额及其占账面余额的比例','ranked_receivable_not_reconciled'))
    if choices:
        proved,pending=[],[]
        for choice in choices:
            binding,gap=field_lookup(builder.facts,choice)
            (proved if binding else pending).append(binding or gap)
        text=disclosure_text(proved,pending)
        physical=sorted({s for b in proved for s in b['sources']})
        facts=[builder.facts.by_source[r] for r in physical]
        changes,history_refs,source_scope=discovery
        controlled=controlled_replacement(builder,old,source_scope,changes,[s['label'] for s in choices],facts) if not pending and not slots else None
        actions=(['replace'] if controlled else [])+['insert_after','unresolved']
        builder.add('review','narrative',loc,old,'current_statement_context_requires_judgment',
                    refs=[anchor,TARGET,*(r for g in pending for r in g['evidence'])],facts=facts,
                    rules=builder.rules([s['label'] for s in choices]),allowed=actions,
                    extra=dict(issuer=builder.facts.issuer,fact_bindings=proved,documentary_gaps=pending,
                               suggested_insert=text,suggested_replace=controlled,context=context[-2:]))
    if unbound or comparison_issues:
        from .direct_narrative_review import questions
        reasons=defaultdict(set)
        for label,why in sorted(unbound|{(i['label'],'ratio_or_change_not_bound') for i in comparison_issues}):
            reasons[label].add(why)
        fields={label:next(iter(values)) if len(values)==1 else sorted(values) for label,values in reasons.items()}
        labels = sorted(fields)
        basis_refs=sorted({r for label in labels for r in getattr(builder,'excluded_statement_refs',{}).get(BALANCE_TOTALS.get(label,label),())})
        review=questions(builder,block,unbound,scope,comparison_issues,question_contexts)
        decision=dict(labels=labels,scope=scope,unbound_fields=fields,context=context[-2:])
        if review:
            decision.update(business_questions=review,suggested_retain=''.join(q['disclosure'] for q in review))
            decision['prepared_disclosures_at_anchor']=[
                dict(obligation_id=op['obligation_id'],text=op['new'],evidence=op['evidence'])
                for op in builder.operations if op['location']==loc and op['kind']=='insert_after']
        review_refs=sorted({ref for q in review for ref in q['evidence']})
        comparison_refs={r for issue in comparison_issues for r in issue['evidence']}
        facts_by_ref={f['source']:f for k in labels for f in builder.facts.by_key[k] if f['issuer']==builder.facts.issuer and
                      (f['source'] in comparison_refs or k in fields and (not scope or f['scope']==scope)
                       and f['period'] in builder.targets.get(f['scope'],()))}
        # A question may cite a denominator under its formal account name, e.g.
        # 流动资产合计. Preserve the numeric witness behind that exact locator on the wire.
        for ref in review_refs:
            fact=builder.facts.by_source.get(ref)
            if fact and fact['issuer']==builder.facts.issuer and (not scope or fact['scope']==scope):
                facts_by_ref[ref]=fact
        builder.add('review','narrative',loc,old,'narrative_business_binding_unverified',refs=[anchor,TARGET,*scope_refs,*basis_refs,*review_refs],
                    facts=list(facts_by_ref.values()),
                    rules=builder.rules(labels),allowed=['retain','unresolved'] if review else ['unresolved'],extra=decision)
        for label,reason in sorted(unbound):
            matching=[q for q in review if q['label']==label and q['reason']==reason and not q.get('comparison')]
            if not matching:
                matching=[dict(evidence=[anchor,TARGET,*basis_refs],periods=sorted({
                    n for (s,o),n in builder.pairs.items() if o in due and (not scope or s==scope)}))]
            for q in matching:
                builder.limits.append(dict(location=loc,obligation_id=builder.obligations[-1]['id'],label=label,
                                           reason=reason,evidence=q['evidence'],required_periods=q['periods']))
        for issue in comparison_issues:
            builder.limits.append(dict(location=loc,obligation_id=builder.obligations[-1]['id'],label=issue['label'],
                    reason='ratio_or_change_not_bound',evidence=sorted({anchor,TARGET,*issue['evidence']}),
                    required_periods=[issue['period']],comparison=issue))
    if excluded:
        history_refs=sorted({r for entry in excluded.values() if isinstance(entry,dict) for r in entry['sources']})
        builder.add('unchanged','narrative_scope_exclusion',loc,old,'historical_scope_exclusion',
                    refs=[anchor,TARGET,*history_refs],new=old,extra=dict(excluded_fields=excluded))


def verifies(group,op,text,index):
    if group.get('reason')=='current_other_receivable_detail':
        from . import direct_other_receivable_disclosures
        return direct_other_receivable_disclosures.verifies(index,group,op,text)
    if group.get('reason')=='current_payable_note_component':
        from .direct_payable_components import verifies as verify_payable
        return bool(group.get('issuer')==index.issuer and verify_payable(index,group,op,text))
    if group.get('reason')=='current_income_series':
        from . import direct_income_series
        return direct_income_series.verifies(index,group,op,text)
    if group.get('reason')=='current_receivable_concentration':
        from .direct_receivable_concentration import verifies as verify_concentration
        return verify_concentration(index,group,op,text)
    if group.get('reason')=='current_restricted_asset_deduction':
        from .direct_restricted_assets import verifies as verify_restriction
        return bool(group.get('issuer')==index.issuer and verify_restriction(index,group,op,text))
    if group.get('reason')=='current_statement_aggregate_shares':
        from . import direct_narrative_aggregate as aggregate
        return aggregate.verifies(group,op,text,index)
    if group.get('reason')=='current_note_component_share':
        return bool(group.get('issuer')==index.issuer and hasattr(index,'component_shares') and
                    index.component_shares.verifies(group,op,text))
    if (op.get('kind') not in ('insert_after','replace') or not group.get('suggested_insert') or op.get('new')!=text
            or group.get('issuer')!=index.issuer or not set(op.get('evidence',()))<=set(group['evidence'])):
        return False
    refs = set(op['evidence'])
    bindings, gaps = [],[]
    for entry in [*group['fact_bindings'],*group['documentary_gaps']]:
        slot = {k:entry[k] for k in ('label','scope','period','period_kind','topic','display_unit','precision_example','anchor_sources')}
        if 'comparison' in entry:
            slot['comparison']=entry['comparison']
            if not comparisons.verifies_history(index,slot):
                return False
        if 'series_proof' in entry:
            proof=entry['series_proof']
            if (not hasattr(index,'statement_series') or
                    index.statement_series.reconcile(proof['spec'],proof['scope_constraint'],proof['measure'])!=proof):
                return False
            slot['series_proof']=proof
        if entry.get('measure')=='growth_from_year_open':
            slot.update(measure=entry['measure'],base_period=entry['base_period'])
        if entry.get('measure')=='share':
            slot.update(measure=entry['measure'],denominator=entry['denominator'],denominator_label=entry['denominator_label'])
        binding,gap = field_lookup(index,slot)
        if binding:
            if (not refs.intersection(binding['sources']) or not set(binding['anchor_sources'])<=refs or
                not set(binding.get('statement_refs',()))<=refs or
                not all(refs.intersection(operand) for operand in binding.get('operand_sources',[]))):
                return False
            bindings.append(binding)
        else:
            if not set(gap['evidence'])<=refs:
                return False
            gaps.append(gap)
    expected=group.get('suggested_replace') if op['kind']=='replace' else disclosure_text(bindings,gaps)
    return (bool(bindings or gaps) and bindings==group['fact_bindings'] and gaps==group['documentary_gaps']
            and bool(expected) and text==expected)
