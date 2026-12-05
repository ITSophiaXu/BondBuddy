"""Read a named long-aged payable as a subset, independently of whether its closing date is proved."""
import re
from collections import defaultdict

from .direct_component_note import AmbiguousNote, CHAPTER, DEFINITION, SUBJECT, currency, other_subject, reference, require
from .direct_note_schedule_rollforward import actual_sources, header_basis_safe
from .direct_note_table_declarations import CURRENT, attached_declaration_lines, dated_basis
from .direct_source_facts import DATE, FOREIGN, NOTE_CHAPTER, NOTE_ITEM, UNIT, UNIT_SCALE, amount, compact, label_key, periods


ACCOUNT='其他应付款'
CAPTION=re.compile(r'(?:\(\d+\)|\d+[、.])?(账龄超过(?:\d+|一)年的重要其他应付款)(?:情况|明细)?[:：]?')
AGE=re.compile(r'(?:\d+(?:至|到|[-~～])\d+年|\d+年(?:以上|以内|以下)|\d+年以上至\d+年)')
OLD_TABLE=re.compile(r'(?:表\d+(?:[-.－]\d+)*)?(?:截至|截止至?)(?P<cutoff>'+DATE.pattern+r')(?:发行人|本公司)(?:合并口径)?'
                     r'(?P<schedule>账龄超过(?:\d+|一)年的重要其他应付款)(?:情况|明细)?(?:表)?')


def printed_basis(blocks,table,issuer,header,day,account=ACCOUNT):
    chapter=item=None
    contexts=[{}, {}, {}]
    for b in blocks:
        if b['index']>=table['index']:
            break
        line=compact(b.get('text'))
        if NOTE_CHAPTER.match(line):
            chapter=(b['index'],label_key(line))
            item=None
            contexts[1:]=[{},{}]
        elif m:=NOTE_ITEM.match(line):
            item=(b['index'],label_key(m[2]))
            contexts[2]={}
        elif line and (currency(line) or DEFINITION.search(line) or SUBJECT.search(line) or other_subject(line,issuer)):
            contexts[2 if item else 1 if chapter else 0][b['index']]=line
    require(chapter and CHAPTER.fullmatch(chapter[1]) and item and item[1]==account)
    attached=attached_declaration_lines(blocks,[table],issuer,balance_columns=True)
    contexts.append(attached)
    policies={i:line for context in contexts for i,line in context.items()}
    require(not any(other_subject(line,issuer) or FOREIGN.search(line) for line in policies.values()))
    require(header_basis_safe(table['rows'][:1],issuer,'consolidated'))
    scale=None
    for context in reversed(contexts):
        declarations=[line for line in context.values() if currency(line)]
        if declarations:
            units={unit for line in declarations for unit in UNIT.findall(line)}
            require(len(units)==1)
            scale=UNIT_SCALE[units.pop()]
            break
    require(scale)
    # A cover date identifies the attachment, but it does not repair an erroneous
    # closing-date definition or date an undated amount column on its own.
    stamps=[phrase for line in policies.values() for term,phrase in DEFINITION.findall(line) if term=='期末']
    if DATE.search(header):
        stamps.append(header)
    for line in attached.values():
        if CURRENT.search(line) and not DEFINITION.search(line):
            stamps.append(line)
    dated=bool(stamps) and all(dated_basis(stamp,day,'point') for stamp in stamps)
    return scale,dated,{*policies,chapter[0],item[0]}


def qualified_entries(sources,notes,day,names,account=ACCOUNT):
    caption_pattern=CAPTION if account==ACCOUNT else re.compile(CAPTION.pattern.replace(ACCOUNT,re.escape(account)))
    selected=defaultdict(list)
    for rel,blocks,cover in notes:
        previous=None
        for b in blocks:
            rows=b.get('rows')
            if not rows:
                if compact(b.get('text')):
                    previous=b
                continue
            title=caption_pattern.fullmatch(compact((previous or {}).get('text')))
            caption=previous
            previous=None
            if not title or len(rows)<3:
                continue
            head=list(map(compact,rows[0]))
            try:
                require(len(head)==4 and head.count('债权单位名称')==head.count('账龄')==head.count('未偿还或结转的原因')==1)
                who,age,cause=(head.index(v) for v in ('债权单位名称','账龄','未偿还或结转的原因'))
                money,=set(range(4))-{who,age,cause}
                require(head[money] in ('金额','余额','期末余额') or
                        len(DATE.findall(head[money]))==1 and DATE.sub('',head[money]) in ('余额','期末余额',''))
                scale,dated,positions=printed_basis(blocks,b,sources.issuer,head[money],day,account)
                require(all(len(row)==4 for row in rows) and compact(rows[-1][who]) in ('合计','总计'))
                figures=[amount(row[money]) for row in rows[1:]]
                require(all(v is not None and v>=0 for v in figures) and sum(figures[:-1])==figures[-1])
                owners=[compact(row[who]) for row in rows[1:-1]]
                require(all(owners) and len(owners)==len(set(owners)))
                refs={f'{rel}#docx/p/{i}' for i in [*cover,*positions,caption['index']]}
                refs.update(reference(rel,b,0,c,True) for c in range(4))
                refs.update(reference(rel,b,i,c) for i in range(1,len(rows)) for c in (who,money))
                actual_sources(sources,refs)
            except AmbiguousNote:
                continue
            for i,owner in enumerate(owners,1):
                duration,reason=map(compact,(rows[i][age],rows[i][cause]))
                if (owner in names and figures[i-1]>0 and all(AGE.fullmatch(term) for term in re.split('[、,]',duration))
                        and reason and len(reason)<=60):
                    value=(title[1],figures[i-1]*scale,duration,reason,dated)
                    selected[owner].append((value,refs|{reference(rel,b,i,age),reference(rel,b,i,cause)}))
    return selected


def retained_schedules(builder,blocks,notes,day,titles):
    sources=builder.facts.component_shares
    for anchor in blocks:
        index=anchor['index']
        title=OLD_TABLE.fullmatch(compact(anchor.get('text')).replace(sources.issuer,'发行人'))
        if (not title or anchor.get('toc_entry') or
                titles[index] not in ('财务会计信息','发行人主要财务情况','发行人财务会计信息') or
                (anchor.get('entity_section') or {}).get('name',sources.issuer)!=sources.issuer):
            continue
        history=periods(title['cutoff'])
        if (len(history)!=1 or history[0][1]!='point' or history[0][0]==day or
                builder.pairs.get(('consolidated',history[0][0]))!=day):
            continue
        summary=f'附注《{title["schedule"]}》的余额时点及截至{day}各债权人的余额、账龄和未偿还或结转原因待核实。'
        text=f'本表保留截至{title["cutoff"]}的历史明细。'+summary
        following=index+1
        if sources.blocks.get(following,{}).get('text')==text:
            following+=1
        unit=sources.blocks.get(following,{})
        table=sources.blocks.get(following+1,{})
        rows=table.get('rows',[])
        if (not re.fullmatch(r'单位:(?:人民币)?(?:亿元|万元|千元|元)',compact(unit.get('text'))) or len(rows)<3
                or list(map(compact,rows[0]))!=['债权单位名称','期末余额','账龄','未偿还或结转的原因']
                or any(len(row)!=4 for row in rows) or compact(rows[-1][0]) not in ('合计','总计')):
            continue
        names={compact(row[0]) for row in rows[1:-1]}
        entries=qualified_entries(sources,notes,day,names)
        matches=[(name,proof) for name,proofs in entries.items() for value,proof in proofs if value[0]==title['schedule']]
        if not matches or any(value[-1] for proofs in entries.values() for value,_ in proofs if value[0]==title['schedule']):
            continue
        evidence={sources.para(index),sources.para(unit['index']),*(reference(sources.base,table,0,c,True) for c in range(4))}
        evidence.update(ref for _,proof in matches for ref in proof)
        peers={name for name,_ in matches}
        evidence.update(reference(sources.base,table,r,c) for r,row in enumerate(rows[1:-1],1)
                        if compact(row[0]) in peers for c in (0,1,2,3))
        yield anchor,text,evidence,summary
