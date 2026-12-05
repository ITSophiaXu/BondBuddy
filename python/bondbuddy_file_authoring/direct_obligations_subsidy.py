"""Use the job's applicable disclosure knowledge and source-proved local subsidies."""
import re
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP

from .direct_source_facts import SCOPE_LABEL, SUBJECT_COLUMNS, UNIT_SCALE, amount, basis_heading, compact, headers, scopes
from .direct_obligations_narrative import SCOPE, TARGET, dated, evidence_positions, numeric


LOCAL = re.compile(r'地方(?:政府|财政)(?:的)?(?:财政)?(?:补贴|补助)|(?:省|市|县|区)(?:人民政府|财政局)(?:拨付的|的|拨付)?(?:补贴|补助)')
NATURE = re.compile(r'地方国有(?:独资|控股)?企业|(?:实际控制人|最终控制人|控股股东)(?:为|系|是|[:：]).{0,35}(?:市|区|县|省)(?:人民政府|国有资产监督管理委员会|国资委|财政局)')
BUSINESS = re.compile(r'市政基础设施建设|城市基础设施建设|土地开发整理|公益性住房建设')
RISK = re.compile(r'风险|不确定|可持续|持续性|盈利依赖|依赖程度')
SUBSIDY = re.compile(r'(?:政府|财政)(?:性)?(?:补贴|补助)|地方(?:政府|财政)(?:扶持|补贴|补助)')
PROFIT_CONTEXT = re.compile(r'净利润|营业外收入|其他收益|利润构成')
EXTERNAL=re.compile(r'有限责任公司|有限公司|股份公司|集团公司|合伙企业|担保人|担保方|子公司|关联方|被投资单位|交易对手')
ISSUER_SUBJECT=re.compile(r'发行人|本公司|本集团')
INSTRUCTION=re.compile(r'应当披露|应披露|若|假设|如(?:果|属于)|拟(?:为|开展|从事)')
NEGATED=re.compile(r'(?:非|不(?:是|属(?:于)?|为|含|涉及|包括|开展|从事|经营)|未(?:开展|从事|经营|涉及))')
NON_LOCAL_NATURE=re.compile(r'(?:属于|为|系|是)(?:一家)?(?:民营企业|民营公司|民企|私营企业|中央(?:国有)?企业|央企|非国有企业)|'
                            r'(?:不属于|非|并非|不是)(?:地方)?国有(?:控股|独资)?企业|实际控制人(?:为|系|是)自然人')


def historical_profit(index,scope,end):
    """Read only unchanged reporting periods from the issuer's actual income statement."""
    from .direct_component_note import AmbiguousNote
    from .direct_income_formulas import historic_proof
    from .direct_financial_ratio_schedules import attached_basis, schedule_context
    from .direct_note_schedule_rollforward import header_basis_safe

    series=index.statement_series
    if series.pairs.get((scope,end))!=end:
        return []
    sources=index.component_shares
    records=[]
    for fact in series.original.get('净利润',()):
        if fact['topic']!='income' or not index.bound(fact,scope,end,'flow'):
            continue
        n,r,physical=map(int,fact['source'].rsplit('/',3)[1:])
        block=sources.blocks[n]
        section=block.get('entity_section')
        if section and section['name']!=index.issuer:
            continue
        nearby=[*schedule_context(sources,block),*attached_basis(sources,block)]
        columns=[i for i,p in enumerate(block['source_coords'][r]) if p==physical]
        if len(columns)!=1:
            continue
        c=columns[0]
        layout=headers(block['rows'],dict(issuer=index.issuer,scope=scope,unit=fact['unit'],stamp=None))
        if not layout or c not in layout[2]:
            continue
        top,first,_,_=layout
        heads=block['rows'][top:first]
        column_headers=[[h[c]] for h in heads if c<len(h)]
        if (len(column_headers)!=len(heads) or not header_basis_safe([*column_headers,*[[s] for _,s in nearby]],
                                                                    index.issuer,scope,fact['unit'])):
            continue
        try:
            refs=historic_proof(sources,fact,'净利润','flow')
        except AmbiguousNote:
            continue
        owners=[(h,i) for h,row in enumerate(heads,top) if not basis_heading(row) for i,title in enumerate(row)
                if compact(title).rstrip(':') in SUBJECT_COLUMNS]
        allowed=True
        for h,i in owners:
            row=block['rows'][r]
            declaration=compact(row[i]) if i<len(row) else ''
            remaining=declaration.removeprefix(index.issuer).strip('()')
            if declaration!=index.issuer and not (SCOPE_LABEL.fullmatch(remaining) and scopes(remaining)=={scope}):
                allowed=False
                break
            refs.update((sources.cell(block,h,i),sources.cell(block,r,i)))
        if not allowed or None in refs:
            continue
        if section:
            refs.add(sources.para(section['index']))
        refs.update(sources.cell(block,h,j) for h in range(top+1,first) if basis_heading(block['rows'][h]) for j in (0,c))
        if None in refs:
            continue
        refs.update(sources.para(pos) for pos,_ in nearby)
        records.append((fact,refs))
    return records


CENT=Decimal('0.01')


def rounded_yuan(fact):
    return numeric(fact).quantize(CENT,rounding=ROUND_HALF_UP)


def display_step(fact):
    digits=Decimal(fact['value']).as_tuple().exponent
    return max(CENT,Decimal(1).scaleb(digits)*UNIT_SCALE[fact['unit']]).normalize()


def profit_evidence(index,scope,end):
    fresh=[f for f in index.by_key.get('净利润',()) if index.bound(f,scope,end,'flow') and f['topic']=='income'
           and not f.get('axis')]
    earlier=historical_profit(index,scope,end)
    facts=[*fresh,*(f for f,_ in earlier)]
    cells=sorted({f['source'] for f in facts})
    basis=sorted(({ref for _,proof in earlier for ref in proof} |
                  {ref for f in fresh for ref in f.get('column_basis_sources',())})-set(cells))
    summary=dict(value=None,display=None,cells=cells,basis=basis,uncertainty=0,reason='current_field_unverified')
    if not facts:
        return summary
    best=min(facts,key=display_step)
    value=rounded_yuan(best)
    if any(value.quantize(display_step(f),rounding=ROUND_HALF_UP)!=rounded_yuan(f) for f in facts):
        return {**summary,'reason':'conflicting_current_sources'}
    display=Decimal(best['value'])
    if numeric(best)!=value:
        display=value/UNIT_SCALE[best['unit']]
    uncertainty=display_step(best)/2 if best not in fresh and display_step(best)>CENT else 0
    reason=None
    if value==0:
        reason='rounded_historical_zero' if uncertainty else 'net_profit_is_zero'
    return dict(value=value,display=format(display,'f')+best['unit'],cells=cells,basis=basis,
                uncertainty=uncertainty,reason=reason)


def period_fields(index,scope,end,anchor_refs):
    local = [f for f in index.by_source.values() if index.bound(f,scope,end,'flow') and not f.get('axis') and
             ((LOCAL.fullmatch(f['key']) and f['topic']=='income') or
              (LOCAL.fullmatch(f['topic']) and f['key'] in ('合计','总计')))]
    amounts={rounded_yuan(f) for f in local}
    numerator=next(iter(amounts)) if len(amounts)==1 else None
    local_refs=sorted({f['source'] for f in local})
    local_basis=sorted({ref for f in local for ref in f.get('column_basis_sources',())})
    local_reason=None if numerator is not None else ('conflicting_current_sources' if amounts else 'current_field_unverified')
    profit=profit_evidence(index,scope,end)
    denominator=profit['value']
    all_profit_refs=[*profit['cells'],*profit['basis']]
    max_places=None
    ratio_reason=None
    if numerator is not None and denominator and profit['uncertainty']:
        low=denominator-profit['uncertainty']
        high=denominator+profit['uncertainty']
        for places in (2,1,0):
            step=Decimal(1).scaleb(-places)
            if ((numerator*100/low).quantize(step,rounding=ROUND_HALF_UP)==
                    (numerator*100/high).quantize(step,rounding=ROUND_HALF_UP)):
                max_places=places
                break
        if max_places is None:
            ratio_reason='ratio_precision_insufficient'
    gaps=[]
    for label,reason,physical in [('地方政府补贴金额',local_reason,local_refs),('净利润',profit['reason'],all_profit_refs),
                                  ('补贴占净利润比例',ratio_reason,[*local_refs,*all_profit_refs])]:
        if not reason:
            continue
        if not physical:
            empty = [ref for (key,topic,s,d,k),positions in index.empty.items() if (s,d,k)==(scope,end,'flow')
                     and (LOCAL.fullmatch(key) if label=='地方政府补贴金额' else key=='净利润' and topic=='income')
                     for ref in positions]
            physical = empty or evidence_positions(index,scope,end,'flow','income')
        gaps.append(dict(label=label,scope=scope,period=end,period_kind='flow',reason=reason,
                         evidence=list(dict.fromkeys([*physical,*anchor_refs,TARGET]))))
    if gaps:
        partial=dict(period=end,sources=[])
        if numerator is not None:
            partial.update(amount_yuan=format(numerator.normalize(),'f'))
            partial['sources'].extend([*local_refs,*local_basis])
        if denominator is not None and profit['reason']!='net_profit_is_zero':
            partial.update(profit_display=profit['display'])
            partial['sources'].extend(all_profit_refs)
        if not partial['sources']:
            partial=None
        return None,gaps,partial
    return dict(period=end,amount_yuan=str(numerator),profit_yuan=str(denominator),
                share_percent=format((numerator*100/denominator).normalize(),'f'),max_share_places=max_places,
                numerator_sources=local_refs,denominator_sources=profit['cells'],
                basis_sources=sorted(set(local_basis+profit['basis']))),[],None


def gap_text(scope,gaps,partial):
    sentences = []
    for end in sorted({g['period'] for g in gaps}):
        fields = []
        known=next((x for x in partial if x['period']==end),None)
        if known and 'amount_yuan' in known:
            fields.append(f'地方政府补贴金额为{known["amount_yuan"]}元')
        if known and 'profit_display' in known:
            fields.append(f'同期净利润为{known["profit_display"]}')
        for g in gaps:
            if g['period']!=end:
                continue
            if g['reason']=='net_profit_is_zero':
                fields.append('同期净利润为零')
            elif g['reason'] in ('rounded_historical_zero','ratio_precision_insufficient'):
                fields.append('原稿列示精度不足以确定该比例')
            else:
                detail = '来源金额不一致' if g['reason']=='conflicting_current_sources' else '现有材料未能核实'
                fields.append(g['label']+detail)
        zero=any(g['period']==end and g['reason']=='net_profit_is_zero' for g in gaps)
        qualification='因分母为零无法计算' if zero else '无法核实'
        sentences.append(f'{dated(end,"flow")}，{SCOPE[scope]}{"、".join(fields)}，地方政府补贴占同期净利润的比例{qualification}。')
    return ''.join(sentences)


def issuer_assertions(blocks,issuer):
    """Keep local subjects until an explicit new subject or outline boundary."""
    retained=[]
    owner=None
    for b in blocks:
        if 'rows' in b or b.get('heading_level') is not None:
            owner=None
        if not b.get('text','').strip() or b.get('toc_entry'):
            continue
        section=(b.get('entity_section') or {}).get('name')
        if section and section!=issuer:
            owner=False
            continue
        owned=[]
        for sentence in re.split(r'[。；;！？!?]',compact(b['text']).replace(issuer,'发行人')):
            if not sentence:
                continue
            for clause in re.split('[，,]',sentence):
                if EXTERNAL.search(clause):
                    owner=False
                elif ISSUER_SUBJECT.search(clause):
                    owner=True
                if owner is True and not INSTRUCTION.search(sentence):
                    owned.append(clause)
        if owned:
            retained.append((b,owned,owner is True))
    return retained


def build(builder,blocks):
    rules=[k for k in builder.knowledge if LOCAL.search(k['text']) and '净利润' in k['text']
           and re.search(r'占比|占.{0,15}比例|比重',k['text'])]
    if not rules:
        return
    assertions=issuer_assertions(blocks,builder.facts.issuer)
    def evidence(pattern,*,anchor=False):
        return [p for p,clauses,ends_with_issuer in assertions if (not anchor or ends_with_issuer)
                and any(pattern.search(c) and not NEGATED.search(c) for c in clauses)]
    nature=evidence(NATURE)
    denied_business={match[0] for _,clauses,_ in assertions for c in clauses for match in BUSINESS.finditer(c)
                     if NEGATED.search(c[:match.start()])}
    business=[p for p,clauses,_ in assertions if any(not NEGATED.search(c) and match[0] not in denied_business
              for c in clauses for match in BUSINESS.finditer(c))]
    contrary=any(NON_LOCAL_NATURE.search(c) for _,clauses,_ in assertions for c in clauses)
    if not nature or not business or contrary:
        builder.limits.append(dict(source=rules[0]['source'],reason='local_subsidy_applicability_not_established'))
        return
    reference=lambda p:f'{builder.data["baseline_path"]}#docx/p/{p["index"]}'
    scope='consolidated' if builder.targets.get('consolidated') else 'parent'
    trigger_refs=[reference(nature[0]),reference(business[0]),*(r['source'] for r in rules)]
    from . import direct_other_income_composition
    direct_other_income_composition.build(builder,blocks,scope,rules,trigger_refs)
    from . import direct_subsidy_risk
    direct_subsidy_risk.build(builder,blocks,scope,rules,trigger_refs)
    related={p['index'] for p in evidence(SUBSIDY,anchor=True)}
    anchors=([p for p in evidence(RISK,anchor=True) if p['index'] in related] or evidence(LOCAL,anchor=True)
             or [p for p in evidence(PROFIT_CONTEXT,anchor=True) if p['index'] in related])
    if not anchors:
        anchors=evidence(re.compile('盈利能力|利润构成|财务风险'),anchor=True)
    if not anchors:
        builder.limits.append(dict(source=rules[0]['source'],reason='local_subsidy_disclosure_anchor_unidentified'))
        return
    anchor=anchors[0]
    refs=list(dict.fromkeys([*trigger_refs,reference(anchor)]))
    checked,gaps,partial=[],[],[]
    for end in sorted(builder.targets.get(scope,set())):
        calculation,missing,known = period_fields(builder.facts,scope,end,refs)
        if calculation:
            checked.append(calculation)
        gaps.extend(missing)
        if known:
            partial.append(known)
    loc=f'docx/p/{anchor["index"]}'
    if checked:
        financial_refs = [s for c in checked for s in [*c['numerator_sources'],*c['denominator_sources'],*c['basis_sources']]]
        builder.add('review','knowledge_disclosure',loc,anchor['text'],'local_subsidy_profit_composition',
                    refs=[*refs,*financial_refs],facts=[builder.facts.by_source[s] for s in financial_refs
                                                     if s in builder.facts.by_source],rules=rules,allowed=['insert_after','unresolved'],
                    extra={'scope':scope,'issuer':builder.facts.issuer,'calculations':checked,'required_periods':[item['period'] for item in checked],
                           'suggested_insert':disclosure_text(checked,scope),
                           'instruction':'逐期核对建议中地方政府补贴的金额及占同期净利润的比例，判断补贴持续性和盈利影响。'
                                         '若建议适当，在锚段后增加已核建议；如不能据材料认可该披露，选择 unresolved 说明。'})
    if gaps:
        text=gap_text(scope,gaps,partial)
        builder.add('ready','knowledge_disclosure_gap',loc,anchor['text'],'local_subsidy_evidence_missing',
                    refs=[*refs,*(r for g in gaps for r in g['evidence']),*(r for x in partial for r in x['sources'])],
                    rules=rules,op='insert_after',new=text,
                    extra=dict(scope=scope,issuer=builder.facts.issuer,anchor_sources=refs,documentary_gaps=gaps,
                               partial_subsidies=partial,required_periods=sorted({g['period'] for g in gaps})))
        for g in gaps:
            builder.limits.append(dict(location=loc,obligation_id=builder.obligations[-1]['id'],**g))


def verifies_gap(group,op,text,index):
    scope=group['scope']
    refs=set(op.get('evidence',()))
    if (group['issuer']!=index.issuer or op.get('kind')!='insert_after' or text!=op.get('new') or
            not refs<=set(group['evidence']) or not set(group['anchor_sources'])<=refs):
        return False
    gaps,partial=[],[]
    for end in group['required_periods']:
        _,period_gaps,known=period_fields(index,scope,end,group['anchor_sources'])
        gaps.extend(period_gaps)
        if known:
            partial.append(known)
    return (bool(gaps) and group['documentary_gaps']==gaps and all(set(g['evidence'])<=refs for g in gaps)
            and group['partial_subsidies']==partial and all(set(x['sources'])<=refs for x in partial)
            and text==gap_text(scope,gaps,partial))


SUBSIDY_OUTLOOK='补贴持续性存在不确定性，若未来补贴减少，发行人的盈利水平可能受到不利影响。'
ZERO_OUTLOOK='上述期间地方政府补贴金额均为零，后续补贴的持续性仍存在不确定性。'
SUBSIDY_CLAIM=re.compile(
    r'(?P<period>\d{4}(?:年度|年1-\d{1,2}月)),(?:发行人)?(?P<scope>合并口径|母公司口径)?'
    r'地方政府补贴(?:金额)?为(?P<amount>[-−]?\d[\d,]*(?:\.\d+)?)(?P<unit>亿元|万元|千元|元),'
    r'占同期净利润的(?P<share>[-−]?\d+(?:\.\d+)?)%[,;。]')


def disclosure_text(calculations,scope):
    sentences=[]
    for calc in calculations:
        yuan=Decimal(calc['amount_yuan'])
        grant=(f'{yuan/10000:,.2f}万元' if yuan%100==0 else f'{yuan:,.2f}元')
        precision=calc.get('max_share_places')
        places=2 if precision is None else precision
        share=Decimal(calc['share_percent']).quantize(Decimal(1).scaleb(-places),rounding=ROUND_HALF_UP)
        sentences.append(f'{dated(calc["period"],"flow")}，发行人{SCOPE[scope]}地方政府补贴金额为{grant}，占同期净利润的{share:f}%。')
    return ''.join(sentences)+(ZERO_OUTLOOK if all(Decimal(c['amount_yuan'])==0 for c in calculations) else SUBSIDY_OUTLOOK)


def verifies(group,text):
    """Consume the complete disclosure, including its scope, period, amount, ratio and outlook."""
    if group['kind']!='knowledge_disclosure' or not group.get('calculations'):
        return False
    expected={dated(c['period'],'flow'):c for c in group['calculations']}
    normalized=compact(text)
    position=0
    while match:=SUBSIDY_CLAIM.match(normalized,position):
        calc=expected.pop(match['period'],None)
        if not calc or match['scope'] and match['scope']!=SCOPE[group['scope']]:
            return False
        if (amount(match['amount'])==0 and Decimal(calc['amount_yuan'])!=0 or
                not matches_reported(match['amount'],calc['amount_yuan'],UNIT_SCALE[match['unit']])):
            return False
        places=calc.get('max_share_places')
        if (not matches_reported(match['share'],calc['share_percent']) or
                places is not None and -amount(match['share']).as_tuple().exponent>places):
            return False
        position=match.end()
    endings={compact(SUBSIDY_OUTLOOK),'补贴持续性存在风险。','补贴持续性存在不确定性。'}
    if all(Decimal(c['amount_yuan'])==0 for c in group['calculations']):
        endings.add(compact(ZERO_OUTLOOK))
    return not expected and normalized[position:] in endings


def matches_reported(raw,reference,scale=1):
    observed=amount(raw)
    if observed is None:
        return False
    step=Decimal(1).scaleb(observed.as_tuple().exponent)
    try:
        return (Decimal(reference)/scale).quantize(step,rounding=ROUND_HALF_UP)==observed
    except InvalidOperation:
        return False
