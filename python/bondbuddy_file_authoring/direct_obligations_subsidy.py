"""Use the job's applicable disclosure knowledge and source-proved local subsidies."""
import re
from decimal import Decimal

from .direct_source_facts import UNIT_SCALE, amount, compact, periods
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
PERCENT = re.compile(r'([-−]?\d+(?:\.\d+)?)\s*[%％]')
MONEY = re.compile(r'([-−]?\d[\d,，]*(?:\.\d+)?)\s*(亿元|万元|千元|元)')


def period_fields(index,scope,end,anchor_refs):
    local = [f for f in index.by_source.values() if index.bound(f,scope,end,'flow') and not f.get('axis') and
             ((LOCAL.fullmatch(f['key']) and f['topic']=='income') or
              (LOCAL.fullmatch(f['topic']) and f['key'] in ('合计','总计')))]
    profit = [f for f in index.by_key.get('净利润',()) if index.bound(f,scope,end,'flow') and f['topic']=='income']
    values,refs,gaps = [],[],[]
    for label,items in [('地方政府补贴金额',local),('净利润',profit)]:
        physical = sorted({f['source'] for f in items})
        amounts = {numeric(f) for f in items}
        value = next(iter(amounts)) if len(amounts)==1 else None
        values.append(value)
        refs.append(physical)
        if value is not None and (label!='净利润' or value!=0):
            continue
        if not physical:
            empty = [ref for (key,topic,s,d,k),positions in index.empty.items() if (s,d,k)==(scope,end,'flow')
                     and (LOCAL.fullmatch(key) if label=='地方政府补贴金额' else key=='净利润' and topic=='income')
                     for ref in positions]
            physical = empty or evidence_positions(index,scope,end,'flow','income')
        reason = 'conflicting_current_sources' if len(amounts)>1 else (
            'net_profit_is_zero' if value==0 else 'current_field_unverified')
        gaps.append(dict(label=label,scope=scope,period=end,period_kind='flow',reason=reason,
                         evidence=list(dict.fromkeys([*physical,*anchor_refs,TARGET]))))
    if gaps:
        numerator=values[0]
        partial=(dict(period=end,amount_yuan=str(numerator),sources=refs[0]) if numerator is not None else None)
        return None,gaps,partial
    numerator,denominator = values
    return dict(period=end,amount_yuan=str(numerator),profit_yuan=str(denominator),
                share_percent=str(numerator*100/denominator),numerator_sources=refs[0],denominator_sources=refs[1]),[],None


def gap_text(scope,gaps,partial):
    sentences = []
    for end in sorted({g['period'] for g in gaps}):
        fields = []
        known=next((x for x in partial if x['period']==end),None)
        if known:
            fields.append(f'地方政府补贴金额为{known["amount_yuan"]}元')
        for g in gaps:
            if g['period']!=end:
                continue
            if g['reason']=='net_profit_is_zero':
                fields.append('同期净利润为零')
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
    related={p['index'] for p in evidence(SUBSIDY,anchor=True)}
    anchors=([p for p in evidence(RISK,anchor=True) if p['index'] in related] or evidence(LOCAL,anchor=True)
             or [p for p in evidence(PROFIT_CONTEXT,anchor=True) if p['index'] in related])
    if not anchors:
        anchors=evidence(re.compile('盈利能力|利润构成|财务风险'),anchor=True)
    if not anchors:
        builder.limits.append(dict(source=rules[0]['source'],reason='local_subsidy_disclosure_anchor_unidentified'))
        return
    anchor=anchors[0]
    reference=lambda p:f'{builder.data["baseline_path"]}#docx/p/{p["index"]}'
    refs=list(dict.fromkeys([reference(nature[0]),reference(business[0]),reference(anchor),*(r['source'] for r in rules)]))
    scope='consolidated' if builder.targets.get('consolidated') else 'parent'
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
        financial_refs = [s for c in checked for s in [*c['numerator_sources'],*c['denominator_sources']]]
        builder.add('review','knowledge_disclosure',loc,anchor['text'],'local_subsidy_profit_composition',
                    refs=refs,facts=[builder.facts.by_source[s] for s in financial_refs],rules=rules,allowed=['insert_after','unresolved'],
                    extra={'scope':scope,'calculations':checked,'required_periods':[item['period'] for item in checked],
                           'instruction':'补充已核期间的地方政府补贴金额和占同期同口径净利润的比例，结合已提供证据分析持续性及对盈利的风险。在锚段后新增段落。'})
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
            and group['partial_subsidies']==partial and all(refs.intersection(x['sources']) for x in partial)
            and text==gap_text(scope,gaps,partial))


def verifies(group,text):
    if not LOCAL.search(text):
        return False
    if group['kind']!='knowledge_disclosure':
        return False
    if '净利润' not in text or not RISK.search(text):
        return False
    observed={}
    for clause in re.split(r'[；;。\n]',text):
        dates={p[0] for p in periods(clause)}
        if len(dates)!=1:
            continue
        observed.setdefault(dates.pop(),[]).append(clause)
    for calc in group['calculations']:
        ok=False
        for clause in observed.get(calc['period'],[]):
            def close(m,value,scale=1):
                n=amount(m)
                return n is not None and abs(n*scale-value)<=Decimal(10)**n.as_tuple().exponent*scale/2
            money=any(LOCAL.search(clause[:m.start()].split('，')[-1]) and
                      close(m[1],Decimal(calc['amount_yuan']),UNIT_SCALE[m[2]]) for m in MONEY.finditer(clause))
            proportion=any('净利润' in clause[:m.start()].split('，')[-1] and
                           close(m[1],Decimal(calc['share_percent'])) for m in PERCENT.finditer(clause))
            ok |= money and proportion
        if not ok:
            return False
    return True
