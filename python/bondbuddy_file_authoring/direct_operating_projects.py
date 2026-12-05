"""Qualify historical construction progress when only the major segment's financial activity is evidenced."""
from collections import Counter, defaultdict
from decimal import Decimal
import re
from urllib.parse import quote

from openpyxl import load_workbook

from .direct_component_note import AmbiguousNote, cover_refs
from .direct_narrative_series import agrees
from .direct_income_formulas import cell
from .direct_issuer_representative import actual_withdrawal, excluded_blocks, OUTLINE
from .direct_narrative_subjects import enclosing_entity
from .direct_note_schedule_rollforward import project_note
from .direct_relationship_disclosures import attached_disclosure
from .direct_segment_disclosure_records import merged, normalized
from .direct_source_facts import DATE, UNIT_SCALE, amount, checked_path, compact, periods


THRESHOLD = re.compile(r'收入或毛利润占比(\d+(?:\.\d+)?)%以上板块')
PROJECT_TABLE = re.compile(r'主要(?:的)?在建(?P<entrusted>代建)?项目(?:情况|明细|一览)?(?:表)?$')
HEADINGS = {'项目名称','工程名称'}
RECEIPTS = {'已回款','已回款金额','累计回款','累计回款金额'}
INVESTED = {'已投资','已投资额','累计投资额','已投资金额'}
FOREIGN = re.compile(r'上期|上年|往期|曾用|历史项目|拟建|拟议|模拟|假设|示例|备考|担保人|担保方|子公司|第三方')
LEDGER_LINE = re.compile(r'(?:项目台账|工程进度表|回款台账|项目进展明细):截至(?P<stamp>'+DATE.pattern+r'),(?P<body>.+)。')
MONEY_FIELD = re.compile(r'(?P<field>(?:累计)?已投资|(?:累计)?已回款|累计结算)(?:额|金额)?(?:为)?'
                         r'(?P<value>\d+(?:,\d{3})*(?:\.\d+)?)(?P<unit>亿元|万元|元)')
GENERATED = re.compile(r'^发行人.{1,60}主要在建(?:代建)?项目的原表列示期间为')
LEDGER_TITLES = {'项目台账','工程进度表','回款台账','项目进展明细'}
ENTIRE_LEDGER = re.compile(r'(?:项目台账|项目记录|项目数据)(?:内|中|的)?(?:所有|全部|各项|所列|整表)|'
                          r'(?:整份|整张|全部)(?:项目台账|项目记录)|(?:本表|全表)(?:记录|数据)?(?:均|全部)')


def rule_threshold(builder):
    if builder.data['target'].get('market') != 'sse':
        return None
    declarations = [(line, match) for line in builder.knowledge
                    if '上交所3.6.7' in compact(line['text']) and '披露运营信息' in line['text']
                    and (match := THRESHOLD.search(compact(line['text'])))]
    references = [line for line in builder.knowledge if 'sse-application-2023 / P00184' in line['text']]
    limits = {Decimal(match[1]) for _,match in declarations}
    if len(limits) != 1 or not references:
        return None
    exclusions = ('不适用','无需适用','免于适用','不再适用','已废止','已失效')
    if any('3.6.7' in line['text'] and any(x in line['text'] for x in exclusions) for line in builder.knowledge):
        return None
    return limits.pop(), [line for line,_ in declarations] + references


def major_segments(sources, minimum):
    records = getattr(sources,'segment_disclosure_records',())
    groups = {}
    for r in records:
        if r['scope']=='consolidated' and r['kind']=='flow' and r['field'] in ('收入','毛利润'):
            groups.setdefault((r['path'],r['field'],r['before'],r['end']),[]).append(r)
    major = {}
    for (path,field,before,end),rows in groups.items():
        if len(path)!=2 or path[0]!='主营业务':
            continue
        member=merged(rows)
        denominator_path=('主营业务',) if field=='收入' else ('合计',)
        total=merged(groups.get((denominator_path,field,before,end),[]))
        if not member or not total or member['source_identity']!=total['source_identity']:
            continue
        annual=f'{int(end[:4])-1}-12-31'
        periods_to_check=[(member['current'],total['current'])]
        if annual in member['history'] and annual in total['history']:
            periods_to_check.append((member['history'][annual],total['history'][annual]))
        for numerator_sample,denominator_sample in periods_to_check:
            value,unit=normalized(numerator_sample)
            denominator,den_unit=normalized(denominator_sample)
            if (unit==den_unit and value is not None and denominator is not None and denominator>0
                    and value*100>=minimum*denominator):
                major.setdefault((path[1],before,end),set()).update(numerator_sample['refs'],denominator_sample['refs'])
    return major


def project_grid(blocks, position):
    unit = None
    for b in blocks[position+1:]:
        if 'rows' in b:
            return (b, unit) if b['rows'] else None
        text=compact(b.get('text'))
        if not text or GENERATED.match(text):
            continue
        match = re.fullmatch(r'单位:(?:人民币)?(亿元|万元|千元|元)',text)
        if not match:
            return None
        unit = match[1]
    return None


def project_observations(sources,names,end):
    """Keep note assertions by project and measure so a later correction can revoke just that assertion."""
    for rel,blocks in sources.notes:
        cover=cover_refs(blocks,sources.issuer,end)
        if not cover:
            continue
        excluded=excluded_blocks(blocks,end)
        local=[]
        sections=[]
        foreign_record=False
        scope_refs=[]
        for b in blocks:
            if 'text' not in b or b.get('toc_entry'):
                continue
            line=compact(b['text'])
            owner=enclosing_entity(b,sections)
            if line in LEDGER_TITLES or b.get('heading_level') is not None or any(p.match(line) for p in OUTLINE):
                foreign_record=False
                scope_refs=[b['index']]
            declared=re.search(r'(?:项目台账|工程进度表|项目资料)?(?:编制单位|数据主体|核算主体):([^,。;]+)',line)
            if declared:
                foreign_record=declared[1] not in (sources.issuer,'发行人','本公司')
                scope_refs=[*scope_refs,b['index']]
            if foreign_record or b['index'] in excluded or owner and owner['name']!=sources.issuer:
                continue
            match=LEDGER_LINE.fullmatch(line)
            if not match:
                for clause in re.split(r'[。;]',line):
                    if not actual_withdrawal(clause):
                        continue
                    if ENTIRE_LEDGER.search(clause) and local:
                        section=local[-1][-1]
                        local=[record for record in local if record[-1]!=section]
                        continue
                    cited={n for n in names if n in clause}
                    labels={key for key,token in (('已投资','投资'),('已回款','回款'),('结算','结算')) if token in clause}
                    if not cited and not re.search(r'(?:上述|前述|该|本)(?:项目台账|项目记录|项目数据)',clause):
                        continue
                    if not cited and local:
                        cited={local[-1][0]}
                    local=[x for x in local if x[0] not in cited or labels and x[1] not in labels]
                continue
            if [d for d,_,_ in periods(match['stamp'])]!=[end]:
                continue
            body=match['body']
            candidates=[n for n in names if body.startswith(n)]
            if len(candidates)!=1:
                continue
            name,=candidates
            fields=[MONEY_FIELD.fullmatch(t) for t in re.split(r',(?=[已累])|、',body[len(name):])]
            if not all(fields):
                continue
            refs={f'{rel}#docx/p/{i}' for i in [*cover,*scope_refs,b['index']]}
            for f in fields:
                local.append((name,f['field'].removeprefix('累计'),amount(f['value']),f['unit'],refs,tuple(scope_refs)))
        for *observation,_ in local:
            yield observation


def current_ledger_lines(sources,names,end):
    entries=defaultdict(lambda:defaultdict(set))
    display={}
    def record(name,label,value,unit,refs):
        yuan=value*UNIT_SCALE[unit]
        entries[name,label][yuan].update(refs)
        display.setdefault((name,label,yuan),format(value,'f')+unit)
    for row in project_observations(sources,names,end):
        record(*row)
    for m in sources.data['materials']:
        rel=m['path']
        if rel==sources.base or not rel.lower().endswith(('.xlsx','.xlsm')):
            continue
        book=load_workbook(checked_path(sources.root,rel,m['sha256']),read_only=True,data_only=True)
        try:
            for sheet in book:
                if sheet.sheet_state!='visible' or compact(sheet.title) not in LEDGER_TITLES:
                    continue
                rows=iter(sheet.values)
                title,metadata,headers=(tuple(compact(v) for v in next(rows,())) for _ in range(3))
                if {v for v in title if v}!={compact(sheet.title)}:
                    continue
                subject='编制单位:'+sources.issuer
                stamps=[v for v in metadata if [(d,k) for d,k,t in periods(v) if t==v]==[(end,'point')]]
                units=[match for v in metadata if (match:=re.fullmatch(r'单位:(?:人民币)?(元|千元|万元|亿元)',v))]
                if (metadata.count(subject)!=1 or len(stamps)!=1 or len(units)!=1 or
                        {v for v in metadata if v}!={subject,stamps[0],units[0][0]}):
                    continue
                indexes=[c for c,k in enumerate(headers) if k in HEADINGS]
                fields={c:('已投资' if k in INVESTED else '已回款') for c,k in enumerate(headers) if k in INVESTED|RECEIPTS}
                if (len(indexes)!=1 or not fields or len(set(fields.values()))!=len(fields) or
                        any(v and c not in fields and c not in indexes for c,v in enumerate(headers))):
                    continue
                prefix=rel+'#xlsx/'+quote(sheet.title,safe='')
                declared={cell(prefix,0,title.index(compact(sheet.title))),*(cell(prefix,1,c) for c,v in enumerate(metadata) if v)}
                body=list(rows)
                # Footnotes can qualify every preceding number. Only accept this closed ledger layout.
                nc=indexes[0]
                if any(any(compact(v) for v in row) and (
                        not compact(row[nc]) or not any(amount(row[c]) is not None for c in fields) or
                        any(compact(v) for c,v in enumerate(row) if c not in fields and c!=nc)) for row in body):
                    continue
                for r,row in enumerate(body,3):
                    name=compact(row[nc])
                    if name not in names:
                        continue
                    for c,label in fields.items():
                        value=amount(row[c])
                        if value is not None and value>=0:
                            record(name,label,value,units[0][1],declared|{cell(prefix,2,nc),cell(prefix,2,c),
                                                                          cell(prefix,r,nc),cell(prefix,r,c)})
        finally:
            book.close()
    return {key:{display[(*key,yuan)]:refs for yuan,refs in values.items()} for key,values in entries.items()}


def matched_costs(rows,unit,values,matched_keys=None):
    """Match the operating table to independently reconciled inventory costs by project and budget."""
    head=[compact(v) for v in rows[0]]
    cols=('项目名称','性质','计划总投资额')
    if unit not in UNIT_SCALE or any(head.count(k)!=1 for k in cols) or len(rows)<3:
        return None
    name,nature,budget=(head.index(k) for k in cols)
    if compact(rows[-1][name]) not in ('合计','总计'):
        return None
    seen=set()
    total=Decimal(0)
    for row in rows[1:-1]:
        if len(row)!=len(head) or compact(row[nature])!='政府代建':
            return None
        key,printed=compact(row[name]),compact(row[budget])
        hits=[pair for pair in values if pair[0]==key and (
              pair[1] is None and printed in ('','-','—') or
              pair[1] is not None and agrees(pair[1]/UNIT_SCALE[unit],printed))]
        if len(hits)!=1 or hits[0] in seen or values[hits[0]][0] is None:
            return None
        seen.add(hits[0])
        total+=values[hits[0]][0]
    if matched_keys is not None:
        matched_keys.update(seen)
    return len(seen),total


def entrusted_segment(blocks,position,segment,issuer):
    """The issuer's local operating description identifies the sub-business and its accounting basis."""
    basis=None
    for b in reversed(blocks[:position]):
        line=compact(b.get('text')).replace(issuer,'发行人')
        if 'rows' in b or b.get('toc_entry') or b.get('heading_level') is not None:
            break
        if '政府代建项目' in line and '发行人' in line and '存货' in line and '开发成本' in line:
            basis=b
        if '发行人'+segment+'分为' in line and '政府代建项目' in line and basis:
            return [b,basis]
        if re.match(r'^第.{1,6}[章节]|^\([一二三四五六七八九十\d]+\)',line):
            break
    return []


def bind(builder,blocks):
    rule=rule_threshold(builder)
    if not rule:
        return
    threshold,rules=rule
    sources=builder.facts.component_shares
    costs_by_period={}
    for (segment,before,end),proof in major_segments(sources,threshold).items():
        for i,b in enumerate(blocks):
            line=compact(b.get('text'))
            caption=PROJECT_TABLE.search(line)
            if (not caption or b.get('toc_entry')
                    or (b.get('entity_section') or {}).get('name',sources.issuer)!=sources.issuer
                    or FOREIGN.search(line) or '发行人' not in line and sources.issuer not in line):
                continue
            dates=periods(line)
            if len(dates)!=1 or dates[0][0]>before:
                continue
            grid=project_grid(blocks,i)
            if not grid:
                continue
            table,unit=grid
            head=[compact(x) for x in table['rows'][0]]
            title=segment+'主要在建项目'
            refs=set(proof)
            basis=''
            calculations=[]
            if caption['entrusted']:
                context=entrusted_segment(blocks,i,segment,sources.issuer)
                if not context or not any('已投资额' in h and periods(h)==dates for h in head):
                    continue
                title=segment+'主要在建代建项目'
                refs.update(sources.para(v['index']) for v in context)
                if end not in costs_by_period:
                    cells={}
                    try:
                        costs_by_period[end]=(*project_note(sources,end,closing_cells=cells),cells)
                    except AmbiguousNote:
                        costs_by_period[end]=({},set(),{})
                costs,cost_refs,cells=costs_by_period[end]
                selected=set()
                matched=matched_costs(table['rows'],unit,costs,selected)
                if matched:
                    count,total=matched
                    from .direct_obligations import shown
                    display=shown(dict(value=total,unit='元'),unit,'0.00')
                    basis=(f'按项目名称及计划投资口径核对，原表{count}个项目在本期附注的存货开发成本明细中'
                           f'可逐项对应，期末账面余额合计{display}{unit}。该金额反映已归集的开发成本。')
                    operands=sorted((dict(source=cells[k],yuan=str(costs[k][0])) for k in selected),key=lambda o:o['source'])
                    label=f'原表{count}个政府代建项目的存货开发成本期末账面余额合计'
                    calculation=dict(label=label,yuan=str(total),operands=operands)
                    calculations.append(calculation)
                    from .direct_note_period_limits import calculation_fields,column_definition,source_columns
                    affected=calculation_fields(calculation,source_columns(sources,end),builder.facts,end)
                    if affected:
                        definitions='；'.join(sorted({column_definition(f) for f in affected}))
                        basis=(f'按项目名称及计划投资口径核对，原表{count}个项目可与存货开发成本附注逐项对应，'
                               f'表列期末账面余额合计{display}{unit}。附注列明{definitions}。'
                               f'上述合计反映表列已归集的开发成本，其账面余额时点及与{end}的对应关系待核实。')
                    refs.update(cost_refs)
                limits='项目清单是否增减、实物建设进度、当期实际投入、工程验收及结算情况'
            else:
                if (segment+'主要' not in line or sum(k in HEADINGS for k in head)!=1
                        or not (INVESTED.intersection(head) and RECEIPTS.intersection(head))):
                    continue
                name_col=next(j for j,k in enumerate(head) if k in HEADINGS)
                counts=Counter(compact(r[name_col]) for r in table['rows'][1:] if len(r)>name_col
                               and compact(r[name_col]) not in ('','合计','总计','小计','其中'))
                if not counts:
                    continue
                details=current_ledger_lines(sources,{n for n,count in counts.items() if count==1},end)
                verified=defaultdict(set)
                for (name,field),reported in sorted(details.items()):
                    refs.update(ref for values in reported.values() for ref in values)
                    if len(reported)==1:
                        basis+=f'本期项目台账列示{name}{field}{next(iter(reported))}。'
                        verified[field].add(name)
                    else:
                        basis+=f'{name}{field}在本期项目记录中存在差异，需核对。'
                remaining=[field for field in ('已投资','结算','已回款') if verified[field]!=counts.keys()]
                limits='项目范围、建设进度'
                if remaining:
                    qualifier='尚未逐项证实的' if details else '逐项'
                    limits+='以及'+qualifier+'、'.join(remaining)+'情况'
            month=f'{int(end[:4])}年{int(end[5:7])}月末'
            text=(f'发行人{title}的原表列示期间为{dates[0][2]}。{basis}'
                  f'本期板块财务数据仅反映整体经营情况。截至{month}的{limits}，'
                  '须逐项以同日项目台账、工程进度及结算回款记录核实。')
            where=f"docx/p/{b['index']}"
            siblings=[o['new'] for o in builder.operations if o['location']==where and o['kind']=='insert_after']
            existing=attached_disclosure(sources,siblings,b,text)
            at=existing or b
            refs.update((sources.para(b['index']),sources.para(at['index']),'input.json#target/details/target_reporting_periods'))
            for r,row in enumerate(table['rows']):
                refs.update(ref for c in range(len(row)) if (ref:=sources.cell(table,r,c)))
            builder.add('unchanged' if existing else 'ready','operating_project_disclosure',
                        f"docx/p/{at['index']}",at['text'],'major_segment_project_progress_needs_ledger',
                        refs=sorted(refs),rules=rules,new=text,op='insert_after',
                        extra=dict(row_label=segment,period=end,disclosed_gap=True,gap_summary=text,
                                   **({'note_period_calculations':calculations} if calculations else {})))
