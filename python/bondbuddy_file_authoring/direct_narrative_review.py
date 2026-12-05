"""Describe the particular business determination still needed at a historical anchor."""
import re

from .direct_source_facts import FINANCIAL_ROLES, compact, periods, scopes
from .direct_narrative_subjects import issuer_named
from .direct_obligations_narrative import BALANCE_TOTALS, CLAUSES, MONEY, SCOPE, TARGET, THIRD_PARTY, dated


CONFIRM = {
    'ranked_receivable_not_reconciled':'核对前五名客户应收账款明细、相同日期的账面余额合计及两者的占比',
    'issuer_scope_not_bound':'核对原段所指法人的本期财务报表及合并或单体口径',
    'section_entity_not_bound':'核对标题所指法人的本期财务报表和对应指标',
    'mixed_issuer_and_third_party':'分别核对原段涉及的法人及其本期明细',
    'amount_definition_not_bound':'核对原段金额的构成、计量口径和本期对应明细',
    'narrower_measure':'核对本期相应受限或分项明细及原段的金额范围',
    'stated_quantity_not_bound':'核对原段所列各项与本期数量、单位的对应关系',
    'historical_series_not_reconciled':'逐期核对原列数列、报表主体和对应金额',
    'accounting_topic_not_bound':'核对原段科目定义及本期对应的报表或明细',
    'reporting_period_not_bound':'核对原段列示期次与本期对应期间',
    'ratio_or_change_not_bound':'核对该比例的分子、分母或该变化的比较期间及两端同口径金额',
}


def subject_at(builder,block,label):
    issuer=builder.facts.issuer
    old=block['text']
    sentences=[s for s in re.split('[；;。！？]',old) if label in compact(s)]
    if sentences and all(issuer_named(s,issuer) and not THIRD_PARTY.search(s.replace(issuer,'')) for s in sentences):
        return issuer, []
    section=block.get('entity_section')
    if section and not any(issuer_named(s,issuer) or THIRD_PARTY.search(s.replace(issuer,'')) for s in sentences):
        name=section['name']
        subject=name if name==issuer else '原段所述公司（'+name+'）'
        return subject, [f'{builder.data["baseline_path"]}#docx/p/{section["index"]}']
    labels=scopes(compact(old))
    if len(labels)==1 and not THIRD_PARTY.search(old):
        return SCOPE[next(iter(labels))], []
    return '原段所述主体', []


def requested_detail(old,label,reason):
    """Name an adjacent amount when it is the numerator of an unbound percentage."""
    if reason=='ratio_or_change_not_bound':
        for sentence in re.split('[；;。！？]',compact(old)):
            parts=[p[0] for p in CLAUSES.finditer(sentence)]
            for i,clause in enumerate(parts):
                if label not in clause:
                    continue
                if i and clause.startswith('占') and MONEY.search(parts[i-1]):
                    before=parts[i-1][:MONEY.search(parts[i-1]).start()]
                    name=re.search(r'([\u3400-\u9fff]{2,24}?)(?:的?余额|的?金额)?(?:分别)?(?:为|是|达)$',before)
                    if name:
                        return name[1]+'占'+label+'的比例'
                if re.search('较|同比|增长|减少|下降|增幅|降幅|变动额',clause):
                    return label+'的比较期变动'
        return label+'相关的比例或变动'
    if reason=='narrower_measure':
        narrow=re.search(r'((?:受限[制]?|已?质押|已?抵押|逾期|新增|境外|平均))'+re.escape(label),compact(old))
        if narrow:
            return narrow[1]+label
    return label


def field_periods(text,label,pairs):
    observed=[]
    for sentence in re.split('[；;。！？]',text):
        current=[]
        for clause in CLAUSES.finditer(sentence):
            part=compact(clause[0])
            current=periods(part) or current
            if label in part:
                observed.extend(current)
    if not observed:
        targets=sorted({after for _,after in pairs})
        return (targets,'本次目标报告日 '+targets[0]) if len(targets)==1 else ([], '本项适用期间待核对')
    descriptions=[]
    due=set()
    for end,kind,token in dict.fromkeys(observed):
        for before,after in pairs:
            if end!=before:
                continue
            due.add(after)
            descriptions.append('原段期间 '+token+'，目标期间 '+dated(after,'flow') if kind=='flow' else
                                '原段列示期末 '+before+'，目标期末 '+after)
    return sorted(due),'；'.join(dict.fromkeys(descriptions))


def questions(builder,block,context,fields,scope,comparison_issues=()):
    """Retain the period, exact outstanding measure, and what was searched for each field."""
    if not (fields or comparison_issues) or set(fields.values())-CONFIRM.keys():
        return []
    old=block['text']
    pairs=sorted({(before,after) for (s,before),after in builder.pairs.items() if before!=after and (not scope or s==scope)})
    if not pairs and fields:
        return []
    anchor=f'{builder.data["baseline_path"]}#docx/p/{block["index"]}'
    files=[f'input.json#materials/{i}' for i,m in enumerate(builder.data['materials'])
           if m['path']!=builder.data['baseline_path'] and m.get('role') in FINANCIAL_ROLES]
    if not files:
        return []
    questions=[]
    for issue in comparison_issues:
        label=issue['label']
        subject,subject_refs=subject_at(builder,block,label)
        rate=issue['unit']=='%'
        direction=('降幅' if issue['decrease'] else '增幅') if rate else ('减少' if issue['decrease'] else '增加')
        measure=label+('变动率' if rate else '变动额')
        day,base=issue['period'],issue['base_period']
        printed=direction+issue['printed']+issue['unit']
        refs=sorted({anchor,TARGET,*files,*subject_refs,*issue['evidence']})
        text=f'{subject}的{measure}（原文期末 {day}，比较基期 {base}，原列{printed}）待人工确认。请核对两期同口径余额及所列变动。'
        questions.append(dict(label=label,reason='ratio_or_change_not_bound',subject=subject,periods=[day],
                              measure=measure,comparison=issue,evidence=refs,disclosure=text))
    for label,reason in sorted(fields.items()):
        due,period=field_periods(old,label,pairs)
        if not period:
            return []
        subject,subject_refs=subject_at(builder,block,label)
        measure=requested_detail(old,label,reason)
        key=BALANCE_TOTALS.get(label,label)
        candidates=sorted({f['source'] for k in {label,key} for f in builder.facts.by_key[k]
                           if f['period'] in due})
        basis=sorted(getattr(builder,'excluded_statement_refs',{}).get(key,()))
        refs=sorted({anchor,TARGET,*files,*candidates,*basis,*subject_refs})
        requirement=CONFIRM[reason]
        text=f'{subject}的{measure}（{period}）待人工确认：{requirement}。'
        questions.append(dict(label=label,reason=reason,subject=subject,periods=due,measure=measure,
                              evidence=refs,disclosure=text))
    return questions
