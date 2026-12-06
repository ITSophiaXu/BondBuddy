"""Compare dated flow statements in the issuer's existing management discussion."""
import re
from dataclasses import dataclass
from decimal import Decimal
from urllib.parse import unquote

from openpyxl.utils.cell import coordinate_to_tuple

from .direct_balance_change_disclosures import NUMBERING, OUTLINE, eligible, rule_for
from .direct_component_note import AmbiguousNote, cent, require
from .direct_income_formulas import book_proof, cell, workbook_rows
from .direct_note_schedule_rollforward import actual_sources, header_basis_safe
from .direct_obligations_narrative import dated, numeric
from .direct_source_facts import HEADERS, compact, label_key
from .direct_statement_comparative_axis import actual_flow_header, comparable_columns


CASH_SECTIONS=('经营活动','投资活动','筹资活动')
SECTION=re.compile(r'(?:(?:发行人|合并)(?:的)?)?(盈利(?:能力)?|经营成果|现金流(?:量)?|'
                   r'(?:经营|投资|筹资)活动现金流(?:量)?)分析')
FOREIGN_SECTION=re.compile(r'担保人|担保方|增信机构|子公司|关联方|母公司|公司本部|备考|模拟')
NON_MONEY=re.compile(r'每股|比率|占比|期[初末]现金及现金等价物余额')


@dataclass(frozen=True)
class Pair:
    now: Decimal
    before: Decimal
    source: str
    refs: frozenset
    section: str
    current_cell: str


def aligned_pair(sources,key,topic,end):
    """Require two independently dated facts on the same row and unit/issuer axis."""
    earlier=str(int(end[:4])-1)+end[4:]
    current,prior=[sources.series.formal_current(key,'consolidated',day,'flow',topic) for day in (end,earlier)]
    require(len(current)==len(prior)==1)
    a,b=current[0],prior[0]
    require('#xlsx/' in a['source'] and a['source'].rsplit('/',1)[0]==b['source'].rsplit('/',1)[0]
            and a['unit']==b['unit'])
    refs=book_proof(sources,a,key,end,'flow',topic)|book_proof(sources,b,key,end,'flow',topic)
    prefix=a['source'].rsplit('/',1)[0]
    rel,sheet=prefix.split('#xlsx/')
    rows=workbook_rows(sources,rel,unquote(sheet))[unquote(sheet)]
    r,c=[i-1 for i in coordinate_to_tuple(a['source'].rsplit('/',1)[1])]
    oldrow,prior_col=[i-1 for i in coordinate_to_tuple(b['source'].rsplit('/',1)[1])]
    require(oldrow==r and c!=prior_col)
    labels=[i for i in range(min(c,prior_col)) if label_key(rows[r][i])==key]
    require(len(labels)==1)
    label=labels[0]
    headers=[i for i,line in enumerate(rows[:r]) if len(line)>label and compact(line[label]) in HEADERS]
    require(headers)
    h=headers[-1]
    stop=next((i for i in range(label+1,len(rows[h])) if compact(rows[h][i]) in HEADERS),len(rows[h]))
    require(max(c,prior_col)<stop)
    for column,day in ((c,end),(prior_col,earlier)):
        require(actual_flow_header(rows[h][column],day,a['unit']))
    comparable_columns(rows,h,r,label,stop,(c,prior_col),(c,prior_col),
                       dict(issuer=sources.issuer,scope='consolidated',unit=a['unit']),prefix,refs)
    actual_sources(sources,refs)
    section=topic
    if topic=='cashflow' and key!='现金及现金等价物净增加额':
        for i in range(r-1,h,-1):
            title=label_key(rows[i][label])
            if title in {name+'产生的现金流量' for name in CASH_SECTIONS}:
                section=title[:4]
                refs.add(cell(prefix,i,label))
                break
    return Pair(cent(numeric(a)),cent(numeric(b)),prefix,frozenset(refs),section,a['source'])


def anchors(blocks,issuer,metrics):
    """Retain the nearest issuer discussion heading and discard stale/third-party sections."""
    stack=[]
    result={}
    for block in blocks:
        raw=block.get('text','')
        line=compact(raw).replace(issuer,'发行人')
        if not line or block.get('toc_entry'):
            continue
        if (block.get('entity_section') or {}).get('name',issuer)!=issuer:
            stack.clear()
            continue
        title=NUMBERING.sub('',line)
        numbered=next((i for i,p in enumerate(OUTLINE) if re.match(p,line)),None)
        style=block.get('heading_level')
        if (style is not None or numbered is not None or SECTION.fullmatch(title)) and len(line)<80 and not re.search('[。;=]',line):
            rank=numbered if numbered is not None else (style if style is not None else 0)
            while stack and stack[-1][0]>=rank:
                stack.pop()
            group=None
            if FOREIGN_SECTION.search(title):
                group='foreign'
            elif match:=SECTION.fullmatch(title):
                label=match[1]
                group=next((name for name in CASH_SECTIONS if label.startswith(name)),
                           'cashflow' if '现金流' in label else 'income')
            elif title.endswith('分析') and title[:-2] in metrics:
                group=title[:-2]
            stack.append((rank,group,block['index']))
            continue
        active=[(g,i) for _,g,i in stack if g]
        if not active or any(g=='foreign' for g,_ in active):
            continue
        if not (re.search('发行人|本集团|本公司',line) and not line.startswith(('表','图')) and
                ('。' in line or line.endswith(':')) and header_basis_safe([[line]],'发行人','consolidated')):
            continue
        key,heading=active[-1]
        result.setdefault(key,[]).append((block,heading))
    return result


def change(a,b):
    return ('增加' if a>b else '减少')+f'{abs(a-b):,.2f}元'


def description(name,pair,end,topic):
    a,b=pair.now,pair.before
    turn=('，由正转负' if a<0<b else '，由负转正' if b<0<a else
          '，亏损扩大' if b<0 and a<b and '利润' in name else
          '，净流出收窄' if b<a<0 and '现金流量净额' in name else '')
    rate=('，上年同期基数为零' if not b else
          f'，{"增幅" if a>b else "降幅"}{abs(a-b)*100/b:.2f}%' if b>0 else '')
    sheet='合并利润表' if topic=='income' else '合并现金流量表'
    return (f'{dated(end,"flow")}，按发行人{sheet}列示，{name}为{a:,.2f}元，上年同期为{b:,.2f}元，'
            f'同比{change(a,b)}{turn}{rate}。')


def flow_placement(places,analysis,full_gap,local_gap,conflict,verified_sites):
    """Keep the discrepancy at its verified site and preserve it in a separate discussion."""
    full_sites={}
    if conflict:
        full_sites={b['index']:h for b,h in places if conflict['gap_summary'] in b['text']}
    for body,heading in places:
        if analysis+full_gap in body['text']:
            return body,heading,full_gap,None
        if conflict and analysis+local_gap in body['text']:
            pos=body['index']
            if any(h==heading and all(i in verified_sites for i in range(min(start,pos)+1,max(start,pos)))
                   for start,h in full_sites.items()):
                return body,heading,local_gap,None
            # The old comparison is already on the page. Supply only its missing source detail here.
            return body,heading,full_gap,conflict['gap_summary']
    body,heading=next((p for p in places if '。' in p[0]['text']),places[0])
    colocated=conflict and conflict['location']==f"docx/p/{body['index']}"
    gap=local_gap if colocated else full_gap
    return body,heading,gap,analysis+gap


def bind(builder,blocks):
    rule=rule_for(builder)
    days=builder.targets.get('consolidated',())
    if not rule or not days:
        return
    levels,rules,review_base=rule
    end=max(days)
    sources=builder.facts.component_shares
    keys=set(sources.series.index.by_key)
    locations=anchors(blocks,sources.issuer,keys)
    if not locations:
        return
    from .direct_flow_change_drivers import explain
    conflicts={o['row_label']:o for o in builder.obligations if o['kind']=='referenced_note_conflict'
               and o['reason']=='referenced_period_sources_disagree' and o['period']==end
               and o['status'] in ('ready','unchanged')}
    verified_sites={int(o['location'].split('/')[-1]) for o in builder.obligations if o['status']=='unchanged'
                    and o['location'].startswith('docx/p/') and o.get('gap_summary')==o['old'] and o['old']}
    analyses=[]
    for topic in ('income','cashflow'):
        pairs={}
        for key in sorted(keys):
            if not key or NON_MONEY.search(key):
                continue
            try:
                pairs[key]=aligned_pair(sources,key,topic,end)
            except AmbiguousNote:
                continue
        for key,pair in pairs.items():
            a,b=pair.now,pair.before
            if a==b or (b==0 and not review_base) or (b<0 and not review_base) or (
                    b!=0 and not eligible(abs(a-b),abs(b),levels[2])):
                continue
            places=locations.get(key) or locations.get(pair.section) or locations.get(topic)
            if not places:
                continue
            detail,more_refs,reason=explain(sources,key,pairs,topic,end)
            full_gap=local_gap='' if reason else f'{key}同比变动的具体业务原因尚待核实。'
            conflict=conflicts.get(key) if topic=='income' else None
            if conflict and pair.current_cell not in conflict['evidence']:
                conflict=None
            if conflict:
                more_refs.update(conflict['evidence'])
                full_gap=conflict['gap_summary']+'该差异对变动分析的影响待核实。'+full_gap
                local_gap=f"{conflict['conflict_basis']}差异对{key}变动分析的影响待核实。"+local_gap
            analysis=description(key,pair,end,topic)+detail+reason
            forms={analysis+full_gap,analysis+local_gap}
            verified_sites.update(b['index'] for b,_ in places if b['text'] in forms)
            extra=dict(account=key,period=end,row_label=key+'@'+end,composition_supported=bool(detail),
                       business_reason_supported=bool(reason))
            analyses.append((places,analysis,full_gap,local_gap,conflict,pair.refs|more_refs,extra))
    # All intervening paragraphs must themselves be independently verified at their own sites.
    for places,analysis,full_gap,local_gap,conflict,refs,extra in analyses:
        body,heading,gap,addition=flow_placement(places,analysis,full_gap,local_gap,conflict,verified_sites)
        extra.update(disclosed_gap=bool(gap),gap_summary=dated(end,'flow')+'合并口径'+gap if gap else '')
        builder.add('ready' if addition else 'unchanged','flow_change_analysis',f'docx/p/{body["index"]}',
                    body['text'],'consolidated_flow_comparison',op='insert_after',
                    refs=sorted(refs|{sources.para(heading),sources.para(body['index'])}),rules=rules,
                    new=addition or body['text'],extra=extra)
