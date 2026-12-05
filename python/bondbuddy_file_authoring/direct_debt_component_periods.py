"""Trace reporting dates through debt components before publishing their sums and ratios."""
from .direct_note_period_limits import column_definition, source_columns
from .direct_source_facts import UNIT_SCALE, amount, compact


DUE = '一年内到期的非流动负债'
REASON = 'debt_component_period_unverified'
OPERANDS = {
    'loan': (DUE, '一年内到期的长期借款', ('一年内到期的长期借款',)),
    'bond': (DUE, '一年内到期的应付债券', ('一年内到期的应付债券',)),
    'rent': (DUE, '一年内到期的长期应付款-应付融资租赁款', ('一年内到期的长期应付款-应付融资租赁款', '一年内到期的融资租赁款')),
    # The formal balance-sheet row 长期应付款 includes 专项应付款.
    'net_rent': ('长期应付款', '长期应付款', ('非流动融资租赁款', '应付融资租赁款（不含一年内到期部分）')),
    'accrual': (DUE, '应付利息', ('一年内到期的非流动负债中的应付利息',)),
}
USES = {
    'bank': ('loan',), 'bank_current': ('loan',), 'long': ('loan',),
    'bonds': ('bond',), 'bonds_current': ('bond',),
    '公司债券': ('bond', 'bond_class'), '债务融资工具': ('bond', 'bond_class'), '企业债券': ('bond', 'bond_class'),
    'lease': ('rent', 'net_rent'), 'lease_current': ('rent',), 'lease_net': ('net_rent',),
    'current_noncurrent': ('loan', 'bond', 'rent'), 'current': ('loan', 'bond', 'rent'),
    'interest': ('loan', 'bond', 'rent', 'net_rent'),
    'interest_payable': ('accrual',),
}
LABELS = {
    'bank': '银行借款账面余额', 'bank_current': '一年以内到期银行借款账面余额', 'long': '长期借款账面余额（含一年内到期部分）',
    'bonds': '债券融资账面余额', 'bonds_current': '一年以内到期应付债券账面余额',
    'lease': '融资租赁余额（含一年内到期部分）', 'lease_current': '一年以内到期融资租赁款',
    'lease_net': '非流动融资租赁款', 'current_noncurrent': '一年内到期的非流动负债中融资项目账面余额',
    'interest': '银行借款、债券和融资租赁账面余额合计', 'current': '其中一年以内到期的账面余额',
}


def bind_operands(builder, index, totals, day):
    sources = getattr(builder.facts, 'component_shares', None)
    if not sources or not totals:
        return
    printed = source_columns(sources, day)
    if not printed:
        return
    series = sources.series
    uncertain = {}
    for role, (topic, row, labels) in OPERANDS.items():
        for value, ref in index['line_items'].get((topic, row), ()):
            field = printed.get(ref)
            if (not field or field.axis!='期末' or field.topic!=topic or field.row!=row
                    or field.unit not in UNIT_SCALE or field.value*UNIT_SCALE[field.unit]!=value):
                continue
            independent = [f for label in labels for f in series.formal_current(compact(label), 'consolidated', day, 'point', 'balance')
                           if '#xlsx/' in f['source'] and f['unit'] in UNIT_SCALE]
            verified=set()
            if independent and {amount(f['value'])*UNIT_SCALE[f['unit']] for f in independent}=={value}:
                verified.update(f['source'] for f in independent)
            elif role=='net_rent' and not independent and 'lease_net' in totals:
                from .direct_payable_components import noncurrent_lease_receipt
                verified=noncurrent_lease_receipt(sources,field,day,index.get('lease_members',()))
            if verified:
                for key, dependencies in USES.items():
                    if role in dependencies and key in totals:
                        totals[key] = (totals[key][0], sorted(set(totals[key][1])|verified))
                if role=='net_rent':
                    totals['dated_noncurrent_lease']=True
                continue
            uncertain.setdefault(role, set()).add(field)
    for name, net, due, refs in index['bonds']:
        for value, ref in zip((net, due), refs):
            field = printed.get(ref)
            if (value and field and field.axis=='期末' and field.topic=='应付债券' and field.unit in UNIT_SCALE and
                    field.row==name and field.value*UNIT_SCALE[field.unit]==value):
                uncertain.setdefault('bond_class', set()).add(field)
    if uncertain:
        totals['component_periods'] = uncertain


def fields(totals, key, *, subtotal=False):
    if key in ('interest','current') and not subtotal and key not in totals.get('unverified_perimeter', ()):
        return set()
    uncertain = totals.get('component_periods', {})
    return {f for role in USES.get(key, ()) for f in uncertain.get(role, ())}


def printed_periods(facts):
    definitions = '；'.join(sorted({column_definition(f) for f in facts}))
    operands = '、'.join(sorted({f'{f.row} {f.value:,.2f}{f.unit}' for f in facts}))
    return '合并附注列明'+definitions+'，相关期末栏列示'+operands+'。'


def disclose(builder, anchor, totals, keys, unit, sample, end, *, prefix='', suffix='', subtotal=False, evidence=()):
    from .direct_debt_disclosures import _shown
    affected = {key: fields(totals, key, subtotal=subtotal) for key in keys if key in totals}
    facts = set().union(*affected.values())
    if not facts:
        return False
    values = []
    refs = {builder.facts.component_shares.para(anchor['index']), *evidence}
    for key in keys:
        if not affected.get(key):
            continue
        value, proof = totals[key]
        if subtotal:
            value = totals.get('known_principal_subtotals', {}).get(key, value)
        values.append(LABELS.get(key, key)+'为'+_shown(value, unit, sample)+unit)
        refs.update(proof)
    refs.update(ref for f in facts for ref in f.refs)
    if (totals.get('dated_noncurrent_lease') and not fields(totals,'lease_net')
            and any('net_rent' in USES.get(key,()) for key in keys)):
        value,receipt=totals['lease_net']
        prefix+=f'截至{end}，非流动融资租赁款账面余额为'+_shown(value,unit,sample)+unit+'。'
        refs.update(receipt)
    text = (prefix+'按列示金额计算，'+'，'.join(values)+'。'+printed_periods(facts)
            +f'这些分项及相应计算结果在{end}的归属待核实。'+suffix)
    location=f'docx/p/{anchor["index"]}'
    if not any(o['location']==location and o['new']==text for o in builder.operations):
        builder.add('ready', 'debt_scope_gap', location, anchor['text'], REASON, refs=sorted(refs), new=text,
                    op='insert_after', extra=dict(disclosed_gap=True, gap_summary=text, row_label=','.join(affected)))
    return True


def table_disclosure(builder, context, totals, keys, unit, sample, end):
    sources = builder.facts.component_shares
    anchor = next((sources.blocks[i] for i, line in reversed(context) if compact(line).startswith(('单位:', '金额单位:'))), None)
    if anchor:
        disclose(builder, anchor, totals, keys, unit, sample, end, prefix='本表债务分项期间说明。', subtotal=True)
