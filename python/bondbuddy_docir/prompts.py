"""User prompt files: human-editable Markdown -> {"global": str, "by_chapter": {title: str}}.

File format (see prompts/user_prompt.*.md):

    # 任意标题（忽略）
    <!-- 注释（忽略，不会传给 Agent） -->
    ## 全局要求
    对所有章节生效的要求……
    ## 第四节
    只对第四节生效的要求……

Rules
- "## 全局要求" / "## 全局" (case/space-insensitive) is the global prompt.
- Every other "## <heading>" is a per-chapter prompt; the heading is matched to chapter titles later
  (tasks.match_chapter_prompts), so "第四节" and "第四节 发行人基本情况" both work.
- HTML comments are removed so authors can keep instructions for humans in the same file.
"""
from __future__ import annotations

import re
from pathlib import Path

GLOBAL_KEYS = {"全局要求", "全局", "global"}


def parse_user_prompt_md(text: str) -> dict:
    # Drop <!-- ... --> blocks first: they are notes for human authors only.
    text = re.sub(r"<!--.*?-->", "", text, flags=re.S)
    result = {"global": "", "by_chapter": {}}
    current = None          # None = before the first "##" heading (ignored, e.g. the "# title" line)
    buf: list[str] = []

    def flush():
        body = "\n".join(buf).strip()
        if current is None or not body:
            return
        if current in GLOBAL_KEYS:
            result["global"] = (result["global"] + "\n" + body).strip()
        else:
            # Same heading written twice -> concatenate instead of silently overwriting.
            prev = result["by_chapter"].get(current)
            result["by_chapter"][current] = f"{prev}\n{body}" if prev else body

    for line in text.splitlines():
        m = re.match(r"^##\s+(.+?)\s*$", line)
        if m:
            flush()
            heading = m.group(1).strip()
            current = heading.lower() if heading.lower() in GLOBAL_KEYS else heading
            buf = []
        elif not line.startswith("# "):     # "# title" lines are not part of any prompt
            buf.append(line)
    flush()
    return result


def metrics_status(text: str) -> dict:
    """Count formula rows by status in a metrics table (prompts/metrics.md): {"原稿公式": n, "待确认": n, ...}."""
    text = re.sub(r"<!--.*?-->", "", text, flags=re.S)
    counts: dict[str, int] = {}
    section = None
    for line in text.splitlines():
        if line.startswith("## "):
            section = line[3:].strip()
            continue
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        if section == "公式表" and len(cells) >= 6 and cells[0] not in ("指标", "") and not set(cells[0]) <= set("-"):
            counts[cells[4]] = counts.get(cells[4], 0) + 1
    return counts


def load_user_prompt(value: dict | None, base_dir: Path) -> dict:
    """Accept either an inline object {"global", "by_chapter"} or {"file": "relative/or/absolute.md"}."""
    if not value:
        return {"global": "", "by_chapter": {}}
    if "file" in value:
        path = Path(value["file"])
        path = path if path.is_absolute() else (base_dir / path).resolve()
        parsed = parse_user_prompt_md(path.read_text(encoding="utf-8"))
        parsed["source_file"] = str(path)       # recorded so a run can be traced back to the exact file
        return parsed
    return {"global": value.get("global", ""), "by_chapter": dict(value.get("by_chapter", {}))}
