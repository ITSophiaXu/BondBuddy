"""One entry point for deterministic text edits, with Word structure and style checks."""
from lxml import etree
from .host_actions import mode
from .word_patch import PatchError, leaves, paragraph_text, paragraphs, q, text_diff


OPAQUE = {q(n) for n in ("fldSimple", "fldChar", "instrText", "hyperlink", "sdt", "txbxContent","smartTag","customXml",
                         "drawing", "pict", "object", "footnoteReference", "endnoteReference", "commentReference",
                         "bookmarkStart", "bookmarkEnd", "commentRangeStart", "commentRangeEnd",
                         "ins", "del", "moveFrom", "moveTo", "cellIns", "cellDel", "cellMerge",
                         "pPrChange", "rPrChange", "tcPrChange", "permStart", "permEnd")}


def field_paragraphs(body):
    """Complex fields and range markers can start in a different paragraph."""
    blocked, ranges = set(), set()
    fields = 0
    starts = {q(n+"Start"):n for n in ("bookmark","commentRange","perm")}
    ends = {q(n+"End"):n for n in ("bookmark","commentRange","perm")}
    for node in body.iter():
        if node.tag == q("p") and (fields or ranges):
            blocked.add(node)
        if node.tag not in starts and node.tag not in ends and node.tag != q("fldChar"):
            continue
        p = next(node.iterancestors(q("p")),None)
        if p is not None:
            blocked.add(p)
        # A long bookmark around several pages protects its anchors. Editing
        # plain runs in another paragraph preserves both anchors and their ID.
        if node.tag in {q("bookmarkStart"),q("bookmarkEnd")}:
            continue
        if node.tag in starts:
            ranges.add((starts[node.tag],node.get(q("id"))))
        elif node.tag in ends:
            ranges.discard((ends[node.tag],node.get(q("id"))))
        else:
            kind = node.get(q("fldCharType"))
            if kind == "begin": fields += 1
            elif kind == "end": fields = max(0,fields-1)
    return blocked


def writable(node, fields=(), old=None, new=None):
    if node.tag == q("tc"):
        row_props=node.getparent().find(q("trPr"))
        if row_props is not None and any(x.tag in {q("del"),q("ins"),q("trPrChange")} for x in row_props):
            return "REVISED_ROW"
        if node.find(".//" + q("tbl")) is not None:
            return "NESTED_TABLE"
        merge = node.find(q("tcPr") + "/" + q("vMerge"))
        if merge is not None and merge.get(q("val"), "continue") == "continue":
            return "VMERGE_CONTINUATION"
    ps = paragraphs(node)
    if len(ps) != 1:
        return "MULTI_PARAGRAPH"
    p = ps[0]
    if p in fields or any(x.tag in OPAQUE for x in p.iterancestors()) or any(x.tag in OPAQUE for x in node.iter()):
        return "PROTECTED_CONTENT"
    if any(c.tag not in {q("r"), q("pPr"), q("proofErr")} for c in p):
        return "PROTECTED_CONTENT"
    edits=[p.findall(q("r"))]
    if old is not None and new is not None and old!=new:
        if paragraph_text(p)!=old: return "HOST_EDIT_STALE"
        mapping,offset,edits=leaves(p),0,[]
        for part in text_diff(old,new):
            start,end=offset,offset+len(part["old"])
            offset=end
            if part["type"]=="equal":continue
            touched=[entry for entry in mapping if entry[2]<end and entry[3]>start]
            if start==end:
                anchor=next((x for x in mapping if x[2]<=start<x[3]),mapping[-1] if mapping else None)
                touched=[anchor] if anchor else []
            edits.append({x[0].getparent() for x in touched})
    for runs in edits:
        styles=set()
        for run in runs:
            if any(c.tag not in {q("rPr"),q("t")} for c in run):
                return "NON_TEXT_RUN"
            if not any(t.text for t in run.findall(q("t"))):continue
            props=run.find(q("rPr"))
            if props is not None and any(x.tag in {q("vanish"),q("webHidden"),q("specVanish")} for x in props):
                return "HIDDEN_TEXT"
            styles.add(etree.tostring(props,method="c14n",exclusive=True) if props is not None and len(props) else b"")
        if len(styles)>1: return "MIXED_FORMAT"
    return None


def host_patch(patcher, node, old, new, action, fields):
    if mode(action) != "write":
        raise PatchError("HOST_ACTION_NOT_WRITABLE", action)
    reason = writable(node, fields, old, new)
    if reason:
        raise PatchError(reason, "宿主无法安全修改此处 Word 内容。")
    if "\n".join(paragraph_text(p) for p in paragraphs(node)) != old:
        raise PatchError("HOST_EDIT_STALE", "当前文字与已核验原文不一致。")
    patcher.patch(node, old, new)
