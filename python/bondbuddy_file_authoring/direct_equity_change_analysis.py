"""Locate equity changes within the issuer's balance sheet and independently qualify their movements."""
import re
from dataclasses import dataclass
from decimal import Decimal
from urllib.parse import unquote
from openpyxl.utils.cell import coordinate_to_tuple

from .direct_component_note import AmbiguousNote, DEFINITION, cent, reference, require
from .direct_equity_rollforward import CHANGE, CLOSE, OPEN
from .direct_income_formulas import book_proof,cell,equity_rollforward,numeric,workbook_rows
from .direct_source_equity import EQUITY, key as equity_key
from .direct_source_facts import DATE, NOTE_ITEM, UNIT, UNIT_SCALE, amount, compact, label_key, periods

EQUITY_SECTION = re.compile(r'(?:所有者权益|股东权益)(?:\(或股东权益\))?')
FINANCE = re.compile(r'第[一二三四五六七八九十\d]+[章节](?:发行人)?(?:主要)?财务(?:情况|信息|会计信息)')
CHAPTER = re.compile(r'^第[一二三四五六七八九十\d]+[章节]')


def original_row(sources,table,row):
    labels = [equity_key(r[0]) for r in table['rows']]
    headers = [i for i,label in enumerate(labels) if EQUITY_SECTION.fullmatch(label)]
    if len(headers)!=1 or labels.count(EQUITY)!=1 or not headers[0]<row<labels.index(EQUITY):
        return None
    title = compact(table['rows'][row][0])
    if (re.search(r'其中|小计|合计|总计|[:：]$',title) or re.match(r'^(?:加|减):',title) and label_key(title)!='库存股'
            or label_key(title) in ('优先股','永续债')):
        return None
    return '权益','权益',sources.cell(table,headers[0],0)


def discussion_paragraph(line,issuer,choices,heading):
    """Stay with the issuer's consolidated introduction and its existing dated analysis."""
    if choices:
        return choices[-1][1]==heading and bool(re.match(r'^截至.+?发行人合并口径',line))
    return (line.startswith(('发行人管理层','公司管理层',issuer+'管理层')) and '合并财务报表' in line
            and '分析' in line and not re.search('担保|模拟|备考|母公司单体',line))


@dataclass(frozen=True)
class NoteMovements:
    totals: tuple
    members: tuple
    group: str
    endpoint_limits: tuple

    def description(self,selected):
        pieces={}
        for name,side,value,source in self.members:
            if source in selected:
                pieces.setdefault(name,[]).append(f'{("本期增加","本期减少")[side]}{value:,.2f}元')
        return '附注列示，'+'；'.join(name+'、'.join(changes) for name,changes in pieces.items())+'。' if pieces else ''


def endpoint_limits(blocks,positions,local,day):
    """An independently reconciled balance total cannot repair a contradictory calendar for its named members."""
    from .direct_note_period_limits import declaration_scopes
    dates={}
    in_item=False
    previous=f'{int(day[:4])-1}-12-31'
    for block in blocks:
        idx=block['index']
        if idx not in positions and idx not in local:continue
        line=compact(block.get('text'))
        if NOTE_ITEM.match(line):in_item=True
        scope=declaration_scopes(line,DEFINITION)
        for term,phrase in DEFINITION.findall(line):
            names=scope.get(term,'')
            if names and not any(s in names for s in ('资产负债表','权益变动表')):continue
            if DATE.search(phrase):
                dates.setdefault(term,{}).setdefault(2 if idx in local else int(in_item),set()).add((names,phrase))
    limits=set()
    for term,levels in dates.items():
        allowed={day} if term=='期末' else {day[:4]+'-01-01',previous}
        for names,phrase in levels[max(levels)]:
            found=periods(phrase)
            if len(found)==len(DATE.findall(phrase))==1 and found[0][0] in allowed and found[0][1]=='point':continue
            invalid='（该日期不存在）' if not found and re.search(r'\d+月\d+日',phrase) else ''
            limits.add(f'{names}“{term}”指“{phrase}”{invalid}')
    return tuple(sorted(limits))


def note_movements(table,rel,scale,current,opening,limits):
    """Foot a flat note, or a numbered group with explicitly subordinate leaf rows, to both endpoints."""
    rows=table['rows']
    labels = [compact(v) for v in rows[0]]
    require(labels[0]=='项目' and len(rows)>=3)
    cols = []
    for pattern in (r'(?:年初|期初)余额',r'本[年期]增加(?:额|金额)?',r'本[年期]减少(?:额|金额)?',r'期末余额'):
        selected = [i for i,v in enumerate(labels) if re.fullmatch(pattern,v)]
        require(len(selected)==1)
        cols.append(selected[0])
    if label_key(rows[-1][0]) in ('总计','合计'):
        members,control = rows[1:-1],rows[-1]
        first,group=1,''
    else:
        control,*members = rows[1:]
        require(re.match(r'^[一二三四五六七八九十]+[、.]',compact(control[0])) and members and
                all(re.match(r'^\d+[、.]',compact(r[0])) for r in members))
        first,group=2,label_key(control[0])
    def values(row):
        require(len(row)>max(cols))
        out=[]
        for col in cols:
            v=amount(row[col])
            require(v is not None or compact(row[col]) in ('','-','—','–'))
            out.append(None if v is None else v*scale)
        return out
    totals=values(control)
    require(totals[0]==opening and totals[3]==current)
    data=[(label_key(row[0]),values(row)) for row in members]
    require(data and all(name and not re.search(r'其中|合计|小计|总计',name) for name,_ in data)
            and len({name for name,_ in data})==len(data))
    for i,total in enumerate(totals):
        require(sum(nums[i] or Decimal(0) for _,nums in data)==(total or Decimal(0)))
    require((totals[1] or 0)-(totals[2] or 0)==current-opening)
    changes=[]
    for r,(name,(before,plus,minus,after)) in enumerate(data,first):
        require((before or 0)+(plus or 0)-(minus or 0)==(after or 0))
        for side,value in enumerate((plus,minus)):
            if value:
                changes.append((name,side,value,reference(rel,table,r,cols[side+1],True)))
    require(changes)
    return NoteMovements(tuple(totals[1:3]),tuple(changes),group,limits)


def reconcile_schedule(sources,fact,metric,day,current,previous,why,refs,gross):
    evidence=set()
    rel=fact['source'].split('#xlsx/')[0]
    try:
        pair=equity_rollforward(sources,rel,'consolidated',day,evidence,component=metric)
    except AmbiguousNote:
        # A note can substantiate its own movements if there is no independently bound schedule.
        pair=None
    conflict='合并资产负债表与所有者权益变动表对该科目的金额或变动列示不一致，变动构成待核实。'
    addition='';confirmed=set()
    if pair:
        if tuple(cent(v) for v in pair)!=(previous,current):
            return '',set(refs)|evidence,conflict,'',set()
        try:
            addition,gross_conflict,confirmed=checked_movements(sources,rel,evidence,metric,current-previous,gross)
        except AmbiguousNote:
            return '',set(refs)|evidence,conflict,'',set()
        if gross_conflict:
            return '',set(refs)|evidence,gross_conflict,'',set()
    if gross is None:
        return why,set(refs)|evidence,'',addition,None
    if gross.group and metric in gross.group:
        income,matched=nested_income(sources,rel,metric,day,gross,evidence)
        addition+=income
        confirmed.update(matched)
    remaining={src for *_,src in gross.members}-confirmed
    return gross.description(remaining),set(refs)|evidence,'',addition,remaining


def nested_income(sources,rel,metric,day,gross,evidence):
    """A signed income line can corroborate a one-direction change only under its own statement and subgroup."""
    members={}
    for name,side,value,ref in gross.members:
        members.setdefault(name,[]).append((side,value,ref))
    confirmed=set();parts=[]
    for name,entries in members.items():
        if len(entries)!=1:continue
        side,value,ref=entries[0]
        signed=(-value if side else value)
        hits=[f for f in sources.series.formal_current(name,'consolidated',day,'flow','income')
              if f['source'].startswith(rel+'#xlsx/')]
        if len(hits)!=1 or numeric(hits[0])!=signed:continue
        f=hits[0]
        try:
            local=book_proof(sources,f,name,day,'flow','income')
            prefix,address=f['source'].rsplit('/',1)
            sheet=unquote(prefix.split('#xlsx/')[1])
            rows=workbook_rows(sources,rel,sheet)[sheet]
            r,c=(n-1 for n in coordinate_to_tuple(address))
            label,=[i for i in range(c) if label_key(rows[r][i])==name]
            head=parent=None
            for idx in range(r):
                raw=compact(rows[idx][label]) if len(rows[idx])>label else ''
                if re.match(r'^[一二三四五六七八九十]+[、.]',raw):
                    head=idx;parent=None
                elif re.match(r'^\([一二三四五六七八九十]+\)',raw):
                    parent=idx
            require(head is not None and parent is not None and metric in label_key(rows[head][label])
                    and label_key(rows[parent][label])==gross.group)
        except AmbiguousNote:
            continue
        evidence.update({*local,cell(prefix,head,label),cell(prefix,parent,label)})
        confirmed.add(ref);parts.append(f'{name}{signed:,.2f}元')
    return ('合并利润表列示'+'、'.join(parts)+'。' if parts else ''),confirmed


def checked_movements(sources,rel,evidence,metric,difference,gross):
    """Stay in the same column and comparative block as the two authenticated balance cells."""
    prefixes={r.rsplit('/',1)[0] for r in evidence}
    require(len(prefixes)==1)
    prefix=prefixes.pop()
    sheet=unquote(prefix.split('#xlsx/')[1])
    rows=workbook_rows(sources,rel,sheet)[sheet]
    points=[tuple(n-1 for n in coordinate_to_tuple(ref.rsplit('/',1)[1])) for ref in evidence]
    unit={u for i,c in points for u in UNIT.findall(compact(rows[i][c]))}
    require(len(unit)==1)
    scale=UNIT_SCALE[unit.pop()]
    member=[c for i,c in points if compact(rows[i][c])==metric]
    opened=[(i,c) for i,c in points if OPEN.fullmatch(label_key(rows[i][c])) or label_key(rows[i][c])=='期初余额']
    closed=[(i,c) for i,c in points if CLOSE.fullmatch(label_key(rows[i][c])) or label_key(rows[i][c])=='期末余额']
    require(len(member)==len(opened)==len(closed)==1 and opened[0][1]==closed[0][1])
    col=member[0]
    start,label_col=opened[0]
    stop=closed[0][0]
    lines=[(r,label_key(rows[r][label_col])) for r in range(start+1,stop) if len(rows[r])>max(col,label_col)]
    delta=[r for r,title in lines if CHANGE.match(title)]
    if delta:
        require(len(delta)==1)
        i=delta[0]
        evidence.update([cell(prefix,i,label_col),cell(prefix,i,col)])
        printed=amount(rows[i][col])
        require(printed is not None and cent(printed*scale)==difference)
    # Some equity statements identify a movement as an actual withdrawal or appropriation.
    # Cross-check both labelled gross amounts with the note before attaching those descriptions.
    if gross is None:
        return '','',set()
    group_titles={metric,metric+'提取和使用',metric+'提取与使用'}
    parents=[r for r,title in lines if title in group_titles and re.match(r'^\([一二三四五六七八九十]+\)',compact(rows[r][label_col]))]
    if len(parents)!=1:
        return '','',set()
    parent=parents[0]
    group_end=next((r for r,_ in lines if r>parent and re.match(r'^\([一二三四五六七八九十]+\)',compact(rows[r][label_col]))),stop)
    inside=[(r,k) for r,k in lines if parent<r<group_end]
    actions={}
    children={}
    for side,verb in enumerate(('提取','使用')):
        action_pattern=r'(?:\d+[、.])?'+re.escape(verb+metric)
        hits=[r for r,_ in inside if re.fullmatch(action_pattern,compact(rows[r][label_col]))]
        if len(hits)!=1:continue
        r=hits[0]
        value=amount(rows[r][col])
        if value is None:continue
        actions[side]=(verb+metric,value*scale)
        evidence.update([cell(prefix,parent,label_col),cell(prefix,r,label_col),cell(prefix,r,col)])
        # A named use must be physically subordinate to this specific action in the same column.
        for n in range(r+1,group_end):
            raw=compact(rows[n][label_col]) if len(rows[n])>label_col else ''
            if not raw:continue
            child=re.fullmatch(r'其中:(.+)',raw)
            if not child:break
            if len(rows[n])>col and (v:=amount(rows[n][col])) is not None:
                children.setdefault((side,label_key(child[1])),[]).append((v*scale,n))
    if not actions:
        return '','',set()
    statement='、'.join(f'{title}{v:,.2f}元' for title,v in actions.values())
    if any(gross.totals[s] is not None and cent(v)!=cent(gross.totals[s]) for s,(_,v) in actions.items()):
        note='、'.join(title+(f'{v:,.2f}元' if v is not None else '栏未列示金额') for title,v in zip(('本期增加','本期减少'),gross.totals))
        return '',f'合并所有者权益变动表列示{statement}，财务报表附注列示{note}，两份材料的增减毛额不一致，变动构成待核实。',set()
    confirmed=set()
    details=[]
    for name,side,value,ref in gross.members:
        hits=children.get((side,name),[])
        if len(hits)==1 and hits[0][0]==value:
            row=hits[0][1]
            confirmed.add(ref)
            details.append(f'{actions[side][0]}中列示{name}{value:,.2f}元')
            evidence.update([cell(prefix,row,label_col),cell(prefix,row,col)])
    text='合并所有者权益变动表列示'+statement+'。'
    if details:text+='该表中，'+'，'.join(details)+'。'
    return text,'',confirmed
