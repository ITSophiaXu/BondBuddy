# [Phase 3/4] 文档拆分及合并（DocIR）

**状态（2026-12-15）：实现完成，测试开关下可运行；真实案例验收见文末。正式分章路由、章节并发与单章恢复属于 Phase 4。**

阶段总纲：[File Authoring 四阶段实施与验收](./file-authoring-roadmap.md) · 前置：[Phase 1 工作区](./file-authoring-workspace.md)、[Phase 2 统一 Agent Task Runtime](./file-authoring-task-runtime.md)

本阶段把 DocIR POC（`lily0101/bondbuddy-multi-chapter`，`a6df85f`）的宿主能力移植到 BondBuddy，并用 Phase 2 的 Runtime 逐章执行。整篇模式不变；章节模式只在测试环境显式开启。

## 做了什么

| 总纲接口 | 实现 | 说明 |
| --- | --- | --- |
| `prepare` | `bondbuddy_docir.host prepare` | 锁定输入 → 拆分章节（块 ID 稳定，原始 XML 按需从原件读取并核对 SHA-256）、抽取主表与附注台账、推导报告期与期间对照、叠加知识（通用 → 品种 → 组织）、生成每章任务卡 |
| `validate` | `bondbuddy_docir.host check` | 宿主用自己的副本逐章校验：块 ID、锁定块、表格结构、来源标注与期间、单位、待补与 `report.json` 一致 |
| `merge` | `bondbuddy_docir.host assemble` | 按原始顺序合并；未通过校验的章节保留原文并列入待确认；全文一致性检查 |
| `export` | 同上 | 以原件为底稿逐词比对，写成修订版 Word（作者为锁定输入的 `revision_author`） |

POC 的 Runner 与编排循环没有移植：每章由 `apps/worker/src/file-authoring-chapters.ts` 声明为 Phase 2 的 `part` 任务。Python 不新增依赖（知识配置改为 JSON，结构校验用包内小型校验器）。

```mermaid
flowchart TD
    S["fileAuthoringStage：首个直编候选且开关开启"] --> P["Run 工作区：shared/ 原件 → host/docir 中 host prepare，台账发布到 shared/data/docir"]
    P --> T["每章一个 part 任务（顺序）"]
    T --> A["Runtime：共享输入链接 + output/docir/ 章节工作区"]
    A --> C["host check：宿主副本校验"]
    C -->|未通过且未满 3 次| R["新调用：以被拒稿为起点 + 宿主错误"]
    R --> A
    C -->|通过或满 3 次| M["host assemble：合并、一致性、待确认、修订版导出"]
    M --> W["与整篇直编同格式的候选 → word_delivery 原流程"]
```

## 开关与范围

- `[Phase 4/4]` 唯一开关 `BB_PROSPECTUS_ENGINE`：`whole`（默认，未设置或为空同此）或 `multi-chapter`。其他值报 `PROSPECTUS_ENGINE_CONFIG_INVALID`，worker 启动时即校验。Phase 3 的测试开关 `BB_TEST_DOCIR_CHAPTERS` 已删除。
- 模式按 Run 锁定：`multi-chapter` 在首个章节开始前写入检查点 `stages.prospectus_engine`；`whole` 由整篇首次调用前固定的 `file_authoring_v1_prompt` 检查点锁定。已有任务恢复时沿用原选择，配置变更或章节失败都不会静默切换；检查点中的未知值按 `INPUT_REVISION_CONFLICT` 失败。
- 只替换直编（`direct-docx-v1`）的首个候选。篇幅、财务与逐表修复仍是整篇任务，直接修改合并后的修订稿；`word_delivery` 的渲染、财务核对、逐表审计与交付不改。

## 章节工作区

POC 工作区放在尝试目录的可写区 `output/docir/`，Agent 先 `cd output/docir`。`[Phase 4/4]` 规划与各章共用 Run 工作区（Phase 1）：`workspace.ready()` 在首个章节任务之前完成准入与一次准备，原件只下载到 `shared/`；`host prepare` 的产物（章节、台账、任务卡）在 `host/docir/`，随工作区生命周期回收；`ledger.json`、`notes.json` 只发布一次到 `shared/data/docir/`，计入共享文件摘要并在每次收集前核对。

| 路径 | 内容 |
| --- | --- |
| `task.json`、`GUIDE.md`、`METRICS.md`、`ORG_PROMPT.md`、`AGENTS.md` | 任务卡、本章撰写要点、指标公式、组织规范、规则（只读） |
| `doc/sections/<本章>.md`、`out/report.json` | Agent 唯一可写的两个文件；宿主以 `fromHost` 声明读取 |
| `base/`、`tools/` | 本章原稿、`docfacts.py`/`docfind.py`/`doclint.py` |
| `../../data/docir/ledger.json`、`notes.json` | 全 Run 共享的财务台账与附注（只读，经尝试目录的 `data/` 链接）；位置写在 `task.json` 的 `data`，工具据此定位，工作区内不再复制 |

尝试目录的其余部分与整篇相同：`materials/`、`knowledge/`、`data/` 为指向 `shared/` 的只读链接。只读只是便利，宿主始终用 `host/` 私有目录中的副本重新校验。

## 大章分段

`[Phase 4/4]` 宿主 `prepare` 按 `SEGMENT_LIMIT`（15,000 字，含表格单元格）把大章拆成多个任务：先在二级标题（一、二、…）处切，单个二级小节仍超限时再在其三级标题（（一）、（二）…）处切，相邻小段合并到不超过上限。每段一个任务（`c05-s2`，调用 ID `docir-c05-s2-a<n>`），任务卡 `scope` 列出本段块，Agent 只改这些块（L07 拒绝越界）；合并时按段替换，某段失败只保留该段原文。任丘 6 月由 17 个任务变为 24 个：c04（6.3 万字）5 段、c05（5.9 万字）4 段，最大任务约 2.1 万字（原约 6 万字）。命令行 `--segment-limit 0` 恢复一章一个任务（测试用）。

## 并发、预算、重试与重放

- `[Phase 4/4]` 同一 Run 内最多 `DOCIR_CHAPTER_CONCURRENCY`（4）章同时执行；各章的尝试目录、调用日志与提示快照互相独立，检查点按阶段名合并写入。提示快照版本号并发冲突时最多重试 16 次。
- 每章最多 3 次尝试，逻辑调用 ID 为 `docir-<章>-a<n>`；重试是新的 Codex 会话，可编辑章节以被拒稿为起点，任务卡带上宿主错误（POC 在同一会话中重试）。
- 单章失败不阻塞整篇（2026-12-16）：章节调用由 API 按调用结算（`provider-results.ts`），不暂停、不失败作业，同时在跑的章节不受影响。
  - 用量未知（输出上限、超时、流中断等）：写入与整篇自动重试同类的处置记录（`operator_reconciliations`，`retry_unknown_usage`，原因 `file_authoring_chapter_auto_retry`），调用标为已处置，结算与 Word 发布不被阻塞；每章最多 2 次、每个 Run 与其他自动重试合计最多 6 次，超出则 Run 失败。
  - 用量已测的失败或确认未发送：记入 `deferred_provider_calls`，由分章调度决定。
  - 分章调度：失败只算该章一次尝试；输出过大后的重试明确要求分小步保存；同一章两次用量未知的失败后不再重试。最终未通过的章节保留原文，原因写入交付摘要（`[chapter_kept_original]`）与 `summary.docir.failure_reasons`。
  - 输入冲突、数据不可用、作业时长用尽、取消等仍结束整个 Run。整篇与修复的调用保持单调用规则（未知用量暂停作业，等待恢复授权）。
- 总预算：每次尝试开始前读取作业剩余执行时间（`update_direct` 默认 2.5 小时），先扣除 `DOCIR_DELIVERY_RESERVE_MS`（20 分钟）留给合并与 `word_delivery`；余量不足 5 分钟则不再开始，该章保留原文并计入 `summary.docir.skipped_chapters`。每次调用的截止时间也不超过该余量（`AuthoringTask.timeLimitMs`）。
- 停止或发生 Run 级失败：不再领取新章节，不产出半成品。各章进度写入非完成检查点 `stages.docir_chapters`（状态与尝试次数）。更正：在按调用结算之前，章节的未知结果会让 API 立即暂停作业、清空租约，同时在跑的章节随即中止（沧州交通 PPN 真实运行中 c05、c06 因 c11 被中止），并非“完成后返回”。
- 恢复：`model_generation` 阶段重启时按相同顺序规划相同的逻辑调用 ID，已完成的章节从调用日志重放，不重复调用模型；准备与合并是确定性的。

## 已知限制

- 单章不能从中途续跑：`part` 任务没有恢复快照，暂停或中断的章节恢复后重新开始该次尝试（已完成章节不受影响）。
- “仅恢复交付”路径固定读取 `file-authoring-v1`，章节模式的候选不走该路径。
- 并发数与交付预留是代码常量，不提供额外环境变量（路线图要求只用一个开关）。
- 分章模式仍会建立直编索引 `shared/data/direct-material-index.jsonl`（任丘06 约 2.3MB）：它与交付财务核对所需的宿主财务清单由同一遍 `direct_batch.py index` 生成，拆开需改动整篇共用的 Phase 1 工具，收益有限，暂不处理。
- 章节 Agent 使用移植的品种撰写要点与指标公式；指标口径仍有 13 项待业务确认（POC Q1–Q8 同源）。
- 财务抽取只读 XLSX 报表与 DOCX 附注；PDF 报表仍只能通过 `read_material.py` 读取。
- 与 POC 的准备结果逐文件比对（任丘06，同一材料）：章节、17 个章节文件、台账、附注、期间对照、组织规范与撰写要点一致。差异仅来自 BondBuddy 锁定输入没有的项目级输入：POC 项目的发行人指标口径（任丘06 反推的有息负债口径）、分章本期要求与“期次”。这些需由项目或业务提供，宿主不推断。

## 测试

- Python：`python -m unittest discover -s python/tests -p "test_docir*.py"`。移植 POC 单元用例 28 项；`BB_DOCIR_REAL_RUN` 指向保留的 Run 根时，另有 3 项真实数据用例（章节覆盖、无改动导出无修订、改一段后拒绝全部修订还原原稿且接受后只变该段）。
- Worker（Linux）：`dist/file-authoring-chapters.test.js` 4 项：开关；首次被拒后带错误从被拒稿重试并合并为直编候选（拒绝修订等于原稿）；持续失败保留原文；暂停即停止。

## 真实案例验收

待补：任丘06-二期，测试开关开启，PR #1796 评分与 Phase 2 同口径对照。
