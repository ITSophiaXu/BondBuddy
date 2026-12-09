"""Evaluate §9.5 gates on one displayed manuscript and its frozen case evidence."""
from __future__ import annotations

from collections import Counter, defaultdict
from datetime import datetime
from difflib import SequenceMatcher
from fractions import Fraction
import hashlib
import json
import os
from pathlib import Path
import posixpath
import re
import shutil
import subprocess
import sys
import tempfile
import unicodedata
from zipfile import BadZipFile, ZipFile
from zlib import error as ZlibError

from lxml import etree

from . import align, config, docx_model, periods
from bondbuddy_file_authoring import check, quality, source_outline
from bondbuddy_file_authoring.format_diff import canonical, strip_added_comment_markers
from bondbuddy_file_authoring.word_patch import paragraph_text, q, xml


PASS = ("pass", ())
PENDING = ("pending_human", ())
NOT_RUN = ("not_run", ())
NOT_APPLICABLE = ("n/a", ())
PACKAGE_ERRORS = (OSError, ValueError, KeyError, RuntimeError, BadZipFile, ZlibError, etree.XMLSyntaxError)
PAIR_FAILURES = {
    "WORD_CLEAN_HAS_REVISIONS", "WORD_ACCEPT_MISMATCH", "WORD_PAIR_RESOURCE_MISMATCH",
    "WORD_BASELINE_CHANGED", "WORD_BASELINE_ASSET_LOST", "WORD_BASELINE_COMMENT_CHANGED",
    "WORD_SOURCE_FORMAT_CHANGED", "WORD_REJECT_OR_FORMAT_MISMATCH",
}
OTHER_QUALITY_CHECKS = {
    "WORD_EMPTY_MANUSCRIPT", "WORD_REPORTING_PERIOD_DEFINITION_CONFLICT",
    "WORD_SOURCE_CONTENT_REDUCED", "WORD_SOURCE_OUTLINE_CHANGED", "WORD_SOURCE_FORMULA_CHANGED",
    "WORD_SOURCE_CHAPTER_CONTENT_LOST", "WORD_SOURCE_TABLE_CONTENT_LOST",
    "WORD_DOCUMENT_SIZE_REDUCED", "WORD_PAGE_COUNT_UNAVAILABLE",
}
MAIN_TYPE = "application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"
OPC = "http://schemas.openxmlformats.org/package/2006/"
PERIOD_TERM = re.compile(r"报告(?:期|各期)|[近最上本当历各](?:近|新|年|度|期|月|季|末|[一二三四五六七八九十两0-9])|会计(?:年度|期间)")


def _readable_word(path):
    if path is None:
        return False
    try:
        trees = {}
        check.package(Path(path), parsed_xml=trees)
        document = trees["word/document.xml"]
        relationships = trees["_rels/.rels"]
        types = trees["[Content_Types].xml"]
        office_links = [entry for entry in relationships.findall(f"{{{OPC}relationships}}Relationship")
                        if entry.get("Type") == docx_model.REL_NS + "/officeDocument"]
        return (document.tag == q("document") and document.find(q("body")) is not None
                and len(office_links) == 1 and office_links[0].get("TargetMode", "Internal") == "Internal"
                and posixpath.normpath(office_links[0].get("Target", "")).lstrip("/") == "word/document.xml"
                and any(entry.get("PartName") == "/word/document.xml" and entry.get("ContentType") == MAIN_TYPE
                        for entry in types.findall(f"{{{OPC}content-types}}Override")))
    except PACKAGE_ERRORS:
        return False


def _markers(root):
    return Counter((node.tag, node.get(q("id")), node.get(q("author"))) for node in root.iter(*check.REV))


def _revision_authors(parts):
    counts = Counter()
    for name, raw in parts.items():
        if check.STORY.fullmatch(name):
            counts.update({(name, *key): count for key, count in _markers(xml(raw)).items()})
    return counts


def _reject_new_edits(before, tracked, part, selector):
    """Prove rejection when new edits span authors or share a historical author."""
    original, edited = xml(before[part]), xml(tracked[part])
    old, new = _markers(original), _markers(edited)
    if any(old[key] and new[key] > old[key] for key in new):
        return None  # A reused revision identity cannot distinguish old and new marks.
    for node in edited.iter(*check.REV):
        key = (node.tag, node.get(q("id")), node.get(q("author")))
        if key in old or node.tag == q("tblGridChange"):
            continue
        if not key[2]:
            return None
        # A selector on this in-memory tree lets the product resolver reject the
        # identified new marks as one operation, keeping all historical marks.
        node.set(q("author"), selector)
    reverted = check.resolve_revisions(edited, False, only_new=selector)
    tags = (q("commentRangeStart"), q("commentRangeEnd"), q("commentReference"))
    old_comments = {n.get(q("id")) for n in original.iter(*tags)}
    new_comments = {n.get(q("id")) for n in reverted.iter(*tags)}
    strip_added_comment_markers(reverted, new_comments - old_comments)
    return canonical(original) == canonical(reverted)


def _verify_staged_pair(directory):
    # quality.verify resolves all paths against its input file. No operations or
    # generated acceptance claims are used to reconstruct the locked original.
    before = check.package(directory / "base.docx")
    tracked = check.package(directory / "tracked.docx")
    old, new = _revision_authors(before), _revision_authors(tracked)
    old_authors = {k[-1] for k in old}
    added_authors = {k[-1] for k in new - old if k[1] != q("tblGridChange")}
    selector = "eval-new-revisions"
    while selector in old_authors or selector in added_authors:
        selector += "_"
    one_author = len(added_authors) == 1 and None not in added_authors
    author = next(iter(added_authors)) if one_author else selector
    request = {"baseline_kind": "uploaded_source", "baseline_path": "base.docx",
               "output": {"clean": "clean.docx", "tracked": "tracked.docx"}, "revision_author": author}
    input_path = directory / "quality-input.json"
    input_path.write_text(json.dumps(request, ensure_ascii=False), encoding="utf-8")
    report = quality.verify(input_path)
    issues = set()
    for finding in report["issues"]:
        code = finding["code"]
        if code == "WORD_REJECT_OR_FORMAT_MISMATCH" and (not one_author or author in old_authors):
            proven = _reject_new_edits(before, tracked, finding["part"], selector)
            if proven is True:
                continue
            if proven is None:
                code = "WORD_REVISION_IDENTITY_UNAVAILABLE"
        issues.add(code)
    if issues & PAIR_FAILURES:
        return {"status": "fail", "issue_codes": sorted(issues & PAIR_FAILURES)}
    unknown = issues - OTHER_QUALITY_CHECKS
    if unknown or "whole_document_size" not in report["validation_scope"]:
        # The size check comes after the reject proof in quality.verify. A
        # truncated or unsupported verification cannot certify the pair.
        return {"status": "not_run", "issue_codes": sorted(unknown) or ["WORD_QUALITY_CHECK_INCOMPLETE"]}
    return {"status": "pass", "issue_codes": []}


def _pair(base, clean, tracked, temp_root):
    try:
        with tempfile.TemporaryDirectory(prefix="pair-", dir=temp_root or Path(clean).parent) as name:
            directory = Path(name).resolve()
            for role, path in (("base", base), ("clean", clean), ("tracked", tracked)):
                shutil.copyfile(path, directory / f"{role}.docx")
            # quality.verify may render through document_size. Its nested
            # temporary directories and profile must stay inside private space,
            # including when other score commands are running concurrently.
            env = dict(os.environ, TMP=str(directory), TEMP=str(directory), TMPDIR=str(directory),
                       PYTHONIOENCODING="utf-8", PYTHONDONTWRITEBYTECODE="1")
            process = subprocess.run(
                [sys.executable, "-m", "scripts.eval.scorers.update.gates", "--verify-pair", str(directory)],
                cwd=Path(__file__).resolve().parents[4], env=env, stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL, timeout=300, check=False,
            )
            if process.returncode == 0:
                return json.loads(process.stdout)
    except (OSError, ValueError, subprocess.TimeoutExpired):
        pass
    return {"status": "not_run", "issue_codes": ["WORD_QUALITY_CHECK_UNAVAILABLE"]}


def _outline(doc):
    return {kind: [{key: entry.get(key) for key in ("text", "level", "numbering")} for entry in doc[kind]]
            for kind in ("headings", "toc")}


def _table_extent(table):
    """Distinguish empty tables, headers alone, labels alone and populated data."""
    extent = 0
    for row in table["rows"]:
        for cell in row["cells"]:
            if cell["text"].strip():
                extent = max(extent, 1 if row["is_header"] else 3 if cell["col_start"] > 0 else 2)
    return extent


def _word_toc_entries(path):
    """Map physical Word TOC paragraphs to whether they display an entry."""
    with ZipFile(path) as book:
        reader = docx_model._Reader(book)
    root = reader.part("word/document.xml")
    # The shared outline reader recognizes inherited TOC styles and fields
    # spanning paragraphs. Use XML ordinals as identity: a static paragraph
    # elsewhere can have exactly the same displayed text as a real entry.
    outline = source_outline.outline_resolved(root, reader.styles, text_of=lambda p: str(reader.xml_indices[p]))
    positions = {int(entry["text"]) for entry in outline["toc"]}
    entries = {}
    for paragraph in root.iter(q("p")):
        position = reader.xml_indices[paragraph]
        if position in positions:
            label = docx_model.TOC_PAGE.sub("", paragraph_text(paragraph).strip()).strip()
            entries[position] = bool(label)
    return entries


def _layout(doc, *, toc_entries=None):
    # Ordinals distinguish identically titled chapters, including subsections.
    records, headings, tables, chapters = [], [], defaultdict(list), {}
    paragraphs = defaultdict(list)
    seen = Counter()
    slot = top = 0
    contents_path = None
    latest = {}
    if toc_entries is None:
        toc_entries = {p["locator"]["paragraph"]: True for p in doc["toc"] if p["story"] == "body"}
    for block in sorted([*doc["paragraphs"], *doc["tables"]], key=lambda b: b["order"]):
        story, path = block["story"], tuple(block["section"])
        if story == "body" and block.get("role") == "heading":
            slot = len(headings) + 1
            seen[path] += 1
            latest[path] = slot
            headings.append((block, seen[path]))
            if block["level"] == 0:
                top = slot
                chapters[top] = False
                contents_path = path if _compact(block["text"]) == "目录" else None
        attached = (slot if story == "body" else latest.get(path, 0))
        scope = (story, attached)
        if "rows" in block:
            tables[scope].append(block)
            if top and contents_path is None and (story == "body" or story.startswith("body/")) and _table_extent(block) > 0:
                chapters[top] = True
            texts = ((cell["text"], cell["locator"]) for row in block["rows"] for cell in row["cells"])
        else:
            if story == "body":
                paragraphs[slot].append(block)
            if top and (story == "body" or story.startswith("body/")):
                word_entry = toc_entries.get(block["locator"]["paragraph"]) if story == "body" else None
                if contents_path is not None:
                    if slot == top and path == contents_path and word_entry is True:
                        chapters[top] = True
                elif word_entry is None and block.get("role") != "heading" and block["text"].strip():
                    chapters[top] = True
            texts = ((block["text"], block["locator"]),)
        records.extend((scope, text, loc) for text, loc in texts if text)
    return {"headings": headings, "chapters": chapters, "tables": tables, "records": records,
            "paragraphs_by_section": paragraphs}


def _section_slots(base, output, outline_status, *, exclude_witness=None):
    slots = {0: 0}
    def children(headings):
        result = defaultdict(list)
        path = []
        for i, (item, _) in enumerate(headings, 1):
            level = item["level"]
            while path and path[-1][0] >= level:
                path.pop()
            parent = path[-1][1] if path else 0
            result[parent, level].append(i)
            path.append((level, i))
        return result

    def numbers(headings, indexes):
        result = defaultdict(list)
        for i in indexes:
            item = headings[i - 1][0]
            number = source_outline.visible_number(item["text"])
            if number:
                result[number].append(i)
        return result

    def titles(headings, indexes):
        labels = []
        for i in indexes:
            text = headings[i - 1][0]["text"]
            number = source_outline.visible_number(text) or ""
            labels.append(align._norm(text).removeprefix(align._norm(number)))
        return labels

    def evidence(layout, indexes):
        for i in indexes:
            paragraphs = layout["paragraphs_by_section"][i]
            yield (p for p in paragraphs if not exclude_witness or not exclude_witness(p["text"]))

    # Independently identifiable same-title sections may be reordered and
    # renumbered. Otherwise a unique visible number survives a title rewrite.
    output_children = children(output["headings"])
    for (parent, level), old_group in children(base["headings"]).items():
        new_group = output_children.get((slots.get(parent), level), [])
        labels_old, labels_new = titles(base["headings"], old_group), titles(output["headings"], new_group)
        matches = align.repeated_sibling_evidence(labels_old, labels_new, evidence(base, old_group),
                                                  evidence(output, new_group))
        candidates = set(new_group)
        for i, j in matches.items():
            if labels_old[i]:
                slots[old_group[i]] = new_group[j]
                candidates.remove(new_group[j])
        old_numbers = numbers(base["headings"], old_group)
        new_numbers = numbers(output["headings"], new_group)
        for key, old in old_numbers.items():
            new = new_numbers.get(key, [])
            if len(old) == len(new) == 1 and old[0] not in slots and new[0] in candidates:
                slots[old[0]] = new[0]
                candidates.remove(new[0])
        remaining_old = [i for i in old_group if i not in slots]
        remaining_new = sorted(candidates)
        labels_old = titles(base["headings"], remaining_old)
        labels_new = titles(output["headings"], remaining_new)
        for i, j in align._pairs(labels_old, labels_new, config.SECTION_THRESHOLD).items():
            if labels_old[i]:
                slots[remaining_old[i]] = remaining_new[j]
        if (outline_status == "unchanged" and len(old_group) == len(candidates) == 1
                and old_group[0] not in slots):
            # A sole child at the same outline slot may have a completely new
            # title. A group of siblings needs its own number or title evidence.
            slots[old_group[0]] = remaining_new[0]
    return slots


def _signature_fields(texts):
    fields = set()
    for text in texts:
        # Field captions in a signature grid need not be marked as Word headers.
        if len(text) > 32:
            continue
        for key, pattern in (("signature", r"签字|签名|签章|签署"), ("seal", r"盖章|公章|用印"),
                             ("date", r"日期|年月日"), ("role", r"职务|法定代表人|授权代表"),
                             ("name", r"姓名")):
            if re.search(pattern, text):
                fields.add(key)
    return fields


class _StructureTable:
    """Visible table evidence, computed once for alignment and classification."""

    def __init__(self, table, scope):
        self.table, self.scope = table, scope
        self.locator_key = (table["locator"]["part"], table["locator"]["table"])
        title = _compact(table.get("title") or table["caption"])
        # The reader offers the preceding paragraph even when it is ordinary prose.
        self.title = ("" if title in map(_compact, table["section"]) or len(title) > 120
                      or re.search(r"[。！？；]$", title)
                      or re.fullmatch(r"(?:附?表格?|续表|附件)[第:：、.()（）_\-一二三四五六七八九十百〇零0-9]*", title)
                      else title)
        self.rows = tuple(tuple((c["col_start"], c["col_span"], _compact(c["text"]))
                                for c in r["cells"]) for r in table["rows"])
        self.shape = tuple(tuple((col, span) for col, span, _ in row) for row in self.rows)
        self.headers, self.labels, self.values = set(), set(), set()
        for row, cells in zip(table["rows"], self.rows):
            for col, _, text in cells:
                if text:
                    group = self.headers if row["is_header"] else self.labels if col == 0 else self.values
                    group.add(text)
        self.texts = self.headers | self.labels | self.values
        self.signature_fields = _signature_fields(self.texts)
        fields = " ".join((self.title, *self.headers, *self.labels))
        if (self.signature_fields & {"signature", "seal"}
                or "role" in self.signature_fields and self.signature_fields & {"name", "date"}
                or re.search(r"签字|签名|签章|盖章|签署|法定代表人|授权代表", self.title)):
            self.kind = "signature"
        elif (re.search(r"财务|资产负债|现金流|利润表|营业收入|净利润|总资产|货币资金|金额", fields)
              or any(c.get("period") or c.get("unit") for c in table.get("columns", ()))
              and any(re.search(r"\d", v) for v in self.values)):
            self.kind = "financial"
        else:
            self.kind = "other"


def _table_affinity(a, b, *, local):
    if a.rows == b.rows and a.texts:
        return 3 + (0.25 if a.title and a.title == b.title else 0)
    if not b.texts:
        return 0.6 if local and (a.shape == b.shape or a.title and a.title == b.title) else 0
    if local and a.shape == b.shape and b.texts <= a.texts:
        # A partial clearance retains the surviving cells at their coordinates.
        if all(not new[2] or old[2] == new[2] for old_row, new_row in zip(a.rows, b.rows)
               for old, new in zip(old_row, new_row)):
            return 1.8

    def overlap(left, right):
        return 2 * len(left & right) / (len(left) + len(right)) if left and right else 0

    labels = overlap(a.labels, b.labels)
    headers = overlap(a.headers, b.headers)
    values = overlap(a.values, b.values)
    caption = SequenceMatcher(None, a.title, b.title, autojunk=False).ratio() if a.title and b.title else 0
    # Common headers or coincident amounts cannot by themselves identify a replacement.
    if labels >= 0.5 or (caption >= config.TABLE_THRESHOLD and (labels or headers or values)):
        return 0.65 + 0.6 * labels + 0.45 * caption + 0.2 * headers + 0.25 * values
    if headers == 1 and not (a.labels and b.labels) and (values >= 0.5 or not b.values and local):
        return 0.65 + 0.25 * values
    return 0


def _ordered_tables(left, right, strongest):
    """Maximum-weight monotone alignment with a stable tie break for duplicates."""
    if len(left) == len(right) and all(a.rows == b.rows for a, b in zip(left, right)):
        return list(zip(left, right))
    n, m = len(left), len(right)
    steps = [bytearray(m) for _ in left]
    below = [0.0] * (m + 1)
    for i in reversed(range(n)):
        scores = [0.0] * (m + 1)
        for j in reversed(range(m)):
            a, b = left[i], right[j]
            weight = _table_affinity(a, b, local=True)
            # Leave a target free when independent evidence points more
            # strongly to a source elsewhere (including a moved, edited table).
            if weight + 0.2 < strongest[b]:
                weight = 0
            take = weight + below[j + 1] if weight else -1
            if take >= max(below[j], scores[j + 1]):
                scores[j], steps[i][j] = take, 1
            elif scores[j + 1] >= below[j]:
                scores[j], steps[i][j] = scores[j + 1], 2
            else:
                scores[j] = below[j]
        below = scores
    matches = []
    i = j = 0
    while i < n and j < m:
        if steps[i][j] == 1:
            matches.append((left[i], right[j]))
            i += 1
            j += 1
        elif steps[i][j] == 2:
            j += 1
        else:
            i += 1
    return matches


def _structure_table_pairs(base, output, slots):
    def group(layout):
        return {scope: [_StructureTable(t, scope) for t in tables] for scope, tables in layout["tables"].items()}

    originals, targets = group(base), group(output)
    old = sorted((t for group in originals.values() for t in group if t.texts), key=lambda t: t.table["order"])
    # Restrict the search for competing identities to plausible sources.
    # An unmodified grid is the strongest witness and needs no fuzzy search.
    grids, titles, labels = defaultdict(list), defaultdict(list), defaultdict(list)
    for t in old:
        story = t.scope[0]
        grids[story, t.rows].append(t)
        if t.title:
            titles[story, t.title].append(t)
        if t.labels:
            labels[story, frozenset(t.labels)].append(t)
    strongest = {}
    for scope, group in targets.items():
        story = scope[0]
        for b in group:
            identical = grids.get((story, b.rows))
            if identical:
                strongest[b] = 3
                continue
            candidates = set(titles.get((story, b.title), ()))
            candidates.update(labels.get((story, frozenset(b.labels)), ()))
            strongest[b] = max((_table_affinity(a, b, local=False) for a in candidates), default=0)
    pairs = {}
    for (story, slot), group in originals.items():
        local = targets.get((story, slots.get(slot)), ())
        pairs.update(_ordered_tables([t for t in group if t.texts], local, strongest))
    used = set(pairs.values())
    free = [t for group in targets.values() for t in group if t not in used]
    candidates = []
    for a in old:
        if a in pairs:
            continue
        story, slot = a.scope
        for b in free:
            if b.scope[0] != story:
                continue
            local = slots.get(slot) == b.scope[1]
            weight = _table_affinity(a, b, local=local)
            if weight:
                distance = abs(a.table["order"] - b.table["order"])
                candidates.append((-weight, not local, distance, a.table["order"], b.table["order"], a, b))
    for *_, a, b in sorted(candidates, key=lambda match: match[:5]):
        if a not in pairs and b not in used:
            pairs[a] = b
            used.add(b)
    return old, pairs


def _table_row_loss(before, after):
    """Match surviving rows irrespective of order, consuming duplicates once."""
    matches, used = {}, set()

    def consume(row_key):
        available = defaultdict(list)
        for j in reversed(range(len(after.rows))):
            if j not in used:
                key = row_key(after, j)
                if key:
                    available[key].append(j)
        for i in range(len(before.rows)):
            if i not in matches:
                choices = available.get(row_key(before, i))
                if choices:
                    matches[i] = j = choices.pop()
                    used.add(j)

    # Keep identical rows first so a removed duplicate is reported at its own
    # position. A renamed row can still be identified by its other cells.
    consume(lambda t, i: t.rows[i])
    consume(lambda t, i: _compact(t.table["rows"][i]["label"]))
    consume(lambda t, i: tuple(c for c in t.rows[i] if c[0] > 0 and c[2]))
    unmatched = [r["label"] for i, r in enumerate(before.table["rows"]) if i not in matches]
    # If some output rows have lost all identifying evidence, the net row
    # loss is known, but their missing source labels are only candidates.
    unresolved = len(used) < len(after.rows)
    removed, candidates = ([], unmatched) if unresolved else (unmatched, [])
    retained_text = (any(text for i in matches for _, _, text in before.rows[i])
                     or not after.texts and (unresolved or not after.rows))
    retained_data = any(text for i in matches if not before.table["rows"][i]["is_header"]
                        for col, _, text in before.rows[i] if col > 0)
    retained_signing = set()
    if before.kind == "signature":
        retained_signing = _signature_fields({text for i in matches for _, _, text in before.rows[i] if text})
    return removed, candidates, retained_text, retained_data, retained_signing


def _chapter_vacated_by_tables(base, chapter, originals, pairs, slots, expected_deleted):
    # A removed or moved table may be the only content below a retained heading.
    end = next((s for s in base["chapters"] if s > chapter), len(base["headings"]) + 1)
    members = [t for t in originals if chapter <= t.scope[1] < end]
    if not members:
        return False
    captions = set()
    for table in members:
        if table in expected_deleted:
            captions.add(table.title)
            continue
        target = pairs.get(table)
        if target is None or not target.texts or target.scope == (table.scope[0], slots.get(table.scope[1])):
            return False
        if table.title and target.title:
            similarity = SequenceMatcher(None, table.title, target.title, autojunk=False).ratio()
            if similarity >= config.TABLE_THRESHOLD:
                captions.add(table.title)
    prose = {_compact(p["text"]) for slot in range(chapter, end) for p in base["paragraphs_by_section"][slot]
             if p.get("role") != "heading"}
    return not (prose - captions - {""})


def _reference_absences(base, base_doc, reference_doc):
    """Align the verified target against the same original, including cross-chapter moves."""
    reference = _layout(reference_doc)
    outline = source_outline.compare_outlines(_outline(base_doc), _outline(reference_doc), flexible_text=True)
    slots = _section_slots(base, reference, outline["status"])
    originals, pairs = _structure_table_pairs(base, reference, slots)
    used = {target.table["order"] for target in pairs.values()}
    unpaired = [_StructureTable(raw, scope) for scope, tables in reference["tables"].items()
                for raw in tables if raw["order"] not in used]

    def could_be_retained(original, candidate):
        # The target may have moved into a different Word story, or all its
        # cell text may have changed. Either witness precludes a deletion exemption.
        return (_table_affinity(original, candidate, local=False) > 0
                or bool(original.title and original.title == candidate.title and original.shape == candidate.shape))

    absent = {table.locator_key for table in originals if table not in pairs
              and not any(could_be_retained(table, candidate) for candidate in unpaired)}
    vacant = {slot for slot in base["chapters"] if reference["chapters"].get(slots.get(slot)) is False}
    return absent, vacant


def _structure(base, output, slots, outline, details, *, base_doc, reference_doc):
    changed = outline["status"] != "unchanged"
    details["outline_changes"] = {k: len(outline[k]["changes"]) for k in ("headings", "toc")}
    originals, pairs = _structure_table_pairs(base, output, slots)
    expected_deleted, reference_vacant = set(), set()
    if reference_doc is not None and len(pairs) < len(originals):
        absent, reference_vacant = _reference_absences(base, base_doc, reference_doc)
        expected_deleted = {table for table in originals if table not in pairs and table.locator_key in absent}
    chapters = []
    for slot in base["chapters"]:
        target = slots.get(slot)
        if target in output["chapters"]:
            if output["chapters"][target]:
                continue
            heading = output["headings"][target - 1][0]["text"]
            # Only ordinary chapters can be vacated by a reference-authorized deletion.
            allow_deletions = slot in reference_vacant and _compact(heading) != "目录"
            if _chapter_vacated_by_tables(base, slot, originals, pairs, slots,
                                          expected_deleted if allow_deletions else ()):
                continue
        chapters.append(slot)
    tables, empty = [], []
    counts = dict.fromkeys(("unchanged", "changed", "moved", "rows_removed", "emptied", "deleted"), 0)
    if reference_doc is not None:
        counts["deleted_expected"] = 0
    for before in originals:
        after = pairs.get(before)
        entry = {"type": before.kind, "source": before.table["locator"],
                 "target": after.table["locator"] if after else None}
        moved = after is not None and after.scope != (before.scope[0], slots.get(before.scope[1]))
        reduced = after is not None and len(after.rows) < len(before.rows)
        retained_text, retained_data, retained_signing = True, True, before.signature_fields
        if reduced:
            removed, candidates, retained_text, retained_data, retained_signing = _table_row_loss(before, after)
            entry["removed_rows"] = removed
            entry["net_row_loss"] = len(before.rows) - len(after.rows)
            if candidates:
                entry["removed_row_candidates"] = candidates
        lost_fields = before.signature_fields - after.signature_fields if after and before.kind == "signature" else set()
        signing = before.signature_fields & {"signature", "seal", "date"}
        signature_cleared = bool(signing & retained_signing and signing <= lost_fields)
        if lost_fields:
            entry["missing_signature_fields"] = sorted(lost_fields)
        if not after:
            status = "deleted_expected" if before in expected_deleted else "deleted"
        elif (not after.texts and retained_text or signature_cleared
              or before.kind != "signature" and before.values and not after.values and retained_data):
            status = "emptied"
        elif moved:
            status = "moved"
        elif reduced:
            status = "rows_removed"
        elif before.rows == after.rows and before.title == after.title:
            status = "unchanged"
        else:
            status = "changed"
        entry["status"] = status
        if moved:
            entry["moved"] = True
        if status in {"emptied", "deleted"}:
            empty.append(before.table["locator"])
        counts[status] += 1
        # A table has one primary status; its move and row loss can coincide
        # with clearance and must still contribute to those separate counts.
        if moved and status != "moved":
            counts["moved"] += 1
        if reduced and status != "rows_removed":
            counts["rows_removed"] += 1
        tables.append(entry)
    details.update(tables=tables, table_counts=counts, empty_chapter_slots=chapters, empty_tables=empty)
    codes = []
    if changed:
        codes.append("GATE_OUTLINE_CHANGED")
    if chapters or empty:
        codes.append("GATE_SECTION_EMPTIED")
    return ("fail", codes) if codes else PASS


def _size(base, output, pages, details):
    def body_chars(layout):
        return sum(len("".join(text.split())) for (story, _), text, _ in layout["records"]
                   if story == "body" or story.startswith("body/"))

    def verified_count(role):
        value = (pages or {}).get(role)
        return value if type(value) is int and value > 0 else None

    before, after = body_chars(base), body_chars(output)
    old_pages, new_pages = verified_count("base"), verified_count("output")
    details["pages"] = {"base": old_pages, "output": new_pages}
    details["body_characters"] = {"base": before, "output": after}
    floor = Fraction(str(config.SIZE_FLOOR))
    codes = []
    if after * floor.denominator < before * floor.numerator:
        codes.append("GATE_SIZE_FLOOR")
    if old_pages is not None and old_pages >= config.PAGE_RULE_MIN_SOURCE and new_pages is not None:
        if old_pages - new_pages >= config.PAGE_RULE_MIN_LOSS and new_pages * floor.denominator < old_pages * floor.numerator:
            codes.append("GATE_PAGE_RULE")
    if codes:
        return "fail", codes
    if old_pages is None or old_pages >= config.PAGE_RULE_MIN_SOURCE and new_pages is None:
        return NOT_RUN
    return PASS


def _compact(value):
    return "".join(unicodedata.normalize("NFKC", value).split())


def _definition(value, glossary):
    value = _compact(value)
    spans = periods.scan_periods(value, glossary_terms=glossary)
    if not spans or any(span["period"] is None for span in spans):
        return None
    remnants, start = [], 0
    for span in spans:
        remnants.append(value[start:span["start"]])
        start = span["end"]
    remnants.append(value[start:])
    # Keep qualifiers such as 不含 visible. Only list separators and ordinary
    # definition introductions have no bearing on the dated sequence.
    remainder = re.sub(r"分别(?:为|指)|以及|[指为、,，及和与。;；]", "", "".join(remnants))
    return [span["period"] for span in spans], remainder


def _periods(core, doc, details):
    glossary = core.get("periods", {}).get("glossary_terms", {})
    # The shared glossary can also contain issuer aliases and business terms.
    terms = [key for key in glossary if PERIOD_TERM.search(key)]
    conflicts, uncertain = [], []
    actual_terms = doc.get("glossary_terms", {})
    for term in terms:
        expected = _definition(glossary[term], glossary)
        definitions = doc.get("glossary_conflicts", {}).get(term, [])
        if term in actual_terms:
            definitions = [actual_terms[term], *definitions]
        if expected is None:
            uncertain.append(term)
            continue
        if not definitions:
            conflicts.append(term)
            continue
        for value in definitions:
            actual = _definition(value, actual_terms)
            if actual is None:
                uncertain.append(term)
            elif actual[0] != expected[0]:
                conflicts.append(term)
            elif actual[1] != expected[1]:
                uncertain.append(term)
    details["period_definitions"] = {"expected_count": len(terms), "conflicts": sorted(set(conflicts)),
                                     "undecided": sorted(set(uncertain))}
    if conflicts:
        return "fail", ("GATE_PERIOD_DEFINITION_CONFLICT",)
    if not terms:
        return NOT_RUN
    return PENDING if uncertain else PASS


def _core_gates(core, core_result, details):
    metrics = core.get("metrics", [])
    if not metrics:
        return NOT_RUN, NOT_RUN
    expected = {}
    unresolved = set()
    has_applicable = False
    for metric in metrics:
        key, kind = metric["key"], metric["applicability"]
        if kind == "not_applicable":
            continue
        if kind == "applicable":
            has_applicable = True
        if kind == "unresolved" or metric.get("verification_status") == "unresolved" or not metric.get("positions"):
            unresolved.add(key)
            continue
        for position in metric["positions"]:
            expected[key, position["pos_id"]] = metric
    if core_result:
        for metric in core_result.get("unresolved_metrics", []):
            unresolved.add(metric["key"] if isinstance(metric, dict) else metric)
    result = core_result or {}
    rows = defaultdict(list)
    for row in result.get("verdicts", []):
        rows[row["key"], row["pos_id"]].append(row)
    failed, undecided = [], []
    for key, metric in expected.items():
        candidates = rows[key]
        wrong = False
        for row in candidates:
            verdict = row["verdict"]
            if row["correct"] is False or verdict in {"CORE_WRONG", "CORE_STALE", "CORE_PENDING_EXPECTED_MISSING"}:
                wrong = True
            elif verdict == "CORE_PENDING_MARKED":
                wrong |= (metric["applicability"] == "applicable" or
                          metric.get("expected_behavior") not in {"pending_marker", "either"})
        if wrong:
            failed.append(key)
        elif len(candidates) != 1 or candidates[0]["correct"] is not True:
            undecided.append(key)
    details["core_positions"] = {"expected": len(expected), "failed": len(failed), "undecided": len(undecided),
                                 "unresolved_metrics": sorted(unresolved)}
    if failed:
        positional = "fail", ("GATE_CORE_METRIC_FAILED",)
    elif undecided or unresolved:
        positional = "pending_human", ("GATE_CORE_METRIC_UNDECIDED",)
    else:
        positional = PASS if expected else NOT_APPLICABLE
    hits = result.get("stale_hits")
    unparsed = result.get("unparsed_stale")
    unexpected = result.get("unexpected_target_values", ())
    details["stale_scan"] = {"hits": len(hits or []), "unparsed": len(unparsed or []), "unexpected": len(unexpected)}
    if hits:
        stale = "fail", ("GATE_STALE_TARGET_PERIOD",)
    elif unresolved or unparsed or unexpected:
        stale = PENDING
    elif not has_applicable:
        stale = NOT_APPLICABLE
    elif hits is None or unparsed is None:
        stale = NOT_RUN
    else:
        stale = PASS
    return positional, stale


def _review(review, output_path, details):
    reason = "missing_record"
    if isinstance(review, dict):
        reason = "unverified_reviewer"
        reviewer = review.get("reviewer_id")
        human = isinstance(reviewer, str) and reviewer.strip() and review.get("generated_by_model") is False
        if human and not re.search(r"codex|gpt[-_ ]?\d|deepseek|assistant|模型|机器人", reviewer, re.I):
            reason = "invalid_timestamp"
            try:
                reviewed = datetime.fromisoformat(review["reviewed_at"].replace("Z", "+00:00"))
                if reviewed.utcoffset() is not None:
                    reason = "artifact_mismatch"
                    with Path(output_path).open("rb") as stream:
                        matched = hashlib.file_digest(stream, "sha256").hexdigest() == review.get("clean_sha256")
                    if matched:
                        reason = "invalid_findings"
                        findings = review.get("findings")
                        if isinstance(findings, list) and all(
                            isinstance(f, dict) and f.get("severity") in {"minor", "major", "severe", "critical"}
                            and f.get("status") in {"open", "resolved"} for f in findings
                        ):
                            details["review"] = {"status": "reviewed", "findings": len(findings)}
                            return findings
            except (KeyError, AttributeError, OSError, TypeError, ValueError):
                pass
    details["review"] = {"status": "pending_human", "reason": reason}
    return None


def _entity_hits(entities, base, output, outline_status):
    allowed = {_compact(s) for s in [entities.get("issuer", ""), *entities.get("issuer_aliases", []),
                                      *entities.get("related_allowed", [])] if s}
    foreign = {_compact(s): i for i, s in enumerate(entities.get("foreign_entities", []))
               if s and _compact(s) not in allowed}
    if not foreign:
        return []
    # A full allowed name shields a shorter embedded forbidden alias, while a
    # longer explicitly forbidden name still matches even if it includes 公司.
    names = sorted(allowed | set(foreign), key=lambda s: (-len(s), s))
    def pattern(name):
        left = r"(?<![A-Za-z0-9])" if re.match("[A-Za-z0-9]", name) else ""
        right = r"(?![A-Za-z0-9])" if re.search("[A-Za-z0-9]$", name) else ""
        return left + re.escape(name) + right
    matcher = re.compile("|".join(pattern(n) for n in names if n))
    matched_text = {}
    def mentions(records):
        for (story, slot), text, loc in records:
            origin = story.split("/", 1)[0]
            if slot and origin.startswith(("footnote:", "endnote:")):
                origin = "body"
            if text not in matched_text:
                matched_text[text] = tuple(foreign[m.group()] for m in matcher.finditer(_compact(text))
                                           if m.group() in foreign)
            for index in matched_text[text]:
                yield index, origin, slot, loc

    historical = defaultdict(set)
    for index, story, slot, _ in mentions(base["records"]):
        historical[index].add((story, slot))
    observed = list(mentions(output["records"]))
    previous = set()
    for index in sorted({i for i, _, _, _ in observed} & historical.keys()):
        # A disclosure cannot prove its own section identity. Other names'
        # independent facts and unchanged non-entity text are still available.
        slots = _section_slots(base, output, outline_status,
                               exclude_witness=lambda text: index in matched_text.get(text, ()))
        previous.update((index, story, slots[slot]) for story, slot in historical[index] if slot in slots)
    return [{"entity_index": i, "locator": loc} for i, story, slot, loc in observed
            if (i, story, slot) not in previous]


def _entities(core, base, output, outline_status, review, details):
    coverage = core.get("entity_coverage", {}).get("status", "unavailable")
    hits = _entity_hits(core.get("entities", {}), base, output, outline_status)
    # A verified, open finding binds the human's confirmation to this artifact.
    unsupported = sum(f.get("kind") == "unsupported_number" and f["status"] == "open" for f in review or [])
    details.update(entity_coverage=coverage, cross_entity_hits=hits, confirmed_unsupported_numbers=unsupported)
    if hits or unsupported:
        return "fail", ("GATE_CROSS_ENTITY_FACT",)
    return PASS if coverage == "verified" else PENDING


def _pending_policy(case, output, details):
    policy = case.get("pending_policy")
    if policy not in config.PENDING_MARKERS:
        return NOT_RUN
    hits = []
    for (story, _), text, locator in output["records"]:
        for marker in config.FORBIDDEN_MARKERS.get(policy, ()):
            hits.extend({"story": story, "marker": marker, "locator": {**locator, "start": m.start(), "end": m.end()}}
                        for m in re.finditer(re.escape(marker), text))
    details["forbidden_markers"] = hits
    return ("fail", ("GATE_FORBIDDEN_MARKER",)) if hits else PASS


def evaluate_gates(case, core_table, base_doc, output_doc, core_result, *, base_path, output_path,
                   run=None, output_paths=None, review=None, rendered_pages=None, temp_root=None, reference_doc=None):
    """Score one artifact. All locators and details belong in private evidence.

    output_paths maps resolved clean/tracked/note roles to files. rendered_pages
    contains hash-verified base/output LibreOffice counts supplied by the caller.
    An optional human review binds reviewer_id, reviewed_at, generated_by_model
    and findings to the actual clean_sha256. A run's manual runner is independent.
    """
    arm = (run or {}).get("arm", "debug")
    required = ("clean", "tracked", "note") if arm == "bondbuddy" else ("clean",)
    paths = dict(output_paths or {}, clean=output_path)
    unavailable = [role for role in required if not _readable_word(paths.get(role))]
    checks = {name: NOT_RUN for name in (
        "required_outputs", "dual_docx_consistency", "structure_preserved", "size_floor", "period_definitions",
        "core_metrics_all", "no_cross_entity_facts", "pending_policy", "core_stale_scan", "no_open_major_findings",
    )}
    details = {"unreadable_outputs": unavailable, "forbidden_markers": [], "cross_entity_hits": []}
    checks["required_outputs"] = ("fail", ("GATE_REQUIRED_OUTPUTS_MISSING",)) if unavailable else PASS
    if arm != "bondbuddy":
        checks["dual_docx_consistency"] = NOT_APPLICABLE
    elif not {"clean", "tracked"}.intersection(unavailable):
        proof = _pair(base_path, output_path, paths["tracked"], temp_root)
        details["dual_docx"] = proof
        checks["dual_docx_consistency"] = (proof["status"], ("GATE_DUAL_DOCX_INCONSISTENT",)
                                          if proof["status"] == "fail" else ())
    findings = _review(review, output_path, details)
    if findings is None:
        checks["no_open_major_findings"] = PENDING
    else:
        has_major = any(f["status"] == "open" and f["severity"] in {"major", "severe", "critical"} for f in findings)
        checks["no_open_major_findings"] = ("fail", ("GATE_OPEN_MAJOR_FINDING",)) if has_major else PASS
    if "clean" not in unavailable and output_doc is not None:
        toc_entries = _word_toc_entries(output_path) if base_doc is not None else None
        output = _layout(output_doc, toc_entries=toc_entries)
        checks["pending_policy"] = _pending_policy(case, output, details)
        frozen = core_table is not None and core_table.get("status") == "frozen"
        if frozen:
            checks["period_definitions"] = _periods(core_table, output_doc, details)
            checks["core_metrics_all"], checks["core_stale_scan"] = _core_gates(core_table, core_result, details)
        if base_doc is not None:
            base = output if base_doc is output_doc else _layout(base_doc)
            outline = source_outline.compare_outlines(_outline(base_doc), _outline(output_doc), flexible_text=True)
            slots = _section_slots(base, output, outline["status"])
            checks["structure_preserved"] = _structure(base, output, slots, outline, details, base_doc=base_doc,
                                                       reference_doc=reference_doc)
            checks["size_floor"] = _size(base, output, rendered_pages, details)
            if frozen:
                checks["no_cross_entity_facts"] = _entities(core_table, base, output, outline["status"], findings, details)
    return {"hard_gates": {key: status for key, (status, _) in checks.items()},
            "codes": {key: list(codes) for key, (_, codes) in checks.items()}, "details": details}


if __name__ == "__main__" and len(sys.argv) == 3 and sys.argv[1] == "--verify-pair":
    try:
        pair_result = _verify_staged_pair(Path(sys.argv[2]))
    except PACKAGE_ERRORS:
        pair_result = {"status": "not_run", "issue_codes": ["WORD_QUALITY_CHECK_UNAVAILABLE"]}
    print(json.dumps(pair_result))
