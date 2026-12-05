"""Date a retained historical series when its glossary advances and a separate current fact is known."""
import re
from collections import defaultdict

from .direct_narrative_series import NON_STATUTORY, OTHER_COMPANY
from .direct_obligations_narrative import CLAUSES, CONDITIONAL, SCOPE, THIRD_PARTY, dated
from .direct_payable_components import ACCOUNT as PAYABLE
from .direct_rolling_disclosures import HISTORICAL, SCENARIO, SHARE, WINDOW, account_names, print_series, prior_reporting_basis
from .direct_source_facts import FOREIGN, UNIT_SCALE, compact, periods, scopes


def original_windows(items):
    windows = defaultdict(dict)
    for item in items:
        if item['reason'] != 'verified_reporting_window_definition':
            continue
        old = [(day,kind) for day,kind,_ in periods(item['old'])]
        new = [(day,kind) for day,kind,_ in periods(item['expected'])]
        if len(old) != len(new) or len(old) < 2:
            continue
        changes = [(a,b) for a,b in zip(old,new) if a != b]
        if len(changes) != 1:
            continue
        (before,kind),(end,new_kind) = changes[0]
        if kind != new_kind or before != max(day for day,_ in old) or before >= end:
            continue
        key = (tuple(old),before,end,kind)
        windows[item['verified_definition']].setdefault(key,set()).update(item['evidence'])
    return {term:next(iter(entries.items())) for term,entries in windows.items() if len(entries)==1}


def retained_claim(sentence, issuer):
    term = WINDOW.match(sentence)
    if not term:
        return None
    fields = list(CLAUSES.finditer(sentence[term.end():].lstrip(',')))
    if not 1 <= len(fields) <= 2:
        return None
    amount = print_series(fields[0][0].replace(issuer,'发行人'))
    if not amount or not amount[0].startswith(('发行人','本公司','本集团')) or any(v[1] not in UNIT_SCALE for v in amount[1]):
        return None
    labels = account_names(amount[0])
    if not labels:
        return None
    dependent = ''
    if len(fields)==2:
        rate = print_series(fields[1][0])
        if (not rate or len(rate[1]) != len(amount[1]) or not all(v[1]=='%' for v in rate[1])
                or not (SHARE.fullmatch(rate[0]) or rate[0]=='毛利率')):
            return None
        dependent = rate[0]
    return term[0],labels[0],dependent,len(amount[1])


def zero_margin(sources, label, scope, before, end):
    """Use only the current operating-row records, independently of historical blank/dash conventions."""
    from .direct_note_period_limits import segment_fields
    stem = re.sub(r'毛利润?$','',label)
    if not stem or stem == label or not scope:
        return None
    fields = {'收入':stem+'收入','毛利润':label}
    records = [r for r in getattr(sources,'segment_disclosure_records',())
               if r['field'] in fields and fields[r['field']] in r['aliases'] and r['issuer']==sources.issuer
               and (r['scope'],r['kind'],r['before'],r['end'])==(scope,'flow',before,end)]
    if len({(r['path'],r['source_identity']) for r in records}) != 1:
        return None
    income = [r for r in records if r['field']=='收入']
    if not income or any(r['current']['value'] != 0 or segment_fields(sources,r) for r in income):
        return None
    profit = [r for r in records if r['field']=='毛利润']
    profit_text = ''
    cited = list(income)
    if profit and all(r['current']['value'] is not None and not segment_fields(sources,r) for r in profit):
        amounts = {r['current']['value']*UNIT_SCALE[r['current']['unit']] for r in profit}
        if len(amounts)==1:
            value, = amounts
            profit_text = f'毛利润为{value:,.2f}元，'
            cited.extend(profit)
    text = f'{dated(end,"flow")}，{SCOPE[scope]}{stem}营业收入为零，{profit_text}毛利率不适用。'
    return text,{ref for r in cited for ref in r['current']['refs']}


def current_amount(items, label, scope, before, end, kind):
    refs = set()
    for item in items:
        for field in item.get('documentary_gaps',()):
            if (field.get('reason')=='note_calendar_unverified' and field['label']==label and
                    (field['period'],field['period_kind'])==(end,kind) and scope in (None,field['scope'])):
                refs.update(field['evidence'])
        for field in item.get('fact_bindings',()):
            if (not field.get('measure') and (field['label'],field['period'],field['period_kind'])==(label,end,kind)
                    and scope in (None,field['scope'])):
                refs.update(item['evidence'])
        component = item.get('payable_component',{})
        if (label==PAYABLE and scope in (None,'consolidated') and kind=='point'
                and (component.get('before'),component.get('period'))==(before,end)):
            refs.update(item['evidence'])
    return refs


def bind(builder, blocks):
    sources = builder.facts.component_shares
    windows = original_windows(builder.obligations)
    if not windows:
        return
    by_id = {i['id']:i for i in builder.obligations if 'id' in i}
    inserts = defaultdict(list)
    projected = {}
    for op in builder.operations:
        if op['kind']=='insert_after':
            inserts[op['location']].append(by_id[op['obligation_id']])
        elif op['kind']=='replace':
            projected[op['location']] = op['new']
    for block in blocks:
        old = block.get('text','')
        if (not WINDOW.search(old) or not any(marker in old for marker in ('分别','依次'))
                or (block.get('entity_section') or {}).get('name',sources.issuer)!=sources.issuer or block.get('toc_entry')):
            continue
        location = f'docx/p/{block["index"]}'
        current = compact(projected.get(location,old))
        local,scenario = prior_reporting_basis(sources,block['index'])
        if scenario or local and local[0]:
            continue
        normalized = compact(old).replace(sources.issuer,'发行人')
        if any(c in normalized for c in '“”「」『』"') or HISTORICAL.search(normalized) or SCENARIO.search(normalized):
            continue
        paragraph_scopes = scopes(normalized)
        qualified = set()
        sentences=re.split(r'[。；;！？!?]',compact(old))
        for position,sentence in enumerate(sentences):
            if not sentence or sentence not in current:
                continue
            text = sentence.replace(sources.issuer,'发行人')
            if any(pattern.search(text) for pattern in (THIRD_PARTY,OTHER_COMPANY,CONDITIONAL,NON_STATUTORY,FOREIGN)):
                continue
            claim = retained_claim(sentence,sources.issuer)
            if not claim or claim[0] not in windows:
                continue
            term,label,dependent,count = claim
            (days,before,end,kind),definition = windows[term]
            if count!=len(days):
                continue
            marked = scopes(text) or paragraph_scopes
            if len(marked)>1:
                continue
            document = getattr(builder,'document_scope',None) or {}
            scope = next(iter(marked),None) or (local and local[1]) or document.get('scope') or ('consolidated' if sources.scope_refs else None)
            if scope and builder.pairs.get((scope,before))!=end:
                continue
            evidence = current_amount(inserts[location],label,scope,before,end,kind)
            extra = ''
            if dependent=='毛利率' and kind=='flow':
                margin = zero_margin(sources,label,scope,before,end)
                if margin:
                    extra,margin_refs = margin
                    evidence.update(margin_refs)
            if not evidence:
                continue
            fields = label+('及其毛利率' if dependent=='毛利率' else '及其占比' if dependent else '')
            key = fields+'@'+before
            if key in qualified:
                continue
            qualified.add(key)
            previous_sentence=sentences[position-1] if position else ''
            composition=bool(previous_sentence and previous_sentence in current and
                             re.match(rf'报告期内,?(?:发行人|本公司|本集团)的?{re.escape(label)}(?:的构成)?主要(?:为|是|包括|由)',
                                      previous_sentence.replace(sources.issuer,'发行人')))
            description='各期数据及其主要构成' if composition else '各期数据'
            note = f'原段所列{fields}的{description}沿用截至{dated(before,"point")}的原报告期。'+extra
            refs = {sources.para(block['index']),*definition,*evidence,*sources.scope_refs}
            if local:
                refs.add(local[2])
            if document.get('source'):
                refs.add(document['source'])
            builder.add('ready','retained_reporting_series',location,old,'original_period_of_retained_series',
                        refs=sorted(refs),new=note,op='insert_after',extra=dict(row_label=key,period=end))
