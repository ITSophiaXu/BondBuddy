"""Reconcile the issuer's historical related-party guarantees separately from its aggregate guarantees."""
import re
from collections import Counter, defaultdict
from dataclasses import dataclass

from .direct_component_note import AmbiguousNote, SUBJECT, cover_refs, reference
from .direct_guarantee_disclosures import UNSAFE
from .direct_narrative_subjects import enclosing_entity
from .direct_obligations_narrative import TARGET, dated
from .direct_source_facts import DATE, UNIT, amount, compact, periods


ANCHOR = re.compile(r'^(?:截至|截止至?)('+DATE.pattern+r'),?(?:本公司|发行人)(?:为|对)关联方(?:提供)?的?担保(?:情况)?'
                    r'(?:明细|清单)?(?:情况)?(?:如下(?:表)?|列示如下)[:。]?$')
TITLE = re.compile(r'^表\d+(?:[-.]\d+)*[^。;]{0,80}关联方[^。;]{0,25}担保(?:情况)?(?:明细|清单)?(?:情况)?表?$')
PARTY = re.compile(r'.{2,75}(?:有限公司|有限责任公司|股份公司|集团公司|合伙企业)$')


def contract_date(value):
    match = DATE.fullmatch(compact(value))
    parsed = periods(value) if match and (match['d'] or match['iso_d']) else []
    return parsed[0][0] if len(parsed)==1 else None


@dataclass(frozen=True)
class Contract:
    party: str
    start: str
    end: str
    completed: str
    field: str
    value: str
    unit: str
    refs: frozenset

    @property
    def key(self):
        return self.party, self.start


def rows_at(rel, block, unit):
    rows = block['rows']
    if not rows:
        return []
    head = list(map(compact,rows[0]))
    aliases = [('被担保方','被担保人'),('担保起始日','担保起始日期'),('担保到期日','担保到期日期'),
               ('担保是否已经履行完毕','是否履行完毕'),('担保余额','担保金额')]
    choices = [[c for c,v in enumerate(head) if v in options] for options in aliases]
    if any(len(cols)!=1 for cols in choices):
        return []
    cols = [c[0] for c in choices]
    found = []
    for r,row in enumerate(rows[1:],1):
        if len(row)<=max(cols):
            continue
        party, start, end, status, value = [compact(row[c]) for c in cols]
        start, end = contract_date(start), contract_date(end)
        if not PARTY.fullmatch(party) or not start or not end or status not in ('是','否') or amount(value) is None:
            continue
        try:
            refs = frozenset(reference(rel,block,i,c,i==0) for i in (0,r) for c in cols)
        except AmbiguousNote:
            continue
        found.append(Contract(party,start,end,status,head[cols[-1]],value,unit,refs))
    return found


def schedules(blocks, rel, issuer, *, historical=False):
    anchor = None
    owners = []
    declared = issuer
    for b in blocks:
        if b.get('toc_entry'):
            continue
        if 'rows' in b:
            if anchor and unit:
                entries=rows_at(rel,b,unit)
                if entries:
                    yield anchor,cutoff,entries,refs
            anchor=None
            continue
        text=compact(b['text'])
        local=enclosing_entity(b,owners)
        named=SUBJECT.search(text)
        if named:
            declared=named[1].rstrip('。')
        if declared!=issuer or local and local['name']!=issuer or UNSAFE.search(text):
            anchor=None
            continue
        line=ANCHOR.fullmatch(text.replace(issuer,'发行人'))
        if line:
            dates=periods(line[1])
            if len(dates)==1 and dates[0][1]=='point':
                anchor,cutoff,unit=b,dates[0][0],None
                refs={f'{rel}#docx/p/{b["index"]}'}
                continue
        if anchor and text:
            if (historical and anchor['index']+1==b['index']
                    and text.startswith('本表所列发行人关联方担保的历史时点为')):
                continue
            if m:=UNIT.fullmatch(text):
                unit=m[1]
                refs.add(f'{rel}#docx/p/{b["index"]}')
            elif TITLE.fullmatch(text) and {d for d,_,_ in periods(text)} <= {cutoff}:
                refs.add(f'{rel}#docx/p/{b["index"]}')
            else:
                anchor=None


def bind(builder, blocks):
    rules=[r for r in builder.knowledge if '按附注和专项台账核对关系、金额、期限及口径' in compact(r['text'])]
    exceptions=[r for r in builder.knowledge if '关联方、或有事项和受限资产需材料' in compact(r['text'])]
    if not rules or not exceptions:
        return
    sources=builder.facts.component_shares
    for anchor,before,old,refs in schedules(blocks,sources.base,sources.issuer,historical=True):
        day=builder.pairs.get(('consolidated',before))
        if not day or day<=before:
            continue
        evidence={TARGET,*refs,*(ref for row in old for ref in row.refs)}
        current=defaultdict(list)
        for rel,notes in sources.notes:
            cover=cover_refs(notes,sources.issuer,day)
            if not cover:
                continue
            evidence.update(f'{rel}#docx/p/{i}' for i in cover)
            for _,end,entries,witness in schedules(notes,rel,sources.issuer):
                if end!=day:
                    continue
                for row in entries:
                    evidence.update(row.refs|witness)
                    current[row.key].append(row)
        confirmed=[]
        missing=[]
        multiplicity=Counter(row.key for row in old)
        for row in old:
            versions={(c.end,c.completed,c.field,c.value,c.unit) for c in current[row.key]}
            if multiplicity[row.key]!=1 or len(versions)!=1:
                missing.append(row.party)
                continue
            end,status,field,value,unit=versions.pop()
            confirmed.append(f'{row.party}（起始日{row.start}）{field}{value}{unit}，到期日{end}，是否履行完毕为“{status}”')
            if field!='担保余额':
                missing.append(row.party)
        prefix=f'截至{dated(day,"point")}，'
        summary=(prefix+'发行人对关联方'+'、'.join(dict.fromkeys(missing))
                 +'的逐笔担保余额及履行状态尚待核实，请核对当期台账和担保文件。') if missing else ''
        disclosure=f'本表所列发行人关联方担保的历史时点为{dated(before,"point")}。'
        if confirmed:
            disclosure+=prefix+'本期关联担保明细列示：'+'；'.join(confirmed)+'。'
        disclosure+=summary
        following=sources.blocks.get(anchor['index']+1,{})
        existing=following.get('text')==disclosure
        at=following if existing else anchor
        evidence.add(sources.para(at['index']))
        builder.add('unchanged' if existing else 'ready','issuer_related_guarantee',f'docx/p/{at["index"]}',at['text'],
                    'related_party_guarantee_reporting_cutoff',refs=sorted(evidence),rules=[*rules,*exceptions],
                    new=disclosure,op='insert_after',extra=dict(row_label='发行人对关联方担保',period=day,
                                                              disclosed_gap=bool(missing),gap_summary=summary))
