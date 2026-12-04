"""Reproduce the profitability formulas printed by the issuer from dated primary statements."""
import re
from datetime import date
from urllib.parse import quote, unquote

from openpyxl import load_workbook
from openpyxl.utils.cell import coordinate_to_tuple, get_column_letter

from .direct_component_note import AmbiguousNote, cent, require
from .direct_component_share import surrounding
from .direct_narrative_series import NON_STATUTORY, OTHER_COMPANY, THIRD_PARTY
from .direct_obligations_narrative import numeric
from .direct_source_facts import (FOREIGN, HEADERS, SUBJECT, UNIT, UNIT_SCALE, amount, checked_path,
                                  compact, label_key, periods, scopes)


FORMULAS = {
    '营业毛利率': '(营业收入-营业成本)/营业收入',
    '平均总资产收益率': '净利润/总资产平均余额',
    '加权平均净资产收益率': '净利润/净资产平均余额',
}
EQUITY = '所有者权益合计'
BALANCE = {'资产总计','负债合计',EQUITY}
OPEN = {'年初余额','期初余额','年初数','期初数','上年末余额','上年年末余额'}
CLOSE = {'期末余额','期末数','期末'}
FLOW = {'本期金额','本期发生额','本期数','本期','本年累计数','本年累计'}


def definitions(sources,label,scope):
    refs = set()
    preceding = []
    for pos,b in sources.blocks.items():
        if 'rows' in b:
            preceding = [b]
            continue
        line = compact(b.get('text'))
        if not line:
            continue
        section = b.get('entity_section')
        expression = re.sub(r'^(?:\d+[.、]|\(\d+\))','',line).rstrip('。;')
        if not expression.startswith(label+'=') or section and section['name']!=sources.issuer:
            preceding.append(b)
            continue
        table = preceding[0] if preceding and 'rows' in preceding[0] else None
        before = preceding[1:] if table else preceding
        note_lines = [compact(v['text']) for v in before]
        # A previous section's table cannot grant authority across intervening prose.
        attached = table and all('=' in s or re.fullmatch(r'(?:注:?|说明:?)?(?:上述.{0,15})?(?:各?指标的?)?'
            r'(?:具体)?(?:计算公式(?:如下)?)?[:。]?',s) for s in note_lines)
        if attached and any(compact(v[0]).removesuffix('(%)')==label for v in table['rows'] if v):
            context = surrounding(sources.blocks,table['index'])
            owners = [(n,s) for n,s in context if re.search('财务指标|盈利能力指标',s)]
        else:
            owners = [(v['index'],s) for v,s in zip(before,note_lines) if
                      re.fullmatch(r'(?:发行人|本集团|'+re.escape(sources.issuer)+r')(?:合并|母公司)(?:口径)?'
                                   r'(?:财务指标|盈利能力指标)(?:的)?(?:计算)?公式(?:如下)?[:。]?',s)]
        if owners:
            owner,title = owners[-1]
            owner_text=title.replace(sources.issuer,'发行人')
            if not any(pattern.search(owner_text) for pattern in (NON_STATUTORY,OTHER_COMPANY,THIRD_PARTY)):
                explicit = scopes(title)
                inherited = not explicit and bool(sources.scope_refs) and scope=='consolidated'
                if explicit=={scope} or inherited:
                    rhs = re.sub(r'(?:[×*]100%)$','',expression.split('=',1)[1])
                    require(rhs==FORMULAS[label])
                    refs.update((sources.para(pos),sources.para(owner)))
                    if inherited:
                        refs.update(sources.scope_refs)
        preceding.append(b)
    require(refs)
    return refs


def workbook_rows(sources,rel,requested=None):
    cache = sources.__dict__.setdefault('_income_workbook_rows',{})
    if rel not in cache or requested and requested not in cache[rel]:
        material = next(m for m in sources.data['materials'] if m['path']==rel)
        wb = load_workbook(checked_path(sources.root,rel,material['sha256']),read_only=True,data_only=True)
        try:
            # Load only the named financial statement tabs, each at most once in this run.
            found=cache.setdefault(rel,{})
            for ws in wb:
                if ws.title in found:
                    continue
                if ws.title==requested or any(k in ws.title for k in ('资产负债','利润表','损益表','权益变动表')):
                    found[ws.title]=list(ws.values)
                elif any('权益变动表' in compact(v) for row in ws.iter_rows(max_row=3,values_only=True) for v in row):
                    found[ws.title]=list(ws.values)
        finally:
            wb.close()
    return cache[rel]


def cell(prefix,r,c):
    return f'{prefix}/{get_column_letter(c+1)}{r+1}'


def header_matches(v,f,day,kind):
    found = [(d,k) for d,k,_ in periods(v)]
    if found:
        return found==[(f['period'],kind)]
    v=compact(v)
    if kind=='flow':
        return v in FLOW and f['period']==day
    return (v in CLOSE and f['period']==day or
            v in OPEN and f['period']==f'{date.fromisoformat(day).year-1}-12-31')


def book_proof(sources,f,key,day,kind,topic=None):
    from .direct_note_schedule_rollforward import header_basis_safe
    rel,suffix = f['source'].split('#xlsx/')
    sheet,address = suffix.rsplit('/',1)
    rows = workbook_rows(sources,rel,unquote(sheet)).get(unquote(sheet))
    require(rows)
    r,c = (n-1 for n in coordinate_to_tuple(address))
    require(c<len(rows[r]) and amount(rows[r][c])==amount(f['value']))
    labels = [i for i,v in enumerate(rows[r][:c]) if label_key(v)==key]
    require(len(labels)==1)
    label = labels[0]
    headers = [i for i,row in enumerate(rows[:r]) if c<len(row) and compact(row[label]) in HEADERS]
    require(headers)
    h=headers[-1]
    require(header_matches(rows[h][c],f,day,kind))
    prefix=f['source'].rsplit('/',1)[0]
    refs={f['source'],*f['issuer_statement_evidence'],cell(prefix,h,c),cell(prefix,r,label)}
    statement='现金流量表' if topic=='cashflow' else '资产负债表' if kind=='point' else '(?:利润表|损益表)'
    headings=[(i,j,compact(v)) for i,row in enumerate(rows[:h]) for j,v in enumerate(row)
              if re.search(statement,compact(v))]
    require(headings)
    top,tc,title=headings[-1]
    require(scopes(title)=={f['scope']} and re.fullmatch(r'(?:发行人)?(?:合并|母公司)(?:财务)?'+statement+
            r'(?:\(续(?:表)?\))?',title.replace(sources.issuer,'发行人')))
    require(header_basis_safe([*rows[top:h],[rows[h][label],rows[h][c]]],sources.issuer,f['scope'],f['unit']))
    refs.add(cell(prefix,top,tc))
    units,dates=set(),set()
    owners=[]
    for i,row in enumerate(rows[top:h],top):
        for j,v in enumerate(row):
            s=compact(v)
            if owner:=SUBJECT.search(s):
                owners.append(owner[1])
                refs.add(cell(prefix,i,j))
            if UNIT.search(s) or periods(s):
                require(not FOREIGN.search(s))
                units.update(UNIT.findall(s))
                dates.update(d for d,_,_ in periods(s))
                refs.add(cell(prefix,i,j))
    require(set(owners)=={sources.issuer} and units=={f['unit']} and dates=={day})
    return refs


def historic_proof(sources,f,key,kind):
    n,r,p = map(int,f['source'].rsplit('/',3)[1:])
    table=sources.blocks[n]
    columns=[c for c,v in enumerate(table['source_coords'][r]) if v==p]
    require(len(columns)==1)
    c=columns[0]
    row=table['rows'][r]
    labels=[i for i,v in enumerate(row[:c]) if label_key(v)==key]
    headers=[i for i,v in enumerate(table['rows'][:r]) if c<len(v) and
             [(d,k) for d,k,_ in periods(v[c])]==[(f['period'],kind)]]
    require(len(labels)==len(headers)==1 and amount(row[c])==amount(f['value']))
    units=[(i,u) for i,s in surrounding(sources.blocks,n) for u in UNIT.findall(s) if not FOREIGN.search(s)]
    require(units and {u for i,u in units}=={f['unit']})
    return {f['source'],*f['issuer_statement_evidence'],sources.cell(table,r,labels[0]),sources.cell(table,headers[0],c),
            *(sources.para(i) for i,u in units)}


def read_fact(sources,key,scope,period,day,current,refs,*,optional=False,topic=None):
    topic=topic or ('balance' if key in BALANCE else 'income')
    kind='point' if topic=='balance' else 'flow'
    if current:
        hits=[f for f in sources.series.formal_current(key,scope,period,kind,topic) if '#xlsx/' in f['source']]
    else:
        hits=[f for f in sources.series.original.get(key,()) if f['topic']==topic and
              sources.series.index.bound(f,scope,period,kind)]
    if not hits and optional:
        return None
    require(len(hits)==1)
    f=hits[0]
    refs.update(book_proof(sources,f,key,day,kind,topic) if current else historic_proof(sources,f,key,kind))
    return numeric(f),f


def equity_rollforward(sources,rel,scope,day,refs,component=None):
    from .direct_note_schedule_rollforward import header_basis_safe
    prefix_scope='合并' if scope=='consolidated' else '母公司'
    title=re.compile(r'(?:表?\d+(?:[-.]\d+)*[.:、]?)?(?:发行人)?'+prefix_scope+r'(?:所有者|股东)?权益变动表(?:\(续\))?')
    matches=[]
    for name,rows in workbook_rows(sources,rel).items():
        if not any(title.fullmatch(compact(v).replace(sources.issuer,'发行人')) for row in rows[:3] for v in row):
            continue
        prefix=rel+'#xlsx/'+quote(name,safe='')
        for h,row in enumerate(rows):
            starts=[c for c,v in enumerate(row) if compact(v) in ('项目','项目名称')]
            for col,stop in zip(starts,[*starts[1:],len(row)] if starts else []):
                current=[c for c in range(col+1,stop) if [(d,k) for d,k,_ in periods(row[c])]==[(day,'flow')]
                         or compact(row[c]) in FLOW]
                if not current:
                    continue
                require(len(current)==1)
                header=[(i,c,compact(v)) for i,r in enumerate(rows[:h]) for c,v in enumerate(r[col:stop],col) if compact(v)]
                require(header_basis_safe([[text] for _,_,text in header]+[[row[col],row[current[0]]]],sources.issuer,scope))
                owners=[(i,c,t) for i,c,t in header if SUBJECT.search(t)]
                units=[(i,c,t) for i,c,t in header if UNIT.search(t)]
                dates=[(i,c,t) for i,c,t in header if periods(t)]
                titles=[(i,c,t) for i,c,t in header if '权益变动表' in t]
                require(owners and all(SUBJECT.search(t)[1]==sources.issuer for _,_,t in owners))
                require(titles and all(title.fullmatch(t.replace(sources.issuer,'发行人')) for _,_,t in titles))
                require(dates and {d for _,_,t in dates for d,k,_ in periods(t)}=={day})
                currency={u for _,_,t in units for u in UNIT.findall(t)}
                require(len(currency)==1 and not any(FOREIGN.search(t) for _,_,t in header))
                # The equity total is separate from the parent-interest subtotal.
                totals=[(i,c) for i,r in enumerate(rows[h+1:],h+1) for c in range(col+1,min(stop,len(r)))
                        if label_key(r[c])==EQUITY]
                require(len(totals)==1)
                ti,total=totals[0]
                selected=total
                if component:
                    hits=[(i,c) for i in range(h+1,min(ti+4,len(rows)))
                          for c in range(col+1,min(total,len(rows[i]))) if compact(rows[i][c])==component]
                    require(len(hits)==1)
                    cr,selected=hits[0];refs.add(cell(prefix,cr,selected))
                pairs=[]
                for names in [('本年年初余额','本期期初余额','期初余额'),('本年年末余额','本期期末余额','本期末余额','期末余额')]:
                    candidates=[(i,r) for i,r in enumerate(rows[ti+1:],ti+1) if len(r)>total and label_key(r[col]) in names]
                    require(len(candidates)==1)
                    i,r=candidates[0]
                    value=amount(r[selected])
                    require(value is not None)
                    pairs.append(value*UNIT_SCALE[next(iter(currency))])
                    refs.update((cell(prefix,i,col),cell(prefix,i,total),cell(prefix,i,selected)))
                refs.update(cell(prefix,i,c) for i,c,t in [*owners,*units,*dates,*titles])
                refs.update((cell(prefix,h,current[0]),cell(prefix,ti,total)))
                matches.append(pairs)
    require(len(matches)<=1)
    return matches[0] if matches else None


def equity_pair(sources,scope,opening,day,current,refs):
    dates=(opening,day)
    direct=[read_fact(sources,EQUITY,scope,d,day,current,refs,optional=True) for d in dates]
    if not current:
        require(all(direct))
        return [v for v,f in direct]
    complete=all(direct)
    assets=[read_fact(sources,'资产总计',scope,d,day,True,refs,optional=complete) for d in dates]
    liabilities=[read_fact(sources,'负债合计',scope,d,day,True,refs,optional=complete) for d in dates]
    files={x[1]['source'].split('#xlsx/')[0] for x in [*assets,*liabilities,*direct] if x}
    require(len(files)==1)
    roll=equity_rollforward(sources,files.pop(),scope,day,refs)
    require(roll or complete)
    for i,(assets_at_date,liabilities_at_date) in enumerate(zip(assets,liabilities)):
        witnesses=[v for v in (direct[i][0] if direct[i] else None,roll[i] if roll else None,
                    assets_at_date[0]-liabilities_at_date[0] if assets_at_date and liabilities_at_date else None) if v is not None]
        require(len({cent(v) for v in witnesses})==1)
    return roll if roll else [v for v,f in direct]


def evaluate(sources,label,scope,day,*,current):
    """Return one unannualized percentage and its original definition and physical statement cells."""
    if label not in FORMULAS or scope not in ('consolidated','parent'):
        return None
    cache=sources.__dict__.setdefault('_income_formula_results',{})
    key=(label,scope,day,current)
    if key not in cache:
        try:
            refs=definitions(sources,label,scope)
            if label=='营业毛利率':
                revenue=read_fact(sources,'营业收入',scope,day,day,current,refs)[0]
                cost=read_fact(sources,'营业成本',scope,day,day,current,refs)[0]
                numerator,denominator=revenue-cost,revenue
            else:
                opening=f'{date.fromisoformat(day).year-1}-12-31'
                numerator=read_fact(sources,'净利润',scope,day,day,current,refs)[0]
                pair=(equity_pair(sources,scope,opening,day,current,refs) if label=='加权平均净资产收益率' else
                      [read_fact(sources,'资产总计',scope,d,day,current,refs)[0] for d in (opening,day)])
                denominator=sum(pair)/2
            require(denominator>0)
            cache[key]=numerator*100/denominator,frozenset(refs)
        except AmbiguousNote:
            cache[key]=None
    result=cache[key]
    return (result[0],set(result[1])) if result else None
