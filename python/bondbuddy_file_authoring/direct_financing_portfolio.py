"""Disclose reproducible portfolio shares with their actual population and measurement basis."""
from collections import defaultdict
from datetime import date
from decimal import Decimal, ROUND_HALF_UP
import re

from . import direct_debt_disclosures as debt
from .direct_closed_statement_details import security_class
from .direct_component_note import AmbiguousNote
from .direct_financial_ratio_schedules import attached_basis
from .direct_note_schedule_rollforward import actual_sources, header_basis_safe, schedule_context
from .direct_debt_tenor import loan_headers
from .direct_relationship_disclosures import attached_disclosure
from .direct_source_facts import UNIT, compact, periods


TEN_THOUSAND = Decimal(10_000)
TWO_PLACES = Decimal('.01')
BANDS = ('1年以内（含）', '1年以上至3年（含）', '3年以上至5年（含）', '5年以上')
RANGE = rf'({debt.DATES.pattern})[-—–~～至]({debt.DATES.pattern})'
RULE = re.compile('债[务務]类型、期限|信用[/、]担保结构|借款担保方式')
INACTIVE = re.compile('示例|样例|反例|不适用|无需|不必|停用|废止|已撤回|仅供参考')
STARTS = ('按合并附注列示金额及报表勾稽，已列融资工具小计', '按借款附注逐笔列示余额（含一年内到期部分）及担保组合归类',
          '沿用原稿银行分类，按可与历史分类金额勾稽的各笔贷款汇总')


def published_paragraph(text):
    return text.startswith(STARTS) or bool(re.match(r'^以\d{4}-\d{2}-\d{2}为测算日，按合同最终到期日划分剩余期限。', text))


def active_rules(knowledge):
    return [k for k in knowledge if RULE.search(k['text']) and not INACTIVE.search(k['text'])]


def number(value):
    return format(value.quantize(TWO_PLACES, rounding=ROUND_HALF_UP), ',.2f')


def money(yuan):
    return number(yuan / TEN_THOUSAND) + '万元'


def shares(groups, denominator):
    return '、'.join(f'{label}{money(value)}（{number(value * 100 / denominator)}%）'
                    for label, value in groups.items())


def maturity_band(term, point, explicit_end=''):
    """Classify only a dated maturity field or contract intervals with a common final date."""
    term = compact(term)
    explicit_end = compact(explicit_end)
    if term and not re.fullmatch(rf'{RANGE}(?:[/、;；]{RANGE})*', term):
        return None
    ends = set()
    if explicit_end:
        if not debt.DATES.fullmatch(explicit_end):
            return None
        try:
            end = date(*map(int, re.findall(r'\d+', explicit_end)))
        except ValueError:
            return None
        if end < point:
            return None
        ends.add(end)
    for interval in re.finditer(RANGE, term):
        try:
            start, end = [date(*map(int, re.findall(r'\d+', raw))) for raw in interval.groups()]
        except ValueError:
            return None
        if not start <= point <= end:
            return None
        ends.add(end)
    if len(ends) != 1:
        return None
    end = ends.pop()
    for band, years in enumerate((1, 3, 5)):
        try:
            anniversary = point.replace(year=point.year + years)
        except ValueError:
            anniversary = point.replace(year=point.year + years, day=28)
        if end <= anniversary:
            return band
    return 3


def outstanding(entries, field):
    if not entries:
        return ''
    names = '、'.join(f'{e["borrower"]}向{e["lender"]}借款{money(e["gross"])}' for e in entries)
    return f'另有{len(entries)}笔列示余额合计{money(sum(e["gross"] for e in entries))}的{field}待核实，涉及{names}。'


def contract_groups(entries, end):
    security = defaultdict(Decimal)
    maturity = defaultdict(Decimal)
    missing_security, missing_date = [], []
    point = date.fromisoformat(end)
    for record in entries:
        value = record['gross']
        if value < 0:
            return '', ''
        category = security_class(record.get('category', ''))
        printed = record.get('printed_security_category')
        leaf = security_class(printed) if printed else None
        if printed:
            category = leaf if not record.get('category') or leaf == category else None
        if category and not record.get('security_disputes'):
            order = ('信用', '保证', '抵押', '质押')
            label = '、'.join(s for s in order if s in category) + '借款'
            security[label] += value
        else:
            missing_security.append(record)
        band = maturity_band(record.get('term', ''), point, record.get('end', ''))
        if band is None:
            missing_date.append(record)
        else:
            maturity[band] += value
    secured = dated = ''
    security_total, dated_total = sum(security.values()), sum(maturity.values())
    if security_total:
        secured = (f'按借款附注逐笔列示余额（含一年内到期部分）及担保组合归类，可分类余额合计{money(security_total)}。'
                   f'占可分类借款余额的比重分别为{shares(security, security_total)}。'
                   + outstanding(missing_security, '担保方式'))
    if dated_total:
        amounts = {label: maturity[i] for i, label in enumerate(BANDS)}
        dated = (f'以{end}为测算日，按合同最终到期日划分剩余期限。'
                 f'附注可判定到期日的{len(entries)-len(missing_date)}笔借款列示余额合计{money(dated_total)}，'
                 f'各档占可判定余额的比重分别为{shares(amounts, dated_total)}。'
                 + outstanding(missing_date, '最终到期日')
                 + '各档按整笔余额归类。分期偿付金额和实际未偿本金须以还本计划及账务记录核实。')
    return secured, dated


def date_note(index, end):
    dates = sorted({i['declared_period'] for i in index['issues']
                    if i.get('reason') == 'loan_note_period_definition_conflicts_with_cover'})
    if not dates:
        return ''
    return f'附注封面报告期末为{end}，附注正文期末定义为{"、".join(dates)}，分项余额的报告日归属待核实。'


def unit_anchor(builder, table, before):
    sources = builder.facts.component_shares
    t, _, unit, _, recent = table
    candidates = [(i, s) for i, s in recent if UNIT.fullmatch(compact(s).rstrip('、%'))]
    if len(candidates) != 1:
        return None
    idx = candidates[0][0]
    # A previous copy of this table's own disclosure can stand between its unit and its header.
    # All other local declarations still participate in the basis check.
    ctx = schedule_context(sources, {'index': idx+1})
    # Word may put a non-paragraph page marker between a dated table caption and its unit.
    # Recover only a numbered, issuer-specific caption already bound to this loan roster.
    if not any('发行人' in s.replace(sources.issuer,'发行人') for _, s in ctx):
        captions = [i for i,s in recent if i<idx and re.match(r'^表\s*[\d一二三四五六七八九十]',s)
                    and '发行人' in s.replace(sources.issuer,'发行人')]
        if len(captions)==1:
            ctx = [(i,s) for i,s in recent if i>=captions[0]]
    for i in range(idx+1, t['index']):
        raw = sources.blocks.get(i, {}).get('text', '')
        if raw and not published_paragraph(raw):
            ctx.append((i, raw))
    declarations = list(attached_basis(sources, t, through_section=True))
    if ((t.get('entity_section') or {}).get('name') not in (None, sources.issuer)
            or not any('发行人' in s.replace(sources.issuer, '发行人') for _, s in ctx)
            or not header_basis_safe([[s] for _, s in (*ctx, *declarations)], sources.issuer, 'consolidated', unit)):
        return None
    dates = {d for _, line in ctx for d, k, _ in periods(line) if k == 'point'}
    dates.update(d for cell in t['rows'][0] for d, k, _ in periods(cell) if k == 'point')
    if before not in dates:
        return None
    return sources.blocks[candidates[0][0]]


def has_loan_rates(sources, refs):
    for path, blocks in sources.notes:
        prefix = path + '#docx/t/'
        tables = {int(r[len(prefix):].split('/')[0]) for r in refs if r.startswith(prefix)}
        for block in blocks:
            if block['index'] not in tables or not block.get('rows'):
                continue
            head = block['rows'][0]
            if 'borrower' in debt.field_map(head) and any(re.search('利率|年息|融资成本', compact(v)) for v in head):
                return True
    return False


def emit(builder, anchor, reason, text, refs, siblings=()):
    if not text:
        return
    sources = builder.facts.component_shares
    location = f'docx/p/{anchor["index"]}'
    allowed = [o['new'] for o in builder.operations if o['kind']=='insert_after' and o['location']==location]
    found = attached_disclosure(sources, [*allowed, *siblings], anchor, text)
    at = found or anchor
    builder.add('unchanged' if found else 'ready', 'referenced_note_conflict', f'docx/p/{at["index"]}',
                at['text'], reason, refs=sorted({*refs, sources.para(anchor['index']), sources.para(at['index'])}),
                rules=active_rules(builder.knowledge), new=text, op='insert_after',
                extra=dict(row_label='融资台账分项', disclosed_gap=True, gap_summary=text))


def instrument_text(totals, table):
    required = ('interest', 'bank', 'bonds', 'lease')
    if not all(key in totals for key in required):
        return None
    keys = [debt._bucket(row[0]) for row in table['rows'][2:]]
    if (len(set(keys)) != len(keys) or keys[-1:] != ['interest'] or 'bank' not in keys or 'lease' not in keys
            or any(key not in totals for key in keys)):
        return None
    grouped = {k: totals[k][0] for k in keys[:-1]}
    subtotal = sum(grouped.values())
    known = sum(totals[k][0] for k in ('bank', 'bonds', 'lease'))
    if subtotal <= 0 or min(grouped.values()) < 0 or subtotal != known:
        return None
    if (not totals.get('component_periods') and not totals.get('unverified_perimeter')
            and not totals.get('known_principal_subtotals')):
        return None
    names = {'bank': '银行借款', 'lease': '融资租赁'}
    components = {names.get(k, k): value for k, value in grouped.items()}
    text = (f'按合并附注列示金额及报表勾稽，已列融资工具小计{money(subtotal)}，'
            f'各工具金额及其占该小计的比重为{shares(components, subtotal)}。')
    due_keys = ('bank_current', 'bonds_current', 'lease_current')
    if all(k in totals for k in due_keys):
        due = {label: totals[k][0] for k, label in zip(due_keys, ('银行借款', '债券融资', '融资租赁'))}
        total_due = sum(due.values())
        if min(due.values()) >= 0 and total_due > 0:
            text += (f'其中，按一年内到期列报的三类金额小计{money(total_due)}，'
                     f'各类金额及其占一年内列示小计的比重为{shares(due, total_due)}。')
    if 'interest' in totals.get('unverified_perimeter', ()):
        text += '发行人全口径有息债务分母及各工具占全口径的比例待核实。'
    if 'current' in totals.get('unverified_perimeter', ()):
        text += '一年内到期的全口径金额待核实。'
    refs = {ref for key in (*keys, *due_keys) if key in totals for ref in totals[key][1]}
    return text, refs


def bind(builder, tables, totals, index, before, end):
    sources = getattr(builder.facts, 'component_shares', None)
    if not sources or 'bank' not in totals or not all(index['complete_contract_inventory'].values()):
        return
    books = [*index['short'], *index['long']]
    boundary = date_note(index, end)
    for table in tables:
        t, kind, _, fields, ctx = table
        if kind not in ('bank', 'interest'):
            continue
        anchor = unit_anchor(builder, table, before)
        if not anchor:
            continue
        base_refs = {sources.para(i) for i, _ in ctx}
        if kind == 'interest':
            result = instrument_text(totals, t)
            if result:
                body, refs = result
                try:
                    actual_sources(sources, refs, header_reader=loan_headers)
                except AmbiguousNote:
                    continue
                emit(builder, anchor, 'financing_instrument_portfolio', body + boundary, refs | base_refs)
            continue
        if not fields.keys() >= {'lender', 'borrower', 'gross'} or not books:
            continue
        refs = {r for kind in ('short', 'long') for r in index['controls'][kind]} | base_refs
        try:
            actual_sources(sources, refs, header_reader=loan_headers)
        except AmbiguousNote:
            continue
        secured, dated = contract_groups(books, end)
        refs.update(ref for record in books for _, ref in record.get('security_disputes', ()))
        security_trigger = (active_rules(builder.knowledge)
                            or any(any('担保贷款' in compact(row[0]) for row in other[0]['rows'])
                                   for other in tables if other[1] == 'tenor')
                            or any('category' in other[3] for other in tables if other[1] in ('short', 'long', 'bank')))
        texts = {}
        if secured and security_trigger:
            texts['financing_security_portfolio'] = secured + boundary
        if dated and ('term' in fields or 'end' in fields):
            if not has_loan_rates(sources, refs):
                dated += '借款明细未逐笔列示执行利率，利率分布及加权成本待取得合同和调息记录后核实。'
            texts['financing_contract_maturity_portfolio'] = dated + boundary
        for reason, text in texts.items():
            emit(builder, anchor, reason, text, refs, texts.values())


def bank_disclosure(builder, anchor, assignments, index, end, refs):
    """Only print amounts invariant under every historically compatible lender assignment."""
    amounts = {}
    for label, possibilities in assignments.items():
        pairs = {(current[0].value, current[1].value) for _, current in possibilities}
        if len(pairs) != 1:
            return
        amounts[label] = pairs.pop()
    balances = {s: pair[0] for s, pair in amounts.items()}
    due = {s: pair[1] for s, pair in amounts.items()}
    full_total, due_total = sum(balances.values()), sum(due.values())
    if min(full_total, due_total) <= 0:
        return
    text = (f'沿用原稿银行分类，按可与历史分类金额勾稽的各笔贷款汇总。'
            f'列示余额合计约{money(full_total)}，各类金额及占该银行借款小计的比重为{shares(balances, full_total)}。'
            f'其中账列一年内到期金额合计约{money(due_total)}，各类金额及占该到期小计的比重为{shares(due, due_total)}。'
            + date_note(index, end))
    emit(builder, anchor, 'financing_bank_portfolio', text, refs)
