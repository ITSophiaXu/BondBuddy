"""Primary proposals for repeated whole facts outside mapped frozen targets.

The frozen request/source identities authorize proposals, never a self-verdict.
Raw-source review and normal dependency transactions decide every actual write.
"""
import copy,re
from collections import defaultdict,Counter
from decimal import Decimal,ROUND_HALF_UP
from .fact_identity import complete,identity_key,DIMENSIONS,UNKNOWN
from .identity_plan import matching_records
from .parsing import fields,layout_document,numeric_columns
from .primitives import decimal,display,semantic_text,scope
from .source_structure import caption_key
from .semantic_rules import REVIEW_RULES,STRUCTURE_RULES,VOCABULARY
from ..word_patch import q,Patcher,paragraph_text


def _whole(identity):
    rule=REVIEW_RULES['additional_occurrences']
    return (complete(identity) and identity['role'] in rule['roles'] and
            identity['level']=='account' and not identity['members'] and not identity['limits'] and identity['dimension']=='RMB')


def _update_request(record):
    value_type=record.get('value_type')
    # The existing schema classifies prose explicitly. A complete scalar
    # monetary cell already has its account-level measurement identity.
    if value_type is None and record.get('kind')=='cell':value_type='level'
    return record.get('action') in ('update','insert') and value_type in REVIEW_RULES['additional_occurrences']['value_types']


def _index(records):
    result=defaultdict(list)
    for record in records:
        if _whole(record.get('identity',{})):result[identity_key(record['identity'])].append(record)
    return result


def _possible_peer(peer,target):
    """Unknowns veto a possible match; they never authorize a proposal."""
    def normalized(value):return tuple(normalized(x) for x in value) if isinstance(value,(tuple,list)) else value
    def unknown(value):return value in (None,UNKNOWN) or isinstance(value,(tuple,list)) and any(unknown(x) for x in value)
    for name in DIMENSIONS:
        value=peer.get(name,UNKNOWN)
        if name=='start' and peer.get('measure')!='flow' and value is None:continue
        if not unknown(value) and normalized(value)!=normalized(target[name]):return False
    role=peer.get('role',UNKNOWN)
    return unknown(role) or role==target['role'] or {role,target['role']}==set(REVIEW_RULES['additional_occurrences']['roles'])


def _axis_known(table,parsed):
    axes={f.get('_row_label_col') for f in parsed};_,head=numeric_columns(table,default_scope=table.get('scope'),default_unit=table.get('unit'))
    if len(axes)!=1 or None in axes:return False
    axis=next(iter(axes));issuer=table.get('_identity_issuer');title=caption_key(table['title'],issuer)
    for row in table['rows'][:head]:
        for cell in row:
            if cell['col']<=axis<cell['col']+cell['span']:
                value=caption_key(cell['text'],issuer)
                if value not in ('',title) and not re.fullmatch(STRUCTURE_RULES['label_axis']['pattern'],value):return False
    return True


def _scope_known(table,field):
    declared=set();issuer=table.get('_identity_issuer')
    for node in field.get('header_path',()):
        value=semantic_text(node['text'],(issuer,))
        if re.search(VOCABULARY['named_entity']['pattern'],value):return False
        declared.update(label for label in VOCABULARY['reporting_scope_labels']['values'] if label in value)
    if len(declared)>1:return False
    if declared and scope(next(iter(declared)))!=field['scope']:return False
    if table.get('scope_evidence') in REVIEW_RULES['additional_occurrences']['scope_evidence']:
        return table.get('scope')==field['scope']
    return bool(declared)


def model_edited_cells(root,author):
    """Extra requests may repair model edits, not untouched original numbers.

    Capture lineage before any checker proposal. A tracked new row/cell or a
    numeric value changed by this author is necessary; another matching request
    elsewhere, a caption edit or a formatting change cannot supply authority.
    """
    from ..check import resolve_revisions
    changed=set()
    def selected(node,path):return any(n.get(q('author'))==author for n in node.findall(path))
    for table in root.find(q('body')):
        if table.tag!=q('tbl'):continue
        for row in table.findall(q('tr')):
            inserted=selected(row,q('trPr')+'/'+q('ins'))
            for cell in row.findall(q('tc')):
                if inserted or selected(cell,q('tcPr')+'/'+q('cellIns')):
                    changed.add(cell);continue
                if not any(n.get(q('author'))==author and n.tag in {q('ins'),q('del'),q('moveFrom'),q('moveTo')} for n in cell.iter()):continue
                try:old=resolve_revisions(copy.deepcopy(cell),False,author)
                except ValueError:continue
                current=decimal('\n'.join(paragraph_text(p) for p in cell.findall(q('p'))))
                previous=decimal('\n'.join(paragraph_text(p) for p in old.findall(q('p'))))
                if current is not None and current!=previous:changed.add(cell)
    return changed


def prepare(root,plan,author,proposed,model_edits):
    from .repair import try_replace
    from .auditing import select_tables,source_scope_conflicts
    rule=REVIEW_RULES['additional_occurrences'];issuer=plan.get('issuer_name');body=root.find(q('body'))
    demands=_index(r for r in plan.get('positions',()) if _update_request(r));sources=_index(plan.get('source_facts',()))
    if not demands:return []
    mapped={(r['target'].get('block'),r['target'].get('row'),r['target'].get('cell')) for r in proposed.get('positions',()) if r['kind']=='cell' and r.get('target')}
    inserted={n for item in proposed.get('_inserted_disclosures',()) for n in item['nodes']}
    origins={n:i for i,n in enumerate(n for n in body if n not in inserted)}
    unavailable=(any(re.search(rule['source_file_failure'],str(r)) for r in plan.get('unresolved',())) or
                 any(r.get('state')=='source_missing' for r in plan.get('source_value_states',())))
    states=defaultdict(list);peer_veto={}
    for record in plan.get('source_value_states',()):
        identity=record.get('identity')
        if identity and (record.get('state')!='known' or not complete(identity)):
            states[identity.get('account') or UNKNOWN].append(record)
    blocks=layout_document(body,issuer=issuer)
    matched,cache=select_tables(plan,blocks)
    blocked={matched[i]['block'] for i in source_scope_conflicts(plan,matched,cache) if matched.get(i) is not None}
    patcher=Patcher(root,True,author);entries=[]
    for table in blocks:
        if table['kind']!='t' or table['external'] or body[table['block']] in inserted:continue
        title=semantic_text(table['title'],(issuer,))
        if re.search(VOCABULARY['named_entity']['pattern'],title):continue
        if sum(label in title for label in VOCABULARY['reporting_scope_labels']['values'])>1:continue
        parsed=fields(table,default_scope=table.get('scope'),default_unit=table.get('unit'))
        if not _axis_known(table,parsed):continue
        for field in parsed:
            identity=field.get('identity',{});coordinate=(table['block'],field['row'],field['cell'])
            if coordinate in mapped or not _whole(identity) or decimal(field['text']) is None:continue
            if tuple(field.get('row_members') or ())!=(identity['account'],):continue
            if not matching_records(identity,demands):continue
            entry={'id':f"additional:{origins[body[table['block']]]}:{field['row']}:{field['cell']}",
                   '_original_block':origins[body[table['block']]],'row':field['row'],'cell':field['cell'],
                   'candidate_status':'pending','reason':'additional_source_unconfirmed','rule':rule['version']}
            entries.append(entry)
            cell=body[table['block']].findall(q('tr'))[field['row']].findall(q('tc'))[field['cell']]
            if cell not in model_edits:entry['reason']='additional_untouched_original_not_requested';continue
            if table['block'] in blocked:entry['reason']='additional_primary_population_veto';continue
            if not _scope_known(table,field):entry['reason']='additional_population_not_proven';continue
            if unavailable:entry['reason']='additional_source_inventory_incomplete';continue
            matches=matching_records(identity,sources)
            key=identity_key(identity)
            if key not in peer_veto:
                peers=(*states.get(identity['account'],()),*states.get(UNKNOWN,()))
                peer_veto[key]=any(_possible_peer(r['identity'],identity) for r in peers)
            if peer_veto[key] or any(r.get('identity_incomplete_peer') for r in matches):entry['reason']='additional_source_identity_or_state_incomplete';continue
            if not matches:continue
            quantum=max(Decimal(r.get('quantum','.01')) for r in matches)
            values={(Decimal(r['value'])/quantum).quantize(Decimal(1),rounding=ROUND_HALF_UP) for r in matches}
            literals={display(r['value'],field['unit'],field['precision']) for r in matches}
            if len(values)!=1 or len(literals)!=1:entry['reason']='additional_source_conflict';continue
            literal=next(iter(literals))
            if decimal(field['text'])==decimal(literal):entry.update(candidate_status='already_equal',reason='additional_primary_value_agrees');continue
            paragraphs=cell.findall(q('p'))
            if len(paragraphs)!=1 or not try_replace(paragraphs[0],field['text'],literal,patcher,author):entry['reason']='additional_revision_or_layout_ambiguous';continue
            entry.update(candidate_status='proposed',reason='additional_source_backed_proposal')
    return entries


def summarize(entries,root,independent,outcomes):
    """A proposal is diagnostic until its transaction and raw review succeed."""
    from ..direct_financial_transactions import outcome_at
    body=root.find(q('body'));result=[]
    by_location=defaultdict(list)
    for record in independent:
        if record['kind']=='cell':by_location[(record['block'],record['row'],record['cell'])].append(record)
    for entry in entries:
        item={k:v for k,v in entry.items() if not k.startswith('_')};item['block']=body.index(entry['_model_node'])
        state=outcome_at({'kind':'cell','target':item},outcomes,root)
        reviewed=by_location[(item['block'],item['row'],item['cell'])]
        if (item['candidate_status'] in ('proposed','already_equal') and state!='rolled_back' and
            (item['candidate_status']=='already_equal' or state=='committed') and reviewed and
            all(r['review']=='independently_verified' for r in reviewed)):
            item.update(status='committed' if item['candidate_status']=='proposed' else 'observed_correct',reason='additional_independently_verified')
        else:item.update(status='pending',reason='additional_independent_group_rolled_back' if state=='rolled_back' else item['reason'])
        result.append(item)
    return {'version':REVIEW_RULES['additional_occurrences']['version'],'scope':'existing_frozen_whole_account_requests_only',
            'counts':dict(Counter(r['status'] for r in result)),'positions':result}
