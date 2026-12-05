"""Reconcile current policy and estimate statements within the issuer's financial disclosures."""
from collections import defaultdict
from dataclasses import dataclass
from datetime import date
import re

from .direct_balance_change_disclosures import OUTLINE
from .direct_component_note import cover_refs
from .direct_interim_audit_status import FINANCE, SECTION, current_window, report_period, statement_evidence
from .direct_narrative_subjects import enclosing_entity, issuer_named
from .direct_source_facts import compact, label_key, periods


KIND = 'accounting_change_declaration'
FIELDS = ('会计政策', '会计估计')
GROUP = re.compile(r'(?:重要|主要)?会计政策[、,和及与](?:重要|主要)?会计估计(?:的)?变更(?:情况|说明)?')
TOPIC = re.compile(r'(?:重要|主要)?(会计政策|会计估计)(?:的)?变更(?:情况|说明)?')
NUMBERED = re.compile(r'^(?:[(][一二三四五六七八九十\d]+[)]|[一二三四五六七八九十\d]+[、.])')
NOTE_GROUP = re.compile(r'^[一二三四五六七八九十百\d]+[、.]')
UNSUITABLE = re.compile(r'示范格式|范本|示例|举例|模板|模拟|备考|^(?:附件|附录)|(?:本栏|以下|下文)仅供参考')
OTHER_SCOPE = re.compile(r'^(?:编制单位|报告主体|报表主体|核算主体)[:为]|^(?:本期|当期)(?:是指|系指|指|为)')
DISPUTED = re.compile(r'撤回|撤销|作废|不属实|不准确|原表述有误|更正为|未经确认|以.{0,12}为准')
OTHER_PARTY = re.compile(r'担保人|担保方|子公司|参股公司|关联方|其他公司|母公司单体')
LEGAL_PARTY = re.compile(r'有限责任公司|有限公司|股份公司|集团公司|合伙企业')
PROSPECTIVE = re.compile(r'拟|预计|预期|假设|计划|未经核实')
LIMITED = re.compile(r'(?:上述|前述|以上|本栏|本节|该项)(?:说明|表述|声明|结论)?(?:仅|只)(?:适用于|涉及|属于|指)')
OLD_PERIOD = re.compile(r'上期|上[一]?年|往期|以前年度|历史年度')
CURRENT = r'(?:本报告期|报告期|本期|当期)(?:内)?'
DETAIL = re.compile(r'^(?:本次|该项|上述)?(?:变更)?(?:具体|实际)?(内容|执行日期|适用日期|生效日期|影响)(?:为|是|[:：])|'
                    r'^对[^。;]{1,60}的(影响)(?:为|是|[:：])')
DETAIL_NAMES = {'内容':'具体内容','执行日期':'适用日期','适用日期':'适用日期','生效日期':'适用日期','影响':'影响'}
DATED_CLAIM = re.compile(r'(?P<span>\d{4}年1[-至—–]\d{1,2}月)(?:内)?[,]?(?:发行人|本公司|本集团)'
                         r'(?:(?P<state>未发生|没有发生|未曾发生|无|发生了?)(?P<field>会计政策|会计估计)变更|'
                         r'(?P<unknown>会计政策|会计估计)是否变更待核实)(?:[。;,]|$)')
DETAIL_KEYS = ('具体内容','适用日期','影响')
PENDING_KEYS = re.compile(r'该项变更的((?:(?:具体内容|适用日期|影响)、?)+)待核实')
UNCERTAIN = re.compile(r'待(?:核|定|确|估|测|补|完善)|待.{0,6}(?:确定|核实|评估|补充)|未(?:定|核|确认|确定|披露|测算|提供)'
                       r'|暂无|暂[无法]|尚[无待未需]|有待|不详|见附件|另行|无法|未知|计划|预计|预期|假设|可能|拟定|[【】_]|^[-—/]+$')


@dataclass(frozen=True)
class DatedStatement:
    span: str
    end: str
    state: bool | None
    details: tuple
    pending: tuple


def declaration(text, issuer):
    """Recognize a complete assertion, preserving meaningful changes as explicitly affirmative."""
    line = compact(text).replace(issuer, '发行人').rstrip('。')
    owner = r'(?:本公司|本集团|发行人|公司)'
    subject = rf'(?:{owner}{CURRENT}|{CURRENT},?{owner}|{CURRENT})'
    head = re.match(subject + r',?', line)
    if not head:
        return None
    phrase = line[head.end():]
    for field in FIELDS:
        if re.fullmatch(r'(?:无|不存在|没有|未(?:曾)?发生|未进行)(?:任何)?' + field + r'(?:的)?变更', phrase) or re.fullmatch(
                field + r'(?:均)?(?:无|未发生|没有发生)变更', phrase):
            return field, False
        if re.fullmatch(r'(?:发生了?|存在|进行(?:了)?)' + field + '变更', phrase) or re.fullmatch(
                field + r'(?:已?发生(?:了)?|进行了)变更', phrase):
            return field, True
    return None


def original_field(text, field, issuer, previous, target):
    simple = declaration(text,issuer)
    if simple:
        return simple[0],[]
    body = compact(text)
    assertions = list(DATED_CLAIM.finditer(body))
    if assertions and all((m['field'] or m['unknown'])==field for m in assertions):
        dated = []
        for i, match in enumerate(assertions):
            stamps = periods(match['span'])
            if len(stamps)!=1:
                return None
            end = stamps[0][0]
            stop = assertions[i+1].start() if i+1<len(assertions) else len(body)
            details, pending = [], []
            for sentence in re.split('[。;]',body[match.end():stop]):
                detail = DETAIL.match(sentence)
                gap = PENDING_KEYS.fullmatch(sentence)
                if detail:
                    key = DETAIL_NAMES[detail[1] or detail[2]]
                    if supported_detail(key,sentence[detail.end():],end):
                        details.append((key,sentence))
                elif gap:
                    pending.extend(gap[1].split('、'))
                else:
                    break
            state = match['state'].startswith('发生') if match['state'] else None
            dated.append(DatedStatement(match['span'],end,state,tuple(details),tuple(pending)))
        if dated and max(c.end for c in dated) in (previous,target):
            return field,list(dict.fromkeys(dated))
    return None


def retracted(line, field):
    mentions = {name for name in FIELDS if name in line}
    if mentions and field not in mentions or OTHER_PARTY.search(line) or OLD_PERIOD.search(line):
        return False
    return any(not re.search(r'(?:未(?:曾|被|予以)?|没有|并非|不会|不得|不应|不曾)$',line[:m.start()])
               for m in DISPUTED.finditer(line))


def field_sections(blocks, issuer, *, note=False):
    """Follow actual chapter and subheading boundaries, retaining each section's complete body."""
    chapter = parent = None
    active = None
    current_sections = []
    entity_sections = []
    corrections = []
    excluded = None
    for block in blocks:
        if block.get('toc_entry'):
            continue
        if 'rows' in block:
            if active is not None:
                active['body'].append(block)
            continue
        line = compact(block['text'])
        if not line:
            continue
        if note and re.match(r'^(?:附录|示例附表|参考样本)|^(?:附件|附表)[一二三四五六七八九十\d:]', line):
            break
        entity = enclosing_entity(block, entity_sections) if note else block.get('entity_section')
        label = label_key(line)
        rank = next((i for i,pattern in enumerate(OUTLINE) if re.match(pattern,line)),None)
        if rank is not None and len(line)<80 and not re.search(r'[。;]',line):
            if excluded is not None and rank<=excluded:
                excluded = None
            if excluded is None and (OTHER_PARTY.search(label) or UNSUITABLE.search(label)):
                excluded = rank
        if excluded is not None or entity and entity['name'] != issuer:
            parent = active = None
            continue
        if note and re.search(r'上述|前述|前列|以上',line):
            corrections.extend((field,block['index']) for field in FIELDS if field in line and retracted(line,field))
        if not note and SECTION.match(line):
            chapter = block['index'] if FINANCE.fullmatch(line) else None
            parent = active = None
            continue
        if GROUP.fullmatch(label) and ((note and NOTE_GROUP.match(line)) or (not note and chapter is not None)):
            parent = block['index']
            active = None
        elif parent is not None and (topic := TOPIC.fullmatch(label)):
            active = dict(field=topic[1],positions=[i for i in (chapter,parent,block['index']) if i is not None],body=[])
            current_sections.append(active)
        elif NUMBERED.match(line) or block.get('heading_level') is not None or SECTION.match(line):
            parent = active = None
        elif active is not None:
            active['body'].append(block)
    return current_sections,corrections


def supported_detail(key, value, end):
    """Test the actual value after the label independently for each type of disclosure."""
    if not value or UNCERTAIN.search(value):
        return False
    if key=='适用日期':
        match = re.fullmatch(r'(\d{4})[年./-](\d{1,2})[月./-](\d{1,2})(?:日)?(?:起)?',value)
        if not match:
            return False
        try:
            return date(*map(int,match.groups())) <= date.fromisoformat(end)
        except ValueError:
            return False
    if key=='影响':
        return bool(re.search(r'\d(?:[\d,.]*\d)?(?:亿元|万元|元|%|个百分点)',value) or
                    re.search(r'(?:无(?:任何|重大|实质性?)?影响|(?:不产生|未产生|不构成)(?:重大|实质性?)?影响|不影响.{1,24})$',value))
    return bool(re.search(r'采用|改用|计量|确认|执行|调整|重分类|重述|折旧|摊销|由.{1,30}改为|变更为|会计准则',value))


def section_statement(body, issuer, field, start, end):
    states, details = set(), {}
    ambiguous = False
    attached = False
    issuer_context = True
    for block in body:
        line = compact(block.get('text'))
        if not line:
            if 'rows' in block:
                attached = False
            continue
        # A printed paragraph may switch from the issuer to another speaker and back.
        pieces = re.split(r'(?<=[。；;])', block['text'])
        for piece in pieces:
            raw = piece.strip().strip('。；;')
            normalized = compact(raw)
            if not normalized:
                continue
            other = OTHER_PARTY.search(normalized) or LEGAL_PARTY.search(normalized.replace(issuer,'发行人'))
            if (retracted(normalized,field) or UNSUITABLE.search(normalized) or source_override(normalized,issuer,start,end)
                    or LIMITED.search(normalized) and (other or OLD_PERIOD.search(normalized))):
                ambiguous = True
            if other or OLD_PERIOD.search(normalized):
                issuer_context = attached = False
                continue
            split = re.split(r'[,，:：](?=(?:(?:本次|该项|上述)?(?:变更)?(?:具体|实际)?(?:内容|执行日期|适用日期|生效日期|影响)|对))', raw,maxsplit=1)
            state = declaration(split[0],issuer)
            if state and state[0]==field:
                if not issuer_context and not issuer_named(split[0],issuer):
                    attached = False
                    continue
                issuer_context = True
                states.add(state[1])
                attached = state[1]
                if len(split)==1:
                    continue
                raw,normalized = split[1],compact(split[1])
            if PROSPECTIVE.search(normalized):
                # A separately qualified date/amount does not invalidate adjacent actual disclosures.
                if not DETAIL.match(PROSPECTIVE.sub('',normalized)):
                    attached = False
                continue
            actual_detail = DETAIL.match(normalized)
            if actual_detail and attached:
                key = DETAIL_NAMES[actual_detail[1] or actual_detail[2]]
                if not supported_detail(key,normalized[actual_detail.end():],end):
                    continue
                if key in details and details[key]!=raw:
                    ambiguous = True
                details[key] = raw
            else:
                # Attribution does not survive intervening prose, including an unrecognized new speaker
                # or historical period. Another explicit issuer statement may start its own details.
                attached = False
                if field in normalized and ('变更' in normalized or '调整' in normalized):
                    ambiguous = True
    return (set() if ambiguous else states), details


def source_claims(sources, start, end):
    claims = defaultdict(list)
    for rel, blocks in sources.notes:
        cover = cover_refs(blocks, sources.issuer, end)
        if not cover or not any(report_period(raw, start, end) for b in blocks if b['index'] in cover
                                for _, _, raw in periods(b.get('text'))):
            continue
        first_chapter = next((b['index'] for b in blocks if NOTE_GROUP.match(compact(b.get('text')))),len(blocks))
        if any(UNSUITABLE.search(compact(b.get('text'))) or source_override(compact(b.get('text')),sources.issuer,start,end)
               for b in blocks if b['index']<first_chapter):
            continue
        sections,corrections = field_sections(blocks, sources.issuer, note=True)
        for section in sections:
            field = section['field']
            refs = {f'{rel}#docx/p/{i}' for i in [*cover,*section['positions']]}
            refs.update(f"{rel}#docx/p/{b['index']}" for b in section['body'] if b.get('text','').strip())
            states,details = section_statement(section['body'],sources.issuer,field,start,end)
            # A later paragraph in the same issuer's note may explicitly withdraw an earlier declaration.
            for name,index in corrections:
                if name==field and index>section['positions'][-1]:
                    states.clear()
                    refs.add(f'{rel}#docx/p/{index}')
            claims[field].append((states,details,refs))
    return claims


def source_override(line, issuer, start, end):
    if not OTHER_SCOPE.search(line):
        return False
    if line.startswith(('本期','当期')):
        parsed = periods(line)
        return len(parsed) != 1 or not report_period(parsed[0][2], start, end)
    return re.split('[:为]',line,maxsplit=1)[-1].rstrip('。') != issuer


def source_state(claims):
    states = set().union(*(s for s,_,_ in claims))
    if len(states)==1 and all(len(s)==1 for s,_,_ in claims):
        return next(iter(states))
    return None


def result_text(field, claims, window):
    state = source_state(claims)
    if state is None:
        contradictory = len(set().union(*(s for s,_,_ in claims)))>1
        why = '附注同时载有发生变更与无变更的陈述' if contradictory else '现有附注表述未能确认该项结论'
        text = f'{window}发行人{field}是否变更待核实，{why}。'
        return text, text
    if state:
        text = f'据财务报表附注，{window}发行人发生{field}变更。'
        missing = []
        for key in DETAIL_KEYS:
            versions = {details[key] for _,details,_ in claims if key in details}
            if len(versions)==1:
                text += versions.pop()+'。'
            else:
                missing.append(key)
        if not missing:
            return text,''
        text += '该项变更的'+'、'.join(missing)+'待核实。'
        return text,text
    return f'据财务报表附注，{window}发行人未发生{field}变更。', ''


def reconcile_dated(original, dated, field, claims, span, end):
    """Keep earlier declarations and compare their cumulative intervals with the current source."""
    statement, gap = result_text(field,claims,span)
    state = source_state(claims)
    same = [d for d in dated if d.end==end and d.state is state]
    include = not same
    notices = []
    summary = []
    if same and state is True:
        prior = defaultdict(set)
        current = defaultdict(set)
        for d in same:
            for key, wording in d.details:
                prior[key].add(wording)
        for _, details, _ in claims:
            for key, wording in details.items():
                current[key].add(compact(wording))
        differing, missing = [], []
        for key in DETAIL_KEYS:
            if len(prior[key])>1 or len(current[key])>1 or current[key] and prior[key] and current[key].isdisjoint(prior[key]):
                versions = '；'.join(sorted(prior[key] | current[key]))
                differing.append(f'{key}分别载为“{versions}”')
            if len(current[key])==1 and not current[key].issubset(prior[key]):
                include = True
            if not current[key] and not prior[key]:
                missing.append(key)
        # A previous delivery may already disclose more verified details than the new note.
        gap = ''
        if missing:
            pending = '该项变更的'+'、'.join(missing)+'待核实。'
            gap = f'{span}发行人发生{field}变更。{pending}'
            if not any(set(missing)<=set(d.pending) for d in same):
                include = True
        if differing:
            notices.append(f'{span}的{field}变更明细存在不同表述：'+'；'.join(differing)+'，相关明细待核实。')

    if state is None and compact(statement) not in compact(original):
        include = True
    text = original
    if include and compact(statement) not in compact(original):
        text += statement
    conflicts = [d for d in dated if state is not None and d.state is not None and d.state!=state and
                 (d.end==end or d.end[:4]==end[:4] and d.end<end and d.state)]
    if conflicts:
        for d in conflicts:
            direction = '发生' if d.state else '未发生'
            summary.append(f'原稿载明{d.span}发行人{direction}{field}变更。')
        summary.append(statement)
        notices.append(f'原稿与本期附注对{span}累计期间的变更披露存在冲突，实际发生期间及相关附注待核实。')
    elif gap:
        summary.append(gap)
    for d in dated:
        if (d.end<end or d in conflicts) and d.pending:
            summary.append(f'{d.span}已披露的{field}变更，其'+'、'.join(d.pending)+'待核实。')
    for notice in notices:
        if compact(notice) not in compact(text):
            text += notice
        summary.append(notice)
    return text,''.join(dict.fromkeys(summary))


def bind(builder, blocks):
    window = current_window(builder)
    rules = [r for r in builder.knowledge if '中期依据对应报表与附注' in r['text']]
    if not window or not rules or any(re.search('已废止|已失效|本期不适用|取消适用|不再适用',r['text']) for r in rules):
        return
    before,end,start,stop = window
    sources = builder.facts.component_shares
    sites,_ = field_sections(blocks, sources.issuer)
    if not sites:
        return
    statement_refs,sheets = statement_evidence(builder,end)
    if not sheets:
        return
    claims = source_claims(sources,start,end)
    span = f'{start.year}年1-{stop.month}月'
    for site in sites:
        field = site['field']
        body = site['body']
        assertions = [(b,claim) for b in body if (claim:=original_field(b.get('text',''),field,sources.issuer,before,end))]
        if (not claims[field] or len(assertions)!=1 or
                any(DISPUTED.search(compact(b.get('text'))) or UNSUITABLE.search(compact(b.get('text'))) for b in body)):
            continue
        (anchor,(old_field,already_dated)), = assertions
        original = anchor['text']
        sibling = [b for other in sites if other['field']==old_field and other['positions'][:-1]==site['positions'][:-1]
                   for b in other['body'] if b is not anchor and b.get('text')==original]
        if already_dated:
            text,gap = reconcile_dated(original,already_dated,field,claims[field],span,end)
        else:
            text,gap = result_text(field,claims[field],span)
            if old_field==field or not sibling:
                text = f'数据截至{before}的原稿载明：“{original}”{text}'
        positions = [*site['positions'],anchor['index'],*(b['index'] for b in sibling)]
        refs = {sources.para(i) for i in positions}
        refs.update(statement_refs, *(r for _,_,r in claims[field]))
        refs.add('input.json#target/details/target_reporting_periods')
        loc = f"docx/p/{anchor['index']}"
        if any(o['location']==loc and o['kind']=='replace' for o in builder.operations):
            continue
        extra=dict(row_label=field,period=end,disclosed_gap=bool(gap),gap_summary=gap)
        status = 'unchanged' if text==original else 'ready'
        builder.add(status,KIND,loc,original,'interim_accounting_change',refs=sorted(refs),
                    rules=rules,new=text,extra=extra)
        if status=='ready':
            builder.operations[-1].update(host_authorized=True,field_binding=dict(kind=KIND,old=original,new=text))


def verifies(physical, stored, op, actual, original):
    if (physical!=stored or physical['kind']!=KIND or physical['old']!=original or
            physical['expected']!=actual or not physical['evidence']):
        return False
    if physical['status']=='unchanged':
        return op is None and actual==original
    return bool(physical['status']=='ready' and op and op['kind']=='replace' and
                op['obligation_id']==physical['id'] and op['location']==physical['location'] and
                op['old']==original and op['new']==actual and set(op['evidence'])==set(physical['evidence'])
                and op.get('host_authorized') is True and op.get('field_binding')==dict(kind=KIND,old=original,new=actual))
