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
from .direct_statement_schedules import first_tables, statement_comparator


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


def sum_printed(rows,column):
    numbers=[amount(r[column]) for r in rows if compact(r[column]) not in EMPTY]
    require(numbers and None not in numbers)
    return sum(numbers)


def difference(metric,rows,scale,current,uncertainty,prior,statement,note,marker_meanings):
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
        mismatch=abs(current-reported)>uncertainty+printed_margin(rows[-1][c],scale)
        return mismatch,f'{statement}列示{current:,.2f}元，{note}本期合计列示{reported:,.2f}元'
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
                     f'该列合计行列示{reported*scale:,.2f}元')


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
                prior=statement_comparator(sources,metric,end,'flow',refs)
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
                finding=difference(metric,rows,scale,value,error,prior,statement,note,marker_meanings)
            except AmbiguousNote:
                continue
            if finding is not None:
                identified[metric].append((*finding,refs))
    for metric,readings in identified.items():
        if any(mismatch for mismatch,_,_ in readings):
            text='；'.join(dict.fromkeys(description for _,description,_ in readings))+'，差异原因待发行人核实。'
            yield metric,text,sorted(set().union(*(refs for _,_,refs in readings)))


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
    for metric,finding,evidence in conflicts(builder.facts.component_shares,end):
        disclosure=f'{dated(end,"flow")}，发行人{metric}存在资料差异。'+finding
        anchor,heading=next(((b,h) for b,h in anchors if disclosure in b['text']),anchors[0])
        loc=f"docx/p/{anchor['index']}"
        base=builder.data['baseline_path']
        refs=[*evidence,f'{base}#docx/p/{heading}',f'{base}#{loc}']
        existing=disclosure in anchor['text']
        builder.add('unchanged' if existing else 'ready','referenced_note_conflict',loc,anchor['text'],
                    'referenced_period_sources_disagree',refs=refs,rules=rules,op='insert_after',
                    new=anchor['text'] if existing else disclosure,extra=dict(row_label=metric,disclosed_gap=True))
