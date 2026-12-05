"""Join named creditors and investees to actual note schedules while preserving historical legal names."""
from collections import defaultdict
from decimal import Decimal
from os.path import commonprefix
import re
from typing import NamedTuple

from . import direct_related_payable_aging as aging
from .direct_component_note import AmbiguousNote, NUMBERED, reference, require
from .direct_note_schedule_rollforward import actual_sources
from .direct_source_facts import NOTE_CHAPTER, NOTE_ITEM, amount, compact, periods


WITHDRAWN = re.compile(r'(?:撤回|撤销|已(?:经)?作废|不(?:予|再)采信|不(?:作为|代表)实际|仅(?:为|作)(?:模拟|示例)|尚未生效)')
SCENARIO = re.compile(r'模拟|预测|情景|示例|备考|预算数|非实际')
RELATION = re.compile(r'(?:\d+[、.]|\(\d+\))?对(联营|合营)企业投资明细(?:情况)?[:：]?')
ROSTER = re.compile(r'^(?:截至|截止)([^,]+),(?:发行人|本公司)(?:主要|重要)?参股(?:公司|企业)基本情况如下(?:表)?[:：。]?')
MOVEMENTS = {'追加投资':1,'减少投资':-1,'权益法下确认的投资损益':1,'其他综合收益调整':1,'其他权益变动':1,
             '宣告发放现金股利或利润':-1,'计提减值准备':-1,'其他':1}


class Investment(NamedTuple):
    family: str
    opening: Decimal | None
    closing: Decimal
    movements: tuple
    refs: set


def cited_rules(builder, clause):
    return [r for r in builder.knowledge if f'sse-application-2023.md#{clause.lower()})' in r['text']
            and not re.search(r'不适用|无需|不必|示例|反例', r['text'])]


def active_schedule(blocks, index):
    """A cancellation or illustrative declaration attached to a schedule also applies to its continuations."""
    position = next(i for i, block in enumerate(blocks) if block['index'] == index)
    for step in (1, -1):
        i = position + step
        while 0 <= i < len(blocks):
            block = blocks[i]
            i += step
            line = compact(block.get('text'))
            if NOTE_ITEM.match(line) or NOTE_CHAPTER.match(line) or NUMBERED.match(line):
                break
            if WITHDRAWN.search(line) or SCENARIO.search(line):
                return False
    return True


def associates(sources, notes, day):
    from .direct_relationship_disclosures import LEGAL
    output = defaultdict(list)
    for rel, blocks, cover in notes:
        family = None
        opened = {}
        closed = {}

        def finish():
            for name, rows in closed.items():
                initial = opened.get(name, [])
                if len(rows) != 1 or len(initial)>1:
                    continue
                ending, later, refs = rows[0]
                opening, early, start_refs = initial[0] if initial else (None, (), set())
                flows = early + later
                reconciled = (opening is not None and len({label for label,_ in flows})==len(flows) and
                              opening + sum(value*MOVEMENTS[label] for label,value in flows)==ending)
                output[name].append(Investment(family, opening, ending, flows if reconciled else (), refs | start_refs))

        for b in blocks:
            line = compact(b.get('text'))
            heading = RELATION.fullmatch(line)
            if heading or NOTE_ITEM.match(line) or NOTE_CHAPTER.match(line) or NUMBERED.match(line):
                if family:
                    finish()
                family = heading[1] if heading else None
                opened, closed = {}, {}
                if heading:
                    title = b['index']
                continue
            rows = b.get('rows')
            if not (family and rows and compact(rows[0][0]) == '被投资单位' and active_schedule(blocks, b['index'])):
                continue
            head = list(map(compact, rows[0]))
            try:
                scale, _, locations = aging.printed_basis(blocks, b, sources.issuer, '', day, '长期股权投资')
                proof = {f'{rel}#docx/p/{i}' for i in [*cover, *locations, title]}
                actual_sources(sources,proof | {reference(rel,b,0,0,True)})
                labels = list(head)
                header_rows = [0]*len(head)
                if len(rows)>1 and not compact(rows[1][0]) and len(rows[1])==len(head):
                    for j, sublabel in enumerate(rows[1]):
                        if compact(sublabel) in MOVEMENTS:
                            labels[j], header_rows[j] = compact(sublabel), 1
                for label, store in [('年初余额', opened), ('期初余额', opened), ('期末余额', closed)]:
                    if head.count(label) != 1:
                        continue
                    col = head.index(label)
                    for ri, row in enumerate(rows[1:], 1):
                        name = compact(row[0])
                        value = amount(row[col]) if len(row) > col else None
                        if not LEGAL.fullmatch(name) or len(row)!=len(head) or value is None or value < 0:
                            continue
                        refs = proof | {reference(rel,b,r,c,r==0) for r in (0,ri) for c in (0,col)}
                        flows=[]
                        for j, measure in enumerate(labels):
                            figure = amount(row[j])
                            if measure in MOVEMENTS and figure is not None and figure != 0:
                                flows.append((measure, figure*scale))
                                refs.update((reference(rel,b,header_rows[j],j,True),reference(rel,b,ri,j)))
                        store.setdefault(name, []).append((value * scale,tuple(flows),refs))
            except AmbiguousNote:
                continue
        if family:
            finish()
    return {name: values[0]._replace(refs=set.union(*(v.refs for v in values)))
            for name, values in output.items() if len({v[:-1] for v in values}) == 1 and values[0].closing > 0}


def related_bill_rows(sources, notes, day, members):
    for rel, blocks, cover in notes:
        entries = aging.qualified_entries(sources, [(rel,blocks,cover)], day, members, account='应付账款')
        for name, items in entries.items():
            for (title, value, age, reason, stamped), refs in items:
                tables = {int(r.split('#docx/t/', 1)[1].split('/')[0]) for r in refs if '#docx/t/' in r}
                if all(active_schedule(blocks, i) for i in tables):
                    yield name, (title, value, age, reason, stamped), refs


def payable_disclosures(sources, notes, day, members):
    rows = defaultdict(list)
    for name, record, refs in related_bill_rows(sources, notes, day, members):
        rows[name].append((record,refs))
    for name, values in sorted(rows.items()):
        if len({record for record, _ in values}) != 1:
            continue
        (title, value, age, reason, stamped), _ = values[0]
        member=members[name]
        period = f'截至{day}的表列余额为' if stamped else '表列“期末余额”为'
        text = (f'合并附注将{name}列入{member.family}企业投资明细，《{title}》列示对该单位的应付账款，'
                f'{period}{value:,.2f}元，账龄为“{age}”，未偿还或结转原因为“{reason}”。')
        missing = '' if stamped else '该表余额时点、'
        text += f'{missing}截至{day}对该单位的应付账款全户余额及账龄分项待核实，需核对往来明细账。'
        yield name, text, member.refs | set.union(*(refs for _, refs in values))


def roster_rows(sources, blocks, site, day, builder):
    prefix = compact(site['text']).replace(sources.issuer,'发行人')
    match = ROSTER.fullmatch(prefix)
    if not match:
        return
    previous = periods(match[1])
    if len(previous) != 1 or builder.pairs.get(('consolidated',previous[0][0])) != day:
        return
    after = (b for b in blocks if b['index']>site['index'])
    caption = unit = None
    for block in after:
        rows = block.get('rows')
        if rows:
            break
        line = compact(block.get('text')).replace(sources.issuer,'发行人')
        if not line:
            continue
        if re.fullmatch(r'表\d+(?:[-.－]\d+)*截至[^。]+发行人(?:主要|重要)?参股(?:公司|企业)(?:基本)?情况(?:表)?',line):
            caption = block
        elif line.startswith('单位:'):
            unit = block
        elif not line.startswith('原稿参股名录列示'):
            return
    else:
        return
    if caption is None or unit is None:
        return
    head = list(map(compact, rows[0]))
    if head.count('企业名称')!=1 or head.count('主要经营地')!=1 or '持股比例' not in head:
        return
    nc, pc = head.index('企业名称'), head.index('主要经营地')
    for i, row in enumerate(rows[1:], 1):
        if len(row)!=len(head) or not compact(row[nc]) or not compact(row[pc]):
            continue
        name, place = compact(row[nc]), compact(row[pc])
        proof = {sources.para(site['index']),sources.para(caption['index']),sources.para(unit['index'])}
        try:
            proof.update(reference(sources.base,block,r,c,r==0) for r in (0,i) for c in (nc,pc))
        except AmbiguousNote:
            continue
        yield name, place, proof


def identity_disclosures(sources, blocks, titles, members, day, builder):
    statements = [b for b in blocks if titles[b['index']] in ('发行人主要财务情况','财务会计信息','发行人财务会计信息')
                  and '长期股权投资' in b.get('text','') and not SCENARIO.search(b.get('text',''))]
    for site in blocks:
        if titles[site['index']] != '发行人基本情况' or site.get('toc_entry') or not site.get('text'):
            continue
        roster = list(roster_rows(sources, blocks, site, day, builder))
        if not roster:
            continue
        names = {name for name, _, _ in roster}
        for name, member in members.items():
            if name in names or member.opening is None or member.opening == member.closing:
                continue
            # A common geographical prefix alone cannot suggest an identity discrepancy.
            # Both sources remain attributed, even where one distinct corporate stem matches.
            candidates = [(old, refs) for old, place, refs in roster if old not in members and
                          old.startswith(place) and name.startswith(place) and
                          len(commonprefix([old[len(place):], name[len(place):]]))>=2]
            with_name = [b for b in statements if re.search(r'(?:对|投资于)'+re.escape(name)+r'(?:的|、|投资|[。;,])', compact(b['text']))]
            if len(candidates) != 1 or not with_name:
                continue
            old, old_proof = candidates[0]
            text = (f'原稿参股名录列示“{old}”，原稿长期股权投资分析及合并附注{member.family}企业明细列示“{name}”。'
                    f'附注该名称的年初余额为{member.opening:,.2f}元，表列期末余额为{member.closing:,.2f}元。')
            if member.movements:
                text += '表列变动包括'+'、'.join(f'{k}{v:,.2f}元' for k,v in member.movements)+'。'
            text += '两名称对应主体、列报时点及本期持股关系待核实，需核对工商登记、股权名册及投资台账。'
            yield site, name, text, member.refs | old_proof | {sources.para(b['index']) for b in with_name}
