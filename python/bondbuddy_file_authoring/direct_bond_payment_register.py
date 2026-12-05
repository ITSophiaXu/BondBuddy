"""Verify complete, dated coupon schedules against the actual interest reported for each security."""
from collections import defaultdict
from datetime import date, datetime
from decimal import Decimal
import re
from typing import NamedTuple
from urllib.parse import quote

from .direct_retained_compliance_period import dates
from .direct_source_facts import UNIT_SCALE, amount, checked_path, compact, word_content


TITLE = re.compile(r'(?:债券付息台账|债券利息支付明细表|债券应付和实付利息明细表)'
                   r'\((?:覆盖|包括)?全部(?:到期应付(?:及|和)实际划款|约定付息及实际付息|应付(?:和|及)实付利息)\)')
SCOPE = re.compile(r'(\d{4}年\d{1,2}月?[-至—–~～]\d{1,2}月|\d{4}年\d{1,2}月\d{1,2}日至(?:\d{4}年)?\d{1,2}月\d{1,2}日)')
REVOKED = re.compile(r'撤回|撤销|作废|有误|非实际|尚未核实|模拟|示例|预测|计划数|预算数')
ENTRY = re.compile(r'^(?:[,，]?(?:中|内|其中)(?:的)?)?[“「《"]([^”」》"]+)[”」》"]'
                   r'(?:的)?(?:付息记录|记录|明细|条目|行)')
WITHDRAWAL = re.compile(r'^[,，:]?(?:因[^,，。;；]{1,80}[,，])?(?:现已|已(?:经)?|现予以|予以|即日起|现)?'
                        r'(?:撤回|撤销|作废)(?=$|[,，。.;；])')
LOCAL_REGISTER = re.compile(r'^(?:上述|上表|前述|以上|本表|该表)(?:的)?(?:债券付息台账|付息台账|台账|债券付息明细表|明细表)?')
AMOUNT = r'(?:金额)?\((?:人民币)?(亿元|万元|千元|元)\)'
HEADERS = (r'债券(?:名称|简称)',r'(?:合同|约定)(?:付息|应付)日(?:期)?',
           r'实际(?:划款|付息|支付)日(?:期)?',r'应付利息'+AMOUNT,r'(?:实付|实际支付|已付)利息'+AMOUNT)
CHAPTER = re.compile(r'^(?:[一二三四五六七八九十]+[、.]|第.{1,5}[章节])')
DISQUALIFIED = re.compile(r'(?:示例|样例|样本|模板|模拟|预测|备考|预算|计划|假设|未经核实|未确认|拟定)')


class Coupon(NamedTuple):
    scheduled: date
    actual: date | None
    due: Decimal
    paid: Decimal


def transaction_day(raw):
    if isinstance(raw, datetime):
        return raw.date()
    if isinstance(raw, date):
        return raw
    fields = re.fullmatch(r'(\d{4})[年/.-](\d{1,2})[月/.-](\d{1,2})日?',compact(raw))
    if fields:
        try:
            return date(*map(int,fields.groups()))
        except ValueError:
            pass
    return None


def withdrawn_names(tail, issuers):
    entry=ENTRY.match(tail.lstrip(',，'))
    if entry:
        return {entry[1]} & issuers.keys() if WITHDRAWAL.match(entry.string[entry.end():]) else set()
    return set(issuers) if WITHDRAWAL.match(tail) else set()


def read_register(rows, issuer, cutoff, issuers, retired):
    """Keep local references and amendments bound to their titled register."""
    declared=None
    active = excluded_section = False
    columns = None
    refs = defaultdict(set)
    records = defaultdict(list)
    invalid = set()
    finish = date.fromisoformat(cutoff)
    first = finish.replace(month=1,day=1)
    owners='|'.join(map(re.escape,sorted({issuer,*issuers.values()},key=len,reverse=True)))
    caption=re.compile('('+owners+')'+SCOPE.pattern+'('+TITLE.pattern+')')
    for row in rows:
        values=[compact(v) for v,_ in row]
        text=''.join(values)
        if not text:
            continue
        if CHAPTER.match(text):
            declared=None
            active = excluded_section = False
        if DISQUALIFIED.search(text) and (CHAPTER.match(text) or
                re.match(r'^(?:本[节表]|附件|附录|以下|下表|示例|样例|模拟)',text)):
            excluded_section=True
        if declared and (relative:=LOCAL_REGISTER.match(text)):
            invalid.update((declared,name) for name in withdrawn_names(text[relative.end():],issuers))
            continue
        if '台账' in text or '明细表' in text:
            # The next named register starts a new source scope, including a different legal entity or period.
            if TITLE.search(text) or '债券付息台账' in text or '利息支付明细表' in text:
                match=caption.match(text)
                declared=None
                active=False
                columns=None
                if match and not excluded_section and dates(match[2])==(first,finish):
                    key=match[1],match[3]
                    if match.end()==len(text):
                        declared=key
                        refs[key].update(ref for value,ref in row if value and ref)
                    else:
                        retired.update((key,name) for name in withdrawn_names(text[match.end():],issuers))
                continue
        if not declared:
            continue
        if not active:
            found = [[(i,m) for i,v in enumerate(values) if (m:=re.fullmatch(pattern,v))] for pattern in HEADERS]
            if not all(len(matches)==1 for matches in found):
                continue
            columns = tuple(matches[0][0] for matches in found)
            owner_columns = [i for i,v in enumerate(values) if v in ('发行人','债券发行人','发行主体','债券发行主体')]
            due_scale, paid_scale = (UNIT_SCALE[found[i][0][1][1]] for i in (3,4))
            refs[declared].update(row[c][1] for c in (*columns,*owner_columns))
            active=True
            continue
        if len(values)<=max(columns):
            declared=None
            active=False
            continue
        name, due_date, pay_date, due_amount, paid_amount = (row[i][0] for i in columns)
        name=compact(name)
        if name in ('合计','总计'):
            active=False
            continue
        if not name and any(compact(s) for s in (due_date,pay_date,due_amount,paid_amount)):
            invalid.update((declared,n) for n in issuers)
        if name not in issuers:
            continue
        key=declared,name
        owner=issuers[name]
        if (DISQUALIFIED.search(text) or REVOKED.search(text) or
                declared[0] not in (issuer,owner) or not owner_columns and owner!=declared[0] or
                any(c>=len(values) or values[c]!=owner for c in owner_columns)):
            invalid.add(key)
            continue
        scheduled, actual = transaction_day(due_date), transaction_day(pay_date)
        due, paid = amount(due_amount), amount(paid_amount)
        if (scheduled is None or not first<=scheduled<=finish or
                (actual is None and compact(pay_date)) or (actual is not None and not first<=actual<=finish)
                or due is None or paid is None or due<0 or paid<0):
            invalid.add(key)
            continue
        cell_refs={row[c][1] for c in (*columns,*owner_columns) if row[c][1]}
        records[key].append((Coupon(scheduled,actual,due*due_scale,paid*paid_scale),cell_refs))
    result={}
    for key, entries in records.items():
        if key in invalid or len({coupon.scheduled for coupon,_ in entries})!=len(entries):
            continue
        result[key]=(tuple(sorted(coupon for coupon,_ in entries)),
                     refs[key[0]] | set.union(*(proof for _,proof in entries)))
    return result


def word_rows(blocks, rel):
    for b in blocks:
        if b.get('toc_entry'):
            continue
        if 'rows' not in b:
            yield [(b['text'],f'{rel}#docx/p/{b["index"]}')]
        else:
            for i, row in enumerate(b['rows']):
                yield [(v,f'{rel}#docx/t/{b["index"]}/{i}/{col}') if col is not None else ('',None)
                       for v,col in zip(row,b['source_coords'][i])]


def verified_registers(sources, day, amounts, issuers, windows):
    observed=defaultdict(list)
    retired=set()
    cached=dict(sources.notes)
    def add(rows):
        for key,value in read_register(rows,sources.issuer,day,issuers,retired).items():
            observed[key].append(value)
    for material in sources.data['materials']:
        rel=material['path']
        if rel==sources.base or material.get('editing_baseline') or material.get('role') in (
                'reference','historical','industry','guarantorMaterials'):
            continue
        if rel.lower().endswith('.docx'):
            blocks=cached.get(rel) or word_content(checked_path(sources.root,rel,material['sha256']))
            add(word_rows(blocks,rel))
        elif rel.lower().endswith('.xlsx'):
            from openpyxl import load_workbook
            book=load_workbook(checked_path(sources.root,rel,material['sha256']),read_only=True,data_only=True)
            try:
                for sheet in book:
                    if sheet.sheet_state!='visible' or REVOKED.search(sheet.title):
                        continue
                    base=rel+'#xlsx/'+quote(sheet.title,safe='')+'/'
                    add(([(cell.value,base+cell.coordinate) if cell.value is not None else ('',None)
                          for cell in row] for row in sheet))
            finally:
                book.close()
    current=defaultdict(list)
    for key,entries in observed.items():
        if key not in retired:
            current[key[1]].extend(entries)
    confirmed={}
    no_due={}
    unresolved={}
    for name, values in current.items():
        variants=list(dict.fromkeys(rows for rows,_ in values))
        proof=set.union(*(refs for _,refs in values))
        coupons=variants[0]
        first,last=windows[name]
        supported=len(variants)==1 and all(first<=c.scheduled<=last for c in coupons)
        if (supported and all(c.actual and c.due==c.paid and c.paid>0 for c in coupons)
                and sum(c.paid for c in coupons)==amounts[name]):
            confirmed[name]=(coupons,proof)
        elif (supported and amounts[name] in (None, Decimal(0))
              and all(c.due==c.paid==0 and c.actual is None for c in coupons)):
            no_due[name]=(coupons,proof)
        else:
            unresolved[name]=(variants,proof)
    return confirmed,no_due,unresolved
