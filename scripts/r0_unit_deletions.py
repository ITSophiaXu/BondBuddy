#!/usr/bin/env python3
r"""R0 回放：从交付修订稿逐单元列出删除（句、数、格、行、段、表）。

只需要交付的修订稿：五轮 I1 都通过（拒绝本作者全部修订后等于原稿），
所以修订稿里的删除线就是被删的原文，不需要另找原稿。

用法：
  python r0_unit_deletions.py --draft 1=R1-修订稿.docx --draft 3=R3-修订稿.docx \
      [--logs 运行日志示例.zip] [--truth keep-truth.csv] [--author BondBuddy] [--out r0-out]

  --draft  轮次=路径，可重复；不写轮次时不与日志对照。
  --logs   脱敏日志包（zip 或解压目录）。用于：①校准坐标编号方式；②标出删除是否落在该轮
           日志登记的写入位置内（落在外面说明有日志没覆盖的写入通道）。
  --truth  评测真值（csv、json 或 jsonl）。识别字段：loc/location/坐标，original/原文，
           standard/标准稿，expect/expected/action/期望（keep、保留、不改 等）。
           期望为保留，或原文与标准稿相同的，算“应保留”。
输出：<out>/unit_deletions.csv（逐单元）、<out>/summary.json（按轮计数）。只在本机运行，原文不外传。

unit_deletions.csv 各列：
  round/draft         轮次与文件名
  element / unit      原稿坐标（docx/p/N、docx/t/N）与单元 id（#sK 第 K 句；#sKnM 第 K 句第 M 个数；/r/c 单元格；/rR 整行）
  kind                sentence 删句 | number 对应句中少了数 | cell 格改空、横线或占位 | cell_number 格中少了数 | row 删行 | paragraph 整段 | table 整表
  section             所在章节（最近的 1–3 级标题）
  item / item_type    日志清单中的工作项
  in_logged_writes    yes：该元素在本轮日志登记的写入位置内；no：日志没有写入记录（说明有日志没覆盖的写入通道，优先看）
  truth_keep          yes：评测真值把它标为应保留——这就是“无据删除”
  text / new          原稿单元文字 / 交付稿中对应的句子（number 类才有）
判读：先看 truth_keep=yes；再看 in_logged_writes=no；其余按 kind 抽查，标“真删除 / 改写误判”，用于 R1 校准 tau。
"""
import argparse, csv, json, os, re, sys, zipfile, collections
from pathlib import Path
from functools import lru_cache
from copy import deepcopy
from lxml import etree

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'python'))
from bondbuddy_file_authoring import direct_units
from bondbuddy_file_authoring.check import resolve_revisions
import unicodedata


W = 'http://schemas.openxmlformats.org/wordprocessingml/2006/main'
def q(tag): return '{%s}%s' % (W, tag)
REV_INS = {q('ins'), q('moveTo')}
REV_DEL = {q('del'), q('moveFrom')}
SKIP_UNDER = {q('txbxContent'), q('drawing'), q('pict'), q('instrText'), q('delInstrText')}

# ---------- 文本视图 ----------
def _rev_owner(node, stop):
    """最近的修订容器：('ins'|'del', author) 或 None。"""
    p = node.getparent()
    while p is not None and p is not stop:
        if p.tag in REV_INS: return ('ins', p.get(q('author')) or '')
        if p.tag in REV_DEL: return ('del', p.get(q('author')) or '')
        p = p.getparent()
    return None

def _skipped(node, stop):
    p = node.getparent()
    while p is not None and p is not stop:
        if p.tag in SKIP_UNDER: return True                 # 文本框、图形、域代码
        p = p.getparent()
    return False

@lru_cache(maxsize=32768)
def views(el, author):
    """返回 (拒绝本作者修订后的文字, 接受全部修订后的文字)。其他作者的修订两边一致按接受处理。"""
    before, after = [], []
    if el.tag == q('tc'):
        parts = [views(p_, author) for p_ in el.iter(q('p')) if not _skipped(p_, el)]
        return '\n'.join(b for b, _ in parts if b), '\n'.join(a for _, a in parts if a)
    for n in el.iter(q('t'), q('delText'), q('tab'), q('br'), q('cr'), q('noBreakHyphen')):
        if _skipped(n, el): continue
        if n.tag == q('t') or n.tag == q('delText'): s = n.text or ''
        elif n.tag == q('tab'): s = '\t'
        elif n.tag == q('noBreakHyphen'): s = '-'
        else: s = '\n'
        own = _rev_owner(n, el)
        if own is None:
            if n.tag == q('delText'): continue
            before.append(s); after.append(s)
        elif own[0] == 'ins':
            if own[1] == author: after.append(s)
            else: before.append(s); after.append(s)
        else:  # del
            if own[1] == author: before.append(s)
            # 其他作者的删除：两边都不含
    return ''.join(before), ''.join(after)

def para_mark_rev(p, author):
    rpr = p.find(q('pPr') + '/' + q('rPr'))
    if rpr is None: return None
    for tag, k in ((q('ins'), 'ins'), (q('del'), 'del')):
        e = rpr.find(tag)
        if e is not None and (e.get(q('author')) or '') == author: return k
    return None

def is_new_para(p, author, loose=False):
    """本作者新增的段落：段落标记为本作者插入，且没有原稿文字。
    loose：段落标记没有修订记号时，没有原稿文字、只有本作者新增文字的段落也算新增（供坐标校准比较）。"""
    b, a = views(p, author)
    if para_mark_rev(p, author) == 'ins': return b.strip() == ''
    return loose and b.strip() == '' and a.strip() != ''

def is_new_table(tbl, author):
    rows = tbl.findall(q('tr'))
    return bool(rows) and all(direct_units.row_is_inserted(r, author) for r in rows)

# ---------- 坐标 ----------
SCHEMES = {}
for _n, _cfg in {'A_shared_flat': dict(shared=True, flatten_sdt=True),
                 'B_shared_sdtblock': dict(shared=True, flatten_sdt=False),
                 'C_separate_flat': dict(shared=False, flatten_sdt=True),
                 'D_separate_sdtblock': dict(shared=False, flatten_sdt=False)}.items():
    SCHEMES[_n] = dict(_cfg, loose=False)
    SCHEMES[_n + '_loose'] = dict(_cfg, loose=True)

def blocks(body, author, shared, flatten_sdt, loose=False):
    """按原稿（拒绝视图）给 body 级段落、表格编号；本作者新增的段落和整表不编号，挂到前一个原稿元素后面。"""
    out = []            # (kind, index, element, [following new elements])
    counters = {'p': 0, 't': 0, 'all': 0}
    def visit(children):
        for ch in children:
            if ch.tag == q('sdt'):
                c = ch.find(q('sdtContent'))
                if flatten_sdt and c is not None: visit(list(c)); continue
                counters['all' if shared else 'p'] += 1            # 整个内容控件（如目录）算一个元素
                continue
            if ch.tag == q('customXml'): visit(list(ch)); continue
            if ch.tag not in (q('p'), q('tbl')): continue
            kind = 'p' if ch.tag == q('p') else 't'
            new = is_new_para(ch, author, loose) if kind == 'p' else is_new_table(ch, author)
            if new:
                if out: out[-1][3].append(ch)
                continue
            if shared: idx = counters['all']; counters['all'] += 1
            else: idx = counters[kind]; counters[kind] += 1
            out.append((kind, idx, ch, []))
    visit(list(body))
    return out

def calibrate(body, author, expect):
    """expect: {(kind, idx)}，来自日志清单。选命中率最高的编号方式。"""
    if not expect: return 'A_shared_flat', None
    scores = {}
    for name, cfg in SCHEMES.items():
        bl = {(k, i): el for k, i, el, _ in blocks(body, author, **cfg)}
        hit = 0
        for k, i in expect:
            el = bl.get((k, i))
            if el is None: continue
            if k == 'p' and views(el, author)[0].strip(): hit += 1
            elif k == 't': hit += 1
        scores[name] = round(hit / len(expect), 4)
    best = max(scores, key=scores.get)
    return best, scores

# ---------- 章节 ----------
def heading_styles(z):
    lv = {}
    try: st = etree.fromstring(z.read('word/styles.xml'))
    except KeyError: return lv
    for s in st.iter(q('style')):
        sid = s.get(q('styleId')); name = (s.find(q('name')).get(q('val')) if s.find(q('name')) is not None else '').lower()
        ol = s.find(q('pPr') + '/' + q('outlineLvl'))
        if ol is not None: lv[sid] = int(ol.get(q('val')))
        else:
            m = re.match(r'(?:heading|标题)\s*(\d)', name)
            if m: lv[sid] = int(m.group(1)) - 1
    return lv

def para_level(p, hs):
    ppr = p.find(q('pPr'))
    if ppr is None: return None
    ol = ppr.find(q('outlineLvl'))
    if ol is not None: return int(ol.get(q('val')))
    ps = ppr.find(q('pStyle'))
    return hs.get(ps.get(q('val'))) if ps is not None else None

# ---------- 日志 ----------
def load_logs(path):
    files = {}
    if path and os.path.isdir(path):
        for root, _, fs in os.walk(path):
            for f in fs: files[os.path.relpath(os.path.join(root, f), path).replace(os.sep, '/')] = os.path.join(root, f)
        read = lambda k: open(files[k], encoding='utf-8').read()
    elif path:
        z = zipfile.ZipFile(path)
        for n in z.namelist(): files[re.sub(r'^[^/]*?/(?=round-)', '', n)] = n
        read = lambda k: z.read(files[k]).decode('utf-8')
    else: return {}, set()
    rounds, expect = {}, set()
    for R in range(1, 10):
        wk = next((k for k in files if k.endswith(f'round-{R}/worklist.jsonl')), None)
        ek = next((k for k in files if k.endswith(f'round-{R}/exec.jsonl')), None)
        if not wk: continue
        wl = [json.loads(l) for l in read(wk).splitlines() if l.strip()]
        written, items = set(), {}
        for w in wl:
            m = re.fullmatch(r'docx/(p|t)/(\d+)', w['loc'])
            if m: expect.add((m.group(1), int(m.group(2))))
            items.setdefault(w['loc'], w)
            if w['disposition'] == 'changed':
                for c in w['cited_locations']: written.add(c); items.setdefault(c, w)
        if ek:
            for line in read(ek).splitlines():
                if not line.strip(): continue
                r = json.loads(line); it = r.get('item') or {}
                if it.get('type') != 'command_execution' or r.get('type') != 'item.completed': continue
                if 'apply' not in it.get('cli_mentions', []) or '--dry-run' in it.get('flags', []) or '--help' in it.get('flags', []): continue
                for l in (it.get('output') or {}).get('locations') or []:
                    if l.startswith('docx/'): written.add(l)
                for l in it.get('locations') or []:
                    if l.startswith('docx/'): written.add(l)
        rounds[R] = {'written': written, 'items': items}
    return rounds, expect

def element_of(loc):
    m = re.match(r'(docx/(?:p|t)/\d+)', loc); return m.group(1) if m else loc


def display_slot(unit):
    """R0 displays ten preceding original characters; keep Chinese punctuation in this CSV field."""
    sentence = unit['text']
    start = unit['start'] - unit['sentence_start']
    slots = direct_units.skeleton(sentence)[1]
    previous = max((s['end'] for s in slots if s['end'] <= start), default=0)
    prefix = sentence[previous:start]
    for a, b in reversed(direct_units.period_spans(prefix)):
        prefix = prefix[:a] + '⟨T⟩' + prefix[b:]
    return re.sub(r'\s', '', prefix)[-10:].replace('⟨T⟩', '')

# ---------- 真值 ----------
LABELS = {
    "keep": {"keep", "kept", "unchanged", "retain", "preserve", "保留", "不改", "不更新", "保持", "应保留"},
    "update": {"update", "change", "replace", "modify", "更新", "应更新", "修改"},
    "delete": {"delete", "remove", "deleted", "删除", "移除", "应删除"},
}


def norm(value):
    return re.sub(r"\s", "", unicodedata.normalize("NFKC", value or ""))


def records(path):
    path = Path(path)
    with path.open(encoding="utf-8-sig", newline="") as stream:
        if path.suffix.lower() == ".csv":
            return list(csv.DictReader(stream))
        if path.suffix.lower() == ".jsonl":
            return [json.loads(line) for line in stream if line.strip()]
        data = json.load(stream)
    if isinstance(data, dict):
        data = next((data[k] for k in ("items", "positions") if k in data), None)
    if not isinstance(data, list):
        raise ValueError(f"{path.name}: expected a list of annotations")
    return data


def pick(row, *keys, default=""):
    return next((row[k] for k in keys if k in row and row[k] is not None), default)


def native_key(locator):
    if not isinstance(locator, dict) or locator.get('part', 'word/document.xml') != 'word/document.xml':
        return None
    if 'paragraph' in locator:
        return ('p', locator['paragraph'])
    if all(k in locator for k in ('table', 'row', 'cell')):
        return ('c', locator['table'], locator['row'], locator['cell'])
    if 'table' in locator and 'row' in locator:
        return ('r', locator['table'], locator['row'])
    return None


def native_nodes(root):
    """Frozen score files number every source paragraph/table before resolving revisions, from zero."""
    for i, p in enumerate(root.iter(q('p'))):
        yield ('p', i), p
    for t, table in enumerate(root.iter(q('tbl'))):
        for rr, row in enumerate(table.findall(q('tr'))):
            yield ('r', t, rr), row
            for c, cell in enumerate(row.findall(q('tc'))):
                yield ('c', t, rr, c), cell


def bind_native(rows, originals):
    # Native paragraph offsets start at zero even inside a multi-paragraph Word cell.
    # Store its position in the cell's newline-joined text, including identical paragraphs.
    cells = collections.defaultdict(list)
    for key, (location, text) in originals.items():
        if key[0] == 'p' and location.startswith('docx/t/'):
            cells[location].append((key, text))
    cell_paragraphs = {}
    for paragraphs in cells.values():
        paragraphs.sort(key=lambda pair: pair[0][1])
        container = '\n'.join(text for _, text in paragraphs)
        offset = 0
        for key, text in paragraphs:
            cell_paragraphs[key] = (container, offset)
            offset += len(text) + 1

    bound = []
    for r in rows:
        key = native_key(r.get('native'))
        if key is None:
            bound.append(dict(r, loc='unresolved-native') if r.get('native') else r)
            continue
        location, text = originals.get(key, ('', ''))
        span = r['native']
        original = r['original']
        fields = {}
        if location and 'start' in span and 'end' in span:
            start, end = span['start'], span['end']
            if not (type(start) is int and type(end) is int and 0 <= start < end <= len(text)):
                bound.append(dict(r, loc='unresolved-native'))
                continue
            original = text[start:end]
            if key[0] == 'p' and r.get('source_kind') in {'narrative_number', 'period_expr'}:
                container, offset = cell_paragraphs.get(key, (text, 0))
                fields = dict(source_container=container, source_span=(start + offset, end + offset))
        # The frozen ruler normalizes commas, decimals and dash-encoded zeros.
        # Whole cells and rows take their displayed text from the original coordinate.
        elif location and key[0] in {'c', 'r'}:
            original = text
        # An absent physical location must not fall through to matching duplicate text elsewhere.
        bound.append(dict(r, loc=location or 'unresolved-native', original=original, **fields))
    return bound


def read_truth(path):
    result = []
    for i, row in enumerate(records(path)):
        loc = pick(row, "unit_id", "unit", "loc", "location", "original_location", "坐标", "位置")
        original = pick(row, "original", "orig", "原文", "原稿", "old_text", "old")
        standard = pick(row, "standard", "expected_text", "标准稿", "标准", "reference", "new_text", "new", default=None)
        raw = str(pick(row, "expect", "expected", "action", "期望", "类别")).strip().lower()
        action = next((k for k, labels in LABELS.items() if raw in labels), raw)
        native = row.get("old_locator")
        if native and row.get("kind") == "table_row":
            # The frozen ruler points to the label cell when it annotates the entire original row.
            native = {k: v for k, v in native.items() if k != "cell"}
            original = ""
        elif native and row.get("kind") in {"table_cell", "narrative_number", "period_expr"}:
            old = (row.get("detail") or {}).get("old") or original
            if isinstance(old, dict):
                original = old.get("value", "")
        elif row.get("old_locator") and "dimension" in row:
            # The frozen ruler also has layout, heading and formatting obligations.
            continue
        result.append({"id": row.get("id", i + 1), "loc": loc if isinstance(loc, str) else "",
                       "original": str(original) if isinstance(original, (str, int, float)) else "",
                       "standard": str(standard) if isinstance(standard, (str, int, float)) else None,
                       "action": action, "native": native, "source_kind": row.get("kind")})
    return result


def load_truth(path):
    return read_truth(path) if path else []


def keeps(rows):
    return [{'loc': r['loc'], 'orig': norm(r['original'])} for r in rows if
            r['action'] == 'keep' or (not r['action'] and r['original'] and
            r['standard'] is not None and norm(r['original']) == norm(r['standard']))]


def truth_hit(u, elem_loc, keep):
    """真值有原文时按原文对（给了坐标的再限定在同一元素内）；只有坐标时按坐标对。"""
    t = norm(u['text'])
    for k in keep:
        here = (not k['loc']) or k['loc'] in (elem_loc, u['unit'])
        if not here: continue
        if k['orig']:
            if u['kind'] in {'number', 'audit_qualification'} and u.get('value'):
                value = norm(u['value'])
                if u['kind'] == 'number':
                    if re.search(r'(?<![\d.])' + re.escape(value) + r'(?![\d.])', k['orig']): return True
                elif value in k['orig'] or k['orig'] in value:
                    return True
                continue
            if len(t) >= 2 and (t in k['orig'] or (len(k['orig']) >= 2 and k['orig'] in t)): return True
        elif k['loc']:
            return True
    return False

# ---------- 主流程 ----------
def scan(path, author, rounds, expect, R, tau, keep):
    views.cache_clear()
    with zipfile.ZipFile(path) as z:
        doc = etree.fromstring(z.read('word/document.xml'))
        hs = heading_styles(z)
    body = doc.find(q('body'))
    authors = collections.Counter(e.get(q('author')) or '' for e in doc.iter(*(REV_INS | REV_DEL)))
    if authors and author and author not in authors:
        raise ValueError(f"{os.path.basename(path)}: 找不到指定修订作者；请核对作者名称或省略 --author 自动识别。")
    if not author:
        if not authors: return {'error': '修订稿中没有修订'}, []
        author = authors.most_common(1)[0][0]
    scheme, scores = calibrate(body, author, expect)
    if any(native_key(r.get('native')) for r in keep):
        original = deepcopy(body)
        tag = '{urn:bondbuddy:r0}source'
        for kind, idx, node, _ in blocks(original, author, **SCHEMES[scheme]):
            loc = f'docx/{kind}/{idx}'
            node.set(tag, loc)
            if kind == 't':
                rows = [r for r in node.findall(q('tr')) if not direct_units.row_is_inserted(r, author)]
                for ri, row in enumerate(rows):
                    row.set(tag, f'{loc}/r{ri}')
                    for ci, cell in enumerate(row.findall(q('tc'))):
                        cell.set(tag, f'{loc}/{ri}/{ci}')
        resolve_revisions(original, False, author)
        originals = {}
        for key, node in native_nodes(original):
            target = next((a for a in (node, *node.iterancestors()) if a.get(tag)), None)
            if target is not None:
                originals[key] = (target.get(tag), views(node, author)[0])
        keep = bind_native(keep, originals)
    keep = keeps(keep)
    written = rounds.get(R, {}).get('written') if R else None
    items = rounds.get(R, {}).get('items', {}) if R else {}
    written_elems = {element_of(l) for l in written} if written is not None else None
    units, section = [], ''
    for kind, idx, el, follow in blocks(body, author, **SCHEMES[scheme]):
        if kind == 'p':
            lvl = para_level(el, hs)
            b, a = views(el, author)
            if lvl is not None and lvl <= 2 and b.strip(): section = b.strip()[:40]
            if follow: a = a + ''.join(views(f, author)[1] for f in follow if f.tag == q('p'))
            loc = f'docx/p/{idx}'
            if b.strip() and not a.strip():
                found = [{'unit': loc, 'kind': 'paragraph', 'text': b, 'new': ''}]
            else:
                found = direct_units.deleted_units(b, a, loc=loc, ctx=direct_units.UnitContext(tau=tau))
        else:
            loc = f'docx/t/{idx}'; found = []
            rows = el.findall(q('tr'))
            row_del = 0
            old_rows = [tr for tr in rows if not direct_units.row_is_inserted(tr, author)]
            for r_i, tr in enumerate(old_rows):
                cells = tr.findall(q('tc'))
                cb = [views(tc, author) for tc in cells]
                if direct_units.row_deleted(tr, author):
                    row_del += 1
                    found.append({'unit': f'{loc}/r{r_i}', 'kind': 'row', 'text': ' | '.join(x[0].strip() for x in cb), 'new': ''})
                    continue
                for c_i, (b, a) in enumerate(cb):
                    found += direct_units.deleted_units(b, a, loc=f'{loc}/{r_i}/{c_i}', kind='cell',
                                                        ctx=direct_units.UnitContext(tau=tau, row_label=cb[0][0]))
            if old_rows and row_del == len(old_rows):
                found = [{'unit': loc, 'kind': 'table', 'text': f'{len(old_rows)} 行', 'new': ''}]
        for u in found:
            if u['kind'] == 'number':
                u = dict(u, slot_label=display_slot(u))
            if u['kind'] == 'cell_number':
                # The R0 CSV identifies the entire cell; its numeric value is already in text.
                u = dict(u, slot_label='', value='')
            w = items.get(u['unit']) or items.get(re.sub(r'#.*$', '', u['unit'])) or items.get(loc)
            u.update({'round': R or '', 'draft': os.path.basename(path), 'element': loc, 'section': section,
                      'in_logged_writes': ('' if written_elems is None else ('yes' if loc in written_elems else 'no')),
                      'item': (w or {}).get('id', ''), 'item_type': (w or {}).get('type', ''),
                      'truth_keep': ('' if not keep else ('yes' if truth_hit(u, loc, keep) else 'no'))})
            units.append(u)
    by = collections.Counter(u['kind'] for u in units)
    summ = {'draft': os.path.basename(path), 'round': R, 'author': author, 'authors': dict(authors.most_common(5)),
            'scheme': scheme, 'scheme_scores': scores,
            'scheme_warning': ('' if not scores or scores[scheme] >= 0.95 else
                               '坐标编号与日志清单对不齐，in_logged_writes 一列不可靠；删除清单本身不受影响'),
            'units': dict(by), 'total': len(units),
            'outside_logged_writes': sum(1 for u in units if u['in_logged_writes'] == 'no'),
            'truth_keep_deleted': sum(1 for u in units if u['truth_keep'] == 'yes')}
    return summ, units

def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--draft', action='append', required=True, help='轮次=修订稿路径，可重复')
    ap.add_argument('--logs'); ap.add_argument('--truth'); ap.add_argument('--author')
    ap.add_argument('--tau', type=float, default=0.6); ap.add_argument('--out', default='r0-out')
    a = ap.parse_args()
    rounds, expect = load_logs(a.logs)
    keep = load_truth(a.truth)
    os.makedirs(a.out, exist_ok=True)
    allu, summs = [], []
    for d in a.draft:
        R, path = (int(d.split('=', 1)[0]), d.split('=', 1)[1]) if re.match(r'^\d+=', d) else (None, d)
        s, u = scan(path, a.author, rounds, expect, R, a.tau, keep)
        summs.append(s); allu += u
        sys.stdout.write(json.dumps(s, ensure_ascii=False) + '\n')
    cols = ['round', 'draft', 'element', 'unit', 'kind', 'section', 'item', 'item_type', 'in_logged_writes', 'truth_keep', 'value', 'text', 'new', 'slot_label']
    with open(os.path.join(a.out, 'unit_deletions.csv'), 'w', newline='', encoding='utf-8-sig') as f:
        w = csv.DictWriter(f, fieldnames=cols, extrasaction='ignore'); w.writeheader()
        for u in allu: w.writerow({**u, 'text': u['text'][:80], 'new': u.get('new', '')[:80]})
    json.dump(summs, open(os.path.join(a.out, 'summary.json'), 'w', encoding='utf-8'), ensure_ascii=False, indent=1)
    sys.stdout.write(f'共 {len(allu)} 个删除单元 → {os.path.join(a.out, "unit_deletions.csv")}\n')

if __name__ == '__main__':
    sys.stdout.reconfigure(errors='backslashreplace')
    main()
