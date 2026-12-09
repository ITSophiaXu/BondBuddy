"""Shared data-only edit policy for direct DOCX update tasks.

An update run that only slides the reporting window may change numbers,
amounts, percentages, units, period wording and comparison direction words,
but must keep every other narrative character of the source. This module
provides one normalization so the sandbox tool gate (direct_batch.apply)
and the host audit (direct_paragraph_audit) accept exactly the same edits.

The policy object is host-authored inside input.json:
  {"mode": "data_only",
   "dropped_period_ends": ["2020-12-31", "2023-03-31"],
   "added_period_ends":   ["2023-12-31"],
   "target_period_ends":  ["2021-12-31", "2022-12-31", "2023-12-31"]}
Period ends use ISO dates; a bare-year mention ("2020年/2020年度/2020年末")
matches a December end, "2023年1-3月"/"2023年3月末" match a March end.
"""
from __future__ import annotations

import re
from difflib import SequenceMatcher

# 明确的期间表述：2023年 / 2023年度 / 2023年末 / 2023年6月末 / 2023年1-6月
PERIOD = re.compile(
    r'(20[0-4][0-9])\s*年(?:\s*1\s*[-–—至~]\s*([0-9]{1,2})\s*月(?:末|份)?'
    r'|\s*([0-9]{1,2})\s*月(?:末|份)?|度|末|初)?')
# 相对期间词：随数据窗口滑动，视为数据 token
RELATIVE = re.compile(r'最近一期(?:末)?|最近三年(?:及一期)?|近三年(?:及一期)?|报告期(?:各期)?(?:内|末|初)?')
NUMBER = re.compile(r'[0-9０-９][0-9０-９,，.．]*')
COMPARE = re.compile(r'增加|减少|上升|下降|增长|下滑|提高|降低|高于|低于|上涨|下跌|扩大|缩小|改善|恶化|由负转正|由正转负|持平')
UNIT = re.compile(r'万元|亿元|百万元|千元|个百分点|[%％‰]|万平方米|平方米|万公里|公里|万吨|标准吨|吨|亩|千瓦时|千瓦|兆瓦|车次|倍')
SENTENCE_SPLIT = re.compile(r'(?<=[。；;！!？?：:])|\n')
STRIP = re.compile(r'[\s,，、.。；;！!？?：:()（）【】\[\]"“”\'‘’\-—–－/%％·略]+')

MAX_VIOLATIONS = 20


def skeleton(text: str) -> str:
    """Normalize data tokens so two texts with identical narrative compare equal."""
    s = PERIOD.sub('§P', text)
    s = RELATIVE.sub('§P', s)
    s = NUMBER.sub('§N', s)
    s = COMPARE.sub('§C', s)
    s = UNIT.sub('§U', s)
    s = re.sub(r'[-—–－/]+', '§N', s)      # 表格占位符“-”“/”视同数据
    s = re.sub(r'\s+', '', s)
    s = re.sub(r'(§[PN])+', '§N', s)        # 期间/数字串联（列举）折叠为一个 token
    return s


def residual(text: str) -> str:
    """The narrative characters that a data-only edit must preserve."""
    s = PERIOD.sub('', text)
    s = RELATIVE.sub('', s)
    s = NUMBER.sub('', s)
    s = COMPARE.sub('', s)
    s = UNIT.sub('', s)
    return STRIP.sub('', s)


def period_mentions(text: str) -> list[tuple[int, int | None]]:
    """Explicit (year, month|None) mentions; None means an annual/bare-year form."""
    out = []
    for m in PERIOD.finditer(text):
        month = m.group(2) or m.group(3)
        out.append((int(m.group(1)), int(month) if month else None))
    return out


def match_period(mention: tuple[int, int | None], ends: list[str]) -> bool:
    year, month = mention
    for end in ends:
        m = re.match(r'(\d{4})-(\d{2})', str(end))
        if not m:
            continue
        if year == int(m.group(1)) and (month == int(m.group(2)) or (month is None and int(m.group(2)) == 12)):
            return True
    return False


def sentences(text: str) -> list[str]:
    return [s.strip() for s in SENTENCE_SPLIT.split(text) if s and s.strip()]


def valid_policy(policy) -> bool:
    return (isinstance(policy, dict) and policy.get('mode') == 'data_only'
            and all(isinstance(policy.get(k), list) for k in
                    ('dropped_period_ends', 'added_period_ends', 'target_period_ends')))


def check_rewrite(old: str, new: str, policy: dict) -> list[dict]:
    """Sentence-level data-only check of one old→new replacement.

    Allowed: identical narrative skeleton; removal of sentences whose explicit
    periods all slid out of the window; insertion of sentences whose explicit
    periods all belong to the new window. Everything else is a violation.
    """
    if skeleton(old) == skeleton(new):
        return []
    old_sentences, added = sentences(old), sentences(new)
    removed = []
    for s in old_sentences:                       # 1) 骨架完全一致的句子两两抵销
        key = skeleton(s)
        for i, a in enumerate(added):
            if skeleton(a) == key:
                added.pop(i)
                break
        else:
            removed.append(s)
    still_removed = []
    for s in removed:                             # 2) 叙述残文高度相似的句子视为数据改写
        base, best, score = residual(s), None, 0.84
        for i, a in enumerate(added):
            ratio = SequenceMatcher(None, base, residual(a)).ratio()
            if ratio > score:
                best, score = i, ratio
        if best is not None:
            added.pop(best)
        else:
            still_removed.append(s)
    violations = []
    dropped = policy.get('dropped_period_ends') or []
    allowed_new = (policy.get('added_period_ends') or []) + (policy.get('target_period_ends') or [])
    for s in still_removed:                       # 3) 剩余删句仅当期间全部滑出时放行
        if len(residual(s)) <= 6:
            continue
        mentions = period_mentions(s)
        if mentions and all(match_period(m, dropped) for m in mentions):
            continue
        violations.append({'kind': 'removed_text', 'text': s[:160]})
    for s in added:                               # 4) 剩余新句仅当期间全部属于新窗口时放行
        if len(residual(s)) <= 6:
            continue
        mentions = period_mentions(s)
        if mentions and all(match_period(m, allowed_new) for m in mentions):
            continue
        violations.append({'kind': 'added_text', 'text': s[:160]})
    return violations[:MAX_VIOLATIONS]
