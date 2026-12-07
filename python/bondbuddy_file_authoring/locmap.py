"""Resolve immutable original DOCX locations across tracked and clean projections."""
from copy import deepcopy
from dataclasses import dataclass
import re
from .check import resolve_revisions
from .word_patch import paragraph_text, q


MARK = "{urn:bondbuddy:projection}node"
LOCATION = re.compile(r"docx/(p|t)/([0-9]+)(?:/([0-9]+)/([0-9]+))?")



@dataclass(frozen=True)
class OrigSpan:
    run: object
    text: str
    start: int
    end: int
    accepted: int
    kind: str

    @property
    def anchor(self):
        # The preceding rejected-view character, or -1 at paragraph start.
        return self.start - 1


def orig_spans(element, author):
    """Live text runs with offsets in the original and the accepted projections."""
    paragraphs = [element] if element.tag == q("p") else element.findall(q("p"))
    original = accepted = 0
    revision_tags = {q(k) for k in ("ins", "del", "moveTo", "moveFrom")}
    for i, paragraph in enumerate(paragraphs):
        if i:
            original += 1
            accepted += 1
        for run in paragraph.iter(q("r")):
            ancestors = list(run.iterancestors())
            if next((a for a in ancestors if a.tag == q("p")), None) is not paragraph:
                continue
            wrappers = [a for a in ancestors if a.tag in revision_tags]
            rejected_visible = all((w.tag in {q("del"), q("moveFrom")}) == (w.get(q("author")) == author)
                                   for w in wrappers)
            accepted_visible = all(w.tag in {q("ins"), q("moveTo")} for w in wrappers)
            if not (rejected_visible or accepted_visible):
                continue
            fragments = []
            for child in run:
                if child.tag in {q("t"), q("delText")}:
                    fragments.append(child.text or "")
                elif child.tag == q("tab"):
                    fragments.append("\t")
                elif child.tag == q("noBreakHyphen"):
                    fragments.append("\u2011")
                elif child.tag in {q("cr"), q("br")} and child.get(q("type"), "textWrapping") == "textWrapping":
                    fragments.append("\n")
            text = "".join(fragments)
            if text:
                end = original + (len(text) if rejected_visible else 0)
                kind = "equal" if rejected_visible and accepted_visible else "ins" if accepted_visible else "del"
                yield OrigSpan(run, text, original, end, accepted, kind)
                original = end
                accepted += len(text) if accepted_visible else 0


def enumerate_locations(body):
    for i, block in enumerate(body):
        if block.tag == q("p"):
            yield f"docx/p/{i}", block
        elif block.tag == q("tbl"):
            yield f"docx/t/{i}", block
            for r, row in enumerate(block.findall(q("tr"))):
                for c, cell in enumerate(row.findall(q("tc"))):
                    yield f"docx/t/{i}/{r}/{c}", cell


def signature(node):
    if node.tag == q("p"):
        return ("p", paragraph_text(node))
    if node.tag == q("tc"):
        structural = []
        for child in node:
            if child.tag in (q("p"), q("tbl")):
                structural.append(signature(child))
        props = node.find(q("tcPr"))
        grid = () if props is None else tuple((p.tag, p.get(q("val"))) for p in props
                                               if p.tag in (q("vMerge"), q("gridSpan")))
        return ("tc", grid, tuple(structural))
    if node.tag == q("tbl"):
        return ("tbl", tuple(tuple(signature(c) for c in row.findall(q("tc"))) for row in node.findall(q("tr"))))
    return (node.tag,)


@dataclass
class LocMap:
    tracked: dict
    clean: dict
    new_blocks: list
    new_after: dict
    inserted_text: dict

    def resolve(self, location):
        row = re.fullmatch(r"(docx/t/[0-9]+)/r([0-9]+)", location)
        if row:
            anchor = self.tracked.get(f"{row[1]}/{row[2]}/0")
            if anchor is not None:
                return anchor.getparent()
        if location not in self.tracked:
            raise ValueError("LOCMAP_MISSING")
        return self.tracked[location]


def build_locmap(tracked, baseline, author):
    original = deepcopy(baseline)
    resolve_revisions(original, True)
    marked = deepcopy(tracked)
    current = {}
    for number, ((_, live), (_, clone)) in enumerate(zip(enumerate_locations(tracked), enumerate_locations(marked), strict=True)):
        key = str(number)
        clone.set(MARK, key)
        current[key] = live
    rejected = deepcopy(marked)
    resolve_revisions(rejected, False, author)
    resolve_revisions(rejected, True)
    if len(original) != len(rejected) or any(signature(a) != signature(b) for a, b in zip(original, rejected)):
        raise ValueError("LOCMAP_MISMATCH")
    live_map, keys = {}, {}
    for (loc, orig), (after_loc, after) in zip(enumerate_locations(original), enumerate_locations(rejected), strict=True):
        key = after.get(MARK)
        if loc != after_loc or key not in current or orig.tag != after.tag:
            raise ValueError("LOCMAP_MISSING")
        keys[key], live_map[loc] = loc, current[key]
    original_nodes = set(live_map.values())
    new_blocks = [child for child in tracked if child.tag in (q("p"), q("tbl")) and child not in original_nodes]
    anchors = {n:k for k,n in live_map.items() if n.getparent() is tracked}
    new_set = set(new_blocks)
    new_after, previous = {}, None
    for node in tracked:
        if node in anchors:
            previous = anchors[node]
        elif node in new_set:
            new_after.setdefault(previous,[]).append(node)
    resolve_revisions(marked, True)
    clean_map = {keys[key]: node for _, node in enumerate_locations(marked) if (key := node.get(MARK)) in keys}
    inserted = {"new/"+loc:node for loc,node in enumerate_locations(marked) if node.get(MARK) not in keys}
    return LocMap(live_map, clean_map, new_blocks, new_after, inserted)
