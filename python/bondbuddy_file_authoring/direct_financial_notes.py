"""Independent XML note ancestry. Never accepts primary contexts or identities."""
import re
from .word_patch import q,paragraph_text
from .financial.primitives import account,compact,semantic_text,PRIMARY_ACCOUNTS,periods
from .financial.semantic_rules import STRUCTURE_RULES,VOCABULARY,PERIOD_RULES


def source_note_contexts(root,issuer,origin):
    rule=STRUCTURE_RULES['note_account_ancestry'];active=[];between=[];result={}
    def literal(raw):
        value=compact(semantic_text(raw,(issuer,)))
        for pattern,_ in STRUCTURE_RULES['row_outline']['levels']:
            match=re.match(pattern,value)
            if match:return value[match.end():]
        return value
    def level(node,text):
        outline=node.find(q('pPr')+'/'+q('outlineLvl'));style=node.find(q('pPr')+'/'+q('pStyle'))
        if outline is not None:
            n=outline.get(q('val'),'')
            if n.isdigit() and int(n)<9:return int(n)+1
        if style is not None:
            match=re.fullmatch(r'(?:Heading|标题)([1-9])',style.get(q('val'),''),re.I)
            if match:return int(match[1])
        for pattern,rank in rule['heading_levels']:
            if re.match(pattern,compact(text)):return rank
        return None
    for physical,node in enumerate(root.find(q('body'))):
        if node.tag==q('p'):
            raw=paragraph_text(node);text=semantic_text(raw,(issuer,))
            rank=level(node,text) if compact(raw)!=compact(issuer) and '。' not in text else None
            if rank is not None:
                active=[entry for entry in active if entry[0]<rank]
                value=literal(raw);name=account(value)
                active.append((rank,value,name if name in PRIMARY_ACCOUNTS else None))
            if raw.strip():between.append(raw)
            continue
        if node.tag!=q('tbl'):continue
        accounts={entry[2] for entry in active if entry[2]}
        foreign=any(re.search(rule['foreign_context'],entry[1]) or
                    entry[1] not in PERIOD_RULES['entity_role_aliases']['values'] and
                    re.fullmatch(PERIOD_RULES['entity_identifier']['pattern'],entry[1]) for entry in active)
        if len(accounts)==1 and not foreign:
            name=next(iter(accounts));last=max(i for i,entry in enumerate(active) if entry[2]==name)
            path=[name,*[entry[1] for entry in active[last+1:]]]
            if between:
                text=semantic_text(between[-1],(issuer,));dates=periods(text);residual=text
                for date in reversed(dates):residual=residual[:date['span'][0]]+residual[date['span'][1]:]
                metadata=(re.fullmatch(STRUCTURE_RULES['continuation']['pattern'],compact(text)) or
                    re.match(VOCABULARY['caption_metadata']['publisher_field'],compact(text)) or
                    re.fullmatch(VOCABULARY['caption_metadata']['unit_field'],compact(text)) or
                    dates and re.fullmatch(PERIOD_RULES['source_report_context']['label'],compact(residual)))
                value=literal(text)
                if not metadata and value and value not in path:path.append(value)
            result[int(node.get(origin,str(physical)))]={'version':rule['version'],'account':name,'perimeter_title':' '.join(path),
                'scope_claims':tuple(sorted({label for entry in active for label in VOCABULARY['reporting_scope_labels']['values'] if label in entry[1]}))}
        between=[]
    return result
