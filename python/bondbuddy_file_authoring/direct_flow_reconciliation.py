"""Retire supplemental claims already proved at their original Word field."""
import re

from . import direct_income_series as income
from .direct_financial_ratio_schedules import CASH
from .direct_narrative_series import agrees
from .direct_obligations_narrative import PRIMARY_TOPICS, disclosure_text
from .direct_source_facts import amount, compact


def income_covered(claim,phrase,fields):
    ratio=income.DIRECT_RATIO.fullmatch(claim['label'])
    label=income.canonical(ratio[1] if ratio else claim['label'])
    denominator=income.canonical(ratio[2]) if ratio else None
    return any(f.get('phrase')==phrase and (f['label'],f['denominator'],f['scope'],f['period'],f['unit'])==
               (label,denominator,claim['scope'],claim['period'],claim['unit'])
               and amount(claim['value'])==amount(f['span'][2]) for f in fields)


def generic_covered(entry,old,fields):
    # Growth and historical comparisons are independent disclosures even if their printed value coincides.
    if entry.get('comparison') or entry.get('measure') not in (None,'share'):
        return False
    unit=entry['display_unit']
    printed=compact(entry['precision_example'])
    # Generic slots can merge several occurrences. Only retire a slot tied to one physical printed amount.
    token=re.compile(r'(?<![\d.])'+re.escape(printed)+re.escape(unit)+r'(?![\d.])')
    if len(token.findall(compact(old)))!=1:
        return False
    for f in fields:
        if (f['label'],f['denominator'],f['scope'],f['period'],f['unit'],compact(f['printed']))!=(
                entry['label'],entry.get('denominator'),entry['scope'],entry['period'],unit,printed):
            continue
        if f.get('period_kind')=='point':
            if (entry['period_kind']=='point' and entry['topic']==f['topic'] and not entry.get('measure')
                    and entry.get('unit')==unit and entry.get('sources') and set(entry['sources'])<=f['sources']
                    and agrees(amount(entry['value']),f['span'][2])):
                return True
            continue
        if entry['period_kind']=='flow' and entry['topic']==f['topic'] and 'value' in entry:
            return agrees(amount(entry['value']),f['span'][2])
        if (f.get('note_parent')==entry['topic'] and entry['period_kind']=='flow' and
                entry.get('reason')=='current_field_unverified' and entry.get('measure') is None):
            return True
        # A summary's point header cannot turn the very same printed primary-statement cash flow into a balance.
        if (entry.get('reason')=='current_field_unverified' and entry['period_kind']=='point' and
                f['label'] in CASH and f['topic']=='cashflow' and entry['topic'] not in PRIMARY_TOPICS and
                entry.get('measure') is None):
            return True
    return False


def remove_duplicates(builder,loc,old,fields,local_items,consumed_deduction=None):
    replacements={}
    retired_gaps=set()
    for item in local_items:
        reason=item['reason']
        if item is consumed_deduction:
            new=''
        elif reason=='current_income_series':
            phrases=builder.facts.income_series_phrases[loc]
            claims=[c for c,p in zip(item['flow_series'],phrases) if not income_covered(c,p,fields)]
            if len(claims)==len(item['flow_series']):
                continue
            item['flow_series']=claims
            checks=item['fixed_year_comparisons']
            new=income.disclosure(claims,checks)
            builder.facts.income_series_witnesses[loc]=(old,new,claims,checks,item['documentary_gaps'],item['evidence'])
        elif reason=='current_facts_at_historical_anchor':
            bindings=[v for v in item['fact_bindings'] if not generic_covered(v,old,fields)]
            gaps=[v for v in item['documentary_gaps'] if not generic_covered(v,old,fields)]
            if (bindings,gaps)==(item['fact_bindings'],item['documentary_gaps']):
                continue
            retired_gaps.update((item['id'],v['label'],v['period'],v['topic']) for v in item['documentary_gaps'] if v not in gaps)
            item.update(fact_bindings=bindings,documentary_gaps=gaps)
            new=disclosure_text(bindings,gaps)
        else:
            continue
        replacements[item['id']]=new
        if new:
            item.update(expected=new,suggested_insert=new)
    if not replacements:
        return
    removed={key for key,value in replacements.items() if not value}
    builder.obligations[:]=[v for v in builder.obligations if v['id'] not in removed]
    builder.operations[:]=[op for op in builder.operations if op['obligation_id'] not in removed]
    for op in builder.operations:
        if op['obligation_id'] in replacements:
            op['new']=replacements[op['obligation_id']]
    builder.limits[:]=[g for g in builder.limits if g.get('obligation_id') not in removed and
                       (g.get('obligation_id'),g.get('label'),g.get('period'),g.get('topic')) not in retired_gaps]
    # An open review can refer to ready disclosures at the same anchor.
    for review in [*local_items,*(g for g in builder.groups if g['location']==loc)]:
        prepared=review.get('prepared_disclosures_at_anchor')
        if prepared:
            review['prepared_disclosures_at_anchor']=[dict(v,text=replacements.get(v['obligation_id'],v['text']))
                                                       for v in prepared if v['obligation_id'] not in removed]
