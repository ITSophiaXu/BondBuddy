"""Disclose differences between comparable statements and the note actually referenced on their row."""
import re
from collections import defaultdict
from decimal import Decimal, ROUND_HALF_UP
from pathlib import PurePosixPath
from urllib.parse import unquote

from openpyxl import load_workbook
from openpyxl.utils.cell import coordinate_to_tuple

from .direct_component_note import AmbiguousNote, reference, require
from .direct_equity_rollforward import precision
from .direct_income_formulas import cell, read_fact, workbook_rows
from .direct_narrative_series import agrees
from .direct_note_backed_series import note_item_authority
from .direct_note_schedule_rollforward import actual_sources, header_basis_safe
from .direct_note_table_declarations import attached_note_declarations
from .direct_obligations_narrative import dated
from .direct_other_income_composition import analysis_bodies
from .direct_source_facts import HEADERS, NOTE_CHAPTER, NOTE_ITEM, UNIT_SCALE, amount, checked_path, compact, label_key
from .direct_statement_schedules import first_tables, statement_comparator_fact


ORDINAL=r'[一二三四五六七八九十百]+'
NOTE_REF=re.compile(rf'({ORDINAL})[、.]?\(({ORDINAL})\)')
RULE=re.compile(r'(?:^|[。,;])保留(?:相互)?冲突的值、版本、时点和来源')
PRIOR={'上期金额','上期发生额','上年同期金额'}
CURRENT={'本期金额','本期发生额','本期'}
NONRECURRING='计入当期非经常性损益的金额'
EMPTY={'','-','—','–'}
CENT=Decimal('.01')


def source_name(sources,rel):
    mats=sources.data['materials']
    material=next(m for m in mats if m['path']==rel)
    def filename(m):
        return PurePosixPath((m.get('filename') or m['path']).replace('\\','/')).name
    name=filename(material)
    if sum(filename(m)==name for m in mats)>1:
        name+=f"（版本{material['sha256'][:12]}）"
    return name


def margin(quantum):
    return quantum/2 if quantum>CENT else Decimal(0)


def printed_margin(raw,scale):
    return margin(Decimal(1).scaleb(amount(raw).as_tuple().exponent)*scale)


def formal_display(sources,fact):
    rel,suffix=fact['source'].split('#xlsx/')
    sheet,address=suffix.rsplit('/',1)
    sheet=unquote(sheet)
    scale=Decimal(UNIT_SCALE[fact['unit']])
    formats=sources.__dict__.setdefault('_income_conflict_precisions',{})
    key=rel,sheet,scale
    if key not in formats:
        material=next(m for m in sources.data['materials'] if m['path']==rel)
        book=load_workbook(checked_path(sources.root,rel,material['sha256']),read_only=True,data_only=True)
        try:
            formats[key]={cell.coordinate:2*precision(cell,scale) for row in book[sheet] for cell in row
                          if cell.value is not None and isinstance(cell.value,(float,int,Decimal))}
        finally:
            book.close()
    value=amount(fact['value'])*scale
    quantum=formats[key].get(address) or Decimal(1).scaleb(amount(fact['value']).as_tuple().exponent)*scale
    center=(value/quantum).quantize(Decimal(1),rounding=ROUND_HALF_UP)*quantum
    return center,margin(quantum)


def cited_item(sources,fact,metric,refs):
    rel,suffix=fact['source'].split('#xlsx/')
    sheet,address=suffix.rsplit('/',1)
    rows=workbook_rows(sources,rel,unquote(sheet))[unquote(sheet)]
    r,c=[n-1 for n in coordinate_to_tuple(address)]
    labels=[i for i,v in enumerate(rows[r][:c]) if label_key(v)==metric]
    require(len(labels)==1)
    label,=labels
    headers=[i for i,row in enumerate(rows[:r]) if c<len(row) and compact(row[label]) in HEADERS]
    require(headers)
    h=headers[-1]
    columns=[j for j in range(label+1,c) if compact(rows[h][j]) in {'附注','附注号','附注编号','附注索引'}]
    require(len(columns)==1)
    column,=columns
    match=NOTE_REF.fullmatch(compact(rows[r][column]))
    require(match is not None)
    prefix=fact['source'].rsplit('/',1)[0]
    refs.update((cell(prefix,r,column),cell(prefix,h,column)))
    return match.groups()


def dated_finance_member(sources,field,day):
    """Only the expense or income belonging to the cited finance-cost note is a primary witness."""
    members={'利息支出':'利息费用','减:利息收入':'利息收入','手续费支出':'手续费支出'}
    if (sources is None or field.axis!='本期' or field.topic!='财务费用' or field.row not in members or
            field.unit not in UNIT_SCALE or field.value is None):
        return None
    cache=sources.__dict__.setdefault('_dated_finance_members',{})
    key=field.rel,day,field.row
    if key not in cache:
        from .direct_financial_metric_ebitda import note_cells
        member=members[field.row]
        matches=[]
        try:
            refs=set()
            facts=[read_fact(sources,name,'consolidated',day,day,True,refs,topic='income')[1]
                   for name in ('财务费用',member)]
            citations=[cited_item(sources,f,name,refs) for name,f in zip(('财务费用',member),facts)]
            require(citations[0]==citations[1] and facts[0]['source'].rsplit('/',1)[0]==facts[1]['source'].rsplit('/',1)[0])
            pairs=[(f,statement_comparator_fact(sources,name,day,'flow',refs,fact=f))
                   for name,f in zip(('财务费用',member),facts)]
            for rel,blocks in sources.notes:
                if rel!=field.rel:
                    continue
                chapter=''
                for pos,b in enumerate(blocks):
                    line=compact(b.get('text'))
                    if NOTE_CHAPTER.match(line):
                        chapter=re.split('[、.]',line,maxsplit=1)[0]
                    item=NOTE_ITEM.match(line)
                    if not item or label_key(item[2])!='财务费用' or (chapter,item[1])!=citations[0]:
                        continue
                    tables=list(first_tables(blocks,pos))
                    require(len(tables)==1)
                    table,=tables
                    scale,locations=note_item_authority(blocks,table['index'],'财务费用',sources.issuer,day)
                    attached_note_declarations(blocks,tables,sources.issuer,day,'flow',scale)
                    members_cells={}
                    for pair,label in zip(pairs,('合计',field.row)):
                        values=note_cells([(table,scale,locations)],rel,label,('本期金额','上期金额'),refs,
                                          current_operands=members_cells if label==field.row else None)
                        for printed,fact in zip(values,pair):
                            statement=amount(fact['value'])*UNIT_SCALE[fact['unit']]
                            require(statement==printed or formal_display(sources,fact)==(printed,0))
                    matches.append((members_cells,facts[1]['source']))
        except AmbiguousNote:
            matches=[]
        cache[key]=matches[0] if len(matches)==1 else ({},None)
    cells,witness=cache[key]
    return witness if any(ref in field.refs and value==field.value*UNIT_SCALE[field.unit] for ref,value in cells.items()) else None


def sum_printed(rows,column):
    numbers=[amount(r[column]) for r in rows if compact(r[column]) not in EMPTY]
    require(numbers and None not in numbers)
    return sum(numbers)


def opposite_trends(current,prior,note_current,note_prior):
    """Compare each source with its own printed comparative, outside display uncertainty."""
    def movement(latest,previous):
        delta=latest[0]-previous[0]
        if abs(delta)<=latest[1]+previous[1]:
            return None
        return '增加' if delta>0 else '减少', abs(delta)

    book=movement(current,prior)
    detail=movement(note_current,note_prior)
    if not book or not detail or book[0]==detail[0]:
        return ''
    return (f'主表较其比较栏{book[0]}{book[1]:,.2f}元，'
            f'附注较其比较栏{detail[0]}{detail[1]:,.2f}元，两项列报反映的变动方向相反')


def difference(metric,rows,scale,current,uncertainty,prior,prior_display,statement,note,marker_meanings):
    head=[compact(v) for v in rows[0]]
    require(len(rows)>=3 and all(len(r)==len(head) for r in rows))
    require(head[0] in ('项目','类别',metric+'的来源','产生'+metric+'的来源'))
    require(compact(rows[-1][0]) in ('合计','总计') and
            all(compact(row[0]) not in ('合计','总计') for row in rows[1:-1]))
    older=[c for c,v in enumerate(head) if v in PRIOR]
    require(len(older)==1 and agrees(prior/scale,rows[-1][older[0]]))
    positions=[c for c,v in enumerate(head) if v in CURRENT]
    if len(head)==3 and len(positions)==1:
        c,=positions
        values=rows[1:-1]
        names=[compact(r[0]) for r in values]
        require(all(names) and len(names)==len(set(names)) and
                not any(re.search('其中|小计|减[:：]|净额调整',n) for n in names))
        require(all(sum_printed(values,j)==amount(rows[-1][j]) for j in (c,older[0])))
        reported=amount(rows[-1][c])*scale
        note_margin=printed_margin(rows[-1][c],scale)
        mismatch=abs(current-reported)>uncertainty+note_margin
        comparison=''
        if mismatch and prior_display is not None:
            comparison=opposite_trends((current,uncertainty),prior_display,(reported,note_margin),
                (amount(rows[-1][older[0]])*scale,printed_margin(rows[-1][older[0]],scale)))
        return mismatch,f'{statement}列示{current:,.2f}元，{note}本期合计列示{reported:,.2f}元',comparison,'主表与附注列报'
    columns=[c for c,v in enumerate(head) if v==NONRECURRING]
    if metric!='营业外支出' or not columns:
        return
    require(len(head)==2+len(columns) and not positions)
    require(all(len({compact(r[j]) for j in columns})==1 for r in rows[1:]))
    c=columns[0]
    top=[]
    parent=''
    for row in rows[1:-1]:
        name=compact(row[0])
        m=re.fullmatch(r'(\d+)[.、](.+)',name)
        if m:
            require(int(m[1])==len(top)+1 and not re.search('其中|内含|冲回|调整|减少|减:',m[2]))
            top.append(row)
            parent=m[2]
        else:
            require(parent.endswith('小计'))
    numbers=[amount(r[c]) for r in top if compact(r[c]) not in EMPTY]
    reported=amount(rows[-1][c])
    require(len(numbers)>=2 and all(v is not None and v>=0 for v in numbers) and reported is not None and reported>=0)
    subtotal=sum(numbers)
    width=sum(printed_margin(r[c],scale) for r in top if compact(r[c]) not in EMPTY)
    missing=[compact(row[c]) for row in top if compact(row[c]) in EMPTY]
    complete=all(marker_meanings.get('blank' if not val else 'dash')=='zero' for val in missing)
    delta=(subtotal-reported)*scale
    mismatch=(abs(delta) if complete else delta)>width+printed_margin(rows[-1][c],scale)
    return (mismatch,f'{note}“{NONRECURRING}”列按已披露的独立分项金额合计为{subtotal*scale:,.2f}元，'
                     f'该列合计行列示{reported*scale:,.2f}元','','附注分项与合计')


def conflicts(sources,end):
    identified=defaultdict(list)
    for rel,blocks in sources.notes:
        chapter=''
        for i,b in enumerate(blocks):
            line=compact(b.get('text',''))
            if NOTE_CHAPTER.match(line):
                chapter=re.split('[、.]',line,maxsplit=1)[0]
            match=NOTE_ITEM.match(line)
            if not match:
                continue
            metric=label_key(match[2])
            if not sources.series.formal_current(metric,'consolidated',end,'flow','income'):
                continue
            try:
                refs=set()
                _,fact=read_fact(sources,metric,'consolidated',end,end,True,refs,topic='income')
                require(cited_item(sources,fact,metric,refs)==(chapter,match[1]))
                previous=statement_comparator_fact(sources,metric,end,'flow',refs,fact=fact)
                prior=amount(previous['value'])*UNIT_SCALE[previous['unit']]
                tables=list(first_tables(blocks,i))
                require(len(tables)==1)
                t,=tables
                scale,positions=note_item_authority(blocks,t['index'],metric,sources.issuer,end)
                local_positions,marker_meanings=attached_note_declarations(
                    blocks,tables,sources.issuer,end,'flow',scale)
                refs.update(f'{rel}#docx/p/{j}' for j in {*positions,*local_positions})
                rows=t['rows']
                require(rows and all(rows) and header_basis_safe([rows[0]],sources.issuer,'consolidated'))
                refs.update(reference(rel,t,r,c,r==0) for r,row in enumerate(rows) for c in range(len(row)))
                require(None not in refs)
                actual_sources(sources,refs)
                formal_rel=fact['source'].split('#xlsx/')[0]
                address=fact['source'].rsplit('/',1)[1]
                statement=f'合并利润表《{source_name(sources,formal_rel)}》（{address}）'
                note=f'财务报表附注《{source_name(sources,rel)}》{chapter}、（{match[1]}）'
                value,error=formal_display(sources,fact)
                prior_display=formal_display(sources,previous) if previous['actual_flow_pair'] else None
                finding=difference(metric,rows,scale,value,error,prior,prior_display,
                                   statement,note,marker_meanings)
            except AmbiguousNote:
                continue
            if finding is not None:
                identified[metric].append((*finding,refs))
    for metric,readings in identified.items():
        bases=list(dict.fromkeys(basis for mismatch,_,_,basis,_ in readings if mismatch))
        if bases:
            text='；'.join(dict.fromkeys(description+('，'+trend if trend else '')
                        for _,description,trend,_,_ in readings))+'，差异原因待发行人核实。'
            yield metric,text,'及'.join(bases),sorted(set().union(*(refs for _,_,_,_,refs in readings)))


def bind(builder,blocks):
    days=builder.targets.get('consolidated',())
    rules=[r for r in builder.knowledge if RULE.search(compact(r['text']))]
    if not days or not rules:
        return
    end=max(days)
    anchors=[(b,h) for b,h in analysis_bodies(blocks,builder.facts.issuer)
             if '其他收益' not in blocks[h].get('text','')]
    if not anchors:
        return
    for metric,finding,basis,evidence in conflicts(builder.facts.component_shares,end):
        from .direct_note_period_limits import comparative_caveat
        qualifier,period_refs=comparative_caveat(builder.facts.component_shares,metric,evidence,end)
        evidence=[*evidence,*period_refs]
        disclosure=f'{dated(end,"flow")}，发行人{metric}存在资料差异。'+finding
        if qualifier:
            disclosure='发行人'+metric+'的'+basis+'存在差异。'+finding+qualifier
        anchor,heading=next(((b,h) for b,h in anchors if disclosure in b['text']),anchors[0])
        loc=f"docx/p/{anchor['index']}"
        base=builder.data['baseline_path']
        refs=[*evidence,f'{base}#docx/p/{heading}',f'{base}#{loc}']
        existing=disclosure in anchor['text']
        builder.add('unchanged' if existing else 'ready','referenced_note_conflict',loc,anchor['text'],
                    'referenced_period_sources_disagree',refs=refs,rules=rules,op='insert_after',
                    new=anchor['text'] if existing else disclosure,extra=dict(row_label=metric,period=end,conflict_basis=basis,disclosed_gap=True,
                                                                              gap_summary=disclosure))


def inventory_columns(sources, day, parent, refs):
    """Keep the printed net carrying value separate from a blank, gross amount or allowance."""
    from .direct_component_note import cover_refs, relevant_schedules
    from .direct_note_carrying_schedules import inventory
    chapter, item = cited_item(sources, parent, '存货', refs)
    opening = statement_comparator_fact(sources, '存货', day, 'point', refs, fact=parent)
    controls = {'opening': formal_display(sources, opening), 'closing': formal_display(sources, parent)}
    versions = []
    for rel, blocks in sources.notes:
        cover = cover_refs(blocks, sources.issuer, day)
        if not cover:
            continue
        groups = relevant_schedules(blocks, sources.issuer, '存货', None, day,
                                    classify=lambda title: 'summary' if title=='存货分类' else None)
        for g in groups:
            require(len(g['summary'])==1)
            evidence = {f'{rel}#docx/p/{i}' for i in [*cover, *g['refs']]}
            titles = [compact(b.get('text','')) for b in blocks if b['index'] in g['refs']]
            require(any(NOTE_CHAPTER.match(t) and re.split('[、.]',t,1)[0]==chapter for t in titles))
            require(any((m:=NOTE_ITEM.match(t)) and m[1]==item and label_key(m[2])=='存货' for t in titles))
            periods = {}
            missing_class = {}
            for block, scale, policy in g['summary'][0]:
                read = inventory(rel, block, scale, evidence)
                require(read)
                axis, total, _ = read
                require(axis not in periods)
                check_day = day if axis=='closing' else opening['period']
                extra, _ = attached_note_declarations(blocks, [block], sources.issuer, check_day, 'point', scale)
                evidence.update(f'{rel}#docx/p/{i}' for i in [*policy, *extra])
                rows = block['rows']
                col = [compact(v) for v in rows[1]].index('账面价值')
                control, tolerance = controls[axis]
                require(abs(control-total) <= tolerance+printed_margin(rows[-1][col],scale))
                periods[axis] = {compact(row[0]): (amount(row[col])*scale, printed_margin(row[col],scale))
                                 for row in rows[2:-1] if amount(row[col]) is not None}
                if axis=='opening':
                    gross=[compact(v) for v in rows[1]].index('账面余额')
                    displayed=[amount(row[gross]) for row in rows[2:-1]]
                    if all(n is None or n>=0 for n in displayed) and sum(n for n in displayed if n is not None)==amount(rows[-1][gross]):
                        missing_class={compact(row[0]):compact(row[gross]) for row in rows[2:-1]
                                       if compact(row[gross]) in EMPTY and compact(row[col]) in EMPTY}
            require(periods.keys()==controls.keys())
            versions.append((rel,periods,evidence,missing_class,opening['period'],g['refs']))
    require(len(versions)==1)
    rel, periods, evidence, missing_class, opening_day, section = versions[0]
    refs.update(evidence)
    return rel, periods, missing_class, opening_day, section


def project_opening(sources, note, category, day, section, refs):
    """Compare just the printed opening column of a project schedule with its category presentation."""
    from .direct_component_note import relevant_schedules
    blocks=next(bb for rel,bb in sources.notes if rel==note)
    groups=relevant_schedules(blocks,sources.issuer,'存货',None,day,
                              classify=lambda title:'detail' if title==category else None)
    matches=[g for g in groups if g['refs'][:2]==section[:2] and g['detail']]
    require(len(matches)==1 and len(matches[0]['detail'])==1 and len(matches[0]['detail'][0])==1)
    table,scale,policy=matches[0]['detail'][0][0]
    rows=table['rows']
    require(len(rows)>=3 and all(len(row)==5 for row in rows))
    require([compact(v) for v in rows[0]]==['项目名称','年初余额','本期增加','本期减少','期末余额'])
    require(compact(rows[-1][0]) in ('总计','合计'))
    names=[compact(row[0]) for row in rows[1:-1]]
    require(all(names) and len(names)==len(set(names)) and not any('合计' in n or '小计' in n for n in names))
    opening=[amount(row[1]) for row in rows[1:]]
    require(all(n is not None and n>=0 for n in opening) and sum(opening[:-1])==opening[-1] and opening[-1]>0)
    refs.update(f'{note}#docx/p/{i}' for i in [*policy,*matches[0]['refs']])
    refs.update(reference(note,table,r,c,r==0) for r in range(len(rows)) for c in (0,1))
    return opening[-1]*scale


def inventory_difference(sources, parent, name, day, note, values, refs):
    member = sources.principal(name, day)
    require(member and parent['source'].rsplit('/',1)[0]==member['source'].rsplit('/',1)[0])
    require(cited_item(sources,parent,'存货',refs)==cited_item(sources,member,name,refs))
    rel, suffix = member['source'].split('#xlsx/')
    sheet, address = suffix.rsplit('/',1)
    rows = workbook_rows(sources,rel,unquote(sheet))[unquote(sheet)]
    row, col = coordinate_to_tuple(address)
    pr, pc = coordinate_to_tuple(parent['source'].rsplit('/',1)[1])
    require(col==pc and row>pr)
    labels = [i for i,v in enumerate(rows[pr-1][:pc-1]) if compact(v)=='存货']
    require(len(labels)==1)
    label, = labels
    require(compact(rows[row-1][label])=='其中:'+name)
    for r in range(pr,row-1):
        middle = compact(rows[r][label])
        require(not middle or middle.startswith('其中:'))
    prefix = member['source'].rsplit('/',1)[0]
    refs.update(cell(prefix,r,label) for r in range(pr-1,row))
    opening = statement_comparator_fact(sources,name,day,'point',refs,fact=member)
    prior, margin_prior = formal_display(sources,opening)
    old, margin_old = values['opening'][name]
    require(abs(prior-old)<=margin_prior+margin_old)
    value, tolerance = formal_display(sources,member)
    amount_note, tolerance_note = values['closing'][name]
    if abs(value-amount_note)<=tolerance+tolerance_note:
        return None
    return (f'存货中的{name}，合并资产负债表《{source_name(sources,rel)}》（{address}）列示{value:,.2f}元，'
            f'附注《{source_name(sources,note)}》存货分类表的期末账面价值列示{amount_note:,.2f}元，差异待核实。')


def bind_inventory_components(builder, table, caption, first, day, dates):
    rules = [r for r in builder.knowledge if RULE.search(compact(r['text']))]
    if not rules:
        return
    sources = builder.facts.component_shares
    parent = sources.principal('存货',day)
    if not parent:
        return
    refs = {sources.para(caption)}
    try:
        note, values, missing, opening_day, section = inventory_columns(sources,day,parent,refs)
    except AmbiguousNote:
        return
    statements = []
    projects = []
    opening_col = dates.get(opening_day,{}).get('amount')
    for ri,row in enumerate(table['rows'][first:-1],first):
        name = compact(row[0])
        if name in missing and opening_col is not None and amount(row[opening_col])==0:
            local=set()
            try:
                total=project_opening(sources,note,name,day,section,local)
            except AmbiguousNote:
                pass
            else:
                marker='留空' if not missing[name] else '列为“'+missing[name]+'”'
                records=(f'原稿存货分类表在{dated(opening_day,"point")}列示{name}为零。'
                         f'本期附注存货分类表该项年初账面余额{marker}，其他已列分项金额合计与表内总额相符；'
                         f'同一附注的{name}项目明细年初余额合计为{total:,.2f}元。'
                         '分类表与项目明细的实际时点及统计范围待核实。')
                projects.append(records)
                refs.update(local|{sources.cell(table,ri,0),sources.cell(table,ri,opening_col)})
        if not all(name in v for v in values.values()):
            continue
        local = set()
        try:
            difference = inventory_difference(sources,parent,name,day,note,values,local)
        except AmbiguousNote:
            continue
        if difference:
            refs.update(local)
            refs.add(sources.cell(table,ri,0))
            statements.append(difference)
    if statements or projects:
        actual_sources(sources,refs,check_paragraphs=True)
        anchor = sources.blocks[caption]
        for i in range(caption-1,-1,-1):
            previous = sources.blocks.get(i,{})
            if 'rows' in previous:
                break
            text = previous.get('text','').strip()
            if not text:
                continue
            if '存货' in text and not previous.get('toc_entry'):
                anchor = previous
            break
        disclosures=[]
        if statements:
            disclosures.append(('referenced_carrying_component_conflict',f'截至{dated(day,"point")}，'+''.join(statements)))
        if projects:
            disclosures.append(('referenced_project_opening_conflict',''.join(projects)))
        # An earlier run may have placed the same disclosures as a group beside this caption.
        local_texts={text for _,text in disclosures}
        existing={}
        while anchor.get('text') in local_texts:
            existing[anchor['text']]=anchor
            earlier=sources.blocks.get(anchor['index']-1,{})
            if not earlier.get('text'):
                break
            anchor=earlier
        for reason,disclosure in disclosures:
            at=existing.get(disclosure,anchor)
            refs.add(sources.para(at['index']))
            builder.add('unchanged' if disclosure in existing else 'ready','referenced_note_conflict',
                        f'docx/p/{at["index"]}',at['text'],reason,refs=sorted(refs),rules=rules,op='insert_after',
                        new=disclosure,extra=dict(row_label='存货构成',disclosed_gap=True,gap_summary=disclosure))
