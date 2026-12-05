"""Keep a dated departure and its then-current vacancy in the original governance disclosure."""
import re
from datetime import date

from .direct_component_note import cover_refs
from .direct_issuer_representative import excluded_blocks
from .direct_source_facts import compact


REASON = 'historical_governance_risk_basis'
BINDING = 'historical_governance_risk_paragraph'
CHAPTER = re.compile(r'^第[一二三四五六七八九十百\d]+[章节]')
ORDINAL = re.compile(r'^(?:\([一二三四五六七八九十百\d]+\)|[一二三四五六七八九十百\d]+[、.])')
DETAIL = re.compile(r'(?:发行人(?:的)?)?(?:管理|治理|公司治理)(?:结构)?风险')
ROLE = r'董事长|副董事长|总经理|监事会主席'
DATE = re.compile(r'(\d{4})年(\d{1,2})月(?:(\d{1,2})日)?')
UNCERTAIN = re.compile('示例|范例|假设|若|如果|预计|计划|拟|传闻|不实|未经核实|撤销|撤回|作废|否认')
FOREIGN = re.compile('子公司|担保人|担保方|母公司|控股股东|受托管理人|承销商|其他公司|第三方')
FRAMED = re.compile('截至|截止|原稿|原募集说明书|当时|彼时|前次披露|前述时点|签署日|签署之日')
VACANCY = (r'(?:、董事)?(?:职位|职务|岗位|席位|人选)?(?:仍|尚|暂时)?'
           r'(?:空缺|暂缺|缺位|尚未(?:任命|委任|到任|到位|明确|产生)|尚待任命|未获任命|'
           r'在(?:任命|委任|选任|选聘)(?:程序|流程|过程)中)')
TARGET = 'input.json#target/details/target_reporting_periods'
RETRACTED = re.compile('(?:通知|决定|任免|前述事项|上述事项|上述说法|离任说法).{0,16}(?:作废|撤回|撤销|有误|不实|被否认)')
OWNER = r'(?:发行人|本公司)'
PROHIBIT = re.compile(r'(?:废止|停止|暂停|停用|禁止|不能|不得|不再|不应|无需|不适用)(?:继续)?(?:按|将|对|执行|适用|采用|要求|使用|应用|进行|启用|依据|落实|援引|套用)*[“"]?$')
REVOKE = re.compile(r'^[”"]?(?:的)?(?:旧版|旧有|旧|原有|原)?(?:规则|规定|政策|要求|指引|做法|条款)?(?:现|均|已|予以|正式|已经|暂时)*(?:废止|失效|作废|停用|撤销|不再适用|不适用|不得(?:用于|适用|执行)|禁止执行)')
TIME_EDIT_BAN = re.compile(r'^(?:(?:本期|本次|本项目|现行)(?:规则|项目)?[:：]?)?'
                           r'(?:严禁|禁止|不得|不允许|停止|暂停)(?:对|将)?'
                           r'(?:历史(?:公司)?治理(?:风险)?(?:披露|段落|表述)?|治理(?:风险)?历史披露)'
                           r'(?:的)?(?:作出|作|进行|实施|加以)?(?:时点|时态|时间归属)'
                           r'(?:改写|调整|修改|限定|重写)(?:操作|处理)?$')
DIRECTIVES = {
    '保留仍成立的历史风险': ('治理风险历史时点限定','历史风险保留'),
    '任职/监事安排仍须当期核验': ('任职/监事安排的当期核验','当期任职核验'),
    '重大事项最后回写': ('重大事项回写',),
}


def rule_refs(rules, text):
    witnesses=set()
    for rule in rules:
        for clause in re.split('[。,;\n]',compact(rule['text'])):
            if re.search('示例|反例|假设',clause):
                continue
            if text=='保留仍成立的历史风险' and TIME_EDIT_BAN.fullmatch(clause):
                return set()
            for subject in (text,*DIRECTIVES.get(text,())):
                for mention in re.finditer(re.escape(subject),clause):
                    before=clause[:mention.start()]
                    ban=PROHIBIT.search(before)
                    if (ban and not before[:ban.start()].endswith(('未','不','无需'))) or REVOKE.match(clause[mention.end():]):
                        return set()
                    if subject==text:
                        witnesses.add(rule['source'])
    return witnesses


def departure(sentence, issuer, end):
    line = compact(sentence).replace(issuer,'发行人')
    dates = DATE.findall(line)
    if len(dates)!=1 or UNCERTAIN.search(line):
        return None
    change = re.search(r'(?:^|[,：:])(?P<person>[\u3400-\u9fff·]{2,6}?)(?:同志|先生|女士)?'
                       r'不再担任(?:发行人|本公司)(?:的)?(?P<role>'+ROLE+r')(?:的)?职务[。.]?$',line)
    if not change:
        return None
    year,month,day = dates[0]
    try:
        when = date(int(year),int(month),int(day or '1'))
    except ValueError:
        return None
    if when.isoformat()>end:
        return None
    return (int(year),int(month),int(day or '0')),change['person'],change['role']


def local_vacancy(line,role,prior_status):
    """Bind the time expression to the issuer's own status clause and exact office."""
    parts=re.split('[,;]',line)
    marker=next((i for i,p in enumerate(parts) if '目前' in p),None)
    if marker is None:
        return False
    clause=parts[marker].removesuffix('。')
    if clause=='目前' and marker+1<len(parts):
        marker+=1
        clause=parts[marker]
    target=re.compile(r'^(?:但(?:是)?(?:在)?|因(?:为)?|由于)?(?:公司|发行人|本公司)?'
                      r'(?:目前)?(?:发行人|本公司)?(?:新任|下任|继任|候任)?'+role+VACANCY)
    # A conditional charter provision is a rule of succession, not an actual vacancy.
    def actual(part):
        hit=target.match(part)
        return bool(hit and not re.search(r'若|假设|章程|规定|如(?:果)?|一旦|'
                   r'^(?:时|期间由|的情况下由)|(?:已|已经)(?:结束|解决|消除)',part[hit.end():]))
    if actual(clause) and re.search(OWNER,clause):
        return True
    # A list following the issuer's board headcount can contain director classes,
    # followed by the successor's status. An unrelated intervening clause breaks that link.
    if re.match(r'^'+OWNER+r'(?:目前)?董事会(?:由|设有|共有|现有)',clause):
        for part in parts[marker+1:]:
            if actual(part):
                return True
            if not re.fullmatch(r'(?:其中|其中有|包括)?[零〇一二两三四五六七八九十百\d]+名(?:内外部|内部|外部|职工|独立|执行)?董事',part):
                break
    # In the historical conditional risk conclusion, its concessive first clause
    # refers to the same issuer and the following clause names the existing vacancy.
    if prior_status and re.match(r'^(?:虽然|虽|尽管)'+OWNER+r'目前(?:公司)?(?:治理|经营|运作|运行)',clause):
        return any(target.match(p) and re.search(r'如(?:果)?|若|倘|持续|长期',p) for p in parts[marker+1:marker+2])
    return False


def qualified_paragraph(text, issuer, end):
    """Only time-qualify the vacancy after the event. Keep every date and conditional conclusion."""
    sentences = re.findall(r'[^。！？!?]+[。！？!?]?|[。！？!?]',text)
    events = [(i,e) for i,s in enumerate(sentences) if (e:=departure(s,issuer,end))]
    if len(events)!=1 or RETRACTED.search(text):
        return None
    at,event = events[0]
    role = event[2]
    vacancy = re.compile('(?<!副)'+role+VACANCY)
    has_status = False
    dated_status = False
    for i in range(at+1,len(sentences)):
        raw = sentences[i]
        line = compact(raw).replace(issuer,'发行人')
        # A later, independently dated appointment starts a new chronology.
        if DATE.search(line) and role in line and re.search(r'(?:任命|聘任|就任|出任|接任|获任|补选)',line) and not vacancy.search(line):
            break
        if (DATE.search(line) and line.startswith('截至') and not FOREIGN.search(line)
                and re.search(OWNER+role+VACANCY,line)):
            dated_status=True
        if (raw.count('目前')!=1 or not vacancy.search(line) or FRAMED.search(line) or DATE.search(line)
                or FOREIGN.search(line) or re.search('示例|假设|传闻|不实|撤回|否认|有限公司',line)):
            continue
        if not local_vacancy(line,role,has_status):
            continue
        has_status = True
        sentences[i] = raw.replace('目前','在原募集说明书披露时')
    new = ''.join(sentences)
    return (event,new) if has_status or dated_status else None


def sites(blocks, issuer, end):
    section = None
    chapter = subsection = None
    dated_context = False
    for block in blocks:
        if block.get('toc_entry'):
            continue
        line = compact(block.get('text',''))
        if not line:
            continue
        title = CHAPTER.sub('',line)
        if CHAPTER.match(line) or line in ('重大事项提示','风险因素','风险提示及说明','目录','释义'):
            section = ('summary' if title=='重大事项提示' else
                       'detail' if title in ('风险因素','风险提示及说明','风险提示') else None)
            chapter,subsection = block['index'],None
            dated_context = False
            continue
        if section is None:
            continue
        if block.get('heading_level') is not None or len(line)<55 and ORDINAL.match(line) and not re.search('[。;:]',line):
            label = ORDINAL.sub('',line)
            dated_context = False
            if section=='detail':
                subsection = block['index'] if DETAIL.fullmatch(label) else None
            else:
                subsection = block['index'] if re.fullmatch(r'(?:与发行人(?:主体)?相关的|与发行人有关的|涉及发行人(?:主体)?的?)重大事项',label) else None
            continue
        if subsection is None or block.get('entity_section',{}).get('name') not in (None,issuer):
            continue
        if (len(line)<90 and FRAMED.search(line) and re.search('如下|以下|下列',line)
                and re.search('治理|任免|董事|监事|管理层',line)):
            dated_context = True
        if dated_context:
            continue
        result = qualified_paragraph(block['text'],issuer,end)
        if result:
            yield section,block,(chapter,subsection,block['index']),*result


DAY=r'(?P<day>\d{4}年\d{1,2}月\d{1,2}日|\d{4}-\d{2}-\d{2})'
PERSON=r'(?P<name>[\u3400-\u9fff]{2,6}(?:[·•][\u3400-\u9fff]{1,6})?)'
OFFICE=r'(?P<role>'+ROLE+r')'
APPOINT=re.compile(DAY+r',?(?:(?:发行人|公司|本公司)(?:的)?)?'
                   r'(?:股东(?:会|大会)?|董事会)(?:决定|决议)?(?:正式)?(?:任命|聘任|选举)'
                   +PERSON+r'(?:为|担任)'+OWNER+r'(?:的)?'+OFFICE+r'(?:职务)?')
INCUMBENT=re.compile(r'截至'+DAY+r',?'+OWNER+r'(?:的)?(?:现任|在任)?'+OFFICE+
                     r'(?:(?P<vacancy>(?:职位|岗位|席位)?(?:仍然|仍|尚|为)?(?:空缺|暂缺|缺位))|(?:现任)?(?:为|由)'+PERSON+r'(?:担任)?)')
INCUMBENT_FIRST=re.compile(r'截至'+DAY+r',?'+PERSON+r'(?:担任|在任)'+OWNER+r'(?:的)?'+OFFICE)
NOT_NAME=re.compile('未|不详|拟|待定|候选|候任|代行|暂代|代理|可能|或|空缺|暂无|计划|推荐|姓名|先生|女士')
WITHDRAWN=re.compile(r'(?:上述|前述|该项|该|此项)(?:(?:董事长|副董事长|总经理|监事会主席)(?:的)?)?'
                     r'(?:人事)?(?:任命|任职记载|任职披露|任职决定)(?:已经|已)?(?:被|予以)?(?:撤销|撤回|作废|更正)[。]?')


def current_record(text,issuer,old,end):
    line=compact(text).removesuffix('。').replace(issuer,'发行人')
    appointment=APPOINT.fullmatch(line)
    m=appointment or INCUMBENT.fullmatch(line) or INCUMBENT_FIRST.fullmatch(line)
    if not m or (m['name'] and NOT_NAME.search(m['name'])):
        return None
    fields=re.fullmatch(r'(\d{4})[年-](\d{1,2})[月-](\d{1,2})日?',m['day'])
    try:
        day=date(*(int(part) for part in fields.groups())).isoformat()
    except ValueError:
        return None
    if not (old<day<=end if appointment else day==end):
        return None
    return m['role'],'appointment' if appointment else 'incumbent',day,m['name'] or '空缺'


def documented_roles(sources,old,end):
    records={}
    for rel,blocks in sources.notes:
        cover=cover_refs(blocks,sources.issuer,end)
        if not cover:
            continue
        excluded=excluded_blocks(blocks,end)
        owner_refs=[f'{rel}#docx/p/{i}' for i in cover]
        own=True
        recent={}
        # A retraction belongs to a physical record in this attachment.
        local=[]
        for b in blocks:
            raw=b.get('text','').strip()
            line=compact(raw)
            if not line or b.get('toc_entry'):
                continue
            ref=f'{rel}#docx/p/{b["index"]}'
            if m:=re.fullmatch(r'(?:公司名称|企业名称|报告主体):(.+)',line):
                own=m[1]==sources.issuer
                owner_refs=[*(f'{rel}#docx/p/{i}' for i in cover),ref]
                recent.clear()
                continue
            if b['index'] in excluded or not own:
                recent.clear()
                continue
            if re.search('假设|例如|示例|传闻|据称|未经证实|不属实|引述|[“”「」]',line):
                recent.clear()
                continue
            for sentence in re.findall(r'[^。！？!?]+[。！？!?]?',raw):
                claim=compact(sentence)
                named=re.search(ROLE,claim)
                role=named[0] if named else None
                if WITHDRAWN.fullmatch(claim):
                    kinds=('appointment','incumbent') if '任职决定' in claim else (
                        'appointment' if '任命' in claim else 'incumbent',)
                    matches=[recent[k,role] for k in kinds if (k,role) in recent]
                    if matches:
                        last=max(matches)
                        local[last]=None
                        recent={key:idx for key,idx in recent.items() if idx!=last}
                elif item:=current_record(sentence,sources.issuer,old,end):
                    office,kind,*_=item
                    recent[kind,office]=recent[kind,None]=len(local)
                    local.append((item,sentence.strip().rstrip('。')+'。',{ref,*owner_refs}))
                elif CHAPTER.match(claim) or ORDINAL.match(claim) or b.get('heading_level') is not None:
                    recent.clear()
                elif re.search('任命|聘任|选举',claim):
                    # The next unqualified reference can now refer to this other appointment.
                    recent.pop(('appointment',None),None)
                    recent.pop(('appointment',role),None)
                elif named and re.search('在任|担任|现任|空缺',claim):
                    recent.pop(('incumbent',None),None)
                    recent.pop(('incumbent',role),None)
        for entry in local:
            if entry:
                item,printed,refs=entry
                records.setdefault(item,(printed,set()))[1].update(refs)
    return records


def add_current(text,role,records):
    observed={}
    statements=[]
    refs=set()
    for (office,kind,day,name),(printed,evidence) in sorted(records.items(),key=lambda row:(row[0][2],row[0][1])):
        if office==role:
            refs.update(evidence)
            observed.setdefault((kind,day),set()).add(name)
            if compact(printed) not in compact(text):
                statements.append(printed)
    note='财务报表附注载明，'+''.join(statements) if statements else ''
    conflicts=[f'{day}的{role}'+('任命记录' if kind=='appointment' else '在任情况')
               for (kind,day),names in observed.items() if len(names)>1]
    gap='附注对'+'、'.join(conflicts)+'的记载不一致，须按相应时点的有效任职文件核对，在任情况待核实。' if conflicts else ''
    return text+note+(gap if gap not in text else ''),gap,refs


def bind(builder, blocks):
    risk = rule_refs(builder.knowledge,'保留仍成立的历史风险')
    appointments = rule_refs(builder.knowledge,'任职/监事安排仍须当期核验')
    summary = rule_refs(builder.knowledge,'重大事项最后回写')
    advances = {(old,end) for (_,old),end in builder.pairs.items() if old<end}
    if len(advances)!=1 or not risk or not appointments:
        return
    sources = builder.facts.component_shares
    detail = {}
    old,end=next(iter(advances))
    found = list(sites(blocks,sources.issuer,end))
    records = documented_roles(sources,old,end) if found else {}
    for section,block,positions,event,new in found:
        if section=='detail':
            detail.setdefault(event,set()).update(sources.para(i) for i in positions)
    from .direct_historical_identity_disclosures import emit
    for section,block,positions,event,new in found:
        if event not in detail or section=='summary' and not summary:
            continue
        refs = {sources.para(i) for i in positions} | detail[event] | risk | appointments | {TARGET}
        if section=='summary':
            refs |= summary
        new,gap,note_refs=add_current(new,event[2],records)
        emit(builder,sources,f"docx/p/{block['index']}",block['text'],new,REASON,'历史任免后的治理风险披露',gap,refs|note_refs,BINDING)
