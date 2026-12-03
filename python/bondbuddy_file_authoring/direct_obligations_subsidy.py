"""Use the job's applicable disclosure knowledge and source-proved local subsidies."""
import re
from decimal import Decimal

from .direct_source_facts import UNIT_SCALE, amount, compact, periods


LOCAL = re.compile(r'地方(?:政府|财政)(?:的)?(?:财政)?(?:补贴|补助)|(?:省|市|县|区)(?:人民政府|财政局)(?:拨付的|的|拨付)?(?:补贴|补助)')
NATURE = re.compile(r'地方国有(?:独资|控股)?企业|(?:实际控制人|最终控制人|控股股东)(?:为|系|是|[:：]).{0,35}(?:市|区|县|省)(?:人民政府|国有资产监督管理委员会|国资委|财政局)')
BUSINESS = re.compile(r'市政基础设施建设|城市基础设施建设|土地开发整理|公益性住房建设')
RISK = re.compile(r'风险|不确定|可持续|持续性|盈利依赖|依赖程度')
PERCENT = re.compile(r'([-−]?\d+(?:\.\d+)?)\s*[%％]')
MONEY = re.compile(r'([-−]?\d[\d,，]*(?:\.\d+)?)\s*(亿元|万元|千元|元)')


def equivalent(items):
    values={Decimal(f['value'])*UNIT_SCALE[f['unit']] for f in items}
    return next(iter(values)) if len(values)==1 else None


def build(builder,blocks):
    rules=[k for k in builder.knowledge if LOCAL.search(k['text']) and '净利润' in k['text']
           and re.search(r'占比|占.{0,15}比例|比重',k['text'])]
    if not rules:
        return
    paragraphs=[b for b in blocks if b.get('text','').strip()]
    def evidence(pattern):
        return [p for p in paragraphs if pattern.search(compact(p['text'])) and not re.search('应当披露|应披露|如属于|担保人|担保方',p['text'])]
    nature,business=evidence(NATURE),evidence(BUSINESS)
    if not nature or not business:
        builder.limits.append(dict(source=rules[0]['source'],reason='local_subsidy_applicability_not_established'))
        return
    # A previous subsidy paragraph is a valid insertion anchor; its old amounts never prove the new period.
    anchors=evidence(LOCAL) or [p for p in paragraphs if '补' in p['text'] and RISK.search(p['text'])]
    if not anchors:
        anchors=[p for p in paragraphs if re.search('盈利能力|利润构成|财务风险',p['text'])]
    if not anchors:
        builder.limits.append(dict(source=rules[0]['source'],reason='local_subsidy_disclosure_anchor_unidentified'))
        return
    anchor=anchors[0]
    reference=lambda p:f'{builder.data["baseline_path"]}#docx/p/{p["index"]}'
    refs=[reference(nature[0]),reference(business[0]),reference(anchor)]
    checked=[]
    sources=[]
    scope='consolidated' if builder.targets.get('consolidated') else 'parent'
    for end in sorted(builder.targets.get(scope,set())):
        local=[f for f in builder.facts.by_source.values() if builder.facts.bound(f,scope,end,'flow') and
               (LOCAL.fullmatch(f['key']) or (LOCAL.search(f['topic']) and f['key'] in ('合计','总计')))]
        profit=[f for f in builder.facts.by_key['净利润'] if builder.facts.bound(f,scope,end,'flow') and f['topic']=='income']
        numerator,denominator=equivalent(local),equivalent(profit)
        if numerator is None or denominator is None or denominator==0:
            builder.limits.append(dict(source=rules[0]['source'],period=end,reason='local_subsidy_or_profit_unverified'))
            continue
        checked.append(dict(period=end,amount_yuan=str(numerator),profit_yuan=str(denominator),
                            share_percent=str(numerator*100/denominator),
                            numerator_sources=[f['source'] for f in local],denominator_sources=[f['source'] for f in profit]))
        sources.extend([*local,*profit])
    loc=f'docx/p/{anchor["index"]}'
    if checked:
        builder.add('review','knowledge_disclosure',loc,anchor['text'],'local_subsidy_profit_composition',
                    refs=refs,facts=sources,rules=rules,allowed=['insert_after','unresolved'],
                    extra={'scope':scope,'calculations':checked,'required_periods':[item['period'] for item in checked],
                           'instruction':'补充已核期间的地方政府补贴金额和占同期同口径净利润的比例，结合已提供证据分析持续性及对盈利的风险。在锚段后新增段落。'})
    else:
        builder.add('review','knowledge_disclosure_gap',loc,anchor['text'],'local_subsidy_evidence_missing',
                    refs=refs,rules=rules,allowed=['insert_after','unresolved'],
                    extra={'scope':scope,'required_periods':sorted(builder.targets.get(scope,set())),
                           'instruction':'注明地方政府补贴明细或对应净利润材料的具体缺口，保留风险提示，不将其他收益认定为地方政府补贴。'})


def verifies(group,text):
    if not LOCAL.search(text):
        return False
    if group['kind']=='knowledge_disclosure_gap':
        return (bool(re.search('未披露|未提供|无法核实|待核实|待确认|未单独列示',text))
                and '净利润' in text and not MONEY.search(text) and not PERCENT.search(text))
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
