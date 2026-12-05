"""Reconcile current EBITDA under the formula printed alongside two dated issuer disclosures."""
import re
from .direct_component_note import AmbiguousNote, cent, cover_refs, reference, relevant_schedules, require
from .direct_income_formulas import book_proof
from .direct_obligations_narrative import numeric
from .direct_source_facts import UNIT, UNIT_SCALE, amount, compact, label_key, periods

EXPRESSION='利润总额+计入财务费用的利息支出+固定资产折旧+无形资产摊销+长期待摊费用摊销'
DEPRECIATION='固定资产折旧、油气资产折耗、生产性生物资产折旧'
OPERATING='经营活动产生的现金流量净额'
COVERAGE_NAMES={'EBITDA利息倍数','EBITDA利息保障倍数'}
COVERAGE_FORMULA='息税折旧摊销前利润/(资本化利息+计入财务费用的利息支出)'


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


def remember_coverage_gap(sources,table,head,row,before,day,scope):
    from .direct_financial_ratio_schedules import printed_formulas
    definitions=printed_formulas(sources,table,COVERAGE_NAMES)
    formulas=[(expr,ref) for values in definitions.values() for expr,ref in values]
    if scope!='consolidated' or len(formulas)!=1 or formulas[0][0]!=COVERAGE_FORMULA:
        return
    annual=[]
    refs=set(row['refs'])|{formulas[0][1]}
    for column,(period,value) in enumerate(row['history'],1):
        if period.endswith('-12-31') and period!=before and value is not None:
            annual.append(value)
            refs.update((sources.cell(table,head,column),sources.cell(table,row['row'],column)))
    if annual and None not in refs:
        sources.__dict__.setdefault('_interest_coverage_gaps',{})[table['index']]=(
            before,day,annual,refs)


def qualify_coverage(builder,block):
    from .direct_narrative_series import NON_STATUTORY, OTHER_COMPANY
    from .direct_obligations_narrative import CONDITIONAL, THIRD_PARTY
    from .direct_protection_plan import LEGAL_CLAUSE
    sources=builder.facts.component_shares
    text=block['text']
    raw=compact(text).replace(sources.issuer,'发行人')
    if (block.get('toc_entry') or block.get('entity_section',{}).get('name',sources.issuer)!=sources.issuer
            or any(p.search(raw) for p in (CONDITIONAL,THIRD_PARTY,NON_STATUTORY,OTHER_COMPANY,LEGAL_CLAUSE))
            or '原稿' in raw):
        return False
    clauses=re.split(r'[。；;！？]',raw)
    series=re.compile(r'(?:上年|最近[一二两三四五六七八九十\d]+年),?发行人EBITDA利息(?:保障)?倍数(?:分别)?为'
                      r'(\d+(?:\.\d+)?(?:[、,和及]\d+(?:\.\d+)?)*)(?:倍)?$')
    claims=[series.fullmatch(c) for c in clauses]
    figures=[amount(s) for m in claims if m for s in re.split(r'[、,和及]',m[1])]
    if not figures or not any(re.match(r'(?:报告期内|本报告期内|本期),?发行人.{0,12}利息保障倍数',c)
                             and re.search(r'覆盖.{0,8}利息|偿债能力|维持|保持',c) for c in clauses):
        return False
    headings=set()
    for pos in range(block['index']-1,-1,-1):
        prev=sources.blocks.get(pos,{})
        if prev.get('heading_level') is not None:
            if not re.fullmatch(r'(?:\d+[、.]|\([一二三四五六七八九十\d]+\))?(?:短期|长期)?偿债能力(?:分析)?',
                                compact(prev.get('text',''))):
                return False
            headings.add(sources.para(pos))
        if 'rows' in prev:
            break
    else:
        return False
    state=getattr(sources,'_interest_coverage_gaps',{}).get(pos)
    if not state:
        return False
    before,end,annual,refs=state
    if figures not in (annual,annual[::-1]):
        return False
    loc=f'docx/p/{block["index"]}'
    gap=(f'截至{end}的EBITDA利息保障倍数尚待核实。应按同一期间的EBITDA及资本化利息、'
         '计入财务费用的利息支出核算，现有年度倍数不能证明本期利息覆盖水平。')
    qualified=f'原稿（数据截至{before}）载明：“{text}”{gap}'
    kind='financial_assessment_period'
    builder.add('ready',kind,loc,text,'interest_coverage_period',refs=sorted(refs|headings|{sources.para(block['index'])}),
                new=qualified,extra=dict(period=end,disclosed_gap=True,gap_summary=gap,row_label='EBITDA利息保障倍数'))
    builder.operations[-1].update(host_authorized=True,field_binding=dict(kind=kind,old=text,new=qualified))
    return True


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
