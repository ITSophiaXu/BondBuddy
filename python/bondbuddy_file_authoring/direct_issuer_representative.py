"""Reconcile current issuer profile fields with the issuer's dated notes, without changing signatures."""
from collections import defaultdict
import re

from .direct_component_note import cover_refs
from .direct_obligations_narrative import dated
from .direct_relationship_disclosures import attached_disclosure
from .direct_source_facts import compact, periods


CHAPTER = re.compile(r'^第[一二三四五六七八九十百\d]+[章节]')
ORDINAL = re.compile(r'^(?:第[一二三四五六七八九十百\d]+[章节]|[一二三四五六七八九十百\d]+[、.]|\([一二三四五六七八九十百\d]+\))')
PROFILE = re.compile(r'(?:发行人|公司|企业|本公司)(?:的)?(?:基本情况|基本信息|概况|简介)')
CURRENT_SECTION = re.compile(r'发行条款|发行人基本情况|发行人概况|发行人基本信息|本期债券发行的有关机构|'
                             r'本次发行的有关机构|备查文件|备查资料')
NAME_FIELD = re.compile(r'(?:发行人名称|公司名称|企业名称|注册名称|名称):(.+)')
DETAIL_FIELD = re.compile(r'(?:注册地址|住所|办公地址|注册资本|实缴资本|成立日期|统一社会信用代码|邮政编码|联系电话):.+')
PERSON = re.compile(r'(?P<label>法定代表人|法人代表):(?P<name>[\u3400-\u9fff]{2,6}(?:[·•][\u3400-\u9fff]{1,9})*)[。]?')
UNKNOWN = re.compile(r'暂未|待定|待填|待核|不详|见附件|参见|详见|空缺|尚无|不适用|未填|未任|拟任|原任|候选')
EXCLUDED = re.compile(r'历史|上期|前期|前次|示例|示范|样例|范本|模板|假设|模拟|备考|签署页|签字页|'
                       r'签署声明|授权委托书|附件|附录|子公司|担保人|受托管理人|承销商')
REGISTRY = {'企业登记信息查询单', '市场主体登记信息查询单', '企业登记基本信息查询单'}
REGISTRY_KEYS = {'企业名称','市场主体名称','登记机关','信息截至日期','查询日期','法定代表人'}
REGISTER_REF = re.compile(r'查询单|(?:上述|前述|该|本|此前)(?:工商)?登记(?:记录|资料|信息)')
REGISTER_DATE_REF = re.compile(r'(?P<key>信息截至(?:日期)?|查询日期)?(?:为|:)?'
                               r'(?P<date>\d{4}(?:年\d{1,2}月\d{1,2}日|-\d{2}-\d{2}))的'
                               r'(?:企业|市场主体)?(?:登记(?:基本)?信息)?查询单')
PROFILE_REF = re.compile(r'法人代表|法定代表人')
PERSON_REF = re.compile(r'(?:法定代表人|法人代表)(?:列为|为|:)?([\u3400-\u9fff]{2,6}?)的(?:记载|披露|说法|记录|信息)')
WITHDRAWAL = re.compile(r'撤回|撤销|作废|失效|有误|不实|更正|未经核实|不再任职|已卸任|仅供示范|示例数据|模拟数据')
NON_EVENT = re.compile(r'(?:从未|没有|并非|不曾|未|不会|不应|不得|不能|不可|不予|无需|有权|可以|可能|请|拟|计划|申请)'
                       r'(?:已|经|曾|被|予以|正式|实际|决定|办理|申请)*$')
NOTICE_TITLE = re.compile(r'^(?:更正|补充|撤回|撤销|作废)(?:说明|公告|通知):')
CONTINUED_STATUS = re.compile(r'^(?:但|且|后续|随后|现|目前|实际|确已|已经|已|仍|尚|也|并|则|而)+'
                              r'(?:未|没有|被|予以|正式|又)*(?:' + WITHDRAWAL.pattern + ')')
OUTLINE = (CHAPTER, re.compile(r'^[一二三四五六七八九十百]+[、.]'),
           re.compile(r'^\([一二三四五六七八九十百]+\)'), re.compile(r'^\d+[、.]'), re.compile(r'^\(\d+\)'))
DISCLAIMER = re.compile(r'(?:本[章节部分]|下文|以下|后文).{0,20}(?:示例|示范|模拟|范本|历史资料|均已作废)')
PROFILE_INFO = re.compile(r'(?:基本情况|概况|登记信息|登记资料|(?:法人代表|法定代表人)(?:信息|资料|情况)|'
                          r'(?:以下|下列|本栏)(?:公司)?资料)')
PRIOR_DATE = re.compile(r'(?:上(?:一)?[年期]|前(?:一)?[年期]|去[年]|次年|下一年|未来)(?:度|年|期)?(?:年末|末|底|初|同期|日期)?')


def person(line):
    match = PERSON.fullmatch(line)
    if match and not UNKNOWN.search(match['name']):
        return match['label'], match['name']


def different_profile_date(line, end):
    if not PROFILE_INFO.search(line):
        return False
    if re.search(r'(?:较|比|同|与).{0,6}(?:上(?:一)?年|前(?:一)?年|去年).{0,12}(?:相同|相符|一致|无变化|未变|无变更)',line):
        return False
    if PRIOR_DATE.search(line):
        return True
    days = {day for day,_,_ in periods(line)}
    if re.search(r'(?:自|从).{1,24}(?:起|开始)', line):
        return not days or min(days) > end
    return bool(days and re.search(r'截至|截止|信息以|资料以|口径为', line) and days != {end})


def excluded_blocks(blocks, end):
    """Keep exclusions on descendants of an illustrative, historical or third-party heading."""
    excluded = set()
    boundaries = []
    current_level = 0
    for b in blocks:
        line = compact(b.get('text'))
        if not line or b.get('toc_entry'):
            if boundaries:
                excluded.add(b['index'])
            continue
        title = ORDINAL.sub('', line)
        field = NAME_FIELD.fullmatch(title) or DETAIL_FIELD.fullmatch(title) or PERSON.fullmatch(title)
        level = None if field else next((i for i, pattern in enumerate(OUTLINE) if pattern.match(line)),
                                         b.get('heading_level'))
        if level is not None:
            while boundaries and boundaries[-1] >= level:
                boundaries.pop()
            current_level = level
            if EXCLUDED.search(title):
                boundaries.append(level)
        if DISCLAIMER.search(line) or different_profile_date(line, end):
            boundaries.append(current_level + 1)
        if boundaries:
            excluded.add(b['index'])
    return excluded


def referenced_record(candidates, clause, issuer):
    explicit = {r['owner'] for r in candidates if r['owner'] and r['owner'] in clause}
    if explicit:
        candidates = [r for r in candidates if r['owner'] in explicit]
    elif re.search('有限公司|股份公司|子公司|担保人|其他公司',clause):
        return None
    elif '发行人' in clause or '本公司' in clause:
        candidates = [r for r in candidates if r['owner'] == issuer]
    named = PERSON_REF.search(clause)
    if named and named[1] not in ('信息','姓名','人员','内容'):
        candidates = [r for r in candidates if r['name'] == named[1]]
    dated_ref = REGISTER_DATE_REF.search(clause)
    if dated_ref:
        expected = {day for day,_,_ in periods(dated_ref['date'])}
        key = '查询日期' if dated_ref['key'] == '查询日期' else '信息截至日期'
        candidates = [r for r in candidates if (r.get(key) or
                      (not dated_ref['key'] and r.get('查询日期'))) == expected]
    return candidates[-1] if candidates else None


def actual_withdrawal(clause):
    clause = NOTICE_TITLE.sub('',clause)
    if re.search(r'如(?:需|果)|假设|例如|的(?:说法|传闻).{0,6}(?:不实|否认)|^(?:并非|不应认定|不能认定)',clause):
        return False
    return any(not NON_EVENT.search(clause[:m.start()]) for m in WITHDRAWAL.finditer(clause))


def withdrawals(blocks, issuer, excluded):
    """Resolve later notices against preceding typed records, including records of other entities."""
    records = {'registration': [], 'profile': []}
    invalid = set()
    owner = None
    register = None
    previous_field = None
    for b in blocks:
        if b.get('toc_entry'):
            continue
        line = compact(b.get('text'))
        title = ORDINAL.sub('', line)
        if line in REGISTRY:
            register = {'index':b['index'], 'owner':None, 'name':None}
            records['registration'].append(register)
            continue
        key, separator, value = title.partition(':')
        if register is not None and (not separator or key not in REGISTRY_KEYS):
            register = None
        entity = NAME_FIELD.fullmatch(title)
        if entity or key == '市场主体名称' and separator:
            owner = entity[1] if entity else value
            if register is not None:
                register['owner'] = owner
        elif line.startswith(issuer + '(以下简称'):
            owner = issuer
        if register is not None and key in ('信息截至日期','查询日期'):
            register.setdefault(key,set()).update(day for day,_,_ in periods(value))
        if field := person(title):
            if register is not None:
                register['name'] = field[1]
                previous_field = (b['index'], register)
            else:
                records['profile'].append({'index':b['index'], 'owner':owner, 'name':field[1]})
                previous_field = (b['index'], records['profile'][-1])
            continue
        if b['index'] in excluded or not WITHDRAWAL.search(line):
            continue
        for sentence in re.split(r'[。;!?]',line):
            target = None
            for clause in sentence.split(','):
                if REGISTER_REF.search(clause):
                    target = referenced_record(records['registration'],clause,issuer)
                elif PROFILE_REF.search(clause):
                    target = referenced_record(records['profile'],clause,issuer)
                elif (previous_field and b['index'] == previous_field[0] + 1 and
                      re.search(r'(?:上述|前述|该)(?:信息|记载|记录)',clause)):
                    target = previous_field[1]
                elif not CONTINUED_STATUS.match(clause):
                    target = None
                if target and actual_withdrawal(clause):
                    invalid.add(target['index'])
    return invalid


def registry_records(sources, end):
    """A dated official record can establish registration independently of the notes' profile."""
    records = defaultdict(set)
    for rel, blocks in sources.notes:
        excluded = excluded_blocks(blocks, end)
        invalid = withdrawals(blocks, sources.issuer, excluded)
        rows = [b for b in blocks if not b.get('toc_entry') and ('rows' in b or compact(b.get('text')))]
        for i,b in enumerate(rows):
            if b['index'] in excluded or b['index'] in invalid or compact(b.get('text')) not in REGISTRY:
                continue
            fields = defaultdict(set)
            refs = {f'{rel}#docx/p/{b["index"]}'}
            for other in rows[i+1:]:
                line = compact(other.get('text'))
                if other['index'] in excluded or not line or ':' not in line:
                    break
                key, value = line.split(':',1)
                if key not in REGISTRY_KEYS:
                    break
                fields[key].add(value)
                refs.add(f'{rel}#docx/p/{other["index"]}')
            owners = fields['企业名称'] | fields['市场主体名称']
            dates = fields['信息截至日期'] or fields['查询日期']
            authorities = fields['登记机关']
            names = fields['法定代表人']
            if (owners != {sources.issuer} or len(authorities) != 1 or len(dates) != 1 or len(names) != 1
                    or not re.fullmatch(r'[\u3400-\u9fff]{2,30}(?:市场监督管理局|行政审批局|登记管理局)',next(iter(authorities)))):
                continue
            stamp = next(iter(dates))
            if periods(stamp) != [(end,'point',stamp)] or not re.fullmatch(r'(?:\d{4}年\d{1,2}月\d{1,2}日|\d{4}-\d{2}-\d{2})',stamp):
                continue
            field = person('法定代表人:' + next(iter(names)))
            if field:
                records[field[1]].update(refs)
    return records


def dated_profiles(sources, end):
    """Only take the issuer's field in the current notes' own company overview."""
    records = defaultdict(set)
    for rel, blocks in sources.notes:
        cover = cover_refs(blocks, sources.issuer, end)
        if not cover:
            continue
        excluded = excluded_blocks(blocks, end)
        invalid = withdrawals(blocks, sources.issuer, excluded)
        profile = owner = None
        for b in blocks:
            line = compact(b.get('text'))
            if not line or b.get('toc_entry'):
                continue
            if b['index'] in excluded:
                profile = owner = None
                continue
            title = ORDINAL.sub('', line)
            if PROFILE.fullmatch(title):
                profile, owner = b['index'], None
                continue
            if profile is None:
                continue
            name_field = NAME_FIELD.fullmatch(title)
            is_issuer = ((name_field and name_field[1] == sources.issuer) or
                         line.startswith(sources.issuer + '(以下简称'))
            if is_issuer:
                owner = b['index']
                continue
            if (name_field or CHAPTER.match(line) or ORDINAL.match(line) and ':' not in line or
                    EXCLUDED.search(line) and ('示例' in line or '示范' in line or len(line) < 40)):
                profile = owner = None
                continue
            if owner is None:
                continue
            field = person(title)
            if field and b['index'] not in invalid:
                records[field].update(f'{rel}#docx/p/{i}' for i in [*cover, profile, owner, b['index']])
    return records


def issuer_fields(blocks, issuer, end):
    """A name field opens one record. Other headings, prose and tables close it."""
    chapter = None
    excluded = excluded_blocks(blocks, end)
    seen = []
    for b in blocks:
        if b.get('toc_entry'):
            continue
        line = compact(b.get('text'))
        if CHAPTER.match(line):
            chapter = b['index'] if CURRENT_SECTION.search(line) and not EXCLUDED.search(line) else None
            seen = []
            continue
        if chapter is None:
            continue
        title = ORDINAL.sub('', line)
        if b['index'] in excluded or b.get('entity_section', {}).get('name') not in (None, issuer):
            seen = []
            continue
        owner = NAME_FIELD.fullmatch(title)
        if owner:
            seen = [b['index']] if owner[1] == issuer else []
        elif seen and DETAIL_FIELD.fullmatch(title):
            seen.append(b['index'])
        elif seen and (field := person(title)):
            yield b, field[1], [chapter, *seen]
            seen = []
        elif line or 'rows' in b:
            seen = []


def bind(builder, blocks):
    active = [r for r in builder.knowledge if not re.search('已废止|已失效|仅供示例|不要保留相互冲突|不保留相互冲突',r['text'])]
    registers = [r for r in active if '工商依据' in r['text'] and '官方登记' in r['text']]
    conflicts = [r for r in active if '保留相互冲突的值' in r['text']]
    windows = {(old, end) for (_, old), end in builder.pairs.items() if old < end}
    if not registers or not conflicts or len(windows) != 1:
        return
    _, end = next(iter(windows))
    sources = builder.facts.component_shares
    profiles = dated_profiles(sources, end)
    if not profiles:
        return
    registry = registry_records(sources, end)
    for anchor, old, positions in issuer_fields(blocks, sources.issuer, end):
        if all(name == old for _, name in profiles) and all(name == old for name in registry):
            continue
        descriptions = '、'.join(f'“{label}”列为{name}' for label, name in sorted(profiles))
        registration = '工商登记的法定代表人待核实，依据为相应时点的官方登记资料。'
        if len(registry) == 1:
            registration = f'同日工商登记资料列示发行人法定代表人为{next(iter(registry))}。'
        elif registry:
            registration = '同日工商登记资料分别列有' + '、'.join(sorted(registry)) + '，登记信息待核实。'
        disclosure = (f'原稿列示发行人法定代表人为{old}，截至{dated(end,"point")}的发行人财务报表附注将'
                      + descriptions + '。' + registration +
                      '本募集说明书签署日的签署人身份及授权资格待核实，依据为签署日有效的证明或授权文件。')
        loc = f'docx/p/{anchor["index"]}'
        siblings = [o['new'] for o in builder.operations if o['location'] == loc and o['kind'] == 'insert_after']
        existing = attached_disclosure(sources, siblings, anchor, disclosure)
        at = existing or anchor
        refs = {sources.para(i) for i in [*positions, anchor['index'], at['index']]}
        refs.update(ref for evidence in profiles.values() for ref in evidence)
        refs.update(ref for evidence in registry.values() for ref in evidence)
        refs.add('input.json#target/details/target_reporting_periods')
        builder.add('unchanged' if existing else 'ready', 'referenced_note_conflict', f'docx/p/{at["index"]}',
                    at['text'], 'issuer_legal_representative_source_difference', refs=sorted(refs), rules=[*registers,*conflicts],
                    new=disclosure, op='insert_after', extra=dict(row_label='发行人法定代表人资料', period=end,
                                                               disclosed_gap=True, gap_summary=disclosure))
