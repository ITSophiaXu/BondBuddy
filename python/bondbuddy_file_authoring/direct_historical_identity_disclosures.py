"""Resolve the historical booklet's own guarantor spelling and qualify incompatible board counts."""
import re

from .direct_component_note import AmbiguousNote, reference
from .direct_guarantor_solvency import CHAPTER as GUARANTEE_CHAPTER, GUARANTOR
from .direct_source_facts import compact


KIND='historical_identity_disclosure'
BIND_CELL='historical_guarantor_name_cell'
BIND_PARA='historical_director_count_paragraph'
CHAPTER=re.compile(r'^第[一二三四五六七八九十百\d]+[章节]')
LEGAL_END=re.compile(r'(?:股份有限公司|有限责任公司|有限公司)$')
GUARANTEE_CLAIM=re.compile(r'^(?:由)?(?P<name>[^，,。；;、与及/]{2,85}?公司)\s*提供'
                           r'[^，,。；;]{0,40}(?:保证担保|连带责任保证)[。.]?\s*$')
TERM=re.compile(r'^(?:\d+[、.])?本期债券(?:设定保证担保,由|由)([^,。;、与及/]{2,85}?公司)提供'
                r'[^,。;]{0,40}(?:保证担保|连带责任保证)[。,;]')
ISSUE_TERMS=re.compile(r'^(?:\([一二三四五六七八九十]+\)|[一二三四五六七八九十]+[、.])?本期债券(?:的)?主要条款$')
PROFILE=re.compile(r'^(?:表\d+(?:[-.]\d+)*[:、.]?)?(?:担保人|增信机构)(?:的)?基本情况(?:简介|表)?$')
DIRECTOR_CAPTION=re.compile(r'^(?:表\d+(?:[-.]\d+)*[:、.]?)?发行人董事、监事(?:及|和|、)(?:高级管理|高管)人员基本情况表?$')
INCUMBENT=re.compile(r'(?:目前|现任|现有)[,]?(?:发行人|公司|本公司)(?:的)?董事会(?:共有|现有|由)(\d+)名董事')
CHARTER=re.compile(r'(?:根据|依据)发行人《公司章程》[^。;]{0,75}?董事会由(\d+)名董事(?:构成|组成)')
BOARD_HEADING=re.compile(r'^(?:\d+[、.]|\([一二三四五六七八九十]+\))?发行人(?:的)?董事、监事(?:和|及|、)(?:高级管理|高管)人员$')
SIGNING=re.compile(r'^截至本募集说明书签署(?:之日|日)[,，](?:发行人|公司|本公司)董事会成员(?:共|为)?(\d+)[人名]')
ROLE=re.compile(r'(?:董事长|副董事长|董事|外部董事|独立董事|职工(?:代表)?董事)')
SUBHEADING=re.compile(r'^(?:\([一二三四五六七八九十\d]+\)|[一二三四五六七八九十\d]+[、.])')
CONFIRMED=re.compile(r'(?:发行人|本公司|公司)?(?:截至)?(?:本募集说明书)?签署(?:之)?日,?(?:发行人|本公司|公司)?(?:董事会)?'
                     r'(?:实有|实际在任|在任)(?:董事(?:共|为)?(\d+)[人名]|(\d+)[名位]董事)')
DISPUTED=re.compile('否认|撤回|撤销|作废|失实|存疑|未经核实|未获确认|不予采信|不属实|不准确|误称')
OTHER_BOARD=re.compile('子公司|参股公司|母公司|担保人|第三方|其他公司|其他主体|另一家公司')
BOARD_SOURCE=re.compile(r'(?:根据|依据|经|据)(?:发行人|本公司|公司)(?:的)?[^,。;!?]{0,20}'
                        r'(?:任免文件|任免决定|董事名册|人事记录|任职文件)(?:核定|核实|确认)?|'
                        r'(?:发行人|本公司|公司|签署前)(?:已|经|完成)[^,。;!?]{0,20}(?:增补|补选|任命|任免)[^,。;!?]{0,12}')


def emit(builder,sources,where,old,new,reason,label,summary,evidence,binding):
    if old==new or any(o['location']==where and o['kind']=='replace' for o in builder.operations):
        return
    builder.add('ready',KIND,where,old,reason,refs=sorted(evidence|{sources.base+'#'+where}),new=new,
                extra=dict(row_label=label,disclosed_gap=bool(summary),gap_summary=summary))
    builder.operations[-1].update(host_authorized=True,field_binding=dict(kind=binding,old=old,new=new))


def covers(sources,blocks):
    previous=[]
    for b in blocks:
        if b.get('toc_entry'):
            continue
        if 'rows' not in b:
            line=compact(b['text'])
            if line:
                previous.append((b['index'],line))
            continue
        if not previous or previous[-1][1]!='募集说明书':
            break
        rows=b['rows']
        issue=[(p,t) for p,t in previous[-5:] if re.search(r'发行(?:公司|企业)债券',t)]
        if not issue or not rows or any(len(row)!=2 for row in rows):
            return
        owners=[r for r,row in enumerate(rows) if compact(row[0])=='发行人' and compact(row[1])==sources.issuer]
        forms=[r for r,row in enumerate(rows) if compact(row[0]) in ('增信情况','担保情况','担保方式')]
        if len(owners)==len(forms)==1:
            r=forms[0]
            m=GUARANTEE_CLAIM.fullmatch(rows[r][1])
            if m and not re.search('拟由|计划|预计|共同|分别|联合|不再',m['name']):
                title_index,title=issue[-1]
                refs={sources.para(n) for n in (title_index,previous[-1][0])}
                refs.update(reference(sources.base,b,j,c,True) for j in (r,owners[0]) for c in (0,1))
                yield b,r,m,refs,title
        return


def guarantor(builder,sources,blocks):
    cover=list(covers(sources,blocks))
    if len(cover)!=1:
        return
    table,r,cover_name,evidence,cover_title=cover[0]
    terms={}
    disclosures={}
    profiles=[]
    chapter=None
    prior=None
    clause=None
    for b in blocks:
        if b.get('toc_entry'):
            continue
        line=compact(b.get('text',''))
        if CHAPTER.match(line):
            chapter=b['index'] if GUARANTEE_CHAPTER.fullmatch(line) else None
        if CHAPTER.match(line) or re.match(r'^\([一二三四五六七八九十]+\)|^[一二三四五六七八九十]+[、.]',line):
            clause=None
        if not chapter:
            if b.get('entity_section',{}).get('name') not in (None,sources.issuer):
                clause=None
            else:
                loc=sources.para(b['index'])
                if m:=TERM.match(line):
                    terms.setdefault(m[1],set()).add(loc)
                if ISSUE_TERMS.fullmatch(line):
                    clause={'heading':loc}
                elif clause is not None:
                    field=re.sub(r'^\d+[、.]','',line).rstrip('。')
                    if field=='发行主体:'+sources.issuer:
                        clause['issuer']=loc
                    if field=='债券名称:'+sources.issuer+cover_title.removeprefix(sources.issuer):
                        clause['issue']=loc
                    if set(clause)=={'heading','issuer','issue'} and field.startswith('担保方式:'):
                        if m:=GUARANTEE_CLAIM.fullmatch(field.removeprefix('担保方式:')):
                            terms.setdefault(m['name'],set()).update({loc,*clause.values()})
        elif line.startswith('本期债券由') and (m:=GUARANTOR.match(line)):
            disclosures.setdefault(m['name'],[]).append((line,{sources.para(chapter),sources.para(b['index'])}))
        elif b.get('rows') and prior and PROFILE.fullmatch(compact(prior['text'])):
            for j,row in enumerate(b['rows']):
                if len(row)==2 and compact(row[0]) in ('注册名称','登记名称') and LEGAL_END.search(compact(row[1])):
                    profiles.append((row[1].strip(),{sources.para(chapter),sources.para(prior['index']),
                                     *(reference(sources.base,b,j,c,True) for c in (0,1))}))
        if line or 'rows' in b:
            prior=b if line else None
    if len(profiles)!=1 or len(terms)!=1 or len(disclosures)!=1:
        return
    printed,registered_refs=profiles[0]
    right=compact(printed)
    if right not in disclosures or right not in terms:
        return
    raw=cover_name['name']
    left=compact(raw)
    if left==right:
        return
    for declaration,refs in disclosures[right]:
        if any(compact(alias)==left for clause in re.findall(r'(?:以下简称|下称)([^)。]+)',declaration) for alias in re.findall(r'[“"]([^”"]+)[”"]',clause)):
            return
        evidence.update(refs)
    evidence.update(registered_refs|terms[right])
    suffix=LEGAL_END.search(right)
    stem=right[:suffix.start()]
    # Only an isolated extra character inside the statutory suffix can be silently corrected.
    # A different valid company name is material even if the spelling is close.
    spelling=(left.startswith(stem) and not LEGAL_END.search(left) and len(left)==len(right)+1 and
              any(left[:j]+left[j+1:]==right for j in range(len(stem),len(left))))
    old=table['rows'][r][1]
    summary='' if spelling else f'原稿封面将担保人列为“{raw}”，增信章节的注册名称为“{printed}”，该期担保主体待核实。'
    new=(old[:cover_name.start('name')]+printed+old[cover_name.end('name'):] if spelling else old+'（'+summary+'）')
    loc=reference(sources.base,table,r,1).split('#',1)[1]
    emit(builder,sources,loc,old,new,'historical_guarantor_name_spelling' if spelling else 'historical_guarantor_identity_conflict',
         '原稿本期债券担保人',summary,evidence,BIND_CELL)


def roster(sources,table):
    rows=table['rows']
    if [compact(c) for c in rows[0]]!=['职务','姓名','性别','职务']:
        return
    names=[]
    refs={reference(sources.base,table,0,c,True) for c in range(4)}
    group=''
    for r,row in enumerate(rows[1:],1):
        if len(row)!=4:
            return
        group=compact(row[0]) or group
        if group!='董事会':
            continue
        name,post=compact(row[1]),compact(row[3])
        if (not name or name in ('空缺','待定','暂无','无') or name in names or
                not any(ROLE.fullmatch(part) for part in re.split('[、,兼]',post)) or
                re.search('拟任|候选|离任|卸任|辞任|原任|代理|代行',post)):
            return
        names.append(name)
        refs.update(reference(sources.base,table,r,c,True) for c in (0,1,3))
    return (len(names),refs) if names else None


def confirmed_at_signing(lines,count,issuer):
    counts=set()
    for line in lines:
        for sentence in re.split(r'[。;!?]',line.replace(issuer,'发行人')):
            if OTHER_BOARD.search(sentence) or re.search('预计|假设|尚待|拟任|例如|供参考',sentence):
                continue
            if DISPUTED.search(sentence):
                # A denial may quote a grammatically complete assertion, before or after its attribution.
                for m in CONFIRMED.finditer(sentence):
                    counts.discard(int(m[1] or m[2]))
                if re.match(r'^(?:上述|前述|该|此)(?:签署日)?(?:人数|认定|结论|说法|记录)',sentence):
                    counts.clear()
                continue
            # Commas within the date/subject phrase do not introduce a new source.
            sentence=re.sub(r'(签署(?:之)?日),',r'\1',sentence)
            clauses=sentence.split(',')
            if len(clauses)>1 and not all(BOARD_SOURCE.fullmatch(c) for c in clauses[:-1]):
                continue
            m=CONFIRMED.fullmatch(clauses[-1])
            if m:
                counts.add(int(m[1] or m[2]))
    return counts=={count}


def director_counts(builder,sources,blocks):
    charters={}
    rosters=[]
    claims=[]
    related=None
    lines=[]
    followup=None
    for b in blocks:
        if b.get('toc_entry'):
            continue
        line=compact(b.get('text',''))
        owner=b.get('entity_section',{}).get('name')
        if owner not in (None,sources.issuer) or CHAPTER.match(line):
            related=None
            lines=[]
            followup=None
        if owner not in (None,sources.issuer):
            continue
        if m:=CHARTER.search(line):
            charters.setdefault(int(m[1]),set()).add(sources.para(b['index']))
        if re.fullmatch(r'(?:[一二三四五六七八九十]+[、.]|\([一二三四五六七八九十]+\))?关联方(?:、关联关系(?:及|、)?关联交易(?:及关联方担保情况)?)?',line):
            related=b['index']
        if 'rows' in b or SUBHEADING.match(line) or b.get('heading_level') is not None:
            followup=None
        if b.get('rows'):
            if len(lines)>=2 and DIRECTOR_CAPTION.fullmatch(lines[-1][1]):
                intro=lines[-2]
                matched=INCUMBENT.search(intro[1])
                actual=roster(sources,b)
                if matched and actual and actual[0]==int(matched[1]) and not re.search('截至|拟任|假设|预计|曾任',intro[1]):
                    rosters.append((actual[0],actual[1]|{sources.para(intro[0]),sources.para(lines[-1][0])}))
            lines=[]
        elif line:
            m=SIGNING.match(line)
            if related is not None and m and lines and BOARD_HEADING.fullmatch(lines[-1][1]):
                followup=[line[m.end():]]
                claims.append((b,int(m[1]),{sources.para(related),sources.para(lines[-1][0])},followup))
            elif followup is not None:
                followup.append(line)
            lines.append((b['index'],line))
    if len(charters)!=1 or len(rosters)!=1:
        return
    seats,charter_refs=next(iter(charters.items()))
    actual,roster_refs=rosters[0]
    for anchor,count,evidence,context in claims:
        if count==actual or confirmed_at_signing(context,count,sources.issuer):
            continue
        detail=(f'治理章节的实名名册列有在任董事{actual}人，公司章程规定董事会{seats}席。'
                '签署日实际在任人数待核实，本次报告期末应另按该时点名册及任免文件核对。')
        note=f'原稿关联方章节按签署日列示董事{count}人，'+detail
        old=anchor['text']
        new='原稿关联方披露称，'+old+detail
        emit(builder,sources,f"docx/p/{anchor['index']}",old,new,'historical_director_count_basis','签署日董事人数',
             note,evidence|roster_refs|charter_refs,BIND_PARA)


def bind(builder,blocks):
    from . import direct_governance_risk_history, direct_issuer_representative
    direct_issuer_representative.bind(builder,blocks)
    direct_governance_risk_history.bind(builder,blocks)
    sources=builder.facts.component_shares
    for collect in (guarantor,director_counts):
        try:
            collect(builder,sources,blocks)
        except AmbiguousNote:
            # Unsupported or merged destination cells cannot authorize a replacement.
            continue


def verifies(physical,stored,op,actual,original):
    from . import direct_governance_risk_history
    if not op:
        return False
    binding=BIND_CELL if physical['location'].startswith('docx/t/') else BIND_PARA
    if physical['reason']==direct_governance_risk_history.REASON:
        binding=direct_governance_risk_history.BINDING
    return (physical['kind']==stored['kind']==KIND and physical['id']==stored['id']==op['obligation_id']
            and physical['location']==stored['location']==op['location'] and op['kind']=='replace'
            and physical['old']==stored['old']==op['old']==original
            and physical['expected']==stored['expected']==op['new']==actual
            and all(physical[k]==stored.get(k) for k in ('row_label','gap_summary','disclosed_gap'))
            and set(physical['evidence'])==set(stored['evidence'])==set(op['evidence'])
            and op.get('host_authorized') is True and op.get('field_binding')==dict(kind=binding,old=original,new=actual))
