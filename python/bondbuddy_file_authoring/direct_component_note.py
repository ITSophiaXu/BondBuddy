"""Recover a component's gross balance from the issuer's physically printed note schedules."""
import re
from datetime import date
from decimal import Decimal, ROUND_HALF_UP

from .direct_narrative_series import NON_STATUTORY, OTHER_COMPANY, THIRD_PARTY, contradicted
from .direct_source_facts import (
    COMPANY, CONTINUATION, DATE, FOREIGN, NOTE_CHAPTER, NOTE_ITEM, UNIT, UNIT_SCALE,
    amount, compact, label_key, periods, scopes,
)


POINT = {'期末余额': 'closing', '期末': 'closing', '期末数': 'closing',
         '年初余额': 'opening', '年初': 'opening', '期初余额': 'opening', '期初': 'opening'}
CHAPTER = re.compile(r'(?:发行人)?合并财务报表(?:主要|重要)?(?:项目|科目)?(?:附注|注释|说明)')
NUMBERED = re.compile(r'^(?:\d+[、.]|[(]\d+[)])')
EMPTY = {'', '-', '—', '–'}
DEFINITION = re.compile(r'[“"]?(期末|期初|年初)[”"]?(?:指|为|是)[:：]?([^，,。；;]+)')
SUBJECT = re.compile(r'(?:编制单位|编报单位|核算主体|编制主体|报表主体|报告主体|公司名称)[:：为是]\s*([^，,。；;]+)')


class AmbiguousNote(ValueError):
    """A relevant note schedule cannot certify the requested balance."""


def require(condition):
    if not condition:
        raise AmbiguousNote()


def cent(value):
    return value.quantize(Decimal('.01'), rounding=ROUND_HALF_UP)


def cover_refs(blocks, issuer, end):
    front = []
    for block in blocks:
        if block['index'] >= 12:
            break
        line = compact(block.get('text'))
        if NOTE_CHAPTER.match(line):
            break
        if line:
            front.append((block['index'], line))
    titles = {i for i, s in front if '财务报表附注' in s}
    if not titles:
        return []
    owners, days = [], []
    for i, line in front:
        # A nearby standalone date or issuer can form the other lines of a cover.
        # Remove only recognized tokens so a joint issuer or subsidiary name cannot qualify.
        residual = DATE.sub('', line.replace(issuer, '', 1).replace('财务报表附注', ''))
        if not re.fullmatch(r'(?:合并)?[()、.-]*', residual):
            if i in titles or COMPANY.search(line):
                return []
            continue
        if len(list(DATE.finditer(line))) != len(periods(line)):
            return []
        if issuer in line:
            owners.append(i)
        days.extend((i, d) for d, _, _ in periods(line))
    if owners and {d for _, d in days} == {end}:
        return [*sorted(titles), *owners, *(i for i, _ in days)]
    return []


def other_subject(line, issuer):
    remaining = line.replace(issuer, '发行人').rstrip('。；;')
    return (any(s.rstrip('。') != issuer for s in SUBJECT.findall(line)) or
            contradicted(remaining, '发行人') or
            ('parent' in scopes(remaining) and ('口径' in remaining or '财务报表' in remaining)) or
            (re.search('报表|附注|口径|主体', remaining) and
             (NON_STATUTORY.search(remaining) or THIRD_PARTY.search(remaining) or OTHER_COMPANY.search(remaining))))


def currency(line):
    return UNIT.search(line) or FOREIGN.search(line) and ('单位' in line or '币种' in line)


def authority(contexts, issuer, end):
    policies = [p for context in contexts for p in context]
    year = date.fromisoformat(end).year
    openings = {f'{year}-01-01', f'{year-1}-12-31'}
    for _, line in policies:
        require(not other_subject(line, issuer))
        for term, phrase in DEFINITION.findall(line):
            # An impossible 期末 declaration cannot date a table. The two
            # independently dated workbook comparisons below must resolve the column.
            allowed = {end} if term == '期末' else openings
            require(all(day in allowed and kind == 'point' for day, kind, _ in periods(phrase)))
    for context in reversed(contexts):
        declarations = [s for _, s in context if currency(s)]
        if declarations:
            units = {u for s in declarations for u in UNIT.findall(s)}
            require(len(units) == 1 and not any(FOREIGN.search(s) for s in declarations))
            return UNIT_SCALE[units.pop()], [i for i, _ in policies]
    raise AmbiguousNote()


def relevant_schedules(blocks, issuer, topic, component, end, *, classify=None, item_schedule=None):
    groups = []
    section = current = schedule = None
    global_policy, section_policy, item_policy, local = [], [], [], []
    before_chapters, before_items, before_headings = True, False, False
    for block in blocks:
        i = block['index']
        if 'rows' in block:
            if schedule is not None:
                local_policy = [(n, s) for n, s in local if not CONTINUATION.fullmatch(s.strip('():'))]
                require(all(currency(s) or DEFINITION.search(s) or SUBJECT.search(s) for _, s in local_policy))
                scale, refs = authority([global_policy, section_policy, item_policy, local_policy], issuer, end)
                schedule.append((block, scale, refs))
            continue
        line = compact(block.get('text'))
        if not line:
            continue
        if NOTE_CHAPTER.match(line):
            before_chapters, before_items, before_headings = False, True, False
            section = i if CHAPTER.fullmatch(label_key(line).replace(issuer, '发行人')) else None
            current = schedule = None
            section_policy, item_policy, local = [], [], []
        elif match := NOTE_ITEM.match(line):
            before_items, before_headings = False, True
            schedule, local = None, []
            current, item_policy = None, []
            if section is not None and label_key(match[2]) == topic:
                current = {'refs': [section, i], 'summary': [], 'detail': []}
                groups.append(current)
                if item_schedule:
                    schedule = []
                    current[item_schedule].append(schedule)
        elif NUMBERED.match(line):
            before_headings = False
            schedule, local = None, []
            if current is None:
                continue
            title = label_key(line)
            if classify is not None:
                category = classify(title)
                if category is None:
                    continue
            elif re.fullmatch(re.escape(topic) + r'(?:分类|构成)(?:情况|列示|披露|明细)?表?', title):
                category = 'summary'
            elif re.fullmatch(re.escape(component) + r'(?:构成|明细)?(?:情况|列示)?表?', title):
                category = 'detail'
            else:
                continue
            schedule = []
            current[category].append(schedule)
            current['refs'].append(i)
        elif schedule is not None:
            local.append((i, line))
        elif currency(line) or DEFINITION.search(line) or SUBJECT.search(line) or other_subject(line, issuer):
            if before_chapters:
                global_policy.append((i, line))
            elif section is not None and before_items:
                section_policy.append((i, line))
            elif current is not None and before_headings:
                item_policy.append((i, line))
    return [g for g in groups if g['summary'] or g['detail']]


def reference(rel, table, row, col, header=False):
    coords = table['source_coords' if header else 'coords'][row]
    require(col < len(coords) and coords[col] is not None)
    return f'{rel}#docx/t/{table["index"]}/{row}/{coords[col]}'


def summary_cells(rel, tables, component, refs, component_cells=None):
    found = {}
    for table, scale, unit_refs in tables:
        rows = table['rows']
        require(len(rows) >= 4 and label_key(rows[0][0]) in ('项目', '类别', '分类'))
        require(len(rows[0]) == len(rows[1]) and all(len(r) == len(rows[0]) for r in rows))
        labels = [label_key(r[0]) for r in rows[2:]]
        require(labels[-1] in ('合计', '总计') and len(set(labels)) == len(labels) and component in labels[:-1])
        selected = labels.index(component) + 2
        parent = None
        columns = {}
        for c in range(1, len(rows[0])):
            head = compact(rows[0][c])
            if head:
                require(head in POINT)
                parent = (POINT[head], reference(rel, table, 0, c, True))
            require(parent is not None)
            period, period_ref = parent
            columns.setdefault(period, {})
            measure = compact(rows[1][c])
            require(measure and measure not in columns[period] and
                    measure in ('账面余额', '账面价值', '跌价准备', '减值准备', '坏账准备', '损失准备'))
            columns[period][measure] = c
            refs.add(period_ref)
        for period, measures in columns.items():
            require(period not in found and {'账面余额', '账面价值'} <= set(measures))
            gross_col, net_col = measures['账面余额'], measures['账面价值']
            gross = amount(rows[selected][gross_col])
            if period=='closing' and component_cells is not None:
                component_cells.add(reference(rel,table,selected,gross_col))
            net = amount(rows[-1][net_col])
            require(gross is not None and net is not None)
            # The independent statement is net. Only the component's gross amount
            # enters the requested ratio, even when both printed component values agree.
            refs.update(reference(rel, table, r, c, r < 2) for r, c in (
                (1, gross_col), (1, net_col), (selected, 0), (selected, gross_col),
                (len(rows)-1, 0), (len(rows)-1, net_col)))
            printed = []
            for r in range(2, len(rows)-1):
                val = amount(rows[r][net_col])
                require(val is not None or compact(rows[r][net_col]) in EMPTY)
                if val is not None:
                    printed.append(val)
                    refs.add(reference(rel, table, r, net_col))
            require(printed and sum(printed) == net)
            found[period] = (gross * scale, net * scale)
        refs.update(f'{rel}#docx/p/{i}' for i in unit_refs)
    require(set(found) == {'closing', 'opening'})
    return found


def detail_total(rel, tables, expected, refs):
    printed, prior_header, total, prior_rows = [], None, None, set()
    for table, scale, unit_refs in tables:
        rows = table['rows']
        require(len(rows) > 1 and total is None)
        header = tuple(map(compact, rows[0]))
        require(header[0] in ('项目', '项目名称', '明细项目') and
                (prior_header is None or header == prior_header))
        columns = [c for c, name in enumerate(header) if POINT.get(name) == 'closing']
        require(len(columns) == 1)
        col = columns[0]
        prior_header = header
        refs.update((reference(rel, table, 0, 0, True), reference(rel, table, 0, col, True)))
        refs.update(f'{rel}#docx/p/{i}' for i in unit_refs)
        for r, row in enumerate(rows[1:], 1):
            require(len(row) == len(header))
            label = label_key(row[0])
            value = amount(row[col])
            refs.update((reference(rel, table, r, 0), reference(rel, table, r, col)))
            if label in ('合计', '总计'):
                require(r == len(rows)-1 and value is not None)
                total = value * scale
            else:
                key = tuple(map(compact, row))
                require(label and not label.endswith(('小计', '合计', '总计')) and key not in prior_rows)
                prior_rows.add(key)
                require(value is not None or compact(row[col]) in EMPTY)
                if value is not None:
                    printed.append(value * scale)
    # Blank detail cells contribute no assertion of a zero individual balance.
    require(printed and total == sum(printed) == expected)


def note_balance(materials, issuer, topic, component, end, closing, opening, previous, component_cells=None):
    """Return one gross balance in yuan and its physical witnesses from one locked note."""
    if not issuer or any(v is None for v in (closing, opening, previous)):
        return None
    if cent(closing) in (cent(opening), cent(previous)):
        return None
    candidates = []
    try:
        for rel, blocks in materials:
            covers = cover_refs(blocks, issuer, end)
            if not covers:
                continue
            for group in relevant_schedules(blocks, issuer, topic, component, end):
                require(len(group['summary']) == len(group['detail']) == 1)
                refs = {f'{rel}#docx/p/{i}' for i in [*covers, *group['refs']]}
                amounts = summary_cells(rel, group['summary'][0], component, refs,component_cells)
                gross, net = amounts['closing']
                require(cent(net) == cent(closing) and cent(amounts['opening'][1]) == cent(opening))
                detail_total(rel, group['detail'][0], gross, refs)
                candidates.append((gross, sorted(refs)))
    except AmbiguousNote:
        return None
    return candidates[0] if len(candidates) == 1 else None
