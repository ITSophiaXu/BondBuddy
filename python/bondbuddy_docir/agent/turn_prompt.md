<!-- 本轮指令模板（宿主填充后作为 thread.turn() 的输入）。占位符：{task_id} {chapter_title} {chapter_file} {attempt} {errors} -->
## first
请按 AGENTS.md 完成任务 {task_id}：更新章节《{chapter_title}》（文件 {chapter_file}）。
先阅读 task.json（重点：update_context 中的报告期写法与场景、periods 期间对照、prompts.user_prompt 本期要求），再阅读 GUIDE.md（本章撰写要点）、METRICS.md（指标公式）和 ORG_PROMPT.md。
完成后运行 python tools/doclint.py 直到通过，并写 out/report.json。

## retry
宿主校验未通过（第 {attempt} 次尝试）。请修正以下问题后重新运行 python tools/doclint.py，并更新 out/report.json：
{errors}
