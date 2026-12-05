"""Reconcile the issuer's own guarantees with the reporting cutoff and the supplied disclosure rules."""
import re
from collections import defaultdict
from decimal import Decimal
from urllib.parse import quote

from openpyxl import load_workbook

from .direct_component_note import SUBJECT, cover_refs
from .direct_narrative_subjects import enclosing_entity
from .direct_obligations_narrative import TARGET, dated
from .direct_source_facts import DATE, FINANCIAL_ROLES, UNIT_SCALE, checked_path, compact, periods


AMOUNT=r'(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?(?:亿元|万元|元)'
TITLE=re.compile(r'^(?:[一二三四五六七八九十]+[、.]|\([一二三四五六七八九十]+\))?(?:发行人)?(?:对外(?:提供)?担保|或有事项|承诺及或有事项)(?:情况|事项|及其他重要事项|的说明)?$')
GUARANTEE_CHILD=re.compile(r'^(?:\([一二三四五六七八九十\d]+\)|\d+[、.])?担保情况$')
SCOPE=re.compile(r'^(?:截至|截止至?)('+DATE.pattern+r'),?(?:发行人|本公司)(?:的)?对外(?:提供的?)?担保(?:金额|余额|总额)(?:合计)?(?:为|共计)'+AMOUNT)
CURRENT=re.compile(r'^(?:截至|截止至?)('+DATE.pattern+r'),?(?:发行人|本公司)(?:的)?'
                   r'(?:(?:对外(?:提供的?)?担保(?P<measure>余额|总额)(?:合计)?(?:为|共计))(?P<value>'+AMOUNT+r')|'
                   r'(?P<none>无未到期的?对外担保|无对外担保(?:余额)?|不存在(?:未到期的?)?对外担保))[。.]?$')
UNSAFE=re.compile(r'预测|预计|预算|假设|示例|备考|模拟|会计政策|担保制度|担保办法|母公司财务|担保人财务|参考模板')


def rule_refs(builder):
    rows=[r for r in builder.knowledge if '或有事项全量更新' in compact(r['text'])]
    details=[r for r in builder.knowledge if '按附注和专项台账核对关系、金额、期限及口径' in compact(r['text'])
             and '担保余额' in r['text']]
    return [*rows,*details] if rows and details else []


def declaration(text, issuer, day):
    m=CURRENT.fullmatch(compact(text).replace(issuer,'发行人'))
    if not m or [(d,k) for d,k,_ in periods(m[1])]!=[(day,'point')]:
        return None
    if m['none']:
        return ('余额',Decimal(0),'无对外担保余额') if m['none'].endswith('余额') else ('无担保',Decimal(0),'无未到期的对外担保')
    unit=re.search(r'(亿元|万元|元)$',m['value'])[0]
    normalized=Decimal(m['value'].removesuffix(unit).replace(',',''))*UNIT_SCALE[unit]
    return m['measure'],normalized,'对外担保'+m['measure']+'为'+m['value']


def describe_claims(claims, day, old):
    readings=defaultdict(dict)
    for (field,number,display),_ in claims:
        readings[field].setdefault(number,display)
    prefix=f'截至{dated(day,"point")}，'
    balances=readings.get('余额',{})
    inconsistent=(any(len(values)>1 for values in readings.values())
                  or '无担保' in readings and any(balances))
    terms=[label for values in readings.values() for label in values.values()]
    if inconsistent:
        text=prefix+'发行人对外担保材料记载不一致，分别列示“'+'”、“'.join(terms)+'”。'
        missing=prefix+'发行人对外担保披露存在差异，余额、被担保人、责任范围及期限尚待核实。'
    elif '无担保' in readings:
        return prefix+'发行人披露'+'，'.join(terms)+'。',''
    else:
        text=prefix+'发行人披露'+'，'.join(terms)+'。' if terms else ''
        fields='被担保人、责任范围及期限' if balances else '余额、被担保人、责任范围及期限'
        missing=prefix+'发行人对外担保'+fields+'尚待核实。'
    return text+missing+f'请核对本期对外担保台账及有效担保文件。原段金额和明细截至{dated(old,"point")}。',missing


def note_claims(sources, day):
    claims=[]
    for rel,blocks in sources.notes:
        cover=cover_refs(blocks,sources.issuer,day)
        if not cover:
            continue
        section=None
        owners=[]
        declared=sources.issuer
        declaration_ref=None
        for b in blocks:
            if 'rows' in b or b.get('toc_entry'):
                continue
            text=compact(b.get('text',''))
            local_owner=enclosing_entity(b,owners)
            explicit=SUBJECT.search(text)
            if explicit:
                declared=explicit[1].rstrip('。')
                declaration_ref=b['index']
                section=None
                continue
            if declared!=sources.issuer or local_owner and local_owner['name']!=sources.issuer:
                section=None
                continue
            if TITLE.fullmatch(text):
                section=b['index']
                continue
            if section is not None and GUARANTEE_CHILD.fullmatch(text):
                section=b['index']
                continue
            if (UNSAFE.search(text) or b.get('heading_level') is not None
                    or re.match(r'^第.{1,6}[章节]|^(?:[一二三四五六七八九十]+[、.]|\([一二三四五六七八九十]+\))',text)):
                section=None
            value=declaration(text,sources.issuer,day) if section is not None else None
            if value:
                refs={f'{rel}#docx/p/{i}' for i in [*cover,section,b['index'],declaration_ref] if i is not None}
                claims.append((value,refs))
    return claims


def sheet_claims(sources,day):
    claims=[]
    for material in sources.data['materials']:
        rel=material['path']
        if (not rel.lower().endswith(('.xlsx','.xlsm')) or material.get('editing_baseline') or rel==sources.base
                or material.get('role') not in FINANCIAL_ROLES):
            continue
        book=load_workbook(checked_path(sources.root,rel,material['sha256']),read_only=True,data_only=True)
        try:
            for sheet in book:
                if sheet.sheet_state!='visible' or UNSAFE.search(sheet.title):
                    continue
                owner=None
                section=None
                prefix=f'{rel}#xlsx/{quote(sheet.title,safe="")}/'
                for row in sheet:
                    for cell in row:
                        if not isinstance(cell.value,str):
                            continue
                        raw=compact(cell.value)
                        if raw.startswith(('编制单位:','报告主体:','报表主体:','核算主体:')):
                            owner=prefix+cell.coordinate if raw.split(':',1)[1]==sources.issuer else None
                            section=None
                        elif TITLE.fullmatch(raw):
                            section=prefix+cell.coordinate
                        elif section and GUARANTEE_CHILD.fullmatch(raw):
                            section=prefix+cell.coordinate
                        elif UNSAFE.search(raw) or re.match(r'^第.{1,6}[章节]|^(?:[一二三四五六七八九十]+[、.]|\([一二三四五六七八九十]+\))',raw):
                            section=None
                        elif section and owner:
                            value=declaration(raw,sources.issuer,day)
                            if value:
                                claims.append((value,{owner,section,prefix+cell.coordinate}))
        finally:
            book.close()
    return claims


def bind(builder,blocks):
    rules=rule_refs(builder)
    if not rules:
        return
    sources=builder.facts.component_shares
    heading=None
    parent=None
    anchors=[]
    for block in blocks:
        if block.get('toc_entry'):
            continue
        text=compact(block.get('text',''))
        level=block.get('heading_level')
        if TITLE.fullmatch(text):
            heading=block['index']
            parent=(heading,level) if '或有事项' in text else None
            continue
        if parent and GUARANTEE_CHILD.fullmatch(text) and (
                level is None or parent[1] is not None and level>parent[1]):
            heading=block['index']
            continue
        if level is not None or UNSAFE.search(text):
            heading=None
            parent=None
        section=(block.get('entity_section') or {}).get('name',sources.issuer)
        match=SCOPE.match(text.replace(sources.issuer,'发行人'))
        if heading is None or section!=sources.issuer or not match:
            continue
        stamp=periods(match[1])
        if len(stamp)==1 and stamp[0][1]=='point':
            old=stamp[0][0]
            day=builder.pairs.get(('consolidated',old))
            if day and day>old:
                heads={heading}
                if parent:
                    heads.add(parent[0])
                anchors.append((block,heads,old,day))
    by_day={}
    for block,heads,old,day in anchors:
        if day not in by_day:
            by_day[day]=[*note_claims(sources,day),*sheet_claims(sources,day)]
        claims=by_day[day]
        refs={TARGET,*(sources.para(i) for i in heads),sources.para(block['index']),*(ref for _,proof in claims for ref in proof)}
        text,missing=describe_claims(claims,day,old)
        following=sources.blocks.get(block['index']+1,{})
        existing=following.get('text')==text
        anchor=following if existing else block
        loc=f'docx/p/{anchor["index"]}'
        refs.add(sources.para(anchor['index']))
        builder.add('unchanged' if existing else 'ready','issuer_outbound_guarantee',loc,anchor['text'],'issuer_contingency_reporting_cutoff',
                    refs=sorted(refs),rules=rules,new=text,op='insert_after',
                    extra=dict(row_label='发行人对外担保',period=day,disclosed_gap=bool(missing),gap_summary=missing))
