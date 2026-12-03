"""Map independently reconciled borrowing disclosures to each baseline occurrence."""
import re
from collections import defaultdict
from decimal import Decimal

from .direct_debt_disclosures_source import DATES, field_map, loan_index
from .direct_source_facts import UNIT, UNIT_SCALE, amount, checked_path, compact, periods, word_content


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


def _match(row, pools):
    name,lender=compact(row.get('borrower')),compact(row.get('lender'))
    both=[c for c in pools if name==c['borrower'] and lender==c['lender']]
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
              ('missing_row','debt_missing_row') and kind!='debt_missing_row']
    if existing:
        # A more specific independently reconciled value supersedes a generic
        # pending/review item. Two disagreeing ready values need investigation.
        if any(i['status']=='ready' and i.get('expected')!=new for i in existing):
            if kind!='debt_overall':
                builder.limits.append(dict(location=loc,reason='debt_conflicting_verified_edit'))
                return
            # A row in the interest-bearing schedule can exclude accrued
            # interest even when its label is identical to the balance sheet.
            # _overall verifies coverage and reconciliation to the independently
            # derived total before granting this narrower measurement basis.
            builder.limits.append(dict(location=loc,reason='interest_bearing_principal_reconciled',
                                       evidence=refs))
        ids={i['id'] for i in existing}
        builder.groups[:]=[g for g in builder.groups if g['id'] not in ids]
        builder.operations[:]=[o for o in builder.operations if o['obligation_id'] not in ids]
        builder.obligations[:]=[i for i in builder.obligations if i['id'] not in ids]
    op=extra.pop('op','replace')
    builder.add('unchanged' if old==new and op=='replace' else 'ready',kind,loc,old,reason,
                refs=refs,new=new,op=op,extra=extra)
    if kind=='debt_contract_field' and reason=='lender' and old!=new:
        builder.operations[-1].update(host_authorized=True,field_binding={'kind':'legal_entity','old':old,'new':new})


def _tables(blocks, old):
    tables=[]
    ctx=[]
    names={}
    for b in blocks:
        if 'text' in b:
            if b['text'].strip():ctx.append((b['index'],b['text']))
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
        if kind=='interest' and not any('占有息' in compact(v) for row in b['rows'][:3] for v in row):
            if any('一年以内' in compact(v) for v in head):kind='tenor'
            elif any(r and compact(r[0])=='长期应付款中有息债务' for r in b['rows']):kind='overall'
            else:continue
        stamps=[s for _,s in recent]+[str(v) for v in head]
        if kind and any(old in {p[0] for p in periods(s)} for s in stamps) and '担保人' not in caption[1]:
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
        out['current_noncurrent']=(out['current'][0]-control['短期借款'][0],out['current'][1])
    return out


def _overall(builder,table,totals,control,old,cutoff):
    from .direct_obligations import percentage,relabel
    b,kind,unit,_,ctx=table
    if kind=='tenor':
        builder.limits.append(dict(location=f'docx/table/{b["index"]}',reason='loan_tenor_bank_subclasses_not_verified',
                                   evidence=totals.get('current',(None,[]))[1]))
        return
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
    if denominator[0]<=0 or abs(sum(v[0] for k,v in values.items() if k!='合计')-denominator[0])>Decimal('0.01'):return
    for r,row in enumerate(rows[2:],2):
        if len(row)<=max(c,share) or not row:continue
        value,refs=values[compact(row[0])]
        _emit(builder,'debt_overall',_grid_loc(b,r,c),row[c],_shown(value,unit,row[c]),refs,'balance')
        new=percentage(value,denominator[0],row[share])
        if new:_emit(builder,'debt_overall',_grid_loc(b,r,share),row[share],new,refs+denominator[1],'share')
    _emit(builder,'debt_period',_grid_loc(b,0,c),rows[0][c],relabel(rows[0][c],old,cutoff,'point'),denominator[1],'date')
    for i,s in ctx:
        if s.strip().startswith('表') and old in [p[0] for p in periods(s)]:
            _emit(builder,'debt_caption',f'docx/p/{i}',s,relabel(s,old,cutoff,'point'),denominator[1],'bound_period')


def _apply_contracts(builder,table,index,totals,historical,old,cutoff):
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
        for f in ('gross','net','current','term','start','end','lender'):
            if f not in fields or f not in values:continue
            c=fields[f];loc=_grid_loc(b,r,c)
            if f not in contract or f=='term' and len(_dates(contract[f]))<2:
                builder.limits.append(dict(location=loc,reason='loan_field_not_disclosed',field=f))
                continue
            if f=='lender' and contract[f]==compact(values[f]):continue
            new=_shown(contract[f],unit,values[f]) if f in ('gross','net','current') else contract[f]
            if f in ('term','start','end') and _dates(values[f])==_dates(new):new=values[f]
            _emit(builder,'debt_contract_field',loc,values[f],new,refs,f)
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


def _aggregate(builder,table,totals,baselines,old,cutoff):
    from .direct_obligations import percentage,relabel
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
    for key,r,row in bucket_rows:
        if key not in totals or c>=len(row):continue
        value,refs=totals[key]
        baselines[key]=amount(row[c])*UNIT_SCALE[unit] if amount(row[c]) is not None else None
        _emit(builder,'debt_composition',_grid_loc(b,r,c),row[c],_shown(value,unit,row[c]),refs,'balance')
        if 'interest' in totals and share<len(row) and amount(row[share]) is not None:
            denominator=totals['interest']
            if denominator[0]>0:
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


def bind_debt_disclosures(root,data,builder,blocks):
    from .direct_obligations import relabel
    pairs=[(o,n) for (scope,o),n in builder.pairs.items() if scope=='consolidated' and o!=n]
    if len(pairs)!=1:return
    old,cutoff=pairs[0]
    tables,names=_tables(blocks,old)
    if not tables:return
    control=_controls(builder,cutoff)
    selected=[]
    for item in data['materials']:
        rel=item['path']
        if rel==data['baseline_path'] or not rel.lower().endswith('.docx') or item.get('role') not in ('financial','interimFinancial','audit','notes','debt'):
            continue
        path=checked_path(root,rel,item.get('sha256'))
        index=loan_index(word_content(path),rel,builder.facts.issuer,cutoff,control)
        if index['short'] or index['long']:selected.append(index)
    if len(selected)!=1:
        builder.limits.append(dict(location='debt_source',reason='loan_schedule_missing_or_ambiguous'))
        return
    index=selected[0]
    builder.debt_source_index={'period':cutoff,'scope':'consolidated','controls':index['controls'],
                               'verified':index['verified'],'contracts':[
        {k:str(v) if isinstance(v,Decimal) else v for k,v in c.items() if not k.endswith('_quantum')}
        for kind in ('short','long') for c in index[kind]]}
    for issue in index['issues']:
        builder.limits.append({**issue,'independent_controls':index['controls'],'reconciled':index['verified']})
    totals=_totals(index,control,names,data['baseline_path'])
    historical=defaultdict(set);baselines={}
    for table in sorted(tables,key=lambda t:{'interest':0,'short':1,'long':1,'bank':2,'overall':3,'tenor':3}[t[1]]):
        b,kind,unit,fields,ctx=table
        if kind=='interest':_aggregate(builder,table,totals,baselines,old,cutoff)
        elif kind in ('overall','tenor'):_overall(builder,table,totals,control,old,cutoff)
        elif not _apply_contracts(builder,table,index,totals,historical,old,cutoff):continue
        if kind in totals:
            # Captions and accompanying text describe the same scoped schedule.
            for i,s in ctx:
                if len(s)>100 or not re.match(r'^表\s*[\d一二三四五六七八九十]',s.strip()):continue
                updated=relabel(s,old,cutoff,'point')
                if updated!=s:_emit(builder,'debt_caption',f'docx/p/{i}',s,updated,totals[kind][1],'bound_period')
    # Update repeated latest balances only where the original amount, local
    # debt label and measurement unit all match the historical composition.
    labels={'bank':r'银行(?:贷款|借款)','interest':r'有息(?:负债|债务)','lease':'(?:固定资产)?融资租赁'}
    for b in blocks:
        if 'text' not in b:continue
        s=b['text'];changed=s;refs=[]
        for key,label in labels.items():
            if key not in totals or baselines.get(key) is None:continue
            for match in re.finditer(label+r'(?:的)?(?:余额|总额|规模)(?:分别)?(?:为|达|共计|合计)?[^。；;]{0,100}',s):
                for m in re.finditer(r'([\d,，]+(?:\.\d+)?)\s*(亿元|万元|千元|元)',match[0]):
                    oldval=amount(m[1])
                    if oldval is None or oldval*UNIT_SCALE[m[2]]!=baselines[key]:continue
                    token=m[0];new=token.replace(m[1],_shown(totals[key][0],m[2],m[1]),1)
                    if s.count(token)!=1:continue
                    changed=changed.replace(token,new,1);refs.extend(totals[key][1])
                    if key=='interest' and '负债合计' in control:
                        from .direct_obligations import percentage
                        tail=s[match.start()+m.end():].split('。',1)[0]
                        share=re.match(r'\s*[，,]\s*占(?:总负债|负债总额)的?比例(?:分别)?为([\d.,%％、和及\s]+)',tail)
                        if share:
                            percents=list(re.finditer(r'\d+(?:\.\d+)?[%％]',share[1]))
                            if percents and s.count(percents[-1][0])==1:
                                ratio=percentage(totals[key][0],control['负债合计'][0],percents[-1][0])
                                if ratio:changed=changed.replace(percents[-1][0],ratio);refs.extend(control['负债合计'][1])
        maturity=re.search(r'(?:一年以?内|一年以内)到期的债务(?:金额)?为\s*([\d,.]+)(亿元|万元)[，,]\s*占有息债务总额的比例为\s*(\d+(?:\.\d+)?[%％])',s)
        if maturity and 'current' in totals and 'interest' in totals:
            from .direct_obligations import percentage
            n=totals['current'];d=totals['interest']
            replacement=maturity[0].replace(maturity[1],_shown(n[0],maturity[2],maturity[1]),1)
            ratio=percentage(n[0],d[0],maturity[3])
            if ratio:
                changed=changed.replace(maturity[0],replacement.replace(maturity[3],ratio,1));refs+=n[1]+d[1]
        if refs and changed!=s:
            changed=relabel(changed,old,cutoff,'point')
            _emit(builder,'debt_narrative',f'docx/p/{b["index"]}',s,changed,refs,'matched_disclosed_balance')


def verifies_debt(group,op,actual):
    return bool(group.get('expected') is not None and actual==group['expected'] and
                set(group.get('evidence',()))<=set(op.get('evidence',())))
