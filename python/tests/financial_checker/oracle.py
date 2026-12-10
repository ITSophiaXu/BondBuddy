"""Independent position scorer: no product imports or checker expectations."""
from collections import Counter
from decimal import Decimal, InvalidOperation
import re
import unicodedata
from .fixtures import TAG


def observed(root):
    ns = 'http://schemas.openxmlformats.org/wordprocessingml/2006/main'
    return {p.get(TAG): ''.join(n.text or '' for n in p.iter('{'+ns+'}t')
            if not any(a.tag in ('{'+ns+'}del', '{'+ns+'}moveFrom') for a in n.iterancestors()))
            for p in root.iter('{'+ns+'}p') if p.get(TAG)}


def score(original, result, answers):
    before, after = observed(original), observed(result)
    items = []
    for key, answer in answers.items():
        def equivalent(value):
            if value is None: return False
            left = unicodedata.normalize('NFKC', value)
            right = unicodedata.normalize('NFKC', answer['expected'])
            left = re.sub(r'(?<=\d),(?=\d{3}(?:\D|$))', '', left)
            right = re.sub(r'(?<=\d),(?=\d{3}(?:\D|$))', '', right)
            # Comma grouping is presentation, not a financial correction.
            if key.startswith('cell-'):
                try: return Decimal(left.replace(',', '')) == Decimal(right.replace(',', ''))
                except InvalidOperation: pass
            return left == right
        good_before = equivalent(before.get(key))
        good_after = equivalent(after.get(key))
        verdict = ('maintained_correct' if good_after else 'broken') if good_before else (
            'corrected' if good_after else 'maintained_wrong' if before.get(key) == after.get(key) else 'unresolved')
        items.append({'id': key, 'verdict': verdict, 'root': answer['root']})
    counts = Counter(p['verdict'] for p in items)
    return {'corrected': counts['corrected'], 'broken': counts['broken'],
            'unresolved': counts['unresolved']+counts['maintained_wrong'],
            'maintained_correct': counts['maintained_correct'], 'maintained_wrong': counts['maintained_wrong'],
            'total': len(items), 'positions': items}
