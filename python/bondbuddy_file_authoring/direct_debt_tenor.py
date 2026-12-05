"""Reconcile supported maturity-band cells of an issuer's interest-bearing debt schedule."""
import re
from datetime import date
from decimal import Decimal
from . import direct_debt_disclosures as debt
from . import direct_note_schedule_rollforward as schedule
from .direct_component_note import AmbiguousNote, EMPTY, require
from .direct_narrative_series import agrees
from .direct_source_facts import UNIT,UNIT_SCALE,amount,compact,periods

TOTAL='合计'
BANK='银行贷款'
BOND='债券融资'
CORP='公司债券'
TOOL='债务融资工具'
LEASE='融资租赁'
ENTERPRISE='企业债券'
GUARANTEED='其中担保贷款'

def caption_and_unit(sources,t,pattern,*permitted_days):
    ctx=schedule.schedule_context(sources,t)
    if pattern is TENOR_TITLE:
        # A previously written bank-portfolio calculation can sit immediately
        # after this table's unit. Read the original unit/title pair again.
        index=t['index']-1
        while sources.blocks.get(index,{}).get('text','').startswith(('沿用原稿银行分类，','本表融资细类按附注列示的账面金额计算。')):
            ctx=schedule.schedule_context(sources,{'index':index})
            index-=1
    matches=[(i,s) for i,s in ctx if pattern.fullmatch(compact(s).replace(sources.issuer,'发行人'))]
    require(len(matches)==1)
    i,title=matches[0]
    day=periods(title)
    require(not day or len(day)==1 and day[0][1]=='point' and day[0][0] in permitted_days)
    require((t.get('entity_section') or {}).get('name') in (None,sources.issuer))
    require(all(schedule.header_basis_safe([[s]],sources.issuer,'consolidated') for _,s in ctx))
    units=[u for pos,s in ctx if pos>=i for u in UNIT.findall(s)]
    require(len(units)==1)
    refs={sources.para(p) for p,_ in ctx}
    require(sources.scope_refs or '合并' in title)
    refs.update(sources.scope_refs)
    return units[0],refs,i,day[0][0] if day else None


POINT=r'(?:19|20)\d{2}年\d{1,2}月(?:末|\d{1,2}日)'
TENOR_TITLE=re.compile(r'表\d+(?:[-.－]\d+)*[、.:]?(?:截至|截止至|截止)?(?:报告期末|'+POINT+
                       r')发行人(?:合并(?:口径)?)?有息(?:负债|债务)期限结构(?:表|情况)?')
BONDS_TITLE=re.compile(r'表\d+(?:[-.－]\d+)*[、.:]?(?:截至|截止至|截止)?'+POINT+
                       r'发行人(?:合并(?:口径)?)?存续债券(?:明细|情况)(?:表)?')

def physical(sources,table,r,c,header=False):
    return schedule.reference(sources.base,table,r,c,header)


def historical_bonds(sources,before,names,refs):
    candidates=[]
    for tab in sources.blocks.values():
        if not tab.get('rows') or '债券净额' not in map(compact,tab['rows'][0]):continue
        try:
            unit,evidence,_,_=caption_and_unit(sources,tab,BONDS_TITLE,before)
        except AmbiguousNote:
            continue
        head=tab['rows'][0]
        fields=[schedule.ranked.select_column(head,{name}.__contains__) for name in ('债券名称','发行期限','债券净额')]
        require(schedule.header_basis_safe([head],sources.issuer,'consolidated',unit))
        stop=date.fromisoformat(before)
        try:limit=stop.replace(year=stop.year+1)
        except ValueError:limit=stop.replace(year=stop.year+1,day=28)
        display={};within={}
        entries=tab['rows'][1:-1]
        for r,row in enumerate(entries,1):
            name,term,text=(row[c] for c in fields)
            name=compact(name);ds=debt._dates(term)
            require(name and name not in display and name in names and len(ds)==2 and len(ds[0])==len(ds[1])==3)
            try:start,end=date(*ds[0]),date(*ds[1])
            except ValueError:raise AmbiguousNote()
            require(start<=stop<end and amount(text) is not None and amount(text)>=0)
            display[name]=amount(text)
            if end<=limit:within[name]=display[name]
            evidence.add(sources.base+'#'+names[name][1])
            evidence.update(physical(sources,tab,r,c) for c in fields)
        require(compact(tab['rows'][-1][0])==TOTAL and tab['coords'][-1][fields[2]] is not None)
        total=amount(tab['rows'][-1][fields[2]])
        require(total is not None and schedule.ranked.compatible_rounded_sum(list(display.values()),total) and within)
        evidence.update(physical(sources,tab,0,c,True) for c in fields)
        evidence.add(physical(sources,tab,len(tab['rows'])-1,fields[2]))
        candidates.append(({k:v*UNIT_SCALE[unit] for k,v in display.items()},
                           {k:v*UNIT_SCALE[unit] for k,v in within.items()},evidence))
    require(len(candidates)==1)
    full,due,evidence=candidates[0];refs.update(evidence)
    return full,due


def historical_current(sources,before,refs):
    items=[]
    for t in sources.blocks.values():
        if not t.get('rows') or not t['rows'][0]:continue
        try:
            topic,kind,unit,evidence,_=schedule.historical_context(sources,t)
        except AmbiguousNote:
            continue
        if topic!='一年内到期的非流动负债' or kind!='liability_detail':continue
        cols=[i for i,v in enumerate(t['rows'][0]) if [(d,k) for d,k,_ in periods(v)]==[(before,'point')]]
        require(len(cols)==1)
        col=cols[0];wanted=('一年内到期的长期借款','一年内到期的长期应付款-应付融资租赁款')
        vals={}
        for r,row in enumerate(t['rows'][1:],1):
            label=compact(row[0])
            if label in wanted:
                v=amount(row[col]);require(v is not None and v>=0 and label not in vals)
                vals[label]=v*UNIT_SCALE[unit]
                evidence.update(physical(sources,t,r,c) for c in (0,col))
        require(set(vals)==set(wanted))
        evidence.add(physical(sources,t,0,col,True))
        items.append((vals[wanted[0]],vals[wanted[1]],evidence))
    require(len(items)==1)
    loan,lease,evidence=items[0];refs.update(evidence)
    principal=sources.principal('短期借款',before,True)
    require(principal)
    statement=sources.historical_statement_refs(principal);require(statement);refs.update(statement)
    return loan+schedule.numeric(principal),lease


def composition(sources,tables,before,refs):
    from .direct_narrative_subjects import issuer_named
    hits=[]
    for t,kind,unit,_,ctx in tables:
        if kind!='interest':continue
        require(any(issuer_named(s,sources.issuer) and ('有息负债' in s or '有息债务' in s) for _,s in ctx))
        require(all(schedule.header_basis_safe([[s]],sources.issuer,'consolidated') for _,s in ctx))
        rows=t['rows'];require(len(rows)>3 and schedule.header_basis_safe(rows[:2],sources.issuer,'consolidated',unit))
        cols=[c for c,v in enumerate(rows[0]) if [(d,k) for d,k,_ in periods(v)]==[(before,'point')] and compact(rows[1][c]) in ('金额','余额')]
        require(len(cols)==1)
        c=cols[0];values={};evidence={sources.para(p) for p,_ in ctx}
        for r,row in enumerate(rows[2:],2):
            label=debt._bucket(row[0])
            require(label is not None and label not in values and amount(row[c]) is not None)
            values[label]=amount(row[c])*UNIT_SCALE[unit]
            evidence.update(physical(sources,t,r,col) for col in (0,c))
        printed=[amount(r[c]) for r in rows[2:]]
        require(set(values)=={'bank',CORP,TOOL,'lease','interest'} and debt._bucket(rows[-1][0])=='interest' and
                schedule.ranked.compatible_rounded_sum(printed[:-1],printed[-1]))
        evidence.update(physical(sources,t,r,c,True) for r in (0,1))
        hits.append((values,evidence))
    require(len(hits)==1)
    values,evidence=hits[0];refs.update(evidence)
    return values


def classes(amounts,names,cls):
    return sum(v for k,v in amounts.items() if names[k][0]==cls)


def loan_headers(table):
    headers=schedule.schedule_headers(table)
    fields=debt.field_map(headers[0])
    if 'borrower' in fields and fields.keys()&{'gross','net','current'}:
        # These are descriptive contract columns, not a basis declaration
        # over a numeric balance column. Keep all other leaf texts intact.
        inspected=[['' if compact(v) in ('担保人','担保方','担保方式','保证人') else v for v in headers[0]]]
        for row in headers[1:]:
            used={c for c,v in enumerate(row) if compact(v)}
            if ('term' in fields and used=={fields['term'],fields['borrower']} and len(debt._dates(row[fields['term']]))==1 and
                    compact(row[fields['borrower']]).endswith(('公司','企业'))):
                continue
            inspected.append(row)
        return inspected
    return headers


def values(builder,tables,totals,index,names,before,end,refs):
    from .direct_bond_carrying_values import read_balances
    sources=builder.facts.component_shares
    require(index and all(index['verified'].get(k) for k in ('short','long')))
    required={'bank','bank_current','bonds','bonds_current','lease','lease_current','interest','current',CORP,TOOL}
    require(required<=totals.keys())
    refs.update(ref for k in required for ref in totals[k][1])
    bonds,bond_refs=read_balances(sources,end)
    refs.update(bond_refs)
    present={name:v['total'] for name,v in bonds.items() if v['total']>0}
    short={name:v['current'] for name,v in bonds.items() if v['current']>0}
    require(present and set(present)<=names.keys() and short)
    require(sum(present.values())==totals['bonds'][0] and sum(short.values())==totals['bonds_current'][0])
    require(all(names[k][0] in (CORP,TOOL) for k in present))
    require(all(classes(present,names,k)==totals[k][0] for k in (CORP,TOOL)))
    old_classes=composition(sources,tables,before,refs)
    former,former_short=historical_bonds(sources,before,names,refs)
    require(all(classes(former,names,k)==old_classes[k] for k in (CORP,TOOL)))
    old_bank,old_lease=historical_current(sources,before,refs)
    past={BANK:old_classes['bank'],BOND:sum(former.values()),CORP:old_classes[CORP],TOOL:old_classes[TOOL],LEASE:old_classes['lease'],TOTAL:old_classes['interest']}
    past_short={BANK:old_bank,BOND:sum(former_short.values()),CORP:classes(former_short,names,CORP),LEASE:old_lease}
    past_short[TOTAL]=sum(past_short[k] for k in (BANK,BOND,LEASE))
    now={BANK:totals['bank'][0],BOND:totals['bonds'][0],CORP:totals[CORP][0],TOOL:totals[TOOL][0],LEASE:totals['lease'][0],TOTAL:totals['interest'][0]}
    now_short={BANK:totals['bank_current'][0],BOND:totals['bonds_current'][0],CORP:classes(short,names,CORP),LEASE:totals['lease_current'][0],TOTAL:totals['current'][0]}
    past[ENTERPRISE]=past_short[ENTERPRISE]=now[ENTERPRISE]=now_short[ENTERPRISE]=Decimal(0)
    past_short[TOOL]=classes(former_short,names,TOOL)
    now_short[TOOL]=classes(short,names,TOOL)
    from .direct_closed_statement_details import security_class
    contracts=index.get('short',[])+index.get('long',[])
    if contracts and all((s:=security_class(entry.get('category',''))) and '信用' not in s for entry in contracts):
        classified=[]
        for title in ('短期借款','长期借款'):
            amounts={k:v for (section,k),v in index.get('line_items',{}).items() if section==title}
            total_pair=amounts.pop('合计',[])
            if (len(total_pair)==1 and amounts and all(len(v)==1 and v[0][0]>=0 and
                    (not v[0][0] or (cat:=security_class(k)) and '信用' not in cat) for k,v in amounts.items())
                    and sum(v[0][0] for v in amounts.values())==total_pair[0][0]):
                classified.append([total_pair[0][1],*(v[0][1] for v in amounts.values())])
        if len(classified)==2:
            refs.update(ref for group in classified for ref in group)
            now[GUARANTEED]=now[BANK];now_short[GUARANTEED]=now_short[BANK]
    require(past[TOTAL]>0)
    known=totals.get('known_principal_subtotals',{})
    for model,subtotal in ((past_short,past_short[TOTAL]),(now,known.get('interest',now[TOTAL])),
                           (now_short,known.get('current',now_short[TOTAL]))):
        require(model[TOTAL]>0 and abs(sum(model[k] for k in (BANK,BOND,LEASE))-subtotal)<Decimal('.01'))
    schedule.actual_sources(sources,refs,header_reader=loan_headers)
    return ((past,now),(past_short,now_short))


RESTRICTED_LEASE=re.compile(r'(?P<period>(?:截至|截止至|截止)(?:19|20)\d{2}年\d{1,2}月末),'
                            r'(?:发行人|本集团|本公司)(?:合并口径)?(?:的)?'
                            r'(?P<label>(?:固定资产|不动产|土地|设备|车辆|房屋)融资租赁)(?:的)?'
                            r'(?:余额|总额|规模)(?:为|达)(?P<value>[\d,.]+)(?P<unit>亿元|万元|千元|元)'
                            r'(?:,具体(?:情况)?如下:|[。.]?)')


def current_issuer_maturity(b,matched_at,before,issuer):
    """Resolve the subject and report date of the same maturity assertion."""
    if (b.get('entity_section') or {}).get('name') not in (None,issuer):
        return False
    clause=re.split(r'[。；;！？!?]',b['text'][:matched_at])[-1]
    normalized=compact(clause).replace(issuer,'发行人')
    if not schedule.header_basis_safe([[normalized]],issuer,'consolidated'):
        return False
    stamps=periods(normalized)
    if stamps:
        if [(day,kind) for day,kind,_ in stamps]!=[(before,'point')]:
            return False
    elif not re.search(r'(?:报告期末|最近一期末|本期末)',normalized):
        return False
    return bool(re.search(r'(?:^|[,，])(?:发行人|本集团|本公司|公司)(?:合并口径)?(?:于|在)?$',normalized))


def preserve_lease_subset(builder,b,totals,baselines,before,end):
    """Keep the original dated subset and state which broader amount the note substantiates."""
    sources=getattr(builder.facts,'component_shares',None)
    if sources is None:
        return False
    old=b['text'];line=compact(old).replace(sources.issuer,'发行人')
    match=RESTRICTED_LEASE.fullmatch(line)
    if not match:
        # Relabelling the entire paragraph after a different debt match could
        # move the date of a narrow, independently unresolved lease assertion.
        if (before in {d for d,_,_ in periods(line)} and
                re.search(r'(?:固定资产|不动产|土地|设备|车辆|房屋)融资租赁(?:的)?(?:余额|总额|规模)',line) and
                re.search(r'(?:银行(?:贷款|借款)|有息(?:债务|负债)|到期的债务|(?:发行人|本集团|本公司)融资租赁)(?:的)?(?:余额|总额|规模|为)',line)):
            builder.limits.append(dict(location=f'docx/p/{b["index"]}',reason='mixed_debt_scopes_in_paragraph'))
            return True
        return False
    if [d for d,_,_ in periods(match['period'])]!=[before]:
        return False
    loc=f'docx/p/{b["index"]}'
    refs={sources.base+'#'+loc}
    if ((b.get('entity_section') or {}).get('name') not in (None,sources.issuer) or 'lease' not in totals or
            baselines.get('lease') is None or not agrees(baselines['lease']/UNIT_SCALE[match['unit']],match['value'])):
        return True
    broad,evidence=totals['lease'];refs.update(evidence)
    try:
        schedule.actual_sources(sources,refs,header_reader=loan_headers)
    except AmbiguousNote:
        return True
    displayed=debt._shown(broad,match['unit'],match['value'])
    if debt.component_periods.disclose(builder,b,totals,('lease',),match['unit'],match['value'],end,
                                      suffix=f'{match["label"]}余额亦待核实。',evidence=refs):
        return True
    text=(f'{end}，发行人合并口径融资租赁余额（含一年内到期部分）为{displayed}{match["unit"]}。'
          f'其中，{match["label"]}余额待核实。')
    debt._emit(builder,'debt_scope_gap',loc,old,text,sorted(refs),'restricted_lease_scope_unverified',op='insert_after',disclosed_gap=True)
    builder.limits.append(dict(location=loc,reason='restricted_lease_scope_unverified',evidence=sorted(refs)))
    return True


def projection(rows,model,unit,cols,before):
    """Prove the old measure and denominator at its original precision before reusing a column."""
    data={};labels=[];verified=set()
    for r,row in enumerate(rows[2:],2):
        label=compact(row[0]).removeprefix('其中:')
        require(label and label not in labels);labels.append(label)
        old_roles=dict(model[0])
        if label==GUARANTEED and label in model[1]:
            bank=next((v for v in rows[2:] if compact(v[0])==BANK),None)
            if bank and all(compact(bank[c])==compact(row[c]) for c in cols):
                old_roles[label]=old_roles[BANK]
        supported=label in old_roles
        for pos,c in enumerate(cols):
            old=row[c]
            if supported:
                suppressed=label in (ENTERPRISE,TOOL) and old_roles[label]==0 and compact(old) in EMPTY
                require(amount(old) is not None or suppressed)
                def measure(state):
                    return state[label]*100/state[TOTAL] if pos else state[label]/UNIT_SCALE[unit]
                require(suppressed or agrees(measure(old_roles),old))
                from .direct_obligations import shown
                new=shown(dict(value=measure(model[1]),unit='元'),'元',old)
                data[r,c]=(old,new,None);verified.add(label)
            else:
                require(readable_debt_cell(old))
                data[r,c]=(old,schedule.existing_period_gap(old,before),before)
    optional={ENTERPRISE}
    if model[0].get(TOOL)==0:
        optional.add(TOOL)
    require(set(model[0])-optional<=verified)
    require((set(model[0]) & set(labels))<=verified)
    return data


def readable_debt_cell(raw):
    from .direct_bank_type_balances import APPROXIMATE
    clean=compact(raw)
    return (amount(clean.removeprefix(APPROXIMATE)) is not None or clean in EMPTY or
            bool(schedule.PUBLISHED_GAP.fullmatch(raw)))

def existing(rows,model,unit,cols,end):
    data={}
    for r,row in enumerate(rows[2:],2):
        label=compact(row[0]).removeprefix('其中:')
        for pos,c in enumerate(cols):
            old=row[c]
            safe=label in model and (agrees(model[label]*100/model[TOTAL] if pos else model[label]/UNIT_SCALE[unit],old))
            require(readable_debt_cell(old))
            data[r,c]=(old,old,None) if safe else (old,schedule.existing_period_gap(old,end),end)
    return data


def tenor_columns(t,before,end):
    rows=t['rows']
    require(len(rows)>=5 and rows[0] and compact(rows[0][0])=='项目' and compact(rows[-1][0])==TOTAL and
            all(len(row)==len(rows[0]) for row in rows))
    labels=[compact(row[0]).removeprefix('其中:') for row in rows[2:]]
    require(all(labels) and len(labels)==len(set(labels)))
    pairs={}
    for col in range(1,len(rows[0]),2):
        require(col+1<len(rows[0]) and list(map(compact,rows[1][col:col+2]))==['金额','占比'])
        heading=compact(rows[0][col]);other=compact(rows[0][col+1])
        require(other in ('',heading) and t['source_coords'][0][col] is not None and
                t['source_coords'][0][col]==t['source_coords'][0][col+1])
        if heading in ('一年以内(含1年)','一年以内(含一年)'):
            role='short'
        else:
            day=periods(heading)
            require(len(day)==1 and day[0][1]=='point')
            role=day[0][0]
        require(role not in pairs)
        pairs[role]=(col,col+1)
    require('short' in pairs and (before in pairs or end in pairs))
    return pairs


def bind_tenor(builder,table,tables,totals,index,names,before,end):
    from .direct_obligations import relabel
    t,_,unit,_,_=table
    sources=builder.facts.component_shares
    try:
        printed,refs,caption_idx,caption_day=caption_and_unit(sources,t,TENOR_TITLE,before,end)
        rows=t['rows']
        require(printed==unit and schedule.header_basis_safe(rows[:2],sources.issuer,'consolidated',unit))
        pairs=tenor_columns(t,before,end)
        require(caption_day!=end or end in pairs)
        refs.update(physical(sources,t,r,c,True) for r in (0,1) for c in range(len(rows[0])))
        where=lambda r,c:physical(sources,t,r,c,r==0).split('#',1)[1]
        maturity_basis=None
        if end in pairs:
            # The prior column independently establishes the measure and
            # denominator. Keep it intact and audit the already-present target.
            try:
                require(before in pairs)
                (old_all,new_all),(old_due,new_due)=values(builder,tables,totals,index,names,before,end,refs)
                projection(rows,(old_all,old_all),unit,pairs[before],before)
            except AmbiguousNote:
                new_all,new_due={},{}
            data=existing(rows,new_all,unit,pairs[end],end)
            # A caption explicitly anchored to the earlier date cannot support
            # attributing its otherwise undated maturity band to the target.
            if caption_day!=before:
                data.update(existing(rows,new_due,unit,pairs['short'],end))
            else:
                data.update(existing(rows,{},unit,pairs['short'],before))
            active=pairs[end][0]
            entries=[('period_header',where(0,active),rows[0][active],rows[0][active],None)]
        else:
            c=pairs[before][0]
            (old_all,new_all),(old_due,new_due)=values(builder,tables,totals,index,names,before,end,refs)
            data=projection(rows,(old_all,new_all),unit,pairs[before],before)
            data.update(projection(rows,(old_due,new_due),unit,pairs['short'],before))
            maturity_basis=(old_due[TOTAL],old_all[TOTAL],physical(sources,t,len(rows)-1,pairs['short'][0]),set(refs))
            entries=[('period_header',where(0,c),rows[0][c],relabel(rows[0][c],before,end,'point'),None)]
            title=sources.blocks[caption_idx]['text']
            if periods(title):
                entries.append(('period_header',f'docx/p/{caption_idx}',title,relabel(title,before,end,'point'),None))
        if new_all and new_due:
            from .direct_bank_type_balances import enrich,preserve_unnamed_template
            assignments=enrich(sources,t,tables,index,pairs,before,end,unit,old_all,old_due,new_all,new_due,data,refs,caption_day)
            if assignments and (totals.get('component_periods') or totals.get('unverified_perimeter')):
                from .direct_financing_portfolio import bank_disclosure
                unit_block=next((sources.blocks[i] for i in range(caption_idx+1,t['index'])
                                 if UNIT.fullmatch(compact(sources.blocks.get(i,{}).get('text')).rstrip('、%'))),None)
                if unit_block:bank_disclosure(builder,unit_block,assignments,index,end,refs)
            for axis,role in (('interest',end if end in pairs else before),('current','short')):
                if axis not in totals.get('unverified_perimeter',()):continue
                if role=='short' and end in pairs and caption_day==before:continue
                ac,sc=pairs[role]
                for r in range(2,len(rows)):
                    label=compact(rows[r][0])
                    # The whole divided by itself is 100%. A verified zero
                    # numerator and a positive known subtotal imply 0% even
                    # if the full denominator contains additional principal.
                    col=ac if label==TOTAL else sc
                    _,share,missing=data[r,sc]
                    if label!=TOTAL and missing is None and amount(compact(share).rstrip('%'))==0:
                        # A rounded 0.00% for the known positive lower bound
                        # can only decrease as more principal is identified.
                        continue
                    raw=rows[r][col]
                    date=end if end in pairs else before
                    data[r,col]=(raw,schedule.existing_period_gap(raw,date),date)
            preserve_unnamed_template(sources,t,data,refs)
            if totals.get('component_periods'):
                from .direct_bank_type_balances import GROUPS
                roles={BANK:'bank',GUARANTEED:'bank',BOND:'bonds',LEASE:'lease','非标融资':'lease',
                       CORP:CORP,TOOL:TOOL,ENTERPRISE:ENTERPRISE,TOTAL:'interest',**dict.fromkeys(GROUPS,'bank')}
                for axis, columns in (('interest',pairs[end if end in pairs else before]),('current',pairs['short'])):
                    if axis=='current' and end in pairs and caption_day==before:
                        continue
                    period=end if end in pairs else before
                    for r,row in enumerate(rows[2:],2):
                        key=roles.get(compact(row[0]).removeprefix('其中:'))
                        if axis=='current' and key in ('bank','lease','bonds'):
                            key+='_current'
                        if key=='interest':
                            key=axis
                        for offset,c in enumerate(columns):
                            if not debt.component_periods.fields(totals,key):
                                continue
                            if key==axis and offset:
                                continue
                            data[r,c]=(row[c],schedule.existing_period_gap(row[c],period),period)
            if 'current' in totals.get('known_principal_subtotals',{}) or 'current' in totals.get('reported_principal',{}):
                from .direct_debt_perimeter import describe_residual
                describe_residual(builder,schedule.schedule_context(sources,t),totals,'current',unit,rows[-1][pairs['short'][0]],end)
        for (r,c),(old,new,limit) in sorted(data.items()):
            refs.update((physical(sources,t,r,0),physical(sources,t,r,c)))
            entries.append(('table_cell',where(r,c),old,new,limit))
        if end in pairs:
            schedule.retain_table(builder,t,caption_idx,'note_existing_target_verified',refs,
                                  replace_locations={entry[1] for entry in entries})
        schedule.stage(builder,'有息负债期限结构',entries,refs,gap_reason='debt_tenor_subclass_not_verified')
        if new_all and new_due and totals.get('component_periods'):
            keys=('bank','bank_current','bonds','bonds_current','lease','lease_current','interest','current')
            debt.component_periods.table_disclosure(builder,schedule.schedule_context(sources,t),totals,keys,unit,
                                                    rows[-1][pairs['short'][0]],end)
        from .direct_bank_type_balances import APPROXIMATE
        approximations={loc for _,loc,old,new,_ in entries if new.startswith(APPROXIMATE) or old.startswith(APPROXIMATE)}
        for op in builder.operations:
            if op['location'] in approximations:
                op.update(host_authorized=True,field_binding=dict(kind='published_contract_estimate',old=op['old'],new=op['new']))
        return maturity_basis
    except AmbiguousNote:
        builder.limits.append(dict(location=f'docx/table/{t["index"]}',reason='debt_tenor_controls_unverified'))
