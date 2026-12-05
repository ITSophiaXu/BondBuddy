"""Reconcile the ordinary long-term payable note subaccount separately from special payables."""
import re
from decimal import Decimal

from .direct_component_note import (AmbiguousNote,CHAPTER,DEFINITION,SUBJECT,authority,cent,cover_refs,
                                    currency,other_subject,reference,require)
from .direct_component_share import REPORT_WINDOW,SCHEDULE_PREFIX
from .direct_narrative_comparisons import DECREASE,DELTA,agrees as movement_agrees,rate_change,year_end
from .direct_narrative_series import agrees,sequence
from .direct_obligations_narrative import MONEY,TARGET,dated,numeric
from .direct_source_facts import CONTINUATION,DATE,NOTE_CHAPTER,NOTE_ITEM,UNIT,UNIT_SCALE,amount,compact,label_key,periods
from .direct_note_table_declarations import BELOW,NOTE,qualified


ACCOUNT='长期应付款'
SPECIAL='专项应付款'
THIS_OR_PREVIOUS=re.compile(rf'^(?:{NOTE})?(?:本表|上表|该表|此表|上述表格|表内|表中)')
SERIES=re.compile(r'^(?:最近|近)[一二两三四五六七八九十\d]+年(?:及|和|又)一期末,发行人(?:合并(?:口径)?)?长期应付款(?:余额)?分别(?:为|是)(.+)$')
MOVEMENT=re.compile(r'^(?:截至)?(?P<day>'+DATE.pattern+r')(?:末)?[,]?发行人(?:合并(?:口径)?)?长期应付款'
                    r'较(?P<base>(?:19|20)\d{2})年(?:末|底)?(?P<amount>.+?元),(?P<rate>[^,]+%)(?:,(?P<cause>.+))?$')
CAUSE=re.compile(r'^主要系(.+?)(?:固定资产)?融资租赁(?:款)?(减少|下降|增加|增长)(?:所致|导致)$')
COMPOSITION=re.compile(r'^报告期内,发行人长期应付款主要(?:为|系)(.+?)(?:固定资产)?融资租赁等款项$')


def original(text,issuer):
    """All three numerical statements must explicitly name the issuer."""
    parts=re.split(r'([。；;！？])',compact(text))
    for pos in range(0,len(parts),2):
        s=parts[pos].replace(issuer,'发行人')
        listed=SERIES.fullmatch(s)
        if not listed or pos+4>=len(parts):
            continue
        samples=sequence(listed[1],MONEY)
        claims=[]
        for offset in (2,4):
            # Only replace the subject's first occurrence; the attribution may
            # itself include the issuer as a named party.
            raw=parts[pos+offset]
            m=MOVEMENT.fullmatch(raw if '发行人' in raw else raw.replace(issuer,'发行人',1))
            if not m:
                break
            day=[d for d,k,_ in periods(m['day']) if k=='point']
            delta,rate=DELTA.fullmatch(m['amount']),rate_change(m['rate'])
            if len(day)!=1 or not delta or not rate or m['base']+'-12-31'!=year_end(day[0]):
                break
            claims.append(dict(day=day[0],base=m['base']+'-12-31',amount=delta,rate=rate,cause=m['cause']))
        if len(samples)>=3 and len(claims)==2 and claims[0]['day']==claims[1]['base'] and not claims[0]['cause']:
            start=pos
            composition=None
            if pos>=2:
                intro=COMPOSITION.fullmatch(parts[pos-2])
                if intro:
                    composition=intro[1]
                    start=pos-2
            return samples,claims,''.join(parts[:start]+parts[pos+5:]),composition


def read_table(rel,b,cols,scale,refs):
    result={}
    require(len(b['rows'])>=2 and compact(b['rows'][0][0]) in ('项目','类别'))
    for r,row in enumerate(b['rows'][1:],1):
        require(bool(row))
        key=compact(row[0])
        require(key and key not in result)
        cells={}
        for day,c in cols.items():
            require(c<len(row))
            require('%' not in compact(row[c]))
            number=amount(row[c])
            require(number is None and compact(row[c]) in ('','-','—','–') or number is not None and number>=0)
            cells[day]=number*scale if number is not None else None
            refs.update((reference(rel,b,0,c,True),reference(rel,b,r,0),reference(rel,b,r,c)))
        result[key]=cells
    return result


def category(table):
    require(set(table)=={ACCOUNT,SPECIAL,'合计'})
    for day,total in table['合计'].items():
        a,b=table[ACCOUNT][day],table[SPECIAL][day]
        require(None not in (a,b,total) and cent(a+b)==cent(total))


def printed_detail_reconciles(block,cols):
    rows=block['rows']
    if compact(rows[-1][0])!='合计':
        return False
    for c in cols:
        printed=[amount(r[c]) for r in rows[1:]]
        if printed[-1] is None:
            return False
        shown=[v for v in printed if v is not None]
        # A published total may use unrounded source balances. Bound the
        # difference by half a printed unit for each reported operand and total.
        bound=sum(Decimal(1).scaleb(v.as_tuple().exponent)/2 for v in shown)
        if abs(sum(v for v in printed[:-1] if v is not None)-printed[-1])>bound:
            return False
    return True


def historical_policy_refs(sources,table,title,near,unit):
    from .direct_classification_scope import different_basis
    from .direct_financial_ratio_schedules import attached_basis
    from .direct_note_schedule_rollforward import header_basis_safe
    # A note attached below the preceding table stays there when the next caption follows it.
    previous=next((sources.blocks[i] for i in range(title-1,-1,-1) if 'rows' in sources.blocks.get(i,{})),None)
    former={i for i,line in attached_basis(sources,previous) if THIS_OR_PREVIOUS.match(line)} if previous else set()
    context=[(i,line) for i,line in near if i not in former]
    context.extend((i,line) for i,line in attached_basis(sources,table,through_section=True) if not BELOW.match(line))
    require(header_basis_safe([table['rows'][0],*[[v] for _,v in context]],sources.issuer,'consolidated',unit))
    require(not any(qualified(v) or different_basis(v) for _,v in context))
    return {sources.para(i) for i,_ in context}


def history(sources,days,compare_opening=None):
    from .direct_financial_ratio_schedules import schedule_context
    result={}
    refs=set()
    for idx,table in sources.blocks.items():
        if 'rows' not in table:
            continue
        nearby=schedule_context(sources,table)
        names=[]
        for i,line in nearby:
            title=SCHEDULE_PREFIX.sub('',line.replace(sources.issuer,'发行人'),count=1)
            if not title.startswith('发行人'):
                continue
            title=REPORT_WINDOW.sub('',title.removeprefix('发行人'),count=1)
            match=re.fullmatch(r'(?:合并(?:口径)?)?长期应付款(分类|构成|明细)?(?:情况|表)',title)
            if match:
                names.append((i,'classification' if match[1] in ('分类','构成') else 'detail'))
        if not names:
            continue
        pos,kind=names[-1]
        axis={}
        for c,h in enumerate(table['rows'][0]):
            dates=periods(h)
            if len(dates)==1 and dates[0][1]=='point':
                require(dates[0][0] not in axis)
                axis[dates[0][0]]=c
        if not set(days)<=axis.keys():
            continue
        units=[(i,u) for i,s in nearby if i>=pos for u in UNIT.findall(s)]
        require(len(units)==1 and kind not in result)
        refs.update(historical_policy_refs(sources,table,pos,nearby,units[0][1]))
        result[kind]=read_table(sources.base,table,{d:axis[d] for d in days},UNIT_SCALE[units[0][1]],refs)
        if kind=='classification' and compare_opening:
            opening,declared=compare_opening
            for row in table['rows'][1:]:
                key=compact(row[0])
                require(key in declared and agrees(declared[key][opening]/UNIT_SCALE[units[0][1]],row[axis[opening]]))
        if kind=='detail':
            result['detail_checked']=printed_detail_reconciles(table,[axis[d] for d in days])
    require(result.keys()=={'classification','detail','detail_checked'})
    classification,detail=result['classification'],result['detail']
    category(classification)
    require('合计' in detail and len(detail)>1)
    for day in days:
        # Both published totals are independently labelled. Summing balances
        # rounded individually may differ by one displayed digit.
        require(detail['合计'][day]==classification[ACCOUNT][day])
        principal=sources.principal(ACCOUNT,day,True)
        require(principal and numeric(principal)==classification['合计'][day])
        source_refs=sources.historical_statement_refs(principal)
        require(source_refs)
        refs.update(source_refs)
    return classification,detail if result['detail_checked'] else {},refs


def classification_policy(blocks,table,issuer,day,scale):
    """Use the governing chapter and both sides of this physical table, including continuations."""
    from .direct_classification_scope import classification_scope_refs,validate
    from .direct_note_table_declarations import attached_declaration_lines,verified_marker_meanings
    refs=classification_scope_refs(blocks,table['index'],issuer,day)
    attached=attached_declaration_lines(blocks,[table],issuer,balance_columns=True)
    for line in attached.values():
        validate(line,issuer,day)
    for axis in ('closing','opening'):
        meanings=verified_marker_meanings(attached,issuer,day,'point',scale,balance_column=axis)
        require(all(meaning=='zero' for meaning in meanings.values()))
    return refs|set(attached)


def note_tables(sources,end,opening,*,member_cells=None):
    from .direct_classification_scope import scoped_authority_blocks
    found=[]
    for rel,blocks in sources.notes:
        cover=cover_refs(blocks,sources.issuer,end)
        if not cover:
            continue
        blocks=scoped_authority_blocks(blocks,ACCOUNT)
        refs={f'{rel}#docx/p/{i}' for i in cover}
        chapter=item=mode=None
        global_policy,section_policy,local=[],[],[]
        seen_chapter=seen_item=False
        classification=None
        detail={}
        closing_cells={}
        ordinary_members={}
        for block in blocks:
            p=block['index']
            if 'rows' in block:
                if mode not in ('classification','detail'):
                    continue
                scale,positions=authority([global_policy,section_policy,local],sources.issuer,end)
                refs.update(f'{rel}#docx/p/{i}' for i in [chapter,item,*positions])
                refs.update(f'{rel}#docx/p/{i}' for i in classification_policy(blocks,block,sources.issuer,end,scale))
                head=[compact(h) for h in block['rows'][0]]
                closing=[c for c,h in enumerate(head) if h in ('期末余额','期末数')]
                start=[c for c,h in enumerate(head) if h in ('年初余额','上年年末余额','期初余额')]
                require(len(closing)==len(start)==1)
                table=read_table(rel,block,{end:closing[0],opening:start[0]},scale,refs)
                if mode=='classification':
                    require(classification is None)
                    category(table)
                    classification=table
                else:
                    require(not (detail.keys()&table.keys()) and '合计' not in detail)
                    detail.update(table)
                proven_rows=(ACCOUNT,'合计') if mode=='classification' else ('合计',)
                for r,row in enumerate(block['rows'][1:],1):
                    key=compact(row[0])
                    if key in proven_rows:
                        closing_cells[reference(rel,block,r,closing[0])]=(key,table[key][end])
                    elif mode=='detail':
                        ordinary_members[reference(rel,block,r,closing[0])]=(key,table[key][end])
                continue
            line=compact(block.get('text',''))
            if not line or CONTINUATION.fullmatch(line.strip('():')):
                continue
            if NOTE_CHAPTER.match(line):
                chapter=p if CHAPTER.fullmatch(label_key(line).replace(sources.issuer,'发行人')) else None
                seen_chapter,seen_item=True,False
                item,mode=None,None
                section_policy,local=[],[]
            elif m:=NOTE_ITEM.match(line):
                seen_item=True
                item=p if chapter is not None and label_key(m[2])==ACCOUNT else None
                mode='classification' if item is not None else None
                local=[]
            elif item is not None and re.fullmatch(r'(?:\d+[、.]|[(]\d+[)])长期应付款',line):
                mode='detail_heading'
                refs.add(f'{rel}#docx/p/{p}')
            elif mode=='detail_heading' and re.fullmatch(r'长期应付款(?:按性质列示|(?:性质)?明细(?:情况)?)[:。]?',line):
                mode='detail'
                refs.add(f'{rel}#docx/p/{p}')
            elif currency(line) or DEFINITION.search(line) or SUBJECT.search(line) or other_subject(line,sources.issuer):
                if not seen_chapter:
                    global_policy.append((p,line))
                elif not seen_item:
                    section_policy.append((p,line))
                else:
                    local.append((p,line))
            else:
                mode=None
        if classification is not None or detail:
            require(classification and '合计' in detail and len(detail)>1)
            for d in (end,opening):
                claimed=detail['合计'][d]
                values=[v[d] for k,v in detail.items() if k!='合计']
                require(claimed is not None and cent(claimed)==cent(classification[ACCOUNT][d])
                        and cent(sum(v for v in values if v is not None))==cent(claimed))
                if d==end:
                    require(None not in values)
            found.append((classification,detail,refs,closing_cells,ordinary_members))
    require(len(found)==1)
    classification,detail,refs,closing_cells,members=found[0]
    if member_cells is not None:
        member_cells.update(members)
    return classification,detail,refs,closing_cells


def reconciled_closing_cells(sources,end):
    """Date the classification total, the ordinary subaccount and the ordinary subtotal by their physical cells."""
    cache=sources.__dict__.setdefault('payable_subaccount_calendars',{})
    if end not in cache:
        try:
            opening=year_end(end)
            members={}
            classification,_,refs,cells=note_tables(sources,end,opening,member_cells=members)
            controls=[sources.principal(ACCOUNT,d) for d in (end,opening)]
            require(all(controls))
            book=sources.book_headers(controls,end)
            require(book and len(cells)==3)
            ordinary,special,total=(classification[k] for k in (ACCOUNT,SPECIAL,'合计'))
            require(total[end]!=total[opening] and ordinary[end]!=ordinary[opening] and
                    all(special[d]>0 and cent(total[d])==cent(numeric(control))
                        for d,control in zip((end,opening),controls)))
            _,_,prior_refs=history(sources,[opening],compare_opening=(opening,classification))
            cache[end]=(cells,controls[0]['source'],refs|prior_refs|set(book))
            sources.__dict__.setdefault('ordinary_payable_members',{})[end]=members
        except AmbiguousNote:
            cache[end]=({},None,set())
    return cache[end]


def reconciled_source(sources,field,end):
    if not getattr(sources,'series',None) or field.axis!='期末' or field.unit not in UNIT_SCALE or field.value is None:
        return None
    cells,source,_=reconciled_closing_cells(sources,end)
    if any(cells.get(r)==(field.row,field.value*UNIT_SCALE[field.unit]) for r in field.refs):
        return source
    return None


def noncurrent_lease_receipt(sources,field,end,reported):
    """Reusing a dated payable as lease debt requires the entire independently reconciled lease roster."""
    from .direct_liability_notes import COMPANY_LEASE
    from .direct_note_schedule_rollforward import actual_sources
    if field.topic!=ACCOUNT or field.row!=ACCOUNT or not reconciled_source(sources,field,end):
        return set()
    _,_,proof=reconciled_closing_cells(sources,end)
    members=sources.ordinary_payable_members[end]
    if (not members or len(reported)!=len(members) or
            any(not COMPANY_LEASE.fullmatch(name) or not name.endswith('融资租赁') for name,_ in members.values()) or
            {ref:value for value,ref in reported}!={ref:v for ref,(_,v) in members.items()}):
        return set()
    refs=set(proof)
    try:
        actual_sources(sources,refs)
    except AmbiguousNote:
        return set()
    return refs


def classification_total(sources,field):
    """Only the physical total of ordinary and special payables is the primary-statement line."""
    for rel,blocks in getattr(sources,'notes',()):
        if rel!=field.rel:
            continue
        tables={int(ref.rsplit('/',3)[1]) for ref in field.refs if ref.startswith(rel+'#docx/t/')}
        for block in blocks:
            rows=block.get('rows',[])
            if block['index'] in tables and len(rows)==4 and {compact(r[0]) for r in rows[1:] if r}=={ACCOUNT,SPECIAL,'合计'}:
                return True
    return False


def original_change(claim,balances):
    delta=balances[claim['day']]-balances[claim['base']]
    for field in ('amount','rate'):
        part=claim[field]
        unit=part['unit'] if field=='amount' else '%'
        require(movement_agrees(delta,balances[claim['base']],dict(printed=part['value'],unit=unit,decrease=part['direction'] in DECREASE)))


def format_amount(n,unit,sample):
    from .direct_obligations import shown
    return shown(dict(value=n,unit='元'),unit,sample)+unit


def lease_name(row):
    return re.sub(r'(?:固定资产)?融资租赁(?:款)?$','',row)


def split_names(raw,known):
    if not raw:
        return []
    # Split between schedule labels, not at a conjunction within a company name.
    labels='|'.join(re.escape(n) for n in sorted(known,key=len,reverse=True))
    if labels and re.fullmatch('(?:'+labels+')(?:[、和与及](?:'+labels+'))*',raw):
        return re.findall(labels,raw)
    return re.split('[、和与及]',raw)


def named_leases(composition,cause,old,detail,day,opening,end,sample,unit):
    from .direct_obligations import percentage
    known={lease_name(k) for k in (*old,*detail) if k!='合计'}
    match=CAUSE.fullmatch(cause) if cause else None
    factors=split_names(match[1],known) if match else []
    principal=split_names(composition,known)
    sentences=[]
    pending=['原段所述融资租赁变动原因'] if cause and not match else []
    prior_changes=[]
    for name in dict.fromkeys([*principal,*factors]):
        h=[v for k,v in old.items() if lease_name(k)==name]
        c=[v for k,v in detail.items() if lease_name(k)==name and '融资租赁' in k]
        if len(h)!=1 or len(c)!=1 or c[0].get(end) is None:
            pending.append(name+'融资租赁')
            continue
        text=name+'融资租赁余额为'+format_amount(c[0][end],unit,sample)
        if name in principal and detail['合计'][end]>0:
            text+='，占该分项余额的'+percentage(c[0][end],detail['合计'][end],'0.00%')
        if name in factors:
            if (None in (h[0].get(day),h[0].get(opening),c[0].get(opening)) or not agrees(
                    c[0][opening]/UNIT_SCALE[unit],format_amount(h[0][opening],unit,sample).removesuffix(unit))):
                pending.append(name+'融资租赁的可比年初余额')
            else:
                prior_changes.append(h[0][day]-h[0][opening])
                difference=c[0][end]-c[0][opening]
                arrow='增加' if difference>0 else '减少'
                text+='，'+('与年初持平' if not difference else '较年初'+arrow+format_amount(abs(difference),unit,sample))
        sentences.append(text+'。')
    if factors and len(prior_changes)==len(factors) and (sum(prior_changes)==0 or
            (sum(prior_changes)<0)!=(match[2] in ('下降','减少'))):
        pending.append('原段所列融资租赁的历史变动方向')
    return ''.join(sentences),pending


def prove(sources,text,loc):
    if ACCOUNT not in text or '融资租赁' not in text:
        return None
    claim=original(text,sources.issuer)
    if not claim:
        return None
    samples,changes,remaining,composition=claim
    latest=changes[-1]
    day,opening=latest['day'],latest['base']
    pairs=sources.series.pairs
    end=pairs.get(('consolidated',day))
    days=sorted(p for s,p in pairs if s=='consolidated' and p<=day)[-len(samples):]
    if not end or end==day or year_end(end)!=opening or len(days)!=len(samples) or any(
            pairs.get(('consolidated',d))!=d for d in days if d!=day):
        return None
    try:
        require(all(c['day'] in days and c['base'] in days for c in changes))
        historic,old_detail,old_refs=history(sources,days)
        h=historic[ACCOUNT]
        require(all(agrees(h[d]/UNIT_SCALE[u],v) for d,(v,u) in zip(days,samples)))
        for change in changes:
            original_change(change,h)
        classification,detail,note_refs,closing_cells=note_tables(sources,end,opening)
        principals=[sources.principal(ACCOUNT,d) for d in (end,opening)]
        require(all(principals))
        book_refs=sources.book_headers(principals,end)
        require(book_refs and all(cent(classification['合计'][d])==cent(numeric(f)) for d,f in zip((end,opening),principals)))
        samples_by_date=dict(zip(days,samples))
        sample,unit=samples_by_date[opening]
        require(all(agrees(classification[k][opening]/UNIT_SCALE[unit],format_amount(historic[k][opening],unit,sample).removesuffix(unit))
                    for k in (ACCOUNT,SPECIAL,'合计')))
        previous,current=classification[ACCOUNT][opening],classification[ACCOUNT][end]
        require(previous>0)
    except AmbiguousNote:
        return None
    delta=current-previous
    unit=latest['amount']['unit']
    display=format_amount(abs(delta),unit,latest['amount']['value'])
    from .direct_obligations import percentage
    rate=percentage(abs(delta),previous,latest['rate']['value']+'%')
    change='与年初持平' if not delta else ('较年初增加'+display+'，增幅为'+rate if delta>0 else '较年初减少'+display+'，降幅为'+rate)
    sample,display_unit=samples[-1]
    sentence=f'{dated(end,"point")}，发行人合并报表附注中长期应付款分项（不含专项应付款）余额为'+format_amount(current,display_unit,sample)+'，'+change+'。'
    names,gaps=named_leases(composition,latest['cause'],old_detail,detail,day,opening,end,sample,display_unit)
    from .direct_note_period_limits import cited_calendar, source_columns
    fields=source_columns(sources,end)
    included={r for r in note_refs if (f:=fields.get(r)) and f.topic==ACCOUNT and
              (f.row==ACCOUNT or f.row in detail and lease_name(f.row) in names)}
    definition=cited_calendar(sources,end,included,note_refs)
    if definition:
        verified,_,evidence=reconciled_closing_cells(sources,end)
        if verified and verified==closing_cells:
            note_refs.update(evidence)
            sentence+=(f'合并资产负债表期末列示总额{numeric(principals[0]):,.2f}元，期末、年初余额分别与附注两列分类合计相符，'
                       '普通分项也分别与两列明细合计相符。'
                       f'附注列明{definition}。'+names+f'上述融资租赁明细的余额、占比和变动在{dated(end,"point")}的归属待核实。')
        else:
            sentence=(f'{dated(end,"point")}合并资产负债表列示长期应付款总额{numeric(principals[0]):,.2f}元。'
                  f'附注列明{definition}。按附注两列列示，长期应付款分项（不含专项应付款）余额为'
                  +format_amount(current,display_unit,sample)+'，'+change+'。'+names+
                  f'上述分项余额、占比和变动在{dated(end,"point")}的归属待核实。')
    else:
        sentence+=names
    if gaps:
        sentence+='原段提及的'+'、'.join(gaps)+'与本期明细的对应关系待核实。'
    refs=sorted({sources.base+'#'+loc,TARGET,*old_refs,*note_refs,*book_refs})
    return dict(period=end,before=day,base_period=opening,text=sentence,remaining=remaining,evidence=refs,note_calendar_limited=bool(definition),
                gaps=[dict(label=k,reason='lease_component_unreconciled',period=end,evidence=refs) for k in gaps])


def verifies(index,item,op,text):
    sources=index.component_shares
    loc=item['location']
    b=sources.blocks.get(int(loc.rsplit('/',1)[1]),{})
    proof=prove(sources,b.get('text',''),loc)
    return bool(proof and op['kind']=='insert_after' and op['new']==text==proof['text']==item['suggested_insert'] and
                proof['gaps']==item['documentary_gaps'] and set(proof['evidence'])==set(item['evidence'])==set(op['evidence']) and
                item.get('payable_component')=={k:proof[k] for k in ('period','base_period','before')})
