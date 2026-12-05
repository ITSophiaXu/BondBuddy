"""Keep a dated departure and its then-current vacancy in the original governance disclosure."""
import re
from datetime import date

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
SCENARIO = re.compile('如(?:果)?|若|倘|一旦|可能|预计')
RETRACTED = re.compile('(?:通知|决定|任免|前述事项|上述事项|上述说法|离任说法).{0,16}(?:作废|撤回|撤销|有误|不实|被否认)')


def rule_refs(rules, text):
    return {r['source'] for r in rules if any(text in clause and
            not re.search('反例|示例|废止|不适用|无需|不得|禁止|不再要求',clause)
            for clause in re.split('[。；;\n]',compact(r['text'])))}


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


def qualified_paragraph(text, issuer, end):
    """Only time-qualify the vacancy after the event. Keep every date and conditional conclusion."""
    sentences = re.findall(r'[^。！？!?]+[。！？!?]?|[。！？!?]',text)
    events = [(i,e) for i,s in enumerate(sentences) if (e:=departure(s,issuer,end))]
    if len(events)!=1 or RETRACTED.search(text):
        return None
    at,event = events[0]
    role = event[2]
    vacancy = re.compile(role+VACANCY)
    has_status = False
    for i in range(at+1,len(sentences)):
        raw = sentences[i]
        line = compact(raw).replace(issuer,'发行人')
        # A later, independently dated appointment starts a new chronology.
        if DATE.search(line) and role in line and re.search(r'(?:任命|聘任|就任|出任|接任|获任|补选)',line) and not vacancy.search(line):
            break
        vacancy_claim = vacancy.search(line)
        if (raw.count('目前')!=1 or not vacancy_claim or FRAMED.search(line) or DATE.search(line)
                or FOREIGN.search(line) or re.search('示例|假设|传闻|不实|撤回|否认|有限公司',line)):
            continue
        # Qualify the issuer's status, never an illustrative vacancy or a conditional by itself.
        before_vacancy = line[:vacancy_claim.start()]
        conditional = bool(SCENARIO.search(before_vacancy))
        if (conditional and not has_status) or not re.search(r'发行人|本公司',line):
            continue
        if re.search('未(?:曾)?出现|并无|不存在|并非|没有',before_vacancy):
            continue
        has_status |= not conditional
        sentences[i] = raw.replace('目前','在原募集说明书披露时')
    new = ''.join(sentences)
    return (event,new) if has_status and new!=text else None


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


def bind(builder, blocks):
    risk = rule_refs(builder.knowledge,'保留仍成立的历史风险')
    appointments = rule_refs(builder.knowledge,'任职/监事安排仍须当期核验')
    summary = rule_refs(builder.knowledge,'重大事项最后回写')
    advances = {end for (_,old),end in builder.pairs.items() if old<end}
    if len(advances)!=1 or not risk or not appointments:
        return
    sources = builder.facts.component_shares
    detail = {}
    found = list(sites(blocks,sources.issuer,next(iter(advances))))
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
        emit(builder,sources,f"docx/p/{block['index']}",block['text'],new,REASON,'历史任免后的治理风险披露','',refs,BINDING)
