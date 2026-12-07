"""Run an external frozen evaluator without importing the candidate checker."""
import argparse
import hashlib
import json
import sys
from pathlib import Path


def sha(path):return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--reference',type=Path,required=True,help='Private directory with manifest.json and case expected/material review')
    parser.add_argument('--scorer',type=Path,required=True,help='Unmodified fixed evaluator checkout')
    parser.add_argument('--candidate',type=Path,required=True)
    parser.add_argument('--output',type=Path,required=True)
    args=parser.parse_args()
    manifest=json.loads((args.reference/'manifest.json').read_text(encoding='utf-8'))
    case=args.reference/manifest['case_id']
    expected=case/'expected.json';gold=Path(manifest['gold']['path']);baseline=Path(manifest['files'][0]['path'])
    if sha(expected)!=manifest['expected_sha256'] or sha(gold)!=manifest['gold']['sha256'] or sha(baseline)!=manifest['files'][0]['sha256']:
        raise ValueError('frozen_reference_hash_mismatch')
    for source in manifest['files'][2:]:
        if sha(source['path'])!=source['sha256']:raise ValueError('frozen_material_hash_mismatch')
    sys.path.insert(0,str(args.scorer));sys.path.insert(0,str(args.scorer/'python'))
    from scripts.eval.scorers.update import score
    from scripts.eval.core import draft_core
    metrics=json.loads((args.scorer/'scripts/eval/core/metric-set-core-27-v1.json').read_text(encoding='utf-8'))['metrics']
    review=case/'material-review.json'
    args.output.mkdir(parents=True,exist_ok=True)
    job={'case':{'case_id':manifest['case_id'],'pending_policy':'other'},'base_path':str(baseline),'base_sha256':sha(baseline),
         'output_paths':{'clean':str(args.candidate)},'gold_path':str(gold),'expected':{'path':str(expected),'sha256':sha(expected)},
         'core':None,'decisions':[],'ignore_sha256':hashlib.sha256(b'').hexdigest(),'stage':str(args.output),
         'scores_ref':'private://checker-regression','debug_id':'checker-regression',
         'material_review':json.loads(review.read_text(encoding='utf-8')) if review.exists() else None,
         'material_review_sha256':sha(review) if review.exists() else None}
    result=score.score_document(job,metrics=metrics,issuer_disclosure=draft_core.issuer_disclosure)
    (args.output/'scorecard.json').write_text(json.dumps(result['scorecard'],ensure_ascii=False,default=str),encoding='utf-8')
    (args.output/'binding.json').write_text(json.dumps({'scorer_commit':manifest['pr'],'candidate_sha256':sha(args.candidate),
        'expected_sha256':sha(expected),'gold_sha256':sha(gold),'material_review_sha256':job['material_review_sha256']},indent=2),encoding='utf-8')
    print(json.dumps({'scorer_commit':manifest['pr'],'scores':result['scorecard']['scores']},ensure_ascii=False,default=str))


if __name__=='__main__':main()
