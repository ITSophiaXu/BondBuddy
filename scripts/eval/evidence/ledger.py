"""Occurrence-level validation and deterministic sampling for evidence ledgers."""
import hashlib
from collections import defaultdict


def check_denominator(expected, actual):
    ids = [row['item_id'] for row in expected]
    if ids != [row['item_id'] for row in actual]:
        raise ValueError('Evidence rows do not match the ordered source denominator')


def stratified_sample(rows, seed, size=20):
    groups = defaultdict(list)
    for row in rows:
        digest = hashlib.sha256(f"{seed}/{row['row_number']}".encode()).digest()
        groups[(row.get('kind', ''), row['class'])].append((digest, row))
    for group in groups.values():
        group.sort(key=lambda pair: pair[0])
    result = []
    while len(result) < min(size, len(rows)):
        for key in sorted(groups):
            if groups[key]:
                result.append(groups[key].pop()[1])
                if len(result) == min(size, len(rows)):
                    break
    return result
