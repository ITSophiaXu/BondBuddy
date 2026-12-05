"""Reconcile an issuer's top-five customer receivables against its gross receivable ledger."""
import re
from datetime import date
from decimal import Decimal

from .direct_component_note import (AmbiguousNote, cent, cover_refs, reference, relevant_schedules, require)
from .direct_component_share import surrounding
from .direct_narrative_series import agrees
from .direct_obligations_narrative import CLAUSES, MONEY, TARGET, dated, numeric
from .direct_source_facts import DATE, UNIT, UNIT_SCALE, amount, compact, periods


TOP = r'前(?:五|5)名'
RANK = re.compile(TOP)
TOPIC = '应收账款'
CLAIM = re.compile(r'(?:截至|截止至|截止)?(?P<day>'+DATE.pattern+r')(?:末)?[,、]?'
                   r'(?:发行人|本集团)(?:的)?(?P<scope>合并(?:口径)?)?'+TOP+
                   r'(?:客户|欠款方|债务人)的应收账款(?:期末)?账面余额(?:为|是)'+MONEY.pattern+
                   r'[,;]占(?:发行人)?应收账款(?:期末)?(?:账面)?余额(?:合计数)?(?:的)?'
                   r'(?:比例|比重)(?:为|是)?(?P<share>\d+(?:\.\d+)?)%(?=$|[,。;！？])')
HISTORY_CAPTION = re.compile(r'(?:表\d+(?:[-.－]\d+)*[:.、]?)?(?:截至|截止至|截止)?'+DATE.pattern+
                             r'(?:末)?发行人(?:合并(?:口径)?)?(?:'+TOP+r'(?:客户)?应收账款|应收账款'+TOP+
                             r')(?:明细|情况|明细情况)?表?')
DETAIL_TITLE = re.compile(r'(?:按欠款方归集的)?(?:期末余额)?'+TOP+r'(?:的)?应收账款(?:情况|明细)?'
                          r'|应收账款(?:期末余额)?'+TOP+r'(?:客户)?(?:情况|明细)?')
RATE_COLUMN = re.compile(r'占应收账款(?:期末)?(?:账面)?余额(?:合计数|合计|总额)?(?:的)?(?:比例|比重)(?:\(%\)|%)?')


def original(text, issuer):
    normalized = compact(text)
    if issuer:
        normalized = normalized.replace(issuer,'发行人')
    matches = [m for m in CLAIM.finditer(normalized) if m.start()==0 or normalized[m.start()-1] in '。;！？']
    if len(matches)!=1:
        return None
    match, = matches
    days = [d for d,k,_ in periods(match['day']) if k=='point']
    money = MONEY.search(match[0])
    if len(days)==1 and money:
        return (days[0], money[1], money[2], match['share'], bool(match['scope']),
                normalized[:match.start()]+normalized[match.end():])


def isolate_unproved(text):
    """Keep a top-five subtotal and its share out of whole-account reconciliation."""
    normalized=compact(text)
    removed=[]
    for sentence in re.finditer(r'[^;；。！？!?]+',normalized):
        pieces=list(CLAUSES.finditer(sentence[0]))
        for i,piece in enumerate(pieces):
            if not (RANK.search(piece[0]) and TOPIC in piece[0] and (MONEY.search(piece[0]) or '%' in piece[0])):
                continue
            start,end=piece.span()
            if i+1<len(pieces) and re.match(r'(?:分别)?占(?:发行人)?应收账款',pieces[i+1][0]):
                end=pieces[i+1].end()
            removed.append((sentence.start()+start,sentence.start()+end))
    for start,end in reversed(removed):
        normalized=normalized[:start]+normalized[end:]
    return normalized,bool(removed)


def schedule_type(title):
    if re.fullmatch(r'(?:应收账款)?按账龄(?:分类)?(?:披露|列示)|应收账款账龄(?:分类|情况|明细)',title):
        return 'summary'
    if DETAIL_TITLE.fullmatch(title):
        return 'detail'


def select_column(header, matches):
    hits = [i for i,h in enumerate(header) if matches(compact(h))]
    require(len(hits)==1)
    return hits[0]


def schedule_rows(rel, entries, refs):
    """Keep row provenance for consecutive physical tables with the same header and units."""
    header = prior_scale = None
    result = []
    for table,scale,unit_refs in entries:
        rows = table['rows']
        require(bool(rows))
        current = tuple(map(compact,rows[0]))
        require(header is None or (current==header and prior_scale==scale))
        header,prior_scale = current,scale
        refs.update(f'{rel}#docx/p/{p}' for p in unit_refs)
        result.extend((table,r,row) for r,row in enumerate(rows[1:],1))
    require(header and result and all(len(row)==len(header) for _,_,row in result))
    return header,prior_scale,result


def cite(rel, entries, rows, columns, refs):
    refs.update(reference(rel,t,0,c,True) for t,_,_ in entries for c in columns)
    refs.update(reference(rel,t,r,c) for t,r,_ in rows for c in columns)


def aging_balances(rel,tables,closing,opening,refs):
    head,scale,rows = schedule_rows(rel,tables,refs)
    label = select_column(head,{'账龄'}.__contains__)
    end = select_column(head,{'期末数','期末余额','期末'}.__contains__)
    start = select_column(head,{'年初数','年初余额','期初数','期初余额','年初','期初'}.__contains__)
    labels = [compact(v[label]) for _,_,v in rows]
    require(len(rows)>=4 and labels[-3]=='小计' and labels[-2] in ('减:坏账准备','减:损失准备')
            and labels[-1] in ('合计','总计') and len(set(labels))==len(labels))
    require(all(re.search('年|月|天|日',k) for k in labels[:-3]))
    gross=closing_allowance=None
    for col,statement in ((end,closing),(start,opening)):
        values = [amount(v[col]) for _,_,v in rows]
        require(all(n is not None and n>=0 for n in values))
        subtotal,allowance,net = values[-3:]
        require(sum(values[:-3])==subtotal and subtotal-allowance==net and cent(net*scale)==cent(statement))
        if col==end:
            gross = subtotal*scale
            closing_allowance=allowance*scale
    cite(rel,tables,rows,[label,end,start],refs)
    require(gross>0)
    return gross,closing_allowance


def aging(rel,tables,closing,opening,refs):
    return aging_balances(rel,tables,closing,opening,refs)[0]


def compatible_rounded_sum(values, printed):
    """The sum of independently rounded historic displays may differ by their combined half-units."""
    half_units = sum(Decimal(1).scaleb(n.as_tuple().exponent)/2 for n in [*values,printed])
    return abs(sum(values)-printed)<half_units


def top_five(rel, tables, refs, gross=None, operand_cells=None):
    head,scale,rows = schedule_rows(rel,tables,refs)
    name = select_column(head,{'单位名称','欠款单位','客户名称','欠款方名称'}.__contains__)
    money = select_column(head,{'期末余额','期末账面余额','账面余额'}.__contains__)
    share = select_column(head,RATE_COLUMN.fullmatch)
    require(len(rows)==6)
    names = [compact(row[name]) for _,_,row in rows]
    require(names[-1] in ('合计','总计') and len(set(names))==6 and all(
        s and s not in ('合计','总计','小计','其他','其它','-','—') for s in names[:-1]))
    values = [amount(row[money]) for _,_,row in rows]
    rates = [amount(compact(row[share]).rstrip('%')) for _,_,row in rows]
    require(all(v is not None and v>=0 for v in values) and all(v is not None and 0<=v<=100 for v in rates))
    if gross is None:
        require(compatible_rounded_sum(values[:-1],values[-1]) and compatible_rounded_sum(rates[:-1],rates[-1]))
    else:
        require(sum(values[:-1])==values[-1] and 0<values[-1]*scale<=gross)
        require(all(agrees(v*scale*100/gross,str(p)) for v,p in zip(values,rates)))
    cite(rel,tables,rows,[name,money,share],refs)
    if operand_cells is not None:
        operand_cells.update(reference(rel,t,r,c) for t,r,_ in rows for c in (money,share))
    return values[-1]*scale,rates[-1]


def history(sources,before,sample,unit,share,refs):
    hits = []
    for i,table in sources.blocks.items():
        if 'rows' not in table:
            continue
        nearby = surrounding(sources.blocks,i)
        captions = [(p,s) for p,s in nearby if HISTORY_CAPTION.fullmatch(s.replace(sources.issuer,'发行人'))
                    and [(d,k) for d,k,_ in periods(s)]==[(before,'point')]]
        if not captions:
            continue
        require(len(captions)==1)
        p,_ = captions[0]
        units = [(n,u) for n,s in nearby if n>=p for u in UNIT.findall(s)]
        require(len(units)==1 and all(re.fullmatch(r'(?:金额)?单位(?:为|是|:)?(?:人民币)?(?:亿元|万元|千元|元)(?:[、,/]%)?[。]?',s)
                                     for n,s in nearby if n>p))
        n,u = units[0]
        refs.update((sources.para(p),sources.para(n)))
        hits.append(top_five(sources.base,[(table,UNIT_SCALE[u],[])],refs))
    require(len(hits)==1 and agrees(hits[0][0]/UNIT_SCALE[unit],sample) and agrees(hits[0][1],share))


def note(sources,end,closing,opening,refs,operand_cells=None):
    require(cent(closing)!=cent(opening))
    hits = []
    for rel,blocks in sources.notes:
        covers = cover_refs(blocks,sources.issuer,end)
        if not covers:
            continue
        for g in relevant_schedules(blocks,sources.issuer,TOPIC,None,end,classify=schedule_type):
            require(len(g['summary'])==len(g['detail'])==1)
            refs.update(f'{rel}#docx/p/{i}' for i in [*covers,*g['refs']])
            gross = aging(rel,g['summary'][0],closing,opening,refs)
            value,_ = top_five(rel,g['detail'][0],refs,gross,operand_cells)
            hits.append((value,gross))
    require(len(hits)==1)
    return hits[0]


def prove(sources,text,loc,section):
    claim = original(text,sources.issuer)
    if not claim or (section and section['name']!=sources.issuer):
        return None
    before,sample,unit,sample_rate,explicit_scope,remaining = claim
    end = sources.series.pairs.get(('consolidated',before))
    if not end or end==before or not (explicit_scope or sources.scope_refs):
        return None
    refs = {sources.base+'#'+loc,TARGET,*sources.scope_refs}
    try:
        history(sources,before,sample,unit,sample_rate,refs)
        opening = f'{date.fromisoformat(end).year-1}-12-31'
        facts = [sources.principal(TOPIC,d) for d in (end,opening)]
        require(all(facts))
        book_refs = sources.book_headers(facts,end)
        require(book_refs)
        refs.update(book_refs)
        cells=set()
        value,gross = note(sources,end,*map(numeric,facts),refs,cells)
    except AmbiguousNote:
        return None
    from .direct_obligations import shown, percentage
    balance = shown(dict(value=value,unit='元'),unit,sample)+unit
    ratio = percentage(value,gross,sample_rate+'%')
    disclosure = (f'截至{dated(end,"point")}，发行人合并口径前五名客户的应收账款账面余额为{balance}，'
                  f'占应收账款账面余额的比例为{ratio}。')
    from .direct_note_period_limits import cited_calendar
    if definition:=cited_calendar(sources,end,cells,refs):
        disclosure=(f'{dated(end,"point")}合并资产负债表列示应收账款{numeric(facts[0]):,.2f}元。'
                    f'附注列示前五名客户应收账款账面余额{balance}，占表列账面余额的比例为{ratio}。'
                    f'附注列明{definition}，目标期前五名余额、占比及客户集中度待核实。')
    return dict(period=end,before=before,amount=balance,share=ratio,text=disclosure,remaining=remaining,evidence=sorted(refs),
                note_calendar_limited=bool(definition))


def verifies(index,item,op,text):
    loc = item['location']
    sources = index.component_shares
    block = sources.blocks.get(int(loc.rsplit('/',1)[1]),{})
    proof = prove(sources,block.get('text',''),loc,block.get('entity_section'))
    return bool(proof and item.get('issuer')==sources.issuer and op['kind']=='insert_after' and
                op['new']==text==proof['text']==item.get('suggested_insert') and
                {k:proof[k] for k in ('period','before','amount','share')}==item.get('receivable_concentration') and
                set(op['evidence'])==set(item['evidence'])==set(proof['evidence']))
