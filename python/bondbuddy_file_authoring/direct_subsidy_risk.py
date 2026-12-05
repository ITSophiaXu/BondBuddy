"""Apply an admitted underwriting rule to a reviewer’s assessment of observed subsidy exposure."""
import re
from decimal import Decimal, ROUND_HALF_UP

from .direct_narrative_series import OTHER_COMPANY
from .direct_obligations_narrative import dated
from .direct_source_facts import UNIT_SCALE, compact

RISK_SECTION=re.compile(r'^(?:第[一二三四五六七八九十百\d]+[章节])?(?:主要)?风险(?:因素|提示|披露|分析)(?:及说明)?$')
SECTION=re.compile(r'^第[一二三四五六七八九十百\d]+[章节]')
NUMBERING=re.compile(r'^(?:[(][一二三四五六七八九十\d]+[)]|[一二三四五六七八九十\d]+[、.])+')
RISK_RULE=re.compile(r'风险(?:分析|披露)?(?:应当|应|需要|需)(.{0,80})')
RECEIPT=re.compile(r'(?:与(?:日常|正常经营)活动(?:无关|有关)的|计入(?:其他收益|营业外收入)的)?政府(?:补助|补贴)(?:收入|款)?')
EFFECT=re.compile(r'盈利|净利润|经营业绩|经营成果')
CONTINUITY=re.compile(r'持续|后续|未来|今后|减少|下降|波动')
DEPENDENCE=re.compile(r'依赖|依存|减少|下降|波动|不确定')
PENDING_ANALYSIS=re.compile(r'尚未|未能|未(?:分析|披露|评估|完成|明确)|待(?:核|确认|分析|评估|补充)|无法(?:核实|确定)')
FOREIGN_SUBJECT=re.compile(r'担保人|担保方|子公司|其他发行人|交易对手|另一个发行人')


def risk_anchor(blocks,issuer):
    active=False
    section_level=None
    candidates=[]
    financial_level=None
    issuer_section=True
    for block in blocks:
        if 'text' not in block or block.get('toc_entry'):
            continue
        line=compact(block['text']).replace(issuer,'发行人')
        if RISK_SECTION.fullmatch(line):
            active=True
            section_level=block.get('heading_level')
            issuer_section=True
            financial_level=None
            continue
        level=block.get('heading_level')
        if SECTION.match(line) or level is not None and section_level is not None and level<=section_level:
            active=False
        title=level is not None or not re.search('[。；;！？!?]',line)
        if active and title:
            if level is not None and financial_level is not None and level<=financial_level:
                financial_level=None
            if FOREIGN_SUBJECT.search(line) or OTHER_COMPANY.search(line):
                issuer_section=False
            elif '发行人' in line and '风险' in line:
                issuer_section=True
            if NUMBERING.sub('',line) in ('财务风险','发行人财务风险'):
                financial_level=level if level is not None else 0
            continue
        if (not active or not issuer_section or block.get('entity_section',{}).get('name',issuer)!=issuer
                or FOREIGN_SUBJECT.search(line) or OTHER_COMPANY.search(line)):
            continue
        # Inserted paragraphs inherit this donor's Word style and outline level.
        if subsidy_risk_already_disclosed(line) and '发行人' in line:
            priority=0
        elif re.search('政府支持|财政支持|政府补助|政府补贴',line) and re.search('利润|盈利|业绩|经营成果',line):
            priority=1
        elif re.search('财政收入|财政支出能力|财政实力',line) and ('发行人' in line or EFFECT.search(line)):
            priority=2
        elif financial_level is not None and '发行人' in line:
            priority=3
        else:
            continue
        candidates.append((priority,block))
    return min(candidates,key=lambda candidate:candidate[0])[1] if candidates else None


def subsidy_risk_already_disclosed(text):
    if PENDING_ANALYSIS.search(text):
        return False
    consequence=re.search(r'(?:影响|不利于|削弱|降低|减少).{0,14}(?:盈利|利润|业绩)|'
                          r'(?:盈利|利润|业绩).{0,16}(?:受.{0,8}影响|下降|下滑|波动)',text)
    return bool(re.search('政府补贴|政府补助',text) and consequence and CONTINUITY.search(text) and DEPENDENCE.search(text))


def wanyuan(value):
    return format((value/10000).quantize(Decimal('.01'),rounding=ROUND_HALF_UP),',.2f')+'万元'


def observed_series(builder,scope):
    from .direct_obligations_subsidy import profit_evidence
    sources=builder.facts.component_shares
    target=builder.targets.get(scope,set())
    by_label={}
    if not target:
        return []
    for parent,entries in getattr(sources,'note_flow_series',{}).items():
        if parent not in ('营业外收入','其他收益'):
            continue
        for item in entries:
            label=item['path'][-1]
            if (not RECEIPT.fullmatch(label) or item['path'][0]!=parent or item['issuer']!=builder.facts.issuer
                    or item['scope']!=scope or item['kind']!='flow' or item['end']!=max(target)):
                continue
            periods=by_label.setdefault((parent,label),{})
            for day in sorted(target):
                value=item['current'] if day==item['end'] else item['history'].get(day)
                if value is None or value['unit'] not in UNIT_SCALE or day==item['end'] and not value.get('amount_refs'):
                    continue
                profit=profit_evidence(builder.facts,scope,day)
                if profit['value'] is None or profit['reason'] not in (None,'net_profit_is_zero'):
                    continue
                grant=value['value']*UNIT_SCALE[value['unit']]
                amounts=periods.setdefault(day,{})
                record=amounts.setdefault((grant,profit['value']),dict(day=day,grant=wanyuan(grant),profit=wanyuan(profit['value']),
                    grant_yuan=str(grant),net_yuan=str(profit['value']),grant_refs=[],grant_cells=[],profit_refs=[],basis=[]))
                for field,refs in [('grant_refs',value['refs']),('grant_cells',value.get('amount_refs',())),
                                   ('profit_refs',profit['cells']),('basis',profit['basis'])]:
                    record[field]=sorted(set(record[field]).union(refs))
                if value.get('period_definitions'):
                    record['period_definitions']=sorted(set(record.get('period_definitions',())).union(value['period_definitions']))
    exposures=[]
    for (parent,label),periods in sorted(by_label.items()):
        series=[]
        for day,amounts in sorted(periods.items()):
            if len(amounts)>1:
                evidence=sorted({ref for value in amounts.values() for ref in value['grant_refs']})
                builder.limits.append(dict(reason='conflicting_subsidy_exposure',parent=parent,label=label,
                                           scope=scope,period=day,evidence=evidence))
            else:
                series.append(next(iter(amounts.values())))
        if series and series[-1]['day']==max(target) and Decimal(series[-1]['grant_yuan'])>0:
            exposures.append((parent,label,series))
    return exposures


def build(builder,blocks,scope,rules,trigger_refs):
    admitted=[r for r in rules for match in [RISK_RULE.search(compact(r['text']))]
              if match and '持续' in match[1] and EFFECT.search(match[1])]
    if not admitted:
        return
    exposures=observed_series(builder,scope)
    if not exposures:
        return
    anchor=risk_anchor(blocks,builder.facts.issuer)
    if not anchor:
        builder.limits.append(dict(source=admitted[0]['source'],reason='subsidy_risk_body_anchor_unidentified'))
        return
    refs=set(trigger_refs)
    refs.add(f"{builder.data['baseline_path']}#docx/p/{anchor['index']}")
    paragraphs=[]
    retention=[]
    measurements=[]
    owner='合并' if scope=='consolidated' else '母公司'
    for parent,label,series in exposures:
        for period in series:
            refs.update([*period['grant_refs'],*period['profit_refs'],*period['basis']])
        confirmed=[p for p in series if not p.get('period_definitions')]
        if confirmed:
            dates='、'.join(dated(p['day'],'flow') for p in confirmed)
            grants='、'.join(p['grant'] for p in confirmed)
            profits='、'.join(p['profit'] for p in confirmed)
            each='分别' if len(confirmed)>1 else ''
            paragraphs.append(f'{dates}，发行人{owner}口径{parent}中列示的{label}{each}为{grants}，同期{owner}净利润{each}为{profits}。')
            if all(Decimal(p['grant_yuan'])>Decimal(p['net_yuan'])>0 for p in confirmed):
                paragraphs.append(f'上述期间该项政府补助的列示金额均高于同期{owner}净利润。')
        latest=series[-1]
        if latest.get('period_definitions'):
            definitions='；'.join(latest['period_definitions'])
            statement=(f'{dated(latest["day"],"flow")}发行人{owner}净利润为{latest["profit"]}。'
                       f'{parent}附注中{label}列示{latest["grant"]}。附注列明{definitions}，'
                       f'该项补助归属{dated(latest["day"],"flow")}的金额及其与同期净利润的关系待核实。')
            paragraphs.append(statement)
            retention.append(statement)
        else:
            retention.append(f'{dated(latest["day"],"flow")}发行人{owner}口径{parent}列示{label}{latest["grant"]}，同期{owner}净利润为{latest["profit"]}。')
        measurements.append(dict(parent=parent,label=label,periods=series))
    paragraphs.append('该项政府补助构成发行人利润来源之一。若今后相关补助减少，发行人的盈利水平可能受到不利影响。')
    if subsidy_risk_already_disclosed(anchor['text']):
        retention.append('原风险段已说明补助持续性及其对盈利的影响，审阅后保留原披露。')
    else:
        retention.append('审阅人已考虑补助减少时盈利可能受影响，并结合上述披露及原风险段判断无需单列该项风险。')
    builder.add('review','subsidy_risk_assessment',f"docx/p/{anchor['index']}",anchor['text'],
                'applicable_rule_requires_risk_judgment',refs=sorted(refs),rules=admitted,
                allowed=['insert_after','retain','unresolved'],
                extra=dict(issuer=builder.facts.issuer,scope=scope,exposures=measurements,
                           suggested_insert=''.join(paragraphs),suggested_retain=''.join(retention),
                           instruction='结合本组承销规则、实证金额及原风险文字判断是否需要补充风险分析。需要时使用已绑定的补充建议。'
                                       '仅在认同 suggested_retain 中结合本期金额、补助持续性及对盈利影响的判断时签收该保留理由。'
                                       '须引用本组规则、支持金额的材料。政府补助的会计科目不能证明具体拨付层级。'))


def verifies(physical,stored,op,decision,actual,anchor,*,final_anchor=None):
    if (anchor!=physical['old'] or any(physical.get(k)!=stored.get(k) for k in
            ('issuer','scope','exposures','old','location','suggested_insert','suggested_retain','evidence','allowed_actions','knowledge'))):
        return False
    if op:
        return (op['kind']=='insert_after' and op['location']==physical['location'] and op['old']==anchor
                and op['new']==actual==physical['suggested_insert'] and set(op['evidence'])==set(physical['evidence']))
    if not decision or decision.get('action')!='retain' or actual!=(anchor if final_anchor is None else final_anchor):
        return False
    return (decision.get('reason')==physical['suggested_retain']
            and set(decision.get('evidence',()))==set(physical['evidence']))
