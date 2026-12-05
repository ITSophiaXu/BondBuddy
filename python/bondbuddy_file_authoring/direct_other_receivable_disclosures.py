"""Distinguish total other receivables, dated aging balances, debtor splits and cash collected."""
import re
from datetime import date

from openpyxl import load_workbook

from .direct_component_note import AmbiguousNote, EMPTY, cent, cover_refs, reference, relevant_schedules, require
from .direct_component_share import surrounding
from .direct_counterparty_collections import current_receipt,original_anchor,same_subject_until
from .direct_narrative_series import agrees
from .direct_obligations_narrative import MONEY, TARGET, dated, numeric
from .direct_receivable_concentration import aging, cite, schedule_rows, select_column
from .direct_source_facts import DATE, FINANCIAL_ROLES, UNIT, UNIT_SCALE, amount, checked_path, compact, label_key, periods


TOPIC='其他应收款'
DAY=r'(?:\d+[、.])?(?:截至|截止至|截止)?(?P<day>'+DATE.pattern+r')(?:末)?[,、]?'
SUBJECT=r'(?:发行人|本集团)(?:合并(?:口径)?)?'
PARTY=r'[\u3400-\u9fffA-Za-z0-9()·]{2,64}?'
M=MONEY.pattern
SPLIT=re.compile(DAY+SUBJECT+r'对(?P<party>'+PARTY+r')的其他应收款(?:包括|包含)'+
                 M+r'的(?P<a>非经营性|经营性)(?:款项|往来款)(?:和|及|与|、)'+
                 M+r'的(?P<b>非经营性|经营性)(?:款项|往来款)(?=[,。;！？]|$)')
BAND=r'\d+(?:至\d+)?(?:年|个月|天)(?:以内|以上|以下)?'
TOTAL=re.compile(DAY+SUBJECT+r'其他应收款(?:余额|账面价值)(?:为|是)'+M)
AGED=re.compile(r'[,、](?P<band>'+BAND+r')(?:的)?其他应收款(?:账面余额|余额|金额)?(?:为|是)'+M)
RECOVERY=re.compile(r'(?:(?:截至|截止至|截止)?(?:报告期(?:各期)?末|最近一期末),)?(?P<party>'+PARTY+r')对'
                    +SUBJECT+r'的其他应收款(?:实际)?回款(?:金额)?(?:分别)?(?:为|是)'+M+r'(?:(?:[、,和及与])'+M+r')*')
HISTORY_TITLE=re.compile(r'(?:表\d+(?:[-.－]\d+)*[:.、]?)?(?:(?:最近|近)[一二两三四五六七八九十\d]+年'
                         r'(?:及一期)?末?)?发行人(?:合并(?:口径)?)?其他应收款账龄(?:分类|情况|明细)?表?')
NOTE_AGE=re.compile(r'(?:其他应收款)?按账龄(?:分类)?(?:披露|列示)|其他应收款账龄(?:分类|情况|明细)')


def named(text):
    return text and not re.search('发行人|本集团|本公司|其他债务人|其余债务人|部分客户|若干|假设',text)


def claim(text,issuer):
    sentences=re.split(r'([。;！？])',compact(text).replace(issuer,'发行人'))
    found=[]
    recoveries=[(i,m) for i in range(0,len(sentences),2) if (m:=RECOVERY.fullmatch(sentences[i])) and named(m['party'])]
    for i in range(0,len(sentences),2):
        phrase=sentences[i]
        split=SPLIT.match(phrase)
        total=TOTAL.match(phrase)
        if split and split['a']!=split['b'] and named(split['party']):
            money=MONEY.search(split[0])
            windows=[(i,0,split.end())]
            found.append(('debtor_classification',split,money,split['party'],[],windows))
        elif total and len(recoveries)==1:
            bands=[]
            end=total.end()
            while m:=AGED.match(phrase,end):
                val=MONEY.search(m[0])
                bands.append((m['band'],val[1],val[2]))
                end=m.end()
            if not bands or len({b for b,_,_ in bands})!=len(bands) or (end<len(phrase) and phrase[end]!=','):
                continue
            ri,rec=recoveries[0]
            if same_subject_until(sentences,i,ri):
                found.append(('aging_collections',total,MONEY.search(total[0]),rec['party'],bands,[(i,0,end),(ri,0,rec.end())]))
    if not found and len(recoveries)==1:
        ri,rec=recoveries[0]
        anchor=original_anchor(sentences,ri)
        if anchor and not any(AGED.search(s) for s in sentences):
            before,value,unit,explicit=anchor
            sample=list(MONEY.finditer(rec[0]))[-1]
            phrase=sentences[ri]
            sentences[ri]=''
            return dict(kind='counterparty_collections',before=before,value=value,unit=unit,party=rec['party'],
                        bands=[],remaining=''.join(sentences),explicit_scope=explicit,
                        financial_clause='',receipt_sentence=phrase,receipt_sample=sample[1],receipt_unit=sample[2])
    if len(found)!=1:
        return None
    kind,match,sample,party,bands,windows=found[0]
    days=[d for d,k,_ in periods(match['day']) if k=='point']
    if len(days)!=1:
        return None
    financial_clause=sentences[windows[0][0]][:windows[0][2]] if kind=='aging_collections' else ''
    receipt_sentence=sentences[windows[-1][0]] if kind=='aging_collections' else ''
    for i,start,end in windows:
        sentences[i]=sentences[i][:start]+sentences[i][end:]
    return dict(kind=kind,before=days[0],value=sample[1],unit=sample[2],party=party,bands=bands,
                remaining=''.join(sentences),explicit_scope='合并' in match[0],
                financial_clause=financial_clause,receipt_sentence=receipt_sentence)


def possible_specific_evidence(rows,party,kind):
    relevant=[]
    headings=[]
    for row in rows:
        cells=[compact(v) for v in row if v is not None]
        if any(party in s for s in cells):
            relevant.extend(cells)
        if not any(amount(v) is not None for v in cells):
            headings.extend(s for s in cells if len(s)<80)
    if not relevant:
        return False
    tokens='|'.join([*headings,*relevant])
    return (any(word in tokens for word in ('实际回款','回款金额','收回金额','本期回款')) if kind=='aging_collections'
            else '非经营性' in tokens and '经营性' in tokens.replace('非经营性',''))


def detail_exists(sources,party,kind,end):
    cache=sources.__dict__.setdefault('_other_receivable_detail_search',{})
    key=(party,kind,end)
    if key not in cache:
        found=False
        for _,blocks in sources.notes:
            if not cover_refs(blocks,sources.issuer,end):
                continue
            for block in blocks:
                if 'rows' in block:
                    found|=possible_specific_evidence(block['rows'],party,kind)
                elif party in compact(block.get('text')) and MONEY.search(compact(block.get('text'))):
                    found|=possible_specific_evidence([[block['text']]],party,kind)
        for f in sources.data['materials']:
            if found:
                break
            if f.get('role') not in FINANCIAL_ROLES or not f['path'].lower().endswith('.xlsx'):
                continue
            book=load_workbook(checked_path(sources.root,f['path'],f['sha256']),read_only=True,data_only=True)
            try:
                found=any(possible_specific_evidence(ws.values,party,kind) for ws in book)
            finally:
                book.close()
        cache[key]=found
    return cache[key]


def age_name(value):
    return re.sub(r'^(?P<n>\d+)年以内\(含(?P=n)年\)$',r'\g<n>年以内',compact(value))


def historical_ages(sources,record,refs):
    found=[]
    for n,t in sources.blocks.items():
        if 'rows' not in t:
            continue
        context=surrounding(sources.blocks,n)
        titles=[i for i,s in context if HISTORY_TITLE.fullmatch(s.replace(sources.issuer,'发行人'))]
        if not titles:
            continue
        require(len(titles)==1)
        units=[(i,s) for i,s in context if i>titles[0]]
        require(len(units)==1 and UNIT.fullmatch(units[0][1]))
        scale=UNIT_SCALE[UNIT.fullmatch(units[0][1])[1]]
        table=[(t,scale,[])]
        header,_,rows=schedule_rows(sources.base,table,refs)
        label=select_column(header,{'账龄'}.__contains__)
        cols=[i for i,v in enumerate(header) if [(d,k) for d,k,_ in periods(v)]==[(record['before'],'point')]]
        if not cols:
            continue
        require(len(cols)==1)
        c=cols[0]
        for band,sample,unit in record['bands']:
            matching=[row for row in rows if age_name(row[2][label])==band]
            require(len(matching)==1)
            val=amount(matching[0][2][c])
            require(val is not None and agrees(val*scale/UNIT_SCALE[unit],sample))
            cite(sources.base,table,matching,[label,c],refs)
        refs.update(sources.para(i) for i in [*titles,units[0][0]])
        found.append(n)
    require(len(found)==1)


def component_net(rel,tables,closing,opening,refs):
    require(len(tables)==1)
    header,scale,rows=schedule_rows(rel,tables,refs)
    label=select_column(header,{'项目','类别'}.__contains__)
    cols=[select_column(header,names.__contains__) for names in ({'期末余额','期末数'},{'年初余额','期初余额','年初数'})]
    labels=[label_key(r[label]) for _,_,r in rows]
    require(labels[-1] in ('合计','总计') and len(set(labels))==len(labels) and TOPIC in labels[:-1]
            and set(labels[:-1])<={TOPIC,'应收股利','应收利息'})
    results=[]
    for c,statement in zip(cols,(closing,opening)):
        values=[amount(r[c]) for _,_,r in rows]
        require(all(v is not None or compact(row[c]) in EMPTY for v,(_,_,row) in zip(values,rows)))
        net=values[labels.index(TOPIC)]
        require(net is not None and values[-1] is not None and sum(v for v in values[:-1] if v is not None)==values[-1]
                and cent(values[-1]*scale)==cent(statement))
        results.append(net*scale)
    cite(rel,tables,rows,[label,*cols],refs)
    return results


def current_ages(sources,record,end,closing,opening,refs,age_cells=None):
    results=[]
    require(cent(closing)!=cent(opening))
    for rel,blocks in sources.notes:
        cover=cover_refs(blocks,sources.issuer,end)
        if not cover:
            continue
        groups=relevant_schedules(blocks,sources.issuer,TOPIC,None,end,item_schedule='detail',
                                  classify=lambda s:'summary' if NOTE_AGE.fullmatch(s) else None)
        for group in groups:
            require(len(group['summary'])==len(group['detail'])==1)
            refs.update(f'{rel}#docx/p/{i}' for i in [*cover,*group['refs']])
            component=component_net(rel,group['detail'][0],closing,opening,refs)
            tables=group['summary'][0]
            aging(rel,tables,*component,refs)
            header,scale,rows=schedule_rows(rel,tables,refs)
            c=select_column(header,{'期末数','期末余额','期末'}.__contains__)
            label=select_column(header,{'账龄'}.__contains__)
            selections=[]
            for band,_,_ in record['bands']:
                hits=[row for row in rows if age_name(row[2][label])==band]
                require(len(hits)==1)
                selections.append(amount(hits[0][2][c])*scale)
                if age_cells is not None:
                    table,r,_=hits[0]
                    age_cells.add(reference(rel,table,r,c))
            results.append(selections)
    require(len(results)==1)
    return results[0]


def prove(sources,text,loc,section):
    if TOPIC not in text or section and section['name']!=sources.issuer:
        return None
    record=claim(text,sources.issuer)
    if not record or not (record['explicit_scope'] or sources.scope_refs):
        return None
    mode,before,party,unit=(record[k] for k in ('kind','before','party','unit'))
    end=sources.series.pairs.get(('consolidated',before))
    if not end or end==before:
        return None
    receipt=current_receipt(sources,party,end) if mode in ('aging_collections','counterparty_collections') else None
    if mode!='counterparty_collections' and not receipt and detail_exists(sources,party,mode,end):
        return None
    refs={sources.base+'#'+loc,TARGET,*sources.scope_refs}
    files={f'input.json#materials/{i}' for i,f in enumerate(sources.data['materials'])
           if f['path']!=sources.base and f.get('role') in FINANCIAL_ROLES}
    refs.update(files)
    from .direct_obligations import shown
    try:
        current=sources.principal(TOPIC,end)
        require(current)
        facts=[current]
        ages=[]
        age_cells=set()
        if mode in ('aging_collections','counterparty_collections'):
            old=sources.principal(TOPIC,before,True)
            require(old and agrees(numeric(old)/UNIT_SCALE[unit],record['value']))
            old_refs=sources.historical_statement_refs(old)
            require(old_refs)
            refs.update(old_refs)
        if mode=='aging_collections':
            historical_ages(sources,record,refs)
            opening=sources.principal(TOPIC,f'{date.fromisoformat(end).year-1}-12-31')
            require(opening)
            facts.append(opening)
            ages=current_ages(sources,record,end,numeric(current),numeric(opening),refs,age_cells)
        book_refs=sources.book_headers(facts,end)
        require(book_refs)
        refs.update(book_refs)
    except AmbiguousNote:
        return None
    value=shown(current,unit,record['value'])+unit
    disclosure=f'截至{dated(end,"point")}，发行人合并资产负债表列示的其他应收款总额为{value}。'
    from .direct_note_period_limits import cited_calendar
    age_calendar=cited_calendar(sources,end,age_cells,refs) if age_cells else ''
    gap=None
    if mode in ('counterparty_collections','aging_collections'):
        label=f'{party}对发行人的其他应收款本期实际回款金额'
        if mode=='aging_collections':
            parts=[b+'为'+shown(dict(value=v,unit='元'),u,sample)+u for (b,sample,u),v in zip(record['bands'],ages)]
            disclosure+=('附注按账龄列示的其他应收款账面余额中，' if age_calendar else '按账龄披露的其他应收款账面余额中，')+'，'.join(parts)+'。'
            if age_calendar:
                disclosure+=f'附注列明{age_calendar}，目标期各账龄余额的归属待核实。'
        else:
            disclosure=''
        if receipt:
            fact,physical=receipt
            refs.update(physical)
            sample=list(MONEY.finditer(record['receipt_sentence']))[-1]
            value_received=shown(fact,sample[2],sample[1])
            disclosure+=f'{dated(end,"flow")}，{label}为{value_received}{sample[2]}。'
        else:
            disclosure+=f'{dated(end,"flow")}，{label}待核实，需核对该对手方同口径的本期收款记录。'
    else:
        label=f'发行人对{party}的经营性和非经营性其他应收款分项余额'
        disclosure+=label+'待核实，需按该对手方的往来明细及款项性质分别确认。'
    if not receipt:
        gap=dict(reason=mode+'_unverified',label=label,period=end,evidence=sorted(refs))
    current_values=[value]
    if mode=='aging_collections' and not age_calendar:
        current_values.extend(shown(dict(value=v,unit='元'),u,sample)+u for (_,sample,u),v in zip(record['bands'],ages))
    return dict(summary=dict(kind=mode,period=end,before=before,party=party),text=disclosure,remaining=record['remaining'],
                evidence=sorted(refs),gap=gap,current_values=current_values,financial_clause=record['financial_clause'],
                receipt_sentence=record['receipt_sentence'],note_calendar_limited=bool(age_calendar))


def bind(builder,block,remaining):
    loc=f'docx/p/{block["index"]}'
    proof=prove(builder.facts.component_shares,remaining,loc,block.get('entity_section'))
    if proof:
        builder.add('ready','narrative',loc,block['text'],'current_other_receivable_detail',refs=proof['evidence'],
                    new=proof['text'],op='insert_after',extra=dict(issuer=builder.facts.issuer,fact_bindings=[],
                    other_receivable_detail=proof['summary'],note_calendar_limited=proof['note_calendar_limited'],
                    documentary_gaps=[proof['gap']] if proof['gap'] else [],suggested_insert=proof['text']))
        if proof['gap']:
            builder.limits.append(dict(location=loc,obligation_id=builder.obligations[-1]['id'],**proof['gap']))
        return proof['remaining']
    return remaining


def verifies(index,item,op,text):
    loc=item['location']
    sources=index.component_shares
    block=sources.blocks.get(int(loc.rsplit('/',1)[1]),{})
    proof=prove(sources,block.get('text',''),loc,block.get('entity_section'))
    return bool(proof and item.get('issuer')==sources.issuer and op['kind']=='insert_after' and
                op['new']==text==proof['text']==item.get('suggested_insert') and
                item.get('other_receivable_detail')==proof['summary'] and item.get('documentary_gaps')==([proof['gap']] if proof['gap'] else []) and
                set(op['evidence'])==set(item['evidence'])==set(proof['evidence']))
