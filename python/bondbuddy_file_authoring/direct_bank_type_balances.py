"""Bind issuer-specific bank classifications to its complete historical and current loan portfolios."""
import re
from dataclasses import dataclass
from decimal import Decimal
from .direct_component_note import AmbiguousNote, EMPTY, require
from .direct_financial_ratio_schedules import attached_basis
from .direct_loan_inventory import inventory
from .direct_narrative_series import agrees
from .direct_note_schedule_rollforward import actual_sources,header_basis_safe
from .direct_source_facts import UNIT_SCALE,amount,compact

BANK='银行贷款'
OTHER='其他银行'
GROUPS=('政策性银行','国有六大行','股份制银行','地方城商行','地方农商行',OTHER)
FEN=Decimal('.01')
ZERO=Decimal(0)
BANK_ID=re.compile(r'(?P<name>[\u3400-\u9fff]{1,30}?银行)(?P<legal>股份有限公司|有限责任公司|有限公司)?(?P<branch>[\u3400-\u9fff]{0,20}(?:分行|支行|营业部))?')
LOAN_TITLE=r'表\d+(?:[-.－]\d+)*[、.:]?(?:截至|截止至|截止)(?:19|20)\d{2}年\d{1,2}月(?:末|\d{1,2}日)发行人(?:合并(?:口径)?)?'

@dataclass(frozen=True)
class Balance:
    value:Decimal=ZERO
    error:Decimal=ZERO

    def add(self,other):
        return Balance(self.value+other.value,self.error+other.error)

    def difference(self,other):
        return Balance(self.value-other.value,self.error+other.error)

    def bounds(self):
        return max(ZERO,self.value-self.error),self.value+self.error

def measured(value,quantum):
    require(value is not None and value>=0 and quantum>0)
    return Balance(value,quantum/2 if quantum>FEN else ZERO)
def printed(value,scale):
    num=amount(value)
    require(num is not None)
    quantum=Decimal(1).scaleb(num.as_tuple().exponent)*scale
    return measured(num*scale,quantum)
def identity(value):
    match=BANK_ID.fullmatch(compact(value))
    require(match and '银行' not in match['name'][:-2] and
            not any(x in (match['branch'] or '') for x in ('银行','公司','集团')))
    return match['name']+(match['legal'] or '')
def add_pair(book,key,full,short):
    prev=book.get(key,(Balance(),Balance()))
    book[key]=(prev[0].add(full),prev[1].add(short))
def sums(values):
    total=Balance()
    for v in values:total=total.add(v)
    return total
def near(x,gate):
    return abs(x.value-gate)<=x.error+FEN
def known_label(raw):
    return compact(raw).removeprefix('其中:')

def unambiguous_loan_headers(table):
    from .direct_debt_disclosures import field_map
    from .direct_debt_tenor import loan_headers
    rows=loan_headers(table)
    if rows and 'borrower' in field_map(rows[0]):
        fields=[field for cell in rows[0] for field in field_map([cell])]
        require(len(fields)==len(set(fields)))
    return rows

def parse_classes(t,pairs,before,end):
    names=[known_label(r[0]) for r in t['rows']]
    require(all(names.count(k)==1 for k in (*GROUPS,BANK,'债券融资')))
    positions=[names.index(k) for k in GROUPS]; first=positions[0]
    require(tuple(names[first:first+len(GROUPS)])==GROUPS and first+len(GROUPS)==names.index('债券融资'))
    bank=names.index(BANK)
    require(names[bank+1:first] in ([],['其中担保贷款'],['担保贷款']))
    require(compact(t['rows'][first][0]).startswith('其中:'))
    if first==bank+2:
        # A printed comparative where lending by bank type exceeds guaranteed
        # loans distinguishes the whole bank portfolio from the security subset.
        independent=False
        for day,(ac,_) in pairs.items():
            if day in ('short',before,end):continue
            bank_total=amount(t['rows'][bank][ac]);assured=amount(t['rows'][bank+1][ac])
            values=[amount(t['rows'][r][ac]) for r in positions]
            if bank_total and assured is not None and assured<bank_total and sum(v for v in values if v is not None)>assured:
                independent=True
        require(independent)
    return dict(zip(GROUPS,positions))
def history(sources,tables,before,refs):
    from .direct_debt_tenor import caption_and_unit,physical,loan_headers
    result={}
    for kind in ('short','long'):
        chosen=[(t,u,f) for t,k,u,f,_ in tables if k==kind]
        require(len(chosen)==1)
        tab,unit,fields=chosen[0];pattern=re.compile(LOAN_TITLE+('短期' if kind=='short' else '长期')+r'借款明细(?:情况)?表?')
        declared,evidence,_,day=caption_and_unit(sources,tab,pattern,before)
        require(unit==declared and day==before and 'gross' in fields and 'lender' in fields and
                (kind=='short' or 'net' in fields) and header_basis_safe(unambiguous_loan_headers(tab),sources.issuer,'consolidated',unit))
        notes=list(attached_basis(sources,tab,through_section=True))
        require(header_basis_safe([[s] for _,s in notes],sources.issuer,'consolidated',unit))
        refs.update(evidence);refs.update(sources.para(i) for i,_ in notes)
        rows=tab['rows'];columns=[fields[k] for k in (('lender','borrower','gross') if kind=='short' else ('lender','borrower','gross','net'))]
        require(any(compact(x) in ('合计','总计') for x in rows[-1][:max(columns)]))
        refs.update(physical(sources,tab,0,c,True) for c in columns)
        class_amounts=[[],[]]
        for r,row in enumerate(rows[1:-1],1):
            require(all(c<len(row) for c in columns) and compact(row[fields['borrower']]))
            lender=identity(row[fields['lender']]);gross=printed(row[fields['gross']],UNIT_SCALE[unit]); due=gross
            if kind=='long':
                net=printed(row[fields['net']],UNIT_SCALE[unit]);due=gross.difference(net);require(due.value>=0)
                class_amounts[1].append(net)
            add_pair(result,lender,gross,due)
            refs.update(physical(sources,tab,r,c) for c in columns);class_amounts[0].append(gross)
        for k,vals in zip(('gross','net'),class_amounts):
            if not vals:continue
            c=fields[k]
            # Merged totals can have fewer physical cells. Logical source coordinates retain their meaning.
            total=printed(rows[-1][c],UNIT_SCALE[unit])
            require(abs(sums(vals).value-total.value)<=sums(vals).error+total.error+FEN)
            refs.add(physical(sources,tab,len(rows)-1,c))
    return result
def latest(index,refs):
    req={'short','long'}
    require(index and all(index['verified'].get(k) and index.get(k) for k in req))
    result={}
    for kind in req:
        for entry in index[kind]:
            require(not entry.get('conflict') and entry.get('borrower') and entry.get('lender'))
            lender=identity(entry['lender']);gross=measured(entry.get('gross'),entry.get('gross_quantum',0));due=gross
            if kind=='long':
                net=measured(entry.get('net'),entry.get('net_quantum',0));due=gross.difference(net)
                require(due.value>=0)
                if entry.get('current') is not None:
                    listed=measured(entry['current'],entry.get('current_quantum',0))
                    require(abs(listed.value-due.value)<=listed.error+due.error)
                    due=listed
            add_pair(result,lender,gross,due);refs.update(entry['evidence'])
    return result

def interval_matches(value,divisor,sample):
    if compact(sample) in EMPTY:return True
    target=amount(compact(sample).removeprefix(APPROXIMATE).rstrip('%'));require(target is not None)
    half=Decimal(1).scaleb(target.as_tuple().exponent)/2
    low,high=value.bounds()
    return low/divisor<=target+half and high/divisor>=target-half

def memberships(old,current,tests):
    names=sorted(old);require(names and set(current)<=set(old) and len(names)<=16)
    group_candidates={k:[] for k in tests};full=(1<<len(names))-1
    # Compute each subset once for both periods, then find disjoint partitions.
    history=[(Balance(),Balance())];present=[(Balance(),Balance())]
    for name in names:
        for out,bank in ((history,old[name]),(present,current.get(name,(Balance(),Balance())))):
            out.extend([(pair[0].add(bank[0]),pair[1].add(bank[1])) for pair in out[:]])
    for label,check in tests.items():
        if label==OTHER:continue
        for mask,pair in enumerate(history):
            if all(interval_matches(pair[axis],div,sample) for axis,div,sample in check):
                group_candidates[label].append(mask)
        require(group_candidates[label])
    labels=sorted((k for k in tests if k!=OTHER),key=lambda k:len(group_candidates[k]))
    results={k:set() for k in tests};steps=0
    def search(i,used,choices):
        nonlocal steps
        if i==len(labels):
            unused=full^used
            if all(interval_matches(history[unused][axis],div,sample) for axis,div,sample in tests[OTHER]):
                for k,mask in zip([*labels,OTHER],[*choices,unused]):results[k].add((history[mask],present[mask]))
            return
        for mask in group_candidates[labels[i]]:
            steps+=1;require(steps<=500000)
            if not used & mask:search(i+1,used|mask,[*choices,mask])
    search(0,0,[]);require(all(results.values()))
    return results

APPROXIMATE='按附注已披露金额合计约'

def render(state,axis,div,sample,allow_approximate=False):
    from .direct_obligations import shown
    lower=min(pair[axis].bounds()[0] for _,pair in state)/div
    upper=max(pair[axis].bounds()[1] for _,pair in state)/div
    style=compact(sample).removeprefix(APPROXIMATE)
    suffix='%' if style.endswith('%') else ''
    values=[shown(dict(value=n,unit='元'),'元',style.rstrip('%'))+suffix for n in (lower,upper)]
    if values[0]==values[1]:return values[0]
    original=amount(style);centers={pair[axis].value/div for _,pair in state}
    if allow_approximate and original is not None and not suffix and len(centers)==1:
        # A common sum of the published figures can still have multiple
        # possible rounded exact balances. Label the published-basis estimate.
        step=Decimal(1).scaleb(original.as_tuple().exponent)
        if upper-lower<step and amount(values[1])-amount(values[0])==step:
            return APPROXIMATE+shown(dict(value=centers.pop(),unit='元'),'元',style)
    return None
def enrich(sources,t,tables,index,pairs,before,end,unit,old_all,old_due,new_all,new_due,data,refs,caption_day=None):
    from .direct_debt_tenor import loan_headers,physical
    try:
        require(before in pairs and new_all.get('合计') and new_due.get('合计'))
        positions=parse_classes(t,pairs,before,end);rows=t['rows']; local=set()
        bank_row=next(r for r,row in enumerate(rows) if known_label(row[0])==BANK)
        old=history(sources,tables,before,local);now=latest(index,local)
        require(None not in local)
        for portfolio,controls in ((old,(old_all[BANK],old_due[BANK])),(now,(new_all[BANK],new_due[BANK]))):
            require(all(near(sums(p[axis] for p in portfolio.values()),v) for axis,v in enumerate(controls)))
        decl=list(attached_basis(sources,t,through_section=True));require(header_basis_safe([[s] for _,s in decl],sources.issuer,'consolidated',unit))
        local.update(sources.para(i) for i,_ in decl)
        actual_sources(sources,local,header_reader=unambiguous_loan_headers)
        trials={}
        for label,r in positions.items():
            trials[label]=[]
            for role,axis,total in ((before,0,old_all['合计']),('short',1,old_due['合计'])):
                if role=='short' and end in pairs and caption_day!=before:continue
                ac,sc=pairs[role]
                trials[label].extend([(axis,Decimal(UNIT_SCALE[unit]),rows[r][ac]),(axis,total/100,rows[r][sc])])
            for rr in (r,bank_row):
                local.update(physical(sources,t,rr,c) for c in range(len(rows[rr])))
        assignments=memberships(old,now,trials)
    except AmbiguousNote:return
    for label,r in positions.items():
        for role,axis,den in ((end if end in pairs else before,0,new_all['合计']),('short',1,new_due['合计'])):
            if role=='short' and end in pairs and caption_day==before:continue
            for c,div in zip(pairs[role],(Decimal(UNIT_SCALE[unit]),den/100)):
                original=rows[r][c]
                value=render(assignments[label],axis,div,original,c==pairs[role][0])
                if value is None:continue
                if end not in pairs:
                    data[r,c]=(original,value,None)
                elif value.startswith(APPROXIMATE):
                    if agrees(amount(value.removeprefix(APPROXIMATE)),compact(original).removeprefix(APPROXIMATE)):
                        data[r,c]=(original,value,None)
                elif agrees(amount(value.rstrip('%')),compact(original).removeprefix(APPROXIMATE).rstrip('%')):
                    data[r,c]=(original,original,None)
    refs.update(local)
    return assignments


def preserve_unnamed_template(sources,table,data,refs):
    from .direct_debt_tenor import physical
    rows=table['rows']
    targets=[r for r,row in enumerate(rows) if compact(row[0])=='其中:请按企业实际情况列举具体构成']
    if len(targets)!=1:return
    r=targets[0]
    if not r or compact(rows[r-1][0])!='其他融资' or any(compact(v) not in EMPTY for v in rows[r][1:]):return
    refs.add(physical(sources,table,r-1,0))
    for c,raw in enumerate(rows[r]):
        refs.add(physical(sources,table,r,c))
        if (r,c) in data:data[r,c]=(raw,raw,None)
