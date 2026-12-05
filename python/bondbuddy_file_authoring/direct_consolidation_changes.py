"""Update the original in-period control-change discussion independently of the closing roster."""
import re
from datetime import date,timedelta

from .direct_balance_change_disclosures import NUMBERING, OUTLINE
from .direct_component_note import AmbiguousNote
from .direct_interim_audit_status import FINANCE, current_window, report_period
from .direct_obligations_narrative import dated
from .direct_relationship_disclosures import LEGAL, attached_disclosure, note_perimeters, p_ref
from .direct_source_facts import DATE, compact, periods


SUBHEAD=re.compile(r'(?:财务报表)?合并(?:财务报表)?范围(?:的)?(?:变化|变动|变更)(?:情况)?')
NOTE_TOP=re.compile(r'(?:合并财务报表范围|合并范围(?:的)?(?:变更|变化|变动))')
PARTY=r'(?:发行人|本集团|本公司)'
EMPTY=r'(?:无变化|未(?:曾)?发生(?:变化|变更|变动)|没有发生(?:变化|变更|变动))'
RULE=re.compile(r'合并范围变化(?:应当|应|需)?单列')
WITHDRAWN=re.compile(r'撤回|撤销|作废|尚待|有误|更正|示例|备考|模拟|未经确认|以另行|不再适用')


def historical_anchor(blocks,issuer,old):
    finance=False
    section=None
    anchors=[]
    for b in blocks:
        line=compact(b.get('text',''))
        if not line or b.get('toc_entry'):
            continue
        if re.match(r'^第.{1,8}[章节]',line):
            finance=bool(FINANCE.fullmatch(line))
            section=None
        if not finance:
            continue
        if (b.get('entity_section') or {}).get('name',issuer)!=issuer:
            section=None
            continue
        rank=next((i for i,p in enumerate(OUTLINE) if re.match(p,line)),None)
        if section and rank is not None and rank<=section[0]:
            section=None
        if SUBHEAD.fullmatch(NUMBERING.sub('',line)):
            section=(rank if rank is not None else 0,b['index'])
        if section and len(periods(line))==1 and periods(line)[0][:2]==(old,'flow') and re.search(
                PARTY+r'(?:的)?合并(?:财务报表)?范围',line.replace(issuer,'发行人')):
            anchors.append((b,section[1]))
    return anchors[0] if len(anchors)==1 else None


def current_declarations(notes,issuer,start,end):
    claims={}
    movements={}
    qualified=False
    visited=set()
    for rel,blocks,cover in notes:
        active=False
        company_chapter=False
        excluded=False
        for b in blocks:
            line=compact(b.get('text')).replace(issuer,'发行人')
            title=NUMBERING.sub('',line)
            if not line:
                continue
            if re.match('^(?:附录|示例|附表样本|附件|参考样本)',line):
                break
            chapter=re.match(r'^[一二三四五六七八九十]+[、.]',line)
            if chapter and len(line)<70 and '。' not in line:
                excluded=bool(re.search('担保人|其他主体|子公司资料|母公司|示例|模拟|备考|关联方',title))
                company_chapter=title in ('公司基本情况','发行人基本情况','集团基本情况')
                active=False
            if (b.get('entity_section') or {}).get('name',issuer)!=issuer or excluded:
                active=False
                continue
            if NOTE_TOP.fullmatch(title) and (company_chapter or chapter and SUBHEAD.fullmatch(title)):
                active=True
                heading=b['index']
                continue
            if title!=line and not re.search('[。;]',line):
                active=False
            if not active:
                continue
            if WITHDRAWN.search(line):
                qualified=True
            stamps=periods(line)
            prefix=DATE.match(line)
            if not prefix or len(stamps)!=1 or not report_period(prefix[0],start,end):
                continue
            statement=line[prefix.end():].lstrip(',').rstrip('。')
            if not re.fullmatch(PARTY+r'(?:的)?合并(?:财务报表)?范围'+EMPTY,statement):
                changed=re.fullmatch(PARTY+r'(?:于本期)?因(取得|丧失)对(.+?)的控制权[,，]?(?:将其|该公司)?(纳入|不再纳入)合并范围',statement)
                if not changed or not LEGAL.fullmatch(changed[2]) or (changed[1]=='取得')!=(changed[3]=='纳入'):
                    if re.match(PARTY,statement) and '合并范围' in statement:
                        qualified=True
                    continue
                movements.setdefault(changed[2],set()).add(changed[1])
            refs={p_ref(rel,n) for n in [*cover,heading,b['index']]}
            claims.setdefault(statement,set()).update(refs)
            visited.update(refs)
    no_change=any(re.fullmatch(PARTY+r'(?:的)?合并(?:财务报表)?范围'+EMPTY,s) for s in claims)
    if qualified or not claims or no_change and movements or any(len(events)>1 for events in movements.values()):
        return '',False,visited
    return '。'.join(claims),no_change,visited


def bind_period_changes(builder,blocks,notes):
    rules=[r for r in builder.knowledge if RULE.search(compact(r['text'])) and not re.search(
        '无需|不应|不得|不再|不适用|已废止',compact(r['text']))]
    window=current_window(builder)
    if not rules or not window:
        return
    old,end,start,_=window
    src=builder.facts.component_shares
    found=historical_anchor(blocks,src.issuer,old)
    if not found:
        return
    anchor,heading=found
    claim,complete,refs=current_declarations(notes,src.issuer,start,end)
    refs.update((src.para(anchor['index']),src.para(heading),'input.json#target/details/target_reporting_periods'))
    gap=''
    if claim:
        text=f'{dated(end,"flow")}，当期财务报表附注明确记载：{claim}。'
        if not complete:
            gap=f'{dated(end,"flow")}合并范围变动清单的完整性及控制权变动的具体日期，尚待期间变动台账和交割文件核实。'
            text+=gap
    else:
        before=date.fromisoformat(old)+timedelta(days=1)
        gap=(f'{before.isoformat()}至{end}是否取得或丧失控制、涉及主体及实际控制变动日期，'
             '尚待取得期间合并范围变动台账、股权或控制权交割文件及相关决议核实。')
        text=''
        try:
            roster,positions=note_perimeters(notes,src.issuer,end)
        except AmbiguousNote:
            pass
        else:
            text=roster.partition('，分别为')[0]+'。该清册反映期末范围。'
            refs.update(positions)
        text+=gap
    existing=attached_disclosure(src,[],anchor,text)
    b=existing or anchor
    builder.add('unchanged' if existing else 'ready','issuer_relationship_disclosure',f'docx/p/{b["index"]}',b['text'],
            'consolidation_changes_in_period',refs=sorted(refs|{src.para(b['index'])}),rules=rules,op='insert_after',
            new=text,extra=dict(row_label='期间合并范围变化',disclosed_gap=bool(gap),gap_summary=gap))
