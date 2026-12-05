"""Identify separately printed income-statement members under their physical parent rows."""
import re
from dataclasses import dataclass
from decimal import Decimal, ROUND_HALF_UP
from urllib.parse import unquote

from openpyxl import load_workbook
from openpyxl.utils.cell import coordinate_to_tuple

from .direct_component_note import AmbiguousNote, require
from .direct_income_formulas import FLOW, book_proof, cell, workbook_rows
from .direct_source_facts import HEADERS, UNIT_SCALE, amount, checked_path, compact, label_key, periods


MEMBERS = {
    ('投资收益','权益法核算的长期股权投资收益'): '对联营企业和合营企业的投资收益',
    ('营业外收入','与日常活动无关的政府补助'): '政府补助',
}
AMOUNT_STATUS = (r'(?:仍|尚|暂)?(?:未知|不明|不详|待定|待核实|未(?:经|能|获)?'
                 r'(?:核实|确认|取得|提供|确定)|无法(?:核实|确定))')
UNCONFIRMED_AMOUNT = re.compile(
    r'作废|撤回|无效|不(?:得|能|应)(?:再)?(?:使用|引用|采用)|禁止(?:使用|引用)|'
    r'不作为.{0,12}依据|仅供参考|暂估|草稿|尚未确认|待确认|金额有误|'
    r'代填|暂填|占位|暂(?:用|取|按|列|以)(?:上年|上期|去年|历史|前期)|'
    r'(?:(?:本期|当期|本格|本单元格|该数字)(?:的)?(?:实际|真实|最终)?'
    r'(?:发生额|金额|余额|数额|数值|数据|数)?|(?:^|[,。;:])(?:实际|真实|最终)?'
    r'(?:发生额|金额|余额|数额|数值))' + AMOUNT_STATUS
)


@dataclass(frozen=True)
class StatementMember:
    parent: str
    member: str
    parent_value: Decimal
    value: Decimal
    source: str
    refs: frozenset
    reminders: tuple


def current_fact(index,key,day):
    candidates=[f for f in index.by_key.get(key,()) if f['topic']=='income' and '#xlsx/' in f['source']
                and f.get('issuer_statement_evidence') and not f.get('axis') and index.bound(f,'consolidated',day,'flow')]
    require(len(candidates)==1)
    return candidates[0]


def cell_metadata(sources,rel,sheet):
    cache=sources.__dict__.setdefault('_income_member_cell_metadata',{})
    if (rel,sheet) not in cache:
        material=next(m for m in sources.data['materials'] if m['path']==rel)
        book=load_workbook(checked_path(sources.root,rel,material['sha256']),data_only=True,keep_links=False)
        try:
            cache[rel,sheet]={(c.row-1,c.column-1):(c.number_format,c.comment.text if c.comment else '')
                             for line in book[sheet] for c in line if c.value is not None or c.comment}
        finally:
            book.close()
    return cache[rel,sheet]


def displayed_yuan(fact,fmt):
    value=amount(fact['value'])
    scale=UNIT_SCALE[fact['unit']]
    if fmt.lower()=='general':
        return value*scale
    require(not re.search(r'\[[<>=]',fmt))
    sections=fmt.split(';')
    i=2 if value==0 and len(sections)>2 else 1 if value<0 and len(sections)>1 else 0
    active=re.sub(r'\[(?:black|blue|cyan|green|magenta|red|white|yellow|color\d+)\]', '',sections[i],flags=re.I)
    active=re.sub(r'_.|\*.|\\(?=[-+()])','',active).strip()
    digits=re.fullmatch(r'[-+(]?(?:#,##)?0(?:\.(0+))?\)?',active)
    require(digits)
    step=Decimal(1).scaleb(-len(digits[1] or ''))
    return value.quantize(step,rounding=ROUND_HALF_UP)*scale


def primary_member(index,parent,member,day):
    sources=getattr(index,'component_shares',None)
    if sources is None or not hasattr(sources,'root'):
        return None
    cache=sources.__dict__.setdefault('_primary_income_members',{})
    key=parent,member,day
    if key in cache:
        return cache[key]
    try:
        principal=current_fact(index,parent,day)
        detail=current_fact(index,member,day)
        evidence=book_proof(sources,principal,parent,day,'flow','income')
        evidence.update(book_proof(sources,detail,member,day,'flow','income'))
        prefix,address=detail['source'].rsplit('/',1)
        parent_prefix,parent_address=principal['source'].rsplit('/',1)
        require(prefix==parent_prefix and principal['unit']==detail['unit'])
        row,col=(i-1 for i in coordinate_to_tuple(address))
        p,pc=(i-1 for i in coordinate_to_tuple(parent_address))
        require(pc==col and p<row)
        rel,sheet=prefix.split('#xlsx/')
        sheet=unquote(sheet)
        rows=workbook_rows(sources,rel,sheet)[sheet]
        labels=[c for c,v in enumerate(rows[row][:col]) if compact(v)=='其中:'+member]
        require(len(labels)==1)
        label=labels[0]
        require(label_key(rows[p][label])==parent and all(not compact(a[label]) or
                compact(a[label]).startswith('其中:') for a in rows[p+1:row]))
        header=next(h for h in reversed(range(p)) if compact(rows[h][label]) in HEADERS)
        # A quarter ending in September has the same cutoff as year-to-date income.
        # Require the year-to-date interval on the amount column or its explicit statement date.
        year,month,_=day.split('-')
        interval=rf'{year}年(?:1[-至—–]{int(month)}月|年度)' if month=='12' else rf'{year}年1[-至—–]{int(month)}月'
        heading=compact(rows[header][col])
        require(re.fullmatch(interval,heading) or heading in FLOW and
                any(re.fullmatch(interval,compact(v)) for line in rows[:header] for v in line))
        metadata=cell_metadata(sources,rel,sheet)
        reminders=[]
        for r in (p,row):
            for c,raw in enumerate(rows[r]):
                column_heading=compact(rows[header][c])
                if c not in (label,col) and (periods(column_heading) or re.match(r'上期|上年|同期|前期',column_heading)):
                    continue
                notes=[raw] if isinstance(raw,str) and c!=label else []
                if c in (label,col) or not column_heading or re.search('备注|说明|意见',column_heading):
                    notes.append(metadata.get((r,c),('',''))[1])
                for note in filter(None,notes):
                    require(not UNCONFIRMED_AMOUNT.search(compact(note)))
                    if re.search('核对|核实|校对|补充',note):
                        reminders.append(note.strip())
                        evidence.add(cell(prefix,r,c))
        parent_value=displayed_yuan(principal,metadata[p,col][0])
        value=displayed_yuan(detail,metadata[row,col][0])
        result=StatementMember(parent,member,parent_value,value,detail['source'],frozenset(evidence),
                               tuple(dict.fromkeys(reminders)))
    except AmbiguousNote:
        result=None
    cache[key]=result
    return result


def corroboration(index,field,day):
    member=MEMBERS.get((field.topic,field.row))
    if (member and field.axis=='本期' and field.column in ('本期金额','本期发生额','本期')
            and field.value is not None and field.unit in UNIT_SCALE):
        primary=primary_member(index,field.topic,member,day)
        if primary and primary.value==field.value*UNIT_SCALE[field.unit]:
            return primary


def narrative_binding(index,slot):
    if (slot.get('measure') or slot['scope']!='consolidated' or slot['period_kind']!='flow' or
            (slot['topic'],slot['label']) not in MEMBERS):
        return None
    from .direct_note_period_limits import source_columns
    sources=getattr(index,'component_shares',None)
    if not sources or not hasattr(sources,'notes'):
        return None
    fields=source_columns(sources,slot['period'])
    statements={p for ref in slot['anchor_sources'] if (f:=fields.get(ref))
                and (f.topic,f.row)==(slot['topic'],slot['label']) and (p:=corroboration(index,f,slot['period']))}
    if len(statements)==1:
        primary,=statements
        unit=slot['display_unit']
        number=primary.value/UNIT_SCALE[unit]
        places=max(len(slot['precision_example'].partition('.')[2]),-number.normalize().as_tuple().exponent)
        return dict(**slot,value=format(number,f'.{places}f'),unit=unit,sources=[primary.source],
                    statement_refs=sorted(primary.refs))


def disclose(builder,caption,day,primary,field):
    from .direct_asset_note_disclosures import disclose_source_period
    from .direct_obligations_narrative import dated
    text=(f'{dated(day,"flow")}，发行人合并利润表列示{primary.parent}{primary.parent_value:,.2f}元，'
          f'其中{primary.member}为{primary.value:,.2f}元。'
          f'{primary.parent}附注明细中的“{field.row}”本期栏列示同额。')
    if primary.reminders:
        text+='工作簿注明“'+'”“'.join(primary.reminders)+'”。'
    return disclose_source_period(builder,caption,day,field.refs,text,primary.refs,primary.member+'的附注期间',
                                  reason='income_member_note_calendar',statement_can_date_fields=False,
                                  pending_subject='该附注明细的本期栏')
