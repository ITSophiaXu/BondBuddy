"""Reconcile split loan schedules against independently dated consolidated statements."""
import re
from collections import defaultdict
from decimal import Decimal

from .direct_source_facts import FOREIGN, UNIT, UNIT_SCALE, amount, compact, periods


FIELDS = {
    '序号':'seq', '编号':'seq', '借款人':'borrower','借款单位':'borrower','借款主体':'borrower',
    '贷款人':'lender','贷款单位':'lender','贷款机构':'lender','贷款银行':'lender',
    '借款余额':'gross','贷款余额':'gross','余额':'gross','期末余额':'gross',
    '期末净额':'net','借款净额':'net','一年内到期非流动负债':'current',
    '一年内到期的非流动负债':'current','一年内到期金额':'current',
    '借款期限':'term','贷款期限':'term','借款起始日':'start','起息日':'start',
    '到期日':'end','借款到期日':'end','借款性质':'category','借款类型':'category',
}
SECTION = re.compile(r'^[(]?[一二三四五六七八九十百\d]+[)）、.．]\s*')
DATES = re.compile(r'(?:19|20)\d{2}[-./年]\d{1,2}[-./月]\d{1,2}日?')


def field_map(row):
    fields = {}
    for i, value in enumerate(row):
        name = re.sub(r'[(](?:人民币)?(?:亿|千|万)?元[)]$', '', compact(value))
        if name in FIELDS:
            fields[FIELDS[name]] = i
    return fields


def locator(rel, block, r, c):
    coords = block.get('source_coords', block['coords'])
    if c >= len(coords[r]) or coords[r][c] is None:
        return None
    return f'{rel}#docx/t/{block["index"]}/{r}/{coords[r][c]}'


def _unit(text, inherited):
    value = compact(text)
    if FOREIGN.search(value):
        return None
    explicit = re.search(r'[(](?:人民币)?(亿元|万元|千元|元)[)]',value) or UNIT.search(value)
    return explicit[1] if explicit else inherited


def _value(txt, unit):
    value=amount(txt)
    return value * UNIT_SCALE[unit] if value is not None and unit in UNIT_SCALE else None


def _slot(result, slot, value, ref):
    if value is None or value=='' or not ref:
        return
    if slot in result and result[slot]!=value:
        result['conflict']=True
    result[slot]=value
    result['evidence'].append(ref)


def loan_index(blocks, rel, issuer, cutoff, control, *, comparatives=None):
    result={'short':[], 'long':[], 'verified':{'short':False,'long':False}, 'controls':{},
            'line_items':defaultdict(list), 'bonds':[], 'lease_members':[], 'issues':[],
            'complete_contract_inventory':{'short':False,'long':False},'inventory_sources':{'short':[],'long':[]},
            'inventory_bindings':{}}
    intro=[b for b in blocks[:12] if 'text' in b]
    has_issuer=any(compact(b['text'])==issuer for b in intro)
    covers=[b for b in intro if (re.match(re.escape(issuer)+r'(?:[（(]?20\d\d|财务)',compact(b['text']))
                                  or has_issuer and '财务' in b['text'])
            and cutoff in [p[0] for p in periods(b['text'])]]
    if not covers:
        return result
    cover_ref=f'{rel}#docx/p/{covers[0]["index"]}'
    scope=section=category=unit=None
    scope_ref=section_ref=None
    inventories=defaultdict(list)
    all_loans={}
    previous={}
    summary={}
    for block in blocks:
        if 'text' in block:
            text=compact(block['text'])
            if not text:
                continue
            if len(text)<65 and re.search('财务报表.*(?:项目|附注|注释)',text):
                if '母公司' in text or '公司本部' in text:
                    scope='parent'
                    section=None
                elif '合并' in text:
                    scope='consolidated'
                    section=None
                    scope_ref=f'{rel}#docx/p/{block["index"]}'
            if UNIT.search(text):
                unit=_unit(text,None)
            for m in re.finditer(r'期末.{0,8}?(20\d\d)年(\d{1,2})月(\d{1,2})日',text):
                declared='-'.join((m[1],m[2].zfill(2),m[3].zfill(2)))
                if declared!=cutoff:
                    result['issues'].append({'source':f'{rel}#docx/p/{block["index"]}','cover':cover_ref,
                                             'reason':'loan_note_period_definition_conflicts_with_cover',
                                             'declared_period':declared,'cover_period':cutoff})
            bare=SECTION.sub('',text).rstrip(':')
            # Only a named accounting section owns relative-date columns.
            if text.startswith('(') and SECTION.match(text) or bare in ('短期借款','长期借款','应付债券','长期应付款','一年内到期的非流动负债'):
                section=bare
                category=''
                section_ref=f'{rel}#docx/p/{block["index"]}'
            if section in ('短期借款','长期借款') and bare not in ('短期借款','长期借款') and re.fullmatch(
                    r'(?:保证|担保|抵押|质押|信用|抵质押)(?:[、和及+](?:保证|担保|抵押|质押|信用))*借款(?:明细)?',bare):
                category=bare.removesuffix('明细')
            continue
        rows=block['rows']
        if scope!='consolidated' or not rows:
            continue
        head=[compact(v) for v in rows[0]]
        if '期末余额' in head and head[0]=='项目':
            c=head.index('期末余额')
            for r,row in enumerate(rows[1:],1):
                if len(row)<=c:continue
                key=compact(row[0])
                value=_value(row[c],unit)
                ref=locator(rel,block,r,c)
                if value is None or not key or not ref:continue
                result['line_items'][section,key].append((value,ref))
                if key=='合计' and section in ('短期借款','长期借款'):
                    summary[section]=(value,ref)
                if section=='长期应付款' and '融资租赁' in key:
                    result['lease_members'].append((value,ref))
        if section=='应付债券' and ('债券名称' in head or '债券简称' in head) and '期末余额' in head and '一年内到期非流动负债' in head and unit:
            for r,row in enumerate(rows[1:],1):
                name=compact(row[0])
                if not name or name in ('合计','小计'):continue
                vals=[];refs=[]
                for col in ('期末余额','一年内到期非流动负债'):
                    c=head.index(col)
                    if c>=len(row):break
                    value=_value(row[c],unit)
                    if value is None and compact(row[c]) not in ('','-','—'):break
                    ref=locator(rel,block,r,c)
                    if not ref:break
                    vals.append(value or Decimal(0));refs.append(ref)
                if len(vals)==2:result['bonds'].append((name,*vals,refs))
        if section not in ('短期借款','长期借款'):continue
        kind='short' if section=='短期借款' else 'long'
        inventories[kind].append((block,category,unit,scope_ref,section_ref))
        fields=field_map(rows[0])
        if 'borrower' not in fields or not {'gross','net','term','start','end'}.intersection(fields):
            continue
        for r,row in enumerate(rows[1:],1):
            values={k:compact(row[c]) for k,c in fields.items() if c<len(row)}
            if any(values.get(k) in ('小计','合计','总计') for k in ('borrower','seq')):
                continue
            borrower=values.get('borrower','')
            seq=values.get('seq','')
            key=(kind,category,seq) if seq else None
            if not seq and borrower and values.get('lender'):
                key=(kind,category,block['index'],r)
            if key is None:
                # PDF conversion can split the last borrower's name or final
                # maturity date onto the next page, repeating the header.
                prior=previous.get((kind,category))
                if prior and not values.get('lender') and not any(amount(values.get(f)) is not None for f in ('gross','net','current')):
                    if borrower and len(borrower)<24 and not re.search('合计|小计',borrower) and not prior.get('borrower','').endswith(borrower):
                        prior['borrower']=prior.get('borrower','')+borrower
                        ref=locator(rel,block,r,fields['borrower'])
                        if ref:prior['evidence'].append(ref)
                    if values.get('term') and prior.get('term','').endswith(('-','至','~','—','～')):
                        prior['term']+=values['term']
                        ref=locator(rel,block,r,fields['term'])
                        if ref:prior['evidence'].append(ref)
                continue
            entry=all_loans.setdefault(key,dict(kind=kind,category=category,evidence=[cover_ref]))
            previous[kind,category]=entry
            for f,value in values.items():
                if f in ('seq','category'):continue
                ref=locator(rel,block,r,fields[f])
                if f in ('gross','net','current'):
                    field_unit=_unit(head[fields[f]],unit)
                    number=amount(value)
                    if number is not None and field_unit in UNIT_SCALE:
                        entry[f+'_quantum']=Decimal(1).scaleb(number.as_tuple().exponent)*UNIT_SCALE[field_unit]
                    value=_value(value,field_unit)
                _slot(entry,f,value,ref)
    for row in all_loans.values():
        if not row.get('term') and row.get('start') and row.get('end'):
            row['term']=row['start']+'-'+row['end']
        ds=DATES.findall(row.get('term',''))
        if len(ds)==2:
            row.setdefault('start',ds[0])
            row.setdefault('end',ds[1])
        result[row['kind']].append(row)
    for kind,name,field in [('short','短期借款','gross'),('long','长期借款','net')]:
        contracts=result[kind]
        if not contracts:continue
        gate=control.get(name)
        reported=summary.get(name)
        complete=all(c.get('borrower') and c.get('lender') and 'gross' in c and field in c and not c.get('conflict') for c in contracts)
        if not complete or not gate:continue
        total=sum(c[field] for c in contracts)
        # Source schedules may be rounded to ten-thousand yuan with two
        # decimals. A module consuming the totals keeps the statement precision.
        tolerance=max(c[field+'_quantum'] for c in contracts)/2
        if abs(total-gate[0])>tolerance or reported and abs(reported[0]-gate[0])>Decimal('0.01'):
            continue
        if any('current' in c and 'net' in c and abs(c['gross']-c['net']-c['current'])>tolerance for c in contracts):
            continue
        result['verified'][kind]=True
        result['controls'][kind]=[cover_ref,*gate[1],*([reported[1]] if reported else [])]
        from .direct_loan_inventory import prove,inventory_signature
        complete=prove(blocks,inventories[kind],contracts,rel,issuer,cutoff,gate,
                       (comparatives or {}).get(name),result['issues'])
        if complete:
            result['complete_contract_inventory'][kind]=True
            result['inventory_sources'][kind]=complete
            result['inventory_bindings'][kind]=dict(issuer=issuer,period=cutoff,material=rel,signature=inventory_signature(result,kind))
    return result
