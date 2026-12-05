"""Account combinations in an issuer's own formal financial statements."""
from decimal import Decimal
from urllib.parse import unquote
from openpyxl.utils.cell import coordinate_to_tuple
from .direct_component_note import AmbiguousNote,cent,require
from .direct_closed_statement_details import DASH
from .direct_financial_ratio_schedules import attached_basis,schedule_context
from .direct_income_formulas import cell,read_fact,workbook_rows
from .direct_narrative_series import agrees
from .direct_note_schedule_rollforward import header_basis_safe
from .direct_receivable_concentration import compatible_rounded_sum
from .direct_source_facts import UNIT_SCALE,amount,compact,label_key,periods
FX='汇率变动对现金的影响额'
BILLS='应付票据及应付账款'
CASH=('经营活动产生的现金流量净额','投资活动产生的现金流量净额','筹资活动产生的现金流量净额',
      '现金及现金等价物净增加额','期初现金及现金等价物余额','期末现金及现金等价物余额')
def only(labels,key):
    require(labels.count(key)==1)
    return labels.index(key)
def cash(sources,table,r,c,cols,meta,refs):
    rows=table['rows']; labels=[label_key(row[0]) for row in rows]
    target=[only(labels,k) for k in CASH]
    require(r==target[3]-1 and target[2]==r-1 and target[4:]==[target[3]+1,target[3]+2])
    for oc,(_,kind) in cols.items():
        require(kind=='flow')
        vals=[amount(rows[i][oc]) for i in target];raw=rows[r][oc];fx=amount(raw)
        require(all(v is not None for v in vals) and (fx is not None or compact(raw) in DASH))
        require(compatible_rounded_sum([*vals[:3],fx or Decimal('0.00')],vals[3]) and compatible_rounded_sum([vals[3],vals[4]],vals[5]))
        refs.update(sources.cell(table,i,col) for i in [*target,r] for col in (0,oc))
    # The historic statement and present signed statement must independently identify the same table.
    before,day,scope=(meta[k] for k in ('old_period','period','scope'))
    _,old=read_fact(sources,CASH[3],scope,before,before,False,refs,topic='cashflow')
    require(old['source']==sources.cell(table,target[3],c))
    facts=[read_fact(sources,k,scope,day,day,True,refs,topic='cashflow') for k in CASH]
    vals=[cent(n) for n,_ in facts];refs0=[f['source'] for _,f in facts]
    require(len({x.rsplit('/',1)[0] for x in refs0})==1 and len({coordinate_to_tuple(x.rsplit('/',1)[1])[1] for x in refs0})==1)
    anchor=facts[3][1];rel,suffix=anchor['source'].split('#xlsx/');sheet,addr=suffix.rsplit('/',1);prefix=anchor['source'].rsplit('/',1)[0]
    book=workbook_rows(sources,rel,unquote(sheet))[unquote(sheet)];cur,col=(n-1 for n in coordinate_to_tuple(addr))
    full='汇率变动对现金及现金等价物的影响';source_row=book[cur-1]
    require(label_key(source_row[0]) in (full,full+'额') and compact(source_row[col]) in DASH)
    require(vals[3]==vals[5]-vals[4] and vals[3]==sum(vals[:3]))
    refs.update((cell(prefix,cur-1,0),cell(prefix,cur-1,col)))
    return Decimal(0)
def payable(sources,table,r,c,cols,meta,refs):
    rows=table['rows'];labels=[label_key(row[0]) for row in rows]
    day,before,scope=(meta[k] for k in ('period','old_period','scope'));opening=str(int(day[:4])-1)+'-12-31'
    start=only(labels,'流动负债');stop=only(labels,'流动负债合计')
    require(start<r<stop and set(labels[start+1:stop]).isdisjoint({'应付账款','应付票据'}))
    dest=only([k[0] for k in cols.values()],opening);prior=list(cols)[dest]
    _,old=read_fact(sources,'流动负债合计',scope,before,before,False,refs,topic='balance')
    require(old['source']==sources.cell(table,stop,c))
    additions=[]
    for day0,hc in [(day,c),(opening,prior)]:
        total,anchor=read_fact(sources,'流动负债合计',scope,day0,day,True,refs,topic='balance')
        accounts,acc=read_fact(sources,'应付账款',scope,day0,day,True,refs,topic='balance')
        require(anchor['unit']==acc['unit']=='元' and anchor['source'].rsplit('/',1)[0]==acc['source'].rsplit('/',1)[0])
        rel,suffix=anchor['source'].split('#xlsx/');sheet,addr=suffix.rsplit('/',1);prefix=anchor['source'].rsplit('/',1)[0]
        book=workbook_rows(sources,rel,unquote(sheet))[unquote(sheet)];end,col=(n-1 for n in coordinate_to_tuple(addr))
        hits=[i for i in range(end) if label_key(book[i][0])=='流动负债'];require(hits)
        group=range(hits[-1]+1,end); keys=[label_key(book[i][0]) for i in group]
        br=group[only(keys,'应付票据')];ar=group[only(keys,'应付账款')]
        printed=amount(book[ar][col]);require(printed is not None and cent(accounts)==cent(printed) and compact(book[br][col]) in DASH)
        active={label_key(row[0]) for row in rows[start+1:stop] if row[0]}-{BILLS}
        for i in group:
            name=label_key(book[i][0])
            if name in active|{'应付票据','应付账款'}:continue
            raw=compact(book[i][0]);value=amount(book[i][col])
            if ((name in ('应付工资','应付福利费','职工奖励及福利基金','应交税金','应付股利') and
                 (raw.startswith(('其中:','#其中:')) or name=='应付福利费')) or value==0 or compact(book[i][col]) in DASH):
                refs.update((cell(prefix,i,0),cell(prefix,i,col)))
                continue
            require(False)
        values=[accounts]
        for name in active:
            vi=group[only(keys,name)];v=amount(book[vi][col])
            require(v is not None or compact(book[vi][col]) in DASH)
            if v is not None:values.append(v)
            refs.update((cell(prefix,vi,0),cell(prefix,vi,col)))
        require(sum(cent(v) for v in values)==cent(total))
        refs.update((cell(prefix,br,0),cell(prefix,br,col),cell(prefix,ar,0),cell(prefix,ar,col)))
        refs.update(sources.cell(table,i,j) for i in range(start,stop+1) for j in (0,hc))
        additions.append(accounts)
    require(agrees(additions[1]/UNIT_SCALE[meta['unit']],rows[r][prior]))
    return additions[0]
def proof(sources,table,r,c,cols,meta):
    from .direct_obligations import shown
    try:
        key=label_key(table['rows'][r][0]);topic=meta['topic'];scope=meta['scope'];unit=meta['unit']
        require(table.get('simple') and table.get('entity_section',{}).get('name') in (None,sources.issuer) and
                scope in ('consolidated','parent') and unit in UNIT_SCALE and meta['period'] not in {d for d,_ in cols.values()})
        ctx=[*schedule_context(sources,table),*attached_basis(sources,table,through_section=True)]
        require(header_basis_safe([table['rows'][0],*[[s] for _,s in ctx]],sources.issuer,scope,unit))
        refs={sources.para(i) for i,_ in ctx}
        if key==BILLS and topic=='balance':v=payable(sources,table,r,c,cols,meta,refs)
        elif key==FX and topic=='cashflow':v=cash(sources,table,r,c,cols,meta,refs)
        elif key=='库存股' and topic=='balance':
            from .direct_income_formulas import equity_rollforward
            from .direct_source_facts import checked_path
            from openpyxl import load_workbook
            day=meta['period'];opening=str(int(day[:4])-1)+'-12-31'
            require(compact(table['rows'][r][0])=='减:库存股')
            totals=[]
            balance_tabs=set()
            for date in (opening,day):
                assets,fact=read_fact(sources,'资产总计',scope,date,day,True,refs,topic='balance')
                debts,debt_row=read_fact(sources,'负债合计',scope,date,day,True,refs,topic='balance')
                balance_tabs.update(x['source'].rsplit('/',1)[0] for x in (fact,debt_row))
                totals.append(cent(assets-debts))
            require(len(balance_tabs)==1)
            rel=fact['source'].split('#xlsx/')[0];refset=set()
            confirmed,addr=debt_row['source'].split('#xlsx/')[1].rsplit('/',1)
            lines=workbook_rows(sources,rel,unquote(confirmed))[unquote(confirmed)]
            balance_row,target_col=(n-1 for n in coordinate_to_tuple(addr))
            found=[i for i in range(balance_row+1,len(lines)) if compact(lines[i][0])=='减:库存股']
            require(len(found)==1)
            source_value=compact(lines[found[0]][target_col])
            require(source_value in ('','#REF!'))
            balance_address=cell(debt_row['source'].rsplit('/',1)[0],found[0],target_col)
            reported=equity_rollforward(sources,rel,scope,day,refset)
            require(reported and [cent(x) for x in reported]==totals)
            components=equity_rollforward(sources,rel,scope,day,refset,component='减:库存股')
            require(components);prior,v=components
            require(source_value=='#REF!' or v==0)
            tabs={unquote(a.split('#xlsx/')[1].rsplit('/',1)[0]) for a in refset}
            rel_meta=next(m for m in sources.data['materials'] if m['path']==rel)
            wb=load_workbook(checked_path(sources.root,rel,rel_meta['sha256']),read_only=True,data_only=False)
            try:
                require(len(tabs)==1 and wb[tabs.pop()].sheet_state=='visible' and wb[unquote(confirmed)].sheet_state=='visible')
                if not source_value:
                    # data_only also returns None for a formula with no cached value.
                    raw_cell=wb[unquote(confirmed)].cell(found[0]+1,target_col+1)
                    require(raw_cell.value is None and raw_cell.data_type!='f')
            finally:wb.close()
            stamped=[col for col,(d,_) in cols.items() if d==opening];require(len(stamped)==1)
            previous=table['rows'][r][stamped[0]]
            require((agrees(prior/UNIT_SCALE[unit],previous) or prior==0 and compact(previous) in DASH) and v>=0)
            refs.update(refset);refs.add(balance_address);refs.update(sources.cell(table,r,col) for col in (0,c,stamped[0]))
        else:return None
        require(None not in refs)
        return shown(dict(value=v,unit='元'),unit,table['rows'][r][c]),sorted(refs)
    except AmbiguousNote:
        return None
