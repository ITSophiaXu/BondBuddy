"""Raw column label geometry from mainline #1964; no financial approval."""
from .primitives import compact,periods,decimal,re
from .semantic_rules import COLUMN_GROUP_RULES,STRUCTURE_RULES
from .source_structure import identifier
LABEL_HEADER=re.compile(COLUMN_GROUP_RULES['label_pattern'])
AUX_HEADER=re.compile(COLUMN_GROUP_RULES['auxiliary_pattern'])

def label_header(text):
    value = re.sub(COLUMN_GROUP_RULES['unit_annotation'], "", compact(text))
    value = re.sub(COLUMN_GROUP_RULES['population_prefix'], "", value)
    return bool(LABEL_HEADER.fullmatch(value))

def label_regions(table, cols, header_count):
    """Partition using header roles, never the number/order of column groups.

    An unrecognised text column separating dated amounts is a boundary too,
    but is not an authenticated label. Its amounts remain explicitly unparsed.
    """
    if not cols:
        return []
    headers = table["rows"][:header_count]
    starts = {}
    for row in headers:
        for c in row:
            text = compact(c["text"])
            if label_header(text) and not any(c["col"] <= n < c["col"] + c["span"] for n in cols):
                starts[c["col"]] = c
    # Existing explicit entity axes retain their complete member identity.
    # Only one label axis is allowed here. Unknown values remain unbound.
    if len(starts)==1:
        axis=next(iter(starts))
        prefix=[c for row in headers for c in row if c['col']<axis and compact(c['text'])]
        entities={c['col'] for c in prefix if re.fullmatch(STRUCTURE_RULES['entity_axis']['pattern'],compact(c['text']))}
        known=entities and all(c['col'] in entities or re.fullmatch(COLUMN_GROUP_RULES['sequence_prefix'],compact(c['text'])) for c in prefix)
        rows=[row for row in table['rows'][header_count:] if any(c['col']==axis and compact(c['text']) for c in row)]
        if known and rows and all(all(any(c['col']==col and identifier(c['text']) for c in row) for col in entities) for row in rows):
            return []  # Original member-aware reader; no whole-account claim.
    # Preserve the established single-label format, including an empty corner.
    first = min((c["col"] for row in table["rows"] for c in row), default=0)
    if not starts:
        starts[first] = None
    for row in headers:
        for c in row:
            n = c["col"]; text = compact(c["text"])
            if n in starts or n in cols or not text or periods(text) or AUX_HEADER.fullmatch(text):
                continue
            # A merged super-header describes columns below; it is not a label.
            if c["span"] > 1 or not any(k > n for k in cols):
                continue
            if any(any(x["col"] == n and compact(x["text"]) and decimal(x["text"]) is None
                       for x in r) for r in table["rows"][header_count:]):
                starts.setdefault(n, False)
    # Member/detail columns before the first amount also need their own identity.
    # Header-less secondary labels cannot borrow the first label's account.
    auxiliary = {c["col"] for row in headers for c in row if AUX_HEADER.fullmatch(compact(c["text"]))}
    for row in table["rows"][header_count:]:
        for c in row:
            n = c["col"]
            if n in starts or n in cols or n in auxiliary or not re.search(r"[\u4e00-\u9fffA-Za-z]", compact(c["text"])) or decimal(c["text"]) is not None:
                continue
            if n > min(starts) and any(k >= n + c["span"] for k in cols):
                starts[n] = False
    # One explicit label can own independently recognised amount columns on
    # either side. An additional text/member axis defeats this ownership proof.
    if len(starts)==1 and next(iter(starts.values())) not in (None,False):
        axis,header=next(iter(starts.items()))
        auxiliary_cols=auxiliary|{c['col'] for row in headers for c in row if re.fullmatch(COLUMN_GROUP_RULES['sequence_prefix'],compact(c['text']))}
        known_headers=all(not compact(c['text']) or c['col']==axis or c['col'] in auxiliary_cols or
                          all(n in cols for n in range(c['col'],c['col']+c['span']))
                          for row in headers for c in row)
        known_rows=all(not compact(c['text']) or c['col']==axis or c['col'] in cols or c['col'] in auxiliary_cols
                       for row in table['rows'][header_count:] for c in row)
        if min(cols)<axis and known_headers and known_rows:
            width=max((c['col']+c['span'] for row in table['rows'] for c in row),default=0)
            return [(first,width,header)]
    first_label = min((n for n, h in starts.items() if h is not False), default=first)
    if first_label > first:
        prefix = [c for row in headers for c in row if c["col"] < first_label and compact(c["text"])]
        if any(not re.fullmatch(COLUMN_GROUP_RULES['sequence_prefix'], compact(c["text"])) for c in prefix):
            starts = dict.fromkeys(starts, False)  # Unbound entity/member prefix.
    bounds = sorted(starts)
    width = max((c["col"] + c["span"] for row in table["rows"] for c in row), default=0)
    return [(lo, hi, starts[lo]) for lo, hi in zip(bounds, bounds[1:] + [width])
            if any(lo <= n < hi for n in cols)]
