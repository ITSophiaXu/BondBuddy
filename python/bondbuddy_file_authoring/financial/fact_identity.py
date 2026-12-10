"""Explicit, evidence-derived identity. Unknown dimensions are never wildcards."""
import copy
import hashlib
import json
import re
from .primitives import compact, account, periods, PRIMARY_ACCOUNTS, FLOW, RATIOS,semantic_text,entity_literal
from .semantic_rules import MEASURES, LIMITS, ROLE_EQUIVALENCE, VOCABULARY, STRUCTURE_RULES, PERIOD_RULES, VERSION as RULE_VERSION
from .source_structure import identifier,outline

UNKNOWN = 'unknown'
DIMENSIONS = ('entity','scope','account','members','perimeter','measure','level','limits','start','end','dimension')


def declared_entity(texts,expected=None):
    """Return (entity, declaration-present); ambiguity cannot inherit an owner."""
    normalized=[entity_literal(text) for text in texts if text]
    claims={entity_literal(match[1]) for text in normalized for match in re.finditer(VOCABULARY['publisher_declaration']['pattern'],text)}
    if claims:return (next(iter(claims)) if len(claims)==1 else UNKNOWN),True
    expected=entity_literal(expected)
    if expected:
        for text in normalized:
            if text==expected:return expected,True
            if not text.startswith(expected):continue
            tail=text[len(expected):]
            for date in reversed(periods(tail)):
                lo,hi=date['span'];tail=tail[:lo]+tail[hi:]
            if re.search(VOCABULARY['report_title']['pattern'],tail):
                tail=re.sub(VOCABULARY['report_title']['pattern'],'',tail)
                if not re.sub(r'[^\w\u4e00-\u9fff]','',tail):return expected,True
    return UNKNOWN,False


def note_perimeter(title,issuer=UNKNOWN):
    value=compact(title)
    if issuer and issuer!=UNKNOWN:value=value.replace(compact(issuer),'')
    for date in reversed(periods(value)):
        lo,hi=date['span'];value=value[:lo]+value[hi:]
    for key in ('caption_number','caption_owner','caption_unit','caption_structure'):
        value=re.sub(VOCABULARY[key]['pattern'],'',value)
    return re.sub(r'[^\w\u4e00-\u9fff]','',value) or UNKNOWN


def unknown_column_member(header,field,issuer):
    value=compact(header)
    if issuer and issuer!=UNKNOWN:value=value.replace(compact(issuer),'')
    for date in reversed(periods(value)):
        lo,hi=date['span'];value=value[:lo]+value[hi:]
    for _,pattern,_,_ in (*MEASURES,*LIMITS):value=re.sub(pattern,'',value)
    for key in ('caption_owner','caption_unit','header_context'):
        value=re.sub(VOCABULARY[key]['pattern'],'',value)
    if field.get('concept'):value=re.sub(VOCABULARY['flow_component']['pattern'],'',value)
    return bool(re.sub(r'[^\w\u4e00-\u9fff]','',value))


def statement_item_account(table,field,issuer=UNKNOWN):
    """Primary-only lexical statement-row evidence, including incomplete rows."""
    issuer=table.get('_identity_issuer',issuer)
    title=compact(semantic_text(table.get('title',''),(issuer,)))
    raw=field.get('label','');label=compact(raw);literal=account(label)
    rule=ROLE_EQUIVALENCE['statement_item_namespace'];family=table.get('family','')
    _,prefix=outline(raw,issuer);unprefixed=compact(entity_literal(raw)[prefix:])
    if (family in rule['families'] and field.get('account') in (literal,family+'/'+literal) and
        literal not in rule['non_items'] and not identifier(raw) and
        not re.search(VOCABULARY['named_entity']['pattern'],label) and
        not unprefixed.startswith(VOCABULARY['subset_prefix']['value']) and not field.get('row_entity_members') and
        len(field.get('row_members') or ())<=1 and not re.search(rule['metadata'],literal) and
        not re.search(rule['unconfirmed_label'],label) and
        not re.search(rule['blocked_title'],title)):
        return literal
    return None


def qualified_statement_account(table,field,issuer=UNKNOWN):
    """Primary-only classification; preserve every observed parent as membership."""
    path=field.get('row_members') or ()
    if len(path)<=1 or field.get('row_entity_members') or field.get('row_path_plain') is not True:return None
    literal=statement_item_account(table,{**field,'row_members':None},issuer)
    if literal is None or account(path[-1])!=literal:return None
    vocabulary=ROLE_EQUIVALENCE['statement_item_namespace']
    for part in path:
        if (part in vocabulary['non_items'] or identifier(part) or re.search(VOCABULARY['named_entity']['pattern'],part) or
            re.search(vocabulary['metadata'],part) or re.search(vocabulary['unconfirmed_label'],part)):return None
    title=semantic_text(table.get('title',''),(table.get('_identity_issuer',issuer),))
    families=[name for name,pattern in ROLE_EQUIVALENCE['qualified_statement_path']['families'] if re.search(pattern,title)]
    return literal if families==[table.get('family')] else None


def make_identity(table, field, header='', issuer=UNKNOWN):
    issuer=entity_literal(table.get('_identity_issuer',issuer)) or UNKNOWN
    title=compact(semantic_text(table.get('title',''),(issuer,)));label=compact(field.get('label',''))
    a=field.get('account',UNKNOWN);parts=a.split('/')
    family=table.get('family','')
    base=next((x for x in parts if x in PRIMARY_ACCOUNTS),None)
    qualified=False
    if base is None:base=statement_item_account(table,field,issuer)
    if base is None:
        base=qualified_statement_account(table,field,issuer);qualified=base is not None
    if base is None:
        names=[x for x in PRIMARY_ACCOUNTS if x in title and not any(x!=y and x in y and y in title for y in PRIMARY_ACCOUNTS)]
        base=names[0] if len(names)==1 else UNKNOWN
    family=table.get('family','')
    role='supplement' if re.search(VOCABULARY['supplement_caption']['pattern'],title) else 'statement' if family in ('balance','income','cash') else 'analysis' if (
        family in ('metrics','solvency','noncurrent_composition') or re.search(VOCABULARY['analysis_caption']['pattern'],title)) else 'note'
    if (role=='note' and table.get('_target_analysis') and base!=UNKNOWN and account(label)==base and
        not re.search(ROLE_EQUIVALENCE['analysis_named_account']['blocked_caption'],title)):
        role='analysis'
    header=semantic_text(header,(issuer,))
    named_label=(identifier(field.get('label','')) or bool(re.search(VOCABULARY['named_entity']['pattern'],label))) and account(label) not in PRIMARY_ACCOUNTS
    semantic_label='' if named_label else semantic_text(label,(issuer,))
    evidence=compact(header+' '+semantic_label+' '+title)
    # More specific column/row evidence outranks table-level language.
    measure=UNKNOWN
    note_context=table.get('_source_note_account_context') or {};perimeter_title=title
    if (base==UNKNOWN and role=='note' and note_context.get('version')==STRUCTURE_RULES['note_account_ancestry']['version'] and
        note_context.get('account') in PRIMARY_ACCOUNTS):
        declared={label for label in VOCABULARY['reporting_scope_labels']['values'] if label in header+title+note_context.get('perimeter_title','')+' '.join(note_context.get('scope_claims',()))}
        if len(declared)==1 and field.get('scope')==('parent' if '母公司' in declared else 'consolidated'):
            base=note_context['account'];perimeter_title=note_context['perimeter_title']
    for text in (header,semantic_label,base if named_label else a,title):
        hits={name for name,pattern,_,_ in MEASURES if re.search(pattern,compact(semantic_text(text,(issuer,))))}
        if hits:
            measure=next(iter(hits)) if len(hits)==1 else UNKNOWN
            break
    dimension='ratio' if field.get('unit') in ('%','倍') else 'RMB' if field.get('unit') in ('元','万元','亿元') else UNKNOWN
    if role=='statement' and family=='balance' and measure=='gross' and not re.search(VOCABULARY['explicit_gross']['pattern'],evidence):
        measure='carrying'
    if measure==UNKNOWN and base!=UNKNOWN and role in ('statement','analysis'):
        measure='flow' if base in FLOW or family in ('income','cash') else 'carrying'
    if dimension=='ratio':measure='ratio'
    limits=tuple(sorted({name for name,pattern,_,_ in LIMITS if re.search(pattern,evidence)}))
    opening_basis=PERIOD_RULES['calendar_opening_point']['observation_basis']
    if field.get('observation_basis')==opening_basis:limits=tuple(sorted({*limits,opening_basis}))
    if re.search(VOCABULARY['unresolved_exclusion']['pattern'],evidence) and 'excluded_special' not in limits:
        limits=tuple(sorted((*limits,UNKNOWN)))
    if label.startswith(VOCABULARY['subset_prefix']['value']):level='subset'
    elif VOCABULARY['subtotal_token']['value'] in label:level='subtotal'
    elif label in VOCABULARY['total_labels']['values']:level='table_total'
    elif base!=UNKNOWN and account(label)==base:level='account'
    else:level='member'
    if named_label and not re.match(r'^其中[:：]',label):level='member'
    if qualified:level='member'
    if role=='statement' and level=='account':members=()
    elif level=='account':members=()
    elif base!=UNKNOWN:
        members=tuple(parts[parts.index(base)+1:]) if base in parts else (account(label),)
    else:members=(UNKNOWN,)
    if field.get('row_entity_members'):
        level='member'
        members=tuple(x for x in field.get('row_members',()) if x!=base)
    if level=='subset' and not members:members=(UNKNOWN,)
    if field.get('row_members') and level in ('member','subset','subtotal','table_total'):
        members=tuple(field['row_members'])
        if members and members[0]==base and not qualified:members=members[1:]
        if field.get('row_entity_members'):
            entities=tuple(field['row_entity_members'])
            members=(*entities,*(x for x in members[len(entities):] if x!=base))
    if qualified:members=(ROLE_EQUIVALENCE['qualified_statement_path']['namespace'],family,*members)
    if field.get('column_members') is not None:
        members=(*members,*(('column',*field['column_members']) if field['column_members'] else ()))
    elif unknown_column_member(header,field,issuer):members=(*members,UNKNOWN)
    # Named-member rows are kept distinct even before richer row parsing lands.
    entity=issuer
    if named_label:
        named=field['row_members'][-1] if field.get('row_members') else entity_literal(field.get('label',''))
        if not field.get('row_members'):members=(named,UNKNOWN) if UNKNOWN in members else (named,)
    start=field.get('start')
    if measure=='flow' and not start and field.get('period') and not field.get('observation_basis'):start=field['period'][:4]+'-01-01'
    perimeter='whole_account'
    if role in ('note','supplement'):
        perimeter=note_perimeter(perimeter_title,issuer)
    return {'version':RULE_VERSION,'entity':entity or UNKNOWN,'role':role,'scope':field.get('scope') or UNKNOWN,
            'subject_kind':'member' if field.get('row_entity_members') else 'issuer',
            'member_subject':field['row_entity_members'][-1] if field.get('row_entity_members') else named if named_label else None,
            'account':base,'members':members,'measure':measure,'level':level,'limits':limits,
            'perimeter':perimeter,
            'perimeter_raw':perimeter_title if role in ('note','supplement') else None,
            'start':start if measure=='flow' else None,'end':field.get('period') or UNKNOWN,
            'dimension':dimension,'unit':field.get('unit') or UNKNOWN,'precision':field.get('precision',UNKNOWN)}


def complete(identity):
    def unknown(value):
        return value==UNKNOWN or isinstance(value,(tuple,list)) and any(unknown(x) for x in value)
    return (identity.get('version')==RULE_VERSION and identity.get('role',UNKNOWN)!=UNKNOWN and
            (identity.get('measure')!='flow' or bool(identity.get('start'))) and
            all(not unknown(identity.get(key,UNKNOWN)) for key in (*DIMENSIONS,'unit','precision')))


def identity_key(identity,period=True):
    data={k:identity.get(k,UNKNOWN) for k in DIMENSIONS if period or k not in ('start','end')}
    data['role']=identity.get('role',UNKNOWN)
    return json.dumps(data,ensure_ascii=False,sort_keys=True,separators=(',',':'))


def identity_token(identity):
    return hashlib.sha256(identity_key(identity,False).encode('utf-8')).hexdigest()[:12]


def compatible(target,source):
    if not complete(target) or not complete(source):return False
    normalize=lambda value:tuple(value) if isinstance(value,(tuple,list)) else value
    if any(normalize(target[k])!=normalize(source[k]) for k in DIMENSIONS):return False
    if ((target['unit'],target['precision'])!=(source['unit'],source['precision']) and
        'currency_conversion' not in ROLE_EQUIVALENCE):return False
    if target['role']==source['role']:return True
    # Explicit, versioned equivalence only for unqualified whole-account lines.
    return ({target['role'],source['role']}=={'statement','analysis'} and target['level']=='account'
            and not target['members'] and not target['limits'] and 'statement_to_analysis' in ROLE_EQUIVALENCE)


def with_entity(identity,issuer):
    issuer=entity_literal(issuer) or UNKNOWN
    result=copy.deepcopy(identity)
    if result.get('entity') in (None,UNKNOWN):result['entity']=issuer or UNKNOWN
    if issuer and result.get('role') in ('note','supplement') and result.get('perimeter'):
        result['perimeter']=note_perimeter(result.get('perimeter_raw',result['perimeter']),issuer)
    return result
