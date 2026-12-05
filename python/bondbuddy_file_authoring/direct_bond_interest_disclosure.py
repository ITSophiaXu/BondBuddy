"""Reconcile printed interest paid with the named securities in the historical repayment section."""
from collections import defaultdict
from decimal import Decimal
import re

from . import direct_bond_carrying_values as bonds
from .direct_bond_payment_register import verified_registers
from .direct_component_note import AmbiguousNote, require
from .direct_investee_note_disclosures import active_schedule, cited_rules
from .direct_note_schedule_rollforward import actual_sources
from .direct_relationship_disclosures import attached_disclosure
from .direct_source_facts import amount, compact


INTEREST = ('债券名称','年初应付利息','本期应计利息','本期已付利息','期末应付利息')
REPAYS = re.compile(r'按(?:时|期)(?:还本)?付息|按(?:时|期)兑付|按(?:时|期)支付(?:本息|利息)')
HISTORY = re.compile(r'发行人(?:及其子公司)?(?:已)?发行的?(?:公司债券|债务融资工具|企业债券).{0,16}如下表')


def interest_rows(sources, day):
    rel, entries, refs = bonds.schedule_groups(sources, day)
    parts = [t for t, _, _ in entries if tuple(map(compact,t['rows'][0])) == INTEREST]
    blocks = dict(sources.notes)[rel]
    require(parts and all(active_schedule(blocks,t['index']) for t in parts))
    interests, totals = bonds.columns(rel, entries, INTEREST, (1,2,3,4), refs)
    principals, _ = bonds.columns(rel, entries, bonds.OPEN_HEAD, (1,4), refs)
    require(set(interests) == set(principals))
    actual_sources(sources, refs)
    # The table must reconcile; unprinted cells are never described as confirmed zero balances or payments.
    def movement(fields):
        return (fields[1] or 0) + (fields[2] or 0) - (fields[3] or 0) == (fields[4] or 0)
    require(movement(totals) and all(movement(values) for values, _ in interests.values()))
    printed={name:values[3] for name,(values,_) in interests.items()
             if isinstance(values[3],Decimal) and values[3]!=0}
    paid={name:(value,principals[name][0][1],principals[name][1][3])
          for name,value in printed.items() if value>0}
    return paid,printed,totals[3],refs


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
        paid, printed, total, refs = interest_rows(sources, day)
    except AmbiguousNote:
        return
    issuer_refs = set()
    aliases, meanings = bonds.issuer_definitions(sources, issuer_refs)
    buckets = defaultdict(list)
    for name,row,scale,caption,proof in bonds.issue_history(sources,set(paid)):
        issuer = compact(row[1])
        company, local = bonds.legal_issuer(issuer, meanings)
        if issuer in aliases:
            company=sources.issuer
        elif not ('及其子公司' in caption and company):
            continue
        figure, face, term = paid[name]
        if face is None or amount(row[3]) is None or amount(row[3])*scale != face:
            continue
        try:
            original_days, note_days = bonds.term_dates(row[2]), bonds.term_dates(term)
        except AmbiguousNote:
            continue
        if [v.year for v in original_days] != [v.year for v in note_days]:
            continue
        table_ids={int(v.split('#docx/t/',1)[1].split('/')[0]) for v in proof if '#docx/t/' in v}
        if len(table_ids)!=1:
            continue
        anchor=disclosure_anchor(sources,next(iter(table_ids)))
        if anchor:
            buckets[name].append((anchor,figure,original_days!=note_days,proof|local,company))
    sites=defaultdict(list)
    issuers={}
    for name,matches in buckets.items():
        if len(matches)==1:
            anchor, money, changed, local, issuers[name] = matches[0]
            sites[anchor['index']].append((name, money, changed, local))
    confirmed,unresolved=verified_registers(sources,day,paid,issuers) if sites else ({},{})
    matched={name for group in sites.values() for name,_,_,_ in group}
    unmatched=printed.keys()-matched
    first=min(sites,default=None)
    for index, records in sites.items():
        anchor=sources.blocks[index]
        evidence=refs|issuer_refs|{sources.para(index)}
        lines=[]
        settlements=[]
        differences=[]
        missing=[]
        for name,value,changed,local in records:
            lines.append(f'“{name}”{value:,.2f}元'+('（附注与原稿的合同期限列示不同）' if changed else ''))
            evidence.update(local)
            if name in confirmed:
                payment_rows, refs_for_register=confirmed[name]
                evidence.update(refs_for_register)
                details='、'.join(f'{c.paid:,.2f}元（合同付息日{c.scheduled}，实际划款日{c.actual}，'
                                 +('按期' if c.actual<=c.scheduled else '迟于合同付息日')+'）' for c in payment_rows)
                settlements.append(f'“{name}”{details}')
            elif name in unresolved:
                variants, register_refs=unresolved[name]
                evidence.update(register_refs)
                descriptions=['、'.join(f'合同付息日{c.scheduled}，应付{c.due:,.2f}元、实付{c.paid:,.2f}元，'
                                        f'实际划款日{c.actual or "未列示"}' for c in rows) for rows in variants]
                reason='不同台账列示不一致' if len(variants)>1 else '台账未能核实足额付款及付款日期'
                if len(variants)==1 and sum(c.paid for c in variants[0])!=value:
                    reason='台账实付合计与附注本期已付利息不一致'
                differences.append(f'“{name}”{reason}（'+'；'.join(descriptions)+'），是否按期足额付息待核实')
            else:
                missing.append(name)
        text='发行人合并财务报表附注的应付债券明细在“本期已付利息”栏列示'+ '、'.join(lines)+'。'
        shows_total=index==first and len(printed)>1
        if shows_total:
            text+=f'附注该栏合计{total:,.2f}元。'
            evidence.update(ref for group in sites.values() for _,_,_,proof in group for ref in proof)
            if unmatched:
                details='、'.join(f'“{name}”{printed[name]:,.2f}元' for name in sorted(unmatched))
                subtotal=sum(printed[name] for name in matched)
                text+=(f'与原稿逐券核对的小计为{subtotal:,.2f}元；未匹配至原稿偿还记录的附注列示金额为{details}，'
                       '对应关系需另核。')
        if settlements:
            text+=f'截至{day}，本期付息台账与对应已付利息金额勾稽。台账列示'+ '；'.join(settlements)+'。'
        if differences:
            text+='；'.join(differences)+'。'
        if missing:
            text+=('上述金额对应附注列报范围。'+ '、'.join('“'+n+'”' for n in missing)+
                   f'截至{day}的实际付款所属期间、合同付息日、实际划款日及是否按期付息待核实，需逐券对照发行条款及付息凭证。')
        location=f'docx/p/{index}'
        siblings=[op['new'] for op in builder.operations if op['location']==location and op['kind']=='insert_after']
        existing=attached_disclosure(sources,siblings,anchor,text)
        target=existing or anchor
        evidence.add(sources.para(target['index']))
        gap=bool(missing or differences or shows_total and unmatched)
        extra=dict(row_label='债券实付利息',period=day,disclosed_gap=gap)
        if gap:
            extra['gap_summary']=text
        builder.add('unchanged' if existing else 'ready','outstanding_bond_interest',f'docx/p/{target["index"]}',
                    target['text'],'bond_interest_settlement',refs=sorted(evidence),rules=rule+fields,
                    new=text,op='insert_after',extra=extra)
