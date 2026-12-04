"""Prove coverage of the physical contract rows before making a claim about all of them."""
from datetime import date
from decimal import Decimal
import hashlib
import json
import re

from .direct_source_facts import NOTE_CHAPTER,NOTE_ITEM,UNIT_SCALE,amount,compact,periods

TOTAL={'合计','小计','总计'}
DASH={'','-','—','–'}
AMOUNTS={'gross','net','current'}
IDENTITY={'borrower','lender','term','start','end'}
SUMMARY_ROW=re.compile(r'(?:其中:)?(?:信用|保证|担保|抵押|质押|抵质押)(?:[、和及+](?:信用|保证|担保|抵押|质押|抵质押))*借款|应计利息|应付利息')
COLLATERAL=re.compile(r'担保方式|担保情况|抵押物|质押物|保证人|担保人|担保措施')
ADMIN_COLUMNS={'合同编号','利率','贷款用途','借款用途'}
PAGE_BREAK=re.compile(r'(?:续表[:：]?(?:[(]续[)])?)?')


def inventory_signature(index,kind):
    """Bind the physical proof to the exact reconciled contracts, note issues and sources."""
    data=[index[kind],index['issues'],index['inventory_sources'][kind]]
    return hashlib.sha256(json.dumps(data,sort_keys=True,default=str).encode()).hexdigest()


def inventory(sources,index,end,kind):
    from .direct_component_note import cover_refs,require
    require(index.get('verified',{}).get(kind) and index.get('complete_contract_inventory',{}).get(kind))
    binding=index.get('inventory_bindings',{}).get(kind)
    require(binding and binding['issuer']==sources.issuer and binding['period']==end and
            binding['signature']==inventory_signature(index,kind))
    originals=[blocks for rel,blocks in sources.notes if rel==binding['material']]
    require(len(originals)==1 and cover_refs(originals[0],sources.issuer,end))
    return set(index['inventory_sources'][kind])


def valid_day(value):
    try:
        return date.fromisoformat(value)
    except ValueError:
        return None


def source_basis(blocks,sections,rel,issuer,period):
    from .direct_component_note import cover_refs
    from .direct_note_schedule_rollforward import NOTE_POLICY,PROJECTED,header_basis_safe
    cover=cover_refs(blocks,issuer,period)
    if not cover:
        return None
    refs={f'{rel}#docx/p/{i}' for i in cover}
    tables={b['index'] for b,_,_,_,_ in sections}
    headings={int(h.rsplit('/',1)[1]) for _,_,_,_,h in sections if h}
    scopes={int(h.rsplit('/',1)[1]) for _,_,_,h,_ in sections if h}
    chapter=item=False
    global_unsafe=chapter_unsafe=item_unsafe=False
    in_item=False
    for b in blocks:
        line=compact(b.get('text',''))
        if b['index'] in scopes|headings and not header_basis_safe([[line]],issuer,'consolidated'):
            return None
        if NOTE_CHAPTER.match(line):
            chapter,item,in_item=True,False,False
            chapter_unsafe=item_unsafe=False
        elif NOTE_ITEM.match(line) or b['index'] in headings:
            item,in_item=True,b['index'] in headings
            item_unsafe=False
        if line and (NOTE_POLICY.match(line) or PROJECTED.search(line) and len(line)<35 and not re.search('[。；]',line)):
            unsafe=not header_basis_safe([[line.rstrip('。；;.')]],issuer,'consolidated')
            if in_item and re.search(r'截至|截止|报告日|报表日|报告期|资产负债表日',line):
                dates={p[0] for p in periods(line)}
                unsafe|=bool(dates-{period})
            if unsafe:
                if item:item_unsafe=True
                elif chapter:chapter_unsafe=True
                else:global_unsafe=True
            if in_item:
                refs.add(f'{rel}#docx/p/{b["index"]}')
                if unsafe:return None
        if b['index'] in tables and (global_unsafe or chapter_unsafe or item_unsafe):
            return None
    return refs


def prove(blocks,sections,contracts,rel,issuer,period,control,prior_control,issues):
    """Every amount or party cell in a contract row must belong to one reconciled contract."""
    from .direct_debt_disclosures_source import field_map,locator
    from .direct_note_schedule_rollforward import header_basis_safe
    if not sections or not contracts or not control:
        return None
    if any(valid_day(i['declared_period']) for i in issues if i['reason']=='loan_note_period_definition_conflicts_with_cover'):
        return None
    refs=source_basis(blocks,sections,rel,issuer,period)
    if not refs:
        return None
    refs.update(control[1])
    refs.update(i['source'] for i in issues)
    by_ref={}
    for i,contract in enumerate(contracts):
        for ref in contract['evidence']:
            by_ref.setdefault(ref,set()).add(i)
    checked=set()
    comparative=False
    previous=None
    positions={b['index']:n for n,b in enumerate(blocks)}
    for block,category,unit,scope_ref,section_ref in sections:
        rows=block['rows']
        head=list(map(compact,rows[0]))
        refs.update((scope_ref,section_ref))
        if head[0]=='项目' and '期末余额' in head:
            opening=[j for j,s in enumerate(head) if s in ('年初余额','上年年末余额','期初余额')]
            if (not header_basis_safe([head],issuer,'consolidated',unit) or head.count('期末余额')!=1
                    or len(opening)>1 or len(head)!=2+len(opening)):
                return None
            c=head.index('期末余额')
            for r,row in enumerate(rows[1:],1):
                name=compact(row[0]) if row else ''
                if not name and not any(map(compact,row)):
                    continue
                if name not in TOTAL and not SUMMARY_ROW.fullmatch(name):
                    return None
                if name=='合计' and unit in UNIT_SCALE and c<len(row):
                    current=amount(row[c])
                    if current is None or abs(current*UNIT_SCALE[unit]-control[0])>Decimal('.01'):
                        return None
                    refs.add(locator(rel,block,r,c))
                    if len(opening)==1 and opening[0]<len(row):
                        prior=amount(row[opening[0]])
                        same_sheet=prior_control and any(a!=b and a.rsplit('/',1)[0]==b.rsplit('/',1)[0]
                                                         for a in control[1] for b in prior_control[1])
                        if same_sheet and prior is not None and prior!=current and abs(prior*UNIT_SCALE[unit]-prior_control[0])<=Decimal('.01'):
                            comparative=True
                            refs.add(locator(rel,block,r,opening[0]))
                            refs.update(prior_control[1])
            previous=None
            continue
        fields=field_map(head)
        if ('borrower' not in fields or not (set(fields)&(AMOUNTS|{'term','start','end'}))
                or sum(bool(field_map([s])) for s in head)!=len(fields)
                or any(c not in fields.values() and not COLLATERAL.fullmatch(s) and s not in ADMIN_COLUMNS for c,s in enumerate(head))):
            return None
        if not header_basis_safe([[head[c]] for k,c in fields.items() if k!='lender'],issuer,'consolidated'):
            return None
        refs.update(locator(rel,block,0,c) for c in fields.values())
        position=positions[block['index']]
        continued=bool(previous and previous[:2]==(category,head) and previous[3] and
                       all('text' in b and PAGE_BREAK.fullmatch(compact(b['text'])) for b in blocks[previous[2]+1:position]))
        last_owner=None
        for r,row in enumerate(rows[1:],1):
            if len(row)>len(head) and any(compact(v) not in DASH for v in row[len(head):]):
                return None
            values={k:compact(row[c]) for k,c in fields.items() if c<len(row)}
            if any(values.get(k) in TOTAL for k in ('borrower','seq')):
                if any(values.get(k,'') not in TOTAL|DASH for k in ('borrower','seq','lender')):
                    return None
                last_owner=None
                continue
            required=set()
            for key in AMOUNTS|IDENTITY:
                v=values.get(key,'')
                if v in DASH:
                    continue
                if key in AMOUNTS and amount(v) is None:
                    return None
                required.add(locator(rel,block,r,fields[key]))
            if not required:
                extra=[c for c,v in enumerate(row) if compact(v) not in DASH]
                if not extra:
                    continue
                # The converter can put the tail of a guarantee description alone on the next page.
                if not (r==1 and continued and all(c<len(head) and COLLATERAL.fullmatch(head[c]) for c in extra)):
                    return None
                refs.update(locator(rel,block,r,c) for c in extra)
                continue
            owners=set.intersection(*(by_ref.get(ref,set()) for ref in required))
            if len(owners)!=1:
                return None
            if (not values.get('seq') and not values.get('lender') and
                    not any(values.get(k,'') not in DASH for k in AMOUNTS)):
                if not (r==1 and continued and owners==previous[3] and
                        'term' in fields and re.fullmatch(r'(?:19|20)\d\d[-./年]\d{1,2}[-./月]\d{1,2}日?',values.get('term',''))):
                    return None
            last_owner=owners
            checked.update(owners)
            refs.update(required)
        previous=(category,head,position,last_owner)
    # A malformed cutoff requires independently reconciled, distinguishable opening and closing totals.
    if issues and not comparative or checked!=set(range(len(contracts))) or None in refs:
        return None
    return sorted(refs|{ref for loan in contracts for ref in loan['evidence']})
