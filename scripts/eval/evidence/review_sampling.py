"""Bind a follow-up review sample to its frozen predecessor."""
import json
import re
from pathlib import Path

from .ledger import stratified_sample
from .publish import sha


def sample_table(rows):
    lines = [
        '| 行号 | item_id | 类别 | 结论 | 目标定位 | 核验依据 | 复核人 | 同意或不符 | 备注 |',
        '|---:|---|---|---|---|---|---|---|---|',
    ]
    for row in rows:
        locator = json.dumps(row['target_locator'], ensure_ascii=False, separators=(',', ':')).replace('|', '&#124;')
        reason = row['evidence'].get('reason', 'human_reviewed_position').replace('|', '&#124;')
        lines.append(f"| {row['row_number']} | {row['item_id']} | {row['kind']} | {row['class']} | {locator} | {reason} | | | |")
    return ('\n'.join(lines) + '\n').encode()


def prior_sample(path, rows, identity):
    path = Path(path)
    case = identity['case_id']
    if path.name != case + '.jsonl':
        raise ValueError('EVIDENCE_PREVIOUS_CASE_MISMATCH')
    directory = path.parent / case
    metadata = (directory / 'manifest.json').read_bytes()
    manifest = json.loads(metadata)
    if any(manifest.get(k) != v for k, v in identity.items()):
        raise ValueError('EVIDENCE_PREVIOUS_INPUT_MISMATCH')
    previous = path.read_bytes()
    sample = (directory / 'spot-check.md').read_bytes()
    files = manifest['files']
    if sha(previous) != files[path.name] or sha(sample) != files[case + '/spot-check.md']:
        raise ValueError('EVIDENCE_PREVIOUS_DIGEST_MISMATCH')
    old = [json.loads(line) for line in previous.splitlines()]
    def occurrence(row):
        return row['row_number'], row['item_id'], row.get('selector'), row['kind']
    if list(map(occurrence, old)) != list(map(occurrence, rows)):
        raise ValueError('EVIDENCE_PREVIOUS_DENOMINATOR_MISMATCH')
    seen = set()
    for match in re.finditer(r'^\| (\d+) \| ([^|]+?) \|', sample.decode(), re.MULTILINE):
        index, item_id = int(match[1]), match[2]
        if index in seen or not 1 <= index <= len(old) or old[index-1]['item_id'] != item_id:
            raise ValueError('EVIDENCE_PREVIOUS_SAMPLE_MISMATCH')
        seen.add(index)
    if len(seen) != manifest['spot_check_rows']:
        raise ValueError('EVIDENCE_PREVIOUS_SAMPLE_MISMATCH')
    proof = dict(previous_ledger_sha256=sha(previous), previous_manifest_sha256=sha(metadata),
                 previous_spot_check_sha256=sha(sample), previous_sample_rows=len(seen))
    return sample, seen, proof


def spot_check(rows, ledger_sha, identity, previous_path=None):
    if previous_path is None:
        selected = stratified_sample(rows, ledger_sha)
        intro = '# 分层抽检\n\n按行号打开同包 JSONL，对照目标定位、材料证据与建议。\n\n'
        return intro.encode() + sample_table(selected), len(selected), {}
    previous, seen, proof = prior_sample(previous_path, rows, identity)
    eligible = [r for r in rows if r['row_number'] not in seen and r['class'] in {'A5-身份', 'A5'}]
    selected = stratified_sample(eligible, ledger_sha)
    proof['additional_sample_rows'] = len(selected)
    note = '\n## 本版追加抽检\n\n上表保留前版台账结论。本表按本版行号、类别和结论分层抽取，由复核人签认。\n\n'
    return previous + note.encode() + sample_table(selected), len(seen) + len(selected), proof
