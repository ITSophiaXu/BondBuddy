"""Use the original amount column's printed thousands convention when an amount grows beyond 999."""
import re
from .direct_source_facts import amount,compact


def original_grouping(block,row,column,first,amount_columns,rendered,source):
    rows=block['rows']
    old=amount(rows[row][column])
    replacement=amount(rendered)
    if old is None or abs(old)>=1000 or replacement is None or abs(replacement)<1000 or ',' in compact(rendered):
        return rendered,[]
    # Distinct cells in the same amount column establish a convention that the
    # old short number cannot display. Printed other-period amounts may contradict it.
    peers=[]
    for r in range(first,len(rows)):
        if r==row or column>=len(rows[r]):
            continue
        sample=amount(rows[r][column])
        if sample is not None and abs(sample)>=1000:
            peers.append((r,column))
    if len(peers)<2:
        return rendered,[]
    for c in amount_columns:
        if c!=column and c<len(rows[row]):
            sample=amount(rows[row][c])
            if sample is not None and abs(sample)>=1000:
                peers.append((row,c))
    refs=[]
    for r,c in peers:
        physical=block['coords'][r][c]
        if physical is None or ',' not in compact(rows[r][c]):
            return rendered,[]
        refs.append(f'{source}#docx/t/{block["index"]}/{r}/{physical}')
    return re.sub(r'\d+',lambda m:format(int(m[0]),','),rendered,count=1),refs
