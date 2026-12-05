"""Reconcile a note's product breakdown to its enclosing segment and signed income statement."""
import re
from decimal import Decimal
from itertools import takewhile

from .direct_component_note import AmbiguousNote, EMPTY, reference, require
from .direct_income_formulas import read_fact
from .direct_note_backed_series import note_item_authority
from .direct_note_table_declarations import attached_note_declarations
from .direct_source_facts import CONTINUATION, NOTE_CHAPTER, NOTE_ITEM, UNIT, amount, compact, label_key


METRICS = {'营业收入', '营业成本', '营业毛利润及毛利率'}
COMBINED = re.compile(r'营业收入(?:和|及|、|与)(?:营业)?成本')
PRODUCT = re.compile(r'(.+?业务)(?:营业)?收入(?:和|及|、|与)(?:营业)?成本[(]分产品[)]')
AXIS = re.compile(r'(本期|上期)(?:金额|发生额)?(?:营业)?(收入|成本)')
AXES = [('本期', '收入'), ('本期', '成本'), ('上期', '收入'), ('上期', '成本')]
TOTAL = {'合计', '总计'}


def marker_meaning(raw, legend):
    text=compact(raw)
    if not text:
        return legend.get('blank')
    if text in EMPTY:
        return legend.get('dash')


def exact_currency_columns(table, scale, legend):
    """Only printed nonnegative amounts exposing the RMB fen can prove an exact residual."""
    result = set()
    for c, text in enumerate(table['rows'][0][1:], 1):
        axis = AXIS.fullmatch(compact(text)).groups()
        if any(marker_meaning(row[c],legend) not in (None,'zero') for row in table['rows'][1:]):
            continue
        numbers = [number for row in table['rows'][1:] if (number := amount(row[c])) is not None]
        if numbers and all(value >= 0 and value*scale % Decimal('0.01') == 0 and value.as_tuple().exponent <= 0
                           and Decimal(1).scaleb(value.as_tuple().exponent) * scale <= Decimal('0.01')
                           for value in numbers):
            result.add(AXES.index(axis))
    return result


def read_table(rel, table, scale, refs, legend=None):
    rows = table['rows']
    require(len(rows) >= 3 and all(len(row) == 5 for row in rows))
    require(compact(rows[0][0]) in ('项目', '产品名称', '产品'))
    columns = {}
    for c, text in enumerate(rows[0][1:], 1):
        axis = AXIS.fullmatch(compact(text))
        require(axis and axis.groups() not in columns)
        columns[axis.groups()] = c
        refs.add(reference(rel, table, 0, c, True))
    require(set(columns) == set(AXES))
    details = {}
    sums = [0] * len(AXES)
    for r, row in enumerate(rows[1:], 1):
        name = compact(row[0])
        require(name and name not in details and not re.search(r'其中|小计', name))
        values = []
        refs.add(reference(rel, table, r, 0))
        for i, axis in enumerate(AXES):
            c = columns[axis]
            raw = row[c]
            number = Decimal(0) if legend and marker_meaning(raw,legend)=='zero' else amount(raw)
            require(number is not None or compact(raw) in EMPTY)
            values.append(number * scale if number is not None else None)
            refs.add(reference(rel, table, r, c))
            if name not in TOTAL and number is not None:
                sums[i] += number * scale
        if name in TOTAL:
            require(r == len(rows) - 1 and values == sums)
            return details, tuple(values)
        details[name] = tuple(values)
    raise AmbiguousNote()


def row_bindings(labels, groups, children):
    """Unqualified continuation rows belong to a segment only after its explicit 其中 marker."""
    parent = None
    parent_row = None
    in_breakdown = False
    result = []
    for r, raw in enumerate(labels):
        name = compact(raw)
        if name in groups:
            parent = name
            parent_row = r
            in_breakdown = False
            result.append((groups[name], None))
            continue
        if name.startswith('其中:'):
            name = name.removeprefix('其中:')
            in_breakdown = parent in children
        value = children.get(parent, {}).get(name) if in_breakdown else None
        if value is None:
            in_breakdown = False
        result.append((value, parent_row if in_breakdown else None))
    return result


def value_for(row, metric, measure, total):
    if row is None:
        return None
    revenue, cost = row[:2]
    if metric == '营业毛利润及毛利率':
        value = revenue - cost if revenue is not None and cost is not None else None
    else:
        value = revenue if metric == '营业收入' else cost
    if value is None or measure == 'amount':
        return value
    denominator = revenue if measure == 'margin' else total
    return value * 100 / denominator if denominator else None


def section_controls(sources, day, refs):
    from .direct_statement_schedules import statement_comparator
    metrics = ('营业收入', '营业成本')
    current = [read_fact(sources, key, 'consolidated', day, day, True, refs)[0] for key in metrics]
    prior = [statement_comparator(sources, key, day, 'flow', refs) for key in metrics]
    require(current != prior)
    return tuple(current + prior)


def product_amounts(rel, table, rows, subtotal, exact_axes, period_fields):
    """Keep note-period zeros separate from amounts verified for the target reporting period."""
    withheld = {}
    headers = [AXIS.fullmatch(compact(v)).groups() for v in table['rows'][0][1:]]
    for axis in (0, 1):
        column = headers.index(AXES[axis]) + 1
        gaps = [name for name, amounts in rows.items() if amounts[axis] is None]
        residual = None
        if (axis in exact_axes and len(gaps) == 1 and rows[gaps[0]][axis + 2] is not None
                and rows[gaps[0]][axis + 2] >= 0):
            residual = gaps[0]
            values = list(rows[residual])
            values[axis] = subtotal[axis] - sum(v[axis] for name, v in rows.items() if name != residual)
            rows[residual] = tuple(values)
        total_ref = reference(rel, table, len(table['rows']) - 1, column)
        # A printed subtotal dates the entire physical column, including cells with no number to index.
        if total_ref not in period_fields:
            continue
        printed_amounts={name:values[axis] for name,values in rows.items()}
        for r, (name, values) in enumerate(rows.items(), 1):
            if values[axis] != 0:
                continue
            mark = compact(table['rows'][r][column])
            if name == residual:
                siblings='、'.join(f'{other}{value:,.2f}元' for other,value in printed_amounts.items() if other!=name)
                origin=(('空白' if not mark else '横线')+f'，按分产品合计{subtotal[axis]:,.2f}元扣除'
                        f'{siblings}，差额为0.00元')
            elif amount(mark) is None:
                origin = ('空白' if not mark else '横线') + '，按该表图例为零'
            else:
                origin = '0.00元'
            field = AXES[axis][1]
            withheld.setdefault(name, {})[field] = (origin, total_ref)
            rows[name] = (*values[:axis], None, *values[axis + 1:])
    return withheld


def read_section(rel, blocks, start, item, sources, day, refs, *, period_fields=None, withheld=None):
    current = 'summary'
    parent = None
    sections = {}
    product_tables = {}
    body = takewhile(lambda b: not (NOTE_ITEM.match(compact(b.get('text'))) or
                                    NOTE_CHAPTER.match(compact(b.get('text')))), blocks[start + 1:])
    for block in body:
        if 'rows' not in block:
            text = compact(block.get('text'))
            if not text or CONTINUATION.fullmatch(text.strip('():')) or text.startswith('单位') and UNIT.search(text):
                continue
            caption = PRODUCT.fullmatch(label_key(text))
            current = 'product' if caption else None
            parent = caption[1] if caption else None
            if caption:
                refs.add(f"{rel}#docx/p/{block['index']}")
            continue
        if current is None:
            continue
        key = (current, parent)
        require(key not in sections)
        scale, positions = note_item_authority(blocks, block['index'], item, sources.issuer, day)
        try:
            attached,legend=attached_note_declarations(blocks,[block],sources.issuer,day,'flow',scale)
        except AmbiguousNote:
            if current=='summary':
                raise
            # The signed summary still establishes the segment totals without this product table.
            sections[key]=None
            continue
        refs.update(f'{rel}#docx/p/{i}' for i in [*positions,*attached])
        details, total = read_table(rel, block, scale, refs, legend)
        sections[key] = details, total, scale, exact_currency_columns(block, scale, legend)
        if current == 'product':
            product_tables[parent] = block
    require(('summary', None) in sections)
    groups, totals, summary_scale, exact_summary = sections.pop(('summary', None))
    require(totals == section_controls(sources, day, refs))
    children = {}
    for (_, name), result in sections.items():
        if result is None:
            children[name]={}
            continue
        rows, subtotal, scale, exact_child=result
        require(name in groups and groups[name] == subtotal)
        exact_axes = exact_summary & exact_child if scale == summary_scale else set()
        limits = product_amounts(rel, product_tables[name], rows, subtotal, exact_axes, period_fields or {})
        if withheld is not None:
            withheld.update({(name, child): details for child, details in limits.items()})
        children[name] = rows
    return groups, children


def verified_rows(sources, day, labels, *, withheld=None):
    from .direct_note_period_limits import source_columns
    candidates = [(rel, blocks, i, label_key(m[2])) for rel, blocks in sources.notes
                  for i, b in enumerate(blocks) if (m := NOTE_ITEM.match(compact(b.get('text'))))
                  and COMBINED.fullmatch(label_key(m[2]))]
    accepted = []
    for rel, blocks, i, item in candidates:
        refs = set()
        limits = {}
        try:
            groups, children = read_section(rel, blocks, i, item, sources, day, refs,
                                            period_fields=source_columns(sources, day), withheld=limits)
            from .direct_note_schedule_rollforward import actual_sources
            actual_sources(sources, refs)
        except AmbiguousNote:
            continue
        accepted.append((row_bindings(labels, groups, children), refs, limits))
    if len(accepted) != 1:
        return [(None, None)] * len(labels), set()
    bound, refs, limits = accepted[0]
    if withheld is not None:
        for r, (_, parent) in enumerate(bound):
            if parent is not None:
                path = (compact(labels[parent]), compact(labels[r]).removeprefix('其中:'))
                if path in limits:
                    withheld[path] = limits[path]
    return bound, refs


def disclose_product_period(builder, caption, metric, day, withheld, refs, *, narrative=False):
    from .direct_asset_note_disclosures import disclose_source_period
    fields = ('收入', '成本') if metric == '营业毛利润及毛利率' else (metric.removeprefix('营业'),)
    findings = []
    cells = set()
    for (parent, name), limits in withheld.items():
        for field in fields:
            if field in limits:
                origin, total_ref = limits[field]
                findings.append(f'{parent}分产品表中，{name}的{field}本期栏列示{origin}')
                cells.add(total_ref)
        if metric=='营业毛利润及毛利率' and '收入' in limits:
            profit='毛利润为0.00元，' if '成本' in limits else ''
            findings.append(f'按附注自身口径，{name}{profit}营业收入为零，毛利率不适用（分母为零）')
    if findings:
        scope = '。该分项的目标期间毛利润和毛利率待核实' if metric == '营业毛利润及毛利率' else ''
        disclosed=disclose_source_period(builder, caption, day, cells, '。'.join(findings) + scope + '。', refs,
                                         '分产品明细／' + metric, reason='product_component_period_unverified')
        if disclosed and not narrative:
            from .direct_segment_disclosure_records import aliases_for,measure_names
            sources=builder.facts.component_shares
            limited=sources.__dict__.setdefault('undated_product_aliases',{})
            for path,limits in withheld.items():
                if metric=='营业毛利润及毛利率' and '收入' in limits:
                    sources.__dict__.setdefault('note_zero_margin_basis',{})[day,path]=(limits,refs)
                for _,field in measure_names(metric):
                    if field not in limits and field in ('收入','成本'):
                        continue
                    for alias in aliases_for(path[-1],field):
                        limited.setdefault((day,alias),{}).setdefault(path,set()).update(
                            {sources.para(caption['index']),*(v[1] for v in limits.values())})
