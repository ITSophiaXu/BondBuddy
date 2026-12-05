"""Distinguish financing carrying amounts from independently reported issuer-wide debt."""
import re
from .direct_component_note import AmbiguousNote,cover_refs,require
from .direct_source_facts import NOTE_CHAPTER,UNIT,UNIT_SCALE,amount,compact,periods,scopes


PRINCIPAL=r'(?:合同)?(?:未偿(?:还)?|待偿(?:还)?|剩余)?本金'
CARRYING=r'账面(?:余额|净额|价值|金额)'
BASIS=re.compile(r'(?P<principal>'+PRINCIPAL+r')|'+CARRYING)
FORWARD_TABLE=re.compile(r'^(?:(?:注|说明)[:、.]?)?(?:下表|下列表|以下表)')
NOTE_PREFIX=r'^(?:(?:注\d*|说明)[:、.]?)?'
TABLE_WORD=r'(?:本表|上表|下表|该表|此表|上述表格|下列表格)'
AMOUNT_WORD=r'(?:金额|余额|数据|统计口径|计量口径|口径)'
BASIS_NOTE=re.compile(NOTE_PREFIX+'(?:'+TABLE_WORD+'|所列金额|'+AMOUNT_WORD+')')
TABLE_MEASURE=re.compile(NOTE_PREFIX+r'(?:'+TABLE_WORD+r'(?:所列|列示的|所载|各项)?'+AMOUNT_WORD+r'?|所列金额|'
                         +AMOUNT_WORD+r')(?:均|全部|统一)?(?:按照|按|为|系|指|以|采用|列示)(?:'+PRINCIPAL+'|'+CARRYING+')')
DISCLOSURE=re.compile(r'截至(?P<day>(?:19|20)\d{2}年\d{1,2}月(?:末|\d{1,2}日)),'
                      r'发行人合并口径(?P<due>一年以内到期的|一年内到期的)?'
                      r'有息(?:债务|负债)(?:(?P<principal>'+PRINCIPAL+r')|账面)?(?:余额|总额|合计)为'
                      r'(?P<amount>[\d,]+(?:\.\d+)?)(?P<unit>亿元|万元|千元|元)[。.]?')
LIMITED=re.compile(r'仅|只(?:含|计|包括|统计)|(?:未|不)(?:含|包括|包含|涵盖|计入|纳入|覆盖|考虑)|'
                   r'剔除|除外|局限于|预测|预计|假设|非实际|预算|备考|模拟|(?:借款|银行贷款|债券|租赁)(?:口径|范围)')
POLICY=re.compile(r'^(?:(?:发行人|本集团|本公司|公司)(?:的)?)?(?:注|说明|口径|以上|上述|上列|前述|'
                  r'此(?:次|项|表)|该(?:值|数|金额|表|项|口径)|以下|下列|本(?:次|表|项|段|节)|数据|按)')
DAY=r'(?:19|20)\d{2}年\d{1,2}月(?:末|\d{1,2}日)'
DEBT_TITLE=re.compile(r'(?:表\d+(?:[-.－]\d+)*[.:、]?)?(?:截至'+DAY+r')?'
                      r'(?:发行人|本集团|本公司)(?:合并(?:口径)?)?有息(?:负债|债务)'
                      r'(?:'+PRINCIPAL+'|'+CARRYING+r')?(?:期限结构|总体情况|余额情况|构成情况|构成|明细|情况)?(?:表)?'
                      r'(?:\((?:按)?(?:'+PRINCIPAL+'|'+CARRYING+r')(?:口径)?(?:列示)?\))?')
ALL_AXIS={'全部','全期限','全部期限','全部余额','总额','全部金额','合计','期末余额'}
DUE_AXIS={'一年内到期','一年以内到期','一年内到期金额','一年以内到期金额','一年以内(含1年)','一年以内(含一年)'}
FORMAL_LABELS={'interest':('有息债务总额','有息负债总额','有息债务合计','有息负债合计','有息债务本金总额','有息负债本金总额',
                           '有息债务余额','有息负债余额','全部有息债务','全部有息负债'),
               'current':('一年内到期的有息债务','一年内到期的有息负债','一年内到期的有息债务总额','一年以内到期的有息债务总额',
                          '一年内到期的有息债务本金','一年以内到期的有息债务本金','一年内到期有息债务','一年内到期有息负债')}

def governs(line,issuer):
    line=compact(line).replace(issuer,'发行人')
    return bool(POLICY.match(line) or re.search('(?:有息(?:债务|负债)|统计(?:范围|口径)|债务(?:数据|范围|统计))',line)
                and (LIMITED.search(line) or periods(line)))

def attached(blocks,at,direction,issuer):
    result=[]
    for pos in range(at+direction,len(blocks) if direction>0 else -1,direction):
        b=blocks[pos]
        if 'rows' in b:break
        line=compact(b.get('text')).replace(issuer,'发行人')
        if not line:continue
        if (NOTE_CHAPTER.match(line) or re.match(r'^\([一二三四五六七八九十\d]+\)',line) or
                DISCLOSURE.fullmatch(line) or DEBT_TITLE.fullmatch(line) or not governs(line,issuer)):break
        result.append((b['index'],line))
    return result

def safe_context(context,issuer,end,unit=None):
    from .direct_note_schedule_rollforward import header_basis_safe
    return (header_basis_safe([[s] for _,s in context],issuer,'consolidated',unit) and
            all(not LIMITED.search(s) and all(d==end and k=='point' for d,k,_ in periods(s)) for _,s in context))


def declared_bases(text):
    return {'principal' if m['principal'] else 'carrying' for m in BASIS.finditer(text)}


def axis_without_basis(text):
    text=re.sub(r'\((?:按)?(?:'+PRINCIPAL+'|'+CARRYING+r')(?:口径)?\)','',text)
    return BASIS.sub('',text)


def as_note_table(sources,rel,blocks,pos,covers,end,chapter):
    from .direct_note_schedule_rollforward import actual_sources,header_basis_safe
    from .direct_debt_disclosures_source import locator
    table=blocks[pos];rows=table['rows']
    require(len(rows)>=2 and rows[0] and compact(rows[0][0]) in ('项目','类别','融资方式','债务类别','债务类型'))
    require((table.get('entity_section') or {}).get('name') in (None,sources.issuer))
    nearby=[]
    for block in reversed(blocks[:pos]):
        if 'rows' in block:break
        line=compact(block.get('text')).replace(sources.issuer,'发行人')
        if not line:continue
        nearby.append((block['index'],line))
        if DEBT_TITLE.fullmatch(line):break
        require(len(nearby)<=6)
    require(nearby and DEBT_TITLE.fullmatch(nearby[-1][1]))
    title=nearby[-1][1]
    require(scopes(title)=={'consolidated'} or not scopes(title) and chapter and scopes(chapter[1])=={'consolidated'})
    if chapter:require('母公司' not in chapter[1] and '本部' not in chapter[1])
    after=[row for row in attached(blocks,pos,1,sources.issuer) if not FORWARD_TABLE.match(row[1])]
    title_pos=next(j for j in range(pos-1,-1,-1) if blocks[j]['index']==nearby[-1][0])
    lead=attached(blocks,title_pos,-1,sources.issuer)
    first_lead=lead[-1][0] if lead else blocks[title_pos]['index']
    preceding=next((b for b in reversed(blocks[:title_pos]) if b['index']<first_lead
                    and ('rows' in b or compact(b.get('text')))),{})
    if 'rows' in preceding:
        lead=[row for row in lead if not BASIS_NOTE.match(row[1]) or FORWARD_TABLE.match(row[1])]
    context=lead+nearby+after
    table_bases=declared_bases(title)
    for _,line in context:
        if BASIS_NOTE.match(line):
            found=declared_bases(line)
            if found:
                # Only a positive statement governing the table can define the accounting basis.
                require(TABLE_MEASURE.match(line) and
                        not re.search(r'若|假如|是否|待(?:核|确认)|暂未|尚未确认|拟按|并非|不按',line))
                table_bases.update(found)
            elif re.search(r'面值|面额|名义价值|发行规模',line):
                raise AmbiguousNote()
    require(len(table_bases)<=1)
    units={u for _,s in nearby for u in UNIT.findall(s)}
    require(len(units)==1)
    unit=next(iter(units))
    require(safe_context(context,sources.issuer,end,unit))
    declared=[(d,k) for _,s in nearby for d,k,_ in periods(s)]
    require(not declared or set(declared)=={(end,'point')})
    last=len(rows)-1
    require(compact(rows[last][0]) in ('合计','总计') and sum(compact(r[0]) in ('合计','总计') for r in rows)==1)
    two=len(rows)>2 and compact(rows[1][0])=='' and any(
        compact(v) in ('金额','余额','占比','比例') or BASIS.search(compact(v)) for v in rows[1])
    headers=rows[:2] if two else rows[:1]
    require(all(len(r)==len(rows[0]) for r in headers+[rows[last]]))
    require(header_basis_safe(headers,sources.issuer,'consolidated',unit) and
            not any(LIMITED.search(compact(cell)) for row in headers for cell in row))
    qualified={}
    for c in range(1,len(rows[0])):
        text=compact(rows[0][c])
        lower=compact(rows[1][c]) if two else ''
        if two and axis_without_basis(lower) not in ('金额','余额','总额','合计',''):continue
        if two and not lower:continue
        column_bases=table_bases|declared_bases(text)|declared_bases(lower)
        if len(column_bases)>1:continue
        text=axis_without_basis(text)
        days=[(d,k) for d,k,_ in periods(text)]
        if days and days!=[(end,'point')]:continue
        is_day=days and re.fullmatch(r'(?:'+DAY+r'|(?:19|20)\d{2}年末)',text)
        all_debt=text in ALL_AXIS or is_day or column_bases and text in ('','余额','期末')
        key='interest' if all_debt else 'current' if text in DUE_AXIS else None
        if not key:continue
        if 'principal' in column_bases:key+='_principal'
        require(key not in qualified)
        value=amount(rows[last][c]);require(value is not None and value>=0)
        refs={f'{rel}#docx/p/{i}' for i in [*covers,*(i for i,_ in context)]}
        if chapter:refs.add(f'{rel}#docx/p/{chapter[0]}')
        refs.update(locator(rel,table,r,c) for r in range(len(headers)))
        refs.update((locator(rel,table,last,c),locator(rel,table,last,0)))
        require(None not in refs)
        actual_sources(sources,refs,check_paragraphs=True)
        qualified[key]=(value*UNIT_SCALE[unit],refs)
    # A relative maturity column cannot inherit a different period from a
    # competing dated heading without an explicit date on this table.
    if not declared:
        stamps={(d,k) for cell in rows[0][1:] for d,k,_ in periods(cell)}
        require((end,'point') in stamps or '期末余额' in map(compact,rows[0]))
        if stamps and stamps!={(end,'point')}:
            qualified.pop('current',None)
            qualified.pop('current_principal',None)
    return qualified


def record_total(result,axis,value,refs,principal):
    key=axis+'_principal' if principal else axis
    result.setdefault(key,[]).append((value,refs))


def formal_totals(sources,end,result):
    from .direct_income_formulas import book_proof,workbook_rows
    from .direct_note_schedule_rollforward import actual_sources,header_basis_safe
    from openpyxl.utils.cell import coordinate_to_tuple
    from urllib.parse import unquote
    series=getattr(sources,'series',None)
    if not series:return
    for axis,labels in FORMAL_LABELS.items():
        for label in labels:
            for f in series.formal_current(label,'consolidated',end,'point','balance'):
                if '#xlsx/' not in f['source']:continue
                try:
                    evidence=book_proof(sources,f,label,end,'point')
                    path,tail=f['source'].split('#xlsx/');sheet,address=tail.rsplit('/',1)
                    rows=workbook_rows(sources,path,unquote(sheet))[unquote(sheet)]
                    row_num,_=coordinate_to_tuple(address)
                    context=[''.join(compact(cell) for cell in row) for row in rows[max(0,row_num-2):row_num+1]]
                    require(not any(LIMITED.search(line) for line in context))
                    policies=[(i,''.join(compact(cell) for cell in row)) for i,row in enumerate(rows)
                              if any(governs(compact(cell),sources.issuer) for cell in row)]
                    require(safe_context(policies,sources.issuer,end,f['unit']))
                    actual_sources(sources,evidence)
                    value=amount(f['value']);require(value is not None and value>=0)
                except AmbiguousNote:continue
                record_total(result,axis,value*UNIT_SCALE[f['unit']],evidence,'本金' in label)


def published_totals(sources,end):
    """Only accept independently dated, explicitly consolidated current assertions."""
    from .direct_note_schedule_rollforward import actual_sources,header_basis_safe
    result={'interest':[], 'current':[]}
    for rel,blocks in sources.notes:
        covers=cover_refs(blocks,sources.issuer,end)
        if not covers:continue
        chapter=None
        for i,b in enumerate(blocks):
            if 'rows' in b:
                try:table=as_note_table(sources,rel,blocks,i,covers,end,chapter)
                except AmbiguousNote:continue
                for key,reading in table.items():result.setdefault(key,[]).append(reading)
                continue
            s=compact(b.get('text')).replace(sources.issuer,'发行人')
            if NOTE_CHAPTER.match(s):chapter=(b['index'],s)
            m=DISCLOSURE.fullmatch(s)
            if not m or [(d,k) for d,k,_ in periods(m['day'])]!=[(end,'point')]:continue
            if (b.get('entity_section') or {}).get('name') not in (None,sources.issuer):continue
            policies=attached(blocks,i,-1,sources.issuer)+attached(blocks,i,1,sources.issuer)
            if not safe_context(policies,sources.issuer,end):continue
            val=amount(m['amount'])
            if val is None or val<0:continue
            refs={f'{rel}#docx/p/{n}' for n in [*covers,b['index'],*(n for n,_ in policies)]}
            try:actual_sources(sources,refs,check_paragraphs=True)
            except AmbiguousNote:continue
            record_total(result,'current' if m['due'] else 'interest',val*UNIT_SCALE[m['unit']],refs,bool(m['principal']))
    formal_totals(sources,end,result)
    for total_axis,due_axis in (('interest','current'),('interest_principal','current_principal')):
        full=result.get(total_axis,[])
        due=result.get(due_axis,[])
        if full and due and max(v for v,_ in due)>min(v for v,_ in full):
            result[total_axis]=[]
            result[due_axis]=[]
    return result


def qualify(totals,key,published):
    """An observed portfolio sum cannot certify its own perimeter."""
    if key not in totals:return
    v,refs=totals[key]
    principal=published.get(key+'_principal',[])
    readings=published.get(key,[])
    principal_values={n for n,_ in principal}
    if len(principal_values)==1:
        stated=next(iter(principal_values))
        proof=set.union(*(refs for _,refs in principal))
        totals.setdefault('reported_principal',{})[key]=(stated,proof)
    values={value for value,_ in readings}
    if len(values)==1:
        reported=values.pop()
        evidence=set().union(*(s for _,s in readings))
        # A separately stated formal total can exceed the classified contracts.
        # Its surplus has no demonstrated financing class or maturity split.
        formal=any('#xlsx/' in ref for ref in evidence)
        if reported==v or formal and reported>v:
            if reported>v:
                totals.setdefault('known_principal_subtotals',{})[key]=v
            totals[key]=(reported,[*refs,*sorted(evidence)])
            return
    totals.setdefault('unverified_perimeter',set()).add(key)


def describe_residual(builder,context,totals,key,unit,sample,end):
    from .direct_debt_disclosures import _shown
    subtotal=totals.get('known_principal_subtotals',{}).get(key)
    principal=totals.get('reported_principal',{}).get(key)
    if subtotal is None and not principal:return
    full,evidence=totals[key]
    refs=set(evidence)
    anchor=next(((n,s) for n,s in reversed(context) if UNIT.fullmatch(compact(s).rstrip('、%'))),None)
    if not anchor:return
    n,s=anchor
    tenor='一年内到期的' if key=='current' else ''
    text=f'{end}，本表已核实分项{tenor}账面余额合计为{_shown(full if subtotal is None else subtotal,unit,sample)}{unit}。'
    if subtotal is not None:
        text+=(f'正式合并报表列示的{tenor}有息债务总额为{_shown(full,unit,sample)}{unit}，'
               f'差额{_shown(full-subtotal,unit,sample)}{unit}的融资类别待核实。')
    if principal:
        value,proof=principal
        refs.update(proof)
        text+=f'材料另列{tenor}有息债务本金总额为{_shown(value,unit,sample)}{unit}，本金与账面余额口径不同。'
    loc=f'docx/p/{n}'
    reason='reported_debt_exceeds_identified_components' if subtotal is not None else 'reported_principal_and_carrying_amounts'
    builder.add('ready','debt_scope_gap',loc,s,reason,
                refs=sorted({*refs,builder.facts.component_shares.base+'#'+loc}),new=text,op='insert_after',
                extra=dict(disclosed_gap=True,gap_summary=text))


def disclose_table_gap(builder,kind,loc,original,before,refs,reason='issuer_debt_perimeter_unverified'):
    from .direct_debt_disclosures import _emit
    from .direct_note_schedule_rollforward import existing_period_gap
    new=existing_period_gap(original,before)
    _emit(builder,kind,loc,original,new,refs,reason,
          disclosed_gap=True,statement_schedule='有息负债分类')
    if original!=new:
        op=next((x for x in builder.operations if x['location']==loc and x['new']==new),None)
        if op:
            op.update(host_authorized=True,field_binding=dict(kind='historical_gap',old=original,new=new,period=before))
    builder.limits.append(dict(location=loc,reason=reason,evidence=refs))
