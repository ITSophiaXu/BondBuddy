"""Disclose the latest actual pre-issue basis beside an explicitly dated historical simulation."""
import re
from collections import defaultdict
from decimal import Decimal
from zipfile import ZipFile
from openpyxl import load_workbook
from .direct_component_note import AmbiguousNote, NUMBERED, require
from .direct_financial_ratio_schedules import SOLVENCY, evaluate, row_label
from .direct_income_formulas import read_fact
from .direct_narrative_series import agrees, OTHER_COMPANY, THIRD_PARTY
from .direct_obligations_narrative import BALANCE_TOTALS, TARGET, dated
from .direct_source_facts import FOREIGN, UNIT, UNIT_SCALE, amount, checked_path, compact, periods, scopes

KIND='issuance_pre_issue_basis'
ACCOUNTS={**BALANCE_TOTALS,'资产合计':'资产总计','资产总计':'资产总计','负债合计':'负债合计',
          '所有者权益合计':'所有者权益合计',**{v:v for v in BALANCE_TOTALS.values()}}
ALIASES={'债券发行前':'前','发行前':'前','债券发行后':'后','发行后':'后','模拟变动额':'差','变动额':'差'}
CAPTION=re.compile(r'^(?:表\d+(?:[-.]\d+)*[:、.]?)?(?:发行人|公司|本公司|本集团)?(?:合并|母公司)(?:口径)?资产负债表(?:结构)?(?:变动|变化)(?:情况)?(?:表)?$')
BAD_BASIS=re.compile(r'备考|非实际|预算(?:数|口径)|预测(?:数|口径)|非(?:合并|母公司)|不(?:按|以|含|包括)|仅(?:含|包括)')
TABLE_REF=re.compile(r'本表|此表|该表|上(?:一张|一个|一|述)?表|前表|下(?:一张|一个|一|述)?表|后表')
NOTE_START=re.compile(r'^(?:(?:表注|注释|备注|附注|注|说明|口径|单位)\d*[:、.]|(?:债券)?发行(?:前后|前|后)(?:的)?(?:财务)?(?:数据|数|余额|口径))')
NONACTUAL=re.compile(r'预计|预测|假设|模拟|调整后|预算|计划数|估算|测算数')
NUMBER=r'([-−]?(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?)'
MOVE=re.compile(r'(流动比率|资产负债率)(?:预计)?将?由'+NUMBER+r'([%倍]?)(?:增加|提高|提升|上升|下降|降低|减少|调整|变动)?(?:至|为)'+NUMBER+r'([%倍]?)(?![.\d]|,\d)')
GAP='本期募集资金净额、发行费用处理及实际用途待核实，发行后数和模拟变动额待测算。'
SUPPLIED='发行后数和模拟变动额须结合本次提供的材料，按本期募集资金净额、发行费用处理和实际用途测算。'
AFFIRMATIVE=re.compile(r'^(?:[-*]|适用规则:|规则:)?发行后模拟(?:应当|应|必须|须)?(?:使用|采用|依据|基于)'
                       r'最新财务基准[、,和及与]+本期(?:募集资金)?净额[、,和及与]+(?:真实|实际)用途(?=$|[,。;])')
DISABLED=re.compile(r'(?:禁止|不得|不能|不应|不允许|无需|不得再|暂缓|停止|废止|不适用)[^，,。;；]{0,40}发行后模拟|'
                    r'发行后模拟(?:规则|要求|方案|测算)?(?:已|将|暂|一律)?(?:禁止|不得|不应|无需|不使用|不采用|停用|废止|不适用)')
TERMS=re.compile(r'本[期次](?:公司)?债券.{0,30}(?:募集资金(?:净额|用途)|发行费用|实际用途|使用计划|条款确认)|'
                 r'(?:本[期次]发行|拟发行债券).{0,16}(?:净额|费用|用途)|募集资金净额|募集资金使用计划')
LIST_PREFIX=re.compile(r'^\s*(?:[0-9０-９]+[、.．]|[（(][0-9０-９]+[）)])\s*')

def applicable_rules(knowledge):
    instructions=[]
    for rule in knowledge:
        clauses=[compact(s) for s in re.split(r'[。；;\n]',rule['text'])]
        if any(DISABLED.search(s) for s in clauses):
            return []
        if any(AFFIRMATIVE.match(s) for s in clauses):
            instructions.append(rule)
    return instructions

def transaction_materials(sources):
    """Unclassified locked inputs keep the wording neutral; a keyword never supplies deal terms."""
    for i,m in enumerate(sources.data['materials']):
        rel=m['path']
        if rel==sources.base: continue
        meta='input.json#materials/'+str(i)
        if m.get('role') not in ('audit','financial','interimFinancial','notes') or not rel.lower().endswith(('.docx','.xlsx')):
            return [meta]
        if rel.lower().endswith('.docx'):
            blocks=next((v for path,v in sources.notes if path==rel),None)
            if blocks is None: return [meta]
            for block in blocks:
                if 'rows' in block:
                    for r,row in enumerate(block['rows']):
                        for c,cell in enumerate(row):
                            if TERMS.search(compact(cell)):
                                coord=block['source_coords'][r][c]
                                return [meta] if coord is None else [meta,f'{rel}#docx/t/{block["index"]}/{r}/{coord}']
                elif TERMS.search(compact(block['text'])):
                    return [meta,f'{rel}#docx/p/{block["index"]}']
        else:
            from urllib.parse import quote
            wb=load_workbook(checked_path(sources.root,rel,m['sha256']),read_only=True,data_only=True)
            try:
                for sheet in wb:
                    for row in sheet:
                        for cell in row:
                            if isinstance(cell.value,str) and TERMS.search(compact(cell.value)):
                                return [meta,rel+'#xlsx/'+quote(sheet.title,safe='')+'/'+cell.coordinate]
            finally:
                wb.close()
    return []

def nearby(blocks,pos):
    group=[]
    for b in reversed(blocks[:pos]):
        if 'rows' in b: break
        if b.get('text','').strip(): group.append(b)
        if b.get('heading_level') is not None: break
    return group[::-1]

def basis_note(line):
    line=NUMBERED.sub('',line,count=1)
    return NOTE_START.match(line) or TABLE_REF.match(line)

def conflicting_note(line,side,issuer,scope,old,unit):
    """Bind the note to its table and column before comparing entity, dates and accounting basis."""
    from .direct_note_table_declarations import PRINTED_UNIT
    from .direct_note_schedule_rollforward import header_basis_safe
    attached=True
    before_column=True
    for clause in re.split(r'[,;。]|(?:而|但|且)(?=(?:债券)?发行)',line.replace(issuer,'发行人')):
        table=TABLE_REF.search(clause)
        if table:
            ref=table.group()
            adjacent=('after' if ref.startswith(('上','前')) else 'before' if ref.startswith(('下','后')) else side)
            attached=side==adjacent
            before_column=True
        if not attached: continue
        if '发行前' in clause:
            before_column=True
        elif '发行后' in clause or '模拟变动额' in clause:
            before_column=False
        if before_column and (NONACTUAL.search(clause) or BAD_BASIS.search(clause) or FOREIGN.search(clause)
                or THIRD_PARTY.search(clause) or OTHER_COMPANY.search(clause) or scopes(clause)-{scope}
                or not header_basis_safe([[clause]],issuer,scope,unit)
                or any(declared!=unit for declared in [*UNIT.findall(clause),*PRINTED_UNIT.findall(clause)])
                or any(day!=old or kind!='point' for day,kind,_ in periods(clause))):
            return True
    return False

def fixed_basis(sources,table,context):
    rows=table['rows']
    head=[compact(x) for x in rows[0]]
    if len(head)!=4 or head[0] not in ('项目','科目','指标') or sorted(ALIASES.get(x,'') for x in head[1:])!=['前','后','差']:
        return
    cols={ALIASES[x]:i for i,x in enumerate(head) if i}
    if not table.get('simple') or any(len(row)!=4 for row in rows): return
    lines=[(b,compact(b['text']).replace(sources.issuer,'发行人')) for b in context]
    captions=[(b,s) for b,s in lines if CAPTION.fullmatch(s)]
    basis=[(b,s) for b,s in lines if not basis_note(s) and '基准日' in s and ('模拟' in s or '调整' in s or '测算' in s)]
    if len(captions)!=1 or len(basis)!=1: return
    btext=basis[0][1]
    declared=[day for day,kind,_ in periods(btext) if kind=='point']
    scope=scopes(captions[0][1])
    if len(declared)!=1 or len(scope)!=1: return
    scope=next(iter(scope));old=declared[0]
    all_units={u for _,s in lines if re.fullmatch(r'(?:金额)?单位:.+',s) for u in UNIT.findall(s)}
    if len(all_units)!=1: return
    unit=next(iter(all_units))
    for _,line in lines:
        if basis_note(line):
            if conflicting_note(line,'before',sources.issuer,scope,old,unit): return
            continue
        if ('基准日' in line or '计入' in line and '资产负债表' in line) and any(
                d!=old or kind!='point' for d,kind,_ in periods(line)):
            return
    target=sources.series.pairs.get((scope,old))
    if not target or target<=old: return
    section=table.get('entity_section')
    if section and section['name']!=sources.issuer: return
    if not any('发行' in s and ('假设' in s or '模拟' in s) for b,s in lines): return
    # Historical scenario assumptions may mention the planned transaction, but
    # another reporting entity or an expressly forecast pre-issue basis is distinct.
    if any(THIRD_PARTY.search(s) or FOREIGN.search(s) or BAD_BASIS.search(s) or OTHER_COMPANY.search(s)
           or scopes(s)-{scope} for b,s in lines if not basis_note(s)): return
    return scope,old,target,unit,cols

def field_value(sources,label,scope,day,current,refs):
    if label in SOLVENCY:
        value,proof=evaluate(sources,label,SOLVENCY[label][0],scope,day,current)
        refs.update(proof)
        return value
    key=ACCOUNTS[label]
    if key=='所有者权益合计' and current:
        value,proof=evaluate(sources,'所有者权益','',scope,day,True)
        refs.update(proof)
        return value
    return read_fact(sources,key,scope,day,day,current,refs,topic='balance')[0]

def row_fields(sources,t,scope,old,end,unit,cols,ratio_items):
    from .direct_obligations import shown
    fields=[]; missing=[]; seen=set()
    for r,row in enumerate(t['rows'][1:],1):
        label,u=row_label(row[0]); sample=compact(row[cols['前']])
        if not label or label in seen: return [],[]
        seen.add(label)
        if label not in ACCOUNTS and label not in SOLVENCY:
            missing.append(label); continue
        money=label in ACCOUNTS
        scale=unit if money and not u else u
        expected_unit='%' if label=='资产负债率' else '倍'
        if money and scale not in UNIT_SCALE or not money and scale not in (None,expected_unit):
            missing.append(label); continue
        number=sample.rstrip('%倍')
        if amount(number) is None or money and number!=sample:
            missing.append(label); continue
        refs={sources.cell(t,r,0),sources.cell(t,r,cols['前']),sources.cell(t,0,cols['前'])}
        try:
            v=field_value(sources,label,scope,old,False,refs)
            factor=UNIT_SCALE[scale] if money else Decimal(1)
            require(agrees(v/factor,number))
            new=field_value(sources,label,scope,end,True,refs)
            text=shown({'value':str(new/factor),'unit':'元'},'元',number)
            require(text is not None)
            if label in SOLVENCY:
                # The issuer's separate, dated ratio schedule binds the published
                # definition to its reporting scope and both historical operands.
                ratios=[o for o in ratio_items if (o['ratio_schedule']['label'],o['ratio_schedule']['scope'],
                        o['ratio_schedule']['before'],o['ratio_schedule']['period'])==(label,scope,old,end)]
                require(ratios and all(agrees(v,compact(o['old']).rstrip('%倍')) and
                        agrees(new,compact(o['expected']).rstrip('%倍')) for o in ratios))
                refs.update(e for o in ratios for e in o['evidence'])
        except AmbiguousNote:
            missing.append(label); continue
        fields.append(dict(label=label,value=text,unit=scale if money else expected_unit,
                           before=number,after=compact(row[cols['后']]).rstrip('%倍'),evidence=sorted(refs)))
    return fields,missing

def body_anchor(blocks,pos,context,issuer):
    lead=next((b for b in reversed(context) if b.get('heading_level') is None and
               re.search(r'(?:影响|变动|变化)(?:情况)?如下表',compact(b['text']))),None)
    if lead: return lead
    for b in blocks[pos+1:]:
        if 'rows' in b or b.get('heading_level') is not None: break
        if not b.get('text','').strip(): continue
        s=compact(b['text']).replace(issuer,'发行人')
        if not b.get('toc_entry') and re.search(r'(?:本期|本次)债券.{0,12}发行',s) and not THIRD_PARTY.search(s):
            return b
        break
    # Some documents end this section at the table. Insert beside the explicit
    # basis within the scenario, and identify the assumptions that follow by date.
    return next((b for b in context if b.get('heading_level') is None and '基准日' in b['text']),None)

def current_basis_statements(context,scope,old,end):
    """Distinguish a supported financial cutoff from the terms of a historical scenario at its source."""
    updates={}
    report='合并' if scope=='consolidated' else '母公司'
    for block in context:
        original=block['text']
        text=compact(original)
        if (block.get('heading_level') is not None or block.get('toc_entry') or basis_note(text)
                or re.search('历史|原(?:测算|模拟|假设)|前次|示例|以前年度',text)
                or [(day,kind) for day,kind,_ in periods(text)]!=[(old,'point')]):
            continue
        if '基准日' in text and re.search('模拟|测算|调整',text):
            qualifier=f'本次测算的发行前财务基准日为{dated(end,"point")}，采用发行人{report}报表。'
        elif ('募集资金' in text and '计入' in text and '资产负债表' in text
              and re.search('假设|假定|模拟|测算',text)):
            qualifier=f'本次测算的发行前资产负债表取自{dated(end,"point")}的{report}报表。'
        else:
            continue
        prefix=LIST_PREFIX.match(original)
        i=prefix.end() if prefix else 0
        updates[f'docx/p/{block["index"]}']=original[:i]+qualifier+'原测算采用以下假设。'+original[i:]
    return updates

def appendable(sources,table):
    from .direct_protection import DOCUMENT, _fit, q, xml
    from .direct_protection_plan import normal_table
    with ZipFile(sources.root/sources.base) as z:
        body=xml(z.read(DOCUMENT)).find(q('body'))
    try:
        _,grid=normal_table(body[table['index']])
        widths=[int(c.get(q('w'))) for c in grid]
        _fit([*widths,widths[-1]],sum(widths))
    except (ValueError,TypeError):
        return False
    return True

def bound_link(text,scope,old,field,issuer):
    raw=compact(text).replace(issuer,'发行人')
    if ('发行' not in raw or '募集资金' not in raw or '发行人' not in raw or THIRD_PARTY.search(raw)
            or OTHER_COMPANY.search(raw) or BAD_BASIS.search(raw) or FOREIGN.search(raw) or scopes(raw)!={scope}):
        return False
    if [(d,k) for d,k,_ in periods(raw)]!=[(old,'point')]: return False
    matches=list(MOVE.finditer(raw))
    if len(matches)!=1: return False
    m=matches[0]
    return (m[1]==field['label'] and amount(m[2])==amount(field['before']) and amount(m[4])==amount(field['after'])
            and all(u in ('',field['unit']) for u in (m[3],m[5])))

def bind(builder,blocks):
    rules=applicable_rules(builder.knowledge)
    if not rules: return
    sources=builder.facts.component_shares
    ratio_items=[o for o in builder.obligations if o['kind']=='table_cell' and o['reason']=='financial_ratio_schedule'
                 and isinstance(o.get('ratio_schedule'),dict) and o.get('expected') and
                 not o['ratio_schedule'].get('unverified') and not o.get('disclosed_gap')]
    scenarios=[];links=defaultdict(list);transaction_refs=None
    for pos,t in enumerate(blocks):
        if 'rows' not in t or not t['rows']: continue
        # The column roles constrain which historical tables can trigger this rule.
        if not any(compact(v) in ('债券发行前','发行前') for v in t['rows'][0]): continue
        context=nearby(blocks,pos)
        basis=fixed_basis(sources,t,context)
        if not basis: continue
        scope,old,end,unit,cols=basis
        notes=[]
        for b in blocks[pos+1:]:
            if 'rows' in b or b.get('heading_level') is not None: break
            line=compact(b['text'])
            if not line: continue
            if not basis_note(line): break
            notes.append(b)
        if any(conflicting_note(compact(b['text']),'after',sources.issuer,scope,old,unit) for b in notes):
            continue
        fields,missing=row_fields(sources,t,*basis,ratio_items)
        anchor=body_anchor(blocks,pos,context,sources.issuer)
        if not fields or not anchor: continue
        if transaction_refs is None: transaction_refs=transaction_materials(sources)
        transaction_message=SUPPLIED if transaction_refs else GAP
        canon={f'docx/t/{t["index"]}/{r}/{c}':cell for r,row in enumerate(t['rows']) for c,cell in enumerate(row)}
        canon.update({f'docx/p/{b["index"]}':b['text'] for b in [*context,*notes]})
        refs={TARGET,*transaction_refs,*(sources.base+'#'+k for k in canon)}
        statements=current_basis_statements(context,scope,old,end)
        state=dict(scope=scope,old_period=old,period=end,fields=fields,missing=missing,historical=canon,statements=statements,
                   transaction_material_refs=transaction_refs)
        proof=sorted(refs|{e for f in fields for e in f['evidence']})
        for loc,updated in statements.items():
            old_text=canon[loc]
            builder.add('ready',KIND,loc,old_text,'current_issuance_assumption_basis',refs=proof,rules=rules,
                        new=updated,extra=dict(issuance_basis=state))
            builder.operations[-1].update(host_authorized=True,field_binding=dict(kind=KIND,old=old_text,new=updated))
        sname='合并' if scope=='consolidated' else '母公司'
        if appendable(sources,t):
            title=dated(end,'point')+sname+'报表发行前实际数'
            field_values={f['label']:f['value'] for f in fields}
            values=[title,*(field_values.get(row_label(row[0])[0],'待核实') for row in t['rows'][1:])]
            last=len(t['rows'][0])-1
            loc=f'docx/t/{t["index"]}/0/{last}'
            state={**state,'column':loc,'column_cells':values}
            builder.add('ready',KIND,loc,t['rows'][0][last],'dated_actual_pre_issue_column',refs=proof,rules=rules,
                        new=title,op='insert_column',extra=dict(issuance_basis=state))
            builder.operations[-1].update(host_authorized=True,cells=values,position='after')
            message=(f'原表的发行前、发行后及模拟变动额均以{dated(old,"point")}为基准。'
                     f'最右列逐项列示{dated(end,"point")}{sname}报表的发行前实际数。'+transaction_message)
        else:
            current='、'.join(f["label"]+'为'+f["value"]+f["unit"] for f in fields)
            additional='，其中'+ '、'.join(missing)+'的发行前数待核实' if missing else ''
            message=(f'原发行情景的财务基准日为{dated(old,"point")}。按{dated(end,"point")}{sname}报表，'
                     f'发行前{current}{additional}。'+transaction_message)
        scenarios.append((anchor,state,refs,message))
        for field in fields:
            if field['label'] not in SOLVENCY: continue
            for b in blocks:
                if ('text' in b and not b.get('toc_entry') and b.get('entity_section',{}).get('name',sources.issuer)==sources.issuer
                        and bound_link(b['text'],scope,old,field,sources.issuer)):
                    msg=(f'上述发行前后变化沿用{dated(old,"point")}的原情景。按{dated(end,"point")}{sname}报表，'
                         f'发行前{field["label"]}为{field["value"]}{field["unit"]}。'+transaction_message)
                    links[b['index']].append((b,{**state,'fields':[field],'missing':[]},refs,msg))
    items=[*scenarios,*(v[0] for v in links.values() if len(v)==1)]
    shared=defaultdict(int)
    for anchor,state,refs,message in items: shared[anchor['index']]+=1
    for anchor,state,refs,message in items:
        if shared[anchor['index']]!=1: continue
        loc='docx/p/'+str(anchor['index'])
        proof=sorted(refs|{e for f in state['fields'] for e in f['evidence']}|{sources.base+'#'+loc})
        builder.add('ready',KIND,loc,anchor['text'],'latest_actual_before_issuance',refs=proof,rules=rules,
                    new=message,op='insert_after',extra=dict(issuance_basis=state,disclosed_gap=not state['transaction_material_refs']))

def verifies(physical,stored,op,actual,old_reader,reader):
    state=physical['issuance_basis']
    loc=physical['location']
    rewritten=state.get('statements',{})
    if not (op and physical['id']==stored['id']==op.get('obligation_id') and
                physical.get('disclosed_gap')==stored.get('disclosed_gap') and
                physical['location']==stored['location']==op.get('location') and
                physical['old']==stored['old']==op.get('old')==old_reader.read(loc) and
                reader.read(loc)==rewritten.get(loc,physical['old']) and
                physical['expected']==stored.get('expected')==op.get('new') and state==stored.get('issuance_basis') and
                set(physical['evidence'])==set(stored.get('evidence',()))==set(op.get('evidence',())) and
                all(old_reader.read(k)==v and reader.read(k)==rewritten.get(k,v) for k,v in state['historical'].items())):
        return False
    if physical['reason']=='current_issuance_assumption_basis':
        return (op.get('kind')=='replace' and op.get('host_authorized') is True
                and actual==rewritten.get(loc)==op['new']
                and op.get('field_binding')==dict(kind=KIND,old=physical['old'],new=actual))
    if loc==state.get('column'):
        return (op.get('kind')=='insert_column' and op.get('host_authorized') is True and op.get('position')=='after'
                and actual==op.get('cells')==state['column_cells'] and actual[0]==op['new'])
    return op.get('kind')=='insert_after' and physical['expected']==actual
