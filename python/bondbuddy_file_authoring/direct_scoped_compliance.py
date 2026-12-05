"""Reconcile rolling related-party and error-correction assertions with the evidence for that exact claim."""
from collections import defaultdict
from datetime import date, timedelta
import re
from typing import NamedTuple

from .direct_credit_disclosure_period import POINT, SPAN, RETRACTED, UNRELIABLE, material_lines, section_key
from .direct_component_note import cover_refs
from .direct_obligations_narrative import dated
from .direct_retained_compliance_period import dates, evidence_for, period_label
from .direct_source_facts import compact, periods


OWNER=r'(?:发行人|公司|本公司|本集团)'
PARTIES=r'(?:控股股东|实际控制人)(?:(?:、|和|及|以及)(?:其|该)?(?:控股股东|实际控制人|关联方))*'
REPORT=r'(?:本?报告期(?:间)?|(?:最近|近)[一二三四五六七八九十两\d]+年及一期)(?:各期末|期末|末|内)?'
ORDINAL=re.compile(r'^(?:\([一二三四五六七八九十\d]+\)|[一二三四五六七八九十\d]+[、.])')
DETAIL=r'(?:的)?(?:情况|情形|事项)?[。.]?'
ABSENCE=r'(?:无|不存在|没有|未(?:曾)?发生|未曾|未)'
PRESENT=r'(?:有|存在|发生(?:了)?|曾经|曾|已)'
TAKEN=re.compile(r'(?:资金被|被)(?P<parties>'+PARTIES+r')(?P<qual>违规)?占用(?:资金)?'+DETAIL)
SECURED=re.compile(r'(?:向|为)(?P<parties>'+PARTIES+r')(?P<qual>违规)?(?:提供|提供了)(?:违规)?担保'+DETAIL)
ERROR=re.compile(r'(?:重要|重大)前期(?:会计)?差错(?:的)?更正'+DETAIL)
SOURCE_DAY=rf'(?:截至|截止至?)?(?P<when>{SPAN}|{POINT})'
STATUS=re.compile(rf'(?P<no>{ABSENCE})|(?P<yes>{PRESENT})')
INVALID=re.compile(r'示例|备考|拟|预计|假设|未经核实|可能|如果|倘若|若发生|是否|待(?:核|确)')


class Predicate(NamedTuple):
    family: str
    phrase: str


def parse_predicates(text):
    """A shared negation may cover multiple predicates; qualifiers stay on their individual object."""
    status=None
    result=[]
    for token in re.split(r',?(?:或者|或(?:者)?为(?=控股股东)|且(?:也)?)(?=为|资金被|不存在|没有|未|有|存在|发生)',text):
        state=STATUS.match(token)
        if state:
            status=state['no'] is None
            token=token[state.end():]
        if status is None:
            return []
        if match:=TAKEN.fullmatch(token):
            field=Predicate('occupation','资金被'+match['parties']+(match['qual'] or '')+'占用')
        elif match:=SECURED.fullmatch(token):
            field=Predicate('guarantee','为'+match['parties']+('违规' if '违规' in token else '')+'提供担保')
        elif ERROR.fullmatch(token):
            field=Predicate('correction','重要前期差错更正')
        else:
            return []
        result.append((field,status))
    return result


def sites(blocks,issuer,windows):
    terms={k for k in windows if k.endswith('及一期')}
    for block in blocks:
        if block.get('toc_entry') or (block.get('entity_section') or {}).get('name',issuer)!=issuer:
            continue
        line=ORDINAL.sub('',compact(block.get('text'))).replace(issuer,'发行人')
        if not line or INVALID.search(line):
            continue
        m=re.fullmatch(rf'(?:{OWNER}(?P<before>{REPORT})|(?P<after>{REPORT}),?{OWNER}),?(?P<body>.+)',line)
        if not m:
            continue
        term=m['before'] or m['after']
        term_base=re.sub(r'(?:各期末|内|末)$','',term)
        if term_base not in terms and not re.fullmatch(r'本?报告期(?:间)?',term_base):
            continue
        atoms=parse_predicates(m['body'])
        if atoms:
            yield block,term.endswith('末'),[x for x,_ in atoms]


NOTICE=re.compile(r'(?:(?:更正说明|补充说明|更正公告|说明):)?(?P<target>.*?)'
                  r'(?:的)?(?:核查结论|说明|报告|确认|结论|记录|声明)(?:现)?(?:'+RETRACTED.pattern+
                  r')(?:[,;].*)?[。.]?')
RELATIVE=re.compile(r'(?:前述|上述|以上|该项|本项)(?P<field>.*)')


def dated_statement(issuer):
    actor=rf'(?:{re.escape(issuer)}|{OWNER})'
    return re.compile(rf'(?:{SOURCE_DAY},?(?P<issuer>{actor})|(?P<first>{actor})(?:截至|截止至?)?(?P<then>{SPAN}|{POINT})),?(?P<claim>.+)')


def current_notice(line):
    match=RETRACTED.search(line)
    if not match:
        return None
    before=line[:match.start()]
    if INVALID.search(before) or UNRELIABLE.search(before) or re.search(r'若|除非',before):
        return None
    return NOTICE.fullmatch(line)


def declaration_window(token):
    pair=dates(token.removesuffix('末'))
    if not pair:
        return None
    point=bool(re.fullmatch(POINT,token))
    return (point,pair[1] if point else pair[0],pair[1])


def implies(actual,expected,present):
    if actual==expected:
        return True
    if actual.family!=expected.family or actual.phrase.replace('违规','')!=expected.phrase.replace('违规',''):
        return False
    # A prohibited guarantee is a guarantee. A clean record of prohibited
    # guarantees alone does not establish an absence of lawful guarantees.
    return '违规' in (actual.phrase if present else expected.phrase)


def current_note_window(sources,ref,end):
    rel,_,coordinate=ref.partition('#docx/p/')
    if not coordinate.isdigit():
        return None
    for path,blocks in sources.notes:
        if path!=rel:
            continue
        cover=cover_refs(blocks,sources.issuer,end)
        if not cover:
            return None
        refs={f'{path}#docx/p/{i}' for i in cover}
        spans=set()
        for b in blocks:
            if b['index']>int(coordinate):
                break
            text=compact(b.get('text'))
            if b['index'] in cover:
                spans.update(day for day,kind,_ in periods(text) if kind=='flow')
            m=re.search(r'[“"]?(?:本期|本报告期)[”"]?(?:指|是指|为)(\d{4}年\d{1,2}月?[-至—–]\d{1,2}月)',text)
            if m:
                span=dates(m[1])
                spans.add(span[1].isoformat() if span and span[0]==date(span[0].year,1,1) else 'different')
                refs.add(f'{path}#docx/p/{b["index"]}')
        if spans=={end}:
            return (date(int(end[:4]),1,1),date.fromisoformat(end)),refs
    return None


def evidence(sources,end,fields):
    rows=[]
    last=defaultdict(list)
    last_topic=defaultdict(dict)
    withdrawn=defaultdict(set)
    named_notices=defaultdict(set)
    actor=rf'(?:{re.escape(sources.issuer)}|{OWNER})'
    prefix=dated_statement(sources.issuer)
    words=re.compile(r'担保|占用|差错|撤回|撤销|作废|不再有效')
    for line,refs,owner in material_lines(sources,end,words.search,bank_tables=False):
        doc=section_key(refs[0])
        if notice:=current_notice(line):
            target=notice['target'].removesuffix('的')
            local=RELATIVE.fullmatch(target)
            if local:
                # Bare 'above' addresses the last statement. A named 'above' refers to
                # the last matching declaration in this material and worksheet.
                name=local['field']
                if name in ('前期差错更正','重要前期差错更正','重大前期差错更正'):
                    name='重要前期差错更正'
                for index in (last_topic[doc].get(name,[]) if name else last[doc]):
                    withdrawn[index].update(refs)
            elif described:=prefix.fullmatch(target):
                implicit=(described['issuer'] or described['first'])!=sources.issuer
                key=declaration_window(described['when'] or described['then'])
                if key and (not implicit or owner):
                    atoms=parse_predicates('有'+described['claim'])
                    for actual,_ in atoms:
                        named_notices[actual,key].update([*refs,*(owner if implicit else [])])
            continue
        match=prefix.fullmatch(line)
        relative=re.fullmatch(rf'(?:{actor}(?:本期|本报告期)(?:内)?|(?:本期|报告期内),?{actor}),?(?P<claim>.+)',line)
        note=current_note_window(sources,refs[0],end) if owner and relative and '差错' in line else None
        if (not match and not note) or INVALID.search(line):
            if words.search(line) and re.search(r'担保人|其他公司|子公司|有限公司',line) and sources.issuer not in line:
                last[doc]=[]
                last_topic[doc].clear()
            continue
        token=(match['when'] or match['then']) if match else ''
        implicit=(match['issuer'] or match['first'])!=sources.issuer if match else True
        calendar=declaration_window(token) if match else (False,*note[0])
        if note:
            refs=[*refs,*note[1]]
        if not calendar or implicit and not owner or calendar[2]>date.fromisoformat(end):
            last[doc]=[]
            last_topic[doc].clear()
            continue
        fields_here=parse_predicates((match or relative)['claim'])
        if not fields_here:
            continue
        last[doc]=[]
        for actual,present in fields_here:
            last[doc].append(len(rows))
            last_topic[doc][actual.phrase]=[len(rows)]
            rows.append((calendar,actual,present,set(refs)|set(owner if implicit else [])))
    records=[]
    corrections=defaultdict(set)
    for index,(calendar,actual,present,proof) in enumerate(rows):
        notice=withdrawn[index]|named_notices[actual,calendar]
        for field in fields:
            if implies(actual,field,present):
                if notice:
                    corrections[field].update(proof|notice)
                else:
                    point,start,finish=calendar
                    records.append((point,field,present,start,finish,proof))
    return records,corrections


def disclosures(builder,blocks,window,scope_rules,error_rules):
    (_,previous,end,_),definition_refs=window
    source=builder.facts.component_shares
    windows=[o['verified_definition'] for o in builder.obligations if o.get('verified_definition')]
    original=list(sites(blocks,source.issuer,windows))
    requested={field for _,_,fields in original for field in fields if (error_rules if field.family=='correction' else scope_rules)}
    if not requested:
        return
    rows,withdrawn=evidence(source,end,requested)
    old=date.fromisoformat(previous)
    until=date.fromisoformat(end)
    for block,point,fields in original:
        fields=[f for f in fields if f in requested]
        if not fields:
            continue
        refs=set(definition_refs)
        parts=[]
        missing=False
        for field in fields:
            observations=defaultdict(set)
            for is_point,topic,present,a,b,proof in rows:
                if point==is_point and topic==field:
                    observations[(field.phrase,present,a,b)].update(proof)
            start=until if point else old+timedelta(days=1)
            known=evidence_for(observations,field.phrase,start,until)
            broad_event=False
            if not point:
                # An occurrence stated for the whole year to date proves a YTD
                # occurrence, without dating it inside the newly appended quarter.
                for (_,present,a,b),proof in observations.items():
                    if present and a==date(until.year,1,1) and b==until and a<start:
                        known.setdefault(True,set()).update(proof)
                        broad_event=True
            refs.update(withdrawn.get(field,()))
            for proof in known.values():
                refs.update(proof)
            if len(known)==1:
                affirmative=next(iter(known))
                lead=('本次材料按'+dated(end,'flow')+'全期载明发行人' if broad_event else '本次材料载明发行人')
                if field.family=='correction':
                    parts.append(lead+('发生' if affirmative else '未发生')+field.phrase)
                elif field.family=='guarantee':
                    parts.append(lead+('曾'+field.phrase if affirmative else '不存在'+field.phrase+'的情况'))
                else:
                    parts.append(lead+('存在' if affirmative else '不存在')+field.phrase+'的情况')
            else:
                missing=True
                archive='会计差错更正及重述说明' if field.family=='correction' else '关联方往来及担保专项台账'
                intro={'correction':'是否发生','guarantee':'是否','occupation':'是否存在'}[field.family]
                parts.append('发行人'+intro+field.phrase+
                             ('（本次材料结论不一致）' if len(known)>1 else '')+'待核，需核对'+archive)
        past='原报告期各期末' if point else '原报告期'
        boundary=f'本次报告期末（{dated(end,"point")}）' if point else period_label(old+timedelta(days=1),until)
        text=f'原段陈述适用于截至{dated(previous,"point")}的{past}。{boundary}，'+'；'.join(parts)+'。'
        rules=error_rules if all(f.family=='correction' for f in fields) else scope_rules
        yield block,'、'.join(f.phrase for f in fields),text,missing,refs,rules
