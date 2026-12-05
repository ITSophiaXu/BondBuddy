"""Disclose the components of other income when the admitted rule distinguishes non-subsidy items."""
import re
from decimal import Decimal

from .direct_component_note import AmbiguousNote, require
from .direct_income_formulas import read_fact
from .direct_note_schedule_rollforward import actual_sources, header_basis_safe
from .direct_obligations_narrative import dated
from .direct_source_facts import UNIT_SCALE, amount, compact
from .direct_statement_schedules import note_members


ACCOUNT = '其他收益'
RULE = re.compile(r'其他收益(?:中)?(?:如|若)?(?:含有?|包括)非地方政府(?:补贴|补助)(?:的?项目)?[,、]?'
                  r'(?:应当|应|需)?(?:按|依据)附注明细(?:区分|列示|披露)')
SECTION = re.compile(r'^(?:(?:第[一二三四五六七八九十百\d]+[章节])|(?:[（(]?[一二三四五六七八九十\d]+[)）、.]))*'
                     r'(其他收益(?:构成|分析)|利润构成(?:分析)?|盈利(?:能力)?分析)$')
NUMBERED = re.compile(r'^(?:第[一二三四五六七八九十百\d]+[章节]|[（(]?[一二三四五六七八九十\d]+[)）、.])')
FEE = re.compile(r'(?:个税|个人所得税|(?:代扣代缴|代收代缴|代征)(?:税款|个税|个人所得税)?)?手续费(?:收入|返还)?')
CENTRAL_GRANT = re.compile(r'(?:中央政府|中央财政|财政部)(?:拨付的|拨付|专项|资金)?(?:政府)?(?:补助|补贴)(?:资金|款)?')
NON_GRANT = re.compile(r'非(?:地方)?政府(?:补助|补贴)(?:收入|收益|项目)?')
LABEL = re.compile(r'[\u3400-\u9fffA-Za-z0-9（）()· -]{1,60}')
MONEY = r'(?P<amount>[-−]?\d[\d,]*(?:\.\d+)?)(?P<unit>亿元|万元|千元|元)'


def analysis_bodies(blocks,issuer):
    chapter=None
    owners=[]
    heading_index=None
    for block in blocks:
        raw=block.get('text','')
        line=compact(raw).replace(issuer,'发行人')
        if not line or block.get('toc_entry'):
            continue
        heading=SECTION.fullmatch(line)
        if heading:
            chapter=heading[1]
            heading_index=block['index']
            continue
        if block.get('heading_level') is not None or NUMBERED.match(line) and '。' not in line:
            chapter=None
        if not chapter or (block.get('entity_section') or {}).get('name',issuer)!=issuer:
            continue
        if (not re.search('发行人|本公司|本集团',line) or '。' not in line
                or not header_basis_safe([[line]],'发行人','consolidated')
                or re.search('担保人|担保方|子公司|关联方',line)):
            continue
        owners.append((0 if chapter.startswith(ACCOUNT) else 1,block,heading_index))
    return [(body,heading) for _,body,heading in sorted(owners,key=lambda entry:entry[0])]


def existing_disclosure(text,issuer,end,total,components):
    from .direct_obligations_subsidy import matches_reported
    paragraph=compact(text).replace(issuer,'发行人')
    prefix=re.compile(r'(?:^|(?<=[。;]))'+re.escape(dated(end,'flow'))+
                      r',(?:发行人|本公司|本集团)合并(?:口径|利润表列示)?其他收益(?:为)?'+
                      MONEY+r'[。,](?:按同期附注分项列示,)?其中(?:包括|包含)?')
    def agrees(match,expected):
        observed=amount(match['amount'])
        return (observed is not None and (observed!=0 or expected==0)
                and matches_reported(match['amount'],str(expected),UNIT_SCALE[match['unit']]))
    parts=re.compile('(?P<label>'+'|'.join(re.escape(s) for s in sorted(components,key=len,reverse=True))+')(?:为)?'+MONEY)
    for match in prefix.finditer(paragraph):
        if not agrees(match,total):
            continue
        listing=re.split(r'[。;]',paragraph[match.end():],maxsplit=1)[0]
        seen=set()
        for component in re.split(r'、|,(?!\d)',listing):
            entry=parts.fullmatch(component)
            if not entry or entry['label'] in seen or not agrees(entry,components[entry['label']]):
                break
            seen.add(entry['label'])
        else:
            if seen==set(components):
                return True
    return False


def non_local_component(label):
    base,_,qualifier=label.partition('(')
    if qualifier:
        return qualifier.endswith(')') and bool(NON_GRANT.fullmatch(qualifier[:-1]))
    return bool(FEE.fullmatch(base) or CENTRAL_GRANT.fullmatch(base) or NON_GRANT.fullmatch(base))


def build(builder,blocks,scope,rules,trigger_refs):
    admitted=[r for r in rules if RULE.search(compact(r['text']))]
    days=builder.targets.get(scope,set())
    if not admitted or scope!='consolidated' or not days:
        return
    end=max(days)
    sources=builder.facts.component_shares
    refs=set(trigger_refs)
    cells={}
    try:
        total,_=read_fact(sources,ACCOUNT,scope,end,end,True,refs,topic='income')
        details,note_refs,_=note_members(sources,ACCOUNT,end,total,amount_refs=cells)
        require(note_refs and details)
        refs.update(note_refs)
        actual_sources(sources,refs)
        printed={label:value for label,value in details.items() if value is not None}
        require(all(LABEL.fullmatch(label) and label in cells and cells[label] for label in printed))
        require(all(value==value.quantize(Decimal('.01')) for value in [total,*printed.values()]))
        require(sum(printed.values())==total)
    except AmbiguousNote:
        return
    if not any(non_local_component(label) and value!=0 for label,value in printed.items()):
        return
    paragraphs=analysis_bodies(blocks,builder.facts.issuer)
    if not paragraphs:
        builder.limits.append(dict(source=admitted[0]['source'],reason='other_income_analysis_anchor_unidentified'))
        return
    anchor,heading=paragraphs[0]
    amounts={label:format(value,'f') for label,value in printed.items()}
    fields='、'.join(f'{label}{value:,.2f}元' for label,value in printed.items())
    statement=f'{dated(end,"flow")}，发行人合并利润表列示其他收益{total:,.2f}元'
    from .direct_note_period_limits import column_definition,independently_dated,source_columns
    columns=source_columns(sources,end)
    uncertain={f for label in printed for ref in cells[label] if (f:=columns.get(ref))
               and not independently_dated(builder.facts,f,end)}
    if uncertain:
        definitions='；'.join(sorted({column_definition(f) for f in uncertain}))
        names='、'.join(label for label in printed if any(columns.get(ref) in uncertain for ref in cells[label]))
        statement+=(f'。其他收益附注明细表列示{fields}。附注列明{definitions}。'
                    f'{names}的金额能否归入上述合并利润表期间，仍待核实。')
        refs.update(ref for f in uncertain for ref in f.refs)
    else:
        statement+=f'，其中{fields}。'
    base=builder.data['baseline_path']
    refs.update((f'{base}#docx/p/{heading}',f"{base}#docx/p/{anchor['index']}"))
    refs.update(r['source'] for r in admitted)
    evidence=sorted(refs)
    positions={label:list(cells[label]) for label in printed}
    extra=dict(components=amounts,amount_cells=positions)
    if uncertain:
        extra.update(disclosed_gap=True,gap_summary=statement)
    for block,existing_heading in paragraphs:
        matched=existing_disclosure(block['text'],builder.facts.issuer,end,total,printed)
        if statement in block['text'] or (matched and not uncertain):
            existing_refs=[*evidence,f"{base}#docx/p/{existing_heading}",f"{base}#docx/p/{block['index']}"]
            builder.add('unchanged','other_income_composition',f"docx/p/{block['index']}",block['text'],
                        'current_other_income_components_present',new=block['text'],refs=existing_refs,rules=admitted,
                        extra=extra)
            return
        if matched and uncertain:
            anchor=block
            evidence=sorted({*evidence,f"{base}#docx/p/{existing_heading}",f"{base}#docx/p/{block['index']}"})
    builder.add('ready','other_income_composition',f"docx/p/{anchor['index']}",anchor['text'],
                'admitted_rule_requires_other_income_components',op='insert_after',new=statement,refs=evidence,rules=admitted,
                extra=extra)


def verifies(physical,stored,op,actual,anchor,rendered_anchor,expected_anchor):
    if (anchor!=physical['old'] or any(physical.get(k)!=stored.get(k) for k in
                                      ('components','amount_cells','evidence','expected','disclosed_gap','gap_summary'))):
        return False
    if physical['status']=='unchanged':
        return not op and actual==anchor
    return (op and op['kind']=='insert_after' and op['location']==physical['location'] and op['old']==anchor
            and rendered_anchor==expected_anchor and actual==op['new']==physical['expected']
            and set(op['evidence'])==set(physical['evidence']))
