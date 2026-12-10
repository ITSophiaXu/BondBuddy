"""Primary source-only note account context from explicit heading ancestry."""
import re
from .primitives import account,compact,semantic_text,PRIMARY_ACCOUNTS,periods
from .source_structure import outline
from .semantic_rules import STRUCTURE_RULES,VOCABULARY,PERIOD_RULES


def source_note_contexts(layout,issuer):
    stack=[];pending=[];result={};rule=STRUCTURE_RULES['note_account_ancestry']
    for block in layout['blocks']:
        if block['kind']=='p':
            raw=block.get('text','');text=semantic_text(raw,(issuer,));rank=block.get('heading_rank')
            if rank is not None:
                while stack and stack[-1][0]>=rank:stack.pop()
                _,prefix=outline(raw,issuer);literal=compact(text[prefix:])
                canonical=account(literal)
                stack.append((rank,literal,canonical if canonical in PRIMARY_ACCOUNTS else None))
            if raw.strip():pending.append(text)
            continue
        if block['kind']!='t':continue
        names={entry[2] for entry in stack if entry[2]}
        foreign=any(re.search(rule['foreign_context'],entry[1]) or
                    entry[1] not in PERIOD_RULES['entity_role_aliases']['values'] and
                    re.fullmatch(PERIOD_RULES['entity_identifier']['pattern'],entry[1]) for entry in stack)
        if len(names)==1 and not foreign:
            parent=next(iter(names));index=max(i for i,entry in enumerate(stack) if entry[2]==parent)
            pieces=[parent,*[entry[1] for entry in stack[index+1:]]]
            for raw in pending[-1:]:
                value=compact(raw);dates=periods(raw);rest=raw
                for date in reversed(dates):rest=rest[:date['span'][0]]+rest[date['span'][1]:]
                if (re.fullmatch(STRUCTURE_RULES['continuation']['pattern'],value) or
                    re.match(VOCABULARY['caption_metadata']['publisher_field'],value) or
                    re.fullmatch(VOCABULARY['caption_metadata']['unit_field'],value) or
                    dates and re.fullmatch(PERIOD_RULES['source_report_context']['label'],compact(rest))):continue
                _,prefix=outline(raw,issuer);literal=compact(raw[prefix:])
                if literal and literal not in pieces:pieces.append(literal)
            result[block['block']]={'version':rule['version'],'account':parent,'perimeter_title':' '.join(pieces),
                'scope_claims':tuple(sorted({label for entry in stack for label in VOCABULARY['reporting_scope_labels']['values'] if label in entry[1]}))}
        pending=[]
    return result
