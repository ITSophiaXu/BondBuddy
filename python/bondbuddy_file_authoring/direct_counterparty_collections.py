"""Verify a debtor's period cash collections independently of its closing receivable."""
import re
from urllib.parse import quote

from openpyxl import load_workbook

from .direct_income_formulas import cell
from .direct_component_note import cover_refs,reference
from .direct_narrative_series import NON_STATUTORY, OTHER_COMPANY, THIRD_PARTY
from .direct_obligations_narrative import CONDITIONAL, MONEY
from .direct_source_facts import (DATE, FINANCIAL_ROLES, FOREIGN, NOTE_CHAPTER, SUBJECT, UNIT, UNIT_SCALE,
                                  amount, checked_path, compact, periods, scopes)


BALANCE = re.compile(r'(?:^|[,])(?:发行人的?)?其他应收款(?:的)?(?:余额|账面价值)(?:为|是)'+MONEY.pattern)
SCHEDULE = re.compile(r'(?:发行人)?合并(?:口径)?其他应收款(?:本期|实际)?回款(?:明细|情况)(?:表)?')
DEBTOR = {'单位名称','债务人','债务人名称','对手方','对手方名称'}
RECEIPT = {'本期实际回款金额','本期回款金额','本期实收金额'}
CURRENCY = {'币种','货币','货币名称','结算币种','原币币种'}
FORECAST = re.compile(r'预算|预测|预计|预估|测算|计划|目标|意向|拟收|承诺|情景')
RECEIPT_HEADER = re.compile(r'(?P<name>.+?)(?:\((?:人民币)?(?P<unit>亿元|万元|千元|元)\))?$')


def receipt_columns(header):
    return [(i,m['unit']) for i,v in enumerate(header)
            if (m:=RECEIPT_HEADER.fullmatch(v)) and m['name'] in RECEIPT]


def original_anchor(sentences,recovery_index):
    candidates=[]
    for i in range(0,recovery_index,2):
        phrase=sentences[i]
        dates=[d for d,k,_ in periods(phrase) if k=='point']
        if not dates or len(dates)!=1 or not re.match(r'^(?:\d+[、.])?(?:截至|截止至|截止)',phrase):
            continue
        if (not re.search(r'[,](?:发行人|本集团)',phrase) or
                any(p.search(phrase) for p in (NON_STATUTORY,THIRD_PARTY,OTHER_COMPANY,CONDITIONAL)) or
                scopes(phrase)-{'consolidated'}):
            continue
        # A separate cash collection can follow several balance facts sharing this issuer and date.
        matches=list(BALANCE.finditer(phrase))
        if len(matches)==1 and same_subject_until(sentences,i,recovery_index):
            m=matches[0]
            candidates.append((dates[0],m[1],m[2],'合并' in phrase))
    return candidates[0] if len(candidates)==1 else None


def same_subject_until(sentences,start,stop):
    if start>=stop:
        return False
    for intervening in sentences[start+2:stop:2]:
        if (any(p.search(intervening) for p in (NON_STATUTORY,THIRD_PARTY,OTHER_COMPANY,CONDITIONAL)) or
                scopes(intervening)-{'consolidated'}):
            return False
    return True


def sheet_receipts(sheet,issuer,day,party,rel):
    rows=list(sheet.values)
    if not rows or not any(SCHEDULE.fullmatch(compact(v).replace(issuer,'发行人')) for v in rows[0]):
        return []
    prefix=rel+'#xlsx/'+quote(sheet.title,safe='')
    heads=[r for r,row in enumerate(rows) if any(compact(v) in DEBTOR for v in row)]
    if len(heads)!=1:
        return []
    h,=heads
    header=[compact(v) for v in rows[h]]
    owners=[c for c,v in enumerate(header) if v in DEBTOR]
    flows=receipt_columns(header)
    if len(owners)!=1 or len(flows)!=1:
        return []
    dates,units,names=set(),set(),set()
    flow,unit=flows[0]
    if unit:
        units.add(unit)
    refs={cell(prefix,h,owners[0]),cell(prefix,h,flow)}
    for r,row in enumerate(rows[:h]):
        for c,raw in enumerate(row):
            text=compact(raw)
            if not text:
                continue
            if FOREIGN.search(text) or NON_STATUTORY.search(text) or FORECAST.search(text) or scopes(text)-{'consolidated'}:
                return []
            if m:=SUBJECT.search(text):
                names.add(m[1])
            dates.update((d,k) for d,k,_ in periods(text))
            units.update(UNIT.findall(text))
            refs.add(cell(prefix,r,c))
    if names!={issuer} or dates!={(day,'flow')} or len(units)!=1:
        return []
    owner=owners[0]
    hits=[r for r,row in enumerate(rows[h+1:],h+1) if max(owner,flow)<len(row) and compact(row[owner])==party]
    if not hits:
        return []
    if len(hits)!=1:
        return None
    r,=hits
    for c,heading in enumerate(header):
        entry=compact(rows[r][c])
        if invalid_row_value(heading,entry,issuer):
            return None
        if heading in CURRENCY|{'报表口径','核算口径','编制单位','报表主体','核算主体'}:
            refs.update((cell(prefix,h,c),cell(prefix,r,c)))
    value=amount(rows[r][flow])
    if value is None:
        return None
    return [(dict(value=value,unit=units.pop()),refs|{cell(prefix,r,owner),cell(prefix,r,flow)})]


def note_receipts(sources,party,day):
    results=[]
    for rel,blocks in sources.notes:
        cover=cover_refs(blocks,sources.issuer,day)
        if not cover:
            continue
        cover_periods={d for b in blocks if b['index'] in cover for d,k,_ in periods(b.get('text','')) if k=='flow'}
        chapter=''
        caption=None
        units=set()
        refs=set()
        for b in blocks:
            if 'rows' not in b:
                text=compact(b.get('text')).replace(sources.issuer,'发行人')
                if not text:
                    continue
                if NOTE_CHAPTER.match(text):
                    chapter=text
                if caption and UNIT.fullmatch(text):
                    units.update(UNIT.findall(text))
                    refs.add(f'{rel}#docx/p/{b["index"]}')
                    continue
                caption=None
                if not ('回款' in text and '其他应收款' in text):
                    continue
                normalized=DATE.sub('',re.sub(r'^(?:\([一二三四五六七八九十\d]+\)|\d+[、.])','',text))
                local_days=[(d,k) for d,k,_ in periods(text)]
                if (not SCHEDULE.fullmatch(normalized) or scopes(chapter)-{'consolidated'} or
                        any(p.search(text) for p in (FOREIGN,NON_STATUTORY,FORECAST)) or
                        (local_days!=[(day,'flow')] if local_days else cover_periods!={day})):
                    continue
                caption=b['index']
                refs={f'{rel}#docx/p/{i}' for i in [*cover,caption]}
                units=set()
                continue
            if caption is None or not b['rows']:
                continue
            caption=None
            rows=b['rows']
            hdr=[compact(v) for v in rows[0]]
            owners=[i for i,v in enumerate(hdr) if v in DEBTOR]
            flows=receipt_columns(hdr)
            if len(owners)!=1 or len(flows)!=1:
                continue
            owner,=owners
            flow,unit=flows[0]
            hits=[i for i,row in enumerate(rows[1:],1) if owner<len(row) and compact(row[owner])==party]
            if not hits:
                continue
            if unit:
                units.add(unit)
            if len(hits)!=1 or len(units)!=1 or flow>=len(rows[hits[0]]):
                return None
            r=hits[0]
            for c,heading in enumerate(hdr):
                value=compact(rows[r][c])
                if invalid_row_value(heading,value,sources.issuer):
                    return None
                if heading in CURRENCY|{'报表口径','核算口径','编制单位','报表主体','核算主体'}:
                    refs.update((reference(rel,b,0,c),reference(rel,b,r,c)))
            value=amount(rows[r][flow])
            refs.update(reference(rel,b,i,j) for i in (0,r) for j in (owner,flow))
            if value is None or None in refs:
                return None
            results.append((dict(value=value,unit=next(iter(units))),refs))
    return results


def invalid_row_value(heading,entry,issuer):
    return (FOREIGN.search(entry) or NON_STATUTORY.search(entry) or FORECAST.search(entry) or
            heading in CURRENCY and entry.upper() not in {'人民币','人民币元','CNY','RMB'} or
            heading in {'报表口径','核算口径'} and scopes(entry)!={'consolidated'} or
            heading in {'编制单位','报表主体','核算主体'} and entry!=issuer)


def current_receipt(sources,party,day):
    cache=sources.__dict__.setdefault('_counterparty_receipts',{})
    key=(party,day)
    if key in cache:
        return cache[key]
    cache[key]=None
    hits=note_receipts(sources,party,day)
    if hits is None:
        return None
    for material in sources.data['materials']:
        rel=material['path']
        if rel==sources.base or not rel.lower().endswith('.xlsx') or material.get('role') not in FINANCIAL_ROLES:
            continue
        workbook=load_workbook(checked_path(sources.root,rel,material['sha256']),read_only=True,data_only=True)
        try:
            for sheet in workbook:
                observed=sheet_receipts(sheet,sources.issuer,day,party,rel)
                if observed is None:
                    return None
                hits.extend(observed)
        finally:
            workbook.close()
    normalized={f['value']*UNIT_SCALE[f['unit']] for f,_ in hits}
    if len(normalized)==1:
        cache[key]=(dict(value=normalized.pop(),unit='元'),set().union(*(refs for _,refs in hits)))
    return cache[key]
