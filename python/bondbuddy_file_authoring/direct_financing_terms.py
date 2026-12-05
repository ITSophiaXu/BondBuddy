"""Publish comparable financing evidence next to the original schedule."""
from decimal import Decimal
import re

from .direct_component_note import AmbiguousNote
from .direct_note_period_limits import caption_anchor
from .direct_obligations_narrative import dated, numeric
from .direct_relationship_disclosures import attached_disclosure
from .direct_source_facts import UNIT, UNIT_SCALE, amount, compact, periods


def publish(builder,sources,anchor,label,reason,day,text,refs,*,gap=True):
    location=f'docx/p/{anchor["index"]}'
    siblings=[op['new'] for op in builder.operations if op['location']==location and op['kind']=='insert_after']
    existing=attached_disclosure(sources,siblings,anchor,text)
    at=existing or anchor
    builder.add('unchanged' if existing else 'ready','referenced_note_conflict',f'docx/p/{at["index"]}',at['text'],
                reason,refs=sorted({*refs,sources.para(anchor['index']),sources.para(at['index'])}),new=text,op='insert_after',
                extra=dict(row_label=label,period=day,disclosed_gap=gap,gap_summary=text if gap else ''))


SERVICING={'贷款偿还率':('实际偿还贷款本金','应偿还贷款本金'),'利息偿还率':('实际支付利息','应支付利息')}


def formal_amount(sources,label,scope,day,refs):
    facts=[f for f in sources.series.formal_current(label,scope,day,'flow','cashflow') if '#xlsx/' in f['source']]
    values={numeric(f) for f in facts}
    for f in facts:
        refs.update((f['source'],*f['issuer_statement_evidence']))
    return values.pop() if len(values)==1 else None


def service_rate(sources,label,scope,day,refs):
    actual,due=SERVICING[label]
    paid,scheduled=(formal_amount(sources,'本期'+field,scope,day,refs) for field in (actual,due))
    amounts='，'.join(field+(f'{value:,.2f}元' if value is not None else '待核实')
                     for field,value in ((actual,paid),(due,scheduled)))
    if scheduled==0:
        return '不适用',f'{label}的{amounts}。分母为零，该比率不适用。',paid is None
    if scheduled is not None and scheduled>0 and paid is not None and paid>=0:
        value=100*paid/scheduled
        return value,f'{label}的{amounts}，按实付除以应付计算为{value:,.2f}%。',False
    return None,f'{label}按{actual}除以{due}计算，{amounts}。',True


def service_disclosure(builder,sources,table,rows,scope,day):
    if not rows:
        return
    anchor,_=caption_anchor(sources,table)
    if not anchor:
        return
    refs={ref for row in rows for ref in row['refs']}
    text='本表'+'、'.join(row['label'] for row in rows)+f'采用{dated(day,"flow")}的同口径发生额。'
    text+=''.join(row['service'][1] for row in rows)
    missing=any(row['service'][2] for row in rows)
    if missing:
        for field in ('偿还债务支付的现金','分配股利、利润或偿付利息支付的现金'):
            value=formal_amount(sources,field,scope,day,refs)
            if value is not None:
                text+=f'现金流量表列示“{field}”{value:,.2f}元。'
        if scope=='consolidated' and any(row['label']=='利息偿还率' for row in rows):
            from .direct_bond_interest_disclosure import interest_rows
            try:
                _,_,paid,proof=interest_rows(sources,day)
                if isinstance(paid,Decimal):
                    refs.update(proof)
                    text+=f'附注逐券“本期已付利息”列合计{paid:,.2f}元，仅涵盖该表所列债券。'
                    from .direct_note_period_limits import column_definition, source_columns
                    fields=[f for ref,f in source_columns(sources,day).items() if ref in proof and
                            f.topic=='应付债券' and f.column=='本期已付利息']
                    if fields:
                        refs.update(ref for f in fields for ref in f.refs)
                        text+='附注列明'+'；'.join(sorted({column_definition(f) for f in fields}))+f'，实付额归属{day}的期间待核实。'
            except AmbiguousNote:
                pass
        text+='请按目标期间核对到期本息清单、合同应付日期和实际划款凭证。经核实本期到期应付额为零时，相应比率不适用。'
    publish(builder,sources,anchor,'、'.join(row['label'] for row in rows),'debt_service_rate_basis',day,text,refs,gap=missing)


LEASE_CAPTION=re.compile(r'^(?:表\d+(?:[-.－]\d+)*[:、.]?)?截至.+?发行人(?:合并口径)?固定资产融资租赁款明细(?:表)?$')


def lease_rosters(builder,sources,blocks,totals,before,day):
    from .direct_bond_carrying_values import term_dates
    from .direct_component_note import reference
    from .direct_debt_component_periods import fields, printed_periods
    from .direct_financial_ratio_schedules import schedule_context
    from .direct_note_schedule_rollforward import header_basis_safe
    keys=('lease_current','lease_net','lease')
    if not all(key in totals for key in keys):
        return
    for table in blocks:
        rows=table.get('rows',[])
        if (len(rows)<4 or len(rows[0])!=6 or any(len(row)!=6 for row in rows) or
                (table.get('entity_section') or {}).get('name') not in (None,sources.issuer)):
            continue
        h=list(map(compact,rows[0]))
        if (h[0] not in ('','序号') or h[1] not in ('承租方','出租方') or h[2:]!=['出租方','租赁期间','期末余额','期末余额']
                or compact(rows[1][4]) not in ('1年内到期的非流动负债','一年内到期的非流动负债')
                or compact(rows[1][5])!='期末净额' or compact(rows[-1][0])!='合计'):
            continue
        near=schedule_context(sources,table)
        if len(near)<2:
            continue
        (idx,caption),(unit_idx,unit_text)=near[-2:]
        unit_match=UNIT.fullmatch(unit_text)
        if (not LEASE_CAPTION.fullmatch(caption.replace(sources.issuer,'发行人')) or
                [(d,k) for d,k,_ in periods(caption)]!=[(before,'point')] or not unit_match or
                not header_basis_safe([[caption,unit_text],h,rows[1]],sources.issuer,'consolidated',unit_match[1])):
            continue
        unit=unit_match[1]
        current,net=map(amount,rows[-1][-2:])
        if (current is None or net is None or min(current,net)<0 or
                [compact(row[0]) for row in rows[2:-1]]!=[str(r) for r in range(1,len(rows)-2)]):
            continue
        try:
            for row in rows[2:-1]:
                if not all(compact(row[col]) for col in (1,2)):
                    raise AmbiguousNote
                term_dates(row[3])
            refs={reference(sources.base,table,r,c,True) for r in range(len(rows)) for c in range(6)}
        except AmbiguousNote:
            continue
        refs.update((sources.para(idx),sources.para(unit_idx)))
        refs.update(ref for key in keys for ref in totals[key][1])
        text=(f'本表固定资产融资租赁合同名册截至{before}，共列{len(rows)-3}笔，合计栏列示一年以内到期'
              f'{current:,.2f}{unit}、非流动净额{net:,.2f}{unit}，两项合计{current+net:,.2f}{unit}。')
        uncertain=set().union(*(fields(totals,key) for key in keys))
        amounts=[value/UNIT_SCALE[unit] for value,_ in (totals[key] for key in keys)]
        if uncertain and totals.get('dated_noncurrent_lease') and not fields(totals,'lease_net'):
            text+=(f'截至{day}，非流动融资租赁款账面余额为{amounts[1]:,.2f}{unit}。'
                   f'按附注列示的一年以内到期额{amounts[0]:,.2f}{unit}计算，含一年内到期部分的合计为{amounts[2]:,.2f}{unit}。')
        else:
            text+=('按合并财务附注列示金额，融资租赁一年以内到期额为' if uncertain else
                   f'截至{day}，合并融资租赁一年以内到期额为')
            text+=f'{amounts[0]:,.2f}{unit}、非流动净额为{amounts[1]:,.2f}{unit}，合计{amounts[2]:,.2f}{unit}。'
        if uncertain:
            text+=printed_periods(uncertain)+f'附注分项归属{day}的时点待核实。'
            refs.update(ref for field in uncertain for ref in field.refs)
        text+=(f'截至{day}的固定资产租赁合同名册、出租方、租赁起止日及逐笔余额待核实，'
               '请核对现行合同、变更协议与租金台账。')
        publish(builder,sources,sources.blocks[idx],'固定资产融资租赁合同名册','lease_contract_roster_date',day,text,refs)
