"""Carry a corroborated, fixed-year funding-fee basis into the issuer's matching risk disclosures."""
import re
from decimal import Decimal

from .direct_component_note import cover_refs
from .direct_governance_risk_history import PROHIBIT, REVOKE
from .direct_issuer_representative import actual_withdrawal
from .direct_narrative_series import agrees
from .direct_narrative_subjects import enclosing_entity
from .direct_relationship_disclosures import attached_disclosure
from .direct_source_facts import UNIT_SCALE, compact, periods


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
RISK = re.compile(r'(?:^|[。,])(?:发行人|本公司)(?:目前|仍)?(?:存在|面临)(?:着|一定的?)?资金占用费(?:收入)?回款风险')
MANDATE = re.compile(r'风险[与和]重大事项依据更新后的事实回写|再生成风险与重大事项[;。]能定量应定量')
RULE_SUBJECT = re.compile(MANDATE.pattern + r'|风险[与和]重大事项(?:的|进行)?回写|回写风险[与和]重大事项')
EXCLUDED = re.compile(r'作废|撤回|撤销|有误|更正|修正|失效|未经核实|模拟|示例|备考')
EXAMPLE = re.compile(r'示例|反例|举例|假设|例如|仅供参考')
RULE_INTRO = re.compile(r'(?:本(?:期|项目|次)(?:要求|应当|应)?:?)?|先完成[^。;:]{1,60}事实更新,')
RULE_ACTION = re.compile(r'(?:以下|下列|下述|如下)(?:的)?(?:要求|规则|操作|事项)?:?[“"]?$')
RATE_FIELD = r'(?:历史)?(?:计费比例|费率|计费口径)'
RETRACTION = r'(?:的|已|已经|予以|正式|被)*(?:撤回|撤销|作废|更正)[。]?'
INEFFECTIVE = re.compile(r'(?:本|该|上述|前述)(?:补充)?协议(?:至今|仍|目前)?(?:尚未生效|未生效|尚待审批|已被撤销|已作废)')
EFFECTIVE_DATE = re.compile(r'(?:本|该|上述|前述)(?:补充)?协议(?:自|于)(?P<day>\d{4}年\d{1,2}月\d{1,2}日)(?:起)?(?:正式)?生效')


def effective_mandates(knowledge):
    admitted = []
    for rule in knowledge:
        for sentence in compact(rule['text']).split('。'):
            for match in RULE_SUBJECT.finditer(sentence):
                before = NUMBERING.sub('',sentence[:match.start()].rsplit(';',1)[-1].lstrip('-*'))
                after = sentence[match.end():].split(';',1)[0]
                if EXAMPLE.search(before + after):
                    continue
                # Normalize quoted directives before applying the existing underwriting ban/revocation grammar.
                directive = RULE_ACTION.sub('',before.replace('严禁','禁止')).rstrip(':"“')
                suffix = re.sub(r'^[”"]?(?:这[一条项]|该项|上述|前述)','',after)
                ban = PROHIBIT.search(directive)
                if (ban and not directive[:ban.start()].endswith(('未','不','无需'))) or REVOKE.match(suffix):
                    return []
                if (MANDATE.fullmatch(match[0]) and RULE_INTRO.fullmatch(before) and
                        (not after or after.startswith(',')) and rule not in admitted):
                    admitted.append(rule)
    return admitted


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
    relative = re.compile(r'(?:上述|前述|该项|本项)(?:' + re.escape(name) + r'|资金占用费)(?:的)?' + RATE_FIELD + RETRACTION)
    for block, line in section:
        if relative.fullmatch(line) and actual_withdrawal(line):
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
                sites.append(((payer['party'], *signature(earned)), block, earned))
    return sites, sections


def report_date(blocks, issuer, cutoff):
    """Validate the note's own dated cover even when it predates the new report."""
    front = [b for b in blocks if b['index'] < 12]
    if not any('财务报表附注' in b.get('text','') for b in front):
        return cutoff, []
    days = {day for b in front for day,_,_ in periods(b.get('text','')) if day <= cutoff}
    for day in sorted(days):
        refs = cover_refs(blocks,issuer,day)
        if refs:
            return day, refs
    return None, []


def could_apply_by(qualifier, cutoff):
    if INEFFECTIVE.fullmatch(qualifier):
        return False
    if dated := EFFECTIVE_DATE.fullmatch(qualifier):
        ds = periods(dated['day'])
        # A malformed effective date leaves conflicting signed terms unresolved.
        return len(ds) != 1 or ds[0][0] <= cutoff
    return True


def conflicts(sources, key, printed_rate, cutoff, historical_section):
    """Keep provenance for competing evidence about this issuer's *receivable* fee for the same years."""
    party, name, first, last, first_amount, last_amount = key
    expected = {first:first_amount, last:last_amount}
    participants = rf'(?:{re.escape(party)}(?:与|和)发行人|发行人(?:与|和){re.escape(party)})'
    amendment = re.compile(participants + r'已(?:经|正式)?(?:签署|签订)(?:了)?补充协议(?:并(?:已)?生效)?,'
                           + rf'(?P<year>{first}|{last})年(?:度)?{re.escape(name)}(?:的)?(?:计费比例|费率)'
                           + r'(?:由|从)\d+(?:\.\d+)?%(?:调整|变更|改)为(?P<new>\d+(?:\.\d+)?)%[。]?')
    receipts = re.compile(participants + r'(?:已)?(?:核对|共同)确认,' + YEARS + re.escape(name) + amounts('cash') +
                          r'均为(?:当年)?实际收款,(?:确认的)?其他业务收入分别为' + amounts('fee') + r'[。]?')
    withdrawal = re.compile(r'(?:' + participants + '|' + re.escape(party) + r'(?:对(?:于)?|向)发行人)(?:的)?(?P<year>' + first + '|' + last +
                            r')年(?:度)?' + re.escape(name) + r'(?:的)?' + RATE_FIELD + RETRACTION)
    evidence = set()
    baseline = [b for b,_ in historical_section]
    for path, blocks in [(None,baseline), *sources.notes]:
        asof, cover = report_date(blocks,sources.issuer,cutoff) if path else (cutoff,[])
        eligible = {year for year in expected if asof and year + '-12-31' <= asof}
        if not eligible:
            continue
        sections = []
        local = set()
        for block in blocks:
            if 'text' not in block or block.get('toc_entry'):
                continue
            owner = enclosing_entity(block,sections)
            raw = compact(block['text'])
            if owner and owner['name'] != sources.issuer:
                continue
            line = raw.replace(sources.issuer, '发行人')
            if name not in line or party not in line or not any(y + '年' in line for y in (first,last)):
                continue
            ref = f"{path}#docx/p/{block['index']}" if path else sources.para(block['index'])
            sentences = line.rstrip('。').split('。')
            for sentence, following in zip(sentences,[*sentences[1:],'']):
                if change := amendment.fullmatch(sentence):
                    if change['year'] in eligible and Decimal(change['new']) != Decimal(printed_rate) and could_apply_by(following,cutoff):
                        local.add(ref)
                if classification := receipts.fullmatch(sentence):
                    for i in (1,2):
                        year = classification[f'y{i}']
                        value = Decimal(classification[f'fee{i}'].replace(',','')) * UNIT_SCALE[classification[f'feeu{i}']]
                        if year in eligible and value != expected[year]:
                            local.add(ref)
                if (notice := withdrawal.fullmatch(sentence)) and notice['year'] in eligible and actual_withdrawal(sentence):
                    local.add(ref)
                payer, earned = TERMS.fullmatch(sentence), EARNED.fullmatch(following)
                if (payer and earned and payer['party'] == party and earned['fee'] == name and
                        eligible.intersection((earned['y1'],earned['y2'])) and
                        Decimal(payer['rate']) != Decimal(printed_rate)):
                    local.add(ref)
        if local:
            evidence.update(local)
            evidence.update(f'{path}#docx/p/{i}' for i in cover)
    return evidence


def bind(builder, blocks):
    days = builder.targets.get('consolidated')
    rules = effective_mandates(builder.knowledge)
    if not days or not rules:
        return
    sources = builder.facts.component_shares
    sites, sections = risk_and_business_sections(blocks,sources.issuer)
    if not sites:
        return
    for key, block, earned in sites:
        party, name, first, last, *_ = key
        relevant = [(heading, lines) for label, heading, lines in sections if label == name]
        if len(relevant) != 1:
            continue
        heading, lines = relevant[0]
        basis = operating_basis(lines,name,max(days))
        if not basis or basis[0] != key:
            continue
        _, printed_rate, source_ids = basis
        location = f"docx/p/{block['index']}"
        refs = {sources.para(i) for i in (heading,*source_ids,block['index'])}
        contrary = conflicts(sources,key,printed_rate,max(days),lines)
        if contrary:
            builder.limits.append(dict(location=location, reason='historical_operating_fee_evidence_conflict',
                                       row_label=name, evidence=sorted(refs | contrary)))
            continue
        fees = '和'.join(earned[f'fee{i}'] + earned[f'feeu{i}'] for i in (1,2))
        text = (f'原稿经营披露列明，{first}年度和{last}年度，发行人对{party}占用的资金'
                f'按涉及项目金额的{printed_rate}%计取{name}，分别确认其他业务收入{fees}。'
                '确认收入时增加应收账款，实际回款到账时冲减应收账款。')
        siblings = [op['new'] for op in builder.operations if op['location'] == location and op['kind'] == 'insert_after']
        existing = attached_disclosure(sources,siblings,block,text)
        anchor = existing or block
        refs.add(sources.para(anchor['index']))
        refs.add('input.json#target/details/target_reporting_periods')
        builder.add('unchanged' if existing else 'ready','operating_fee_history',f"docx/p/{anchor['index']}",
                    anchor['text'],'historical_fee_basis_in_issuer_risk',refs=sorted(refs),rules=rules,
                    new=text,op='insert_after',extra=dict(row_label=name))
