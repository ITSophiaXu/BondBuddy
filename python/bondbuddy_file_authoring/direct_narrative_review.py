"""Describe the particular business determination still needed at a historical anchor."""
import re

from .direct_source_facts import FINANCIAL_ROLES, compact, periods, scopes
from .direct_obligations_narrative import BALANCE_TOTALS, CLAUSES, MONEY, SCOPE, TARGET, THIRD_PARTY


CONFIRM = {
    'issuer_scope_not_bound':'核对原段所指法人的本期财务报表及合并或单体口径',
    'mixed_issuer_and_third_party':'分别核对原段涉及的法人及其本期明细',
    'amount_definition_not_bound':'核对原段金额的构成、计量口径和本期对应明细',
    'narrower_measure':'核对本期相应受限或分项明细及原段的金额范围',
    'stated_quantity_not_bound':'核对原段所列各项与本期数量、单位的对应关系',
    'historical_series_not_reconciled':'逐期核对原列数列、报表主体和对应金额',
    'accounting_topic_not_bound':'核对原段科目定义及本期对应的报表或明细',
    'reporting_period_not_bound':'核对原段列示期次与本期对应期间',
    'ratio_or_change_not_bound':'核对该比例的分子、分母或该变化的比较期间及两端同口径金额',
}
ENTITY_HEADING=re.compile(r'^(?:(?:[（(][一二三四五六七八九十\d]+[）)]|[一二三四五六七八九十\d]+[、.．])\s*)?'
                         r'([\u3400-\u9fffA-Za-z0-9（）()]{2,45}(?:有限责任公司|有限公司|股份公司|集团公司|合伙企业))$')


def subject_at(old,context,issuer):
    """A local legal-person heading has precedence over a global issuer declaration."""
    for line in reversed(context):
        heading=ENTITY_HEADING.fullmatch(compact(line))
        if heading:
            return heading[1]
    if issuer in old or re.search('发行人|本集团',old):
        return issuer
    labels=scopes(compact(old))
    if len(labels)==1 and not THIRD_PARTY.search(old):
        return SCOPE[next(iter(labels))]
    return '原段所述主体'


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


def questions(builder,block,context,fields,scope):
    """Retain the period, exact outstanding measure, and what was searched for each field."""
    if not fields or set(fields.values())-CONFIRM.keys():
        return []
    old=block['text']
    original_dates={end for end,_,_ in periods(old)}
    due=sorted({after for (s,before),after in builder.pairs.items()
                if before!=after and (not scope or s==scope) and (not original_dates or before in original_dates)})
    if not due:
        return []
    anchor=f'{builder.data["baseline_path"]}#docx/p/{block["index"]}'
    files=[f'input.json#materials/{i}' for i,m in enumerate(builder.data['materials'])
           if m['path']!=builder.data['baseline_path'] and m.get('role') in FINANCIAL_ROLES]
    if not files:
        return []
    name=subject_at(old,context,builder.facts.issuer)
    if name not in (builder.facts.issuer,'原段所述主体',*SCOPE.values()):
        # A nearby entity is only a possible parent of this paragraph until
        # the judgment confirms the local wording against the cited anchor.
        subject='原段所述公司（'+name+'）'
    else:
        subject=name
    questions=[]
    for label,reason in sorted(fields.items()):
        measure=requested_detail(old,label,reason)
        key=BALANCE_TOTALS.get(label,label)
        candidates=sorted({f['source'] for k in {label,key} for f in builder.facts.by_key[k]
                           if f['period'] in due})
        basis=sorted(getattr(builder,'excluded_statement_refs',{}).get(key,()))
        refs=sorted({anchor,TARGET,*files,*candidates,*basis})
        period='、'.join(due)
        requirement=CONFIRM[reason]
        text=f'{subject}的{measure}（目标期末 {period}）待人工确认：{requirement}。'
        questions.append(dict(label=label,reason=reason,subject=subject,periods=due,measure=measure,
                              evidence=refs,disclosure=text))
    return questions
