"""Describe B4 outcomes beside the existing repair loop without changing its decisions."""
from collections import Counter

from .period_terms import RELATIVE_TERMS, strip_years


class B4Diagnostics:
    def __init__(self):
        self.outcomes = {}

    def record(self, loc, state, why=None):
        self.outcomes[loc] = (state, why)

    def finish(self, originals, current, amount, inventory, i7_failed):
        states = {"model_changed": 0, "explicitized": 0, "unprocessed": 0,
                  "refused": Counter(), "excluded": Counter()}
        hits = []
        count = 0
        for loc, old in originals:
            terms = RELATIVE_TERMS.findall(old)
            if not terms or not amount.search(strip_years(old)):
                continue
            count += 1
            now = current(loc)
            state, why = self.outcomes.get(loc, ("unprocessed", "NOT_IN_INVENTORY" if loc not in inventory else "NOT_SELECTED"))
            if state in ("refused", "excluded"):
                states[state][why] += 1
            else:
                states[state] += 1
            if state in ("refused", "unprocessed", "explicitized"):
                for term in RELATIVE_TERMS.finditer(now):
                    hits.append({"loc": loc, "term": term[0], "state": state,
                                 "why": why or "RELATIVE_TERM_SLOT"})
        return {"candidates": count, "states": states}, {"ok": not i7_failed, "hits": hits}
