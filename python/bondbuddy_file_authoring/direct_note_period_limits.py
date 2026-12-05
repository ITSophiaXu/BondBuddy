"""Keep a note's printed period definitions attached to figures reused in a new draft."""
import re
from collections import defaultdict
from dataclasses import dataclass
from decimal import Decimal

from .direct_component_note import CHAPTER, SUBJECT, cover_refs, other_subject
from .direct_narrative_series import agrees
from .direct_note_table_declarations import attached_declaration_lines, dated_basis
from .direct_relationship_disclosures import attached_disclosure
from .direct_referenced_note_conflicts import RULE
from .direct_source_facts import DATE, NOTE_CHAPTER, NOTE_ITEM, NOTE_PERIOD, UNIT, UNIT_SCALE, amount, compact, label_key, periods


TERMS={'本期':'flow','期末':'point'}
FLOW=re.compile(r'本期|当期|本年(?:累计|发生|增加|减少)|报告期内')
CLOSING=re.compile(r'期末|年末|截止|截至')
HISTORICAL=re.compile(r'上期|上年|上个|去年|期初|年初|比较(?:期|栏|列)|对比(?:期|栏|列)|发行日|到期日|票面|合同期限')
SHARED_AXIS=re.compile(r'(?:本期|本年|期末)(?:金额|余额)?(?:及|与|和|、|/)(?:上期|上年(?:年)?末|比较期|期初)|'
                       r'(?:上期|上年(?:年)?末|比较期|期初)(?:金额|余额)?(?:及|与|和|、|/)(?:本期|本年|期末)')
QUANTITY=re.compile(r'(?<![\d.])([−-]?\d[\d,]*(?:\.\d+)?)\s*(亿元|万元|千元|元|%)')
REASON='note_period_definition_conflict'
PERIOD_WORDS=re.compile(NOTE_PERIOD.pattern.replace('期末|本期','期末|本期|上期'))
STATEMENT_NAME=r'(?:(?:合并|母公司)?(?:资产负债表|利润表|现金流量表|(?:所有者权益|股东权益)变动表))'
DEFINITION_SCOPE=re.compile(STATEMENT_NAME+r'(?:(?:以及|及|与|和|、)'+STATEMENT_NAME+r')*项目')
TOTAL={'合计','总计','小计'}


@dataclass(frozen=True)
class Printed:
    rel: str
    axis: str
    definition: str
    topic: str
    caption: str
    row: str
    column: str
    value: Decimal | None
    unit: str
    refs: tuple
    comparative: str = ''
    scope: str = ''
    comparative_scope: str = ''


def definitions(line):
    return {term:phrase for term,phrase in PERIOD_WORDS.findall(line) if DATE.search(phrase)}


def scoped_definitions(line,terms=PERIOD_WORDS):
    """Keep each occurrence, including repeated terms defined for different statements."""
    for sentence in re.split(r'[。；;]',line):
        names=list(DEFINITION_SCOPE.finditer(sentence))
        for term in terms.finditer(sentence):
            scope=next((m[0] for m in reversed(names) if m.end()<=term.start()),'')
            yield term[1],term[2],scope


def declaration_scopes(line,terms=PERIOD_WORDS):
    return {term:scope for term,_,scope in scoped_definitions(line,terms)}


def note_statement(sources,topic,day):
    """Use the issuer's dated primary line to identify this note's statement."""
    from .direct_source_equity import COMPONENTS
    names={'balance':'资产负债表','income':'利润表','cashflow':'现金流量表'}
    index=getattr(getattr(sources,'series',None),'index',None)
    if index is None or COMPONENTS.fullmatch(topic):
        # Equity notes reconcile both balance and equity movement statements separately.
        return ''
    statements=set()
    for fact in index.by_key.get(topic,()):
        kind=fact.get('topic')
        if kind not in names or '#xlsx/' not in fact['source'] or not fact.get('issuer_statement_evidence'):
            continue
        if index.bound(fact,'consolidated',day,'point' if kind=='balance' else 'flow'):
            statements.add(names[kind])
    return statements.pop() if len(statements)==1 else ''


def applies_to_statement(scope,statement):
    return not scope or not statement or any(
        name.removeprefix('合并')==statement for name in re.findall(STATEMENT_NAME,scope))


def relevant_rules(builder):
    return [r for r in builder.knowledge if RULE.search(compact(r['text']))]


def current_heading(block,heads,col):
    """A comparative ancestor governs all its children. Only a genuinely shared label can span both axes."""
    pieces=[]
    for pos,(r,line) in enumerate(heads):
        if HISTORICAL.search(line):
            coordinates=block['source_coords'][r]
            merged=coordinates[col] is not None and coordinates.count(coordinates[col])>1
            child_has_axis=any(FLOW.search(s) or CLOSING.search(s) or HISTORICAL.search(s) for _,s in heads[pos+1:])
            if merged and child_has_axis and SHARED_AXIS.search(line):
                continue
            return ''
        pieces.append(line)
    return ''.join(dict.fromkeys(pieces))


def table_prints(rel,block,topic,caption,policies,local,unit,day,*,markers_only=False):
    """Return each affected *physical* value with its own heading, legal scope and calendar."""
    data=block['rows']
    if not data or not unit:
        return
    header=list(map(compact,data[0]))
    simple_flow=(len(header)==3 and header[0] in ('项目','产生'+topic+'的来源') and
                 set(header[1:])=={'本期金额','上期金额'})
    if simple_flow:
        # A complete one-line header still ends here when both values in the first item are dashes.
        first=1
    elif markers_only:
        return
    else:
        first=next((r for r,row in enumerate(data) if any(amount(v) is not None for v in row[1:])),len(data))
    for r,row in enumerate(data[first:],first):
        labels=[compact(v) for v in row[:2] if v is not None and amount(v) is None]
        if not labels:
            continue
        name=next((v for v in labels if v),None)
        if not name or len(name)>140:
            continue
        for c,raw in enumerate(row):
            number=amount(raw)
            physical=block['source_coords'][r][c]
            if c==0 or physical is None:
                continue
            if markers_only:
                if len(row)!=3 or compact(data[0][c])!='本期金额' or compact(raw) not in ('-','—','–','－'):
                    continue
            elif number is None:
                continue
            heads=[(n,compact(line[c])) for n,line in enumerate(data[:first]) if c<len(line) and compact(line[c])]
            heading=current_heading(block,heads,c)
            if not heading:
                continue
            axis='期末' if CLOSING.search(heading) else '本期' if FLOW.search(heading) else None
            if not axis and re.search(r'金额|比例|余额|账面价值',heading):
                axis='期末' if CLOSING.search(caption) else '本期' if FLOW.search(caption) else None
            if not axis or axis not in policies:
                continue
            meta,phrase,*scope=policies[axis]
            if dated_basis(phrase,day,TERMS[axis]):
                continue
            # The column itself or an explicitly attached declaration can specify an exception.
            attached=[v for v in local.get(axis,()) if DATE.search(v)]
            if (DATE.search(heading) and dated_basis(heading,day,TERMS[axis]) or
                    attached and all(dated_basis(v,day,TERMS[axis]) for v in attached)):
                continue
            src=f'{rel}#docx/t/{block["index"]}/{r}/{physical}'
            refs={src,*meta}
            refs.update(f'{rel}#docx/t/{block["index"]}/{n}/{block["source_coords"][n][c]}'
                        for n,_ in heads if block['source_coords'][n][c] is not None)
            refs.add(f'{rel}#docx/t/{block["index"]}/{r}/{block["source_coords"][r][0]}')
            printed_unit=re.search(r'\((?:人民币)?(亿元|万元|千元|元)\)',heading)
            value_unit='%' if '%' in heading or '比例' in heading or '占比' in heading else (
                printed_unit[1] if printed_unit else unit)
            comparative=''
            comparative_scope=[]
            if axis=='本期' and '上期' in policies:
                extra,comparative,*comparative_scope=policies['上期']
                refs.update(extra)
            yield src,Printed(rel,axis,phrase,topic,caption,name,heading,number,value_unit,tuple(sorted(refs)),comparative,
                              next(iter(scope),''),next(iter(comparative_scope),''))


def source_columns(sources,day,*,markers_only=False):
    cache=sources.__dict__.setdefault('_physical_note_markers' if markers_only else '_physical_note_periods',{})
    if day in cache:
        return cache[day]
    fields={}
    for rel,blocks in sources.notes:
        cover=cover_refs(blocks,sources.issuer,day)
        if not cover:
            continue
        refs={f'{rel}#docx/p/{i}' for i in cover}
        chapter=topic=caption=section_unit=item_unit=None
        excluded=False
        section=[]
        account=[]
        statement=''
        for block in blocks:
            line=compact(block.get('text'))
            if NOTE_CHAPTER.match(line):
                chapter=block['index'] if CHAPTER.fullmatch(label_key(line)) else None
                topic=caption=section_unit=item_unit=None
                excluded=False
                section=[]
                account=[]
            elif chapter is None:
                continue
            elif m:=NOTE_ITEM.match(line):
                topic=label_key(m[2])
                account=[]
                statement=note_statement(sources,topic,day)
                caption=line
                item_unit=None
                excluded=False
            elif line:
                if SUBJECT.search(line):
                    excluded=bool(other_subject(line,sources.issuer))
                local_marker=re.search(r'(?:本表|上表|下表|该表|此表|上述表格|下列表格)',line)
                if (m:=UNIT.search(line)) and not local_marker:
                    if topic:
                        item_unit=m[1]
                    else:
                        section_unit=m[1]
                found=[(term,phrase,scope) for term,phrase,scope in scoped_definitions(line) if DATE.search(phrase)]
                if found and not local_marker:
                    section_refs=refs|{f'{rel}#docx/p/{chapter}',f'{rel}#docx/p/{block["index"]}'}
                    for term,phrase,scope in found:
                        (account if topic else section).append((term,(section_refs,phrase,scope)))
                elif not UNIT.search(line):
                    caption=line
            elif 'rows' in block and topic and (section or account) and not excluded:
                physical=attached_declaration_lines(blocks,[block],sources.issuer,balance_columns=True)
                units={v for content in physical.values() for v in UNIT.findall(content)}
                if len(units)>1:
                    continue
                unit=next(iter(units),item_unit or section_unit)
                local=defaultdict(list)
                for content in physical.values():
                    for axis,phrase,scope in scoped_definitions(content):
                        if DATE.search(phrase) and applies_to_statement(scope,statement):
                            local[axis].append(phrase)
                    if DATE.search(content) and not definitions(content):
                        if CLOSING.search(content):
                            local['期末'].append(content)
                        if FLOW.search(content):
                            local['本期'].append(content)
                policies={term:value for term,value in (*section,*account) if applies_to_statement(value[2],statement)}
                fields.update(table_prints(rel,block,topic,caption or topic,policies,local,unit,day,
                                           markers_only=markers_only))
    cache[day]=fields
    return fields


def same_amount(field,printed,unit):
    if unit=='%' or field.unit=='%':
        return unit==field.unit and agrees(field.value,printed)
    return unit in UNIT_SCALE and agrees(field.value*UNIT_SCALE[field.unit]/UNIT_SCALE[unit],printed)


def independent_source(facts,field,day):
    from .direct_primary_income_members import MEMBERS, corroboration
    if field.topic in ('其他应付款','长期应付款') and field.row in ('其他应付款','专项应付款','合计'):
        from .direct_payable_classification_bridges import receipt
        sources=getattr(facts,'component_shares',None)
        if receipt(sources,field,day):
            return sources.principal(field.topic,day)['source']
        if field.topic=='其他应付款' and getattr(sources,'series',None):
            # The identically named subaccount excludes interest and dividends. A by-nature
            # subtotal may equal the formal line even when its scope or history is unverified.
            if field.row=='其他应付款' or field.row=='合计' and '性质' in field.caption:
                return None
    if field.topic=='无形资产' and field.axis=='期末' and field.unit in UNIT_SCALE and field.value is not None:
        from .direct_closed_intangibles import dated_net_classes
        sources=getattr(facts,'component_shares',None)
        if getattr(sources,'series',None):
            cells,_=dated_net_classes(sources,day)
            if any(cells.get(ref)==(label_key(field.row),field.value*UNIT_SCALE[field.unit]) for ref in field.refs):
                return sources.principal(field.topic,day)['source']
    if field.topic=='长期应付款' and field.row in ('长期应付款','合计'):
        from .direct_payable_components import classification_total,reconciled_source
        sources=getattr(facts,'component_shares',None)
        source=reconciled_source(sources,field,day)
        if source or field.row=='长期应付款' or not classification_total(sources,field):
            return source
    if (field.topic,field.row) in MEMBERS:
        primary=corroboration(facts,field,day)
        return primary.source if primary else None
    if field.topic=='财务费用' and field.row in ('利息支出','减:利息收入','手续费支出'):
        from .direct_referenced_note_conflicts import dated_finance_member
        return dated_finance_member(getattr(facts,'component_shares',None),field,day)
    # A primary total, the same number in another account and a different issuer cannot date a breakdown.
    if field.row in TOTAL and re.search(r'前[五十百\d]+名|分产品|其中|部分|超过|受限|按项目',field.caption):
        return None
    name=field.topic if field.row in TOTAL else label_key(field.row)
    if (field.row in TOTAL and field.topic in ('营业收入及营业成本','营业收入和营业成本')
            and '分产品' not in field.caption):
        name='营业收入' if '收入' in field.column else '营业成本' if '成本' in field.column else name
    witness=None
    for fact in facts.by_key.get(name,()):
        if ('#xlsx/' not in fact['source'] or fact.get('topic') not in ('balance','income','cashflow','equity')
                or not fact.get('issuer_statement_evidence') or not facts.bound(fact,'consolidated',day,TERMS[field.axis])
                or fact.get('axis') or field.unit not in UNIT_SCALE or fact.get('unit') not in UNIT_SCALE):
            continue
        if field.row not in TOTAL and field.topic!=name:
            # Only a primary row for this very field can establish a disaggregation.
            if field.topic not in ('现金流量表补充资料','营业收入及营业成本','营业收入和营业成本'):
                continue
        value=amount(fact['value'])
        from .direct_formula_currency import matches_currency_display
        if not matches_currency_display(facts,fact,value,field):
            return None
        witness=fact['source']
    return witness


def independently_dated(facts,field,day):
    return independent_source(facts,field,day) is not None


def cited_calendar(sources, day, cells, evidence):
    """Return the conflicting calendars for the actual operands consumed by a narrative."""
    columns=source_columns(sources,day)
    limited={columns[cell] for cell in cells if cell in columns
             and not independently_dated(sources.series.index,columns[cell],day)}
    for field in limited:
        evidence.update(field.refs)
    return '；'.join(sorted({column_definition(f) for f in limited}))


def component_ratio_text(sources, day, refs, cells, label, amount, ratio, total):
    from .direct_obligations_narrative import dated
    definition=cited_calendar(sources,day,cells,refs)
    if not definition:
        return ''
    return (f'{dated(day,"point")}合并资产负债表列示资产总计{total:,.2f}元。'
            f'附注列示{label}为{amount}，并列明{definition}。'
            f'若该分项与主表同日同口径，占总资产的比例暂算为{ratio}。该期分项金额和占比待核实。')


def dated_candidates(index, candidates, day):
    sources=getattr(index,'component_shares',None)
    if not sources or not any('#docx/t/' in f['source'] for f in candidates):
        return candidates,set()
    fields=source_columns(sources,day)
    limited={fields[f['source']] for f in candidates if f['source'] in fields and
             not independently_dated(index,fields[f['source']],day)}
    return [f for f in candidates if fields.get(f['source']) not in limited],limited


def segment_fields(sources,record):
    """The binder already identified the row and its measure from the full historical series."""
    if not hasattr(sources,'notes'):
        return set()
    fields=source_columns(sources,record['end'])
    metric=record['field']
    if record['path'][-1] in TOTAL:
        return set()
    from .direct_segment_note import COMBINED,PRODUCT
    def matching_schedule(field):
        if not COMBINED.fullmatch(field.topic):
            return False
        product=PRODUCT.fullmatch(label_key(field.caption))
        return (len(record['path'])>1 and product and product[1]==record['path'][-2]) if product else len(record['path'])==1
    wanted=(metric,) if metric in ('收入','成本') else ('收入','成本')
    return {f for ref in record['current']['refs'] if (f:=fields.get(ref))
            and f.row==record['path'][-1] and matching_schedule(f) and any(word in f.column for word in wanted)}


def retain_segment_calculation(sources,index,record,fields,printed,display_unit,series=()):
    """Keep the matched operating measure with the two operands on its own printed note calendar."""
    metric=record['field']
    if metric not in ('毛利润','毛利率') or len(fields)!=2:
        return
    revenue=next((f for f in fields if '收入' in f.column),None)
    cost=next((f for f in fields if '成本' in f.column),None)
    if not revenue or not cost or revenue is cost or not all(f.unit in UNIT_SCALE for f in fields):
        return
    if len({(f.rel,f.axis,f.definition,f.scope,f.caption,f.topic,f.row) for f in fields})!=1:
        return
    from .direct_segment_note import value_for
    amounts=(revenue.value*UNIT_SCALE[revenue.unit],cost.value*UNIT_SCALE[cost.unit])
    value=value_for(amounts,'营业毛利润及毛利率','amount' if metric=='毛利润' else 'margin',None)
    quantity=record['current']
    if metric=='毛利率':
        if quantity['unit']!='%' or display_unit!='%':
            return
        scale=1
        rendering_unit='元'  # Unit scale 1, just as in the schedule's percentage column.
    else:
        scale=UNIT_SCALE.get(quantity['unit'])
        rendering_unit=display_unit
    if not scale or value is None or value/scale!=quantity['value']:
        return
    from .direct_obligations import shown
    rendered=shown(dict(value=value,unit='元'),rendering_unit,printed)
    if rendered is None:
        return
    # A prior value below 1,000 cannot show whether the paragraph groups larger amounts.
    prior=amount(printed)
    if metric=='毛利润' and prior is not None and abs(prior)<1000 and abs(amount(rendered))>=1000:
        peers=[compact(s) for s,unit,*_ in series if unit==display_unit
               and (n:=amount(s)) is not None and abs(n)>=1000]
        if peers and all(',' in s for s in peers):
            rendered=re.sub(r'\d+',lambda m:format(int(m[0]),','),rendered,count=1)
    name='／'.join(record['path'])
    text=f'{name}{metric}为{rendered}{display_unit}'
    key=(record['end'],index,'p',revenue.rel,revenue.axis,revenue.definition)
    calculations=sources.__dict__.setdefault('withheld_segment_calculations',{})
    calculations.setdefault(key,{})[text]=fields


def printed_matches(item,block,fields,table_unit=None):
    """Match the value published here, never every note cell used to check a table's totals."""
    text=compact(item.get('expected') or item.get('suggested_insert',''))
    old=compact(item.get('old',''))
    if not text:
        return set()
    parts=item['location'].split('/')
    words=''
    derived=False
    loan_class=None
    if parts[1]=='t':
        r=int(parts[3])
        row=block['rows'][r]
        if item.get('reason')=='verified_security_class' and item.get('statement_schedule') in ('短期借款','长期借款'):
            from .direct_closed_statement_details import security_class
            loan_class=security_class(row[0])
        labels=[compact(v) for v in row if re.search(r'[\u3400-\u9fff]{2}',compact(v)) and not DATE.search(compact(v))]
        words='、'.join([compact(item.get('row_label')),*labels]) or compact(row[0])
        samples=[(n,u) for n,u in QUANTITY.findall(text)]
        coord=int(parts[4])
        cols=[i for i,c in enumerate(block['source_coords'][r]) if c==coord]
        heads=''.join(compact(line[cols[0]]) for line in block['rows'][:min(2,r)] if cols and cols[0]<len(line))
        derived=any(t in heads for t in ('占比','比例','毛利率','份额')) or '毛利润' in item.get('statement_schedule','')
        units=[item.get('unit') or table_unit] if item.get('unit') or table_unit else []
        if (n:=amount(text.rstrip('%'))) is not None:
            if '%' in text or any(t in heads for t in ('占比','比例','毛利率')):
                units=['%']
            samples.extend((str(n),u) for u in units)
        if item.get('cells'):
            samples.extend((str(v),u) for raw in item['cells'] if (v:=amount(raw)) is not None for u in units)
    else:
        samples=QUANTITY.findall(text)
        if old!=text:
            prior=set(QUANTITY.findall(old))
            samples=[(v,u) for v,u in samples if (v,u) not in prior]
    hit=set()
    for field in fields:
        claim=words or text.replace('产品业务','业务')
        specific=field.row not in TOTAL and len(field.row)>1 and field.row in claim
        if loan_class and (source_class:=security_class(field.row)):
            specific=field.topic==item['statement_schedule'] and source_class==loan_class
        account=field.topic in (claim+(item.get('statement_schedule') or '')+(item.get('topic') or '')) or (field.topic in ('营业收入及营业成本','营业收入和营业成本') and
                any(v in claim for v in ('营业收入','营业成本','毛利率','毛利润')))
        matches=any(same_amount(field,n,u) for n,u in samples)
        if matches and (abs(field.value)>1 or specific) and (specific or field.row in TOTAL and account):
            hit.add(field)
        elif specific and (words and samples and derived or
                not words and account and any(v in text for v in ('增加','减少','同比','毛利率','毛利润','占比'))):
            hit.add(field)
    return hit


def caption_anchor(sources,block):
    unit=None
    for pos in range(block['index']-1,-1,-1):
        at=sources.blocks.get(pos,{})
        line=compact(at.get('text'))
        if ('rows' in at or at.get('toc_entry') or at.get('heading_level')==0 or
                re.match(r'^第[一二三四五六七八九十\d]+[章节]',line)):
            break
        if m:=UNIT.fullmatch(line.rstrip('、%')):
            unit=m[1]
        elif line and not (line.startswith('单位') or line.startswith('本表分项期间说明')):
            return at,unit
    return None,unit


def field_text(field):
    title=field.topic+'／'+field.row
    header=field.column
    if '收入' in header or '成本' in header:
        title+='／'+('收入' if '收入' in header else '成本')
    elif header not in ('金额','期末余额','本期金额','余额'):
        title+='／'+header
    return title+' '+f'{field.value:,.2f}'+field.unit


def column_definition(field):
    invalid='（该日期不存在）' if re.search(r'\d+月\d+日',field.definition) and not periods(field.definition) else ''
    comparative_scope=field.comparative_scope if field.comparative_scope!=field.scope else ''
    return (f'{field.scope}“{field.axis}”指“{field.definition}”{invalid}'+
            (f'，{comparative_scope}“上期”指“{field.comparative}”' if field.comparative else ''))


def calculation_fields(calculation,fields,facts,day):
    """Use only the original cells that contributed to this independently recomputed sum."""
    operands=calculation['operands']
    if (len({o['source'] for o in operands})!=len(operands) or
            sum(Decimal(o['yuan']) for o in operands)!=Decimal(calculation['yuan'])):
        return set()
    return {f for o in operands if (f:=fields.get(o['source'])) and f.unit in UNIT_SCALE and
            f.value*UNIT_SCALE[f.unit]==Decimal(o['yuan']) and not independently_dated(facts,f,day)}


def comparative_caveat(sources,topic,refs,day):
    fields=source_columns(sources,day)
    selected=[fields[ref] for ref in refs if ref in fields and fields[ref].axis=='本期' and fields[ref].topic==topic]
    definitions=sorted({column_definition(f) for f in selected})
    if not definitions:
        return '',set()
    text='该科目附注的列定义为'+'；'.join(definitions)+f'。附注两列与截至{day}的主表本期及其同期比较栏是否同期间，仍待核实。'
    return text,{ref for f in selected for ref in f.refs}


def bind(builder,blocks):
    days=builder.targets.get('consolidated')
    rules=relevant_rules(builder)
    if not days or not rules:
        return
    day=max(days)
    sources=builder.facts.component_shares
    fields=source_columns(sources,day)
    if not fields:
        return
    from .direct_segment_note import disclose_product_period
    for when,path,index in sorted(getattr(sources,'note_zero_margin_paragraphs',())):
        limits,refs=sources.note_zero_margin_basis[when,path]
        disclose_product_period(builder,sources.blocks[index],'营业毛利润及毛利率',when,{path:limits},refs,narrative=True)
    groups=defaultdict(set)
    aggregations=defaultdict(set)
    operands=defaultdict(set)
    for index,entries in getattr(sources,'withheld_segment_periods',{}).items():
        for f in entries:
            groups[index,'p',f.rel,f.axis,f.definition].add(f)
    for index,entries in getattr(sources,'withheld_table_periods',{}).items():
        for f in entries:
            groups[index,'t',f.rel,f.axis,f.definition].add(f)
    for item in builder.obligations:
        if item.get('status') not in ('ready','unchanged','review') or item.get('reason')==REASON:
            continue
        parts=item['location'].split('/')
        if len(parts)<3 or parts[1] not in ('p','t') or not parts[2].isdigit():
            continue
        block=sources.blocks[int(parts[2])]
        candidates={fields[ref] for ref in item['evidence'] if ref in fields}
        # A category label can repeat at identical amounts under cost, amortization and net value.
        # Only the net-value cell is used by a carrying-value narrative.
        if used:=item.get('carrying_value_cells'):
            carrying={fields[ref] for ref in used if ref in fields}
            class_rows={(f.rel,f.topic,f.row) for f in carrying}
            candidates={f for f in candidates if (f.rel,f.topic,f.row) not in class_rows or f in carrying}
        if not candidates:
            continue
        anchor,unit=(block,None) if parts[1]=='p' else caption_anchor(sources,block)
        if 'note_period_usage' in item:
            unreported=set(item['note_period_usage'])-set(item.get('note_period_disclosed',()))
            relevant={fields[ref] for ref in unreported if ref in item['evidence'] and ref in fields}
        else:
            relevant=printed_matches(item,block,candidates,unit)
        if anchor:
            for calculation in item.get('note_period_calculations',()):
                contributing=calculation_fields(calculation,fields,builder.facts,day)
                for f in contributing:
                    key=anchor['index'],parts[1],f.rel,f.axis,f.definition
                    groups[key].add(f)
                    operands[key].add(f)
                    aggregations[key].add(calculation['label']+' '+f"{Decimal(calculation['yuan']):,.2f}元")
        for exposure in item.get('exposures',()):
            for entry in exposure.get('periods',()):
                if entry['day']==day:
                    relevant.update(fields[ref] for ref in entry.get('grant_cells',()) if ref in fields)
        relevant={f for f in relevant if not independently_dated(builder.facts,f,day)}
        if not relevant:
            continue
        if anchor:
            for f in relevant:
                groups[anchor['index'],parts[1],f.rel,f.axis,f.definition].add(f)
    calculations=getattr(sources,'withheld_segment_calculations',{})
    printed={}
    witnesses={}
    for key,items in groups.items():
        covered=getattr(sources,'disclosed_note_period_fields',{}).get((day,key[0]),set())
        witnesses[key]=operands[key].union(*calculations.get((day,*key),{}).values())
        printed[key]=items-operands[key]-(covered-witnesses[key])
    # A paragraph and a table can attach to the same caption. Keep the larger listing intact,
    # comparing the complete Printed records including their source cells and column calendars.
    for pkey,paragraph in printed.items():
        index,kind,rel,axis,phrase=pkey
        tkey=index,'t',rel,axis,phrase
        if kind=='p' and tkey in printed:
            table=printed[tkey]
            shorter,longer=(paragraph,table) if len(paragraph)<=len(table) else (table,paragraph)
            shorter.difference_update(longer)
    for key,listing in sorted(printed.items()):
        items=listing|witnesses[key]
        if not items:
            continue
        index,kind,rel,axis,phrase=key
        anchor=sources.blocks[index]
        segment_calculations=calculations.get((day,*key),{})
        names='、'.join(sorted({field_text(f) for f in listing}|aggregations[key]))
        listed=f'附注表列{names}。' if names else ''
        definition='；'.join(sorted({column_definition(f) for f in items}))
        calculated='按附注自身口径暂算，'+'、'.join(sorted(segment_calculations))+'。' if segment_calculations else ''
        text=(('本表分项期间说明。' if kind=='t' else '本段附注数据的期间说明。')+
              f'合并财务报表项目附注列明{definition}，与封面列示的截至{day}报告期间存在差异。'
              f'{listed}{calculated}上述附注数据在目标报告期的归属仍待核实。')
        refs={sources.para(index)}|set().union(*(set(f.refs) for f in items))
        loc=f'docx/p/{index}'
        siblings=[op['new'] for op in builder.operations if op['location']==loc and op['kind']=='insert_after']
        existing=attached_disclosure(sources,siblings,anchor,text)
        at=existing or anchor
        builder.add('unchanged' if existing else 'ready','referenced_note_conflict',f'docx/p/{at["index"]}',
                    at['text'],REASON,refs=sorted(refs|{sources.para(at['index'])}),rules=rules,new=text,op='insert_after',
                    extra=dict(row_label=f'{kind}/{rel}/{axis}/{phrase}',period=day,disclosed_gap=True,gap_summary=text))
