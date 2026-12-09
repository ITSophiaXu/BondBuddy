"""Build the separate material-evidence view for a registered case."""
import json
import sys
import zipfile
from collections import Counter, defaultdict
from pathlib import Path

from .ledger import check_denominator
from .review_sampling import spot_check
from .publish import encoded, jsonlines, publish, sha

VERSION = 'eval-evidence-2'
RECOMMENDATION = {'A1': 'no_entry', 'A2': 'no_entry', 'A3': 'missing',
                  'A4': 'erratum_candidate', 'A5': 'unresolved', 'A5-身份': 'unresolved',
                  'A1-候选': 'unresolved', 'candidate_support': 'unresolved'}


def read(path):
    return json.loads(Path(path).read_bytes())


def source_rows(job, frozen):
    if not job.get('input_path'):
        return ([{'item_id': item['id'], 'evidence_kind': 'number'} for item in frozen['items']
                 if item['dimension'] == 'number' and item['expect'] in {'change', 'insert', 'delete'}], {})
    config = read(job['input_path'])
    def load_part(spec):
        path = Path(spec['path'])
        if sha(path.read_bytes()) != spec['sha256']:
            raise ValueError('EVIDENCE_REVIEW_ARCHIVE_MISMATCH')
        if spec.get('member'):
            with zipfile.ZipFile(path) as archive:
                raw = archive.read(spec['member'])
        else:
            raw = path.read_bytes()
        return json.loads(raw), sha(raw)
    draft, draft_sha = load_part(config['draft'])
    digits, digit_sha = load_part(config['numeric'])
    texts, text_sha = load_part(config['text'])
    required = sorted((m['role'], m['sha256']) for m in job['materials'])
    registered = sorted((m['role'], m['sha256']) for m in draft['materials'] if m['role'] != 'historical')
    if (draft['expected_sha256'] != job['expected_sha256'] or draft['case_id'] != job['case_id']
            or texts['source_draft_sha256'] != draft_sha or required != registered
            or [m['sha256'] for m in draft['materials'] if m['role']=='historical'] != [frozen['sources']['historical_sha256']]):
        raise ValueError('EVIDENCE_REVIEW_SOURCE_MISMATCH')
    rows = [dict(row,evidence_kind='number') for row in digits['items']] + [
        dict(row,evidence_kind='text') for row in texts['rows']]
    text_order_ok = all(row['text_row'] == index and row['row'] == len(digits['items']) + index
                        for index, row in enumerate(texts['rows'], 1))
    if not text_order_ok or [key(row) for row in draft['items']] != [key(row) for row in rows]:
        raise ValueError('EVIDENCE_REVIEW_OCCURRENCE_MISMATCH')
    return rows, {'draft_sha256':draft_sha, 'numeric_sha256':digit_sha, 'text_sha256':text_sha,
                  'archive_sha256':{k:config[k]['sha256'] for k in ('draft','numeric','text')}}


def key(row):
    return (row['item_id'], json.dumps(row.get('selector') or None, sort_keys=True))


def fixed_positions(job):
    if not job.get('fixed_path'):
        return {}, []
    ref = read(job['fixed_path'])
    if ref['case_id'] != job['case_id'] or ref['expected_sha256'] != job['expected_sha256']:
        raise ValueError('EVIDENCE_FIXED_SOURCE_MISMATCH')
    found = {}
    for entry in ref['rows']:
        if (key(entry) in found or entry['class'] not in RECOMMENDATION or not entry.get('evidence')
                or not entry.get('reviewer') or entry['reviewer'] == 'codex-auto'):
            raise ValueError('EVIDENCE_FIXED_POSITION_INVALID')
        found[key(entry)] = entry
    return found, ref['rows']


def formula_definitions(job):
    path = Path(job['source_directory']) / 'evidence-formulas.json'
    if not path.is_file():
        return [], None
    raw = path.read_bytes()
    registration = json.loads(raw)
    if (registration.get('case_id') != job['case_id'] or
            registration.get('expected_sha256') != job['expected_sha256']):
        raise ValueError('EVIDENCE_FORMULA_CASE_MISMATCH')
    materials = {m['sha256'] for m in job['materials']}
    rules = registration['rules']
    for rule in rules:
        definition = rule.get('definition') or {}
        operands = rule.get('inputs') or []
        if (not rule.get('label') or rule.get('op') not in {'sum','difference','share','growth'}
                or definition.get('material_sha256') not in materials or not definition.get('location')
                or len(operands) < 2 or not all(isinstance(x,dict) and x.get('label') for x in operands)):
            raise ValueError('EVIDENCE_FORMULA_DEFINITION_INVALID')
    return rules, sha(raw)


def output_summary(records):
    if records is None:
        return {'assessed': False, 'counts': None, 'unassessed': None}
    frequencies = Counter(r['class'] for r in records)
    codes = ('B1','B2','B3','B4','B5')
    if set(frequencies) - {*codes,'unassessed'}:
        raise ValueError('EVIDENCE_OUTPUT_CLASS_UNKNOWN')
    return {'assessed':True, 'counts':{k:frequencies[k] for k in codes}, 'unassessed':frequencies['unassessed']}


def read_output_changes(job, *, binding=None):
    from .score_binding import ruler_binding
    from scripts.eval.compare_scorecards import verified_sidecars
    changes = Path(job['changes_path']).resolve()
    directory = changes.parent
    card = read(directory.parent / 'scorecard.json')
    if (changes.name != 'changes.jsonl' or card['case_id'] != job['case_id'] or
            not card['changes_ref'].endswith('/' + directory.name + '/changes.jsonl')):
        raise ValueError('EVIDENCE_SCORE_GENERATION_MISMATCH')
    snapshots = verified_sidecars(directory, with_text=True)
    evidence = json.loads(snapshots['evidence.json'])
    if evidence.get('output_sha256') != sha(Path(job['output_docx']).read_bytes()):
        raise ValueError('EVIDENCE_SCORED_DOCUMENT_MISMATCH')
    receipt = ruler_binding(job, card, directory.name)
    if binding is not None:
        binding.update(receipt)
    return [json.loads(line) for line in snapshots['changes.jsonl'].splitlines() if line.strip()]


def cleared_amount(request, old_value, ctx):
    """Distinguish a cleared required amount from a missing target or a displayed zero."""
    from decimal import Decimal
    import re
    from .number_support import _convert, _physical_amount, _site
    original = request['old_locator']
    current = request['output_locator']
    proof = {'old_locator':original, 'new_locator':current, 'old_amount':old_value,
             'deletion_observation':request['observation']}

    def unclear(reason):
        return {'class':'unassessed', 'needs_review':True, 'evidence':dict(proof, reason=reason)}

    def find_cell(index, locator):
        site = _site(locator)
        if not site or 'table' not in locator or site not in index:
            return None, None
        row = index[site][1]
        return row, next((c for c in row['cells'] if _site(c['locator']) == site), None)

    old_row, old_cell = find_cell(ctx.get('original_doc', {}), original)
    new_row, new_cell = find_cell(ctx['output_doc'], current)
    if new_cell is None or new_cell['text'].strip():
        return unclear('cleared_amount_not_physically_confirmed')
    if old_cell is None or not any(c.isdigit() for c in old_cell['text']):
        return unclear('original_financial_cell_has_no_literal_amount')
    old = _physical_amount(original, ctx, 'original')
    if not old or not old['unit'] or not old_value.get('unit') or _convert(old_value['value'],old_value['unit'],old['unit']) != Decimal(old['value']):
        return unclear('original_financial_amount_or_unit_unconfirmed')
    proof['old_physical'] = old
    def identity_before_amount(row, locator):
        descriptions = []
        for cell in row['cells']:
            if cell['locator']['cell'] >= locator['cell']:
                break
            value = ''.join(cell['text'].split())
            if not any(ch.isalpha() for ch in value):
                continue
            if re.fullmatch(r'[+−(（-]?[\d,.]+[)）]?(?:万元|亿元|元|倍|年|月|日)', value):
                continue
            descriptions.append(value)
        return descriptions

    original_identity = identity_before_amount(old_row, original)
    output_identity = identity_before_amount(new_row, current)
    proof.update(original_row_identity=original_identity, output_row_identity=output_identity)
    if not original_identity or original_identity != output_identity:
        return unclear('financial_row_identity_changed')
    for cell in new_row['cells']:
        loc = cell['locator']
        if _site(loc) == _site(current):
            continue
        alternate = _physical_amount(loc, ctx, 'output')
        if alternate and alternate['unit'] and _convert(alternate['value'],alternate['unit'],old['unit']) == Decimal(old['value']):
            proof['other_location'] = loc
            return unclear('same_row_amount_at_another_location')
    return {'class':'B4', 'evidence':dict(proof, reason='required_financial_amount_cleared')}



def assess_changes(records, evidence_rows, frozen_items, ctx, target_rows):
    from .number_support import _canon_label, _site, numeric_output
    classes = {r['item_id']:r['class'] for r in evidence_rows if r['kind'] == 'number'}
    monetary_units = {'CNY', 'CNY_10K', 'CNY_100M', '元', '万元', '亿元'}
    financial_tables, financial_rows, financial_amounts = set(), set(), set()
    for change in records:
        old = (change.get('detail') or {}).get('old') or {}
        loc = change.get('old_locator') or {}
        if change.get('kind') not in {'table_cell','narrative_number'} or old.get('value') is None:
            continue
        iid = change.get('item_id', change.get('id'))
        anchor = change.get('anchor') or (frozen_items.get(iid) or {}).get('anchor') or {}
        label = _canon_label(anchor.get('row_label') or anchor.get('metric_label') or '')
        metric = ctx['aliases'].get(label, label)
        target = (target_rows.get(iid) or {}).get('gold_locator')
        if not (old.get('unit') in monetary_units or label in ctx['aliases'] or metric in ctx['buckets']
                or metric in ctx['formulas'] or _site(target) in ctx['positions'] or change.get('required_financial')):
            continue
        financial_amounts.add(iid)
        if change.get('expect') in {'retain','change','insert'} and 'table' in loc:
            table = (loc.get('part'), loc['table'])
            financial_tables.add(table)
            if 'row' in loc:
                financial_rows.add((*table, loc['row']))
    assessed = []
    for change in records:
        iid = change.get('item_id', change.get('id'))
        item = {**frozen_items.get(iid, {}), **change}
        disposition = change.get('state') or change.get('status') or change.get('verdict')
        actual = change.get('actual')
        deleted = actual in {'removed', 'deleted'} or change.get('deleted', False)
        old_location = change.get('old_locator') or {}
        physical_table = (old_location.get('part'), old_location.get('table'))
        kind = item.get('kind')
        financial_structure = ((kind in {'table_shape','table'} and physical_table in financial_tables) or
                               (kind in {'table_row', 'row'} and (*physical_table, old_location.get('row')) in financial_rows))
        numeric = item.get('dimension') == 'number' and kind != 'period_expr'
        if not (numeric or financial_structure or change.get('required_financial')):
            continue
        required = change.get('required_financial', item.get('expect') in {'retain', 'change', 'insert'})
        detail = change.get('detail') or {}
        old_amount = detail.get('old') or {}
        observed = detail.get('new') or change.get('observed') or {}
        cleared = (kind == 'table_cell' and numeric and item.get('expect') in {'retain','change'}
                   and actual == 'changed' and old_amount.get('value') is not None and observed.get('blank') is True)
        if numeric and (deleted or cleared) and iid not in financial_amounts:
            continue
        raw_state = change.get('raw_state',disposition)
        mismatch_states = {'changed_wrong','extra_change','extra_addition','soft_value_mismatch'}
        eligible = (cleared or raw_state in mismatch_states or disposition in mismatch_states or
                    change.get('soft_value_mismatch') or
                    (classes.get(iid) in {'A3','A4','A5','A5-身份','A1-候选'} and actual in {'changed','added','deleted','removed'}) or
                    (deleted and required))
        if not eligible:
            continue
        request = {**change, **observed, 'output_locator':change.get('locator') or change.get('output_locator'),
                   'target_row':target_rows.get(iid, {}), 'deleted':deleted, 'required_financial':required,
                   'physical_observation':bool(old_location and (change.get('detail') or {}).get('old') is not None),
                   'observation':{'old_locator':old_location, 'actual':actual, 'state':disposition}}
        result = cleared_amount(request, old_amount, ctx) if cleared else numeric_output(request, item, ctx)
        assessed.append({'item_id':iid, 'output_locator':request['output_locator'], 'old_locator':old_location,
                         'judge':'codex-auto', 'scored_observation':{'raw_state':raw_state, 'state':disposition,
                         'ignored':change.get('ignored', False), 'actual':actual}, **result})
    return assessed


def build(job):
    from .number_support import build_material_context, numeric_row
    from .text_support import build_text_context, text_row

    frozen = read(job['expected_path'])
    frozen_items = {item['id']:item for item in frozen['items']}
    inputs, inputs_hashes = source_rows(job, frozen)
    fixed, fixed_rows = fixed_positions(job)
    formulas, formula_sha = formula_definitions(job)
    if formula_sha:
        inputs_hashes['formula_definitions_sha256'] = formula_sha
    numeric_ctx = build_material_context(job['materials'], frozen['target']['stock'], job['gold_path'], job['historical_path'],
                                         core_path=job.get('core_path'), output_docx=job.get('output_docx'), formulas=formulas)
    period_amounts = None
    amount_results = {}
    if any(frozen_items.get(row['item_id'], {}).get('kind') == 'period_expr' for row in inputs):
        from .period_support import prepare_period_amounts
        from .period_support import period_row
        draft_numbers = {r['item_id']:r for r in inputs if r['evidence_kind'] == 'number'}
        for iid, item in frozen_items.items():
            if item.get('kind') not in {'narrative_number','table_cell'} or item.get('dimension') != 'number':
                continue
            raw = draft_numbers.get(iid, {'item_id':iid})
            amount_results[iid] = numeric_row(raw,item,numeric_ctx)
        period_amounts = prepare_period_amounts([{'item_id':iid, **result} for iid,result in amount_results.items()])
    text_ctx = build_text_context(job['materials']) if any(r['evidence_kind'] == 'text' for r in inputs) else None
    rows = []
    for index, raw in enumerate(inputs, 1):
        iid = raw['item_id']
        kind = raw['evidence_kind']
        item = frozen_items.get(iid, {})
        confirmed = fixed.get(key(raw))
        if confirmed:
            result = confirmed
        elif kind == 'text':
            result = text_row(raw, item, text_ctx)
        elif kind == 'number' and item.get('kind') == 'period_expr':
            result = period_row(raw, item, numeric_ctx, period_amounts)
        elif kind == 'number' and item.get('dimension') == 'number':
            result = amount_results[iid] if iid in amount_results else numeric_row(raw, item, numeric_ctx)
        else:
            raise ValueError('EVIDENCE_ROW_NOT_BOUND')
        outcome = {'候选支持':'candidate_support', 'A3候选':'A3'}.get(result['class'], result['class'])
        if outcome not in RECOMMENDATION or not result.get('evidence'):
            raise ValueError('EVIDENCE_CLASS_OR_PROOF_MISSING')
        row = {'row_number':index, 'item_id':iid, 'selector':raw.get('selector'), 'kind':kind,
               'class':outcome,'recommended_status':RECOMMENDATION[outcome],
               'method':confirmed['reviewer'] if confirmed else 'codex-auto', 'evidence':result['evidence']}
        if kind == 'text':
            row.update(group=raw.get('group'), group_id=raw.get('group_id'),
                       target_locator=raw.get('new_locator'), original_locator=raw.get('old_locator'))
        else:
            row.update(target_locator=raw.get('gold_locator') or item.get('anchor'), v11_source=item.get('source'),
                       v11_strength=item.get('strength'), target=raw.get('display_value') or item.get('new'))
            previous = row['v11_source'] == 'found'
            supported = outcome in {'A1', 'A2'}
            row['v11_comparison'] = ('both' if previous else 'ledger_only') if supported else ('v11_only' if previous else 'neither')
            row['comparison_reason'] = row['evidence'].get('reason', 'human_reviewed_position')
        rows.append(row)
    check_denominator(inputs, rows)
    if [key(r) for r in inputs] != [key(r) for r in rows]:
        raise ValueError('EVIDENCE_SELECTOR_MISMATCH')
    ledger_name = job['case_id'] + '.jsonl'
    ledger = jsonlines(rows)
    totals = Counter((r['kind'],r['class']) for r in rows)
    stats = {'rows':len(rows), 'distinct_ids':len({r['item_id'] for r in rows}),
             'class_counts':{k:dict((s,n) for (t,s),n in totals.items() if t==k) for k in ('number','text')},
             'recommended_status':dict(Counter(r['recommended_status'] for r in rows))}
    changes = []
    output_binding = {}
    if job.get('changes_path'):
        from .number_support import _doc_index
        numeric_ctx['original_doc'] = _doc_index(numeric_ctx['alignment_input'][0])
        records = read_output_changes(job, binding=output_binding)
        changes = assess_changes(records, rows, frozen_items, numeric_ctx, {r['item_id']:r for r in inputs if r['evidence_kind']=='number'})
    base = job['case_id'] + '/'
    groups = defaultdict(Counter)
    comparison = Counter()
    for r in rows:
        if r['kind'] == 'text':
            groups[r['group']][r['class']] += 1
        else:
            comparison[(r['v11_comparison'], r['comparison_reason'])] += 1
    stats['text_groups'] = groups
    stats['v11_comparison'] = {k:dict((c,v) for (p,c),v in comparison.items() if p==k)
                               for k in ('both','v11_only','ledger_only','neither')}
    stats['output_evidence'] = output_summary(changes if job.get('changes_path') else None)
    review = [r for r in rows if r['class'] in {'A4','A5','A5-身份','A1-候选','candidate_support'} or
              (r['kind']=='text' and r['class']=='A3') or r['evidence'].get('needs_review')]
    review.extend(c for c in changes if c['class'] in {'B5','unassessed'})
    identity = {'case_id':job['case_id'], 'expected_sha256':job['expected_sha256'],
                'historical_sha256':frozen['sources']['historical_sha256'], 'gold_sha256':frozen['sources']['gold_sha256'],
                'materials':[{'role':m['role'],'sha256':m['sha256']} for m in job['materials']]}
    sample, sample_count, prior = spot_check(rows, sha(ledger), identity, job.get('previous_ledger'))
    inputs_hashes.update(prior)
    artifacts = {ledger_name:ledger,base+'summary.json':encoded(stats),
                 base+'review.jsonl':jsonlines(review),
                 base+'spot-check.md':sample}
    if job.get('changes_path'):
        artifacts[base+'output-evidence.jsonl'] = jsonlines(changes)
    if fixed_rows:
        artifacts[base+'fixed-positions.jsonl'] = jsonlines(fixed_rows)
    meta = {'tool_version':VERSION, 'case_id':job['case_id'],'expected_sha256':job['expected_sha256'],
            'historical_sha256':frozen['sources']['historical_sha256'],'gold_sha256':frozen['sources']['gold_sha256'],
            'materials':[{'role':m['role'],'sha256':m['sha256']} for m in job['materials']],
            'inputs':inputs_hashes,'files':{name:sha(content) for name,content in artifacts.items()},
            'fixed_positions':len(fixed_rows),'review_rows':len(review),'spot_check_rows':sample_count}
    if output_binding:
        meta['output_ruler_binding'] = output_binding
    for field in ('core_path','fixed_path','changes_path','output_docx'):
        if job.get(field):
            meta['inputs'][field.removesuffix('_path') + '_sha256'] = sha(Path(job[field]).read_bytes())
    sources_dir = Path(__file__).parent
    tool_files = sorted(p for p in sources_dir.glob('*.py') if not p.name.startswith('test_'))
    tool_files.append(sources_dir.parent / 'evidence.mjs')
    meta['tool_sha256'] = sha(encoded({p.name:sha(p.read_bytes().replace(b'\r\n', b'\n')) for p in tool_files}))
    artifacts[base+'manifest.json'] = encoded(meta)
    publish(job['directory'],ledger_name,artifacts)
    return {'rows':len(rows),'ledger_sha256':sha(ledger),'review_rows':len(review),'spot_check_rows':sample_count}


if __name__ == '__main__':
    print(json.dumps(build(json.load(sys.stdin))))
