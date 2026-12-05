"""Apply the supplied exchange rule to consolidated, independently dated balance-sheet lines."""
import re
from decimal import Decimal

from .direct_balance_change_coverage import coverage, plan_text, printed_component, printed_paragraphs
from .direct_balance_change_notes import explanation
from .direct_component_note import AmbiguousNote, cent, require
from . import direct_equity_change_analysis as equity_change
from .direct_income_formulas import book_proof, historic_proof, numeric
from .direct_narrative_series import agrees
from .direct_note_schedule_rollforward import actual_sources, header_basis_safe
from .direct_note_period_limits import column_definition, independent_source, source_columns
from .direct_obligations_narrative import dated
from .direct_source_facts import UNIT_SCALE, amount, compact, label_key
from .direct_statement_schedules import statement_comparator

PERCENT=r'(超过|不低于)?(\d+(?:\.\d+)?)%(以上)?'
TRIGGER=re.compile(r'对最近一年及最近一期末占总资产'+PERCENT+r'的资产项目、占总负债'+PERCENT+
                   r'的负债项目及变化幅度'+PERCENT+r'的项目核对分析')
TOTAL={'资产':'资产总计','负债':'负债合计'}
NUMBERING=re.compile(r'^(?:第[一二三四五六七八九十百\d]+[章节]|\([一二三四五六七八九十百\d]+\)|[一二三四五六七八九十百\d]+[、.)])+')
OUTLINE=(r'^第.{1,8}[章节]',r'^[一二三四五六七八九十百]+[、.]',r'^\([一二三四五六七八九十百]+\)',
         r'^\d+[、.]',r'^\(\d+\)',r'^\d+\)')
SECTION=re.compile(r'(?P<side>资产负债|(?:非流动|流动)?(?:资产|负债)|所有者权益|股东权益)(?:(?:结构|构成|变动)(?:与变动情况)?)?分析')
SUBACCOUNT=re.compile(r'^(?:其中|加:|减:)|原值$|累计折旧$|减值准备$|总计$|合计$')
APPLICANT=r'(?:本次(?:发行|申报|申请)|本项目|本发行人)'
RULE_ID=r'(?:第?3\.7\.3(?:条)?|重大资产(?:负债)?变动规则)'
EXCLUDED=re.compile(APPLICANT+r'(?:明确)?(?:不适用|无需适用|豁免适用)[^。,;]{0,40}'+RULE_ID+
                    '|'+RULE_ID+r'[^。,;]{0,30}(?:对|于)'+APPLICANT+r'(?:不适用|已豁免)')

def rule_for(builder):
    if builder.data['target'].get('market')!='sse':
        return
    if any(EXCLUDED.search(compact(item['text'])) for item in builder.knowledge):
        return
    valid=[]
    for r in builder.knowledge:
        line=compact(r['text'])
        match=TRIGGER.search(line)
        if not match or '上交所3.7.3要求分析变动及原因' not in line or re.search('不(?:应|需|适用)|已废止|已失效',line):
            continue
        specs=[]
        for i in (1,4,7):
            prefix,num,suffix=match.group(i,i+1,i+2)
            if bool(prefix)==bool(suffix):break
            specs.append((Decimal(num),prefix!='超过'))
        if len(specs)==3:valid.append((tuple(specs),r,'零/负基数复核' in line))
    if valid and len({(v[0],v[2]) for v in valid})==1:
        return valid[0][0],[v[1] for v in valid],valid[0][2]

def eligible(value,total,limit):
    boundary,inclusive=limit
    return total>0 and (value*100>=total*boundary if inclusive else value*100>total*boundary)

def original_side(sources,historical,metric):
    idx,row,_=map(int,historical['source'].rsplit('/',3)[1:])
    table=sources.blocks[idx]
    names=[label_key(r[0]) for r in table['rows']]
    require(names.count(metric)==1)
    equity=equity_change.original_row(sources,table,row)
    if equity:
        return equity
    require(not SUBACCOUNT.search(compact(table['rows'][row][0])))
    limits=[(names.index(k),kind) for kind,k in TOTAL.items() if names.count(k)==1 and row<names.index(k)]
    require(limits)
    end,side=min(limits)
    section=side
    for r in reversed(table['rows'][:row]):
        title=compact(r[0]).rstrip(':')
        if title in ('流动'+side,'非流动'+side):
            section=title
            break
    return side,section,sources.cell(table,end,0)

def current_pair(sources,key,day,prior):
    refs=set()
    dated_facts=[]
    for candidate in sources.series.formal_current(key,'consolidated',day,'point','balance'):
        if '#xlsx/' not in candidate['source']:
            continue
        try:
            local=book_proof(sources,candidate,key,day,'point','balance')
        except AmbiguousNote:
            continue
        previous=statement_comparator(sources,key,day,'point',local,fact=candidate)
        dated_facts.append((cent(numeric(candidate)),cent(previous),candidate))
        refs.update(local)
    require(len({(v,p) for v,p,_ in dated_facts})==1)
    value,earlier,fact=dated_facts[0]
    historical=sources.principal(key,prior,True)
    require(historical and agrees(earlier/UNIT_SCALE[historical['unit']],historical['value']))
    refs.update(historic_proof(sources,historical,key,'point'))
    actual_sources(sources,refs)
    return value,earlier,fact,historical,refs

def finance_anchors(blocks,issuer,metrics):
    result={}
    side=member=heading=None
    separate_entity=None
    in_finance=False
    for b in blocks:
        if 'rows' in b or b.get('toc_entry'):continue
        line=compact(b.get('text',''))
        if not line:continue
        if equity_change.CHAPTER.match(line):
            in_finance=bool(equity_change.FINANCE.fullmatch(line))
        if (b.get('entity_section') or {}).get('name',issuer)!=issuer:
            side=member=heading=None
            continue
        stripped=NUMBERING.sub('',line)
        is_heading=b.get('heading_level') is not None or len(line)<=60 and stripped!=line and not re.search('[。;]',line)
        if is_heading:
            rank=next((i for i,pattern in enumerate(OUTLINE) if re.match(pattern,line)),None)
            level=b.get('heading_level')
            if separate_entity is not None:
                outer_rank,outer_level=separate_entity
                peer=(rank is not None and outer_rank is not None and rank<=outer_rank)
                plain_peer=(rank is None and outer_rank is None and level is not None and outer_level is not None
                            and level<=outer_level and not SECTION.fullmatch(stripped) and stripped not in metrics)
                if peer or plain_peer:
                    separate_entity=None
            if re.search(r'(?:担保人|担保方|子公司|关联方|母公司|公司本部).*?(?:财务|结构|分析)|(?:备考|模拟)财务',stripped):
                if separate_entity is None:
                    separate_entity=(rank,level)
            elif re.match(r'(?:发行人|'+re.escape(issuer)+r')(?:合并)?(?:财务|资产负债)',stripped):
                separate_entity=None
            if separate_entity is not None:
                side=member=heading=None
                continue
            section=SECTION.fullmatch(stripped)
            if section:
                side='权益' if equity_change.EQUITY_SECTION.fullmatch(section['side']) else section['side']
                member=None;heading=b['index']
            elif in_finance and re.fullmatch(r'(?:发行人)?管理层讨论(?:与|及|和)分析',stripped):
                side='管理层讨论';member=None;heading=b['index']
            elif side and stripped in metrics:
                member=stripped;heading=b['index']
            elif side and re.match(r'^\(\d+\)|^\d+\)',line):
                # Another account or one of its sub-items. The financial
                # section remains in force for the next sibling account.
                member='';heading=None
            elif side and b.get('heading_level') is None:
                # Numbered prose inside a financial account is not a new
                # management discussion or an issuer scope boundary.
                continue
            else:
                side=member=heading=None
            continue
        if side is None or (b.get('entity_section') or {}).get('name',issuer)!=issuer:
            continue
        if side=='管理层讨论':
            choices=result.setdefault((side,None),[])
            if not equity_change.discussion_paragraph(line,issuer,choices,heading):
                side=member=heading=None
                continue
            choices.append((b,heading))
            continue
        if (not heading or not re.search('发行人|本公司|本集团|公司|报告期内|最近|截至|截止',line) or
                not re.search('[。;]',line) or not header_basis_safe([[line[:24]]],issuer,'consolidated')
                or re.match(r'^(?:.{0,8}母公司|担保人|担保方|子公司|关联方)',line)):
            continue
        if member is None or member in line:
            result.setdefault((side,member),[]).append((b,heading))
    return result

def amount_text(value):
    return f'{value:,.2f}元'

def text_for(metric,day,current,prior,previous,side,total,why,covered,share_required,business,*,period_conflict=False):
    diff=current-previous
    move='增加' if diff>0 else '减少'
    parts=[]
    if 'balance' not in covered:
        parts.append('余额为'+amount_text(current))
    adding_share=share_required and 'share' not in covered
    if adding_share:
        fraction=current*100/total
        pct='不足0.01%' if 0<fraction<Decimal('0.01') else f'{fraction:.2f}%'
        parts.append(f'占总{side}的比例为{pct}')
    change_subject='余额' if adding_share else ''
    comparison=f'{change_subject}较{int(prior[:4])}年末'
    if 'delta' not in covered:
        parts.append(comparison+(move+amount_text(abs(diff)) if diff else '持平'))
    if 'rate' not in covered:
        base_subject='余额的' if adding_share and 'delta' in covered else ''
        if previous==0:
            parts.append(base_subject+'年初基数为零，不计算变动率')
        elif previous<0:
            parts.append(base_subject+'年初基数为负，变动率待核')
        elif diff:
            qualifier=comparison if 'delta' in covered else ''
            parts.append(f'{qualifier}{"增幅" if diff>0 else "降幅"}为{abs(diff)*100/previous:.2f}%')
    composition='' if 'reason' in covered else why
    reason=''
    if diff and 'business_reason' not in covered:
        if business:
            reason='据附注说明，本期变动的业务原因为'+business+'。'
        elif 'business_gap' not in covered:
            reason='变动的具体业务原因尚待核实。'
    if not parts and not composition and not reason:
        return ''
    lead=f'截至{dated(day,"point")}，发行人合并口径{metric}'
    if parts:
        return lead+'，'.join(parts)+'。'+composition+reason
    if composition:
        lead+=('的本期变动构成待核实。' if period_conflict else '的变动构成如下。')
        return lead+composition+reason
    if business:
        return lead+'的业务原因为'+business+'。'
    return lead+'的具体业务原因尚待核实。'

def bind(builder,blocks):
    rule=rule_for(builder)
    if not rule:return
    levels,rules,review_base=rule
    rules=[*rules,*(v for v in builder.knowledge if re.search('区分计算结果与业务原因|计算差额不证明业务原因',compact(v['text'])))]
    sources=builder.facts.component_shares
    keys=set(sources.series.original)
    anchors=finance_anchors(blocks,sources.issuer,keys)
    if not anchors:return
    plan=plan_text(builder)
    days=sorted(builder.targets.get('consolidated',()),reverse=True)
    if not days:return
    # Each year-end needs its own dated statement; an interim opening column
    # alone cannot certify the prior year's opening balance.
    recent=days[0]
    for day in [d for d in days if d==recent or d==str(int(recent[:4])-1)+'-12-31']:
        prior=str(int(day[:4])-1)+'-12-31'
        totals={}
        for side,key in TOTAL.items():
            try:totals[side]=current_pair(sources,key,day,prior)
            except AmbiguousNote:continue
        for metric in sorted(keys):
            try:
                current,previous,fact,old,refs=current_pair(sources,metric,day,prior)
                side,section,total_ref=original_side(sources,old,metric)
                equity=side=='权益'
                total,total_refs,share_required=None,set(),False
                if not equity:
                    require(side in totals and total_ref)
                    total,_,den,_,total_refs=totals[side]
                    require(total>0 and fact['source'].rsplit('/',1)[0]==den['source'].rsplit('/',1)[0])
                    share_required=eligible(current,total,levels[0 if side=='资产' else 1])
                require(share_required
                        or eligible(abs(current-previous),previous,levels[2])
                        or review_base and previous<=0 and current!=previous)
                sites=(((side,metric),(side,None),('管理层讨论',None)) if equity else
                       ((section,metric),(side,metric),('资产负债',metric),(section,None),(side,None),('资产负债',None)))
                key=next((k for k in sites if anchors.get(k)),None)
                choices=anchors.get(key)
                require(choices)
            except AmbiguousNote:
                continue
            why,note_refs,business,business_refs,gross,operands=explanation(sources,fact,metric,day,current,previous,equity=equity)
            composition_conflict=''
            statement=''
            if equity:
                why,note_refs,composition_conflict,statement,unverified=equity_change.reconcile_schedule(
                    sources,fact,metric,day,current,previous,why,note_refs,gross)
                if unverified is not None:
                    operands=unverified
            note_refs=set(note_refs)
            definitions=set()
            disclosed_operands=set()
            if operands:
                if gross is not None and gross.endpoint_limits:
                    definitions.update(gross.endpoint_limits)
                    disclosed_operands.update(operands)
                columns=source_columns(sources,day)
                for ref in operands:
                    field=columns.get(ref)
                    if field is None:continue
                    if (gross is not None and field.scope and '权益变动表' not in field.scope
                            and '资产负债表' not in field.scope):
                        if gross.endpoint_limits:
                            definitions.add(column_definition(field))
                            note_refs.update(field.refs)
                        continue
                    if witness:=independent_source(builder.facts,field,day):
                        note_refs.add(witness)
                    else:
                        definitions.add(column_definition(field))
                        note_refs.update(field.refs)
                        if gross is not None:
                            disclosed_operands.add(ref)
            period_conflict=bool(definitions)
            composition_supported=bool(why or statement) and not period_conflict
            if equity and not (why or statement):
                why=composition_conflict or '本期变动的具体构成尚待核实。'
            covered=coverage(choices,plan,sources,metric,day,prior,current,previous,side,total,statement+why,fact['source'])
            business_supported=bool(business or 'business_reason' in covered)
            table_refs=set()
            if period_conflict:
                qualification=(f'以下明细按附注列示，其用途及金额是否归属于截至{dated(day,"point")}的报告期仍待核实。'
                               if gross is not None else f'以下构成按附注自身列示，两列所示变动是否适用于{dated(day,"point")}仍待核实。')
                why=statement+'附注列明'+'；'.join(sorted(definitions))+'。'+qualification+why
                covered.pop('reason',None)
            else:
                why,table_refs=printed_component(sources,choices,builder.operations,metric,day,prior,statement+why)
            full=text_for(metric,day,current,prior,previous,side,total,why,{},share_required,business,period_conflict=period_conflict)
            identical=next(((b,ev) for b,txt,ev in printed_paragraphs(choices,plan) if full in txt),None)
            if identical:
                b,ev=identical
                covered.update({part:{sources.para(b['index']),*ev} for part in ('balance','share','delta','rate','reason')})
                covered['business_reason' if business_supported else 'business_gap']={sources.para(b['index']),*ev}
            disclosure=text_for(metric,day,current,prior,previous,side,total,why,covered,share_required,business,period_conflict=period_conflict)
            anchor,heading=next(((b,n) for b,n in choices if identical and b['index']==identical[0]['index']),choices[0])
            existing=not disclosure
            location=f'docx/p/{anchor["index"]}'
            documentary_gap=not business_supported and current!=previous
            gap_detail={}
            note_usage={} if gross is None else dict(note_period_usage=sorted(operands),
                                                      note_period_disclosed=sorted(disclosed_operands))
            if period_conflict:
                gap_detail['gap_summary']=disclosure or full
            elif equity and (documentary_gap or not composition_supported):
                missing='、'.join(k for k,absent in (('变动构成',not composition_supported),('具体业务原因',documentary_gap)) if absent)
                gap_detail['gap_summary']=f'截至{dated(day,"point")}，发行人合并口径{metric}较{int(prior[:4])}年末变动，{missing}尚待核实。'+composition_conflict
            builder.add('unchanged' if existing else 'ready','balance_change_analysis',location,anchor['text'],
                        'balance_change_exchange_rule',refs=sorted({*refs,*total_refs,total_ref,*note_refs,*table_refs,*business_refs,
                                    *(v for values in covered.values() for v in values),sources.para(heading),sources.para(anchor['index'])}),
                        rules=rules,new=anchor['text'] if existing else disclosure,op='insert_after',
                        extra=dict(row_label=metric+'@'+day,account=metric,period=day,disclosed_gap=documentary_gap or bool(gap_detail),
                                   composition_supported=composition_supported,business_reason_supported=business_supported,**gap_detail,
                                   placement='already_satisfied' if existing else 'account_supplement' if key[1] else 'new_account_analysis',
                                   already_printed=sorted(covered),**note_usage))
