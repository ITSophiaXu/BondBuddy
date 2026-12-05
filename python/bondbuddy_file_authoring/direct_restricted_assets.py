"""Reproduce the original deduction of restricted cash and inventories from current assets."""
import re
from datetime import date
from decimal import Decimal

from .direct_component_note import (AmbiguousNote,CHAPTER,DEFINITION,SUBJECT,authority,cent,cover_refs,
                                    currency,other_subject,reference,require)
from .direct_component_share import surrounding
from .direct_narrative_series import NON_STATUTORY, agrees, contradicted
from .direct_obligations_narrative import MONEY,TARGET,dated,numeric
from .direct_source_facts import CONTINUATION,DATE,FOREIGN,NOTE_CHAPTER,NOTE_ITEM,UNIT,UNIT_SCALE,amount,compact,label_key,periods


VALUE=r'(?:[-−]?\d[\d,]*(?:\.\d+)?)(?:亿元|万元|千元|元)'
CASH=r'(?:受限货币资金|使用受限的货币资金|受限制的货币资金)'
CLAIM=re.compile(r'^(?:截至|截止至|截止|于)?(?P<day>'+DATE.pattern+r')(?:末)?[,、]?'
                 r'(?P<subject>发行人|公司|本公司|本集团)(?:的)?合并(?:财务报表|报表)?口径(?:下|内)?(?:的)?'
                 r'流动资产(?:余额|合计|总额)?(?:为|是)'+VALUE+r'[,、]其中'+CASH+r'(?:余额)?(?:为|是)'+VALUE+
                 r'[,、]存货(?:余额)?(?:为|是)'+VALUE+r'[,、](?:扣除|剔除)'+CASH+r'(?:和|及|与|、)存货后(?:的)?'
                 r'流动资产(?:余额|合计|总额)?(?:为|是)'+VALUE+r'$')
SUMMARY=r'(?:(?:所有权(?:和|或)使用权|所有权|使用权)(?:受到限制|受限)(?:的)?资产|受限资产)'
HISTORY_TITLE=re.compile(r'^(?:表\d+(?:[-.－]\d+)*[:.、]?)?(?:截至|截止至)?'+DATE.pattern+
                         r'(?:末)?发行人(?:合并(?:口径)?)?'+SUMMARY+r'(?:情况|明细)?(?:表)?$')
DETAIL_TITLE=re.compile(r'^(?:其中)?(?:因(?:(?:抵押|质押|冻结|担保|监管|保证金)(?:、|或|及|和)?)+等)?'
                        r'(?:使用(?:受到限制|受限)的货币资金|受限货币资金|受限制的货币资金)'
                        r'(?:明细|情况)(?:如下|列示如下)?[:。]?$')
RESTRICTION=re.compile('保证金|冻结|质押|抵押|监管资金|共管资金|受限资金')


def original(text,issuer,section):
    found=[]
    sentences=re.split(r'([。；;！？])',compact(text))
    for pos in range(0,len(sentences),2):
        raw=sentences[pos]
        m=CLAIM.fullmatch(raw.replace(issuer,'发行人'))
        if not m or section and section['name']!=issuer and m['subject']!='发行人':
            continue
        days=[d for d,k,_ in periods(m['day']) if k=='point']
        numbers=[(v[1],v[2]) for v in MONEY.finditer(raw)]
        if len(days)==1 and len(numbers)==4:
            found.append((days[0],numbers,''.join(sentences[:pos]+sentences[pos+1:])))
    return found[0] if len(found)==1 else None


def money_cell(rel,table,row,column,scale,refs):
    require(len(table['rows'][row])>column)
    number=amount(table['rows'][row][column])
    require(number is not None and number>=0)
    refs.update((reference(rel,table,row,0),reference(rel,table,row,column),
                 reference(rel,table,0,column,True)))
    return number*scale


def column(table,labels):
    row=table['rows'][0]
    require(bool(row) and compact(row[0]) in ('项目','类别'))
    hits=[c for c,v in enumerate(row) if compact(v) in labels]
    require(len(hits)==1)
    return hits[0]


def restricted_row(rel,table,scale,refs,cash_cells=None):
    c=column(table,('期末账面价值','期末受限金额','期末受限余额'))
    why=column(table,('受限原因','限制原因'))
    hits=[r for r,row in enumerate(table['rows'][1:],1) if row and label_key(row[0])=='货币资金']
    require(len(hits)==1)
    r=hits[0]
    require(len(table['rows'][r])>why and bool(compact(table['rows'][r][why])))
    refs.update((reference(rel,table,r,why),reference(rel,table,0,why,True)))
    if cash_cells is not None:
        cash_cells.add(reference(rel,table,r,c))
    return money_cell(rel,table,r,c,scale,refs)


def published_schedule(rel,table,scale,refs,rounded):
    """Prove the printed total from exclusive asset rows, including their restriction reasons."""
    c=column(table,('期末账面价值','期末受限金额','期末受限余额'))
    why=column(table,('受限原因','限制原因'))
    rows={}
    tolerance=Decimal(0)
    total=None
    require(len(table['rows'][0])==3)
    refs.add(reference(rel,table,0,why,True))
    for r,row in enumerate(table['rows'][1:],1):
        require(len(row)==3 and total is None)
        name=compact(row[0])
        reason=compact(row[why])
        value=money_cell(rel,table,r,c,scale,refs)
        refs.add(reference(rel,table,r,why))
        if rounded:
            tolerance+=Decimal(1).scaleb(amount(row[c]).as_tuple().exponent)*scale/2
        if name in ('合计','总计'):
            require(reason in ('','-','—','–'))
            total=dict(row=r,value=value,source=reference(rel,table,r,c))
        else:
            require(bool(name) and name not in rows and not re.search('其中|小计|合计|总计',name)
                    and reason not in ('','-','—','–'))
            rows[name]=dict(row=r,value=value,reason=reason,source=reference(rel,table,r,c))
    require(rows and '货币资金' in rows and total and
            abs(total['value']-sum(row['value'] for row in rows.values()))<=tolerance)
    return dict(rows=rows,total=total,column=c,basis=compact(table['rows'][0][c]))


def historical_cash(sources,before,whole_table=False):
    results=[]
    for idx,table in sources.blocks.items():
        if 'rows' not in table:
            continue
        nearby=surrounding(sources.blocks,idx)
        titles=[(p,s.replace(sources.issuer,'发行人')) for p,s in nearby if HISTORY_TITLE.fullmatch(s.replace(sources.issuer,'发行人'))]
        if not titles:
            continue
        p,title=titles[-1]
        if [(day,k) for day,k,_ in periods(title)]!=[(before,'point')]:
            continue
        group=[i for i,line in nearby if (('合并' in title and i==p) or re.search(r'发行人及(?:其)?(?:下属|合并范围内的)?子公司受限资产',line.replace(sources.issuer,'发行人'))
               and [(d,k) for d,k,_ in periods(line)]==[(before,'point')])]
        units=[(i,u) for i,s in nearby if i>=p and not FOREIGN.search(s) for u in UNIT.findall(s)]
        require(group and len(units)==1 and not any('母公司' in s or FOREIGN.search(s) or NON_STATUTORY.search(s)
                or contradicted(s,sources.issuer) for _,s in nearby))
        refs={sources.para(n) for n in [p,*group,units[0][0]]}
        scale=UNIT_SCALE[units[0][1]]
        if whole_table:
            register=published_schedule(sources.base,table,scale,refs,rounded=True)
            register.update(table=table,caption=p,introductions=group,unit=units[0][1])
            results.append((register,refs))
        else:
            results.append((restricted_row(sources.base,table,scale,refs),refs))
    require(len(results)==1)
    return results[0]


def cash_summary(rel,table,scale,refs):
    results=[]
    for keys in [('期末余额','期末数'),('年初余额','期初余额','上年年末余额','年初数')]:
        c=column(table,keys)
        rows=table['rows']
        require(len(rows)>=3 and label_key(rows[-1][0]) in ('合计','总计'))
        total=money_cell(rel,table,len(rows)-1,c,scale,refs)
        # A printed empty cell in a cash-category row need not be zero. The
        # printed total is verified independently against the statement.
        results.append(total)
    return tuple(results)


def restricted_details(rel,tables,refs,total_cells=None):
    found={}
    total=None
    for table,scale in tables:
        c=column(table,('期末余额','期末数','期末受限余额'))
        for r,row in enumerate(table['rows'][1:],1):
            require(total is None)
            name=compact(row[0])
            value=money_cell(rel,table,r,c,scale,refs)
            if name in ('合计','总计'):
                total=value
                if total_cells is not None:
                    total_cells.add(reference(rel,table,r,c))
            else:
                require(name not in found and RESTRICTION.search(name) and not re.search('不受限|未受限|非受限|未冻结|解除|解冻|可随时',name))
                found[name]=value
    require(bool(found) and (total is None or cent(sum(found.values()))==cent(total)))
    return sum(found.values())


def note_amount(sources,end,closing,opening,whole_table=False,cash_cells=None):
    results=[]
    for rel,blocks in sources.notes:
        cover=cover_refs(blocks,sources.issuer,end)
        if not cover:
            continue
        schedules={}
        refset={f'{rel}#docx/p/{p}' for p in cover}
        chapter=item=kind=None
        global_policy=[]
        section_policy=[]
        local=[]
        started=False
        in_item=False
        read_table=None
        for b in blocks:
            pos=b['index']
            if 'rows' in b:
                if kind or read_table=='detail':
                    require(not kind or kind not in schedules)
                    name=kind or read_table
                    scale,locations=authority([global_policy,section_policy,local],sources.issuer,end)
                    refset.update(f'{rel}#docx/p/{i}' for i in [chapter,item,*locations])
                    if name=='detail':
                        schedules.setdefault(name,[]).append((b,scale))
                    elif name=='restricted' and whole_table:
                        schedules[name]=published_schedule(rel,b,scale,refset,rounded=False)
                    elif name=='restricted':
                        schedules[name]=restricted_row(rel,b,scale,refset,cash_cells)
                    else:
                        schedules[name]=cash_summary(rel,b,scale,refset)
                    kind=None
                    read_table=name
                else:
                    # A second table without a new caption can continue the
                    # detail. The first table alone cannot certify its total.
                    require(not read_table)
                continue
            line=compact(b.get('text',''))
            if not line:
                continue
            if CONTINUATION.fullmatch(line.strip('():')):
                continue
            if NOTE_CHAPTER.match(line):
                started=True
                in_item=False
                chapter=pos if CHAPTER.fullmatch(label_key(line).replace(sources.issuer,'发行人')) else None
                item,kind=None,None
                section_policy,local=[],[]
                read_table=None
            elif m:=NOTE_ITEM.match(line):
                in_item=True
                item=pos
                title=label_key(m[2])
                kind=('cash' if title=='货币资金' else 'restricted' if re.fullmatch(SUMMARY,title) else None) if chapter is not None else None
                cash_item=chapter is not None and title=='货币资金'
                local=[]
                read_table=None
            elif chapter is not None and in_item and cash_item and DETAIL_TITLE.fullmatch(line):
                kind='detail'
                refset.add(f'{rel}#docx/p/{pos}')
                read_table=None
            elif currency(line) or DEFINITION.search(line) or SUBJECT.search(line) or other_subject(line,sources.issuer):
                if not started:
                    global_policy.append((pos,line))
                elif not in_item:
                    section_policy.append((pos,line))
                else:
                    local.append((pos,line))
            else:
                read_table=None
                kind=None
        if schedules:
            require(schedules.keys()=={'cash','detail','restricted'})
            require(tuple(map(cent,schedules['cash']))==(cent(closing),cent(opening)))
            cash=schedules['restricted']['rows']['货币资金']['value'] if whole_table else schedules['restricted']
            require(cent(restricted_details(rel,schedules['detail'],refset,cash_cells))==cent(cash) and cash<=closing)
            results.append((schedules['restricted'],refset))
    require(len(results)==1)
    return results[0]


def prove(sources,text,loc,section):
    if '流动资产' not in text or not ('扣除' in text or '剔除' in text):
        return None
    claim=original(text,sources.issuer,section)
    if not claim:
        return None
    before,samples,remaining=claim
    end=sources.series.pairs.get(('consolidated',before))
    if not end or end==before:
        return None
    try:
        old=[sources.principal(k,before,True) for k in ('流动资产合计','存货','货币资金')]
        opening=f'{date.fromisoformat(end).year-1}-12-31'
        current=[sources.principal(k,d) for k,d in [('流动资产合计',end),('存货',end),('货币资金',end),('货币资金',opening)]]
        require(all(old) and all(current))
        old_refs=[sources.historical_statement_refs(f) for f in old]
        book_refs=sources.book_headers(current,end)
        require(all(old_refs) and book_refs)
        previous,old_stock,old_cash=map(numeric,old)
        restricted,restriction_refs=historical_cash(sources,before)
        adjusted=previous-restricted-old_stock
        require(0<=restricted<=old_cash and adjusted>=0 and all(agrees(n/UNIT_SCALE[unit],sample)
                for n,(sample,unit) in zip((previous,restricted,old_stock,adjusted),samples)))
        total,stock,cash,book_opening=map(numeric,current)
        cash_cells=set()
        restricted,note_refs=note_amount(sources,end,cash,book_opening,cash_cells=cash_cells)
        require(0<=stock and 0<=cash and stock+cash<=total)
    except AmbiguousNote:
        return None
    from .direct_obligations import shown
    values=[shown(dict(value=n,unit='元'),unit,sample)+unit
            for n,(sample,unit) in zip((total,restricted,stock,total-restricted-stock),samples)]
    disclosure=(f'{dated(end,"point")}，发行人合并口径流动资产余额为{values[0]}，其中受限货币资金为{values[1]}，'
                f'存货为{values[2]}，扣除受限货币资金和存货后的流动资产余额为{values[3]}。')
    return dict(period=end,before=before,values=values,text=disclosure,cash_cells=sorted(cash_cells),remaining=remaining,evidence=sorted(
                {sources.base+'#'+loc,TARGET,*book_refs,*note_refs,*restriction_refs,*(r for group in old_refs for r in group)}))


def disclose_uncertain_deduction(builder,loc,proof):
    from .direct_asset_note_disclosures import disclose_source_period
    from .direct_obligations import relabel
    block=builder.facts.component_shares.blocks[int(loc.split('/')[-1])]
    day=proof['period']
    total,restricted,stock,difference=proof['values']
    text=(f'{dated(day,"point")}合并资产负债表列示流动资产余额{total}、存货{stock}。受限资产附注的期末账面价值栏列示'
          f'受限货币资金{restricted}，与货币资金附注的受限明细加总一致。'
          f'若该受限金额与主表同日同口径，扣除受限货币资金和存货后的流动资产余额为{difference}。')
    issuer=builder.facts.component_shares.issuer
    # Roll only the independently reconstructed four-field sentence. Keep the
    # original prose and preserve the historical figures in the basis note.
    segments=re.split(r'(?<=[。；;！？])',block['text'])
    matches=[i for i,s in enumerate(segments) if original(s,issuer,block.get('entity_section'))]
    update=None
    if len(matches)==1 and len(list(MONEY.finditer(segments[matches[0]])))==len(proof['values']):
        i=matches[0]
        history=segments[i]
        values=iter(proof['values'])
        def rolled_amount(match):
            number=next(values).removesuffix(match[2])
            return number+match[0][len(match[1]):]
        segments[i]=MONEY.sub(rolled_amount,relabel(history,proof['before'],day,'point'))
        basis=(f'下段财务数据中，流动资产及存货取自{dated(day,"point")}合并资产负债表。'
               '受限货币资金取自附注受限资产账面价值，并已与货币资金附注的受限明细总额核对。'
               '下段所列受限金额和扣减后的余额仅在附注与主表同日同口径的假设下适用。')
        history_note=f'原稿的流动性判断沿用其原报告期口径，原稿当时列示：“{history}”'
        update=(''.join(segments),basis,history_note)
    return disclose_source_period(builder,block,day,proof['cash_cells'],text,proof['evidence'],'扣除受限资金后的流动资产',
                                  lists_each_field=True,qualified_update=update)


def verifies(index,item,op,text):
    loc=item['location']
    sources=index.component_shares
    block=sources.blocks.get(int(loc.rsplit('/',1)[1]),{})
    proof=prove(sources,block.get('text',''),loc,block.get('entity_section'))
    return bool(proof and op['kind']=='insert_after' and op['new']==text==proof['text']==item['suggested_insert']
                and {k:proof[k] for k in ('period','before','values')}==item.get('restricted_assets')
                and set(op['evidence'])==set(item['evidence'])==set(proof['evidence']))
