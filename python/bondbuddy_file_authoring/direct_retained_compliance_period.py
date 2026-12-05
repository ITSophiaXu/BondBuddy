"""Qualify actual issuer compliance statements when the prospectus advances its reporting window."""
import calendar
import re
from collections import defaultdict
from datetime import date, timedelta
from urllib.parse import quote

from .direct_component_note import SUBJECT, cover_refs
from .direct_narrative_subjects import enclosing_entity
from .direct_obligations_narrative import dated
from .direct_relationship_disclosures import attached_disclosure
from .direct_retained_reporting_series import original_windows
from .direct_source_facts import checked_path, compact, label_key, word_content


KIND = 'retained_compliance_period'
REPORT = r'(?:本?报告期(?:间)?内|(?:最近|近)[一二两三四五六七八九十\d]+年及一期(?:内)?)'
LEGAL = r'重大违法(?:违规)?行为'
PENALTY = r'(?:行政|刑事)处罚'
CONNECT = r'(?:或(?:者)?|及|、|和)'
CAUSE = r'因' + LEGAL
RECEIVE = r'(?:受到(?:过)?|受(?:到|过)?)'
ABSENCE = r'(?:不存在|没有|未发生(?:过)?|未曾|未有|未|无)'
EVENT = re.compile(r'(?P<state>'+ABSENCE+r'|存在|发生(?:了)?|有)(?P<event>'+LEGAL+r')')
SANCTION = re.compile(r'(?P<pre>'+ABSENCE+r')?(?P<cause>'+CAUSE+r')?'
                      r'(?P<post>'+ABSENCE+r'|曾|已)?(?:'+RECEIVE+r')?(?P<first>'+PENALTY+r')'
                      r'(?:'+CONNECT+r'(?:'+RECEIVE+r')?(?P<second>'+PENALTY+r'))?(?:等情况|的情况|情况)?')
MONTHS = re.compile(r'(\d{4})年(\d{1,2})月?[-至—–~～](\d{1,2})月')
DAYS = re.compile(r'(\d{4})年(\d{1,2})月(\d{1,2})日至(?:(\d{4})年)?(\d{1,2})月(\d{1,2})日')
SINGLE = re.compile(r'(\d{4})年(\d{1,2})月(?:(\d{1,2})日)?')
WINDOW = '(?:'+'|'.join(p.pattern for p in (MONTHS,DAYS,SINGLE))+')'
# Only an issuer compliance chapter can supply the base statement. An enumerated signing-date
# check, an event-of-default clause or evidence from a guarantor has its own date and subject.
HEADING = re.compile(r'(?:发行人|本公司)(?:的)?(?:合法合规经营|合规经营|重大违法违规)(?:情况|事项)')
SECTION = re.compile(r'^(?:第[一二三四五六七八九十\d]+[章节]|[一二三四五六七八九十\d]+[、.]|\([一二三四五六七八九十\d]+\))')
EXTERNAL = re.compile(r'模板|范本|示例|样本|摘录|引述|假设|模拟|历史材料|前次核查')
LOCAL_WINDOW = re.compile(r'(?:本(?:节|段|报告|文件)(?:所称)?|以下所称)?[“"]?(?:报告期|核查期间)[”"]?(?:指|是指|为)')
MANDATE = re.compile(r'(?:不把|不得(?:将|把)|不能(?:将|把))历史[“"]?无重大事项[”"]?(?:当作|作为)当期证据')
SPECIALIST = re.compile(r'(?:法律意见书|(?:发行人)?(?:合法合规经营|合规|信用)(?:情况)?(?:核查报告|专项说明|自查报告))')
OTHER_SECTION = re.compile(r'(?:担保人|担保方|子公司|关联方|其他企业)(?:的)?(?:基本|财务|合规|核查|经营)(?:情况|资料|事项)')
OWNER = re.compile(r'(?:核查对象|核查主体|被核查单位)[:：为是]([^，,。；;]+)')


def reporting_window(builder, blocks):
    """A plain 报告期内 uses the unique verified flow calendar, subject to any explicit glossary definition."""
    verified = original_windows(builder.obligations)
    flows = {key:refs for term,(key,refs) in verified.items() if key[-1]=='flow'
             and re.fullmatch(r'报告期(?:间)?|(?:最近|近)[一二两三四五六七八九十\d]+年及一期',term)}
    if len(flows)!=1:
        return None
    key,refs=next(iter(flows.items()))
    tables={i['location'].split('/')[2] for i in builder.obligations if i.get('verified_definition') in verified}
    for block in blocks:
        if str(block['index']) not in tables:
            continue
        for row in block.get('rows',()):
            if len(row)==3 and compact(row[0]) in ('报告期','报告期间') and compact(row[0]) not in verified:
                return None
    return key,refs


def assertions(predicate):
    """Return only whole declarative predicates. A missing causal qualifier cannot establish a causal positive."""
    result=[]
    for clause in predicate.split(','):
        if match:=EVENT.fullmatch(clause):
            result.append((match['event'],not re.fullmatch(ABSENCE,match['state'])))
        elif match:=SANCTION.fullmatch(clause):
            if (match['pre'] and match['post']) or not (match['pre'] or match['post'] or re.search(RECEIVE,clause)):
                return []
            negative=bool(match['pre'] or match['post'] and re.fullmatch(ABSENCE,match['post']))
            for name in (match['first'],match['second']):
                if name:
                    result.append(((match['cause'] or '')+'受到'+name,not negative))
        else:
            return []
    return result


def historical_sites(sources,blocks,terms):
    heading=None
    for block in blocks:
        if block.get('toc_entry'):
            continue
        line=compact(block.get('text')).replace(sources.issuer,'发行人')
        if HEADING.fullmatch(label_key(line)):
            heading=block['index']
            continue
        if block.get('heading_level') is not None or SECTION.match(line) or LOCAL_WINDOW.search(line) or EXTERNAL.search(line):
            heading=None
        if (heading is None or 'rows' in block or (block.get('entity_section') or {}).get('name',sources.issuer)!=sources.issuer
                or any(c in line for c in '“”「」『』"')):
            continue
        found=[]
        for sentence in re.split(r'[。；;！？!?]',line):
            m=re.fullmatch(r'('+REPORT+r'),?(?:发行人|本公司)(.+)',sentence)
            if not m or not m[1].startswith(('报告期','本报告期')) and m[1].removesuffix('内') not in terms:
                continue
            facts=assertions(m[2])
            if facts and not any(present for _,present in facts):
                found.extend(field for field,_ in facts)
        if found:
            yield block,heading,tuple(dict.fromkeys(found))


def dates(token):
    try:
        if m:=MONTHS.fullmatch(token):
            y,a,b=map(int,m.groups())
            if 1<=a<=b<=12:
                return date(y,a,1),date(y,b,calendar.monthrange(y,b)[1])
        elif m:=DAYS.fullmatch(token):
            y,month,day,y2,m2,d2=m.groups()
            return date(int(y),int(month),int(day)),date(int(y2 or y),int(m2),int(d2))
        elif m:=SINGLE.fullmatch(token):
            y,month,day=m.groups()
            y,month=int(y),int(month)
            return date(y,month,int(day or 1)),date(y,month,int(day) if day else calendar.monthrange(y,month)[1])
    except ValueError:
        pass
    return None


def period_label(start,end):
    if start.year==end.year and start.day==1 and end.day==calendar.monthrange(end.year,end.month)[1]:
        return f'{end.year}年{start.month}-{end.month}月'
    return f'{dated(start.isoformat(),"point")}至{dated(end.isoformat(),"point")}'


def observe(text,issuer,owner,cover_period,ref,found):
    if not any(w in text for w in ('处罚','违法')) or EXTERNAL.search(text):
        return
    actor=re.escape(issuer)+(r'|本公司|发行人' if owner else '')
    for sentence in re.split(r'[。；;！？!?]',compact(text)):
        statement=re.sub(r'^(?:经(?:本所)?核查|经查),','',sentence)
        # A relative period is available only from a named issuer's dated document.
        period=WINDOW+r'|(?:本报告期内|报告期内|本期)'
        for first in (True,False):
            subject=r'(?P<who>'+actor+r')'
            when=r'(?P<period>'+period+r')(?:期间|内)?'
            match=re.fullmatch((when+',?'+subject if first else subject+when+',?')+r'(?P<body>.+)',statement)
            if match:
                break
        if not match:
            continue
        span=dates(match['period']) or (cover_period if match['period'] in ('本报告期内','报告期内','本期') else None)
        if not span or span[0]>span[1]:
            continue
        for name,state in assertions(match['body']):
            found[(name,state,*span)].update(ref)


def material_facts(sources,end):
    found=defaultdict(set)
    refs=set()
    notes=dict(sources.notes)
    for material in sources.data['materials']:
        rel=material['path']
        if rel==sources.base or material.get('editing_baseline') or material.get('role') in ('reference','historical','industry','guarantorMaterials'):
            continue
        if rel.lower().endswith('.xlsx'):
            from openpyxl import load_workbook
            book=load_workbook(checked_path(sources.root,rel,material['sha256']),read_only=True,data_only=True)
            try:
                for sheet in book:
                    if EXTERNAL.search(sheet.title):
                        continue
                    disabled=False
                    owner=False
                    owner_refs=set()
                    for row in sheet:
                        for cell in row:
                            if not isinstance(cell.value,str):
                                continue
                            line=compact(cell.value)
                            ref=f'{rel}#xlsx/{quote(sheet.title,safe="")}/{cell.coordinate}'
                            if EXTERNAL.search(line) and len(line)<55 and '。' not in line:
                                disabled=True
                            if m:=SUBJECT.search(line) or OWNER.search(line):
                                owner=m[1]==sources.issuer
                                owner_refs={ref}
                            if OTHER_SECTION.fullmatch(label_key(line)):
                                owner=False
                            if not disabled:
                                observe(line,sources.issuer,owner,None,[ref,*owner_refs],found)
            finally:
                book.close()
        elif rel.lower().endswith('.docx'):
            blocks=notes[rel] if rel in notes else word_content(checked_path(sources.root,rel,material['sha256']))
            cover=cover_refs(blocks,sources.issuer,end.isoformat())
            proof={f'{rel}#docx/p/{i}' for i in cover}
            refs.update(proof)
            titles=[compact(b.get('text')) for b in blocks if b['index'] in cover]
            cover_periods={span for t in titles for m in MONTHS.finditer(t) if (span:=dates(m[0]))}
            cover_period=next(iter(cover_periods)) if len(cover_periods)==1 else None
            owner=bool(cover)
            sections=[]
            disabled=False
            for b in blocks:
                if b.get('toc_entry'):
                    continue
                texts=[(b['text'],f'{rel}#docx/p/{b["index"]}')] if 'rows' not in b else [
                    (value,f'{rel}#docx/t/{b["index"]}/{r}/{physical}') for r,row in enumerate(b['rows'])
                    for c,value in enumerate(row) if (physical:=b['source_coords'][r][c]) is not None]
                section=enclosing_entity(b,sections) if 'rows' not in b else (sections[-1] if sections else None)
                for raw,ref in texts:
                    line=compact(raw)
                    if EXTERNAL.search(line) and (b.get('heading_level') is not None or len(line)<55 and '。' not in line):
                        disabled=True
                    if b['index']<6 and sources.issuer in line:
                        title=line.replace(sources.issuer,'',1)
                        matches=list(MONTHS.finditer(title))
                        if SPECIALIST.fullmatch(MONTHS.sub('',title)):
                            owner=True
                            cover_period=dates(matches[0][0]) if len(matches)==1 else None
                            proof.add(ref)
                    if m:=SUBJECT.search(line) or OWNER.search(line):
                        owner=m[1]==sources.issuer
                        proof.add(ref)
                    if OTHER_SECTION.fullmatch(label_key(line)):
                        owner=False
                    if LOCAL_WINDOW.search(line):
                        matches=list(MONTHS.finditer(line))
                        cover_period=dates(matches[0][0]) if len(matches)==1 else None
                        proof.add(ref)
                    if not disabled and (not section or section['name']==sources.issuer):
                        observe(line,sources.issuer,owner,cover_period,[ref,*proof],found)
    return found,refs


def evidence_for(observations,field,start,end):
    """Absence must cover every added day. An occurrence must fall within the added interval."""
    values={}
    absent=[]
    for (name,present,first,last),refs in observations.items():
        if name!=field and not (name.endswith(field) if present else field.endswith(name)):
            continue
        if present and start<=first<=last<=end:
            values.setdefault(True,set()).update(refs)
        if not present and first<=end and start<=last:
            absent.append((first,last,refs))
    next_day=start
    witnesses=set()
    for first,last,refs in sorted(absent,key=lambda entry:entry[:2]):
        if first>next_day:
            break
        witnesses.update(refs)
        next_day=max(next_day,last+timedelta(days=1))
    if next_day>end:
        values[False]=witnesses
    return values


def bind(builder,blocks):
    rules=[r for r in builder.knowledge if MANDATE.search(compact(r['text']))]
    if not rules:
        return
    window=reporting_window(builder,blocks)
    if not window:
        return
    (_,old,new,_),definition_refs=window
    sources=builder.facts.component_shares
    terms={item['verified_definition'] for item in builder.obligations if item.get('verified_definition')}
    sites=list(historical_sites(sources,blocks,terms))
    if not sites:
        return
    start,end=date.fromisoformat(old)+timedelta(days=1),date.fromisoformat(new)
    observed,materials=material_facts(sources,end)
    for block,heading,fields in sites:
        basis=f'原段按报告期披露的发行人合规经营结论，仅涵盖截至{dated(old,"point")}的原报告期。'
        known,gaps=[],[]
        refs={*definition_refs,*materials,sources.para(block['index']),sources.para(heading)}
        for field in fields:
            values=evidence_for(observed,field,start,end)
            refs.update(ref for witnesses in values.values() for ref in witnesses)
            action=field if '处罚' in field else '存在'+field
            if len(values)==1:
                if True in values:
                    known.append(action)
                else:
                    if field.startswith('因'):
                        general=field[field.index('受到'):]
                        if set(evidence_for(observed,general,start,end))=={False}:
                            action=general
                    known.append(('未'+action) if '处罚' in field else '不存在'+field)
            else:
                gaps.append('是否'+action+('（材料表述不一致）' if values else ''))
        current=f'{period_label(start,end)}，'
        if known:
            current+='本次材料载明发行人'+'、'.join(known)+'。'
        if gaps:
            current+='发行人'+'、'.join(gaps)+'待核实。'
        text=basis+current
        location=f'docx/p/{block["index"]}'
        siblings=[op['new'] for op in builder.operations if op['location']==location and op['kind']=='insert_after']
        existing=attached_disclosure(sources,siblings,block,text)
        anchor=existing or block
        refs.add(sources.para(anchor['index']))
        extra=dict(row_label='issuer_compliance',period=new,disclosed_gap=bool(gaps))
        if gaps:
            extra['gap_summary']=text
        builder.add('unchanged' if existing else 'ready',KIND,f'docx/p/{anchor["index"]}',anchor['text'],
                    'original_period_of_issuer_compliance',refs=sorted(refs),rules=rules,new=text,
                    op='insert_after',extra=extra)
