"""Run synthetic replay: python -m tests.financial_checker.replay --output PATH."""
import argparse
import copy
import hashlib
import json
import time
from pathlib import Path
from .fixtures import generate, mechanisms, TRANSFORMS
from .oracle import score
from .raw_sources import from_fixture


def replay():
    from bondbuddy_file_authoring import financial_occurrences as f
    totals = dict(corrected=0, broken=0, unresolved=0, maintained_correct=0, maintained_wrong=0, total=0)
    cases = []
    transactions = dict(committed=0,rolled_back=0,unresolved=0)
    timing = dict(source_cold_seconds=0,review_warm_seconds=0,total_seconds=0)
    started = time.perf_counter()
    generated = [(transform, case, generate(transform=transform, case=case,
                 stable=353 if transform == 'identity' and case == 'correct' else 0))
                 for transform in TRANSFORMS for case in ('update', 'correct', 'missing', 'ambiguous')]
    generated += [(fixture.root_cause, case, fixture) for case in ('update', 'correct', 'missing', 'ambiguous')
                  for fixture in mechanisms(case=case)]
    for transform, case, fixture in generated:
            root = fixture.original._element
            original = copy.deepcopy(root)
            layouts = [{'file': 'original.docx', 'blocks': f.layout_document(root.body)},
                       {'file': 'notes.docx', 'financial': True, 'blocks': f.layout_document(fixture.source._element.body)}]
            plan = f.build_plan(fixture.data, layouts)
            model = score(original, root, fixture.answers)
            report = f.repair_document(root, plan, 'Synthetic regression',from_fixture(fixture))
            for group in report.get('groups',[]):transactions[group['status']]+=1
            for key in timing:timing[key]+=report.get('repair_timing',{}).get(key,0)
            result = score(original, root, fixture.answers)
            for key in totals: totals[key] += result[key]
            cases.append({'transform': transform, 'case': case, 'model': {k:v for k,v in model.items() if k != 'positions'},
                          'host': {k:v for k,v in result.items() if k != 'positions'},
                          'failures': [p for p in result['positions'] if p['verdict'] in ('broken', 'unresolved', 'maintained_wrong')],
                          'denominator': report['total']})
    oracle_hashes = {name: hashlib.sha256(Path(__file__).with_name(name).read_bytes().replace(b'\r\n', b'\n')).hexdigest()
                     for name in ('fixtures.py', 'oracle.py')}
    return {'schema': 'synthetic-financial-score-v1', 'oracle_sha256': oracle_hashes, 'totals': totals, 'cases': cases,
            'transactions':transactions,'repair_timing':{key:round(value,3) for key,value in timing.items()},
            'elapsed_seconds': round(time.perf_counter()-started, 3), 'generalization': 'unproven; private holdout not scored'}


if __name__ == '__main__':
    parser = argparse.ArgumentParser(); parser.add_argument('--output', type=Path)
    args = parser.parse_args(); result = replay()
    if args.output: args.output.write_text(json.dumps(result, ensure_ascii=False, indent=2)+'\n', encoding='utf-8')
    print(json.dumps({k:v for k,v in result.items() if k != 'cases'}))
