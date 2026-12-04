"""Reconcile outstanding bond carrying values across issuance, repayment and maturity schedules."""
import re
from datetime import date
from decimal import Decimal

from . import direct_note_schedule_rollforward as schedule
from . import direct_receivable_concentration as ranked
from .direct_asset_note_disclosures import current_balances
from .direct_component_note import AmbiguousNote, EMPTY, cent, cover_refs, reference, relevant_schedules, require
from .direct_liability_notes import DUE, dates_of, due_values, note_groups, printed_rows
from .direct_narrative_series import agrees
from .direct_source_facts import UNIT_SCALE,amount,compact,periods


OPEN_HEAD=('债券名称','面值','发行日期','债券期限','发行金额','年初余额(含一年内到期)')
FLOW_HEAD=('债券名称','本期发行','溢折价摊销','本期偿还','一年内到期非流动负债','期末余额')
TERM_GAP='（发行期限与本期附注所列日期不同，待核）'


def term_dates(line):
    """Return two real contractual dates, independent of date separator."""
    fmt=r'((?:19|20)\d\d)[年.\-/](\d{1,2})[月.\-/](\d{1,2})日?'
    tokens=re.fullmatch(fmt+r'(?:至|到|[-—–~～])'+fmt,compact(line))
    require(tokens)
    parts=[int(x) for x in tokens.groups()]
    try:
        start,end=date(*parts[:3]),date(*parts[3:])
    except ValueError:
        require(False)
    require(start<end)
    return start,end


def schedule_groups(sources,end):
    found=[]
    for rel,blocks in sources.notes:
        cover=cover_refs(blocks,sources.issuer,end)
        if not cover:
            continue
        # These labels introduce a horizontally split schedule. Other declarations
        # stay in the stream so their period, scope and units are still checked.
        skipped={b['index'] for b in blocks if compact(b.get('text','')) in
                 ('应付债券的增减变动','应付债券增减变动','接上表:(续)','续表:(续)')}
        kept=[b for b in blocks if b['index'] not in skipped]
        groups=relevant_schedules(kept,sources.issuer,'应付债券',None,end,item_schedule='summary',
                                  classify=lambda _:None)
        for g in groups:
            require(len(g['summary'])==1)
            entries=g['summary'][0]
            require(entries)
            lower=max(g['refs']);upper=max(t['index'] for t,_,_ in entries)
            refs={f'{rel}#docx/p/{i}' for i in [*cover,*g['refs'],*(i for i in skipped if lower<i<upper)]}
            found.append((rel,entries,refs))
    require(len(found)==1)
    return found[0]


def columns(rel,entries,shape,numeric,refs):
    parts=[entry for entry in entries if tuple(compact(s) for s in entry[0]['rows'][0])==shape]
    head,unit,rows=ranked.schedule_rows(rel,parts,refs)
    ranked.cite(rel,parts,rows,list(range(len(head))),refs)
    result={}
    for _,_,row in rows:
        key=compact(row[0])
        require(key and key not in result)
        fields={}
        for c in numeric:
            val=amount(row[c])
            require(val is not None or compact(row[c]) in EMPTY)
            fields[c]=val*unit if val is not None else None
        result[key]=(fields,row)
    require(list(result)[-1]=='合计' and len(result)>1)
    total,_=result.pop('合计')
    for c in numeric:
        values=[fields[c] for fields,_ in result.values() if fields[c] is not None]
        require(sum(values)==(total[c] or 0) and (not values or total[c] is not None or all(v==0 for v in values)))
    return result,total


def read_balances(sources,end):
    rel,entries,refs=schedule_groups(sources,end)
    opening,base_totals=columns(rel,entries,OPEN_HEAD,(1,4,5),refs)
    flows,flow_totals=columns(rel,entries,FLOW_HEAD,(1,2,3,4,5),refs)
    require(set(opening)==set(flows))
    noncurrent,book=current_balances(sources,'应付债券',end)
    current,due_book=current_balances(sources,DUE,end)
    due_rel,group,due_refs=note_groups(sources,DUE,end)
    require(due_rel==rel)
    refs.update(book|due_book|due_refs)
    due=printed_rows(rel,group['summary'][0],refs)
    due_bonds=due.get('一年内到期的应付债券')
    require(due_bonds and all(v is not None for v in due_bonds))
    parents=[pair for key,pair in due.items() if key.startswith('一年内到期的') or key=='应付利息']
    require(all(cent(sum(pair[i] for pair in parents if pair[i] is not None))==cent(v) for i,v in enumerate(current)))
    require(due['合计'][0]==current[0] and flow_totals[4]==due_bonds[0] and flow_totals[5]==noncurrent[0])
    if cent(due['合计'][1])!=cent(current[1]):
        # A conflicting printed opening total can be isolated only when the original
        # schedule independently reproduces that exact discrepancy and every component.
        proofs=[]
        for table in sources.blocks.values():
            if not table.get('rows'):
                continue
            try:
                topic,kind,unit,local,_=schedule.historical_context(sources,table)
            except AmbiguousNote:
                continue
            if (topic,kind)!=(DUE,'liability_detail'):
                continue
            axis=dates_of(table)
            old=[day for day in axis if sources.series.pairs.get(('consolidated',day))==end and day!=end]
            require(len(old)==1)
            _,_,difference=due_values(sources,table,unit,local,axis,old[0],end)
            require(difference and Decimal(difference['published_opening_total'])==cent(due['合计'][1]))
            proofs.append(local)
        require(len(proofs)==1)
        refs.update(proofs[0])
    require(base_totals[5]==noncurrent[1]+due_bonds[1])
    members={}
    for name,(opening_fields,raw) in opening.items():
        face,issued,first=(opening_fields[i] for i in (1,4,5))
        require(face is not None and face>0 and issued is not None and issued>0)
        movements,_=flows[name]
        issue,amort,repaid,short,long=(movements[i] for i in range(1,6))
        require(first is not None or issue is not None)
        require(all(v is None or v>=0 for v in (first,issue,repaid,short,long)))
        # A blank is supported only in a reconciled rollforward whose remaining
        # side is known, including a fully repaid bond with no residual balance.
        total=(first or 0)+(issue or 0)+(amort or 0)-(repaid or 0)
        require(total>=0 and total==(short or 0)+(long or 0) and (short is not None or long is not None or repaid))
        term=term_dates(raw[3])
        issued_on=periods(raw[2])
        require(len(issued_on)==1 and issued_on[0][1]=='point' and
                issued_on[0][0]<=min(end,term[1].isoformat()) and term[0].isoformat()<=end)
        members[name]=dict(current=short or Decimal(0),noncurrent=long or Decimal(0),total=total,
                           face=face,issue_amount=issued,term=term)
    schedule.actual_sources(sources,refs)
    return members,refs


def issuer_names(sources,refs):
    names={sources.issuer,'发行人','本公司'}
    meanings={}
    for table in sources.blocks.values():
        for r,row in enumerate(table.get('rows',())):
            if len(row)!=3 or compact(row[1])!='指':
                continue
            labels=set(re.split(r'[/、,]',compact(row[0])))
            for label in labels:
                meanings.setdefault(label,set()).add(compact(row[2]))
            if '发行人' in labels and compact(row[2])==sources.issuer:
                names.update(labels)
                refs.update(reference(sources.base,table,r,c,True) for c in range(3))
    return {n for n in names if n and meanings.get(n,{sources.issuer})=={sources.issuer}}


def bind(builder,sources,table,unit,refs,idx):
    from .direct_obligations import relabel
    title=sources.blocks[idx]['text']
    stamp=periods(title)
    require(len(stamp)==1 and stamp[0][1]=='point')
    day=stamp[0][0]
    dates=[(before,after) for (scope,before),after in sources.series.pairs.items()
           if scope=='consolidated' and before!=after and day in (before,after)]
    require(len(dates)==1)
    before,end=dates[0]
    rows=table['rows']
    require(len(rows)>=3 and [compact(x) for x in rows[0]]==['债券名称','发行人','发行期限','发行规模','发行利率','债券净额']
            and all(len(r)==6 for r in rows) and compact(rows[-1][0])=='合计')
    names=issuer_names(sources,refs)
    labels=[compact(r[0]) for r in rows[1:-1]]
    refs.update(reference(sources.base,table,r,c,True) for r,row in enumerate(rows) for c in range(len(row)))
    loc=lambda r,c: reference(sources.base,table,r,c).split('#',1)[1]
    try:
        require(all(labels) and len(labels)==len(set(labels)) and all(compact(row[1]) in names for row in rows[1:-1]))
        members,proof=read_balances(sources,end)
        refs.update(proof)
        outstanding={k for k,v in members.items() if v['total']>0}
        require(set(labels)==outstanding)
        for row,key in zip(rows[1:-1],labels):
            require(agrees(members[key]['face']/UNIT_SCALE[unit],row[3]) and
                    agrees(members[key]['issue_amount']/UNIT_SCALE[unit],row[3]))
    except AmbiguousNote:
        if day==end:
            missing=[reference(sources.base,table,r,5) for r in range(1,len(rows))]
            schedule.verify_existing_column(builder,sources,table,idx,'存续债券',refs,end,5,[],missing)
        else:
            schedule.retain_table(builder,table,idx,'outstanding_bond_values_unverified',refs)
        return
    if day!=end:
        prior=[amount(row[5]) for row in rows[1:]]
        require(all(v is not None and v>=0 for v in prior) and ranked.compatible_rounded_sum(prior[:-1],prior[-1]))
    term_changes=[]
    for r,key in enumerate(labels,1):
        printed=rows[r][2]
        raw=printed.removesuffix(TERM_GAP)
        conflict=term_dates(raw)!=members[key]['term']
        if conflict or printed!=raw:
            term_changes.append((r,raw+TERM_GAP if conflict else raw,conflict))
    balances=[members[k]['total'] for k in labels]
    balances.append(sum(balances))
    if day==end:
        missing=[]; mismatch=[]
        for r,v in enumerate(balances,1):
            printed=rows[r][5]
            where=reference(sources.base,table,r,5)
            if amount(printed) is None:
                missing.append(where)
            elif not agrees(v/UNIT_SCALE[unit],printed):
                mismatch.append(where)
        schedule.verify_existing_column(builder,sources,table,idx,'存续债券',refs,end,5,mismatch,missing)
    else:
        entries=[('period_header',f'docx/p/{idx}',title,relabel(title,before,end,'point'),None)]
        for r,v in enumerate(balances,1):
            old=rows[r][5]
            entries.append(('table_cell',loc(r,5),old,schedule.balance_display(sources,table,r,5,v,unit,refs),None))
        schedule.stage(builder,'存续债券',entries,refs)
    for r,new,conflict in term_changes:
        old=rows[r][2]
        reason='bond_issue_term_differs_between_sources' if conflict else 'bond_issue_term_reconciled'
        builder.add('unchanged' if old==new else 'ready','table_cell',loc(r,2),old,reason,refs=sorted(refs),new=new,
                    extra=dict(statement_schedule='存续债券',disclosed_gap=conflict))
        if old!=new:
            builder.operations[-1].update(host_authorized=True,field_binding=dict(kind='retained_bond_term',old=old,new=new))
        if conflict:
            builder.limits.append(dict(location=loc(r,2),reason=reason,evidence=sorted(refs)))
