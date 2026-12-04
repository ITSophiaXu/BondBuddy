"""Reconcile prospectus detail schedules through their original and current accounting controls."""
import re
from urllib.parse import unquote

from . import direct_other_receivable_disclosures as other_ar
from . import direct_receivable_concentration as ranked
from . import direct_note_carrying_schedules as carrying
from .direct_asset_note_disclosures import current_balances, opening
from .direct_component_note import AmbiguousNote, EMPTY, cent, cover_refs, reference, relevant_schedules, require
from .direct_component_share import REPORT_WINDOW,SCHEDULE_PREFIX
from .direct_financial_ratio_schedules import LOCAL_DECLARATION, NAMED_SUBJECT, UNRESOLVED_BASIS, schedule_context
from .direct_narrative_series import NON_STATUTORY, OTHER_COMPANY, THIRD_PARTY, agrees
from .direct_obligations_narrative import TARGET, numeric
from .direct_source_facts import DATE, FOREIGN, NOTE_CHAPTER, NOTE_ITEM, UNIT, UNIT_SCALE, amount, compact, periods, scopes

AR='应收账款'
OTHER_AR='其他应收款'
AP='其他应付款'
TOTAL='合计'
ALLOWANCE='坏账准备'
CAPTIONS={AR+'账龄情况':(AR,'aging'),OTHER_AR+'账龄情况':(OTHER_AR,'aging'),
          '按款项性质列示的'+AP+'情况':(AP,'nature'),AP+'情况':(AP,'component'),
          '开发成本构成情况':('存货','projects')}
CLOSE={'期末余额','期末数','期末'}
OPEN={'年初数','年初余额','期初数','期初余额','年初','期初'}
PROJECTED=re.compile(r'预测|预估|备考|模拟|假设|情景测算|预计(?:数|值|数据|报表)|(?:预算|计划)(?:数|值|数据|报表)|forecast|proforma',re.I)
NOTE_POLICY=re.compile(r'^(?:本(?:表|节|章|报告|报表|财务报表|附注)|(?:下|该)表|以下|上述|数据(?:性质|口径)|(?:管理层|财务|采用|按照|按))')


def caption(line,issuer):
    text=compact(line).replace(issuer,'发行人')
    text=re.sub(r'^表\d+(?:[-.－]\d+?)+(?=(?:19|20)\d{2}年)','',text,count=1)
    head=SCHEDULE_PREFIX.sub('',text,count=1)
    head=DATE.sub('',head,count=1)
    head=REPORT_WINDOW.sub('',head,count=1)
    match=re.match(r'(?:发行人|本集团|本公司)(?:的)?(?:合并(?:口径)?)?',head)
    if not match:
        return None
    head=REPORT_WINDOW.sub('',head[match.end():],count=1)
    return CAPTIONS.get(head)


def row_key(label):
    name=other_ar.age_name(label)
    if name in ('坏账准备金额','减:坏账准备','减:损失准备'):
        return ALLOWANCE
    return TOTAL if name in ('合计','总计') else name


def note_groups(sources,topic,day,kind):
    found=[]
    age_rule=other_ar.NOTE_AGE.fullmatch if topic==OTHER_AR else lambda s:ranked.schedule_type(s)=='summary'
    classifier=age_rule if kind=='aging' else lambda s:bool(re.fullmatch('(?:按|按照)款项性质列示(?:的其他应付款)?',s))
    for rel,blocks in sources.notes:
        covers=cover_refs(blocks,sources.issuer,day)
        if not covers:
            continue
        groups=relevant_schedules(blocks,sources.issuer,topic,None,day,item_schedule='detail' if topic!=AR else None,
                                  classify=lambda s:'summary' if classifier(s) else None)
        for g in groups:
            found.append((rel,g,{f'{rel}#docx/p/{p}' for p in [*covers,*g['refs']]}))
    require(len(found)==1)
    return found[0]


def two_period_rows(rel,tables,heads,refs):
    head,scale,rows=ranked.schedule_rows(rel,tables,refs)
    k=ranked.select_column(head,heads.__contains__)
    cols=[ranked.select_column(head,labels.__contains__) for labels in (CLOSE,OPEN)]
    ranked.cite(rel,tables,rows,[k,*cols],refs)
    values={}
    for table,r,row in rows:
        name=row_key(row[k])
        require(name and name not in values)
        pair=[]
        for c in cols:
            value=amount(row[c])
            require(value is not None and value>=0 or compact(row[c]) in EMPTY)
            pair.append(value*scale if value is not None else None)
        values[name]=pair
    require(rows and row_key(rows[-1][2][k])==TOTAL)
    return values


def simple_sum(values):
    require(values.get(TOTAL) and all(v is not None for v in values[TOTAL]))
    for col,printed in enumerate(values[TOTAL]):
        require(sum(p[col] for name,p in values.items() if name!=TOTAL and p[col] is not None)==printed)


def actual_sources(sources,refs):
    """Check basis declarations at the relevant sheet and attachment sections."""
    from .direct_income_formulas import workbook_rows
    sheets={ref.rsplit('/',1)[0] for ref in refs if '#xlsx/' in ref}
    for prefix in sheets:
        rel,encoded=prefix.split('#xlsx/',1)
        sheet=unquote(encoded)
        require(not PROJECTED.search(compact(sheet)))
        for row in workbook_rows(sources,rel,sheet)[sheet]:
            text=''.join(compact(cell) for cell in row)
            require(not PROJECTED.search(text))
            if any(compact(v)=='项目' for v in row):
                break
    for rel,blocks in sources.notes:
        tables={int(ref.split('#docx/t/',1)[1].split('/')[0]) for ref in refs if ref.startswith(rel+'#docx/t/')}
        if not tables:
            continue
        global_policy=chapter_policy=item_policy=False
        chapter=item=False
        for block in blocks:
            if block['index'] in tables:
                require(not (global_policy or chapter_policy or item_policy))
            line=compact(block.get('text',''))
            if NOTE_CHAPTER.match(line):
                chapter,item=True,False
                chapter_policy,item_policy=False,False
            elif NOTE_ITEM.match(line):
                item=True
                item_policy=False
            if PROJECTED.search(line) and (NOTE_POLICY.match(line) or len(line)<35 and not re.search('[。；]',line)):
                if item:
                    item_policy=True
                elif chapter:
                    chapter_policy=True
                else:
                    global_policy=True


def verified_rows(sources,topic,kind,day):
    controls,refs=current_balances(sources,topic,day)
    require(controls[0]!=controls[1])
    rel,g,heading_refs=note_groups(sources,topic,day,kind)
    refs.update(heading_refs)
    if kind=='aging':
        require(len(g['summary'])==1)
        if topic==OTHER_AR:
            require(len(g['detail'])==1 and list(map(cent,other_ar.component_net(rel,g['detail'][0],*controls,refs)))==list(map(cent,controls)))
        ranked.aging(rel,g['summary'][0],*controls,refs)
        values=two_period_rows(rel,g['summary'][0],{'账龄'},refs)
        del values['小计']
    else:
        require(len(g['detail'])==1)
        base=two_period_rows(rel,g['detail'][0],{'项目','类别'},refs)
        require(set(base)<={AP,'应付利息','应付股利',TOTAL} and set(base)>={AP,TOTAL}
                and all(v is not None for v in base[TOTAL]) and list(map(cent,base[TOTAL]))==list(map(cent,controls)))
        simple_sum(base)
        values=base
        if kind=='nature':
            require(len(g['summary'])==1)
            values=two_period_rows(rel,g['summary'][0],{'款项性质','项目','类别'},refs)
            simple_sum(values)
            require(values[TOTAL]==base[AP])
    actual_sources(sources,refs)
    return values,refs


def retain_table(builder,table,title,reason,refs,replace_locations=(),**details):
    """Keep the original table's complete period axis, including its generic provisional edits."""
    prefix=f'docx/t/{table["index"]}/'
    title_loc=f'docx/p/{title}'
    entries=[o for o in builder.obligations if o['location'].startswith(prefix) or o['location']==title_loc]
    changed={op['obligation_id'] for op in builder.operations}
    replace=[o for o in entries if o['location'] in replace_locations or o['id'] in changed or
             o['status']=='review' and not o.get('retain_verified')]
    ids={o['id'] for o in replace}
    builder.obligations[:]=[o for o in builder.obligations if o['id'] not in ids]
    builder.operations[:]=[o for o in builder.operations if o['obligation_id'] not in ids]
    builder.groups[:]=[o for o in builder.groups if o['id'] not in ids]
    builder.limits[:]=[o for o in builder.limits if o.get('obligation_id') not in ids]
    preserved=set()
    for o in replace:
        loc=o['location']
        if loc in preserved or loc in replace_locations:
            continue
        preserved.add(loc)
        builder.add('unchanged','period_header' if loc==title_loc else 'table_cell',loc,o['old'],reason,
                    refs=sorted({*refs,*o.get('evidence',())}),new=o['old'],
                    extra=dict(statement_schedule='原披露保留',disclosed_gap=reason!='note_existing_target_verified'))
    if reason!='note_existing_target_verified':
        builder.limits.append(dict(location=title_loc,reason=reason,evidence=sorted(refs),**details))


def stage(builder,topic,entries,refs):
    """Only take over the same physical cell's explicitly provisional historical value."""
    by_loc={loc:old for _,loc,old,_,_ in entries}
    require(len(by_loc)==len(entries))
    occupied=[x for x in builder.obligations if x['location'] in by_loc]
    require(not any(op['location'] in by_loc for op in builder.operations))
    require(all(x['reason']=='historic_column_preserved' and x['old']==x.get('expected')==by_loc[x['location']]
                and (x.get('retain_verified') or x['status']=='unchanged') for x in occupied))
    replaced={x['id'] for x in occupied}
    builder.obligations[:]=[x for x in builder.obligations if x['id'] not in replaced]
    for kind,loc,old,new,gap in entries:
        details=dict(statement_schedule=topic)
        if gap:
            details['disclosed_gap']=True
        evidence=sorted({*refs,builder.facts.component_shares.base+'#'+loc})
        builder.add('unchanged' if old==new else 'ready',kind,loc,old,'verified_note_schedule_rollforward',
                    refs=evidence,new=new,extra=details)
        if gap:
            builder.operations[-1].update(host_authorized=True,field_binding=dict(kind='historical_gap',
                                           old=old,new=new,period=gap))
            builder.limits.append(dict(location=loc,obligation_id=builder.obligations[-1]['id'],
                                       reason='current_note_member_not_printed',evidence=evidence))


def historical_context(sources,table):
    near=schedule_context(sources,table)
    choices=[(n,title,caption(title,sources.issuer)) for n,title in near if caption(title,sources.issuer)]
    require(len(choices)==1)
    pos,title,(topic,kind)=choices[0]
    owner=table.get('entity_section',{}).get('name')
    require(owner in (None,sources.issuer))
    for n,line in near:
        line=line.replace(sources.issuer,'发行人')
        require(not any(p.search(line) for p in (FOREIGN,NON_STATUTORY,OTHER_COMPANY,THIRD_PARTY,UNRESOLVED_BASIS,PROJECTED)) and
                not any(name not in ('发行人','本集团','本公司') for name in NAMED_SUBJECT.findall(line)))
        require('parent' not in scopes(line) and (n<=pos or LOCAL_DECLARATION.match(line)))
    scopes_proof=sources.scope_refs if '合并' not in title else [sources.para(pos)]
    units=[(n,u) for n,line in near if n>=pos for u in UNIT.findall(line)]
    require(scopes_proof and len(units)==1)
    refs={sources.para(n) for n,_ in near}
    return topic,kind,units[0][1],{*refs,*scopes_proof,TARGET},pos


def project_note(sources,end):
    controls,refs=current_balances(sources,'存货',end)
    require(len(set(map(cent,controls)))==2)
    results=[]
    categories={'存货分类':'summary','开发成本':'detail'}
    for rel,blocks in sources.notes:
        covers=cover_refs(blocks,sources.issuer,end)
        if not covers:
            continue
        for g in relevant_schedules(blocks,sources.issuer,'存货',None,end,classify=categories.get):
            require(len(g['summary'])==len(g['detail'])==1)
            physical={f'{rel}#docx/p/{n}' for n in [*covers,*g['refs']]}
            costs={}
            for b,scale,policy in g['summary'][0]:
                result=carrying.inventory(rel,b,scale,physical)
                require(result)
                role,total,components=result
                require(role not in costs and components.get('开发成本') is not None
                        and cent(total)==cent(controls[0 if role=='closing' else 1]))
                costs[role]=components['开发成本']
                physical.update(f'{rel}#docx/p/{n}' for n in policy)
            require(set(costs)=={'opening','closing'})
            head,scale,rows=ranked.schedule_rows(rel,g['detail'][0],physical)
            budget=ranked.select_column(head,lambda t:bool(re.fullmatch(r'预计投资总额\((?:人民币)?(?:亿元|万元|千元|元)\)',t)))
            budget_scale=UNIT_SCALE[re.search(r'(亿元|万元|千元|元)\)',head[budget])[1]]
            columns=[ranked.select_column(head,labels.__contains__) for labels in ({'项目名称'},CLOSE,OPEN)]
            ranked.cite(rel,g['detail'][0],rows,[*columns,budget],physical)
            name,closing,opening_col=columns
            result={}
            for _,_,row in rows:
                project=compact(row[name])
                fields=[row[i] for i in (budget,closing,opening_col)]
                numbers=[amount(cell) for cell in fields]
                require(all(n is not None and n>=0 or compact(cell) in EMPTY for cell,n in zip(fields,numbers)))
                estimate,now,was=numbers
                key=(project,estimate*budget_scale if estimate is not None else None)
                require(project and key not in result and not re.search('小计|其中',project))
                result[key]=(now*scale if now is not None else None,was*scale if was is not None else None)
            totals=[k for k in result if row_key(k[0])==TOTAL]
            require(len(totals)==1 and row_key(rows[-1][2][name])==TOTAL)
            total_key=totals[0]
            totals=result.pop(total_key)
            require(list(totals)==[costs['closing'],costs['opening']] and total_key[1] is not None and
                    sum(k[1] for k in result if k[1] is not None)==total_key[1])
            require(all(sum(p[i] for p in result.values() if p[i] is not None)==totals[i] for i in (0,1)))
            result[TOTAL,total_key[1]]=totals
            results.append((result,physical))
    require(len(results)==1)
    result,new_refs=results[0]
    actual_sources(sources,refs|new_refs)
    return result,refs|new_refs


def project_table(builder,sources,table,unit,refs,caption_idx):
    from .direct_obligations import relabel, shown
    title=sources.blocks[caption_idx]['text']
    stamp=periods(title)
    require(len(stamp)==1 and stamp[0][1]=='point')
    before=stamp[0][0]
    end=sources.series.pairs.get(('consolidated',before))
    require(end and end!=before)
    rows=table['rows']
    head=rows[0]
    cols=[ranked.select_column(head,labels.__contains__) for labels in ({'项目名称'},{'预计投资总额'},CLOSE,OPEN)]
    name,budget,close,start=cols
    require(len(rows)>=3 and row_key(rows[-1][name])==TOTAL and all(len(r)==len(head) for r in rows))
    extra=set(range(len(head)))-set(cols)
    if extra:
        n=min(extra)
        if not (len(extra)==1 and compact(head[n]) in ('','序号','编号') and
                all(compact(row[n])==str(r) for r,row in enumerate(rows[1:-1],1)) and not compact(rows[-1][n])):
            retain_table(builder,table,caption_idx,'project_period_columns_unverified',refs,
                         unbound_headers=[head[i] for i in sorted(extra)])
            return
    old=sources.principal('存货',before,True)
    require(old)
    historic_refs=sources.historical_statement_refs(old)
    require(historic_refs)
    scale=UNIT_SCALE[unit]
    for c in (budget,close,start):
        amounts=[amount(row[c]) for row in rows[1:]]
        require(all(v is not None and v>=0 or compact(row[c]) in EMPTY for v,row in zip(amounts,rows[1:])) and
                amounts[-1] is not None and ranked.compatible_rounded_sum([v for v in amounts[:-1] if v is not None],amounts[-1]))
    require(0<=amount(rows[-1][close])*scale<=numeric(old))
    values,source_refs=project_note(sources,end)
    refs.update([*historic_refs,*source_refs,*(reference(sources.base,table,0,c,True) for c in cols)])
    entries=[('period_header',f'docx/p/{caption_idx}',title,relabel(title,before,end,'point'),None)]
    seen=set()
    unchecked=[]
    for r,row in enumerate(rows[1:],1):
        estimate=amount(row[budget])
        project=row_key(row[name])
        key=(project,estimate*scale if estimate is not None else None)
        require(key in values and key not in seen)
        seen.add(key)
        current,opening_balance=values[key]
        if opening_balance is not None:
            require(agrees(opening_balance/scale,row[start]))
        elif amount(row[start]) is not None:
            # The prior filing is a valid source for the named beginning balance.
            # Record the unavailable comparison without translating a blank into zero.
            unchecked.append(reference(sources.base,table,r,start).split('#',1)[1])
        refs.update(reference(sources.base,table,r,c) for c in cols)
        loc=reference(sources.base,table,r,close).split('#',1)[1]
        printed=row[close]
        value=(shown(dict(value=current,unit='元'),unit,printed) if current is not None else
               f'本期未核实（原{before}列示{printed if printed else "空白"}）')
        entries.append(('table_cell',loc,printed,value,before if current is None else None))
    require(seen==set(values))
    stage(builder,'开发成本',entries,refs)
    for loc in unchecked:
        builder.limits.append(dict(location=loc,reason='project_opening_not_printed_in_current_note',
                                   old_period=before,period=end,evidence=sorted(refs)))


def bind_one(builder,table,sources):
    from .direct_obligations import relabel, shown
    topic,kind,unit,refs,caption_idx=historical_context(sources,table)
    if kind=='projects':
        return project_table(builder,sources,table,unit,refs,caption_idx)
    rows=table['rows']
    require(len(rows)>=3 and compact(rows[0][0]) in ('账龄','项目','类别') and row_key(rows[-1][0])==TOTAL)
    by_day={}
    for c,text in enumerate(rows[0][1:],1):
        days=periods(text)
        require(len(days)==1 and days[0][1]=='point' and days[0][0] not in by_day)
        by_day[days[0][0]]=c
    changing=[d for d in by_day if sources.series.pairs.get(('consolidated',d)) not in (None,d)]
    require(len(changing)==1)
    before=changing[0]
    end=sources.series.pairs['consolidated',before]
    title=sources.blocks[caption_idx]['text']
    title_dates=[(d,k) for d,k,_ in periods(title)]
    if title_dates and title_dates!=[(before,'point')]:
        retain_table(builder,table,caption_idx,'note_schedule_caption_period_conflict',refs,
                     header_period=before,caption_periods=title_dates)
        return
    if end in by_day:
        col=by_day[end]
        mismatch=[]
        missing=[]
        try:
            values,extra=verified_rows(sources,topic,kind,end)
            refs.update(extra)
            keys=[row_key(row[0]) for row in rows[1:]]
            require(len(set(keys))==len(keys) and set(keys)==set(values))
            for r,key in enumerate(keys,1):
                loc=reference(sources.base,table,r,col)
                refs.add(loc)
                val=values[key][0]
                if val is None or amount(rows[r][col]) is None:
                    missing.append(loc)
                elif not agrees(val/UNIT_SCALE[unit],rows[r][col]):
                    mismatch.append(loc)
        except AmbiguousNote:
            missing=[reference(sources.base,table,r,col) for r in range(1,len(rows))]
        reason=('note_existing_target_conflicts' if mismatch else 'note_existing_target_unverified' if missing else 'note_existing_target_verified')
        flagged=set(mismatch)|set(missing)
        retain_table(builder,table,caption_idx,reason,refs,replace_locations={a.split('#')[1] for a in flagged},
                     period=end,conflicting_cells=mismatch,unverified_cells=missing)
        for r,row in enumerate(rows):
            addr=reference(sources.base,table,r,col,header=(r==0))
            loc=addr.split('#')[1]
            old=row[col]
            gap=addr in flagged
            displayed=f'本期未核实（原{end}列示{old if old else "空白"}）' if gap else old
            builder.add('ready' if gap else 'unchanged','period_header' if r==0 else 'table_cell',loc,old,
                        'existing_note_target_column_check',refs=sorted({*refs,addr}),new=displayed,
                        extra=dict(statement_schedule=topic,period=end,target_check=reason,disclosed_gap=gap))
            if gap:
                builder.operations[-1].update(host_authorized=True,
                    field_binding=dict(kind='historical_gap',old=old,new=displayed,period=end))
        return
    prior=opening(end)
    require(prior in by_day and prior!=before)
    c,prev=by_day[before],by_day[prior]
    old=sources.principal(topic,before,True)
    require(old)
    primary=sources.historical_statement_refs(old)
    require(primary and agrees(numeric(old)/UNIT_SCALE[unit],rows[-1][c]))
    values,note_refs=verified_rows(sources,topic,kind,end)
    labels=[row_key(row[0]) for row in rows[1:]]
    require(len(labels)==len(set(labels)) and set(labels)==set(values))
    date_cell=reference(sources.base,table,0,c)
    refs.update([*note_refs,*primary,date_cell,reference(sources.base,table,0,prev)])
    entries=[('period_header',date_cell.split('#')[1],rows[0][c],relabel(rows[0][c],before,end,'point'),None)]
    if title_dates:
        entries.append(('period_header',f'docx/p/{caption_idx}',title,relabel(title,before,end,'point'),None))
    historical=[]
    for r,key in enumerate(labels,1):
        row=rows[r]
        require(max(c,prev)<len(row))
        old_print=row[c]
        original=amount(old_print)
        require(original is not None and original>=0 or compact(old_print) in EMPTY)
        now,opening_value=values[key]
        require((opening_value is None and compact(row[prev]) in EMPTY)
                or opening_value is not None and agrees(opening_value/UNIT_SCALE[unit],row[prev]))
        refs.update(reference(sources.base,table,r,i) for i in (0,c,prev))
        if original is not None:
            historical.append(-original if kind=='aging' and key==ALLOWANCE else original)
        printed=(shown(dict(value=now,unit='元'),unit,old_print) if now is not None else
                 f'本期未核实（原{before}列示{old_print if old_print else "空白"}）')
        loc=reference(sources.base,table,r,c).split('#',1)[1]
        entries.append(('table_cell',loc,old_print,printed,before if now is None else None))
    require(historical and amount(rows[-1][c]) is not None and ranked.compatible_rounded_sum(historical[:-1],historical[-1]))
    stage(builder,topic,entries,refs)


def bind_tables(builder):
    sources=builder.facts.component_shares
    for table in sources.blocks.values():
        if 'rows' not in table:
            continue
        try:
            bind_one(builder,table,sources)
        except AmbiguousNote:
            continue
