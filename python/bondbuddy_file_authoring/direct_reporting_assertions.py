"""Reconcile an existing disclosure's reporting period, source and subject when its time window advances."""
from decimal import Decimal
import re

from . import direct_rating_validity, direct_scoped_compliance
from .direct_component_note import cent
from .direct_credit_disclosure_period import UNRELIABLE, material_lines, section_key
from .direct_obligations_narrative import dated, numeric
from .direct_relationship_disclosures import attached_disclosure
from .direct_retained_compliance_period import reporting_window
from .direct_source_facts import compact
from .direct_statement_schedules import note_members


KIND='reporting_assertion_scope'
TERM_NOTE=re.compile(r'(?:注(?:释)?(?:\d+)?[:])?投资收益(?:于|在)?(?:每年|各年)?(?:年末|年底|年终)(?:统一)?(?:核算|确认)[。.]?')
INVESTMENT_CAPTION=re.compile(r'(?:表[\d.－-]+[:、.]?)?(?:发行人|公司|本公司)?(?:最近|近|报告期)?'
                              r'(?:[一二两三四五六七八九十\d]+年及一期)?投资收益(?:构成|明细|情况)(?:表)?')
POLICY={
    'relations':r'按附注和专项台账核对关系、金额、期限及口径|关联方、或有事项和受限资产需材料',
    'negative':r'不把历史[“"]?无重大事项[”"]?当作当期证据',
    'correction':r'重述、备考和合并范围变化分别保留|重述、合并范围、指标',
    'income':r'中期依据对应报表与附注',
    'rating':r'从本期有效评级报告核对结论',
}


def policy(knowledge,kind):
    rows=[]
    for r in knowledge:
        clauses=[compact(s) for s in re.split(r'[。；;\n]',r['text'])]
        for clause in clauses:
            if re.search(POLICY[kind],clause):
                if re.search(r'反例|示例|不适用|无需|废止|停用|禁止按',clause):
                    return []
                rows.append(r)
                break
    return rows


def investment_sites(blocks,issuer):
    history=[]
    for block in blocks:
        if block.get('toc_entry'):
            continue
        line=compact(block.get('text'))
        if TERM_NOTE.fullmatch(line) and history and 'rows' in history[-1]:
            table=history[-1]
            head=list(map(compact,table['rows'][0])) if table['rows'] else []
            if (head and head[0] in ('项目','投资收益项目','收益来源') and
                    (table.get('entity_section') or {}).get('name',issuer)==issuer and
                    (block.get('entity_section') or {}).get('name',issuer)==issuer):
                for prior in reversed(history[:-1]):
                    title=compact(prior.get('text')).replace(issuer,'发行人')
                    if re.fullmatch(r'单位[:为](?:人民币)?(?:亿元|万元|千元|元)',title):
                        continue
                    if INVESTMENT_CAPTION.fullmatch(title):
                        yield block,table,prior
                    break
        if line or 'rows' in block:
            history.append(block)
            history=history[-4:]


def investment_qualifications(sources,end,members,withdrawn_refs=None):
    """Use a named item and an explicit current period to narrow a year-end recognition convention."""
    names={name for name in members if name and len(name)>2}
    if not names:
        return []
    current=dated(end,'flow')
    pattern=re.compile(rf'{re.escape(current)},?(?:{re.escape(sources.issuer)}|发行人|本公司)'
                       r'(?:的)?(?:投资收益中)?仅(?:对)?(?P<item>[^,。;]{2,50}?)(?:于|在)?(?:年末|年底|年终)(?:核算|确认)[。.]?')
    prefix=direct_scoped_compliance.dated_statement(sources.issuer)
    year_end=re.compile(r'(?:的)?(?:投资收益中)?(?:仅(?:对)?)?(?P<item>[^,。;]{2,50}?)(?:于|在)?(?:年末|年底|年终)(?:核算|确认)')
    found=[]
    last={}
    retired={}
    notices={}
    for line,proof,owner in material_lines(sources,end,lambda s: bool(re.search(r'年末|年底|年终|撤回|撤销|作废|不再有效',s)),bank_tables=False):
        doc=section_key(proof[0])
        if notice:=direct_scoped_compliance.current_notice(line):
            target=notice['target'].removesuffix('的')
            if described:=prefix.fullmatch(target):
                token=described['when'] or described['then']
                actor=described['issuer'] or described['first']
                item=year_end.fullmatch(described['claim'])
                if (direct_scoped_compliance.declaration_window(token)==direct_scoped_compliance.declaration_window(current)
                        and (actor==sources.issuer or owner) and item and item['item'] in names):
                    notices.setdefault(item['item'],set()).update([*proof,*(owner if actor!=sources.issuer else [])])
            elif doc in last and (local:=direct_scoped_compliance.RELATIVE.fullmatch(target)):
                index=last[doc]
                item=year_end.fullmatch(local['field'])
                if (item and item['item']==found[index][0]) or local['field'] in ('','投资收益核算','投资收益确认','年末核算'):
                    retired[index]=proof
            continue
        m=pattern.fullmatch(line)
        if m and m['item'] in names and (sources.issuer in line or owner) and not UNRELIABLE.search(line):
            last[doc]=len(found)
            found.append((m['item'],[*proof,*owner]))
        elif year_end.search(line):
            last.pop(doc,None)
    result=[]
    for index,(item,proof) in enumerate(found):
        evidence=set(retired.get(index,()))|notices.get(item,set())
        if evidence:
            if withdrawn_refs is not None:
                withdrawn_refs.update(evidence|set(proof))
        else:
            result.append((item,proof))
    return result


def investments(builder,blocks,window,rules):
    (_,_,end,_),term_refs=window
    if end.endswith('-12-31'):
        return
    sources=builder.facts.component_shares
    sites=list(investment_sites(blocks,sources.issuer))
    if not sites or not rules:
        return
    facts=[f for f in sources.series.formal_current('投资收益','consolidated',end,'flow','income') if '#xlsx/' in f['source']]
    totals={cent(numeric(f)) for f in facts}
    if len(totals)!=1:
        return
    total=totals.pop()
    members,proof,_=note_members(sources,'投资收益',end,total)
    if not total and not any(v for v in members.values() if v is not None):
        return
    refs=set(proof)|set(term_refs)
    for fact in facts:
        refs.update([fact['source'],*fact['issuer_statement_evidence']])
    text=f'{dated(end,"flow")}合并利润表已列报投资收益{total:,.2f}元。'
    withdrawn_refs=set()
    qualified=investment_qualifications(sources,end,members,withdrawn_refs)
    if withdrawn_refs:
        refs.update(withdrawn_refs)
        text+='材料对年末核算口径的说明有撤回，按仍有效的依据核实。'
    if members:
        amounts=[f'{name}{value:,.2f}元' for name,value in members.items() if isinstance(value,Decimal) and value]
        if amounts:
            text+='财务报表附注投资收益明细的“本期”栏列示'+'、'.join(amounts)+'，列示分项合计与合并利润表金额相符。'
        # A reconciled amount does not establish a transaction date or repair a different printed calendar.
        disagreements=set()
        for rel,source_blocks in sources.notes:
            for b in source_blocks:
                body=compact(b.get('text'))
                if f'{rel}#docx/p/{b["index"]}' not in proof:
                    continue
                m=re.search(r'(?:利润表|损益表)[^。]*?[“"]本期[”"](?:指|为)(\d{4}年\d{1,2}[-至—]\d{1,2}月)',body)
                if m and m[1]!=dated(end,'flow'):
                    disagreements.add(m[1])
                    refs.add(f'{rel}#docx/p/{b["index"]}')
        if disagreements:
            text+='附注将该类项目的“本期”另定义为'+'、'.join(sorted(disagreements))+'，分项所属期间待核。'
    else:
        disagreements=set()
    if len({item for item,_ in qualified})==1:
        item=qualified[0][0]
        text+='本次材料明确仅'+item+'于年末核算。'
        for _,evidence in qualified:
            refs.update(evidence)
        gap=bool(disagreements)
    else:
        text+='原表“年末核算”所指具体分项、核算时点及依据待核，不能据此将全部投资收益归到年末。'
        gap=True
    for block,table,caption in sites:
        yield block,'投资收益确认期间',text,gap,refs|{sources.para(caption['index'])},rules


def bind(builder,blocks):
    window=reporting_window(builder,blocks)
    if not window:
        return
    rules={key:policy(builder.knowledge,key) for key in POLICY}
    scope=rules['relations']+rules['negative'] if rules['relations'] and rules['negative'] else []
    streams=(direct_scoped_compliance.disclosures(builder,blocks,window,scope,rules['correction']),
             investments(builder,blocks,window,rules['income']),direct_rating_validity.disclosures(builder,blocks,window,rules['rating']))
    sources=builder.facts.component_shares
    for stream in streams:
        for block,label,text,gap,refs,authority in stream:
            location=f'docx/p/{block["index"]}'
            siblings=[op['new'] for op in builder.operations if op['location']==location and op['kind']=='insert_after']
            existing=attached_disclosure(sources,siblings,block,text)
            anchor=existing or block
            extra=dict(row_label=label,period=window[0][2],disclosed_gap=gap)
            if gap:
                extra['gap_summary']=text
            refs=set(refs)|{sources.para(block['index']),sources.para(anchor['index'])}
            builder.add('unchanged' if existing else 'ready',KIND,f'docx/p/{anchor["index"]}',anchor['text'],
                        'reconcile_current_assertion',refs=sorted(refs),rules=authority,new=text,op='insert_after',extra=extra)
