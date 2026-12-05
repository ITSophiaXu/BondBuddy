"""Carry a corroborated, fixed-year funding-fee basis into the issuer's matching risk disclosures."""
import re
from decimal import Decimal

from .direct_issuer_representative import actual_withdrawal
from .direct_narrative_series import agrees
from .direct_relationship_disclosures import attached_disclosure
from .direct_source_facts import UNIT_SCALE, compact


FEE = r'(?:政府建设项目|政府项目|建设项目|工程项目)?资金占用费'
YEARS = r'(?P<y1>(?:19|20)\d{2})年(?:度)?(?:和|及|、)(?P<y2>(?:19|20)\d{2})年(?:度)?'
NUMBER = r'(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?'
UNIT = r'(?:亿元|万元|千元|元)'
RATE = r'(?P<rate>\d+(?:\.\d+)?)%'
ACTOR = r'(?P<party>[\u3400-\u9fff]{1,24}财政局)'
PAYER = (r'(?:报告期内,)?' + ACTOR + r'对(?:于)?占用的发行人(?:部分)?资金每年按(?:照)?')
RISK_TERMS = re.compile(PAYER + r'一定(?:的)?比例支付(?:资金占用费)?')
TERMS = re.compile(PAYER + RATE + r'(?:的比例)?支付资金占用费')
NUMBERING = re.compile(r'^(?:[一二三四五六七八九十百\d]+[、.)]|\([一二三四五六七八九十百\d]+\))+')
CHAPTER = re.compile(r'^第[一二三四五六七八九十百\d]+[章节]')


def amounts(prefix):
    def field(index):
        return rf'(?P<{prefix}{index}>' + NUMBER + rf')(?P<{prefix}u{index}>' + UNIT + ')'
    return field(1) + r'(?:和|及|、)' + field(2)


EARNED = re.compile(YEARS + r',发行人分别(?:实现|确认)(?P<fee>' + FEE + r')(?:收入)?' + amounts('fee'))
CALCULATION = re.compile(YEARS + r',发行人(?P<fee>' + FEE + r')涉及项目金额分别为' + amounts('base')
                         + r',按' + RATE + r'计,(?:发行人)?(?:实现|确认)(?P=fee)收入分别为' + amounts('fee'))
ACCOUNTING = re.compile(r'(?P<fee>' + FEE + r')在符合收入确认条件时确认[“"]?其他业务收入[”"]?,'
                        r'(?:同时)?(?:在会计处理时)?增加[“"]?应收账款[”"]?,待收入到账时,'
                        r'借记[“"]?货币资金[”"]?,贷记[“"]?应收账款[”"]?')
RISK_SECTION = re.compile(r'(?:与发行人相关的重大事项|发行人(?:的)?相关风险|与发行人相关的风险)')
RISK = re.compile(r'(?:存在|面临)(?:着|一定的?)?资金占用费(?:收入)?回款风险')
MANDATE = re.compile(r'风险[与和]重大事项依据更新后的事实回写|再生成风险与重大事项[;。]能定量应定量')
EXCLUDED = re.compile(r'作废|撤回|撤销|有误|更正|修正|失效|未经核实|模拟|示例|备考')


def signature(match):
    def in_yuan(i):
        return Decimal(match[f'fee{i}'].replace(',','')) * UNIT_SCALE[match[f'feeu{i}']]
    return match['fee'], match['y1'], match['y2'], in_yuan(1), in_yuan(2)


def corroborates(calc, earned, rate):
    if signature(calc) != signature(earned) or Decimal(calc['rate']) != rate:
        return False
    for i in (1, 2):
        principal = Decimal(calc[f'base{i}'].replace(',','')) * UNIT_SCALE[calc[f'baseu{i}']]
        fee = principal * rate / (100 * UNIT_SCALE[calc[f'feeu{i}']])
        if principal <= 0 or not agrees(fee, calc[f'fee{i}']):
            return False
    return True


def operating_basis(section, name, cutoff):
    """The named business section must independently reconcile its policy, dated calculation and earned series."""
    terms, policies, calculations = [], [], []
    for block, line in section:
        if EXCLUDED.search(line):
            return None
        sentences = line.rstrip('。').split('。')
        if len(sentences) == 2:
            payer, earned = TERMS.fullmatch(sentences[0]), EARNED.fullmatch(sentences[1])
            if payer and earned and earned['fee'] == name:
                terms.append((block['index'], payer, earned))
        if policy := ACCOUNTING.fullmatch(line.rstrip('。')):
            if policy['fee'] == name:
                policies.append(block['index'])
        if calc := CALCULATION.fullmatch(line.rstrip('。')):
            if calc['fee'] == name:
                calculations.append((block['index'], calc))
    if len(terms) != 1 or len(calculations) != 1 or not policies:
        return None
    terms_ref, payer, earned = terms[0]
    calc_ref, calc = calculations[0]
    rate = Decimal(payer['rate'])
    if (not earned['y1'] < earned['y2'] or earned['y2'] + '-12-31' > cutoff or
            not 0 < rate <= 100 or not corroborates(calc, earned, rate)):
        return None
    return (payer['party'], *signature(earned)), payer['rate'], [terms_ref, *policies, calc_ref]


def risk_and_business_sections(blocks, issuer):
    sites, sections = [], []
    active_risk = False
    section = None
    for block in blocks:
        if 'text' not in block or block.get('toc_entry'):
            continue
        line = compact(block['text']).replace(issuer, '发行人')
        title = NUMBERING.sub('',line)
        if (block.get('entity_section') or {}).get('name',issuer) != issuer:
            section = None
            active_risk = False
            continue
        if CHAPTER.match(line) or (title != line or block.get('heading_level') is not None) and '。' not in line:
            section = None
            if RISK_SECTION.fullmatch(title):
                active_risk = True
            elif CHAPTER.match(line) or re.search('重大事项|担保人|担保方|子公司|相关风险',title):
                active_risk = False
            if re.fullmatch(FEE,title):
                section = []
                sections.append((title, block['index'], section))
                active_risk = False
        if section is not None:
            section.append((block,line))
        if active_risk and RISK.search(title) and not EXCLUDED.search(title):
            sentences = title.rstrip('。').split('。')
            if (len(sentences) < 3 or any(re.search(r'不(?:再)?(?:存在|面临)|无回款风险',s) for s in sentences[2:]) or
                    not (payer := RISK_TERMS.fullmatch(sentences[0]))):
                continue
            if earned := EARNED.fullmatch(sentences[1]):
                sites.append(((payer['party'], *signature(earned)), block))
    return sites, sections


def superseded(sources, key, printed_rate):
    """A later explicit correction of the same annual fee overrides the original disclosure."""
    party, name, first, last, *_ = key
    for _, blocks in sources.notes:
        for block in blocks:
            line = compact(block.get('text')).replace(sources.issuer, '发行人')
            if (name not in line or party not in line or not any(y + '年' in line for y in (first,last))
                    or (block.get('entity_section') or {}).get('name',sources.issuer) != sources.issuer):
                continue
            if any(actual_withdrawal(sentence) and name in sentence for sentence in line.split('。')):
                return True
            sentences = line.rstrip('。').split('。')
            if len(sentences) == 2:
                payer, earned = TERMS.fullmatch(sentences[0]), EARNED.fullmatch(sentences[1])
                if (payer and earned and payer['party'] == party and earned['fee'] == name and
                        set((first,last)).intersection((earned['y1'],earned['y2'])) and
                        Decimal(payer['rate']) != Decimal(printed_rate)):
                    return True
    return False


def bind(builder, blocks):
    days = builder.targets.get('consolidated')
    rules = [r for r in builder.knowledge if MANDATE.search(compact(r['text'])) and
             not re.search(r'不适用|无需|作废|失效|示例',r['text'])]
    if not days or not rules:
        return
    sources = builder.facts.component_shares
    sites, sections = risk_and_business_sections(blocks,sources.issuer)
    if not sites:
        return
    for key, block in sites:
        party, name, first, last, *_ = key
        relevant = [(heading, lines) for label, heading, lines in sections if label == name]
        if len(relevant) != 1:
            continue
        heading, lines = relevant[0]
        basis = operating_basis(lines,name,max(days))
        if not basis or basis[0] != key or superseded(sources,key,basis[1]):
            continue
        _, printed_rate, source_ids = basis
        text = (f'原稿经营披露列明，{first}年度和{last}年度，发行人对{party}占用的资金'
                f'按涉及项目金额的{printed_rate}%计取{name}。本段所列两年的资金占用费金额为发行人确认的其他业务收入。'
                '确认收入时增加应收账款，实际到账时冲减应收账款。实际回款金额须按相应期间的收款记录核实。')
        location = f"docx/p/{block['index']}"
        siblings = [op['new'] for op in builder.operations if op['location'] == location and op['kind'] == 'insert_after']
        existing = attached_disclosure(sources,siblings,block,text)
        anchor = existing or block
        refs = {sources.para(i) for i in (heading,*source_ids,block['index'],anchor['index'])}
        refs.add('input.json#target/details/target_reporting_periods')
        builder.add('unchanged' if existing else 'ready','operating_fee_history',f"docx/p/{anchor['index']}",
                    anchor['text'],'historical_fee_basis_in_issuer_risk',refs=sorted(refs),rules=rules,
                    new=text,op='insert_after',extra=dict(row_label=name))
