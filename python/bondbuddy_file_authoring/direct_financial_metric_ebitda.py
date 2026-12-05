"""Reconcile current EBITDA under the formula printed alongside two dated issuer disclosures."""
from .direct_component_note import AmbiguousNote, cent, cover_refs, reference, relevant_schedules, require
from .direct_income_formulas import book_proof
from .direct_obligations_narrative import numeric
from .direct_source_facts import UNIT, UNIT_SCALE, amount, compact, label_key, periods

EXPRESSION='利润总额+计入财务费用的利息支出+固定资产折旧+无形资产摊销+长期待摊费用摊销'
DEPRECIATION='固定资产折旧、油气资产折耗、生产性生物资产折旧'
OPERATING='经营活动产生的现金流量净额'


def statement_value(sources,key,scope,period,day,refs):
    topic='cashflow' if key==OPERATING else 'income'
    hits=[f for f in sources.series.formal_current(key,scope,period,'flow',topic) if '#xlsx/' in f['source']]
    require(len(hits)==1)
    f=hits[0]
    refs.update(book_proof(sources,f,key,day,'flow',topic=topic))
    return numeric(f)


def schedules(blocks,issuer,topic,day,subheading):
    groups=relevant_schedules(blocks,issuer,topic,'',day,
                              classify=(lambda title:'detail' if title==subheading else None),
                              item_schedule='detail' if subheading is None else None)
    require(len(groups)==1 and len(groups[0]['detail'])==1)
    group=groups[0]
    return group['detail'][0],group['refs']


def note_cells(tables,rel,label,columns,refs,*,current_operands=None):
    hits=[]
    for table,scale,unit_refs in tables:
        rows=table['rows']
        head=[compact(s) for s in rows[0]]
        for r,row in enumerate(rows[1:],1):
            if not row or label_key(row[0])!=label_key(label):
                continue
            indices=[]
            for name in columns:
                require(head.count(name)==1)
                indices.append(head.index(name))
            require(max(indices)<len(row))
            vals=[amount(row[c]) for c in indices]
            require(None not in vals)
            for c in [0,*indices]:
                refs.update([reference(rel,table,0,c,True),reference(rel,table,r,c,True)])
            refs.update(f'{rel}#docx/p/{p}' for p in unit_refs)
            hits.append([v*scale for v in vals])
            if current_operands is not None:
                current_operands[reference(rel,table,r,indices[0],True)]=hits[-1][0]
    require(len(hits)==1)
    return hits[0]


def from_notes(sources,scope,day):
    require(scope=='consolidated')
    primary_refs=set()
    prior=str(int(day[:4])-1)+day[4:]
    controls={key:[statement_value(sources,key,scope,period,day,primary_refs) for period in (day,prior)]
              for key in ('净利润',OPERATING,'财务费用','利息费用')}
    profit=statement_value(sources,'利润总额',scope,day,day,primary_refs)
    candidates=[]
    for rel,blocks in sources.notes:
        cover=cover_refs(blocks,sources.issuer,day)
        if not cover:
            continue
        refs={*primary_refs,*(f'{rel}#docx/p/{p}' for p in cover)}
        notes={}
        for topic,subhead in [('财务费用',None),('现金流量表补充资料','现金流量表补充资料'),('固定资产','固定资产分类列示')]:
            tables,locs=schedules(blocks,sources.issuer,topic,day,subhead)
            notes[topic]=tables
            refs.update(f'{rel}#docx/p/{p}' for p in locs)
        cols=('本期金额','上期金额')
        cash=notes['现金流量表补充资料']
        for key,tables,row in [('净利润',cash,'净利润'),(OPERATING,cash,OPERATING),
                               ('财务费用',notes['财务费用'],'合计'),('利息费用',notes['财务费用'],'利息支出')]:
            observed=note_cells(tables,rel,row,cols,refs)
            require(all(cent(n)==cent(v) for n,v in zip(observed,controls[key])))
        operands={}
        depreciation,amort,deferred=[note_cells(cash,rel,label,cols,refs,current_operands=operands)[0]
                                      for label in (DEPRECIATION,'无形资产摊销','长期待摊费用摊销')]
        opening,added,removed,closing=note_cells(notes['固定资产'],rel,'固定资产折旧合计',
                                                  ('年初余额','本年增加','本年减少','期末余额'),refs)
        require(opening+added-removed==closing and depreciation==added)
        value=profit+controls['利息费用'][0]+depreciation+amort+deferred
        require(len(operands)==3)
        candidates.append((value,refs,operands))
    require(len(candidates)==1)
    return candidates[0]


def supported(sources,scope,day):
    cache=sources.__dict__.setdefault('_metric_ebitda_evidence',{})
    if (scope,day) not in cache:
        try:
            cache[scope,day]=from_notes(sources,scope,day)
        except AmbiguousNote:
            cache[scope,day]=None
    require(cache[scope,day])
    return cache[scope,day]


def period_disclosure(builder,table,sources,day,value,operands,refs):
    from .direct_note_period_limits import caption_anchor, column_definition, independent_source, relevant_rules, source_columns
    fields=source_columns(sources,day)
    unresolved=[]
    for cell,yuan in operands.items():
        field=fields.get(cell)
        if field is None:
            continue
        require(field.unit in UNIT_SCALE and field.value*UNIT_SCALE[field.unit]==yuan)
        refs.update(field.refs)
        if witness:=independent_source(builder.facts,field,day):
            refs.add(witness)
        else:
            unresolved.append(field)
    if not unresolved:
        return None
    anchor,_=caption_anchor(sources,table)
    rules=relevant_rules(builder)
    require(anchor)
    entries='、'.join(f'{f.row}（{f.value:,.2f}{f.unit}，{column_definition(f)}）' for f in unresolved)
    text=(f'本表EBITDA按表列公式暂算为{value:,.2f}元。利润总额及利息费用取自截至{day}的合并利润表。'
          f'附注所列{entries}的期间与目标报告期有差异，截至{day}的EBITDA待核实。')
    return anchor,rules,text


def publish_period_disclosure(builder,sources,day,disclosure,refs):
    from .direct_relationship_disclosures import attached_disclosure
    anchor,rules,text=disclosure
    loc=f'docx/p/{anchor["index"]}'
    siblings=[op['new'] for op in builder.operations if op['location']==loc and op['kind']=='insert_after']
    existing=attached_disclosure(sources,siblings,anchor,text)
    at=existing or anchor
    builder.add('unchanged' if existing else 'ready','referenced_note_conflict',f'docx/p/{at["index"]}',
                at['text'],'ebitda_operand_period',refs=sorted({*refs,sources.para(at['index'])}),rules=rules,
                new=text,op='insert_after',extra=dict(row_label='EBITDA',period=day,disclosed_gap=True,gap_summary=text))


def prior_disclosures(sources,scope,before,unit,old):
    from .direct_financial_ratio_schedules import corroborate_summary, owner, printed_formulas, row_label, schedule_context
    require(unit in UNIT_SCALE and amount(old) is not None)
    found=[]
    for tab in sources.blocks.values():
        if not tab.get('simple'):
            continue
        rows=tab['rows']
        metrics=[r for r,row in enumerate(rows) if row_label(row[0])[0]=='EBITDA']
        if len(metrics)!=1:
            continue
        r=metrics[0]
        heads=[(n,row) for n,row in enumerate(rows[:r]) if row[0] and
               compact(row[0]) in ('主要财务指标','项目','指标') and any(periods(v) for v in row[1:])]
        if not heads:
            continue
        summary=len(heads)>1
        authority=owner(sources,tab,summary)
        if not authority or authority[0]!=scope:
            continue
        h,head=heads[-1]
        cols=[c for c,v in enumerate(head) if len(periods(v))==1 and periods(v)[0][0]==before]
        if len(cols)!=1:
            continue
        c=cols[0]
        refs=set(authority[1])
        units=[(n,u) for n,s in schedule_context(sources,tab) for u in UNIT.findall(s)]
        if len({u for _,u in units})!=1:
            continue
        table_unit=units[0][1]
        basis=row_label(rows[r][0])[1] or table_unit
        require(basis in UNIT_SCALE)
        if summary:
            cross=corroborate_summary(sources,tab,scope,table_unit)
            if not cross:
                continue
            refs.update(cross)
        forms=printed_formulas(sources,tab,{'EBITDA'}).get('EBITDA',[])
        require(len(forms)==1 and forms[0][0]==EXPRESSION)
        prior=amount(rows[r][c])
        require(prior is not None and prior*UNIT_SCALE[basis]==amount(old)*UNIT_SCALE[unit])
        refs.update(f'{sources.base}#docx/p/{n}' for n,_ in units)
        refs.update((sources.cell(tab,r,c),sources.cell(tab,h,c),sources.cell(tab,r,0),forms[0][1]))
        found.append(refs)
    require(len(found)>=2 and all(None not in rs for rs in found))
    return set.union(*found)
