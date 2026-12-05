"""Export operating-row witnesses for narrative matching after the host has verified the table."""
from decimal import Decimal as D

from .direct_segment_note import METRICS,value_for
from .direct_source_facts import UNIT_SCALE,amount,compact


FIELD_ALIASES={
    '收入':('收入','营业收入'), '成本':('成本','营业成本'),
    '毛利润':('毛利润','毛利'), '毛利率':('毛利率',),
}
TOTAL_ALIASES={'收入':('营业收入',), '成本':('营业成本',),
               '毛利润':('营业毛利润','营业毛利'), '毛利率':('营业毛利率',)}
TOTAL={'合计','总计'}
DASH={'','-','—','–','－'}


def aliases_for(name,field):
    if name in TOTAL:
        return TOTAL_ALIASES[field]
    spellings=[name]
    if name.endswith('业务') and len(name)>2:
        spellings.append(name.removesuffix('业务'))
    return tuple(dict.fromkeys(stem+tail for stem in spellings for tail in FIELD_ALIASES[field]))


def label_text(raw):
    return compact(raw).removeprefix('其中:')


def measure_names(metric):
    return {'营业收入':(('amount','收入'),),'营业成本':(('amount','成本'),),
            '营业毛利润及毛利率':(('amount','毛利润'),('margin','毛利率'))}[metric]


def origins(sources,refs):
    """Only material identities actually cited by this verified fact can corroborate a duplicate."""
    manifest={m['path']:m['sha256'] for m in sources.data.get('materials',[]) if m.get('path') and m.get('sha256')}
    baseline=sources.data.get('baseline_sha256') or manifest.get(sources.base)
    external={ref.partition('#')[0] for ref in refs if ref.partition('#')[0] in manifest and
              ref.partition('#')[0]!=sources.base}
    if not baseline or not external:
        return ()
    return (baseline,*sorted({manifest[rel] for rel in external}))


def records_from_bound_table(sources,block,metric,unit,plan,witness,segments,member_refs):
    """Receive layout(), identify(), verified_rows() and refs from the *successful* bind invocation.

    witness[-1] must include the verified local subject, currency, caption and target-period evidence.
    No input is reparsed for authority. Preserve the pre-edit table's exact historical text/precision.
    """
    if metric not in METRICS or unit not in UNIT_SCALE or not plan or not witness:
        return []
    head,first,dated=plan
    scope,before,end,total,rate,common_refs=witness
    if not common_refs or before==end or before not in dated or end in dated:
        return []
    rows=block['rows']
    if compact(rows[-1][0]) not in TOTAL:
        return []
    items=[]
    for r in range(first,len(rows)):
        is_total=r==len(rows)-1
        if not is_total:
            if segments is None or not member_refs or len(segments)!=len(rows)-first-1:
                continue
            member,parent_idx=segments[r-first]
            if member is None or (parent_idx is not None and not 0<=parent_idx<r-first):
                continue
        else:
            member,parent_idx=None,None
        name=label_text(rows[r][0])
        parent=label_text(rows[first+parent_idx][0]) if parent_idx is not None else None
        common=set(common_refs)
        common.add(sources.cell(block,r,0))
        if not is_total:
            common.update(member_refs)
        if parent is not None:
            common.add(sources.cell(block,first+parent_idx,0))
        if None in common:
            continue
        fingerprint=origins(sources,common)
        if not fingerprint:
            continue
        for measure,field in measure_names(metric):
            quantity=total if measure=='amount' else rate
            if not is_total:
                quantity=value_for(member,metric,measure,total)
            if quantity is None:
                continue
            field_unit=unit if measure=='amount' else '%'
            normal=D(UNIT_SCALE[unit]) if measure=='amount' else D(1)
            history={}
            for day,cols in dated.items():
                c=cols.get(measure)
                if c is None or c>=len(rows[r]):
                    break
                header_ref=sources.cell(block,head,c)
                value_ref=sources.cell(block,r,c)
                if not header_ref or not value_ref:
                    break
                text=rows[r][c]
                parsed=amount(compact(text).removesuffix('%'))
                if parsed is None and compact(text) not in DASH:
                    break
                local={header_ref,value_ref,sources.cell(block,r,0)}
                if parent is not None:
                    local.add(sources.cell(block,first+parent_idx,0))
                if first>head+1:
                    subhead=sources.cell(block,head+1,c)
                    if not subhead:
                        break
                    local.add(subhead)
                history[day]=dict(value=parsed,unit=field_unit,printed=text,refs=tuple(sorted(local)))
            if len(history)!=len(dated):
                continue
            row_ref=sources.cell(block,r,0)
            path=(parent,name) if parent else ('合计' if is_total else name,)
            items.append(dict(aliases=aliases_for(name,field),issuer=sources.issuer,scope=scope,kind='flow',field=field,before=before,end=end,
                              path=path,row_ref=row_ref,row_refs=(row_ref,),source_identity=fingerprint,history=history,
                              current=dict(value=quantity/normal,unit=field_unit,refs=tuple(sorted(common)))))
    return items


def normalized(sample):
    value,unit=sample['value'],sample['unit']
    if value is None:
        return None,unit
    return (value,'%') if unit=='%' else (value*UNIT_SCALE[unit],'元')


def signature(r):
    periods=tuple((day,normalized(h)) for day,h in sorted(r['history'].items()))
    return (r['issuer'],r['path'],r['field'],r['scope'],r['kind'],r['before'],r['end'],r['source_identity'],
            periods,normalized(r['current']))


def merged(records):
    """Union cited cells only when the issuer, row hierarchy, materials and both periods agree."""
    if not records or len({signature(r) for r in records})!=1:
        return None
    first=records[0]
    if len(records)==1:
        return first
    current={**first['current'],'refs':tuple(sorted({ref for r in records for ref in r['current']['refs']}))}
    history={d:{**h,'refs':tuple(sorted({ref for r in records for ref in r['history'][d]['refs']}))}
             for d,h in first['history'].items()}
    return {**first,'current':current,'history':history,'row_refs':tuple(sorted({ref for r in records for ref in r['row_refs']}))}


def register(sources,block,metric,unit,plan,witness,segments,member_refs):
    rows=records_from_bound_table(sources,block,metric,unit,plan,witness,segments,member_refs)
    if not rows:
        return
    existing=sources.__dict__.setdefault('segment_disclosure_records',[])
    grouped={}
    for r in [*existing,*rows]:
        grouped.setdefault(signature(r),[]).append(r)
    existing[:]=[merged(group) for group in grouped.values()]


def matches(records,*,alias,scope,kind,before,end,dated_printed,parent=None):
    """Return one witness only for one unambiguous series. Every printed date and original value must agree.

    dated_printed is an ordered sequence of (ISO period-end, printed number, unit). Caller resolves its
    issuer, chronology, period and amount-vs-share context independently. A row is never guessed from
    just one value or a shared alias. Coalescing records from other tables requires independent proof.
    """
    if len(dated_printed)<2:
        return None
    days=[p for p,_,_ in dated_printed]
    if len(set(days))!=len(days) or days!=sorted(days) and days!=sorted(days,reverse=True):
        return None
    candidates=[r for r in records if all(r[k]==v for k,v in (
        ('scope',scope),('kind',kind),('before',before),('end',end))) and compact(alias) in r['aliases']]
    if parent is not None:
        candidates=[r for r in candidates if len(r['path'])>1 and r['path'][-2]==compact(parent)]
    record=merged(candidates)
    if record is None or set(record['history'])!=set(days) or before not in days:
        return None
    return record if printed_values_match(record,dated_printed) else None


def printed_values_match(record,dated_printed):
    for day,text,unit in dated_printed:
        old=record['history'][day]
        observed=amount(compact(text).removesuffix('%'))
        if old['value'] is None or observed is None or unit not in {*UNIT_SCALE,'%'}:
            return False
        if normalized(dict(value=observed,unit=unit))!=normalized(old):
            return False
    return True


def match_short_history(records,issuer,business,alias,inception,calendar,dated_printed):
    """Prove the entire disclosed suffix, including why the original earlier columns were omitted."""
    days,before,end=calendar
    covered=sorted(day for day,_,_ in dated_printed)
    if len(covered)<2 or len(covered)>=len(days) or days[-len(covered):]!=covered or covered[0][:4]!=inception:
        return None
    eligible=[r for r in records if r['issuer']==issuer and r['scope']=='consolidated' and r['kind']=='flow'
              and (r['before'],r['end'])==(before,end)]
    # A product can refer to part of a business. Only the explicit "产品业务" label can
    # name the business, and a distinct product row or a child makes that reading ambiguous.
    product=business.removesuffix('业务')+'产品'
    product_business=product+'业务'
    if alias.startswith(product_business) and any(
            r['path'][-1] in (product,product_business) or business in r['path'][:-1] for r in eligible):
        return None
    candidates=[r for r in eligible if alias in r['aliases'] or r['path'][-1]==business
                and alias.startswith(product_business) and alias[len(product_business):] in FIELD_ALIASES[r['field']]]
    record=merged(candidates)
    if record is None or record['path'][-1]!=business or set(record['history'])!=set(days) or record['current']['value'] is None:
        return None
    for day in days[:-len(covered)]:
        prior=record['history'][day]
        if day[:4]>=inception or prior['value'] is not None or compact(prior.get('printed')) not in DASH-{''}:
            return None
    return record if printed_values_match(record,dated_printed) else None
