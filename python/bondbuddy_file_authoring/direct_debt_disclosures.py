"""Map independently reconciled borrowing disclosures to each baseline occurrence."""
import re
from collections import defaultdict
from decimal import Decimal

from .direct_debt_disclosures_source import DATES, field_map, loan_index
from . import direct_debt_component_periods as component_periods
from .direct_source_facts import UNIT, UNIT_SCALE, amount, checked_path, compact, periods, word_content

TERM_NOTE='本表借款期限说明。'
BALANCE_NOTE='本表借款余额期间说明。'


def _controls(builder, cutoff):
    results=defaultdict(list)
    for f in builder.facts.by_source.values():
        if ('.xlsx#' in f['source'].lower() and f['scope']=='consolidated' and f['topic']=='balance' and
                f['issuer']==builder.facts.issuer and f['period']==cutoff and f['period_kind']=='point'
                and f['unique_column'] and f['unit'] in UNIT_SCALE):
            results[f['key']].append((Decimal(f['value'])*UNIT_SCALE[f['unit']],f['source']))
    return {k:(v[0][0],[ref for _,ref in v]) for k,v in results.items() if len({n for n,_ in v})==1}


def _grid_loc(b,r,c):
    cs=b['coords'][r]
    return f'docx/t/{b["index"]}/{r}/{cs[c]}' if c<len(cs) and cs[c] is not None else None


def _dates(value):
    return [tuple(map(int,re.findall(r'\d+',v))) for v in DATES.findall(compact(value))]


def _contract_id(value):
    number=compact(value)
    if (re.fullmatch(r'(?=.{2,80}$)(?=.*\d)[\w()./#-]+',number)
            and not re.search('待核|待补|未知|未提供|示例|不适用',number)):
        return number


def _match(row, pools):
    name,lender=compact(row.get('borrower')),compact(row.get('lender'))
    both=[c for c in pools if name==c['borrower'] and lender==c['lender']]
    number=_contract_id(row.get('contract_id'))
    if number:
        identified=[c for c in both if _contract_id(c.get('contract_id'))==number]
        if identified:
            return identified[0] if len(identified)==1 else None
        both=[c for c in both if not _contract_id(c.get('contract_id'))]
    target=_dates(row.get('term') or (row.get('start','')+'-'+row.get('end','')))
    complete=[c for c in both if target and target==_dates(c.get('term',''))]
    if len(complete)==1:return complete[0]
    opts=[c for c in both if target and set(target).intersection(_dates(c.get('term','')))]
    if len(opts)==1:return opts[0]
    if len(both)==1:
        # A repaid facility and its replacement can share a borrower and
        # lender. Conflicting complete tenors are not a contract identity.
        if target and _dates(both[0].get('term','')):return None
        if target and tuple(map(int,row['cutoff'].split('-')))>max(target):return None
        return both[0]
    # A branch name may change between reports. A complete matching borrower,
    # term, principal and commercial bank identity must all independently agree.
    if not both and len(target)>=2:
        bank=lambda s:re.split(r'股份有限公司|银行',s,maxsplit=1)[0]
        opts=[c for c in pools if c['borrower']==name and target==_dates(c.get('term',''))
              and (not number or _contract_id(c.get('contract_id')) in (None,number))
              and len(bank(lender))>=3 and bank(lender)==bank(c['lender'])
              and c['gross']==row.get('old_yuan')]
        if len(opts)==1:return opts[0]
    return None


def _shown(value, unit, sample):
    from .direct_obligations import shown
    sample=str(sample)
    rendered=shown({'value':str(value),'unit':'元'},unit,sample.strip())
    if amount(sample) is not None and amount(sample)==amount(rendered):return sample
    return re.match(r'^\s*',sample)[0]+rendered+re.search(r'\s*$',sample)[0]


def _emit(builder, kind, loc, old, new, refs, reason, **extra):
    if not loc:return
    if not refs:return
    existing=[item for item in builder.obligations if item['location']==loc and item['kind'] not in
              ('missing_row','debt_missing_row') and kind!='debt_missing_row' and
              not (kind=='debt_caption' and item['kind']=='referenced_note_conflict')]
    if existing:
        # A more specific independently reconciled value supersedes a generic
        # pending/review item. Two disagreeing ready values need investigation.
        if any(i['status']=='ready' and i.get('expected')!=new for i in existing):
            if kind!='debt_overall' and reason not in ('issuer_debt_perimeter_unverified', component_periods.REASON):
                builder.limits.append(dict(location=loc,reason='debt_conflicting_verified_edit'))
                return
            # A row in the interest-bearing schedule can exclude accrued
            # interest even when its label is identical to the balance sheet.
            # _overall verifies coverage and reconciliation to the independently
            # derived total before granting this narrower measurement basis.
            if reason in ('issuer_debt_perimeter_unverified', component_periods.REASON):
                builder.limits.append(dict(location=loc,reason='generic_debt_value_superseded',
                                           qualification=reason,evidence=refs))
            else:
                builder.limits.append(dict(location=loc,reason='interest_bearing_principal_reconciled',evidence=refs))
        ids={i['id'] for i in existing}
        builder.groups[:]=[g for g in builder.groups if g['id'] not in ids]
        builder.operations[:]=[o for o in builder.operations if o['obligation_id'] not in ids]
        builder.obligations[:]=[i for i in builder.obligations if i['id'] not in ids]
    op=extra.pop('op','replace')
    builder.add('unchanged' if old==new and op=='replace' else 'ready',kind,loc,old,reason,
                refs=refs,new=new,op=op,extra=extra)
    if kind=='debt_contract_field' and reason=='lender' and old!=new:
        builder.operations[-1].update(host_authorized=True,field_binding={'kind':'legal_entity','old':old,'new':new})


def _tables(blocks, old, target=None, issuer=None):
    from .direct_financing_portfolio import published_paragraph
    tables=[]
    ctx=[]
    names={}
    for b in blocks:
        if 'text' in b:
            if b['text'].strip() and not b['text'].startswith((TERM_NOTE,BALANCE_NOTE)) and not published_paragraph(b['text']):
                ctx.append((b['index'],b['text']))
            continue
        recent=ctx[-6:];ctx=[]
        caption=next(((i,s) for i,s in reversed(recent) if re.search('借款|贷款|有息[债负]|债券|融资工具',s)),(0,''))
        money=next((UNIT.search(compact(s))[1] for _,s in reversed(recent) if UNIT.search(compact(s))),None)
        if not b['rows']:continue
        head=b['rows'][0]
        if '债券名称' in head or '债券简称' in head:
            category=next((v for v in ('企业债券','公司债券','债务融资工具') if v in caption[1]
                           and sum(x in caption[1] for x in ('企业债券','公司债券','债务融资工具'))==1),None)
            if category:
                c=next(i for i,v in enumerate(head) if v in ('债券名称','债券简称'))
                for r,row in enumerate(b['rows'][1:],1):
                    if c<len(row) and _grid_loc(b,r,c):
                        names[compact(row[c])]=(category,_grid_loc(b,r,c))
        if not money or not recent:continue
        visible=' '.join(s for _,s in recent)
        if re.search('担保人(?:的)?(?:银行|有息|短期|长期)|母公司(?:口径|本部)|本部口径',visible):continue
        kind=next((k for label,k in [('银行贷款','bank'),('银行借款','bank'),('长期借款','long'),('短期借款','short'),
                                      ('有息负债','interest'),('有息债务','interest')] if label in caption[1]),None)
        fields=field_map(head)
        if kind in ('bank','long','short') and not {'borrower','lender','gross'}<=fields.keys():continue
        if issuer and kind in ('bank','long','short'):
            from .direct_note_schedule_rollforward import header_basis_safe
            owner=(b.get('entity_section') or {}).get('name')
            local=[[body] for i,body in recent if i>=caption[0]]
            if owner not in (None,issuer) or not header_basis_safe([*local,head],issuer,'consolidated',money):
                continue
        if kind=='interest' and not any('占有息' in compact(v) for row in b['rows'][:3] for v in row):
            if any('一年以内' in compact(v) for v in head):kind='tenor'
            elif any(r and compact(r[0])=='长期应付款中有息债务' for r in b['rows']):kind='overall'
            else:continue
        stamps=[s for _,s in recent]+[str(v) for v in head]
        dates={p[0] for stamp in stamps for p in periods(stamp)}
        if kind and (old in dates or kind=='tenor' and target in dates) and '担保人' not in caption[1]:
            tables.append((b,kind,money,fields,recent))
    return tables,names


def _one(index,section,key):
    v=index['line_items'].get((section,key),[])
    return (v[0][0],[r for _,r in v]) if len({n for n,_ in v})==1 else None


def _totals(index,control,names,baseline):
    out={}
    verified=index['verified']
    if not all(verified.values()):return out
    one='一年内到期的非流动负债'
    current=_one(index,one,'合计')
    current_ok=(current and one in control and abs(current[0]-control[one][0])<Decimal('0.01'))
    current_loan=_one(index,one,'一年内到期的长期借款') if current_ok else None
    gross=sum(c['gross'] for c in index['long'])
    long_refs=[r for c in index['long'] for r in c['evidence']]+index['controls']['long']
    if current_loan:
        exact=control['长期借款'][0]+current_loan[0]
        if abs(exact-gross)>max(c['gross_quantum'] for c in index['long'])/2:return out
        gross=exact;long_refs+=current_loan[1]+control[one][1]
        out['bank_current']=(control['短期借款'][0]+current_loan[0],control['短期借款'][1]+long_refs)
    out['long']=(gross,long_refs)
    out['short']=control['短期借款']
    out['bank']=(gross+out['short'][0],long_refs+index['controls']['short'])
    leases=index['lease_members']
    due=_one(index,one,'一年内到期的长期应付款-应付融资租赁款')
    net=_one(index,'长期应付款','长期应付款')
    special=_one(index,'长期应付款','专项应付款')
    if (current_ok and leases and due and net and '长期应付款' in control and
            abs(sum(n for n,_ in leases)-net[0])<Decimal('0.01') and special and
            abs(net[0]+special[0]-control['长期应付款'][0])<Decimal('0.01')):
        out['lease']=(net[0]+due[0],net[1]+due[1]+[r for _,r in leases]+control['长期应付款'][1]+control[one][1])
        out['lease_net']=net
        out['lease_current']=due
    bonds=index['bonds']
    due=_one(index,one,'一年内到期的应付债券')
    if (current_ok and bonds and due and '应付债券' in control and
            abs(sum(x[1] for x in bonds)-control['应付债券'][0])<Decimal('0.01') and
            abs(sum(x[2] for x in bonds)-due[0])<Decimal('0.01')):
        refs=control['应付债券'][1]+due[1]+[r for x in bonds for r in x[3]]
        out['bonds']=(sum(x[1]+x[2] for x in bonds),refs)
        out['bonds_current']=due
        classified=defaultdict(Decimal)
        for name,net_value,current_value,_ in bonds:
            if net_value+current_value==0:continue
            if name in names:
                candidate,loc=names[name];refs.append(baseline+'#'+loc)
            elif re.search(r'(?:PPN|MTN|SCP|CP|ABN)\d+',name,re.I):candidate='债务融资工具'
            elif '公司债券' in name:candidate='公司债券'
            else:break
            classified[candidate]+=net_value+current_value
        else:
            for category,value in classified.items():out[category]=(value,refs)
    if {'bank_current','bonds_current','lease_current'}<=out.keys():
        parts=[out[k] for k in ('bank_current','bonds_current','lease_current')]
        out['current']=(sum(n for n,_ in parts),[r for _,refs in parts for r in refs])
        due_principal=out['current'][0]-control['短期借款'][0]
        interest_payable=_one(index,one,'应付利息') or (Decimal(0),[])
        if current_ok and due_principal+interest_payable[0]==current[0]:
            out['current_noncurrent']=(due_principal,out['current'][1]+interest_payable[1]+current[1])
    return out


def _overall(builder,table,totals,control,old,cutoff):
    from .direct_obligations import percentage,relabel
    from .direct_debt_perimeter import disclose_table_gap
    b,kind,unit,_,ctx=table
    rows=b['rows']
    if len(rows)<3 or 'interest' not in totals:return
    cols=[c for c,v in enumerate(rows[0]) if old in {p[0] for p in periods(v)}]
    c=next((x for x in cols if x<len(rows[1]) and compact(rows[1][x]) in ('金额','余额')),None)
    share=next((x for x in cols if x<len(rows[1]) and '占比' in compact(rows[1][x])),None)
    values={'短期借款':control.get('短期借款'),'一年内到期的非流动负债':totals.get('current_noncurrent'),
            '长期借款':control.get('长期借款'),'应付债券':control.get('应付债券'),
            '长期应付款中有息债务':totals.get('lease_net'),'合计':totals['interest']}
    if c is None or share is None or not all(values.get(compact(row[0])) for row in rows[2:] if row):return
    denominator=totals['interest']
    subtotal=totals.get('known_principal_subtotals',{}).get('interest',denominator[0])
    if denominator[0]<=0 or abs(sum(v[0] for k,v in values.items() if k!='合计')-subtotal)>Decimal('0.01'):return
    from .direct_debt_perimeter import describe_residual
    describe_residual(builder,ctx,totals,'interest',unit,rows[-1][c],cutoff)
    if totals.get('component_periods'):
        component_periods.table_disclosure(builder,ctx,totals,('lease_net','current_noncurrent','interest'),unit,rows[-1][c],cutoff)
    for r,row in enumerate(rows[2:],2):
        if len(row)<=max(c,share) or not row:continue
        value,refs=values[compact(row[0])]
        complete='interest' not in totals.get('unverified_perimeter',())
        is_total=compact(row[0])=='合计'
        key={'一年内到期的非流动负债':'current_noncurrent','长期应付款中有息债务':'lease_net','合计':'interest'}.get(compact(row[0]))
        unresolved=component_periods.fields(totals,key)
        if unresolved:
            disclose_table_gap(builder,'debt_overall',_grid_loc(b,r,c),row[c],old,refs,component_periods.REASON)
        elif not complete and is_total:
            disclose_table_gap(builder,'debt_overall',_grid_loc(b,r,c),row[c],old,refs)
        else:
            _emit(builder,'debt_overall',_grid_loc(b,r,c),row[c],_shown(value,unit,row[c]),refs,'balance')
        if not is_total and (unresolved or not complete and value):
            disclose_table_gap(builder,'debt_overall',_grid_loc(b,r,share),row[share],old,refs+denominator[1],
                               component_periods.REASON if unresolved else 'issuer_debt_perimeter_unverified')
            continue
        new=percentage(value,denominator[0],row[share])
        if new:_emit(builder,'debt_overall',_grid_loc(b,r,share),row[share],new,refs+denominator[1],'share')
    _emit(builder,'debt_period',_grid_loc(b,0,c),rows[0][c],relabel(rows[0][c],old,cutoff,'point'),denominator[1],'date')
    for i,s in ctx:
        if s.strip().startswith('表') and old in [p[0] for p in periods(s)]:
            _emit(builder,'debt_caption',f'docx/p/{i}',s,relabel(s,old,cutoff,'point'),denominator[1],'bound_period')


def _term_note(builder,table,missing,old,cutoff):
    """Keep the original term visible and state exactly which current record supports the balance."""
    if not missing:
        return
    b,_,unit,fields,ctx=table
    captions=[(i,s) for i,s in ctx if re.match(r'^表\s*[\d一二三四五六七八九十]',s.strip())
              and re.search('借款|贷款',s) and old in {d for d,_,_ in periods(s)}]
    if len(captions)!=1:
        return
    i,caption=captions[0]
    base=builder.data['baseline_path']
    refs={f'{base}#docx/p/{i}',*(f'{base}#docx/p/{n}' for n,s in ctx if n>=i and UNIT.search(compact(s)))}
    descriptions=[]
    labels={'term':'借款期限','start':'起始日','end':'到期日'}
    identity_unconfirmed=False
    balance_unconfirmed=False
    for r,contract,fields_missing,controls in missing:
        row=b['rows'][r]
        pair=contract['borrower']+'向'+contract['lender']+'的借款'
        history='、'.join(labels[f]+'“'+str(row[fields[f]]).strip()+'”' for f in fields_missing)
        printed=_shown(contract['gross'],unit,row[fields['gross']]).strip()+unit
        records=[contract.get('category'), '余额'+printed]
        number=_contract_id(row[fields['contract_id']]) if 'contract_id' in fields else None
        if number and number==_contract_id(contract.get('contract_id')):
            records.append('与原表一致的合同编号“'+number+'”')
            for n in (0,r):
                loc=_grid_loc(b,n,fields['contract_id'])
                if loc:refs.add(base+'#'+loc)
        else:
            identity_unconfirmed=True
        security=contract.get('security_records',[])
        printed_security={(label,value) for label,value,_,_ in security}
        disputed=contract.get('security_disputes',[])
        if disputed:
            for label in sorted({s for s,_ in disputed}):
                records.append(label+'待核实')
            refs.update(ref for _,ref in disputed)
        elif len(printed_security)==1:
            label,value=printed_security.pop()
            records.append(label+'栏“'+value+'”')
        for _,_,value_ref,header_ref in security:
            refs.update((value_ref,header_ref))
        for f in ('start','end'):
            if contract.get(f) and _dates(contract[f]):
                records.append(labels[f]+contract[f])
        limits=contract.get('balance_period_limits',{})
        if 'gross' in limits:
            balance_unconfirmed=True
            refs.add(limits['gross'][1])
        descriptions.append(pair+'，原稿列示'+history+'，财务附注借款明细列示'+'、'.join(v for v in records if v)+'。')
        refs.update(contract['evidence'])
        refs.update(controls)
        for f in ('borrower','lender','gross',*fields_missing):
            for n in (0,r):
                loc=_grid_loc(b,n,fields[f])
                if loc:refs.add(base+'#'+loc)
    identity=('缺少对应合同编号的记录是否为同一合同、' if identity_unconfirmed else '')
    qualification=(f'附注可核对借款主体和贷款机构，缺少截至{cutoff}的逐笔对账依据，相关余额所属期仍待核实。'
                   if balance_unconfirmed else f'借款主体、贷款机构及余额可与截至{cutoff}的财务资料核对。')
    text=(TERM_NOTE+''.join(descriptions)+f'以上期限来自截至{old}的原稿。'+qualification+
          f'{identity}历史起止日期是否延续仍待核实，依据为本期借款合同、展期或续借记录。')
    sources=getattr(builder.facts,'component_shares',None)
    where=f'docx/p/{i}'
    found=None
    if sources:
        from .direct_relationship_disclosures import attached_disclosure
        siblings=[o['new'] for o in builder.operations if o['kind']=='insert_after' and o['location']==where]
        found=attached_disclosure(sources,siblings,sources.blocks[i],text)
    if found:
        where=f'docx/p/{found["index"]}'
        refs.add(base+'#'+where)
    builder.add('unchanged' if found else 'ready','referenced_note_conflict',where,found['text'] if found else caption,
                'historical_loan_term_unconfirmed',refs=sorted(refs),new=text,op='insert_after',
                extra=dict(row_label='原借款合同期限',period=cutoff,disclosed_gap=True,gap_summary=text,
                           covered_loan_fields=[[_grid_loc(b,r,fields[f]),f] for r,_,absent,_ in missing for f in absent]))


def _roster_calendar(builder,table,index,old,cutoff):
    b,kind,unit,fields,ctx=table
    contracts=index['long']+index['short'] if kind=='bank' else index[kind]
    restricted=[(c,f,limit) for c in contracts for f,limit in c.get('balance_period_limits',{}).items() if f in fields]
    if not restricted:
        return False
    captions=[(i,s) for i,s in ctx if re.match(r'^表\s*[\d一二三四五六七八九十]',s.strip())
              and re.search('借款|贷款',s) and old in {d for d,_,_ in periods(s)}]
    if len(captions)!=1:
        return True
    i,caption=captions[0]
    base=builder.data['baseline_path']
    loc=f'docx/p/{i}'
    labels={'gross':'借款余额','net':'期末净额','current':'一年内到期金额'}
    names='、'.join(labels[f] for f in labels if any(x[1]==f for x in restricted))
    definitions='、'.join(sorted({calendar[0] for _,_,calendar in restricted}))
    refs={base+'#'+loc,*(calendar[1] for _,_,calendar in restricted),*(r for c in contracts for r in c['evidence']),
          *(r for c in contracts for r in index['controls'][c['kind']])}
    for r,row in enumerate(b['rows']):
        for field in ('borrower','lender','gross','net','current','term','start','end'):
            if field in fields and (cell:=_grid_loc(b,r,fields[field])):
                refs.add(base+'#'+cell)
    sample=next((r[fields['gross']] for r in b['rows'][1:] if len(r)>fields['gross'] and amount(r[fields['gross']]) is not None),'0')
    total=_shown(sum(c['gross'] for c in contracts),unit,sample).strip()
    affected=[c for c in contracts if set(c.get('balance_period_limits',{}))&fields.keys()]
    coverage='表列各笔' if len(affected)==len(contracts) else '、'.join(dict.fromkeys(c['borrower']+'向'+c['lender'] for c in affected))+'的借款'
    text=(BALANCE_NOTE+f'原表日期为{old}。借款主体、贷款机构及附注明列的合同期限按所引合同明细列示。'
          f'附注借款余额列示金额合计{total}{unit}，其中{names}适用的附注“期末”定义为“{definitions}”。'
          f'合并报表可核对{cutoff}借款科目总额。{coverage}余额所属期仍待核实，须补充同日逐笔余额清单或对账记录。')
    sources=getattr(builder.facts,'component_shares',None)
    found=None
    if sources:
        from .direct_relationship_disclosures import attached_disclosure
        siblings=[o['new'] for o in builder.operations if o['kind']=='insert_after' and o['location']==loc]
        found=attached_disclosure(sources,siblings,sources.blocks[i],text)
    if found:
        loc=f'docx/p/{found["index"]}'
        refs.add(base+'#'+loc)
    builder.add('unchanged' if found else 'ready','referenced_note_conflict',loc,found['text'] if found else caption,
                'loan_roster_balance_period_unconfirmed',refs=sorted(refs),new=text,op='insert_after',
                extra=dict(row_label='逐笔借款余额所属期',period=cutoff,disclosed_gap=True,gap_summary=text))
    return True


def _apply_contracts(builder,table,index,totals,historical,old,cutoff,missing):
    b,kind,unit,fields,ctx=table
    if not all(index['verified'][k] for k in (('long','short') if kind=='bank' else (kind,))):
        builder.limits.append(dict(location=f'docx/table/{b["index"]}',reason='loan_control_unreconciled'))
        return False
    pools=index['long']+index['short'] if kind=='bank' else index[kind]
    used=set()
    existing=[]
    resolved={}
    for r,row in enumerate(b['rows'][1:],1):
        if any(compact(v) in ('小计','合计','总计') for v in row):continue
        values={k:str(row[c] or '') for k,c in fields.items() if c<len(row)}
        if not values.get('borrower') or not values.get('lender'):continue
        raw=amount(values.get('gross'))
        values.update(old_yuan=raw*UNIT_SCALE[unit] if raw is not None else None,cutoff=cutoff)
        key=(compact(values['borrower']),compact(values['lender']),values['old_yuan'])
        choices=pools
        if kind!='bank':historical[key].add(kind)
        elif len(historical[key])==1:choices=[c for c in pools if c['kind'] in historical[key]]
        contract=_match(values,choices)
        existing.append((r,values))
        if contract is None or id(contract) in used:
            builder.limits.append(dict(location=_grid_loc(b,r,fields['borrower']),reason='loan_contract_identity_unresolved'))
        else:
            resolved[r]=contract
            used.add(id(contract))
    absent=[c for c in pools if id(c) not in used]
    complete_grid=(b['simple'] and set(fields.values())==set(range(len(b['rows'][0]))) and
                   all(all(f=='seq' or f in c for f in fields) for c in absent))
    if not existing or len(used)!=len(existing) or absent and not complete_grid:
        for contract in absent:
            builder.limits.append(dict(location=f'docx/table/{b["index"]}',source=contract['evidence'][1],
                                       reason='loan_contract_insert_requires_review'))
        return False
    for r,row in enumerate(b['rows'][1:],1):
        values={k:str(row[c] or '') for k,c in fields.items() if c<len(row)}
        if any(compact(v) in ('小计','合计','总计') for v in row):
            for field in ('gross','net'):
                if field not in fields or field not in values:continue
                total=totals.get(kind) if field=='gross' else (sum(c['net'] for c in pools),index['controls']['long'])
                if total and amount(values[field]) is not None:
                    c=fields[field]
                    _emit(builder,'debt_table_total',_grid_loc(b,r,c),values[field],_shown(total[0],unit,values[field]),total[1],field)
            continue
        if not values.get('borrower') or not values.get('lender'):continue
        contract=resolved[r]
        refs=contract['evidence']+index['controls'][contract['kind']]
        missing_fields=[]
        for f in ('gross','net','current','term','start','end','lender'):
            if f not in fields or f not in values:continue
            c=fields[f];loc=_grid_loc(b,r,c)
            if f not in contract or f=='term' and len(_dates(contract[f]))<2:
                builder.limits.append(dict(location=loc,reason='loan_field_not_disclosed',field=f))
                if f in ('term','start','end') and _dates(values[f]):
                    missing_fields.append(f)
                continue
            if f=='lender' and contract[f]==compact(values[f]):continue
            new=_shown(contract[f],unit,values[f]) if f in ('gross','net','current') else contract[f]
            if f in ('term','start','end') and _dates(values[f])==_dates(new):new=values[f]
            _emit(builder,'debt_contract_field',loc,values[f],new,refs,f)
        if missing_fields:
            missing.append((r,contract,missing_fields,index['controls'][contract['kind']]))
    # A new row is safe only when every old contract was identified, the
    # complete current source population reconciles, and all target fields exist.
    if not absent:return True
    seqs={int(v['seq']) for _,v in existing if v.get('seq','').isdigit()}
    for contract in absent:
        source=contract['evidence'][1]
        serial=next(i for i in range(1,len(seqs)+2) if i not in seqs)
        seqs.add(serial)
        r,row=next(((r,v) for r,v in reversed(existing) if not v.get('seq','').isdigit() or int(v['seq'])<serial),existing[-1])
        cells=['']*len(fields)
        for f,c in fields.items():
            if f=='seq':cells[c]=str(serial)
            else:
                cells[c]=_shown(contract[f],unit,row.get(f,'')) if f in ('gross','net','current') else contract[f]
        _emit(builder,'debt_missing_row',_grid_loc(b,r,0),b['rows'][r][0],cells[0],
              contract['evidence']+index['controls'][contract['kind']],'new_source_contract',
              op='insert_row',cells=cells,row_label=source)
    return True


def _bucket(name):
    label=compact(name)
    if label in ('银行借款','银行贷款'):return 'bank'
    if label in ('融资租赁','融资租赁款'):return 'lease'
    if label in ('非金融企业债务融资工具','债务融资工具'):return '债务融资工具'
    if label in ('公司债券','企业债券'):return label
    if label in ('合计','总计'):return 'interest'
    return None


def _aggregate(builder,table,totals,baselines,old,cutoff,published):
    from .direct_obligations import percentage,relabel
    from .direct_debt_perimeter import qualify,disclose_table_gap
    b,_,unit,_,ctx=table
    rows=b['rows']
    header=next((i for i,r in enumerate(rows[:3]) if any('占有息' in compact(v) for v in r)),None)
    if header is None:return
    h=rows[header]
    c=next((i for i,x in enumerate(h) if compact(x) in ('余额','金额','期末余额')),None)
    share=next(i for i,x in enumerate(h) if '占有息' in compact(x))
    if c is None:return
    bucket_rows=[(_bucket(r[0]),i,r) for i,r in enumerate(rows[header+1:],header+1) if r and compact(r[0])]
    components=[k for k,_,_ in bucket_rows if k!='interest']
    if components and len(set(components))==len(components) and all(k in totals for k in components):
        totals['interest']=(sum(totals[k][0] for k in components),[ref for k in components for ref in totals[k][1]])
        qualify(totals,'interest',published)
        from .direct_debt_perimeter import describe_residual
        describe_residual(builder,ctx,totals,'interest',unit,rows[-1][c],cutoff)
    if totals.get('component_periods'):
        component_periods.table_disclosure(builder,ctx,totals,components,unit,rows[-1][c],cutoff)
    for key,r,row in bucket_rows:
        if key not in totals or c>=len(row):continue
        value,refs=totals[key]
        baselines[key]=amount(row[c])*UNIT_SCALE[unit] if amount(row[c]) is not None else None
        complete='interest' not in totals.get('unverified_perimeter',())
        unresolved=component_periods.fields(totals,key)
        if unresolved:
            disclose_table_gap(builder,'debt_composition',_grid_loc(b,r,c),row[c],old,refs,component_periods.REASON)
        elif not complete and key=='interest':
            disclose_table_gap(builder,'debt_composition',_grid_loc(b,r,c),row[c],old,refs)
        else:
            _emit(builder,'debt_composition',_grid_loc(b,r,c),row[c],_shown(value,unit,row[c]),refs,'balance')
        if 'interest' in totals and share<len(row) and amount(row[share]) is not None:
            denominator=totals['interest']
            if denominator[0]>0:
                if key!='interest' and (unresolved or not complete and value):
                    disclose_table_gap(builder,'debt_composition',_grid_loc(b,r,share),row[share],old,refs+denominator[1],
                                       component_periods.REASON if unresolved else 'issuer_debt_perimeter_unverified')
                    continue
                _emit(builder,'debt_composition',_grid_loc(b,r,share),row[share],percentage(value,denominator[0],row[share]),
                      refs+denominator[1],'share')
    if 'interest' in totals:
        for r in range(header+1):
            for i,v in enumerate(rows[r]):
                if old not in [p[0] for p in periods(v)]:continue
                loc=_grid_loc(b,r,i)
                if loc:
                    _emit(builder,'debt_period',loc,v,relabel(v,old,cutoff,'point'),totals['interest'][1],'date')
                    break


NUMBER_TEXT=r'(?:\d{1,3}(?:[,，]\d{3})+|\d+)(?:\.\d+)?'
AMOUNT_TEXT=NUMBER_TEXT+r'\s*(?:亿元|万元|千元|元)'
RATIO_TEXT=NUMBER_TEXT+r'\s*[%％]'
SERIES_JOIN=r'\s*(?:、|和|及|[,，])\s*'
PRINTED_AMOUNT=re.compile(r'('+NUMBER_TEXT+r')\s*(亿元|万元|千元|元)')
PRINTED_RATIO=re.compile(RATIO_TEXT)
DATE_TEXT=r'(?:19|20)\d{2}年(?:\d{1,2}月(?:末|\d{1,2}日)|末)|(?:19|20)\d{2}-\d{2}-\d{2}'
RELATIVE_DATE=r'(?:最近|近)(?:两|二|三|[23])年(?:及|和|又)?(?:一|1)期末|报告期末|最近一期末|本期末'
DATE_CONTEXT=re.compile(r'(?:截至|截止至|截止)?\s*(?P<stamp>'+DATE_TEXT+'|'+RELATIVE_DATE+r')\s*[,，]?\s*$')
SENTENCE=re.compile(r'[^。；;！？!?]+')
UNSAFE_BASIS=re.compile(r'预测|预估|预计|预算|计划数|假设|情景|模拟|备考|非实际|并非|不代表|仅(?:为|含|指|包括)|'
                        r'不(?:含|包括)|母公司|单体|本部|子公司|担保人|担保方|关联方|其他主体|'
                        r'(?:设备|飞机|固定资产|土地|车辆|房屋)(?:类|项下|部分|口径)?(?:融资租赁|贷款|借款|债务|余额)?')
SUBJECT_NOTE=re.compile(r'^(?:注[:：]?|说明[:：]?)?(?:上述|以上|前述|上列|该(?:余额|金额|数额|数据|指标|数量|比例)|'
                       r'该(?:银行贷款|银行借款|融资租赁|有息负债|有息债务)|本段|本项|本组|该项|口径说明|按.{1,14}口径|均(?:为|系)|数据(?:按|为))')
FORWARD_NOTE=re.compile(r'^(?:(?:注|说明|口径说明)[:：]?)?(?:以下|下列|下段|下一段|本段|本节|'
                        r'按.{1,18}口径(?:计算|列示)|本(?:表|段)所列)')


def debt_pattern(issuer):
    who=r'(?:'+re.escape(issuer)+r'|发行人|本集团|本公司|公司)'
    return re.compile(r'(?P<who>'+who+r')(?:的)?(?:合并(?:口径)?)?(?:的)?(?:于|在)?'
        r'(?:(?P<maturity>一年以?内到期的债务)(?:金额)?(?:为|达)\s*(?P<short>'+AMOUNT_TEXT+r')\s*[,，]\s*'
        r'占有息(?:债务|负债)总额的?比例为\s*(?P<short_ratio>'+RATIO_TEXT+r')|'
        r'(?P<account>银行(?:贷款|借款)|有息(?:负债|债务)|融资租赁)(?:的)?(?:余额|总额|规模)(?:分别)?'
        r'(?:为|达|共计|合计)\s*(?P<amounts>'+AMOUNT_TEXT+'(?:'+SERIES_JOIN+AMOUNT_TEXT+r')*)'
        r'(?:\s*[,，]\s*占(?:总负债|负债总额)的?比例(?:分别)?为\s*(?P<shares>'+RATIO_TEXT+'(?:'+SERIES_JOIN+RATIO_TEXT+r')*))?)')


def adverse_basis(text,issuer):
    text=compact(text).replace(issuer,'发行人')
    return bool(UNSAFE_BASIS.search(text) or re.search(r'(?:有限责任公司|有限公司|股份公司|集团公司|合伙企业)',text)
                or re.search(r'美元|港币|港元|欧元|美金|USD|EUR|HKD',text,re.I))


def original_composition(sources,tables,before):
    """Bind the physical old amount column to its own prior date and issuer."""
    from . import direct_note_schedule_rollforward as schedule
    result=defaultdict(list)
    for table,kind,unit,_,_ in tables:
        if kind!='interest' or (table.get('entity_section') or {}).get('name') not in (None,sources.issuer):continue
        rows=table['rows']
        head=next((i for i,row in enumerate(rows[:3]) if any('占有息' in compact(v) for v in row)),None)
        if head is None or not schedule.header_basis_safe(rows[:head+1],sources.issuer,'consolidated',unit):continue
        near=schedule.schedule_context(sources,table)
        if not near or any(adverse_basis(text,sources.issuer) for _,text in near):continue
        cols=[col for col,label in enumerate(rows[head]) if compact(label) in ('金额','余额','期末余额') and
              any([(v,k) for v,k,_ in periods(row[col])]==[(before,'point')] for row in rows[:head])]
        if len(cols)!=1:continue
        c=cols[0]
        for r,row in enumerate(rows[head+1:],head+1):
            key=_bucket(row[0]);v=amount(row[c])
            if not key or v is None or _grid_loc(table,r,c) is None:continue
            refs={sources.base+'#'+_grid_loc(table,r,c),sources.base+'#'+_grid_loc(table,r,0),*(sources.para(n) for n,_ in near)}
            for h in range(head+1):refs.add(schedule.reference(sources.base,table,h,c,True))
            result[key].append((v*UNIT_SCALE[unit],refs))
    return {key:(entries[0][0],set().union(*(refs for _,refs in entries))) for key,entries in result.items()
            if len({v for v,_ in entries})==1}


def assertion_basis(sources,block,sentence,claim,before):
    start,stop=sentence.span()
    text=block['text']
    if (block.get('entity_section') or {}).get('name') not in (None,sources.issuer):
        return None
    clause=text[start:claim.start()]
    date_match=DATE_CONTEXT.search(clause)
    if not date_match:
        return None
    # A prior, independently attributed amount in the same sentence does not
    # qualify the next explicitly dated issuer claim.
    prefix=clause[:date_match.start()]
    earlier=list(PRINTED_AMOUNT.finditer(prefix))
    if earlier:
        prefix=re.sub(r'^\s*[（(][^（）()]*[）)]','',prefix[earlier[-1].end():])
    if (adverse_basis(prefix,sources.issuer) or not sources.scope_refs and '合并' not in claim[0]):
        return None
    dates=periods(date_match['stamp'])
    if dates and [(d,k) for d,k,_ in dates]!=[(before,'point')]:
        return None
    for i in range(block['index']-1,-1,-1):
        prior=sources.blocks.get(i,{})
        if 'rows' in prior or prior.get('heading_level') is not None:break
        lead=compact(prior.get('text'))
        if lead:
            if FORWARD_NOTE.match(lead) and adverse_basis(lead,sources.issuer):return None
            break
    tail=text[claim.end():stop]
    new_date=re.search(r'(?:[,，]|^)(?:截至|截止至|截止)\s*(?:'+DATE_TEXT+'|'+RELATIVE_DATE+r')',tail)
    if new_date:tail=tail[:new_date.start()]
    if adverse_basis(tail,sources.issuer):
        return None
    if any(compact(v) not in ('合并','合并口径','人民币','人民币元','人民币万元','人民币亿元')
           for v in re.findall(r'[（(]([^（）()]*)[）)]',tail)):
        return None
    # Follow only explicit qualifications of this assertion. The next issuer
    # amount with its own date is an independent sentence.
    if not new_date:
        pieces=[compact(s) for s in re.split(r'[。；;！？!?]',text[stop:]) if compact(s)]
        if not pieces:
            for idx in range(block['index']+1,max(sources.blocks)+1):
                nb=sources.blocks.get(idx,{})
                if 'rows' in nb or nb.get('heading_level') is not None:break
                if compact(nb.get('text')):
                    pieces=[compact(re.split(r'[。；;！？!?]',nb['text'])[0])]
                    break
        if pieces and SUBJECT_NOTE.match(pieces[0]) and adverse_basis(pieces[0],sources.issuer):
            return None
    return (start+date_match.start('stamp'),start+date_match.end('stamp'))


def consolidated_liabilities(sources,end):
    """Bind the denominator to the issuer's dated, formal balance-sheet amount column."""
    from .direct_component_note import AmbiguousNote
    from .direct_financial_ratio_schedules import account
    if not getattr(sources,'series',None):
        return None
    evidence=set()
    try:
        value=account(sources,'负债合计','consolidated',end,end,True,evidence)
    except AmbiguousNote:
        return None
    return (value,evidence) if value>0 else None


def retire_ratio_questions(builder,loc,issuer,end,measures):
    if not measures:
        return
    ids=set()
    for item in builder.obligations:
        questions=item.get('business_questions')
        if (item['location']!=loc or item['status']!='review' or item['reason']!='narrative_business_binding_unverified' or
                item.get('scope') not in (None,'consolidated') or not questions or
                set(item.get('unbound_fields',{}))-{q['label'] for q in questions}):
            continue
        if all(q['reason']=='ratio_or_change_not_bound' and q['subject']==issuer and q['periods']==[end] and
               q.get('scope') in (None,'consolidated') and
               (q['label'],compact(q['measure']).removeprefix('发行人').removeprefix(issuer)) in measures for q in questions):
            ids.add(item['id'])
    for collection,key in ((builder.operations,'obligation_id'),(builder.obligations,'id'),
                           (builder.groups,'id'),(builder.limits,'obligation_id')):
        collection[:]=[entry for entry in collection if entry.get(key) not in ids]


def debt_narratives(builder,blocks,tables,totals,before,end,maturity_sources):
    from . import direct_debt_tenor as tenor
    from .direct_narrative_series import agrees
    from .direct_obligations import percentage,relabel
    sources=getattr(builder.facts,'component_shares',None)
    if not sources:return
    from .direct_financing_terms import lease_rosters
    lease_rosters(builder,sources,blocks,totals,before,end)
    original=original_composition(sources,tables,before)
    baselines={key:value for key,(value,_) in original.items()}
    pattern=debt_pattern(sources.issuer)
    history=sources.principal('负债合计',before,True)
    historical_total=tenor.schedule.numeric(history) if history else None
    liabilities=consolidated_liabilities(sources,end)
    for b in blocks:
        if 'text' not in b:continue
        s=b['text'];changes={};refs=set();supplements=[];covered=set();proven_ratios=set();receipts=[]
        if '融资租赁' in s:
            tenor.preserve_lease_subset(builder,b,totals,baselines,before,end)
        for sentence in SENTENCE.finditer(s):
            for claim in pattern.finditer(s,*sentence.span()):
                stamp=assertion_basis(sources,b,sentence,claim,before)
                if stamp is None:continue
                if claim['maturity']:
                    if len(maturity_sources)!=1 or not {'current','interest'}<=totals.keys():continue
                    prior,whole,anchor,proof=maturity_sources[0]
                    nref=PRINTED_AMOUNT.fullmatch(claim['short']);unit=nref[2]
                    stated_ratio=claim['short_ratio'].strip('%％ ')
                    if not any(agrees(value*100/whole,stated_ratio)
                               for value in (prior,amount(nref[1])*UNIT_SCALE[unit])):continue
                    history_text=''
                    if not agrees(prior/UNIT_SCALE[unit],nref[1]):
                        prior_table=int(anchor.rsplit('#docx/t/',1)[1].split('/')[0])
                        intervening=[sources.blocks[i] for i in range(prior_table+1,b['index']) if i in sources.blocks]
                        if prior_table>=b['index'] or any('rows' in x or compact(x.get('text')) for x in intervening):continue
                        old_table=_shown(prior,unit,nref[1])
                        total=_shown(whole,unit,nref[1])
                        # Reproduce the calculation from the two displayed inputs at their printed precision.
                        denominator_printed=amount(total)
                        if denominator_printed is None or denominator_printed<=0:continue
                        narrative_ratio=percentage(amount(nref[1]),denominator_printed,claim['short_ratio'])
                        table_ratio=percentage(amount(old_table),denominator_printed,claim['short_ratio'])
                        history_text=(f'{before}的原正文列示一年以内到期债务{nref[0]}，原有息负债期限结构表'
                                      f'列示{old_table}{unit}，两处金额不一致。以原表有息债务总额{total}{unit}为分母，'
                                      f'按正文金额复算为{narrative_ratio}，按表列金额复算为{table_ratio}，'
                                      f'正文原列占比为{claim["short_ratio"]}。请核实历史到期金额及占比口径。')
                    current,inputs=totals['current'];denominator,more=totals['interest']
                    open_axes=totals.get('unverified_perimeter',set())
                    if open_axes:
                        evidence=sorted({*inputs,*more,*proof,anchor,sources.base+f'#docx/p/{b["index"]}'})
                        fields=[]
                        if 'interest' in open_axes:fields.append('有息债务总额')
                        if 'current' in open_axes:fields.append('一年以内到期有息债务总额')
                        known=totals.get('known_principal_subtotals',{})
                        text=(f'{end}，已核实的{component_periods.LABELS["interest"]}{_shown(known.get("interest",denominator),unit,nref[1])}{unit}，'
                              f'{component_periods.LABELS["current"]}为{_shown(known.get("current",current),unit,nref[1])}{unit}。发行人合并口径'
                              f'{"、".join(fields)}及相关占比待核实。')
                        text=history_text+text
                        if component_periods.disclose(builder,b,totals,('interest','current'),unit,nref[1],end,
                                prefix=history_text,suffix=f'发行人合并口径{"、".join(fields)}及相关占比待核实。',
                                subtotal=True,evidence=evidence):
                            continue
                        builder.add('ready','debt_scope_gap',f'docx/p/{b["index"]}',s,'issuer_debt_perimeter_unverified',
                                    refs=evidence,new=text,op='insert_after',extra=dict(disclosed_gap=True,gap_summary=text))
                        continue
                    printed=_shown(current,unit,nref[1]);ratio=percentage(current,denominator,claim['short_ratio'])
                    if not ratio:continue
                    evidence={*inputs,*more,*proof,anchor}
                    if history_text:
                        supplements.append((history_text+
                            f'{end}，发行人合并口径一年以内到期债务为{printed}{unit}，占有息债务总额的比例为{ratio}。',evidence))
                    pos=claim.start('short')+nref.start(1)
                    changes[pos,pos+len(nref[1])]=printed
                    changes[claim.span('short_ratio')]=ratio
                    refs.update(evidence)
                    receipts.append(f'{end}，发行人合并口径一年以内到期债务为{printed}{unit}，占有息债务总额的比例为{ratio}。')
                else:
                    key='bank' if claim['account'].startswith('银行') else 'lease' if claim['account']=='融资租赁' else 'interest'
                    if key not in totals or baselines.get(key) is None:continue
                    amounts=list(PRINTED_AMOUNT.finditer(claim['amounts']))
                    if len(amounts)>1 and not re.search(r'(?:[两二三23]年|报告期)',s[slice(*stamp)]):continue
                    num=amounts[-1];unit=num[2]
                    if not agrees(baselines[key]/UNIT_SCALE[unit],num[1]):continue
                    label='总负债' if '占总负债' in claim[0] else '负债总额'
                    measure=(label,claim['account']+'占'+label+'的比例')
                    period_gap=component_periods.fields(totals,key)
                    if period_gap or key in totals.get('unverified_perimeter',()):
                        loc=f'docx/p/{b["index"]}'
                        evidence={*totals[key][1],*original[key][1],sources.base+'#'+loc}
                        prefix=f'原披露最近一期末为{before}。'
                        suffix=f'发行人合并口径{claim["account"]}总额待核实。' if key=='interest' else ''
                        share=bool(claim['shares'] and key=='interest')
                        if share:
                            suffix=(f'发行人合并口径{claim["account"]}总额（分子）及其占{label}的比例待核实，'
                                    '需补充同一期末、同口径的完整有息债务明细及合计。')
                            if liabilities:
                                value,proof=liabilities
                                evidence.update(proof)
                                suffix=(f'截至{end}，发行人合并资产负债表列示负债合计{_shown(value,unit,num[1])}{unit}，'
                                        '为该比例的分母。'+suffix)
                            else:
                                suffix+='该比例的同口径分母亦待核实。'
                        if period_gap:
                            if not component_periods.disclose(builder,b,totals,(key,),unit,num[1],end,
                                          prefix=prefix,suffix=suffix,evidence=evidence):
                                continue
                        else:
                            text=prefix
                            if all(k in totals for k in ('bank','bonds','lease')):
                                subtotal=sum(totals[k][0] for k in ('bank','bonds','lease'))
                                evidence.update(ref for k in ('bank','bonds','lease') for ref in totals[k][1])
                                text+=f'{end}，已核实的{component_periods.LABELS["interest"]}{_shown(subtotal,unit,num[1])}{unit}。'
                            text+=suffix
                            builder.add('ready','debt_scope_gap',loc,s,'issuer_debt_perimeter_unverified',
                                        refs=sorted(evidence),new=text,op='insert_after',extra=dict(disclosed_gap=True,gap_summary=text))
                        if share and liabilities:
                            retire_ratio_questions(builder,loc,sources.issuer,end,{measure})
                        continue
                    if claim['shares']:
                        shares=list(PRINTED_RATIO.finditer(claim['shares']))
                        if (key!='interest' or not liabilities or not historical_total or
                                len(shares)!=len(amounts) or not agrees(baselines[key]*100/historical_total,shares[-1][0].strip('%％ '))):
                            continue
                        share=shares[-1];loc=claim.start('shares')+share.start()
                        rate=percentage(totals[key][0],liabilities[0],share[0])
                        if not rate:continue
                        changes[loc,loc+len(share[0])]=rate
                        refs.update(liabilities[1]);refs.update(sources.historical_statement_refs(history))
                        proven_ratios.add(measure)
                    loc=claim.start('amounts')+num.start(1)
                    printed=_shown(totals[key][0],unit,num[1])
                    changes[loc,loc+len(num[1])]=printed;refs.update(totals[key][1])
                    refs.update(original[key][1])
                    covered.add(claim['account'])
                    receipts.append(f'{end}，发行人合并口径{claim["account"]}余额为{printed}{unit}'+
                                    (f'，占负债总额的比例为{rate}' if claim['shares'] else '')+'。')
                if periods(s[slice(*stamp)]):
                    changes[stamp]=relabel(s[slice(*stamp)],before,end,'point')
        current=s
        for (start,stop),replacement in sorted(changes.items(),reverse=True):
            current=current[:start]+replacement+current[stop:]
        loc=f'docx/p/{b["index"]}'
        if refs and current!=s:
            # Only a plain, provisional gap for exactly the now-proved field
            # can be retired. Other requests and insertions at this anchor
            # continue to have independent obligations.
            redundant={o['id'] for o in builder.obligations if o['location']==loc and o['kind']=='narrative'
                       and o['reason']=='current_facts_at_historical_anchor' and not o.get('fact_bindings') and o.get('documentary_gaps')
                       and all(g['label'] in covered and g['period']==end and g['scope']=='consolidated' and
                               g['period_kind']=='point' for g in o['documentary_gaps'])}
            retire_ratio_questions(builder,loc,sources.issuer,end,proven_ratios)
            for collection,key in ((builder.operations,'obligation_id'),(builder.obligations,'id'),(builder.groups,'id'),(builder.limits,'obligation_id')):
                collection[:]=[entry for entry in collection if entry.get(key) not in redundant]
            refs.update((sources.base+'#'+loc,*sources.scope_refs))
            replaced=[op for op in builder.operations if op['location']==loc and op['kind']=='replace']
            if not replaced:
                builder.add('ready','debt_narrative',loc,s,'matched_disclosed_balance',refs=sorted(refs),new=current)
            elif any(op['new']!=current for op in replaced) and receipts:
                supplements.append((''.join(receipts),set(refs)))
        if supplements:
            evidence=sorted({sources.base+'#'+loc,*(r for _,proof in supplements for r in proof)})
            text=''.join(v for v,_ in supplements)
            builder.add('ready','debt_historical_conflict',loc,s,'maturity_sentence_and_table_disagree',refs=evidence,
                        new=text,op='insert_after',extra=dict(disclosed_gap=True,gap_summary=text) if '正文原列占比' in text else {})


def approved_narrative(physical,stored,op,old,actual):
    kind=stored.get('kind')
    expected_op={'debt_narrative':'replace','debt_historical_conflict':'insert_after','debt_scope_gap':'insert_after'}.get(kind)
    return bool(expected_op and physical and op and physical.get('kind')==kind and
                op['kind']==expected_op and op['obligation_id']==physical['id']==stored['id'] and
                op['location']==physical['location']==stored['location'] and
                old==op['old']==physical['old']==stored['old'] and actual==op['new']==physical['expected']==stored['expected'] and
                bool(physical['evidence']) and set(op.get('evidence') or ())==set(stored.get('evidence') or ())==set(physical['evidence']))


def bind_debt_disclosures(root,data,builder,blocks):
    from .direct_debt_tenor import bind_tenor
    from .direct_obligations import relabel
    pairs=[(o,n) for (scope,o),n in builder.pairs.items() if scope=='consolidated' and o!=n]
    if len(pairs)!=1:return
    old,cutoff=pairs[0]
    tables,names=_tables(blocks,old,cutoff,builder.facts.issuer)
    if not tables:return
    control=_controls(builder,cutoff)
    comparatives=_controls(builder,f'{int(cutoff[:4])-1}-12-31')
    selected=[]
    for item in data['materials']:
        rel=item['path']
        if rel==data['baseline_path'] or not rel.lower().endswith('.docx') or item.get('role') not in ('financial','interimFinancial','audit','notes','debt'):
            continue
        path=checked_path(root,rel,item.get('sha256'))
        index=loan_index(word_content(path),rel,builder.facts.issuer,cutoff,control,comparatives=comparatives)
        if index['short'] or index['long']:selected.append(index)
    if len(selected)!=1:
        builder.limits.append(dict(location='debt_source',reason='loan_schedule_missing_or_ambiguous'))
        for table in tables:
            if table[1]=='tenor':
                bind_tenor(builder,table,tables,{},None,names,old,cutoff)
        return
    index=selected[0]
    component_sources=getattr(builder.facts,'component_shares',None)
    if component_sources:
        from .direct_bank_type_balances import inventory,identity
        from .direct_component_note import AmbiguousNote
        for loan_kind in ('short','long'):
            try:
                evidence=inventory(component_sources,index,cutoff,loan_kind)
                index['controls'][loan_kind]=sorted({*index['controls'][loan_kind],*evidence})
            except AmbiguousNote:
                index['verified'][loan_kind]=False
                builder.limits.append(dict(location='debt_source',reason='loan_contract_inventory_unverified',term=loan_kind))
    builder.debt_source_index={'period':cutoff,'scope':'consolidated','controls':index['controls'],
                               'complete_contract_inventory':index['complete_contract_inventory'],'inventory_sources':index['inventory_sources'],
                               'verified':index['verified'],'contracts':[
        {k:str(v) if isinstance(v,Decimal) else v for k,v in c.items() if not k.endswith('_quantum')}
        for kind in ('short','long') for c in index[kind]]}
    for issue in index['issues']:
        builder.limits.append({**issue,'independent_controls':index['controls'],'reconciled':index['verified']})
    totals=_totals(index,control,names,data['baseline_path'])
    component_periods.bind_operands(builder,index,totals,cutoff)
    if component_sources:
        try:
            for entry in [*index['long'],*index['short']]:identity(entry.get('lender'))
        except AmbiguousNote:
            for key in ('bank','bank_current','current','current_noncurrent'):totals.pop(key,None)
            builder.limits.append(dict(location='debt_source',reason='bank_creditor_perimeter_unverified'))
    from .direct_debt_perimeter import published_totals,qualify
    published=published_totals(component_sources,cutoff) if component_sources else {}
    qualify(totals,'current',published)
    historical=defaultdict(set);baselines={};maturity_sources=[]
    for table in sorted(tables,key=lambda t:{'interest':0,'short':1,'long':1,'bank':2,'overall':3,'tenor':3}[t[1]]):
        b,kind,unit,fields,ctx=table
        missing=[]
        if kind=='interest':_aggregate(builder,table,totals,baselines,old,cutoff,published)
        elif kind=='tenor':
            prior=bind_tenor(builder,table,tables,totals,index,names,old,cutoff)
            if prior:maturity_sources.append(prior)
        elif kind=='overall':_overall(builder,table,totals,control,old,cutoff)
        elif kind=='bank' and kind not in totals:continue
        elif not _apply_contracts(builder,table,index,totals,historical,old,cutoff,missing):continue
        _term_note(builder,table,missing,old,cutoff)
        calendar_gap=kind in ('short','long','bank') and _roster_calendar(builder,table,index,old,cutoff)
        if kind in totals and not calendar_gap:
            # Captions and accompanying text describe the same scoped schedule.
            for i,s in ctx:
                if len(s)>100 or not re.match(r'^表\s*[\d一二三四五六七八九十]',s.strip()):continue
                updated=relabel(s,old,cutoff,'point')
                if updated!=s:_emit(builder,'debt_caption',f'docx/p/{i}',s,updated,totals[kind][1],'bound_period')
    debt_narratives(builder,blocks,tables,totals,old,cutoff,maturity_sources)
    from . import direct_financing_portfolio
    direct_financing_portfolio.bind(builder,tables,totals,index,old,cutoff)


def verifies_debt(group,op,actual):
    return bool(group.get('expected') is not None and actual==group['expected'] and
                set(group.get('evidence',()))<=set(op.get('evidence',())))
