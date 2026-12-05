"""Date payable classification members and their subtotals through two signed statement endpoints."""
import re
from .direct_asset_note_disclosures import current_balances, opening
from .direct_component_note import AmbiguousNote, cent, cover_refs, reference, relevant_schedules, require
from .direct_component_share import REPORT_WINDOW, SCHEDULE_PREFIX
from .direct_financial_ratio_schedules import attached_basis, schedule_context
from .direct_narrative_series import agrees
from .direct_note_schedule_rollforward import actual_sources, header_basis_safe
from .direct_note_table_declarations import attached_declaration_lines, qualified, verified_marker_meanings
from .direct_payable_components import ACCOUNT, SPECIAL, reconciled_closing_cells
from .direct_source_facts import NOTE_CHAPTER, NOTE_ITEM, UNIT, UNIT_SCALE, amount, compact, periods

OTHER='其他应付款'
TOTAL='合计'
MARKERS={'','-','—','–','－'}
DECLARATION=re.compile(r'^(?:(?:附注|说明)[:.]?)?(?:本(?:附注|章|节|报告|表)|以下|下列|上述|表内|表中|其他应付款|长期应付款|专项应付款)')
MEASUREMENT=re.compile(r'评估值|公允价值|折现值|预算金额|合同总额|资金计划')
NATURE=r'(?:按|按照)款项性质列示(?:的其他应付款)?'


def schedule_contexts(sources,topic,day):
    results=[]
    member=SPECIAL if topic==ACCOUNT else OTHER
    title=re.compile(SPECIAL if topic==ACCOUNT else NATURE)
    for rel,blocks in sources.notes:
        cover=cover_refs(blocks,sources.issuer,day)
        if not cover:
            continue
        groups=relevant_schedules(blocks,sources.issuer,topic,None,day,item_schedule='summary',
                                  classify=lambda s:'detail' if title.fullmatch(s) else None)
        for g in groups:
            require(len(g['summary'])==len(g['detail'])==1)
            require(len(g['summary'][0])==len(g['detail'][0])==1)
            refs={f'{rel}#docx/p/{i}' for i in [*cover,*g['refs']]}
            # A chapter-level limit applies even when the table caption itself is unqualified.
            cover_policy={};chapter_policy={};item_policy={};active=cover_policy
            tables=[]
            wanted={t['index']:(t,scale,policy) for stream in (g['summary'][0],g['detail'][0]) for t,scale,policy in stream}
            for block in blocks:
                line=compact(block.get('text'))
                if NOTE_CHAPTER.match(line):
                    chapter_policy={};item_policy={};active=chapter_policy
                elif NOTE_ITEM.match(line):
                    item_policy={};active=item_policy
                elif line and DECLARATION.match(line):
                    active[block['index']]=line
                if block['index'] not in wanted:
                    continue
                tab,scale,policy=wanted[block['index']]
                common={**cover_policy,**chapter_policy,**item_policy}
                require(not any(qualified(v) or MEASUREMENT.search(v) or
                                not header_basis_safe([[v]],sources.issuer,'consolidated') for v in common.values()))
                local=attached_declaration_lines(blocks,[tab],sources.issuer,balance_columns=True)
                for axis in ('closing','opening'):
                    meanings=verified_marker_meanings(local,sources.issuer,day,'point',scale,balance_column=axis)
                    require(all(meaning=='zero' for meaning in meanings.values()))
                require(not any(MEASUREMENT.search(v) for v in local.values()))
                refs.update(f'{rel}#docx/p/{i}' for i in [*common,*policy,*local])
                tables.append((tab,scale))
            require(len(tables)==2)
            results.append((rel,tables,member,refs))
    require(len(results)==1)
    return results[0]


def balances(rel,source,kind,refs):
    table,scale=source
    rows=table['rows']
    header=list(map(compact,rows[0]))
    start=next((k for k in ('年初余额','期初余额','上年年末余额') if k in header),None)
    end=next((k for k in ('期末余额','期末数') if k in header),None)
    require(start and end and header[0] in ({'款项性质','性质'} if kind=='nature' else {'项目','类别'}))
    columns=[header.index(end),header.index(start)]
    if kind=='projects':
        for choices in [('本年增加','本期增加'),('本年减少','本期减少')]:
            matched=[c for c,key in enumerate(header) if key in choices]
            require(len(matched)==1)
            columns.extend(matched)
    require(len(header)==1+len(columns) and len(set(columns))==len(columns))
    require(rows and all(len(row)==len(header) for row in rows) and compact(rows[-1][0])==TOTAL)
    values={};cells={}
    refs.update(reference(rel,table,0,c,True) for c in [0,*columns])
    for r,row in enumerate(rows[1:],1):
        key=compact(row[0]);require(key and key not in values)
        amounts=[]
        for c in columns:
            num=amount(row[c])
            require(num is not None and num>=0 and '%' not in compact(row[c]) or compact(row[c]) in MARKERS)
            value=None if num is None else num*scale
            require(value is None or value==cent(value))
            amounts.append(value)
        values[key]=amounts
        cells[key]=reference(rel,table,r,columns[0])
        refs.update(reference(rel,table,r,c) for c in [0,*columns])
    require(len(values)>=2)
    for c,total in enumerate(values[TOTAL]):
        data=[v[c] for k,v in values.items() if k!=TOTAL]
        if c<2 and kind!='other_class':
            require(None not in data)
        require(total is not None and sum(v for v in data if v is not None)==total)
    if kind=='projects':
        # Sparse movement cells remain unpublished. The printed endpoints and both movement
        # totals must tie, including each row's own difference; only the subtotal is dated.
        for closing,prior,increase,decrease in values.values():
            require(prior+(increase or 0)-(decrease or 0)==closing)
    return values,cells


def check_history(sources,day,kind,expected,refs):
    patterns={'other_class':OTHER+r'(?:分类)?情况','nature':r'按款项性质列示的'+OTHER+'情况',
              'long_class':ACCOUNT+'分类情况','projects':SPECIAL+r'(?:明细)?情况'}
    matches=[]
    for table in sources.blocks.values():
        if not table.get('simple'):
            continue
        near=schedule_context(sources,table)
        titles=[]
        for i,line in near:
            head=REPORT_WINDOW.sub('',SCHEDULE_PREFIX.sub('',line.replace(sources.issuer,'发行人'),count=1),count=1)
            if not head.startswith('发行人'):
                continue
            head=REPORT_WINDOW.sub('',head.removeprefix('发行人'),count=1)
            if re.fullmatch(r'(?:合并(?:口径)?)?'+patterns[kind],head):
                titles.append(i)
        if not titles:
            continue
        rows=table['rows'];axes=[c for c,h in enumerate(rows[0]) if [(d,k) for d,k,_ in periods(h)]==[(day,'point')]]
        if not axes:
            continue
        require(len(titles)==len(axes)==1 and table.get('entity_section',{}).get('name') in (None,sources.issuer))
        units=[u for i,line in near if i>=titles[0] for u in UNIT.findall(line)]
        context=[*near,*attached_basis(sources,table,through_section=True)]
        require(len(units)==1 and header_basis_safe([rows[0],*[[v] for _,v in context]],sources.issuer,'consolidated',units[0]))
        require(not any(qualified(v) or MEASUREMENT.search(v) for _,v in context))
        scale=UNIT_SCALE[units[0]];col=axes[0];keys=set()
        evidence={sources.para(i) for i,_ in context}|{reference(sources.base,table,0,col,True)}
        if not any('合并' in v for i,v in near if i==titles[0]):
            require(sources.scope_refs)
            evidence.update(sources.scope_refs)
        for r,row in enumerate(rows[1:],1):
            name=compact(row[0]);require(col<len(row) and name and name not in keys)
            keys.add(name);printed=row[col]
            if name not in expected:
                require(kind=='projects' and amount(printed)==0)
            else:
                v=expected[name][1]
                require(agrees(v/scale,printed) if v is not None else compact(printed) in MARKERS or amount(printed)==0)
            evidence.update(reference(sources.base,table,r,c) for c in (0,col))
        require(expected.keys()<=keys and compact(rows[-1][0])==TOTAL)
        matches.append(evidence)
    require(len(matches)==1)
    refs.update(matches[0])


def resolved(sources,topic,day):
    cache=sources.__dict__.setdefault('_dated_payable_classes',{})
    if (topic,day) not in cache:
        try:
            values,refs=current_balances(sources,topic,day)
            require(len(set(map(cent,values)))==2)
            rel,tables,member,proof=schedule_contexts(sources,topic,day)
            refs.update(proof)
            primary_kind,detail_kind=('long_class','projects') if topic==ACCOUNT else ('other_class','nature')
            primary,cells=balances(rel,tables[0],primary_kind,refs)
            detail,details=balances(rel,tables[1],detail_kind,refs)
            require(set(primary)==({ACCOUNT,SPECIAL,TOTAL} if topic==ACCOUNT else {OTHER,'应付利息','应付股利',TOTAL}))
            require(primary[TOTAL]==list(map(cent,values)) and primary[member]==detail[TOTAL][:2]
                    and primary[member][0]!=primary[member][1])
            prior=opening(day)
            historical=sources.principal(topic,prior,True)
            require(historical and agrees(values[1]/UNIT_SCALE[historical['unit']],historical['value']))
            old=sources.historical_statement_refs(historical);require(old);refs.update(old)
            check_history(sources,prior,primary_kind,primary,refs)
            check_history(sources,prior,detail_kind,detail,refs)
            if topic==ACCOUNT:
                # The complementary ordinary balance has its own fully reconciled detail.
                proved,_,other_refs=reconciled_closing_cells(sources,day)
                require(proved.get(cells[ACCOUNT])==(ACCOUNT,primary[ACCOUNT][0]))
                refs.update(other_refs)
            actual_sources(sources,refs)
            closed={cells[member]:(member,primary[member][0]),details[TOTAL]:(TOTAL,detail[TOTAL][0])}
            if topic==OTHER:
                closed[cells[TOTAL]]=(TOTAL,primary[TOTAL][0])
            cache[topic,day]=(closed,refs)
        except AmbiguousNote:
            cache[topic,day]=({},set())
    return cache[topic,day]


def receipt(sources,field,day):
    if (not getattr(sources,'series',None) or field.topic not in (OTHER,ACCOUNT) or field.axis!='期末'
            or field.row not in (OTHER,SPECIAL,TOTAL) or field.unit not in UNIT_SCALE or field.value is None):
        return set()
    closed,refs=resolved(sources,field.topic,day)
    return refs if any(closed.get(k)==(field.row,field.value*UNIT_SCALE[field.unit]) for k in field.refs) else set()


def cited_receipts(sources,day,refs):
    """Include control cells as corroboration, without turning them into operands of a narrative."""
    if not getattr(sources,'series',None):
        return set()
    from .direct_note_period_limits import source_columns
    fields=source_columns(sources,day)
    return set().union(*(receipt(sources,fields[ref],day) for ref in refs if ref in fields))
