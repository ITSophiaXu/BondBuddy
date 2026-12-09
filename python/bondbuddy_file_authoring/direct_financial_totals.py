"""Independent lexical forms of formal balance-sheet aggregate headings.

The immutable forms carry no values, financial keys or primary proposals.
"""
from collections import defaultdict
from .financial.primitives import account
from .financial.semantic_rules import REVIEW_RULES,STATEMENT_ACCOUNTS


def _forms():
    rule=REVIEW_RULES['formal_total_citation'];claims=defaultdict(set)
    for heading in STATEMENT_ACCOUNTS[rule['statement_family']]:
        canonical=account(heading)
        for ending in rule['heading_endings']:
            if canonical.endswith(ending) and len(canonical)>len(ending):
                for noun in rule['nominal_endings']:claims[canonical[:-len(ending)]+noun].add(canonical)
    return tuple(sorted(((literal,next(iter(names))) for literal,names in claims.items() if len(names)==1),key=lambda x:(-len(x[0]),x)))


FORMAL_TOTAL_CITATIONS=_forms()
