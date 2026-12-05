"""Keep a named bond guarantor's solvency analysis bound to that guarantor's reporting period."""
import re
from collections import defaultdict
from decimal import Decimal, ROUND_HALF_UP

from .direct_obligations_narrative import TARGET, dated
from .direct_source_facts import UNIT_SCALE, compact, index_sources, periods


CHAPTER = re.compile(r'^第[一二三四五六七八九十\d]+[章节](?:债券)?增信(?:机制|情况|措施)$')
SOLVENCY = re.compile(r'^(?:\([一二三四五六七八九十\d]+\)|[一二三四五六七八九十\d]+[、.])?'
                      r'(?:增信机构|担保人)(?:的)?偿债能力(?:指标|分析)$')
GUARANTOR = re.compile(r'^(?:本期|本次)债券由(?P<name>[\u3400-\u9fffA-Za-z0-9()]{2,75}?'
                       r'(?:有限责任公司|有限公司|股份公司|集团公司))'
                       r'(?:\((?:以下简称|下称).*?\))?提供[^。;,]{0,40}?(?:保证担保|连带责任保证)[,。;]')
RATIOS = {
    '资产负债率': ('负债合计', '资产总计', 100, '%'),
    '流动比率': ('流动资产合计', '流动负债合计', 1, '倍'),
}


def current_analysis(sources, owner, day, metrics, evidence):
    facts, _ = index_sources(sources.root, sources.data, owner)
    buckets = defaultdict(list)
    for f in facts:
        if (f['issuer'] == owner and f['scope'] == 'consolidated' and f['period'] == day
                and f['period_kind'] == 'point' and f['topic'] == 'balance' and f['unique_column']
                and f.get('issuer_statement_evidence') and f['unit'] in UNIT_SCALE):
            buckets[f['key']].append(f)
    presented = []
    missing = []
    for metric in metrics:
        formula = RATIOS.get(metric)
        if formula is None:
            missing.append(metric)
            continue
        numerator, denominator, scale, unit = formula
        pairs = [(a, b) for a in buckets[numerator] for b in buckets[denominator]
                 if a['source'].rsplit('/', 1)[0] == b['source'].rsplit('/', 1)[0]]
        # A conflicting or incomplete version cannot corroborate a single current ratio.
        vals = [{Decimal(f['value']) * UNIT_SCALE[f['unit']] for f in buckets[key]}
                for key in (numerator, denominator)]
        if not pairs or any(len(v) != 1 for v in vals) or next(iter(vals[1])) <= 0:
            missing.append(metric)
            continue
        value = next(iter(vals[0])) * scale / next(iter(vals[1]))
        for pair in pairs:
            for f in pair:
                evidence.update([f['source'], *f['issuer_statement_evidence']])
        presented.append(f'{metric}为{value.quantize(Decimal(".01"), rounding=ROUND_HALF_UP):.2f}{unit}')
    return presented, missing


def bind(builder, blocks):
    subject = [r for r in builder.knowledge if '担保人及参考发行人不得混入本企业' in compact(r['text'])]
    current = [r for r in builder.knowledge if '有评级/增信以本期报告及合同为准' in compact(r['text'])]
    if not subject or not current:
        return
    sources = builder.facts.component_shares
    chapter = None
    heading = None
    owners = {}
    table = None
    for block in blocks:
        text = compact(block.get('text'))
        if block.get('toc_entry'):
            continue
        if re.match(r'^第.{1,7}[章节]', text):
            chapter = block['index'] if CHAPTER.fullmatch(text) else None
            owners = {}
            heading = table = None
        if chapter is None:
            continue
        declaration = GUARANTOR.match(text)
        if declaration:
            owners[declaration['name']] = block['index']
        if SOLVENCY.fullmatch(text):
            heading, table = block['index'], None
            continue
        if block.get('heading_level') is not None:
            heading = table = None
        if heading is None or len(owners) != 1:
            continue
        owner, owner_anchor = next(iter(owners.items()))
        if owner == sources.issuer:
            continue
        if 'rows' in block:
            rows = block['rows']
            if rows and rows[0] and compact(rows[0][0]) in ('项目','财务指标','主要财务指标','指标'):
                table = block
            continue
        dates = {d for d, kind, _ in periods(text) if kind == 'point'}
        if not table or '担保人' not in text or not dates or not any(k in text for k in RATIOS):
            continue
        headers = [(c,d) for c,v in enumerate(table['rows'][0]) for d,kind,_ in periods(v) if kind=='point']
        if not headers:
            continue
        old = max(d for _,d in headers)
        columns = {c for c,d in headers if d == old}
        day = builder.pairs.get(('consolidated',old))
        if old != max(dates) or not day or day <= old or len(columns) != 1:
            continue
        evidence = {TARGET, *(sources.para(n) for n in (owner_anchor, chapter, heading, block['index']))}
        evidence.add(sources.cell(table, 0, columns.pop()))
        metrics = []
        for i,row in enumerate(table['rows'][1:],1):
            if not row or not compact(row[0]):
                continue
            metrics.append(compact(row[0]))
            evidence.add(sources.cell(table,i,0))
        if not metrics or None in evidence:
            continue
        known, missing = current_analysis(sources, owner, day, dict.fromkeys(metrics), evidence)
        cutoff = dated(day,'point')
        summary = (f'截至{cutoff}，原稿具名担保人{owner}的' + '、'.join(missing)
                   + '及相应偿债能力尚待核实，请核对担保人本期财务资料。') if missing else ''
        disclosure = f'原稿所列担保人指标和分析的最近一期截至{dated(old,"point")}。'
        if known:
            disclosure += f'截至{cutoff}，根据{owner}本期合并报表，' + '，'.join(known) + '。'
        disclosure += summary
        following = sources.blocks.get(block['index']+1,{})
        existing = following.get('text') == disclosure
        anchor = following if existing else block
        evidence.add(sources.para(anchor['index']))
        builder.add('unchanged' if existing else 'ready', 'guarantor_solvency', f'docx/p/{anchor["index"]}',
                    anchor['text'], 'guarantor_solvency_reporting_cutoff', refs=sorted(evidence),
                    rules=[*subject,*current], new=disclosure, op='insert_after',
                    extra=dict(period=day,row_label='担保人偿债能力',disclosed_gap=bool(missing),gap_summary=summary))
        heading = table = None
