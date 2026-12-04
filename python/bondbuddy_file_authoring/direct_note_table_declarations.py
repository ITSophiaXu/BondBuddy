"""Resolve the basis and the printed marker legend attached to a physical note table."""
import re
from datetime import date

from .direct_component_note import NUMBERED, other_subject, require
from .direct_debt_perimeter import LIMITED, POLICY
from .direct_note_schedule_rollforward import header_basis_safe
from .direct_source_facts import DATE, NOTE_CHAPTER, NOTE_ITEM, UNIT, UNIT_SCALE, compact, periods


LIMITED_SCOPE = re.compile(r'主要(?:项目|构成|类别|明细|部分)|部分(?:项目|构成|类别|明细)|'
                           r'其他(?:项|费用)?(?:是指|系指|专指|指的是)|不完全')
TABLE = r'(?:本表|上表|下表|该表|此表|上述表格|下列表格|表内|表中)'
NOTE = r'(?:注(?:\d+)?|说明|口径说明)[:.]?'
BLANK = r'(?:空白(?:单元格|项|栏|格|处)?|空格|空栏|留白|留空|未填列(?:金额)?|未填金额)'
DASH = r'(?:横杠|横线|短横线|短划线|破折号|[“"‘\'][-—–－][”"’\'])'
MARKER = re.compile(BLANK + '|' + DASH)
LEGEND = re.compile(rf'(?:{NOTE})?(?:{TABLE}(?:中|内|的)?)?(?:金额栏|金额列)?'
                    rf'(?P<markers>{MARKER.pattern})(?:(?:或|和|及|、)(?P<second>{MARKER.pattern}))?'
                    r'(?:均|均应)?(?:表示|代表|意为|指|视为|意味着|为)(?P<meaning>.+)')
CURRENT = re.compile(r'(?:本期|当期|报告期|期末)(?:余额|金额|发生额|数据|数)?'
                     r'(?:所指|是指|指|为|是|按|对应)|截至|截止|报告期间|报表期间|数据期间')
PRINTED_UNIT = re.compile(r'(?:以|采用|按)\s*(?:人民币)?(亿元|万元|千元|元)(?:为单位|列示|填列|计量|列报|披露|表示)')
ABOVE = re.compile(rf'^(?:{NOTE})?(?:上表|上述表格)')
BELOW = re.compile(rf'^(?:{NOTE})?(?:下表|下列表格)')


def qualified(line):
    return bool(LIMITED.search(line) or LIMITED_SCOPE.search(line))


def legend_meaning(raw, kind):
    if kind=='point' and '发生额' in raw or kind=='flow' and '余额' in raw:
        return
    if re.fullmatch(r'(?:(?:本期|当期|期末)?(?:金额|余额|数值|发生额)?(?:为|是)?)?(?:零|0(?:\.0+)?)',raw):
        return 'zero'
    if (kind=='point' and raw in ('无余额','无期末余额') or
            kind=='flow' and raw in ('未发生','本期未发生','无发生额','本期无发生额')):
        return 'zero'
    if raw in ('不适用','本期不适用'):
        return 'not_applicable'
    if raw in ('未披露','未单列','未单列金额','未单独列示','未单独披露','未披露金额'):
        return 'not_disclosed'


def dated_basis(line, day, kind):
    found = periods(line)
    if not found:
        return not (CURRENT.search(line) or re.search(r'(?:19|20)\d{2}年',line))
    if len(found)!=len(DATE.findall(line)):
        return False
    if len(found)==1:
        end,printed,_ = found[0]
        # A dated "截至" can qualify either a balance or a year-to-date table.
        return end==day and (printed==kind or kind=='flow' and re.search(r'截至|截止',line))
    year = date.fromisoformat(day).year
    return (kind=='flow' and [(d,k) for d,k,_ in found]==[(f'{year}-01-01','point'),(day,'point')]
            and bool(re.search(r'日(?:起)?(?:至|到|[-—~～])',line)))


def attached_note_declarations(blocks, tables, issuer, day, period_kind, scale):
    """Return backing paragraph indices and verified blank/dash meanings for these physical tables."""
    wanted = {t['index'] for t in tables}
    declarations = {}
    for pos,block in enumerate(blocks):
        if block['index'] not in wanted:
            continue
        for step in (-1,1):
            i = pos+step
            while 0<=i<len(blocks):
                entry = blocks[i]
                line = compact(entry.get('text')).strip('。;； ')
                number = NUMBERED.match(line)
                if number and re.match(rf'(?:{TABLE}|{NOTE})',line[number.end():]):
                    line = line[number.end():]
                if ('rows' in entry or entry.get('heading_level') is not None or NOTE_CHAPTER.match(line)
                        or NOTE_ITEM.match(line) or NUMBERED.match(line) or re.match(r'^表\d+',line)):
                    break
                if step<0 and ABOVE.match(line) or step>0 and BELOW.match(line):
                    break
                if line and (POLICY.match(line) or re.search(TABLE,line) or MARKER.search(line)
                             or CURRENT.search(line) or other_subject(line,issuer)):
                    declarations[entry['index']] = line
                elif line:
                    # A caption with its own table starts another physical schedule.
                    adjacent=i+step
                    if 0<=adjacent<len(blocks) and 'rows' in blocks[adjacent]:
                        break
                i+=step
    markers = {}
    for line in declarations.values():
        require(not qualified(line) and not other_subject(line,issuer)
                and header_basis_safe([[line]],issuer,'consolidated'))
        require(all(UNIT_SCALE[unit]==scale for unit in [*UNIT.findall(line),*PRINTED_UNIT.findall(line)]))
        for clause in re.split(r'[。,;]',line):
            if not clause:
                continue
            if MARKER.search(clause):
                match = LEGEND.fullmatch(clause)
                require(match)
                meaning = legend_meaning(match['meaning'],period_kind)
                require(meaning)
                for token in (match['markers'],match['second']):
                    if token:
                        key = 'blank' if re.fullmatch(BLANK,token) else 'dash'
                        require(markers.get(key,meaning)==meaning)
                        markers[key] = meaning
            else:
                require(dated_basis(clause,day,period_kind))
    return set(declarations), markers
