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
        if any(marker_meaning(row[c],legend) in ('not_applicable','not_disclosed') for row in table['rows'][1:]):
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


def read_section(rel, blocks, start, item, sources, day, refs):
    current = 'summary'
    parent = None
    sections = {}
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
        # A printed product with a known comparative can be the sole missing
        # current component of a closed breakdown. Each measure closes independently.
        for axis in (0,1):
            gaps=[key for key,amounts in rows.items() if amounts[axis] is None]
            if (scale == summary_scale and axis in exact_summary & exact_child and len(gaps)==1
                    and rows[gaps[0]][axis+2] is not None and rows[gaps[0]][axis+2] >= 0):
                key=gaps[0]
                amounts=list(rows[key])
                amounts[axis]=subtotal[axis]-sum(row[axis] for other,row in rows.items() if other!=key)
                rows[key]=tuple(amounts)
        children[name] = rows
    return groups, children


def verified_rows(sources, day, labels):
    candidates = [(rel, blocks, i, label_key(m[2])) for rel, blocks in sources.notes
                  for i, b in enumerate(blocks) if (m := NOTE_ITEM.match(compact(b.get('text'))))
                  and COMBINED.fullmatch(label_key(m[2]))]
    accepted = []
    for rel, blocks, i, item in candidates:
        refs = set()
        try:
            groups, children = read_section(rel, blocks, i, item, sources, day, refs)
            from .direct_note_schedule_rollforward import actual_sources
            actual_sources(sources, refs)
        except AmbiguousNote:
            continue
        accepted.append((row_bindings(labels, groups, children), refs))
    return accepted[0] if len(accepted) == 1 else ([(None, None)] * len(labels), set())
