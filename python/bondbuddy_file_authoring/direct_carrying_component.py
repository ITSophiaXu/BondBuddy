"""Reconcile a named class of fixed/intangible assets under its carrying-value heading."""
from datetime import date
from decimal import Decimal
import re

from .direct_component_note import AmbiguousNote, CHAPTER, EMPTY, NUMBERED, reference, require
from .direct_component_share import NAME, REPORT_WINDOW, SCHEDULE_PREFIX, surrounding
from .direct_narrative_series import agrees, contradicted
from .direct_note_backed_series import note_item_authority
from .direct_obligations_narrative import MONEY, TARGET, dated, numeric
from .direct_source_facts import (DATE, FOREIGN, NOTE_CHAPTER, NOTE_ITEM, UNIT, UNIT_SCALE, amount, compact,
                                  label_key, periods)


CLAIM=re.compile(r'^(?:\d+[、.])?(?:截至|截止至|截止)?(?P<day>'+DATE.pattern+r')(?:末)?[,、]?'
                 r'(?:发行人|本集团)(?:的)?(?:合并(?:口径)?)?(?P<topic>'+NAME+r')(?:中|的)(?P<part>'+NAME+r')'
                 r'(?:的)?账面价值(?:为|是)'+MONEY.pattern+r'[,;]占(?:发行人)?(?:合并)?总资产(?:的)?'
                 r'(?:(?:比例|比重)(?:为|是)?)?(?P<rate>\d+(?:\.\d+)?)%(?=$|[,。;！？])')
HEADINGS={'cost':re.compile('(?:账面)?(?:原价|原值|原始价值)合计'),
          'depreciation':re.compile('累计(?:摊销|折旧)(?:额|金额)?合计'),
          'impairment':re.compile('减值准备(?:额|金额)?合计'),
          'net':re.compile('账面(?:价值|净值)合计')}


def section_values(tables,rel,part,refs,rounded_history=False,component_cells=None,zero_markers=None):
    """Keep row section separate from class identity even when headings repeat over a page break."""
    data={}; details={}; uncertainty={}
    current=None
    for tab,cols,scale in tables:
        rows=tab['rows']
        for column in cols:
            refs.add(reference(rel,tab,0,column,True))
        for r,row in enumerate(rows[1:],1):
            name=label_key(row[0])
            section=next((k for k,pattern in HEADINGS.items() if pattern.fullmatch(name)),None)
            if section:
                require(section not in data)
                current=section
                data[section]={}
                details[section]={}
                uncertainty[section]={}
            require(current and name and max(cols)<len(row))
            key='total' if section else name
            require(key not in data[current])
            if component_cells is not None and current=='net' and key==part:
                component_cells.add(reference(rel,tab,r,cols[0]))
            values=[];bounds=[]
            refs.add(reference(rel,tab,r,0))
            for c in cols:
                v=amount(row[c])
                require(v is not None or compact(row[c]) in EMPTY)
                if v is None and zero_markers:
                    marker='dash' if compact(row[c]) else 'blank'
                    if marker in zero_markers.get((tab['index'],c),()):
                        v=Decimal(0)
                values.append(None if v is None else v*scale)
                bounds.append(Decimal(1).scaleb(v.as_tuple().exponent)*scale/2 if rounded_history and v is not None else 0)
                refs.add(reference(rel,tab,r,c))
            data[current][key]=values
            uncertainty[current][key]=bounds
            if not section:
                details[current][key]=values
    require(data.keys()>= {'net','cost','depreciation'})
    require(all(part in group for group in data.values()))
    require(all(set(group)==set(details['net']) for group in details.values()))
    net=data['net']
    for c in range(len(net[part])):
        require(all(v[c] is not None for v in [net['total'],net[part],data['cost'][part],data['depreciation'][part]]))
        net_difference=sum(v[c] for v in details['net'].values() if v[c] is not None)-net['total'][c]
        require(abs(net_difference)<=sum(bound[c] for bound in uncertainty['net'].values()))
        provision=data['impairment'][part][c] if 'impairment' in data else None
        # A printed net balance is an operand. A blank allowance alone cannot
        # establish a carrying value for a class without a printed net balance.
        difference=data['cost'][part][c]-data['depreciation'][part][c]-(provision or 0)-net[part][c]
        require(abs(difference)<=sum(group[part][c] for group in uncertainty.values()))
    return net[part],net['total']


def historical(sources,topic,part,before):
    found=[]
    for n,b in sources.blocks.items():
        if 'rows' not in b:
            continue
        ctx=surrounding(sources.blocks,n)
        if any(contradicted(s,sources.issuer) or FOREIGN.search(s) or '母公司' in s for _,s in ctx):
            continue
        for i,s in ctx:
            title=REPORT_WINDOW.sub('',SCHEDULE_PREFIX.sub('',s),count=1).replace(sources.issuer,'发行人')
            if not title.startswith('发行人'):
                continue
            title=REPORT_WINDOW.sub('',title[3:],count=1)
            if not re.fullmatch(r'(?:合并)?'+re.escape(topic)+r'(?:构成|分类|明细|情况)?(?:情况|明细|列示)?表?',title):
                continue
            if not any(HEADINGS['net'].fullmatch(label_key(row[0])) for row in b['rows'] if row):
                continue
            cols=[c for c,s in enumerate(b['rows'][0]) if [(d,k) for d,k,_ in periods(s)]==[(before,'point')]]
            units=[(j,u) for j,line in ctx if j>=i for u in UNIT.findall(line)]
            require(len(cols)==len(units)==1)
            refs={sources.para(i),sources.para(units[0][0])}
            values,total=section_values([(b,cols,UNIT_SCALE[units[0][1]])],sources.base,part,refs,rounded_history=True)
            found.append((values[0],total[0],refs))
            break
    require(len(found)==1)
    return found[0]


def note_values(sources,topic,part,day,component_cells=None):
    from .direct_classification_scope import carrying_basis_refs,scoped_authority_blocks
    from .direct_closed_intangibles import declared_zeros
    from .direct_note_table_declarations import MARKER,attached_declaration_lines
    found=[]
    for rel,original_blocks in sources.notes:
        blocks=scoped_authority_blocks(original_blocks,topic)
        consolidated=active=False; tables=[];refs=set(); zero_markers={}
        for b in blocks:
            line=compact(b.get('text',''))
            if NOTE_CHAPTER.match(line) or NOTE_ITEM.match(line):
                if tables:
                    found.append((*section_values(tables,rel,part,refs,component_cells=component_cells,zero_markers=zero_markers),refs))
                    tables=[];refs=set()
                if NOTE_CHAPTER.match(line):
                    consolidated=bool(CHAPTER.fullmatch(label_key(line)))
                item=NOTE_ITEM.match(line)
                active=bool(consolidated and item and label_key(item[2])==topic)
            elif active and NUMBERED.match(line):
                require(bool(re.fullmatch(re.escape(topic)+r'(?:构成|分类|明细|情况)(?:情况|明细|列示)?表?',label_key(line))))
            elif active and 'rows' in b:
                header=list(map(compact,b['rows'][0]))
                if not any(m.fullmatch(label_key(row[0])) for row in b['rows'][1:] if row for m in HEADINGS.values()):
                    continue
                scale,positions=note_item_authority(blocks,b['index'],topic,sources.issuer,day)
                refs.update(f'{rel}#docx/p/{p}' for p in positions)
                starts=[i for i,s in enumerate(header) if s in ('年初余额','期初余额')]
                ends=[i for i,s in enumerate(header) if s in ('期末余额','期末数')]
                require(len(starts)==len(ends)==1 and header[0] in ('项目','类别'))
                attached=attached_declaration_lines(blocks,[b],sources.issuer,balance_columns=True)
                refs.update(f'{rel}#docx/p/{idx}' for idx in carrying_basis_refs(blocks,b,attached))
                if topic=='无形资产':
                    if any(MARKER.search(line) for line in attached.values()):
                        # Only affirmative legends add balances to the physically printed amounts.
                        try:
                            zeros=declared_zeros(attached,sources.issuer,day,scale)
                        except AmbiguousNote:
                            zeros={}
                        for col,axis in ((ends[0],'closing'),(starts[0],'opening')):
                            if zeros.get(axis):
                                zero_markers[b['index'],col]=zeros[axis]
                                refs.update(f'{rel}#docx/p/{idx}' for idx in attached)
                tables.append((b,[ends[0],starts[0]],scale))
        if tables:
            found.append((*section_values(tables,rel,part,refs,component_cells=component_cells,zero_markers=zero_markers),refs))
    require(len(found)==1)
    if topic=='无形资产' and component_cells:
        from .direct_closed_intangibles import dated_net_classes
        physical,receipts=dated_net_classes(sources,day)
        values,_,refs=found[0]
        if any(physical.get(cell)==(part,values[0]) for cell in component_cells):
            refs.update(receipts)
    return found[0]


def prove(sources,loc,block):
    from .direct_obligations import shown,percentage
    raw=compact(block.get('text','')).replace(sources.issuer,'发行人')
    match=CLAIM.match(raw)
    if not match:
        return None
    topic,part=match['topic'],match['part']
    money=MONEY.search(match[0])
    dates=periods(match['day'])
    if not sources.scope_refs or not money or len(dates)!=1 or dates[0][1]!='point':
        return None
    before=dates[0][0]
    target=sources.series.pairs.get(('consolidated',before))
    if not target or target==before:
        return None
    prior=f'{date.fromisoformat(target).year-1}-12-31'
    try:
        old=[sources.principal(k,before,True) for k in (topic,'资产总计')]
        current=[sources.principal(k,d) for k,d in [(topic,target),(topic,prior),('资产总计',target)]]
        require(all(old) and all(current))
        previous,old_assets=map(numeric,old)
        latest,opening,assets=map(numeric,current)
        require(old_assets>0 and assets>0)
        history,subtotal,old_refs=historical(sources,topic,part,before)
        require(subtotal==previous and agrees(history/UNIT_SCALE[money[2]],money[1])
                and agrees(history*100/old_assets,match['rate']))
        cells=set()
        values,totals,note_refs=note_values(sources,topic,part,target,cells)
        require(totals==[latest,opening])
        historic_statements=[sources.historical_statement_refs(f) for f in old]
        sheet=sources.book_headers(current,target)
        require(all(historic_statements) and sheet)
        value=shown(dict(value=values[0],unit='元'),money[2],money[1])
        rate=percentage(values[0],assets,match['rate']+'%')
        from .direct_note_period_limits import component_ratio_text
        text=component_ratio_text(sources,target,note_refs,cells,topic+'中'+part+'账面价值',value+money[2],rate,assets)
        refs=sorted({sources.base+'#'+loc,TARGET,*sources.scope_refs,*old_refs,*note_refs,*sheet,
                     *(ref for group in historic_statements for ref in group)})
        limited=bool(text)
        if not limited:
            text=f'{dated(target,"point")}，发行人合并口径{topic}中{part}账面价值为{value}{money[2]}，占总资产的比例为{rate}。'
        return dict(text=text,remaining=raw[:match.end('day')]+raw[match.end():],topic=topic,component=part,period=target,
                    amount=value,unit=money[2],share=rate,evidence=refs,gaps=[],note_calendar_limited=limited,
                    carrying_value_cells=sorted(cells))
    except AmbiguousNote:
        return None
