"""Reconcile existing credit disclosures with dated, subject-specific credit evidence."""
import re
from datetime import date, timedelta
from typing import NamedTuple
from urllib.parse import quote

from . import direct_bond_carrying_values as bonds
from .direct_component_note import AmbiguousNote, cover_refs
from .direct_credit_disclosure_period_tables import FacilitySchedule
from .direct_narrative_subjects import enclosing_entity
from .direct_obligations_narrative import dated, numeric
from .direct_relationship_disclosures import attached_disclosure
from .direct_retained_compliance_period import dates, reporting_window
from .direct_source_facts import UNIT_SCALE, amount, checked_path, compact, periods, word_content


KIND = 'credit_disclosure_period'
SUBSIDIARIES = r'(?:及其?(?:主要|全部|所有|全体|各)?子公司)?'
ACTOR = r'(?:发行人|本公司)' + SUBSIDIARIES
POINT = r'\d{4}年\d{1,2}月(?:\d{1,2}日|末)'
SPAN = r'(?:\d{4}年\d{1,2}月\d{1,2}日至(?:\d{4}年)?\d{1,2}月\d{1,2}日|\d{4}年\d{1,2}月?[-至—–~～]\d{1,2}月)'
OWNER = re.compile(r'(?:编制单位|报告主体|核查对象|核查主体|被核查单位)[:为](.+)')
UNRELIABLE = re.compile(r'示例|样例|范例|模板|模拟|假设|假定|预计|预测|草案|未经确认|尚未核实|历史材料|前次核查')
OTHER_SECTION = re.compile(r'^(?:[（(]?[一二三四五六七八九十\d]+[、.)）])?(?:担保人|担保方|子公司|关联方|其他企业)(?:的)?(?:基本|财务|资信|核查|经营)(?:情况|资料|记录)$')
SPECIALIST = re.compile(r'(?:授信情况说明|银行授信核查报告|资信情况说明|债务履约核查报告|客户合同履约核查报告|信用情况核查报告)')
CONDITION = re.compile(r'(?:如果|倘若|可能|除非|若|假如|拟|预计|以.{0,6}为前提)')
NUMBER = r'(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?'
MONEY = NUMBER+r'(?:亿元|万元|千元|元)'
FACILITIES = re.compile(
    r'(?:在|从)?(?:各家|各|主要(?:合作|贷款)?|全部)?(?:商业)?银行(?:获取|获得|取得|的)?'
    r'(?:融资渠道总额度|授信总额度|授信总额|总授信额度|授信额度)(?:为|合计|共计)?(?P<total>'+MONEY+r')'
    r'[,;](?:其中[:,]?)?(?:已使用|已用|已支用)(?:授信)?(?:额度|金额)?(?:为)?(?P<used>'+MONEY+r')'
    r'[,;](?P<rest>.+)')
AVAILABLE = re.compile(r'(?P<label>剩余可用|尚有可用|可用|剩余|尚余|未使用|未用)(?:授信)?(?:额度|金额)?(?:为)?'
                       r'(?P<value>'+MONEY+r')(?P<qualification>(?:[,;].*)?)')
WITHDRAWN = re.compile(r'(?:贷款)?银行(?:已|现已)(?:收回|撤销|取消)(?:全部)?剩余(?:授信(?:额度|承诺)?|额度)')
CUSTOMER = re.compile(r'(?:在)?与主要客户(?:发生)?(?:重要)?(?:业务往来|业务合作|合同履约)(?:时|中|期间)?[,，]?'
                      r'(?P<state>未曾发生|未发生|没有发生|不存在|发生过|曾发生|发生)(?:过)?(?:重大|严重)违约(?:行为|情况|事项)?')
REPORT = re.compile(r'根据(?:中国人民银行征信中心|征信机构)(?P<day>'+POINT+r')(?:出具|提供)的'
                    r'《(?P<subject>[^》]+)企业信用报告》(?:显示|记载|披露)?[,：:]?'
                    r'(?:发行人|本公司)(?:不存在|无|没有)逾期未结清的贷款')
DEBT_STATE = re.compile(r'(?P<state>未发生|不存在|没有发生|发生过|曾发生|发生)(?:过)?'
                        r'(?:任何)?债务违约(?:记录|行为)?(?:或|和|及|、)(?:延期|延迟)支付本息(?:的)?(?:情况|事项|记录)?')
DEBT_EVENT = re.compile(r'(?:曾)?发生(?:银行贷款逾期|债务违约|银行贷款违约|延期支付本息|延迟支付本息)'
                        r'(?:[,;](?:已于'+POINT+r'(?:结清|偿清|清偿)|尚未结清|已结清|尚未归还))?')
RETRACTED = re.compile(r'已(?:经|被|予以)?(?:撤回|撤销|作废)|予以(?:撤回|撤销|作废)|不再有效')
DOCUMENT_FIELD = {
    'bank':r'(?:银行)?授信(?:情况|额度|使用情况)?(?:表|明细表|说明|确认函|核查结论|结论)',
    'debt':r'债务(?:履约|违约)(?:情况)?(?:核查)?(?:报告|说明|结论|记录)',
    'client':r'(?:主要)?客户(?:合同)?履约(?:核查)?(?:情况)?(?:报告|说明|结论|记录)',
}
PURPOSE=re.compile(r'(?:其中'+MONEY+r')?(?:仅限(?:于)?|仅(?:可)?用于)'
    r'[\u3400-\u9fff]{0,20}(?:采购|建设|建设项目|流动资金周转|经营周转|置换存量债务|偿还借款|购买原材料)')
FIELDS = {
    'bank': ('bank_facilities','P00217'),
    'debt': ('defaults','P00218'),
}


def mandates(knowledge):
    """Use only the clause references and evidence rules locked by the current task."""
    excluded=re.compile(r'无需|不必|不要|不适用|示例|反例')
    knowledge=[r for r in knowledge if not excluded.search(r['text'])]
    rules={}
    for kind,(field,clause) in FIELDS.items():
        fields=[r for r in knowledge if re.search(r'字段/材料[:：].*' + re.escape(field), r['text'])]
        cited=[r for r in knowledge if f'sse-application-2023.md#{clause.lower()})' in r['text']]
        rules[kind]=fields+cited if fields and cited else []
    tagged=[r for r in knowledge if '授信区分总额、已用和可用' in compact(r['text'])]
    rules['bank']=rules['bank']+tagged if rules['bank'] and tagged else []
    current=[r for r in knowledge if '更新业务、债务、信用' in compact(r['text'])]
    history=[r for r in knowledge if re.search('不把历史[“"]?无重大事项[”"]?当作当期证据',compact(r['text']))]
    rules['client']=current+history if current and history else []
    return rules


def bank_claim(body):
    m=FACILITIES.fullmatch(body)
    if not m:
        return None
    basis='银行授信总额'+m['total']+'，已使用'+m['used']+'，'
    if WITHDRAWN.fullmatch(m['rest']):
        return basis+m['rest'],True
    remaining=AVAILABLE.fullmatch(m['rest'])
    if not remaining:
        return None
    def value(token):
        num,unit=re.fullmatch('('+NUMBER+r')(亿元|万元|千元|元)',token).groups()
        return amount(num)*UNIT_SCALE[unit]
    # A printed residual amount does not establish a drawable commitment or its restrictions.
    qualified=remaining['qualification'].lstrip(',;')
    difference=value(m['total'])-value(m['used'])-value(remaining['value'])
    blocked=re.fullmatch(r'(?:另有|另|其中)?('+MONEY+r')(?:已被冻结|已冻结|不可支用|不可用|已到期|未生效)',qualified)
    valid=difference==0 or bool(blocked and difference>0 and value(blocked[1])==difference)
    # A note allowing only a defined use can substantiate a restricted facility.
    # Other qualifications stay visible without certifying a nominal figure as drawable.
    terms=[qualified]
    if qualified.startswith('使用限制为'):
        terms=[term.split(':',1)[-1].removeprefix('合计栏注明')
               for term in re.split(r'、|,(?=合计栏注明)',qualified.removeprefix('使用限制为'))]
    def permits_use(term):
        return (term in ('无','无用途限制','无使用限制','无限制','用途不限','无支用限制') or
                bool(PURPOSE.fullmatch(term) and not re.search(r'不|未|拒|暂停|停用|冻结|审批|生效|禁止',term)))
    can_draw=(valid and '可用' in remaining['label'] and
              (not qualified or bool(blocked and difference>0) or all(permits_use(t) for t in terms)))
    label=remaining['label']+'额度' if can_draw else '所列剩余额度'
    return basis+label+remaining['value']+('，'+qualified if qualified else ''),can_draw


def borrower(token):
    return '主要子公司' if '主要子公司' in token else '子公司' if '子公司' in token else '本级'


def covers(kind,scope,required):
    return scope==required or kind=='debt' and (
        scope=='子公司' or scope=='主要子公司' and required=='本级')


class Observation(NamedTuple):
    field: str
    scope: str
    start: date | None
    end: date | None
    confirmed: bool | None  # None means that this evidence was explicitly withdrawn.
    text: str
    refs: set


def section_key(ref):
    document,_,address=ref.partition('#')
    return (document,address.rsplit('/',1)[0] if address.startswith('xlsx/') else 'word')


def retraction(line,issuer):
    head=re.split('[,;]',line,maxsplit=1)[0]
    if not RETRACTED.search(head) or CONDITION.search(head) or UNRELIABLE.search(head):
        return None
    text=line.replace(issuer,'发行人').rstrip('。')
    prefix=r'(?:(?:更正说明|补充说明|更正公告|更正声明|说明|更正)[:])?(?:上述|前述|以上|本)?'
    subject=r'(?P<who>'+ACTOR+r')?(?:的)?(?:上述|前述|原)?'
    for field,kind in DOCUMENT_FIELD.items():
        m=re.fullmatch(prefix+subject+kind+r'(?:现)?(?:'+RETRACTED.pattern+r')(?:[,;].*)?',text)
        if m:
            return field,borrower(m['who']) if m['who'] else None
    return None


def relevant_line(line):
    return (any(word in line for word in ('授信','合同','客户','违约','逾期','支付本息')) or
            bool(OWNER.fullmatch(line) or OTHER_SECTION.fullmatch(line)))


def sites_in(blocks,issuer,old,end):
    for b in blocks:
        if ('rows' in b or b.get('toc_entry') or b.get('heading_level') is not None
                or (b.get('entity_section') or {}).get('name',issuer)!=issuer):
            continue
        line=compact(b['text'])
        if UNRELIABLE.search(line) or any(c in line for c in '“”「」『』"'):
            continue
        for raw in re.split('[。！？!?]',line):
            sentence=raw.replace(issuer,'发行人')
            if CONDITION.search(sentence):
                continue
            if m:=re.fullmatch(r'(?:截至|截止至?)('+POINT+'),?('+ACTOR+r')(.+)',sentence):
                if [d for d,k,_ in periods(m[1]) if k=='point']!=[old]:
                    continue
                if bank_claim(m[3]):
                    yield b,'bank',borrower(m[2]),old
                    break
                if borrower(m[2])=='本级' and CUSTOMER.fullmatch(m[3]):
                    yield b,'client','本级',old
                    break
            elif m:=REPORT.fullmatch(raw):
                days=periods(m['day'])
                if m['subject']==issuer and len(days)==1 and days[0][0]<=end:
                    yield b,'debt','本级',days[0][0]
                    break
            elif m:=re.fullmatch(r'(?:发行人|本公司)(?:目前|当前|现阶段)资信状况(?:良好|较好),(.+)',sentence):
                part=CUSTOMER.match(m[1])
                if part and (not m[1][part.end():] or re.fullmatch(
                    r',(?:严格)?(?:执行|履行)(?:经济|业务)?合同(?:,履行相关的合同义务)?',m[1][part.end():])):
                    yield b,'client','本级',None
                    break


def material_lines(sources,end,select=relevant_line,bank_tables=True):
    """Keep the material's physical anchors and explicit issuer, including specialist confirmations."""
    cached=dict(sources.notes)
    for mat in sources.data['materials']:
        rel=mat['path']
        if rel==sources.base or mat.get('editing_baseline') or mat.get('role') in (
                'reference','historical','industry','guarantorMaterials'):
            continue
        if rel.lower().endswith('.xlsx'):
            from openpyxl import load_workbook
            book=load_workbook(checked_path(sources.root,rel,mat['sha256']),read_only=True,data_only=True)
            try:
                for sheet in book:
                    if sheet.sheet_state!='visible' or UNRELIABLE.search(sheet.title):
                        continue
                    schedule=FacilitySchedule(sources.issuer,end)
                    owner=None
                    external=False
                    for row in sheet:
                        physical=[(cell.value,f'{rel}#xlsx/{quote(sheet.title,safe="")}/{cell.coordinate}')
                                  if cell.value is not None else ('',None) for cell in row]
                        if any(isinstance(v,str) and len(v)<55 and '。' not in v and UNRELIABLE.search(v) for v,_ in physical):
                            external=True
                        schedule_line=schedule.observe(physical) if bank_tables and not external else None
                        if schedule_line:
                            yield schedule_line
                        for cell in row:
                            if not isinstance(cell.value,str):
                                continue
                            line=compact(cell.value)
                            ref=f'{rel}#xlsx/{quote(sheet.title,safe="")}/{cell.coordinate}'
                            if m:=OWNER.fullmatch(line):
                                owner=ref if m[1]==sources.issuer else None
                            if OTHER_SECTION.fullmatch(line):
                                owner=None
                            if not external and select(line):
                                yield line,[ref],([owner] if owner else [])
            finally:
                book.close()
        elif rel.lower().endswith('.docx'):
            blocks=cached.get(rel) or word_content(checked_path(sources.root,rel,mat['sha256']))
            owner=[f'{rel}#docx/p/{i}' for i in cover_refs(blocks,sources.issuer,end)]
            external=False
            sections=[]
            schedule=FacilitySchedule(sources.issuer,end)
            for block in blocks:
                if block.get('toc_entry'):
                    continue
                if 'rows' in block:
                    texts=[(compact(v),f'{rel}#docx/t/{block["index"]}/{r}/{p}') for r,row in enumerate(block['rows'])
                           for c,v in enumerate(row) if v and (p:=block['source_coords'][r][c]) is not None]
                    section=sections[-1] if sections else None
                    if bank_tables and not external and (not section or section['name']==sources.issuer):
                        for r,row in enumerate(block['rows']):
                            entry=schedule.observe([(v,f'{rel}#docx/t/{block["index"]}/{r}/{p}') if p is not None else ('',None)
                                for v,p in zip(row,block['source_coords'][r])])
                            if entry:
                                yield entry
                    schedule.reset()
                else:
                    section=enclosing_entity(block,sections)
                    texts=[(compact(block['text']),f'{rel}#docx/p/{block["index"]}')]
                for line,ref in texts:
                    if (block.get('heading_level') is not None or len(line)<55 and '。' not in line) and UNRELIABLE.search(line):
                        external=True
                    if block['index']<6 and line.startswith(sources.issuer) and SPECIALIST.fullmatch(line[len(sources.issuer):]):
                        owner=[ref]
                    if m:=OWNER.fullmatch(line):
                        owner=[ref] if m[1]==sources.issuer else []
                    if OTHER_SECTION.fullmatch(line):
                        owner=[]
                    if not external and (not section or section['name']==sources.issuer):
                        if bank_tables and 'rows' not in block:
                            schedule.observe([(line,ref)])
                        if select(line):
                            yield line,[ref],owner


def statements(sources,end):
    for line,refs,owner in material_lines(sources,end):
        line=compact(line)
        if any(c in line for c in '“”「」『』"') or re.search('示例|样例|范例|模板|模拟|假设|历史材料|前次核查',line):
            continue
        uncertain=UNRELIABLE.search(line) or CONDITION.search(line)
        for sentence in line.split('。'):
            if sentence and (not uncertain or retraction(sentence,sources.issuer)):
                yield sentence,refs,owner


def observations(sources,end):
    out=[]
    by_section={}
    for line,refs,owner in statements(sources,end):
        section=section_key(refs[0])
        local=by_section.setdefault(section,{})
        if OWNER.fullmatch(line) or OTHER_SECTION.fullmatch(line):
            local.clear()
            continue
        if notice:=retraction(line,sources.issuer):
            field,scope=notice
            # An anaphoric withdrawal is local to the same attachment (and worksheet).
            # An explicitly scoped withdrawal can refer back past another borrower.
            prior=local.get((field,scope)) if scope else local.get(field)
            if prior is not None:
                withdrawn=out[prior]
                for i in local.get((field,withdrawn.scope,withdrawn.start,withdrawn.end),[]):
                    if out[i].confirmed is not None:
                        out[i]=out[i]._replace(confirmed=None,text='附件更正载明“'+line.rstrip('。')+'”。',
                                               refs=out[i].refs|set(refs))
            continue
        actor=re.escape(sources.issuer)+(r'|发行人|本公司' if owner else '')
        who=r'(?P<who>(?:'+actor+')'+SUBSIDIARIES+r')'
        when=r'(?:截至|截止至?)?(?P<time>'+SPAN+'|'+POINT+r')(?:期间|内)?[,，]?'
        match=next((m for pattern in (when+who,who+when)
                    if (m:=re.fullmatch(pattern+r'(?P<body>.+?)[。.]?',line))),None)
        if not match:
            # A different issuer's dated declaration separates a following relative correction
            # from our own earlier record in that same attachment.
            if re.search(r'(?:公司|集团)(?:及其?(?:主要|全部|所有)?子公司)?(?:各家银行|与主要客户|未发生债务)',line):
                for field,term in (('bank','授信'),('debt','债务'),('client','主要客户')):
                    if term in line:
                        local.pop(field,None)
            continue
        token,subject,body=match['time'],match['who'],match['body']
        scope=borrower(subject.removeprefix(sources.issuer))
        proof=set(refs if subject.startswith(sources.issuer) else [*refs,*owner])
        prefix=token+'，'+('发行人本级' if scope=='本级' else '发行人及其'+scope)
        if bank:=bank_claim(body):
            days=periods(token)
            if not (re.fullmatch(POINT,token) and len(days)==1 and days[0][0]==end):
                local.pop('bank',None)
                continue
            row=Observation('bank',scope,None,None,bank[1],prefix+bank[0]+'。',proof)
        else:
            span=dates(token)
            if not span or not span[0]<=span[1]<=date.fromisoformat(end):
                continue
            if m:=DEBT_STATE.fullmatch(body):
                kind='debt'
                state=m['state'] in ('未发生','不存在','没有发生')
            elif DEBT_EVENT.fullmatch(body):
                kind,state='debt',False
            elif m:=CUSTOMER.fullmatch(body):
                kind='client'
                state=m['state'] in ('未曾发生','未发生','没有发生','不存在')
            else:
                continue
            row=Observation(kind,scope,*span,state,prefix+body.replace(',','，')+'。',proof)
        local[row.field]=local[row.field,row.scope]=len(out)
        local.setdefault((row.field,row.scope,row.start,row.end),[]).append(len(out))
        out.append(row)
    return out


def repayments(sources,day):
    sentences=[]
    refs=set()
    cash=[f for f in sources.series.formal_current('偿还债务支付的现金','consolidated',day,'flow','cashflow')
          if '#xlsx/' in f['source']]
    if cash and len({numeric(f) for f in cash})==1:
        sentences.append(f'{dated(day,"flow")}合并现金流量表列示偿还债务支付的现金{numeric(cash[0]):,.2f}元。')
        for f in cash:
            refs.update([f['source'],*f['issuer_statement_evidence']])
    try:
        rel,entries,book_refs=bonds.schedule_groups(sources,day)
        members,_=bonds.columns(rel,entries,bonds.FLOW_HEAD,(3,),book_refs)
        # A paid amount and a prior on-time settlement record have different evidentiary scope.
        eligible={n:v[0][3] for n,v in members.items() if v[0][3] and v[0][3]>0}
        aliases_refs=set()
        names,_=bonds.issuer_definitions(sources,aliases_refs)
        for name,row,_,_,proof in bonds.issue_history(sources,set(eligible)):
            if compact(row[1]) not in names or not re.fullmatch(r'已到期[,，]本息按(?:期|时)兑付完毕',compact(row[-1])):
                continue
            sentences.append(f'本期附注列示“{name}”偿还{eligible[name]:,.2f}元，原稿列示该券本息按期兑付。')
            refs.update(book_refs|proof|aliases_refs)
    except AmbiguousNote:
        pass
    return ''.join(dict.fromkeys(sentences)),refs


def render(kind,scope,credit_day,window,observed,partial):
    dates_before,old,new,_=window
    target=date.fromisoformat(new)
    cutoff=dated(new,'point')
    results=[row for row in observed if row.field==kind]
    refs=set()
    if kind=='bank':
        scoped=[r for r in results if r.scope==scope]
        active=[r for r in scoped if r.confirmed is not None]
        records={r.text for r in active}
        refs.update(ref for row in scoped for ref in row.refs)
        verified=len(records)==1 and all(r.confirmed for r in active)
        who='发行人本级' if scope=='本级' else '发行人及其'+scope
        text=f'上述授信总额、已用及剩余额度的取证时点为{dated(old,"point")}。'
        text+=''.join(dict.fromkeys(r.text for r in scoped if r.confirmed is None))
        if len(records)==1:
            text+='本次材料载明'+next(iter(records))
        if not verified:
            text+=(f'截至{cutoff}，{who}主要银行授信额度、已用额度及可实际支用余额'
                   +('的材料表述不一致。' if len(records)>1 else '待核。')
                   +'当期偿债来源中的可支用额度，需结合各银行授信明细核实有效期、已支用金额和用途限制。')
        return text,not verified,refs
    first=date.fromisoformat(min(d for d,_ in dates_before)).replace(month=1,day=1)
    if kind=='debt':
        text=f'{dated(credit_day,"point")}征信记录仅证明该日发行人本级无逾期未结清贷款。'+partial[0]
        refs.update(partial[1])
        needed='主要子公司'
    else:
        text=(f'原稿对发行人与主要客户往来履约情况的判断截至{dated(old,"point")}。' if credit_day else
              '原段关于发行人与主要客户往来的履约判断未载明核查日期。')
        # The historical assertion already covers the old period. Reconcile only the new interval.
        if credit_day:
            first=date.fromisoformat(old)+timedelta(days=1)
        needed='本级'
    scoped=[row for row in results if row.start is not None and row.end>=first and row.start<=target
            and (row.scope==needed if kind=='client' else row.scope in ('本级','主要子公司','子公司'))]
    for row in scoped:
        refs.update(row.refs)
    text+=''.join(dict.fromkeys(r.text for r in scoped if r.confirmed is None))
    active=[r for r in scoped if r.confirmed is not None]
    full=[r for r in active if covers(kind,r.scope,needed) and r.start<=first and r.end==target and (r.confirmed or kind=='client')]
    # A recorded event is incompatible with a clean confirmation spanning the entire event window,
    # including a cured event absent from a later point-in-time credit report.
    conflict=any(clear.confirmed and not event.confirmed and clear.start<=event.start<=event.end<=clear.end
                 and covers(kind,clear.scope,event.scope) for clear in active for event in active)
    records=dict.fromkeys(r.text for r in (active if not full or conflict else full))
    if records:
        text+='本次材料载明'+''.join(records)
    if not full or conflict:
        if conflict:
            text+='履约记录的表述不一致，须逐项核实。'
        if kind=='debt':
            text+=(f'截至{cutoff}的全报告期，发行人及主要子公司的债务违约、延期支付本息及已结清事项仍待核实，'
                   '需逐主体核对全期应付及实付明细、征信记录和还款凭证。')
        else:
            text+=(f'截至{cutoff}，发行人与主要客户合同的实际履约及严重违约情况待核，'
                   '需以合同履行台账、验收及对账记录核实。')
    return text,not full or conflict,refs


ASSESSMENT = re.compile(r'(?:截至目前,?|目前,?|当前,?)?(?:发行人|本公司)(?:目前|当前|现阶段)?'
                        r'(?:整体|总体)?资信(?:情况|状况)(?:较好|良好|较差|恶化|稳定)')
REFINANCING = re.compile(r'(?:债券)?滚动发行[、,和及]借新还旧(?:的)?可行性(?:也|仍|相对)?(?:较高|较低|有限|存疑)')


def assessment_sites(blocks,issuer):
    for block in blocks:
        if block.get('toc_entry') or 'rows' in block or (block.get('entity_section') or {}).get('name',issuer)!=issuer:
            continue
        sentences=re.split(r'[。！？!?]',compact(block['text']).replace(issuer,'发行人'))
        statements=[s for s in sentences if ASSESSMENT.match(s) and not UNRELIABLE.search(s) and not CONDITION.search(s)]
        if statements:
            yield block,any(REFINANCING.search(s) for s in statements)


def assessment_disclosures(builder,sites,window,rules):
    # A credit report about overdue loans and a bank facility are narrower than a current overall opinion.
    # Preserve the attribution even if a separate dated opinion is provided with the financials.
    (_,_,end,_),term_refs=window
    sources=builder.facts.component_shares
    cutoff=dated(end,'point')
    actor=re.escape(sources.issuer)
    title=r'(?P<title>[^《》]{2,45}(?:资信评估报告|再融资专项核查报告))'
    prefix=r'截至'+re.escape(cutoff)+r',《'+title+r'》(?:载明|认为|评估认为)'+actor
    claims={'credit':re.compile(prefix+r'(?:整体|总体)资信(?:情况|状况)(?:良好|较好|较差|恶化|稳定)[。.]?'),
            'roll':re.compile(prefix+r'(?:债券)?滚动发行[、,和及]借新还旧(?:的)?可行性(?:较高|较低|有限|存疑)[。.]?')}
    opinions=[]
    retired={}
    document='(?:截至'+re.escape(cutoff)+r'的)?(?:(?:此前|先前|原先)(?:出具|签发|发布|提交)的)?《'+title+r'》'
    notice_forms=(document+r'(?:现)?(?:'+RETRACTED.pattern+r')(?:[,;。].*)?',
                  document+r'(?:现已|已(?:经|被)?)收回[。.]?',
                  r'(?:现已|已(?:经|予以)?|正式|明确)(?:撤回|撤销|废止)'+document+r'(?:[,;。].*)?',
                  r'(?:现已|已(?:经)?)收回'+document+r'[,;。](?:该|本|上述)报告(?:已失效|不再有效)[。.]?')
    for line,refs,owner in material_lines(sources,end,lambda s:'资信评估报告' in s or '再融资专项核查报告' in s,bank_tables=False):
        subject=r'(?:'+actor+r'|发行人|本公司)' if owner else actor
        lead=r'(?:(?:更正说明|说明):)?'+subject
        notice=next((m for form in notice_forms if (m:=re.fullmatch(lead+form,line))),None)
        if notice:
            retired.setdefault(notice['title'],{}).setdefault(line.rstrip('。.'),set()).update([*refs,*owner])
        else:
            for kind,pattern in claims.items():
                m=pattern.fullmatch(line)
                if m and not UNRELIABLE.search(line):
                    opinions.append((kind,m['title'],line.rstrip('。.'),refs))
    for block,roll in sites:
        refs=set(term_refs)|{sources.para(block['index'])}
        parts=['原稿对发行人整体资信'+('及债券滚动发行、借新还旧可行性' if roll else '')+'的判断属于原稿时点。']
        gap=False
        cited_notices=set()
        for field in (('credit','roll') if roll else ('credit',)):
            evidence=[]
            for kind,report,statement,locations in opinions:
                if kind==field:
                    refs.update(locations)
                    for notice,proof in retired.get(report,{}).items():
                        refs.update(proof)
                        if notice not in cited_notices:
                            parts.append('本次更正材料载明“'+notice+'”。')
                            cited_notices.add(notice)
                    if report not in retired:
                        evidence.append(statement)
            parts.extend(s+'。' for s in dict.fromkeys(evidence))
            if len({s.split('》',1)[1] for s in evidence})!=1:
                gap=True
                topic=('整体资信状况及其最新评估依据' if field=='credit'
                       else '债券滚动发行及借新还旧的可行性、发行安排和偿债资金来源')
                parts.append(f'截至{cutoff}，{topic}'+('的材料表述不一致，' if evidence else '')+'待核实。')
        text=''.join(parts)
        location=f'docx/p/{block["index"]}'
        sisters=[op['new'] for op in builder.operations if op['location']==location and op['kind']=='insert_after']
        existing=attached_disclosure(sources,sisters,block,text)
        anchor=existing or block
        refs.add(sources.para(anchor['index']))
        extra=dict(row_label='overall_credit_and_funding' if roll else 'overall_credit',period=end,disclosed_gap=gap)
        if gap:
            extra['gap_summary']=text
        builder.add('unchanged' if existing else 'ready','credit_assessment_period',f'docx/p/{anchor["index"]}',anchor['text'],
                    'period_of_issuer_credit_assessment',refs=sorted(refs),rules=rules,new=text,op='insert_after',extra=extra)


def bind(builder,blocks):
    rules=mandates(builder.knowledge)
    if not any(rules.values()):
        return
    current=reporting_window(builder,blocks)
    if not current:
        return
    window,definition_refs=current
    _,old,end,_=window
    sources=builder.facts.component_shares
    assessments=list(assessment_sites(blocks,sources.issuer)) if rules['client'] else []
    sites=[site for site in sites_in(blocks,sources.issuer,old,end) if rules[site[1]]]
    observed=observations(sources,end) if sites else []
    partial=repayments(sources,end) if any(s[1]=='debt' for s in sites) else ('',set())
    for block,kind,scope,day in sites:
        corroboration=[]
        if kind=='client' and day is None:
            def negative(source):
                claim=CUSTOMER.search(compact(source['text']))
                return claim and claim['state'] in ('未曾发生','未发生','不存在','没有发生')
            dated_sites=[other for other,field,_,when in sites if field=='client' and when==old]
            if all(negative(other)==negative(block) for other in dated_sites):
                corroboration=[sources.para(other['index']) for other in dated_sites]
            day=old if corroboration else None
        text,gap,refs=render(kind,scope,day,window,observed,partial)
        location=f'docx/p/{block["index"]}'
        siblings=[op['new'] for op in builder.operations if op['location']==location and op['kind']=='insert_after']
        attached=attached_disclosure(sources,siblings,block,text)
        anchor=attached or block
        refs.update([*corroboration,*definition_refs,sources.para(block['index']),sources.para(anchor['index'])])
        extra=dict(row_label='credit_'+kind,period=end,disclosed_gap=gap)
        if gap:
            extra['gap_summary']=text
        builder.add('unchanged' if attached else 'ready',KIND,f'docx/p/{anchor["index"]}',anchor['text'],
                    'period_and_scope_of_'+kind,refs=sorted(refs),rules=rules[kind],new=text,
                    op='insert_after',extra=extra)
    if assessments:
        assessment_disclosures(builder,assessments,current,rules['client'])
