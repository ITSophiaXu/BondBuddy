"""Reconcile outstanding bond carrying values across issuance, repayment and maturity schedules."""
import re
from datetime import date
from decimal import Decimal

from . import direct_note_schedule_rollforward as schedule
from . import direct_receivable_concentration as ranked
from .direct_asset_note_disclosures import current_balances
from .direct_component_note import AmbiguousNote, EMPTY, cent, cover_refs, reference, relevant_schedules, require
from .direct_liability_notes import DUE, dates_of, due_values, note_groups, printed_rows
from .direct_narrative_series import agrees
from .direct_source_facts import COMPANY, DATE, UNIT_SCALE, amount, compact, periods


OPEN_HEAD=('债券名称','面值','发行日期','债券期限','发行金额','年初余额(含一年内到期)')
FLOW_HEAD=('债券名称','本期发行','溢折价摊销','本期偿还','一年内到期非流动负债','期末余额')
TERM_GAP='（发行期限与本期附注所列日期不同，待核）'


def term_dates(line):
    """Return two real contractual dates, independent of date separator."""
    fmt=r'((?:19|20)\d\d)[年.\-/](\d{1,2})[月.\-/](\d{1,2})日?'
    tokens=re.fullmatch(fmt+r'(?:至|到|[-—–~～])'+fmt,compact(line))
    require(tokens)
    parts=[int(x) for x in tokens.groups()]
    try:
        start,end=date(*parts[:3]),date(*parts[3:])
    except ValueError:
        require(False)
    require(start<end)
    return start,end


def schedule_groups(sources,end):
    found=[]
    for rel,blocks in sources.notes:
        cover=cover_refs(blocks,sources.issuer,end)
        if not cover:
            continue
        # These labels introduce a horizontally split schedule. Other declarations
        # stay in the stream so their period, scope and units are still checked.
        skipped={b['index'] for b in blocks if compact(b.get('text','')) in
                 ('应付债券的增减变动','应付债券增减变动','接上表:(续)','续表:(续)')}
        kept=[b for b in blocks if b['index'] not in skipped]
        groups=relevant_schedules(kept,sources.issuer,'应付债券',None,end,item_schedule='summary',
                                  classify=lambda _:None)
        for g in groups:
            require(len(g['summary'])==1)
            entries=g['summary'][0]
            require(entries)
            lower=max(g['refs']);upper=max(t['index'] for t,_,_ in entries)
            refs={f'{rel}#docx/p/{i}' for i in [*cover,*g['refs'],*(i for i in skipped if lower<i<upper)]}
            found.append((rel,entries,refs))
    require(len(found)==1)
    return found[0]


def columns(rel,entries,shape,numeric,refs):
    parts=[entry for entry in entries if tuple(compact(s) for s in entry[0]['rows'][0])==shape]
    head,unit,rows=ranked.schedule_rows(rel,parts,refs)
    ranked.cite(rel,parts,rows,list(range(len(head))),refs)
    result={}
    for _,_,row in rows:
        key=compact(row[0])
        require(key and key not in result)
        fields={}
        for c in numeric:
            val=amount(row[c])
            require(val is not None or compact(row[c]) in EMPTY)
            fields[c]=val*unit if val is not None else None
        result[key]=(fields,row)
    require(list(result)[-1]=='合计' and len(result)>1)
    total,_=result.pop('合计')
    for c in numeric:
        values=[fields[c] for fields,_ in result.values() if fields[c] is not None]
        require(sum(values)==(total[c] or 0) and (not values or total[c] is not None or all(v==0 for v in values)))
    return result,total


def read_balances(sources,end):
    rel,entries,refs=schedule_groups(sources,end)
    opening,base_totals=columns(rel,entries,OPEN_HEAD,(1,4,5),refs)
    flows,flow_totals=columns(rel,entries,FLOW_HEAD,(1,2,3,4,5),refs)
    require(set(opening)==set(flows))
    noncurrent,book=current_balances(sources,'应付债券',end)
    current,due_book=current_balances(sources,DUE,end)
    due_rel,group,due_refs=note_groups(sources,DUE,end)
    require(due_rel==rel)
    refs.update(book|due_book|due_refs)
    due=printed_rows(rel,group['summary'][0],refs)
    due_bonds=due.get('一年内到期的应付债券')
    require(due_bonds and all(v is not None for v in due_bonds))
    parents=[pair for key,pair in due.items() if key.startswith('一年内到期的') or key=='应付利息']
    require(all(cent(sum(pair[i] for pair in parents if pair[i] is not None))==cent(v) for i,v in enumerate(current)))
    require(due['合计'][0]==current[0] and flow_totals[4]==due_bonds[0] and flow_totals[5]==noncurrent[0])
    if cent(due['合计'][1])!=cent(current[1]):
        # A conflicting printed opening total can be isolated only when the original
        # schedule independently reproduces that exact discrepancy and every component.
        proofs=[]
        for table in sources.blocks.values():
            if not table.get('rows'):
                continue
            try:
                topic,kind,unit,local,_=schedule.historical_context(sources,table)
            except AmbiguousNote:
                continue
            if (topic,kind)!=(DUE,'liability_detail'):
                continue
            axis=dates_of(table)
            old=[day for day in axis if sources.series.pairs.get(('consolidated',day))==end and day!=end]
            require(len(old)==1)
            _,_,difference=due_values(sources,table,unit,local,axis,old[0],end)
            require(difference and Decimal(difference['published_opening_total'])==cent(due['合计'][1]))
            proofs.append(local)
        require(len(proofs)==1)
        refs.update(proofs[0])
    require(base_totals[5]==noncurrent[1]+due_bonds[1])
    members={}
    for name,(opening_fields,raw) in opening.items():
        face,issued,first=(opening_fields[i] for i in (1,4,5))
        require(face is not None and face>0 and issued is not None and issued>0)
        movements,_=flows[name]
        issue,amort,repaid,short,long=(movements[i] for i in range(1,6))
        require(first is not None or issue is not None)
        require(all(v is None or v>=0 for v in (first,issue,repaid,short,long)))
        # A blank is supported only in a reconciled rollforward whose remaining
        # side is known, including a fully repaid bond with no residual balance.
        total=(first or 0)+(issue or 0)+(amort or 0)-(repaid or 0)
        require(total>=0 and total==(short or 0)+(long or 0) and (short is not None or long is not None or repaid))
        term=term_dates(raw[3])
        issued_on=periods(raw[2])
        require(len(issued_on)==1 and issued_on[0][1]=='point' and
                issued_on[0][0]<=min(end,term[1].isoformat()) and term[0].isoformat()<=end)
        stamp=DATE.fullmatch(compact(raw[2]))
        issue_day=issued_on[0][0] if stamp and (stamp['d'] or stamp['iso_d']) else None
        members[name]=dict(current=short or Decimal(0),noncurrent=long or Decimal(0),total=total,
                           face=face,issue_amount=issued,term=term,issue_day=issue_day)
    schedule.actual_sources(sources,refs)
    return members,refs


def issuer_definitions(sources,refs):
    names={sources.issuer,'发行人','本公司'}
    meanings={}
    for table in sources.blocks.values():
        for r,row in enumerate(table.get('rows',())):
            if len(row)!=3 or compact(row[1])!='指':
                continue
            labels=set(re.split(r'[/、,]',compact(row[0])))
            definition=compact(row[2])
            try:
                cells={reference(sources.base,table,r,c,True) for c in range(3)}
            except AmbiguousNote:
                cells=set()
            for label in labels:
                meanings.setdefault(label,{}).setdefault(definition,set()).update(cells)
            if cells and '发行人' in labels and definition==sources.issuer:
                names.update(labels)
                refs.update(cells)
    return {n for n in names if n and set(meanings.get(n,{sources.issuer}))=={sources.issuer}},meanings


TABLE_ID=re.compile(r'^表\d+(?:[-.－]\d+)*')
HISTORY_TITLE=re.compile(r'^(?:表\d+(?:[-.－]\d+)*[:.、]?)?发行人(?:及其子公司)?已发行(?:债务融资工具|公司债券|企业债券|债券)(?:情况|明细)表?$')
HISTORY_UNIT=re.compile(r'单位[:为](?:人民币)?(亿元|万元|千元|元)(?:[、,/](?:%|百分比))?$')


def legal_issuer(label,meanings):
    values=meanings.get(label,{})
    if not values and COMPANY.search(label):
        return label,set()
    if len(values)==1:
        name,refs=next(iter(values.items()))
        if refs and COMPANY.search(name) and not re.search(r'[、,;。]',name):
            return name,refs
    return None,set()


def issue_history(sources,labels=None):
    """Read only explicitly titled issuer or group issuance histories with local units."""
    for history in sources.blocks.values():
        rows=history.get('rows')
        if not rows or history.get('entity_section',{}).get('name') not in (None,sources.issuer):
            continue
        head=[compact(v) for v in rows[0]]
        if (len(head)!=6 or head[0] not in ('债券名称','债券简称') or head[1]!='发行人'
                or head[2] not in ('发行期限','债券期限') or head[3]!='发行规模'
                or head[4] not in ('票面利率/回售调整后利率','发行利率','票面利率')
                or head[5]!='截至本募集说明书签署日偿还情况'):
            continue
        near=schedule.schedule_context(sources,history)
        if len(near)<2:
            continue
        (title_idx,title),(unit_idx,unit)=near[-2:]
        if not HISTORY_TITLE.fullmatch(title.replace(sources.issuer,'发行人')) or not (scale:=HISTORY_UNIT.fullmatch(unit)):
            continue
        for r,row in enumerate(rows[1:],1):
            if len(row)!=len(head) or compact(row[0]) in ('合计','总计') or (labels is not None and compact(row[0]) not in labels):
                continue
            refs={sources.para(title_idx),sources.para(unit_idx)}
            try:
                refs.update(reference(sources.base,history,i,c,True) for i in (0,r) for c in range(len(head)))
            except AmbiguousNote:
                continue
            yield compact(row[0]),row,UNIT_SCALE[scale[1]],title,refs


ISSUE_SECTION=re.compile(r'(?:前次|历次|历史|已发行|存续).{0,30}(?:债券|发行|募集资金)|'
                        r'(?:债券|债务融资工具).{0,15}(?:发行及偿还|发行情况|发行记录|发行历史)')
ILLUSTRATIVE=re.compile(r'假设|假定|假如|如果|倘若|示例|举例|模拟|预测|情景|情境')
SCOPE_DENIAL=re.compile(r'(?:^|(?<=[,。;!?]))(?P<scope>以下|下列|下述|下文|本节|本段|本小节)(?P<subject>[^,。;!?]*?)'
                        r'(?:并非|不是|不代表|不构成|不反映|不作为|非)[^,。;!?]*?(?:实际|真实)[^,。;!?]*?发行')
COLLECTIVE_SUBJECT=re.compile(r'(?:所述|所列|列示|记载|引用|所载|相关|上述|有关|所涉及|全部|内容|文字|说明|表述|描述|数据|'
                              r'材料|情况|案例|事项|记录|公司债券|债券|发行|均|皆|仅|均不|及|和|与|的)*')
ISSUE_DAY=r'\d{4}年\d{1,2}月\d{1,2}日'
EXPLICIT_CORRECTION=re.compile(rf'(?:实际发行日(?:期)?(?:为|是|[:])?|发行日(?:期)?(?:更正|修正)为)({ISSUE_DAY})')
ORIGINAL_PLAN=re.compile(r'(?:发行日(?:期)?)?(?:为|系|是)?(?:原定|原计划|原拟|拟定)(?:的)?(?:发行)?(?:日(?:期)?)?')
ISSUE_DOCUMENT=r'(?:发行结果公告|发行公告|债券发行文件|发行文件)'
ISSUE_SOURCE=re.compile(rf'(?:另)?(?:据|根据|依据|按照)(?:《(?P<subject>[^》,。;!?]*?){ISSUE_DOCUMENT}》|'
                        rf'(?:该券|本次|该期)?(?:的)?{ISSUE_DOCUMENT})(?:所述|所载|记载|披露)?')
ISSUE_REFERENCE=r'(?:前述|上述|该券|本券|该债券|本债券)(?:发行记录(?:中)?|债券)?(?:的)?'
WITHDRAWN=re.compile(r'(?:上述|前述|该|此)(?:日期)?(?P<what>更正|修正|说法|记录|结论)(?:已经|已)?(?:被|予以)?(?:撤回|撤销|否认|作废)')
ISSUE_SUBJECT=r'(?:(?:该|本|此|前述|上述)(?:次|期|笔)?(?:公司债券|债券|券)?的?)?'
SAME_ISSUANCE=re.compile(r'^(?:该|本|此|前述|上述)(?:次|期|笔)?(?:公司债券|债券|券)?的?发行')
ISSUE_CANCELLED=re.compile(
    rf'{ISSUE_SUBJECT}发行(?:事项|安排|计划|工作)?(?:已经|已|被|予以|正式|最终|决定|确认)*(?:取消|撤销|终止|未实施|未完成|未成功)|'
    rf'{ISSUE_SUBJECT}(?:实际上?|最终|并|确实)*(?:未(?:能|曾)?(?:实际|成功|完成|实施|进行)?|没有(?:实际|完成)?|并非实际)'
    r'发行(?:该券|本券|该债券|本期债券)?|'
    r'(?:发行人|本公司)(?:已)?否认(?:已|曾|实际)?发行(?:该券|本券|该债券|本期债券)|'
    rf'(?:发行人|本公司)?(?:已|决定|最终|正式)*(?:取消|撤销|终止)了?{ISSUE_SUBJECT}发行')
WRONG_RECORD=re.compile(r'(?:(?:原稿|原文)(?:中)?(?:所述|所载|所列|列示的|记载的)?|上述|前述|原|该|此)?'
                        r'(?:实际)?(?:发行记录|发行日期|发行日|发行时间|发行陈述|发行信息)(?:的)?(?:记载|披露|陈述|说法|表述)?'
                        r'(?:有误|错误|不准确|不属实|不实|已作废|应予更正|尚待核实|无法核实)|'
                        r'(?:原稿|上述|前述)(?:陈述|记录)?(?:并)?非实际发行记录')
TRANCHE=re.compile(r'第([一二三四五六七八九十百零〇两\d]+)期')


def instrument_key(instrument):
    if {'“':'”','‘':'’','"':'"','《':'》'}.get(instrument[:1])==instrument[-1:]:
        return instrument[1:-1]
    return instrument


def issue_source_for(clause,instrument):
    source=ISSUE_SOURCE.fullmatch(clause)
    if not source:
        return False
    subject=(source['subject'] or '').removesuffix('的')
    return not subject or instrument_key(subject)==instrument_key(instrument)


def issue_event_day(m,tail):
    """Only direct qualifications of this dated issuance can replace its stated day."""
    name=re.escape(instrument_key(m['instrument']))
    named=re.compile(rf'(?:“{name}”|‘{name}’|《{name}》|"{name}"|{name})(?:的)?')
    original_supported=True
    local=True
    corrected=set()
    for clause in re.split(r'[,。;!?]',tail):
        if not clause:
            continue
        clause=re.sub(r'^(?:但是|但|然而|不过)','',clause,count=1)
        clause=re.sub(r'^(?:发行人|本公司)(?:已确认|确认|澄清|已核实)[:]?','',clause,count=1)
        clause=re.sub(r'^(?:本段|本节|下文|以下)(?:所述|所列|所载)(?:的)?','',clause,count=1)
        if subject:=named.match(clause):
            local=True
            clause=clause[subject.end():]
        elif named.search(clause) and ISSUE_CANCELLED.fullmatch(named.sub('该券',clause,count=1)):
            return None
        if not local:
            continue
        if ISSUE_CANCELLED.fullmatch(clause):
            return None
        if withdrawn:=WITHDRAWN.fullmatch(clause):
            if withdrawn['what'] in ('更正','修正') or withdrawn['what'] in ('说法','结论') and corrected:
                corrected.clear()
            else:
                original_supported=False
            continue
        bare=re.sub('^'+ISSUE_REFERENCE,'',clause,count=1)
        if WRONG_RECORD.fullmatch(clause) or WRONG_RECORD.fullmatch(bare) or ORIGINAL_PLAN.fullmatch(bare):
            original_supported=False
        elif correction:=EXPLICIT_CORRECTION.fullmatch(bare):
            corrected.add(correction[1])
        elif issue_source_for(clause,m['instrument']) or SAME_ISSUANCE.match(clause) or clause in ('经核查','经核实','经复核','经查'):
            continue
        else:
            # Later unnamed qualifications inherit this intervening subject, not the issuance above.
            local=False
    if len(corrected)==1:
        return next(iter(corrected))
    return m['day'] if original_supported and not corrected else None


def historical_issue_statements(sources,event):
    """Keep factual issuance sections and read qualifications through the end of each event."""
    sections=[]
    masked_depth=None
    for block in sources.blocks.values():
        if block.get('toc_entry') or 'text' not in block:
            continue
        line=compact(block['text'])
        statements=list(SCOPE_DENIAL.finditer(line))
        denials=[m for m in statements if COLLECTIVE_SUBJECT.fullmatch(m['subject'])]
        paragraph_only=any(m['scope']=='本段' for m in denials)
        following=next((m for m in denials if m['scope']!='本段'),None)
        depth=block.get('heading_level')
        if depth is None and not statements and len(line)<80 and ISSUE_SECTION.search(line) and not re.search(r'[。;!?,]',line):
            depth=1
        if depth is not None:
            while sections and sections[-1][0]>=depth:
                sections.pop()
            sections.append((depth,block['index'],bool(ISSUE_SECTION.search(line)),
                             bool(ILLUSTRATIVE.search(line) or following or not statements and '并非实际' in line)))
            if masked_depth is not None and depth<=masked_depth:
                masked_depth=None
            continue
        inherited_mask=masked_depth is not None
        if following:
            masked_depth=sections[-1][0] if sections else 0
            line='' if following['scope'] in ('本节','本小节') else line[:following.start()]
        if paragraph_only:
            continue
        if ILLUSTRATIVE.search(line):
            if re.match(r'^(?:以下|本节|下文|假设|模拟|情景|示例|例如|举例)',line):
                masked_depth=sections[-1][0] if sections else 0
            continue
        if (inherited_mask or not any(s[2] for s in sections) or any(s[3] for s in sections)
                or block.get('entity_section',{}).get('name') not in (None,sources.issuer)):
            continue
        events=[]
        for m in event.finditer(line):
            coordinated=bool(events and line[events[-1].end():m.start()] in (',',';'))
            if not m['actor'] and not coordinated:
                continue
            if m['actor'] and line[m.start()-1:m.start()]==',' and not coordinated:
                prefix=re.split(r'[,。;!?]',line[:m.start()-1])[-1]
                if not issue_source_for(prefix,m['instrument']):
                    continue
            if m['amount'] is None and line[m.end():].startswith(',发行规模'):
                continue
            events.append(m)
        for i,m in enumerate(events):
            tail=line[m.end():events[i+1].start() if i+1<len(events) else len(line)]
            printed=issue_event_day(m,tail)
            if printed is None:
                continue
            days=periods(printed)
            if len(days)==1:
                yield block,m,days[0][0],{sources.para(s[1]) for s in sections if s[2]}


def named_issue_statements(sources,names):
    actors='|'.join(re.escape(n) for n in sorted(names,key=len,reverse=True))
    event=re.compile(rf'(?:^|(?<=[,。;!?]))(?P<actor>{actors})?于(?P<day>{ISSUE_DAY})'
                     r'发行(?:了)?(?P<instrument>[^,。;!?]+)(?:,发行规模(?:为)?(?P<amount>[\d,.]+)'
                     rf'(?P<unit>亿元|万元|千元|元))?(?=[,。;!?]|$)')
    return historical_issue_statements(sources,event)


def disclose_issue_dates(builder,sources,table,labels,members,names,refs,end):
    """Compare an explicit issue event to the note's issue-date column, keeping the term dates separate."""
    from .direct_obligations_narrative import dated
    legal_name=re.escape(sources.issuer)
    full_title=re.compile(rf'{legal_name}(?P<year>\d{{4}})年(?:面向专业投资者)?(?:非公开|公开)发行公司债券'
                          rf'\({TRANCHE.pattern}\)')
    statements=list(named_issue_statements(sources,names))
    if not statements:
        return
    by_year={}
    complete_history=True
    for key,row,scale,caption,evidence in issue_history(sources):
        if '已发行公司债券' not in caption:
            continue
        try:
            start,_=term_dates(row[2])
        except AmbiguousNote:
            # An undated member of the issuance inventory prevents a unique year-level mapping.
            complete_history=False
            continue
        by_year.setdefault(str(start.year),[]).append((key,row,scale,evidence,start))
    findings={}
    for paragraph,m,actual_day,context in statements:
        days=periods(m['day'])
        if len(days)!=1 or days[0][0]>end or actual_day>end:
            continue
        key=instrument_key(m['instrument'])
        evidence=set(context)
        declared=None
        if m['amount'] is not None:
            number=amount(m['amount'])
            if number is None:
                continue
            declared=number*UNIT_SCALE[m['unit']]
        if key not in labels:
            title=full_title.fullmatch(key)
            if not title or declared is None or not complete_history:
                continue
            entries=by_year.get(title['year'],[])
            if len(entries)!=1:
                continue
            key,row,scale,history_refs,start=entries[0]
            explicit_tranches=TRANCHE.findall(key)
            if (full_title.fullmatch(key) or explicit_tranches and explicit_tranches!=[title[2]]):
                continue
            evidence.update(history_refs)
            # A matching contractual start corroborates the full-title/short-name link.
            # The issue date itself is asserted by the explicit verb in the original prose.
            if (start.isoformat()!=days[0][0] or key not in labels or compact(row[1]) not in names
                    or not agrees(declared/scale,row[3]) or not members[key]['issue_day']
                    or members[key]['issue_day'][:4]!=title['year']):
                continue
        if compact(table['rows'][labels.index(key)+1][1]) not in names:
            continue
        member=members[key]
        if ((declared is not None and declared!=member['issue_amount'])
                or not member['issue_day']):
            continue
        dates,proof=findings.setdefault((paragraph['index'],key),(set(),set()))
        dates.add(actual_day)
        proof.update(evidence)
    for (pos,key),(dates,evidence) in findings.items():
        paragraph=sources.blocks[pos]
        member=members[key]
        if dates=={member['issue_day']}:
            continue
        historical='、'.join(dated(d,'point') for d in sorted(dates))
        text=(f'“{key}”的发行日期存在差异。原稿前述发行记录列示{historical}，'
              f'本期合并财务报表附注的应付债券明细在“发行日期”栏记为{dated(member["issue_day"],"point")}。'
              '实际发行日期待核实，请查验该券发行结果公告。')
        anchor=paragraph
        i=pos+1
        while (next_block:=sources.blocks.get(i,{})).get('text','').startswith('“') and '”的发行日期存在差异。' in next_block['text']:
            if next_block['text']==text:
                anchor=next_block
                break
            i+=1
        existing=anchor is not paragraph
        proof=sorted(refs|evidence|{sources.para(paragraph['index']),sources.para(anchor['index'])})
        location=f"docx/p/{anchor['index']}"
        if any(o['reason']=='historical_security_issue_date_conflict' and o['location']==location and o['row_label']==key
               for o in builder.obligations):
            continue
        builder.add('unchanged' if existing else 'ready','referenced_note_conflict',location,
                    anchor['text'],'historical_security_issue_date_conflict',refs=proof,new=text,op='insert_after',
                    extra=dict(row_label=key,period=end,disclosed_gap=True,gap_summary=text))


def disclose_issuer_conflicts(builder,sources,table,idx,labels,members,names,meanings,refs,end,uncertain):
    from .direct_obligations_narrative import dated
    title=sources.blocks[idx]
    primary=TABLE_ID.match(compact(title['text']))
    claims={}
    for key,row,scale,caption,evidence in issue_history(sources,set(labels)):
        current=table['rows'][labels.index(key)+1]
        member=members[key]
        try:
            maturity=term_dates(row[2])[1]
            primary_maturity=term_dates(current[2].removesuffix(TERM_GAP))[1]
        except AmbiguousNote:
            continue
        original_rate=amount(compact(current[4]).removesuffix('%'))
        if (maturity!=member['term'][1] or primary_maturity!=maturity or not agrees(member['issue_amount']/scale,row[3])
                or original_rate is None or original_rate!=amount(compact(row[4]).removesuffix('%'))):
            continue
        identified=[]
        for label in (compact(current[1]),compact(row[1])):
            name,definition=(sources.issuer,set()) if label in names else legal_issuer(label,meanings)
            identified.append(name)
            evidence.update(definition)
        claims.setdefault(key,[]).append((*identified,caption,evidence))
    for key,records in claims.items():
        if len(records)!=1:
            continue
        primary_name,secondary_name,caption,evidence=records[0]
        if not primary_name or not secondary_name or primary_name==secondary_name:
            continue
        secondary=TABLE_ID.match(caption)
        first_title=primary[0] if primary else '存续债券表'
        second_title=secondary[0] if secondary else caption
        if key in uncertain:
            balance=f'附注列有“{key}”的合并账面余额，其归属{end}的时点待核实。'
            evidence.update(uncertain[key])
        else:
            balance=f'截至{dated(end,"point")}，“{key}”仍有合并账面余额。'
        text=(balance+f'原稿{first_title}列示发行人为'
              f'{primary_name}，{second_title}列示发行人为{secondary_name}。该券发行主体存在差异，需查验该券发行文件，实际发行主体待核实。')
        prior=sources.blocks.get(idx-1,{})
        existing=prior.get('text')==text
        anchor=prior if existing or ('存续债券' in prior.get('text','') and not prior.get('toc_entry')) else title
        proof=sorted(refs|evidence|{sources.para(anchor['index'])})
        builder.add('unchanged' if existing else 'ready','referenced_note_conflict',f"docx/p/{anchor['index']}",
                    anchor['text'],'outstanding_security_issuer_conflict',refs=proof,new=text,op='insert_after',
                    extra=dict(row_label=key,period=end,disclosed_gap=True,gap_summary=text))


def bind(builder,sources,table,unit,refs,idx):
    from .direct_obligations import relabel
    title=sources.blocks[idx]['text']
    stamp=periods(title)
    require(len(stamp)==1 and stamp[0][1]=='point')
    day=stamp[0][0]
    dates=[(before,after) for (scope,before),after in sources.series.pairs.items()
           if scope=='consolidated' and before!=after and day in (before,after)]
    require(len(dates)==1)
    before,end=dates[0]
    rows=table['rows']
    require(len(rows)>=3 and [compact(x) for x in rows[0]]==['债券名称','发行人','发行期限','发行规模','发行利率','债券净额']
            and all(len(r)==6 for r in rows) and compact(rows[-1][0])=='合计')
    names,meanings=issuer_definitions(sources,refs)
    labels=[compact(r[0]) for r in rows[1:-1]]
    refs.update(reference(sources.base,table,r,c,True) for r,row in enumerate(rows) for c in range(len(row)))
    loc=lambda r,c: reference(sources.base,table,r,c).split('#',1)[1]
    try:
        require(all(labels) and len(labels)==len(set(labels)))
        members,proof=read_balances(sources,end)
        refs.update(proof)
        outstanding={k for k,v in members.items() if v['total']>0}
        require(set(labels)==outstanding)
        for row,key in zip(rows[1:-1],labels):
            require(agrees(members[key]['face']/UNIT_SCALE[unit],row[3]) and
                    agrees(members[key]['issue_amount']/UNIT_SCALE[unit],row[3]))
        from .direct_note_period_limits import source_columns
        uncertain={}
        for ref,field in source_columns(sources,end).items():
            if ref in refs and field.axis=='期末' and field.topic=='应付债券' and field.row in labels:
                uncertain.setdefault(field.row,set()).update(field.refs)
        disclose_issuer_conflicts(builder,sources,table,idx,labels,members,names,meanings,refs,end,uncertain)
        disclose_issue_dates(builder,sources,table,labels,members,names,refs,end)
        require(all(compact(row[1]) in names for row in rows[1:-1]))
    except AmbiguousNote:
        if day==end:
            missing=[reference(sources.base,table,r,5) for r in range(1,len(rows))]
            schedule.verify_existing_column(builder,sources,table,idx,'存续债券',refs,end,5,[],missing)
        else:
            schedule.retain_table(builder,table,idx,'outstanding_bond_values_unverified',refs)
        return
    if day!=end:
        prior=[amount(row[5]) for row in rows[1:]]
        require(all(v is not None and v>=0 for v in prior) and ranked.compatible_rounded_sum(prior[:-1],prior[-1]))
    term_changes=[]
    for r,key in enumerate(labels,1):
        printed=rows[r][2]
        raw=printed.removesuffix(TERM_GAP)
        conflict=term_dates(raw)!=members[key]['term']
        if conflict or printed!=raw:
            term_changes.append((r,raw+TERM_GAP if conflict else raw,conflict))
    balances=[members[k]['total'] for k in labels]
    balances.append(sum(balances))
    conflicts=[(labels[r-1],rows[r][2].removesuffix(TERM_GAP)) for r,_,different in term_changes if different]
    if conflicts:
        from .direct_financing_terms import publish
        details='；'.join(f'“{key}”原稿为{old_term}，附注为{members[key]["term"][0].isoformat()}'
                         f'至{members[key]["term"][1].isoformat()}' for key,old_term in conflicts)
        amounts='、'.join(f'“{key}”{value/UNIT_SCALE[unit]:,.2f}{unit}' for key,value in zip(labels,balances))
        text=(f'本表所列存续债券按附注一年内到期额及非流动余额合计，{amounts}，'
              f'合计{balances[-1]/UNIT_SCALE[unit]:,.2f}{unit}。')
        if uncertain:
            text+=f'附注逐券余额归属{end}的时点待核实。'
            refs.update(ref for proof in uncertain.values() for ref in proof)
        text+='合同期限的两处记载有差异。'+details+'。请按各券发行文件核实起息日和到期日。'
        local=schedule.schedule_context(sources,table)
        unit_line=next((i for i,line in reversed(local) if i>idx and HISTORY_UNIT.fullmatch(line)),None)
        if unit_line is not None:
            publish(builder,sources,sources.blocks[unit_line],'存续债券合同期限','outstanding_security_terms',end,text,refs)
    if day==end:
        missing=[]; mismatch=[]
        for r,v in enumerate(balances,1):
            printed=rows[r][5]
            where=reference(sources.base,table,r,5)
            if amount(printed) is None:
                missing.append(where)
            elif not agrees(v/UNIT_SCALE[unit],printed):
                mismatch.append(where)
        schedule.verify_existing_column(builder,sources,table,idx,'存续债券',refs,end,5,mismatch,missing)
    else:
        entries=[('period_header',f'docx/p/{idx}',title,relabel(title,before,end,'point'),None)]
        for r,v in enumerate(balances,1):
            old=rows[r][5]
            entries.append(('table_cell',loc(r,5),old,schedule.balance_display(sources,table,r,5,v,unit,refs),None))
        schedule.stage(builder,'存续债券',entries,refs)
    for r,new,conflict in term_changes:
        old=rows[r][2]
        reason='bond_issue_term_differs_between_sources' if conflict else 'bond_issue_term_reconciled'
        builder.add('unchanged' if old==new else 'ready','table_cell',loc(r,2),old,reason,refs=sorted(refs),new=new,
                    extra=dict(statement_schedule='存续债券',disclosed_gap=conflict))
        if old!=new:
            builder.operations[-1].update(host_authorized=True,field_binding=dict(kind='retained_bond_term',old=old,new=new))
        if conflict:
            builder.limits.append(dict(location=loc(r,2),reason=reason,evidence=sorted(refs)))
