"""Independent veto for disturbing an already source-backed display equation.

This never selects or writes a replacement value. Exact original-source rows
and the versioned statement equations prove whether an existing displayed
residual is a legitimate aggregate rounding presentation. Point-value source
verification remains strict and is recomputed; no primary proposal is read.
"""
from collections import defaultdict
from decimal import Decimal,ROUND_HALF_UP
from .financial.semantic_rules import REVIEW_RULES


def groups(records):
    out=defaultdict(lambda:defaultdict(list))
    for r in records:
        k=r.get('key')
        if (r.get('kind')!='cell' or r.get('value') is None or r.get('source_state') or not k or
            k[3] or k[4]!='whole' or k[5]!='whole_account' or k[6] not in ('carrying','flow') or
            k[7]!='account' or k[8] or k[11]!='RMB' or not r.get('quantum') or r['quantum']<=0):continue
        context=(*k[:2],*k[4:])
        table=r.get('logical_table')
        out[(table if table is not None else r['block'],context)][k[2]].append(r)
    return out


def source_groups(batches):
    result=defaultdict(list)
    for records in batches:
        for (_,context),group in groups(records).items():result[context].append(group)
    return result


def _terms(group,names):
    return [group[name][0] for name in names] if group and all(len(group.get(name,()))==1 for name in names) else None


def preserves_display(old,new,blocks,reviewer,before_root=None):
    """True only means veto this otherwise strictly verified point rewrite.

    All untouched siblings already equal their strict source rounding. A raw
    original-source cohort closes its equation at its own precision. The
    existing exact displayed equation may therefore be a residual allocation
    of those independently rounded terms. Its propagated bound is calculated
    from the actual precisions; it is never a broader numeric tolerance.
    """
    if getattr(reviewer,'retention_original',None) is None:return False
    prior=groups(old);after=groups(new)
    for (table,context),group in prior.items():
        if not any(r['block'] in blocks for rows in group.values() for r in rows):continue
        for total,parts in REVIEW_RULES['statement_equations']['equations']:
            names=(total,*parts);a=_terms(group,names);b=_terms(after.get((table,context)),names)
            if not a or not b:continue
            original=[]
            for original_group in getattr(reviewer,'display_original_groups',{}).get(context,()):
                terms=_terms(original_group,names)
                if terms and all((r.get('unit'),r['quantum'])==(a[i].get('unit'),a[i]['quantum']) for i,r in enumerate(terms)):original.append(terms)
            # Locate the immutable representation by complete identities and
            # display metadata first; values are preservation proof, not a
            # location signal. Duplicated original cohorts stay unproved.
            if len(original)>1 and before_root is not None:
                # Shared financial identities can occur in two original report
                # presentations. Rejection-view structural lineage chooses the
                # original table; amounts never select among those originals.
                from .direct_financial_preservation import _original_tables
                origin=_original_tables(before_root,reviewer).get(table)
                original=[terms for terms in original if origin is not None and any(r['block']==origin for r in terms)]
            if len(original)!=1 or any(r['value']!=a[i]['value'] for i,r in enumerate(original[0])):continue
            if len({(r.get('unit'),r['quantum']) for r in (*a,*b)})!=1:continue
            if a[0]['value']!=sum(r['value'] for r in a[1:]):continue
            if b[0]['value']==sum(r['value'] for r in b[1:]):continue
            changed=[i for i,(before,trial) in enumerate(zip(a,b)) if before['value']!=trial['value']]
            if len(changed)!=1:continue
            # The proposed term still needs its unchanged strict source
            # verdict. A sibling's incomplete global identity is counterevidence
            # only: it cannot authorize disturbing an existing original sum.
            if any(r.get('derivation') for r in b):continue
            index=changed[0]
            if reviewer.verdict(b[index])!='independently_verified':continue
            for source in getattr(reviewer,'display_source_groups',{}).get(context,()):
                values=_terms(source,names)
                if not values or len({r.get('unit') for r in values})!=1:continue
                if any(trial['value']!=(source['value']/trial['quantum']).quantize(Decimal(1),rounding=ROUND_HALF_UP)*trial['quantum'] for trial,source in zip(b,values)):continue
                uncertainty=sum(r['quantum']/2 for r in values)
                if abs(values[0]['value']-sum(r['value'] for r in values[1:]))>uncertainty:continue
                propagated=sum(r['quantum']/2 for i,r in enumerate(a) if i!=index)+uncertainty
                if abs(a[index]['value']-values[index]['value'])>propagated:continue
                return True
    return False
