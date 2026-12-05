"""Distinguish a dated historical issuer rating from the rating for the proposed issue."""
from dataclasses import dataclass
import re

from .direct_component_note import reference
from .direct_credit_disclosure_period import RETRACTED, UNRELIABLE, material_lines
from .direct_source_facts import checked_path, compact, periods, word_content


DAY=r'\d{4}年\d{1,2}月\d{1,2}日'
GRADE=r'(?:AAA|AA|A|BBB|BB|B|CCC|CC|C|D)(?:[+−-])?'
OUTLOOK=r'稳定|正面|负面|发展中|正向|负向'
AGENCY=r'[\u3400-\u9fffA-Za-z()]{2,60}?(?:有限公司|有限责任公司|评级中心)'
OLD=re.compile(rf'(?:根据|依据)(?P<agency>{AGENCY})(?:于)?(?P<day>{DAY})(?:出具|发布)的《(?P<report>[^》]+(?:评级|跟踪)报告)》[,]?'
               rf'(?:发行人|本公司)(?:的)?主体(?:信用)?(?:评级|等级)(?:为|是|:)(?P<grade>{GRADE})[,;]评级展望(?:为|是|:)(?P<outlook>{OUTLOOK})[。.]?')
ISSUE_SUFFIX=re.compile(r'\d{4}年(?:面向(?:专业|合格|普通|机构)投资者)?(?:非公开|公开)?发行(?:公司)?债券'
                        r'\(第[一二三四五六七八九十\d]+期\)')
FULL_TITLE=re.compile(r'(?P<issuer>.+?)\d{4}年.{0,30}?发行(?:公司)?债券\(第[一二三四五六七八九十\d]+期\)')
GRADE_PAIR=re.compile(rf'(?:主体(?:信用)?(?:评级|等级)|发行人主体信用等级)[:为](?P<grade>{GRADE})[,;]评级展望[:为](?P<outlook>{OUTLOOK})[。.]?')
BOND_GRADE=re.compile(rf'(?:本期债券|债项|本期债券信用)(?:信用)?(?:等级|评级)?[:为]?(?P<grade>{GRADE}|无评级|未评级)[。.]?')
BAD=re.compile(r'担保人|示例|备考|拟评|预计|评级观察名单|暂定|尚未确认')


@dataclass(frozen=True)
class Report:
    agency: str
    day: str
    grade: str
    outlook: str
    security: str | None
    named_issue: bool
    valid: tuple | None
    refs: frozenset


def original_reports(sources,blocks):
    results=[]
    for block in blocks:
        if block.get('toc_entry') or (block.get('entity_section') or {}).get('name',sources.issuer)!=sources.issuer:
            continue
        line=compact(block.get('text')).replace(sources.issuer+'的主体','发行人的主体')
        m=OLD.fullmatch(line)
        if m and sources.issuer in m['report'] and len(periods(m['day']))==1:
            results.append((block,m))
    return results


def cover_and_issue(sources,blocks):
    standalone=set()
    for i,b in enumerate(blocks):
        if b.get('toc_entry') or i>=24:
            break
        line=compact(b.get('text')).removesuffix('募集说明书').strip('《》')
        if m:=FULL_TITLE.fullmatch(line):
            standalone.add(line if m['issuer']==sources.issuer else None)
        values={}
        for r,row in enumerate(b.get('rows',())):
            if len(row)==2 and compact(row[0]) in ('发行人','发行人主体信用等级','本期债券信用等级','主体评级机构'):
                values[compact(row[0])]=(r,compact(row[1]))
        if len(values)==4 and values['发行人'][1]==sources.issuer:
            anchor=next((x for x in reversed(blocks[:i]) if compact(x.get('text')).endswith('募集说明书')),None)
            if anchor:
                refs={reference(sources.base,b,r,c,True) for r,_ in values.values() for c in (0,1)}
                names=set()
                parties=set()
                for block in blocks[:i]:
                    if block['index']>anchor['index']:
                        break
                    line=compact(block.get('text')).removesuffix('募集说明书').strip('《》')
                    if not line:
                        continue
                    if line==sources.issuer or re.fullmatch(r'[^:()]{2,75}(?:公司|集团)',line):
                        parties.add(line)
                        refs.add(sources.para(block['index']))
                    elif ISSUE_SUFFIX.fullmatch(line):
                        # A bare issue title belongs to the standalone issuer specified on this cover.
                        names.add(sources.issuer+line if parties=={sources.issuer} else None)
                        refs.add(sources.para(block['index']))
                    elif item:=FULL_TITLE.fullmatch(line):
                        names.add(line if item['issuer']==sources.issuer else None)
                        refs.add(sources.para(block['index']))
                issuer_agrees=not parties or parties=={sources.issuer}
                issue=next(iter(names)) if len(names)==1 and issuer_agrees else None
                return (anchor,values,refs),issue
    return None,next(iter(standalone)) if len(standalone)==1 else None


def reports(sources,start,end,issue):
    results=[]
    for mat in sources.data['materials']:
        rel=mat['path']
        if rel==sources.base or not rel.lower().endswith('.docx') or mat.get('editing_baseline') or mat.get('role') in (
                'reference','historical','industry','guarantorMaterials'):
            continue
        blocks=word_content(checked_path(sources.root,rel,mat['sha256']))
        rows=[]
        for b in blocks:
            if b.get('toc_entry'):
                continue
            ref=f'{rel}#docx/p/{b["index"]}'
            if 'rows' in b:
                for r,row in enumerate(b['rows']):
                    if len(row)==2:
                        try:
                            refs={reference(rel,b,r,c,True) for c in (0,1)}
                        except ValueError:
                            continue
                        rows.append((compact(row[0])+':'+compact(row[1]),refs))
            else:
                rows.append((compact(b['text']),{ref}))
        header=next(((s,proof) for s,proof in rows[:12] if s.startswith(sources.issuer) and
                     re.search(r'(?:主体信用|主体|信用|跟踪)评级报告$',s)),None)
        if not header:
            continue
        _,refs=header
        if any(UNRELIABLE.search(s) or RETRACTED.search(s) or re.search(r'评级(?:已)?(?:失效|暂停|终止)|暂停(?:使用|采用)本报告',s) for s,_ in rows):
            continue
        agency=set()
        days=set()
        grades=set()
        instrument=set()
        security=set()
        validity=set()
        primary=True
        for s,proof in rows:
            if re.fullmatch(r'(?:附录|附件|担保人(?:资信|评级|信息)?|担保方评级|其他受评主体)(?:[:、.].*|情况)?',s):
                primary=False
            if m:=re.fullmatch(r'(?:评级主体|受评主体|评级对象)[:为](.+)',s):
                primary=m[1]==sources.issuer
                if primary:
                    refs=refs|proof
                continue
            if not primary:
                continue
            if m:=re.fullmatch(rf'(?:评级机构|出具机构)[:为]({AGENCY})',s):
                agency.add(m[1])
            elif m:=re.fullmatch(rf'(?:报告(?:出具|发布)?日期|出具日)[:为]({DAY})',s):
                days.add(m[1])
            elif m:=GRADE_PAIR.fullmatch(s):
                grades.add((m['grade'],m['outlook']))
            elif m:=re.fullmatch(r'(?:本报告适用(?:于|发行)|适用债券|受评债券)[:为]?《?([^》]+)》?[。.]?',s):
                instrument.add(m[1].rstrip('。'))
            elif m:=BOND_GRADE.fullmatch(s):
                security.add(m['grade'])
            elif m:=re.fullmatch(rf'(?:评级|本报告|报告)?有效(?:期|期间)[:为自](?:自)?({DAY})(?:至|到)({DAY})[。.]?',s):
                limits=[periods(x) for x in m.groups()]
                if all(len(x)==1 for x in limits) and limits[0][0][0]<=limits[1][0][0]:
                    validity.add((m[1],m[2]))
                else:
                    validity.add(None)
            else:
                continue
            refs=refs|proof
        if len(agency)!=1 or len(days)!=1 or len(grades)!=1 or len(security)>1 or len(validity)>1:
            continue
        day=days.pop()
        stamp=periods(day)
        if len(stamp)!=1 or not start<stamp[0][0]<=end or any(BAD.search(k) for k in instrument):
            continue
        grade,outlook=grades.pop()
        results.append(Report(agency.pop(),day,grade,outlook,next(iter(security),None),
                              bool(issue and instrument=={issue}),next(iter(validity),None),frozenset(refs)))
    return results


def disclosures(builder,blocks,window,rules):
    sources=builder.facts.component_shares
    (_,old,end,_),term_refs=window
    previous=original_reports(sources,blocks)
    if not previous or not rules:
        return
    cover,issue=cover_and_issue(sources,blocks)
    new=reports(sources,old,end,issue)
    revoked={}
    if new:
        for line,proof,_ in material_lines(sources,end,RETRACTED.search,bank_tables=False):
            if ('评级报告' not in line or sources.issuer not in line or
                    re.search(r'尚未|未被|没有|若|假设|例如|不撤',line)):
                continue
            for r in new:
                if r.agency in line and r.day in line:
                    revoked.setdefault(r,set()).update(proof)
    signatures={(r.agency,r.day,r.grade,r.outlook,r.security,r.named_issue,r.valid) for r in new}
    for block,m in previous:
        if periods(m['day'])[0][0]>end:
            continue
        old_text=(f'原稿所引{m["agency"]}{m["day"]}评级报告列示发行人主体评级{m["grade"]}、'
                  f'评级展望{m["outlook"]}。')
        refs={sources.para(block['index']),*term_refs}
        sites=[block]
        if cover and issue:
            refs.update(cover[2])
        if len(previous)==1:
            if cover:
                anchor,values,proof=cover
                pair=GRADE_PAIR.fullmatch(values['发行人主体信用等级'][1])
                if pair and (pair['grade'],pair['outlook'])==(m['grade'],m['outlook']) and values['主体评级机构'][1]==m['agency']:
                    sites.append(anchor)
                    refs.update(proof)
                    old_text+='原稿封面债项评级栏记为“'+values['本期债券信用等级'][1]+'”。'
            for other in blocks:
                line=compact(other.get('text'))
                if not other.get('toc_entry') and re.fullmatch(rf'(?:\d+[、.])?经{re.escape(m["agency"])}评定,'
                     rf'发行人的?主体信用等级为{re.escape(m["grade"])},本期债券(?:无评级|未评级)[。.]?',line):
                    sites.append(other)
        for r in new:
            refs.update(r.refs)
            refs.update(revoked.get(r,()))
        gap=True
        if len(signatures)==1:
            current=new[0]
            old_text+=f'{current.agency}{current.day}出具的评级报告列示主体评级{current.grade}、展望{current.outlook}。'
            if current in revoked:
                old_text+='其他已提供材料记载该份评级报告已撤回或失效。'
            active=False
            if current.valid:
                start,expiry=current.valid
                active=periods(start)[0][0]<=end<=periods(expiry)[0][0]
                old_text+=f'报告载明有效期为{start}至{expiry}。'
                if not active:
                    old_text+='该有效期未涵盖本次报告期末。'
            if current.named_issue and current.security and active and current not in revoked:
                old_text+='该报告明确适用于本期债券，债项评级为'+current.security+'。'
                gap=False
        elif len(signatures)>1:
            old_text+='本次材料所列评级结论、时点或债项适用范围有差异。'
        if gap:
            old_text+='本次发行应以本期有效评级报告核实主体评级、评级展望和债项评级，并核对适用的评级机构、跟踪安排及截至签署日的有效性，待核实。'
        for anchor in sites:
            yield anchor,'本次发行评级依据',old_text,gap,refs,rules
