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
          '采用其他组合方法计提坏账准备的其他应收款':(OTHER_AR,'other_combinations'),
          '主要其他应收款前五大客户构成情况':(OTHER_AR,'other_ranked'),
          '其他应收款前五名欠款方情况':(OTHER_AR,'other_ranked'),
          '按款项性质列示的'+AP+'情况':(AP,'nature'),AP+'情况':(AP,'component'),
          '开发成本构成情况':('存货','projects'),'前五名应收账款情况':(AR,'ranked'),
          '在建工程构成情况':('在建工程','construction'),
          '一年内到期的非流动负债构成情况':('一年内到期的非流动负债','liability_detail'),
          '长期应付款情况':('长期应付款','liability_detail'),'长期应付款分类情况':('长期应付款','liability_component'),
          '合同负债明细':('合同负债','caption_balance'),'存续债券情况':('应付债券','outstanding_bonds')}
CLOSE={'期末余额','期末数','期末'}
OPEN={'年初数','年初余额','期初数','期初余额','年初','期初'}
PROJECTED=re.compile(r'预测|预估|备考|模拟|假设|情景测算|预计(?:数|值|数据|报表)|(?:预算|计划)(?:数|值|数据|报表)|forecast|proforma',re.I)
NOTE_POLICY=re.compile(r'^(?:本(?:表|节|章|报告|报表|财务报表|附注)|(?:下|该)表|以下|上述|数据(?:性质|口径)|(?:管理层|财务|采用|按照|按))')
HEADER_MONEY_UNIT=re.compile(r'(亿元|万元|千元|元)(?=$|[)、,%/])')
HEADER_DENOMINATION=re.compile(r'(?:\(|(?:金额单位|单位|币种)[:为])([^():,、;/]+)')
MONEY_WORD=re.compile(r'元|币|圆|镑|郎|铢|卢比|卢布|^[A-Z]{3}$',re.I)
PUBLISHED_GAP=re.compile(r'本期未核实（原\d{4}-\d{2}-\d{2}列示[^（）\r\n]+）')


def header_basis_safe(rows,issuer,scope,unit=None):
    """Validate all levels of the logical header, including the numeric column's own declaration."""
    declared_units=set()
    for row in rows:
        for cell in row:
            text=compact(cell)
            if issuer:
                text=text.replace(issuer,'发行人')
            if (any(p.search(text) for p in (FOREIGN,NON_STATUTORY,OTHER_COMPANY,THIRD_PARTY,UNRESOLVED_BASIS,PROJECTED))
                    or any(name not in ('发行人','本集团','本公司') for name in NAMED_SUBJECT.findall(text))
                    or scopes(text)-{scope}):
                return False
            owner=text.replace('本集团','').replace('本公司','').replace('母公司','')
            if re.search(r'(?:公司|集团|合伙企业)(?:口径|报表|数据|合并|\)|$)',owner):
                return False
            for label in HEADER_DENOMINATION.findall(text):
                if MONEY_WORD.search(label) and not re.fullmatch(r'(?:(?:单位|金额单位)(?:为|:))?(?:人民币)?(?:亿元|万元|千元|元)?|RMB|CNY',label,re.I):
                    return False
            declared_units.update(HEADER_MONEY_UNIT.findall(text))
    return declared_units<={unit} if unit else len(declared_units)<=1


def existing_period_gap(old,end):
    """Retain the first published history and date when a disclosed gap is carried forward."""
    if PUBLISHED_GAP.fullmatch(old):
        return old
    return f'本期未核实（原{end}列示{old if old else "空白"}）'


def schedule_headers(table):
    rows=table['rows']
    first=1
    for row in rows[1:]:
        if compact(row[0]) not in ('','项目','类别','账龄','序号','项目名称'):
            break
        if not any(compact(v) and amount(v) is None for v in row[1:]):
            break
        first+=1
    return rows[:first]


def caption(line,issuer):
    text=compact(line).replace(issuer,'发行人')
    # Word's caption may have only whitespace between "表5-15" and "2025年".
    text=re.sub(r'^表\d+(?:[-.－]\d+?)+(?=(?:19|20)\d{2}年)','',text,count=1)
    head=SCHEDULE_PREFIX.sub('',text,count=1)
    head=DATE.sub('',head,count=1)
    head=REPORT_WINDOW.sub('',head,count=1)
    if CAPTIONS.get(head)==(OTHER_AR,'other_combinations'):
        return CAPTIONS[head]
    match=re.match(r'(?:发行人|本集团|本公司)(?:的)?(?:合并(?:口径)?)?',head)
    if not match:
        # A dated caption can supply the entire period axis. The unqualified issuer
        # is independently checked against the historical statement and its document scope.
        return CAPTIONS.get(head) if head=='合同负债明细' and len(periods(text))==1 else None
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


def two_period_rows(rel,tables,heads,refs,closing_cells=None):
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
        if closing_cells is not None:
            closing_cells[name]=reference(rel,table,r,cols[0])
    require(rows and row_key(rows[-1][2][k])==TOTAL)
    return values


def simple_sum(values):
    require(values.get(TOTAL) and all(v is not None for v in values[TOTAL]))
    for col,printed in enumerate(values[TOTAL]):
        require(sum(p[col] for name,p in values.items() if name!=TOTAL and p[col] is not None)==printed)


def actual_sources(sources,refs,header_reader=None,check_paragraphs=False):
    """Check basis declarations at the relevant sheet and attachment sections."""
    from .direct_income_formulas import workbook_rows
    sheets={ref.rsplit('/',1)[0] for ref in refs if '#xlsx/' in ref}
    for prefix in sheets:
        rel,encoded=prefix.split('#xlsx/',1)
        sheet=unquote(encoded)
        require(not PROJECTED.search(compact(sheet)))
        sheet_units=set()
        for row in workbook_rows(sources,rel,sheet)[sheet]:
            text=''.join(compact(cell) for cell in row)
            require(not PROJECTED.search(text))
            sheet_units.update(UNIT.findall(text))
            if any(compact(v)=='项目' for v in row):
                require(len(sheet_units)<=1 and header_basis_safe([row],sources.issuer,'consolidated',next(iter(sheet_units),None)))
                break
    for rel,blocks in sources.notes:
        tables={int(ref.split('#docx/t/',1)[1].split('/')[0]) for ref in refs if ref.startswith(rel+'#docx/t/')}
        paragraphs={int(ref.rsplit('/',1)[1]) for ref in refs if check_paragraphs and ref.startswith(rel+'#docx/p/')}
        if not tables and not paragraphs:
            continue
        global_policy=chapter_policy=item_policy=False
        chapter=item=False
        for block in blocks:
            if block['index'] in paragraphs:
                require(not (global_policy or chapter_policy or item_policy))
            if block['index'] in tables:
                require(not (global_policy or chapter_policy or item_policy))
                require(header_basis_safe((header_reader or schedule_headers)(block),sources.issuer,'consolidated'))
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
    from .direct_note_table_declarations import attached_note_declarations
    from .direct_note_period_limits import source_columns
    controls,statement_refs=current_balances(sources,topic,day)
    require(controls[0]!=controls[1])
    rel,g,heading_refs=note_groups(sources,topic,day,kind)
    refs=statement_refs | heading_refs
    closing_cells={}
    if kind=='aging':
        require(len(g['summary'])==1)
        if topic==OTHER_AR:
            require(len(g['detail'])==1 and list(map(cent,other_ar.component_net(rel,g['detail'][0],*controls,refs)))==list(map(cent,controls)))
        ranked.aging(rel,g['summary'][0],*controls,refs)
        values=two_period_rows(rel,g['summary'][0],{'账龄'},refs,closing_cells)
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
        from .direct_payable_classification_bridges import resolved
        _,classification_refs=resolved(sources,topic,day)
        refs.update(classification_refs)
    actual_sources(sources,refs)
    blocks=next(blocks for path,blocks in sources.notes if path==rel)
    cited_tables={int(ref.split('#docx/t/')[1].split('/')[0]) for ref in refs if ref.startswith(rel+'#docx/t/')}
    for schedule in [*g['summary'],*g['detail']]:
        for table,scale,_ in schedule:
            if table['index'] not in cited_tables:
                continue
            try:
                positions,_=attached_note_declarations(blocks,[table],sources.issuer,day,'point',scale)
            except AmbiguousNote:
                # The statement establishes the account balance independently of its note.
                # A by-nature schedule has the narrower payable component as its total.
                return ({} if kind=='nature' else {TOTAL:controls}),statement_refs,set()
            refs.update(f'{rel}#docx/p/{i}' for i in positions)
    limited=set()
    if kind=='aging':
        fields=source_columns(sources,day)
        # The dated statement controls the net account. Each age band and its allowance
        # still depend on the date of their own physical closing cell, including on continuations.
        values[TOTAL]=controls
        for key in values.keys()-{TOTAL}:
            field=fields.get(closing_cells[key])
            if field:
                limited.add(field)
                values[key][0]=None
                refs.update(field.refs)
    return values,refs,limited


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


def stage(builder,topic,entries,refs,gap_reason='current_note_member_not_printed'):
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
            if old!=new:
                builder.operations[-1].update(host_authorized=True,field_binding=dict(kind='historical_gap',
                                               old=old,new=new,period=gap))
            builder.limits.append(dict(location=loc,obligation_id=builder.obligations[-1]['id'],
                                       reason=gap_reason,evidence=evidence))


def historical_context(sources,table,check_columns=True):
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
    if check_columns:
        require(header_basis_safe(schedule_headers(table),sources.issuer,'consolidated',units[0][1]))
    refs={sources.para(n) for n,_ in near}
    return topic,kind,units[0][1],{*refs,*scopes_proof,TARGET},pos


def historical_receivable_balances(sources,before,refs,topic=AR):
    results=[]
    statement=sources.principal(topic,before,True)
    require(statement)
    primary=sources.historical_statement_refs(statement)
    require(primary)
    refs.update(primary)
    for table in sources.blocks.values():
        if not table.get('rows') or not table['rows'][0] or compact(table['rows'][0][0])!='账龄':
            continue
        try:
            table_topic,kind,unit,local,_=historical_context(sources,table)
        except AmbiguousNote:
            continue
        if (table_topic,kind)!=(topic,'aging'):
            continue
        rows=table['rows']
        choices=[i for i,v in enumerate(rows[0]) if [(d,k) for d,k,_ in periods(v)]==[(before,'point')]]
        if not choices:
            continue
        require(len(choices)==1 and len(rows)>=4)
        col=choices[0]
        labels=[row_key(row[0]) for row in rows[1:]]
        require(len(set(labels))==len(labels) and labels[-2:]==[ALLOWANCE,TOTAL])
        values=[amount(row[col]) for row in rows[1:]]
        require(all(v is not None and v>=0 for v in values))
        require(ranked.compatible_rounded_sum([*values[:-2],-values[-2]],values[-1])
                and agrees(numeric(statement)/UNIT_SCALE[unit],rows[-1][col]))
        local.add(reference(sources.base,table,0,col,True))
        local.update(reference(sources.base,table,r,c) for r in range(1,len(rows)) for c in (0,col))
        results.append((sum(values[:-2])*UNIT_SCALE[unit],values[-2]*UNIT_SCALE[unit],local))
    require(len(results)==1)
    gross,allowance,local=results[0]
    refs.update(local)
    return gross,allowance


def rank_records(rel,tables,refs,gross,allowance_limit,historical):
    head,scale,rows=ranked.schedule_rows(rel,tables,refs)
    cols=[ranked.select_column(head,p) for p in ({'单位名称','欠款单位','客户名称','欠款方名称'}.__contains__,
          {'期末余额','期末账面余额','账面余额'}.__contains__,ranked.RATE_COLUMN.fullmatch,
          {'坏账准备','坏账准备期末余额','期末坏账准备'}.__contains__)]
    require(len(head)==len(cols))
    ranked.top_five(rel,tables,refs,None if historical else gross)
    ranked.cite(rel,tables,rows,cols,refs)
    records={}
    keys=[]
    allowance_ok=True
    for tab,r,row in rows:
        name=row_key(row[cols[0]])
        v,p,a=[amount(compact(row[c]).rstrip('%')) for c in cols[1:]]
        require(agrees(v*scale*100/gross,compact(row[cols[2]]).rstrip('%')))
        allowance_ok=allowance_ok and a is not None and 0<=a<=v
        records[name]=(v*scale,p,a*scale if a is not None else None)
        keys.append(name)
    if allowance_ok:
        allowances=[values[2]/scale for values in records.values()]
        allowance_ok=(allowances[-1]*scale<=allowance_limit and
                      (ranked.compatible_rounded_sum(allowances[:-1],allowances[-1]) if historical else
                       sum(allowances[:-1])==allowances[-1]))
    return cols,keys,records,allowance_ok


def ranked_table(builder,sources,table,unit,refs,idx):
    from .direct_obligations import relabel, shown
    title=sources.blocks[idx]['text']
    stamp=periods(title)
    require(len(stamp)==1 and stamp[0][1]=='point')
    before=stamp[0][0]
    end=sources.series.pairs.get(('consolidated',before))
    require(end and end!=before)
    old_gross,old_limit=historical_receivable_balances(sources,before,refs)
    cols,keys,_,old_ok=rank_records(sources.base,[(table,UNIT_SCALE[unit],[])],refs,old_gross,old_limit,True)
    amounts,book_refs=current_balances(sources,AR,end)
    require(len(set(map(cent,amounts)))==2)
    refs.update(book_refs)
    hits=[]
    for rel,blocks in sources.notes:
        cover=cover_refs(blocks,sources.issuer,end)
        if not cover:
            continue
        for g in relevant_schedules(blocks,sources.issuer,AR,None,end,classify=ranked.schedule_type):
            require(len(g['summary'])==len(g['detail'])==1)
            local={f'{rel}#docx/p/{p}' for p in [*cover,*g['refs']]}
            gross,limit=ranked.aging_balances(rel,g['summary'][0],*amounts,local)
            _,new_keys,values,valid=rank_records(rel,g['detail'][0],local,gross,limit,False)
            require(keys==new_keys)
            hits.append((values,valid,local))
    require(len(hits)==1)
    values,new_ok,local=hits[0]
    refs.update(local)
    actual_sources(sources,refs)
    entries=[('period_header',f'docx/p/{idx}',title,relabel(title,before,end,'point'),None)]
    for r,key in enumerate(keys,1):
        for i,col in enumerate(cols[1:]):
            old=table['rows'][r][col]
            gap=None
            if i==1:
                # The note rate is already in percentage points.
                new=shown(dict(value=values[key][i],unit='元'),'元',compact(old).rstrip('%'))
                new+=old.rstrip()[-1] if old.rstrip().endswith(('%','％')) else ''
            elif i==2 and not (old_ok and new_ok):
                new=existing_period_gap(old,before)
                gap=before
            else:
                new=shown(dict(value=values[key][i],unit='元'),unit,old)
            loc=reference(sources.base,table,r,col).split('#',1)[1]
            entries.append(('table_cell',loc,old,new,gap))
    stage(builder,'应收账款前五名',entries,refs,gap_reason='ranked_allowance_not_reconciled')
    if not (old_ok and new_ok):
        builder.limits.append(dict(location=f'docx/p/{idx}',reason='ranked_allowance_control_disagreement',
                                   periods=[day for day,ok in ((before,old_ok),(end,new_ok)) if not ok],evidence=sorted(refs)))


def project_note(sources,end,closing_cells=None,derived_cells=None):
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
            positions={}
            for table,ri,row in rows:
                project=compact(row[name])
                fields=[row[i] for i in (budget,closing,opening_col)]
                numbers=[amount(cell) for cell in fields]
                require(all(n is not None and n>=0 or compact(cell) in EMPTY for cell,n in zip(fields,numbers)))
                estimate,now,was=numbers
                key=(project,estimate*budget_scale if estimate is not None else None)
                require(project and key not in result and not re.search('小计|其中',project))
                result[key]=(now*scale if now is not None else None,was*scale if was is not None else None)
                positions[key]=reference(rel,table,ri,closing)
            totals=[k for k in result if row_key(k[0])==TOTAL]
            require(len(totals)==1 and row_key(rows[-1][2][name])==TOTAL)
            total_key=totals[0]
            totals=result.pop(total_key)
            require(list(totals)==[costs['closing'],costs['opening']] and total_key[1] is not None and
                    sum(k[1] for k in result if k[1] is not None)==total_key[1])
            require(all(sum(p[i] for p in result.values() if p[i] is not None)==totals[i] for i in (0,1)))
            from .direct_closed_statement_details import exact_money
            missing=[key for key,v in result.items() if v[0] is None]
            derived=set()
            if (len(missing)==1 and result[missing[0]][1] is not None and
                    all(value is None or exact_money(value,scale) for _,_,row in rows for value in [amount(row[closing])])):
                result[missing[0]]=(0,result[missing[0]][1])
                derived.add(missing[0])
            result[TOTAL,total_key[1]]=totals
            positions[TOTAL,total_key[1]]=positions.pop(total_key)
            results.append((result,physical,positions,derived))
    require(len(results)==1)
    result,new_refs,positions,derived=results[0]
    actual_sources(sources,refs|new_refs)
    if closing_cells is not None:
        closing_cells.update(positions)
    if derived_cells is not None:
        derived_cells.update(derived)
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
    from .direct_schedule_period_evidence import SchedulePeriod
    closing_cells={};derived=set()
    values,source_refs=project_note(sources,end,closing_cells,derived)
    period=SchedulePeriod(sources,end)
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
        label='开发成本项目合计' if project==TOTAL else project
        if project!=TOTAL and sum(k[0]==project for k in values)>1 and estimate is not None:
            label+=f'（预计投资总额{estimate:,.2f}{unit}）'
        if key in derived:
            if period.derived(closing_cells.values(),label+'期末余额为空白，按其他项目与项目合计的差额推得0.00元'):
                current=None
        elif period.printed(closing_cells[key],label):
            current=None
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
               existing_period_gap(printed,before))
        entries.append(('table_cell',loc,printed,value,before if current is None else None))
    require(seen==set(values))
    stage(builder,'开发成本',entries,refs)
    period.disclose(builder,caption_idx,'开发成本项目','存货',refs)
    for loc in unchecked:
        builder.limits.append(dict(location=loc,reason='project_opening_not_printed_in_current_note',
                                   old_period=before,period=end,evidence=sorted(refs)))


def construction_note(sources,end):
    controls,refs=current_balances(sources,'在建工程',end)
    require(len(set(map(cent,controls)))==2)
    found=[]
    for rel,blocks in sources.notes:
        covers=cover_refs(blocks,sources.issuer,end)
        if not covers:
            continue
        groups=relevant_schedules(blocks,sources.issuer,'在建工程',None,end,
                classify=lambda s:'summary' if s in ('在建工程明细','在建工程情况','在建工程分类') else None)
        for g in groups:
            require(len(g['summary'])==1)
            source_refs={f'{rel}#docx/p/{p}' for p in [*covers,*g['refs']]}
            dates={}
            for b,scale,auth in g['summary'][0]:
                rows=b['rows']
                require(len(rows)>=4 and rows[0] and compact(rows[0][0]) in ('项目','项目名称'))
                labels={compact(v) for v in rows[0][1:] if compact(v)}
                require(len(labels)==1 and (labels<=OPEN or labels<=CLOSE))
                role=0 if labels<=CLOSE else 1
                cols=[ranked.select_column(rows[1],{key}.__contains__) for key in ('账面余额','减值准备','账面价值')]
                require(role not in dates and len(rows[0])==len(rows[1])==4)
                source_refs.update(f'{rel}#docx/p/{p}' for p in auth)
                source_refs.update(reference(rel,b,1,c,True) for c in cols)
                source_refs.update(reference(rel,b,0,c,True) for c in range(1,len(rows[0])) if compact(rows[0][c]))
                members={}
                for r,row in enumerate(rows[2:],2):
                    require(len(row)==4)
                    key=row_key(row[0])
                    gross,loss,net=[amount(row[c]) for c in cols]
                    require(key and key not in members and (key==TOTAL or not re.search('小计|其中|合计',key)))
                    require(gross is not None and net is not None and 0<=net<=gross and
                            (loss is not None and loss>=0 or compact(row[cols[1]]) in EMPTY) and gross-(loss or 0)==net)
                    members[key]=net*scale
                    source_refs.update(reference(rel,b,r,c) for c in (0,*cols))
                require(row_key(rows[-1][0])==TOTAL and cent(members[TOTAL])==cent(controls[role]) and
                        sum(v for key,v in members.items() if key!=TOTAL)==members[TOTAL])
                dates[role]=members
            require(set(dates)=={0,1})
            found.append((dates,source_refs))
    require(len(found)==1)
    data,note_refs=found[0]
    actual_sources(sources,refs|note_refs)
    return data[0],data[1],refs|note_refs


def construction_values(sources,table,unit,refs,before,end,dates):
    rows=table['rows']
    require(opening(end) in dates)
    c,prev=dates[before],dates[opening(end)]
    names=[row_key(row[1]) for row in rows[1:]]
    require(len(names)==len(set(names)) and all(key and not re.search('其中|小计',key) for key in names))
    for r,row in enumerate(rows[1:-1],1):
        require(compact(row[0])==str(r))
    for day,col in dates.items():
        if day==end:
            continue
        values=[amount(row[col]) for row in rows[1:]]
        require(all(v is not None and v>=0 or compact(row[col]) in EMPTY or row[col]=='原表未单列' for row,v in zip(rows[1:],values)) and
                values[-1] is not None and ranked.compatible_rounded_sum([v for v in values[:-1] if v is not None],values[-1]))
        refs.add(reference(sources.base,table,0,col,True))
        refs.update(reference(sources.base,table,r,col) for r in range(1,len(rows)))
    old=sources.principal('在建工程',before,True)
    require(old)
    old_refs=sources.historical_statement_refs(old)
    require(old_refs and agrees(numeric(old)/UNIT_SCALE[unit],rows[-1][c]))
    current,year_open,new_refs=construction_note(sources,end)
    require(agrees(year_open[TOTAL]/UNIT_SCALE[unit],rows[-1][prev]))
    overlap=(set(names)&set(current))-{TOTAL}
    require(len(overlap)>=2 and bool(overlap&set(year_open)))
    for r,key in enumerate(names,1):
        if key in year_open:
            require(agrees(year_open[key]/UNIT_SCALE[unit],rows[r][prev]))
        refs.update(reference(sources.base,table,r,i) for i in (0,1))
    refs.update([*old_refs,*new_refs])
    return names,current


def verify_existing_column(builder,sources,table,idx,topic,refs,end,col,mismatch,missing):
    reason=('note_existing_target_conflicts' if mismatch else 'note_existing_target_unverified' if missing else 'note_existing_target_verified')
    flagged=set(mismatch)|set(missing)
    retain_table(builder,table,idx,reason,refs,replace_locations={a.split('#')[1] for a in flagged},
                 period=end,conflicting_cells=mismatch,unverified_cells=missing)
    for r,row in enumerate(table['rows']):
        addr=reference(sources.base,table,r,col,header=(r==0))
        loc=addr.split('#')[1]
        old=row[col]
        gap=addr in flagged
        displayed=existing_period_gap(old,end) if gap else old
        builder.add('ready' if displayed!=old else 'unchanged','period_header' if r==0 else 'table_cell',loc,old,
                    'existing_note_target_column_check',refs=sorted({*refs,addr}),new=displayed,
                    extra=dict(statement_schedule=topic,period=end,target_check=reason,disclosed_gap=gap))
        if gap and displayed!=old:
            builder.operations[-1].update(host_authorized=True,
                field_binding=dict(kind='historical_gap',old=old,new=displayed,period=end))


def construction_table(builder,sources,table,unit,refs,idx):
    from .direct_obligations import shown
    rows=table['rows']
    head=rows[0]
    require(table['simple'] and len(rows)>=4 and list(map(compact,head[:2])) in (['序号','项目'],['序号','项目名称'])
            and all(len(row)==len(head) for row in rows) and row_key(rows[-1][1])==TOTAL)
    dates={}
    for c,cell in enumerate(head[2:],2):
        days=periods(cell)
        require(len(days)==1 and days[0][1]=='point' and days[0][0] not in dates)
        dates[days[0][0]]=c
    moving=[d for d in dates if sources.series.pairs.get(('consolidated',d)) not in (None,d)]
    require(len(moving)==1)
    before=moving[0];end=sources.series.pairs['consolidated',before]
    title=sources.blocks[idx]['text']
    title_dates=[(day,k) for day,k,_ in periods(title)]
    allowed_titles=[[(before,'point')],[(end,'point')]] if end in dates else [[(before,'point')]]
    caption_conflict=bool(title_dates and title_dates not in allowed_titles)
    require(not any(o['kind']=='insert_row' and o['location'].startswith(f'docx/t/{table["index"]}/') for o in builder.operations))
    if end in dates:
        c=dates[end]
        mismatch=[];missing=[]
        try:
            require(not caption_conflict)
            names,current=construction_values(sources,table,unit,refs,before,end,dates)
            for r,key in enumerate(names,1):
                addr=reference(sources.base,table,r,c)
                refs.add(addr)
                if key not in current or amount(rows[r][c]) is None:
                    missing.append(addr)
                elif not agrees(current[key]/UNIT_SCALE[unit],rows[r][c]):
                    mismatch.append(addr)
        except AmbiguousNote:
            missing=[reference(sources.base,table,r,c) for r in range(1,len(rows))]
            verify_existing_column(builder,sources,table,idx,'在建工程',refs,end,c,[],missing)
            return
        verify_existing_column(builder,sources,table,idx,'在建工程',refs,end,c,mismatch,missing)
    else:
        if caption_conflict:
            retain_table(builder,table,idx,'note_schedule_caption_period_conflict',refs,header_period=before,caption_periods=title_dates)
            return
        c=dates[before]
        names,current=construction_values(sources,table,unit,refs,before,end,dates)
        roll_construction_column(builder,sources,table,unit,refs,idx,title_dates,names,current,c,before,end)
    loc=lambda r,col:reference(sources.base,table,r,col).split('#',1)[1]
    # A newly disclosed project cannot be allocated across the locked older periods.
    anchor=len(rows)-2
    serial=anchor
    for key,value in current.items():
        if key in names:
            continue
        serial+=1
        cells=[str(serial),key,*['原表未单列' for _ in head[2:]]]
        cells[c]=shown(dict(value=value,unit='元'),unit,rows[-1][c])
        builder.add('ready','missing_row',loc(anchor,0),rows[anchor][0],'verified_current_construction_project_missing',
                    refs=sorted(refs),new=cells[0],op='insert_row',extra=dict(row_label=cells[1],cells=cells,
                        verified_note_added_row=True,period=end,old_period=before))


def roll_construction_column(builder,sources,table,unit,refs,idx,title_dates,names,current,c,before,end):
    from .direct_obligations import relabel, shown
    rows=table['rows'];head=rows[0]
    loc=lambda r,col:reference(sources.base,table,r,col).split('#',1)[1]
    entries=[('period_header',loc(0,c),head[c],relabel(head[c],before,end,'point'),None)]
    if title_dates:
        title=sources.blocks[idx]['text']
        entries.append(('period_header',f'docx/p/{idx}',title,relabel(title,before,end,'point'),None))
    for r,key in enumerate(names,1):
        old_print=rows[r][c]
        if key in current:
            value=shown(dict(value=current[key],unit='元'),unit,old_print)
            gap=None
        else:
            value=existing_period_gap(old_print,before)
            gap=before
        entries.append(('table_cell',loc(r,c),old_print,value,gap))
    stage(builder,'在建工程',entries,refs)


def verify_added_row(physical,item,op,actual):
    return bool(physical and item and op and physical.get('verified_note_added_row') is True
                and item.get('verified_note_added_row') is True and op.get('kind')=='insert_row' and op.get('host_authorized') is True
                and physical.get('reason')==item.get('reason') and physical['reason'] in ('verified_current_construction_project_missing','verified_current_lease_disclosure_missing','verified_current_investment_income_member_missing','verified_tax_composite')
                and physical['row_label']==item.get('row_label') and physical['period']==item.get('period')
                and physical['old_period']==item.get('old_period') and physical['location']==item.get('location')==op.get('location')
                and physical['old']==item.get('old')==op.get('old') and physical['cells']==item.get('cells')==op.get('cells')==actual
                and physical['expected']==item.get('expected')==op.get('new')==actual[0]
                and set(physical['evidence'])==set(item.get('evidence',()))==set(op.get('evidence',())))


def bind_one(builder,table,sources):
    from .direct_obligations import relabel, shown
    topic,kind,unit,refs,caption_idx=historical_context(sources,table,check_columns=False)
    if not header_basis_safe(schedule_headers(table),sources.issuer,'consolidated',unit):
        return retain_table(builder,table,caption_idx,'note_schedule_column_basis_unverified',refs)
    if kind=='caption_balance':
        return captioned_balance(builder,sources,table,unit,refs,caption_idx,topic)
    if kind=='outstanding_bonds':
        from .direct_bond_carrying_values import bind
        return bind(builder,sources,table,unit,refs,caption_idx)
    if kind=='projects':
        return project_table(builder,sources,table,unit,refs,caption_idx)
    if kind=='ranked':
        return ranked_table(builder,sources,table,unit,refs,caption_idx)
    if kind in ('other_combinations','other_ranked'):
        from .direct_other_receivable_schedules import bind
        try:
            return bind(builder,sources,table,unit,refs,caption_idx,kind)
        except AmbiguousNote:
            return retain_table(builder,table,caption_idx,'other_receivable_schedule_not_reconciled',refs)
    if kind=='liability_component':
        return
    if kind=='liability_detail':
        from .direct_liability_notes import bind
        return bind(builder,sources,table,unit,refs,caption_idx,topic)
    if kind=='construction':
        return construction_table(builder,sources,table,unit,refs,caption_idx)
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
        limited=set()
        try:
            values,extra,limited=verified_rows(sources,topic,kind,end)
            refs.update(extra)
            keys=[row_key(row[0]) for row in rows[1:]]
            require(len(set(keys))==len(keys) and (set(values)=={TOTAL} or set(keys)==set(values)))
            for r,key in enumerate(keys,1):
                loc=reference(sources.base,table,r,col)
                refs.add(loc)
                val=values.get(key,(None,None))[0]
                if val is None or amount(rows[r][col]) is None:
                    missing.append(loc)
                elif not agrees(val/UNIT_SCALE[unit],rows[r][col]):
                    mismatch.append(loc)
        except AmbiguousNote:
            limited=set()
            missing=[reference(sources.base,table,r,col) for r in range(1,len(rows))]
        verify_existing_column(builder,sources,table,caption_idx,topic,refs,end,col,mismatch,missing)
        if limited:
            sources.__dict__.setdefault('withheld_table_periods',{}).setdefault(caption_idx,set()).update(limited)
        return
    prior=opening(end)
    require(prior in by_day and prior!=before)
    c,prev=by_day[before],by_day[prior]
    old=sources.principal(topic,before,True)
    require(old)
    primary=sources.historical_statement_refs(old)
    require(primary and agrees(numeric(old)/UNIT_SCALE[unit],rows[-1][c]))
    values,note_refs,limited=verified_rows(sources,topic,kind,end)
    if not values:
        return retain_table(builder,table,caption_idx,'current_note_table_basis_unverified',refs|note_refs)
    labels=[row_key(row[0]) for row in rows[1:]]
    statement_only=set(values)=={TOTAL}
    require(len(labels)==len(set(labels)) and (statement_only or set(labels)==set(values)))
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
        now,opening_value=values.get(key,(None,None))
        require(key not in values or (opening_value is None and compact(row[prev]) in EMPTY)
                or opening_value is not None and agrees(opening_value/UNIT_SCALE[unit],row[prev]))
        refs.update(reference(sources.base,table,r,i) for i in (0,c,prev))
        if original is not None:
            historical.append(-original if kind=='aging' and key==ALLOWANCE else original)
        printed=(shown(dict(value=now,unit='元'),unit,old_print) if now is not None else
                 existing_period_gap(old_print,before))
        loc=reference(sources.base,table,r,c).split('#',1)[1]
        entries.append(('table_cell',loc,old_print,printed,before if now is None else None))
    require(historical and amount(rows[-1][c]) is not None and ranked.compatible_rounded_sum(historical[:-1],historical[-1]))
    gap_reason=('current_note_member_period_unverified' if limited else
                'current_note_table_basis_unverified' if statement_only else 'current_note_member_not_printed')
    stage(builder,topic,entries,refs,gap_reason)
    if limited:
        sources.__dict__.setdefault('withheld_table_periods',{}).setdefault(caption_idx,set()).update(limited)


def balance_display(sources,table,row,column,value,unit,refs):
    from .direct_amount_display import original_grouping
    from .direct_obligations import shown
    old=table['rows'][row][column]
    new=shown(dict(value=value,unit='元'),unit,old)
    if amount(old)==amount(new):
        return old
    new,style=original_grouping(table,row,column,1,{column},new,sources.base)
    refs.update(style)
    return re.match(r'^\s*',old)[0]+new+re.search(r'\s*$',old)[0] if old.strip() else new


def captioned_balance(builder,sources,table,unit,refs,caption_idx,topic):
    """Reconcile a two-column detail table whose date appears only in the caption."""
    from .direct_liability_notes import note_groups, printed_rows, principal_history
    from .direct_obligations import relabel

    title=sources.blocks[caption_idx]['text']
    stamp=periods(title)
    require(len(stamp)==1 and stamp[0][1]=='point')
    day=stamp[0][0]
    changes=[(before,end) for (scope,before),end in sources.series.pairs.items()
             if scope=='consolidated' and before!=end and day in (before,end)]
    require(len(changes)==1)
    before,end=changes[0]
    rows=table['rows']
    require(table['simple'] and len(rows)>=3 and [compact(x) for x in rows[0]]==['项目','账面余额']
            and all(len(r)==2 for r in rows) and row_key(rows[-1][0])==TOTAL)
    keys=[row_key(row[0]) for row in rows[1:]]
    require(len(set(keys))==len(keys))
    refs.update(reference(sources.base,table,r,c) for r in range(len(rows)) for c in (0,1))
    missing=[reference(sources.base,table,r,1) for r in range(1,len(rows))]
    try:
        rel,group,note_refs=note_groups(sources,topic,end)
        refs.update(note_refs)
        values=printed_rows(rel,group['summary'][0],refs)
        require(set(keys)==set(values))
        simple_sum(values)
        balances,book=current_balances(sources,topic,end)
        refs.update(book)
        require(values[TOTAL]==balances)
        principal_history(sources,topic,opening(end),refs,current_control=balances[1])
        actual_sources(sources,refs)
    except AmbiguousNote:
        if day==end:
            verify_existing_column(builder,sources,table,caption_idx,topic,refs,end,1,[],missing)
        else:
            retain_table(builder,table,caption_idx,'captioned_note_detail_unverified',refs)
        return
    if day==end:
        absent=[]; mismatch=[]
        for r,key in enumerate(keys,1):
            value=values[key][0]
            where=reference(sources.base,table,r,1)
            if value is None or amount(rows[r][1]) is None:
                absent.append(where)
            elif not agrees(value/UNIT_SCALE[unit],rows[r][1]):
                mismatch.append(where)
        verify_existing_column(builder,sources,table,caption_idx,topic,refs,end,1,mismatch,absent)
        return
    prior=principal_history(sources,topic,before,refs)
    historical=[amount(row[1]) for row in rows[1:]]
    require(all(v is not None and v>=0 for v in historical) and
            ranked.compatible_rounded_sum(historical[:-1],historical[-1]) and agrees(prior/UNIT_SCALE[unit],rows[-1][1]))
    entries=[('period_header',f'docx/p/{caption_idx}',title,relabel(title,before,end,'point'),None)]
    for r,key in enumerate(keys,1):
        old=rows[r][1]
        value=values[key][0]
        display=existing_period_gap(old,before) if value is None else balance_display(sources,table,r,1,value,unit,refs)
        entries.append(('table_cell',reference(sources.base,table,r,1).split('#',1)[1],old,display,before if value is None else None))
    stage(builder,topic,entries,refs)


def bind_tables(builder):
    sources=builder.facts.component_shares
    for table in sources.blocks.values():
        if not table.get('rows') or not table['rows'][0]:
            continue
        try:
            bind_one(builder,table,sources)
        except AmbiguousNote:
            continue
