"""Reconcile printed interest paid with the named securities in the historical repayment section."""
from collections import defaultdict
from decimal import Decimal
import re
from typing import NamedTuple

from . import direct_bond_carrying_values as bonds
from .direct_bond_payment_register import verified_registers
from .direct_component_note import AmbiguousNote, EMPTY, require
from .direct_investee_note_disclosures import active_schedule, cited_rules
from .direct_note_period_limits import cited_calendar, source_columns
from .direct_note_schedule_rollforward import actual_sources
from .direct_relationship_disclosures import attached_disclosure
from .direct_source_facts import amount, compact


INTEREST = ('债券名称','年初应付利息','本期应计利息','本期已付利息','期末应付利息')
REPAYS = re.compile(r'按(?:时|期)(?:还本)?付息|按(?:时|期)兑付|按(?:时|期)支付(?:本息|利息)')
HISTORY = re.compile(r'发行人(?:及其子公司)?(?:已)?发行的?(?:公司债券|债务融资工具|企业债券).{0,16}如下表')
QUOTED = r'[“‘「《"]([^”’」》"]+)[”’」》"]'
RETRACTED = re.compile(r'(?:已(?:经)?|现|予以|确认|属记载)(?:撤回|撤销|作废|有误)|(?:说明|判断|记录)(?:有误|不实)')
UNCERTAIN = re.compile(r'假设|示例|模拟|如若|倘若|如果|预计|尚待核实|未能|不能确认|无法确认|未按|并非|不代表')
COUPON_SUBJECT = re.compile(r'付息|支付本息|偿还情况|偿付情况')
OWNER = re.compile(r'([^,、。;“”‘’「」《》"]*(?:有限责任公司|有限公司|集团公司|股份公司|合伙企业|发行人|本公司|担保人|其他公司))(?:所?发行)?的?$')
OUTSTANDING = re.compile(r'^(?:尚?未到期|正常存续|仍在存续期内|存续中)(?:$|[,。;(])')


class Interest(NamedTuple):
    accrued: Decimal | None
    paid: Decimal | None
    mark: str
    face: Decimal | None
    term: str


def historical_scope(sources, anchor, names, owners):
    """Bind the performance predicate to the named instruments in its own sentence."""
    instrument = '|'.join(re.escape(n) for n in sorted(names,key=len,reverse=True))
    # Match the entire quoted name, including unknown names. For unquoted names a
    # new boundary must be punctuation, a list conjunction, or a repayment predicate.
    token = re.compile(QUOTED + r'|(?:^|(?<=[,、:及和与]))(' + instrument +
                       r')(?=$|[,、:及和与的]|尚未|已到期|均|在债券|按[时期])')
    active = set()
    proof = set()
    for index in (anchor['index'], anchor['index']+1):
        block = sources.blocks.get(index,{})
        line = compact(block.get('text'))
        if not line or block.get('toc_entry') or block.get('heading_level') is not None:
            break
        if index != anchor['index'] and not (RETRACTED.search(line) and COUPON_SUBJECT.search(line)):
            break
        for sentence in re.split(r'[。;!?]',line):
            if UNCERTAIN.search(sentence):
                continue
            labels = set()
            quoted_subject = False
            owner_matches = True
            for part in sentence.split(','):
                tokens = list(token.finditer(part))
                prefix = part[:tokens[0].start()] if tokens else part
                owner = OWNER.search(prefix)
                if owner:
                    owner_matches = owner[1] in owners
                if tokens:
                    prior = {m[1] or m[2] for m in tokens}
                    labels = labels | prior if quoted_subject else prior
                    quoted_subject = tokens[-1].end()==len(part)
                if not owner_matches:
                    continue
                if RETRACTED.search(part) and COUPON_SUBJECT.search(sentence):
                    if labels or re.search(r'(?:上述|前述|以上|该)(?:的)?(?:按[时期]付息|付息|偿还)',sentence):
                        active.difference_update(labels or active)
                        proof.add(sources.para(index))
                elif index==anchor['index'] and REPAYS.search(part):
                    active.update(labels & names)
    return active, proof


def schedule_columns(rel, entries, shape, numeric, refs, allow_empty):
    parts=[entry for entry in entries if tuple(map(compact,entry[0]['rows'][0]))==shape]
    if allow_empty and sum(len(table['rows'])-1 for table,_,_ in parts)==1:
        head,_,rows=bonds.ranked.schedule_rows(rel,parts,refs)
        row=rows[0][2]
        if compact(row[0])=='合计':
            totals={c:amount(row[c]) for c in numeric}
            require(all(v==0 or v is None and compact(row[c]) in EMPTY for c,v in totals.items()))
            bonds.ranked.cite(rel,parts,rows,list(range(len(head))),refs)
            return {},totals
    return bonds.columns(rel,entries,shape,numeric,refs)


def interest_schedules(sources, day, *, allow_missing=False):
    rel, entries, refs = bonds.schedule_groups(sources, day)
    parts = [t for t, _, _ in entries if tuple(map(compact,t['rows'][0])) == INTEREST]
    blocks = dict(sources.notes)[rel]
    require(parts and all(active_schedule(blocks,t['index']) for t in parts))
    interests, totals = schedule_columns(rel,entries,INTEREST,(1,2,3,4),refs,allow_missing)
    principals, _ = schedule_columns(rel,entries,bonds.OPEN_HEAD,(1,4),refs,allow_missing)
    require(allow_missing or interests.keys()==principals.keys())
    actual_sources(sources, refs)
    # The table must reconcile; unprinted cells are never described as confirmed zero balances or payments.
    def movement(fields):
        return (fields[1] or 0) + (fields[2] or 0) - (fields[3] or 0) == (fields[4] or 0)
    require(movement(totals) and all(movement(values) for values, _ in interests.values()))
    rows={}
    for name,(values,raw) in interests.items():
        if name not in principals:
            continue
        principal,contract=principals[name]
        rows[name]=Interest(values[2],values[3],compact(raw[3]),principal[1],contract[3])
    printed={name:values[3] for name,(values,_) in interests.items() if values[3]}
    return rows,interests.keys()-principals.keys(),principals.keys()-interests.keys(),printed,totals[3],refs


def note_interest_rows(sources, day):
    notes,_,_,_,total,refs=interest_schedules(sources,day)
    return notes,total,refs


def interest_rows(sources, day):
    """Provide the paid-only roster and printed total used by financing disclosures."""
    notes,total,refs=note_interest_rows(sources,day)
    printed={name:note.paid for name,note in notes.items() if note.paid}
    paid={name:(value,notes[name].face,notes[name].term) for name,value in printed.items() if value>0}
    return paid,printed,total,refs


def disclosure_anchor(sources,table_id):
    after = sources.blocks.get(table_id+1, {})
    if after.get('text') and not after.get('toc_entry') and REPAYS.search(compact(after['text'])):
        return after
    title = sources.blocks.get(table_id-2, {})
    intro = sources.blocks.get(table_id-3, {})
    if (bonds.HISTORY_TITLE.fullmatch(compact(title.get('text'))) and not intro.get('toc_entry')
            and HISTORY.search(compact(intro.get('text')))):
        return intro
    return None


def bind(builder, blocks):
    rule = cited_rules(builder, 'P00219')
    fields = [r for r in builder.knowledge if 'outstanding_bonds' in r['text'] and '字段/材料' in r['text']]
    days = builder.targets.get('consolidated')
    if not rule or not fields or not days:
        return
    sources = builder.facts.component_shares
    day = max(days)
    try:
        notes, interest_only, principal_only, printed, total, refs=interest_schedules(sources,day,allow_missing=True)
    except AmbiguousNote:
        return
    issuer_refs = set()
    aliases, meanings = bonds.issuer_definitions(sources, issuer_refs)
    buckets = defaultdict(list)
    absent = defaultdict(list)
    histories = list(bonds.issue_history(sources))
    names = {name for name,*_ in histories}
    scopes = {}
    for name,row,scale,caption,proof in histories:
        issuer = compact(row[1])
        company, local = bonds.legal_issuer(issuer, meanings)
        if issuer in aliases:
            company=sources.issuer
        elif not ('及其子公司' in caption and company):
            continue
        size = amount(row[3])
        if size is None or size<=0:
            continue
        try:
            original_days=bonds.term_dates(row[2])
        except AmbiguousNote:
            continue
        if original_days[0].isoformat()>day:
            continue
        table_ids={int(v.split('#docx/t/',1)[1].split('/')[0]) for v in proof if '#docx/t/' in v}
        if len(table_ids)!=1:
            continue
        anchor=disclosure_anchor(sources,next(iter(table_ids)))
        if not anchor:
            continue
        key=anchor['index'],company
        if key not in scopes:
            owners=aliases if company==sources.issuer else {company,issuer}
            scopes[key]=historical_scope(sources,anchor,names,owners)
        named,scope_refs=scopes[key]
        note=notes.get(name)
        if note is None:
            if name in named and OUTSTANDING.match(compact(row[5])):
                if name in interest_only:
                    reason='在附注发行明细未见可核对的合同行，同名利息行的归属待核实'
                elif name in principal_only:
                    reason='在附注利息明细未见对应行，尚需核对同名发行行与原稿的合同'
                else:
                    reason='在附注发行明细与利息明细均未见对应行'
                absent[anchor['index'],name].append((reason,proof|local|scope_refs))
            continue
        if size*scale!=note.face:
            continue
        try:
            note_days=bonds.term_dates(note.term)
        except AmbiguousNote:
            continue
        if [v.year for v in original_days]!=[v.year for v in note_days] or note_days[0].isoformat()>day:
            continue
        if name in named or note.paid is not None and note.paid>0:
            terms=(original_days,note_days)
            buckets[name].append((anchor,note,terms,proof|local|scope_refs,company))
    sites=defaultdict(list)
    issuers={}
    windows={}
    for name,matches in buckets.items():
        if len(matches)==1:
            anchor, note, terms, local, issuers[name] = matches[0]
            windows[name]=(max(term[0] for term in terms), min(term[1] for term in terms))
            sites[anchor['index']].append((name,note,terms,local))
    missing_rows=defaultdict(list)
    for (index,name),matches in absent.items():
        reason=matches[0][0]
        if len(matches)>1:
            reason+='，原稿同名券的发行主体与合同对应关系待核实'
        missing_rows[index].append((name,reason,set.union(*(proof for _,proof in matches))))
    if not sites and not missing_rows:
        return
    amounts={name:notes[name].paid for name in issuers}
    confirmed,no_due,unresolved=verified_registers(sources,day,amounts,issuers,windows) if issuers else ({},{},{})
    calendar_cells=[ref for ref,field in source_columns(sources,day).items()
                    if ref in refs and field.topic=='应付债券' and field.column in INTEREST[2:4]]
    calendar=cited_calendar(sources,day,calendar_cells,refs)
    matched={name for group in sites.values() for name,_,_,_ in group}
    unmatched=printed.keys()-matched
    indices=sorted(sites.keys() | missing_rows.keys())
    first=indices[0]
    for index in indices:
        records=sites[index]
        anchor=sources.blocks[index]
        evidence=refs|issuer_refs|{sources.para(index)}
        lines=[]
        other_rows=[]
        settlements=[]
        differences=[]
        missing=[]
        for name,note,(historical_term,note_term),local in records:
            value=note.paid
            term_gap=''
            if historical_term!=note_term:
                term_gap=(f'（合同期限原稿列示{historical_term[0]}至{historical_term[1]}，'
                          f'附注列示{note_term[0]}至{note_term[1]}，待核实）')
            if value is not None and value>0:
                lines.append(f'“{name}”{value:,.2f}元'+term_gap)
            else:
                accrual=f'本期应计利息{note.accrued:,.2f}元，' if note.accrued is not None else ''
                if value is not None:
                    mark=f'实付栏列示{value:,.2f}元'
                else:
                    mark=f'实付栏列示“{note.mark}”，金额未列明' if note.mark else '实付栏为空白'
                other_rows.append(f'“{name}”{accrual}{mark}'+term_gap)
            evidence.update(local)
            if name in confirmed:
                payment_rows, refs_for_register=confirmed[name]
                evidence.update(refs_for_register)
                details='、'.join(f'{c.paid:,.2f}元（合同付息日{c.scheduled}，实际划款日{c.actual}，'
                                 +('按期' if c.actual<=c.scheduled else '迟于合同付息日')+'）' for c in payment_rows)
                settlements.append(f'“{name}”{details}')
            elif name in no_due:
                coupons,register_refs=no_due[name]
                evidence.update(register_refs)
                dates='、'.join(str(c.scheduled) for c in coupons)
                settlements.append(f'“{name}”本期无到期应付利息（完整台账列示合同付息日{dates}，应付及实付均为0.00元）')
            elif name in unresolved:
                variants, register_refs=unresolved[name]
                evidence.update(register_refs)
                descriptions=['、'.join(f'合同付息日{c.scheduled}，应付{c.due:,.2f}元、实付{c.paid:,.2f}元，'
                                        f'实际划款日{c.actual or "未列示"}' for c in rows) for rows in variants]
                reason='不同台账列示不一致' if len(variants)>1 else '台账未能核实足额付款及付款日期'
                if len(variants)==1 and value is None:
                    reason='台账实付金额与附注实付栏尚待勾稽'
                elif len(variants)==1 and sum(c.paid for c in variants[0])!=value:
                    reason='台账实付合计与附注本期已付利息不一致'
                differences.append(f'“{name}”{reason}（'+'；'.join(descriptions)+'），是否按期足额付息待核实')
            else:
                missing.append(name)
        named = [name for name,*_ in records if name in scopes[index,issuers[name]][0]]
        for name,reason,proof in missing_rows[index]:
            named.append(name)
            missing.append(name)
            other_rows.append(f'“{name}”{reason}')
            evidence.update(proof)
        text=('前述付息判断截至原募集说明书签署日。' if named else '')
        text+='发行人合并财务报表附注中，'
        if lines:
            text+='应付债券明细在“本期已付利息”栏列示'+'、'.join(lines)+'。'
        if other_rows:
            text+='；'.join(other_rows)+'。'
        shows_total=index==first and (len(printed)>1 or bool(matched-printed.keys()) or bool(absent))
        if shows_total:
            text+=(f'附注该栏合计{total:,.2f}元。' if total is not None else '附注该栏合计行未列明金额。')
            evidence.update(ref for group in sites.values() for _,_,_,proof in group for ref in proof)
            if unmatched:
                if printed.keys() & matched:
                    subtotal=sum(printed[name] for name in printed.keys() & matched)
                    text+=f'与原稿逐券核对的小计为{subtotal:,.2f}元。'
                details='、'.join(f'“{name}”{printed[name]:,.2f}元' for name in sorted(unmatched-interest_only))
                if details:
                    text+=f'未匹配至原稿偿还记录的附注列示金额为{details}，对应关系需另核。'
                if unmatched & interest_only:
                    text+='附注合计包含尚未与发行合同核对的利息行，该部分金额归属待核实。'
        if calendar:
            text+=f'附注列明{calendar}，上述附注金额归属截至{day}的报告期间待核实。'
        if settlements:
            text+=f'截至{day}，本期付息台账列示'+ '；'.join(settlements)+'。'
        if differences:
            text+='；'.join(differences)+'。'
        if missing:
            if records or shows_total and total is not None:
                text+='上述金额对应附注列报范围。'
            text+=('、'.join('“'+n+'”' for n in missing)+
                   f'截至{day}的到期应付金额、实际付款金额及所属期间、合同付息日、实际划款日及是否按期足额付息待核实，需逐券对照发行条款及付息凭证。')
        if named:
            text+='、'.join('“'+n+'”' for n in named)+'的报告期后付息情况须按期后合同付息日及付款凭证另行核对。'
        location=f'docx/p/{index}'
        siblings=[op['new'] for op in builder.operations if op['location']==location and op['kind']=='insert_after']
        existing=attached_disclosure(sources,siblings,anchor,text)
        target=existing or anchor
        evidence.add(sources.para(target['index']))
        gap=bool(missing or differences or calendar or shows_total and unmatched or any(a!=b for _,_,(a,b),_ in records))
        extra=dict(row_label='债券实付利息',period=day,disclosed_gap=gap)
        if gap:
            extra['gap_summary']=text
        builder.add('unchanged' if existing else 'ready','outstanding_bond_interest',f'docx/p/{target["index"]}',
                    target['text'],'bond_interest_settlement',refs=sorted(evidence),rules=rule+fields,
                    new=text,op='insert_after',extra=extra)
