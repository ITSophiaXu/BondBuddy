from bondbuddy_docir.prompts import parse_user_prompt_md
from bondbuddy_docir.tasks import match_chapter_prompts


def test_markdown_prompt_global_chapters_and_comments_removed():
    md = """# 标题会被忽略
<!-- 给人看的说明，不传给 Agent -->
## 全局要求
更新到 2025 年半年报。
## 第四节
业务数据保持原文。
## 第四节
重复标题会合并。
"""
    p = parse_user_prompt_md(md)
    assert p["global"] == "更新到 2025 年半年报。"
    assert p["by_chapter"] == {"第四节": "业务数据保持原文。\n重复标题会合并。"}
    assert "给人看" not in str(p)


def test_chapter_prompt_matching_by_prefix_and_unmatched_warning():
    chapters = [{"key": "c04", "title": "第四节发行人基本情况"}, {"key": "c05", "title": "第五节财务会计信息"}]
    mapped, unmatched = match_chapter_prompts(chapters, {"第四节 发行人基本情况": "a", "第五节": "b", "第九节": "c"})
    assert mapped == {"c04": "a", "c05": "b"}
    assert unmatched == ["第九节"]


def test_metrics_table_status_counts():
    from bondbuddy_docir.util import ROOT as PACKAGE
    from bondbuddy_docir.prompts import metrics_status
    text = (PACKAGE / "knowledge" / "common" / "metrics.md").read_text(encoding="utf-8")
    st = metrics_status(text)
    assert st.get("待确认", 0) >= 1 and sum(st.values()) >= 15     # every formula row has a status
