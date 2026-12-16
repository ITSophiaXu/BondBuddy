# [Phase 3/4 + 4/4] 分章并行执行与统一交付

[四阶段总纲](./file-authoring-roadmap.md) · [DocIR 与修订合并](./file-authoring-chapters.md) · [共用 Runtime](./file-authoring-task-runtime.md) · [Worker](../../apps/worker/README.md)

**2026-12-16：用户确认 Phase 3、4 共用 [#2039](https://github.com/ITSophiaXu/BondBuddy/pull/2039)，基于 [#2032](https://github.com/ITSophiaXu/BondBuddy/pull/2032) `a4791838`。正式路由已实现；隔离合成 E2E 通过，尚无当前并行版本的真实模型验收。**

## 选择与锁定

唯一引擎配置是 Worker 端 `BB_PROSPECTUS_ENGINE`。未设置或 `whole` 走整篇；`multi-chapter` 选择分章。空串、拼写错误、大小写或多余空白均拒绝，不兜底。此配置不新建执行槽、不改变 API 准入、定价或已有直编组配置。仅在原来就能领取 `update_direct` 的 Worker 上生效。切换默认值时应统一同组配置，避免新 Run 由不同实例首次领取时选择不同引擎。

1. [`input_lock`](../../apps/worker/src/run-pipeline.ts) 复核原有归属、固定输入和业务门禁。仅统一编制、非审阅续改、`update_direct`、`direct-docx-v1`、规则 v2、`revision_only_v1` 参与选择。宿主把 `prospectus_engine` 和 `input_hash` 写入 `bb_jobs.checkpoint.stages.input_lock`，再执行后继阶段。旧的无模式输入检查点按整篇处理；有旧分章痕迹不能当整篇继续。PDF 重建、受控编辑、审阅与其他任务不改路由。
2. [`modelGenerationRouter`](../../apps/worker/src/model-generation-router.ts) 与 [`historicalWordDeliveryStage`](../../apps/worker/src/historical-word-stage.ts) 读取同一锁。两阶段复用 [`chapterAcceptanceStages`](../../apps/worker/src/file-authoring-chapters.ts)，不再需要替换 Worker 入口。`whole` 不传并发策略，原整篇、修复、恢复与检查仍按原逻辑运行。
3. 如需回切，改回 `whole` 仅影响尚未锁定的新任务。已锁定的 Run 仍按原选择复核输入、原稿、计划和调用，不因预算、故障或更换实例切换算法。不得用旧版本接管已锁定的并行任务。

## 执行和失败处理

同一租约仅初始化一份 Workspace、索引和财务计划。`chapter_plan` 保存有序原稿清单的 SHA-256、输入摘要与章数。每个卡片摘要同时绑定原稿及计划，重建不一致时拒绝继续。

**[Phase 3/4 + 4/4] 财务定位与交付修复。** `85571026` 的任丘 06 真实并行测试完成 21 章，峰值 4，但导出报 `CHAPTER_FINANCIAL_MISMATCH`，未交付。不能用这次结果证明修复版通过。分章输入现在将引擎锁传给财务计划；原稿物理表、行名与段落用于定位，金额与比例分列，比例按分母区分，附注明细、子公司及业务分项不能套用发行人总数。正文可运行 `python3 -B financial_occurrences.py` 自查，宿主仍独立复核。合并后先验收模型编辑，再由宿主仅根据锁定表格事实修正，记录 `chapter-report.json` 的 `corrected` 和 `inserted`。缺两期且仅有部分来源时，新增可还原的期间列，不改写未知旧值。最终复核拒绝修订还原、接受修订投影和全文金额；未定位或无可靠来源的项保留在分母中，`not_checked` 不等于财务验收通过。旧版已锁定卡片不能跨版本续跑。

| 事件 | 宿主行为 |
| --- | --- |
| 调度 | 最多四个 `part` 同时在途，包含重试。每章自己的物理尝试目录、快照、逻辑调用、日志与用量；复用原 Codex CLI 和 Gateway。结果放回原清单下标，不按结束时间拼接。四路是每 Run 上限，不是全局配额或四倍吞吐承诺。 |
| 快照和计量 | 仅串行化本 Run 的 Prompt 版本分配、保存及检查点，其他 Run 的版本冲突仍沿用原重试。快照引用先取 Run 外键锁，再插入引用，以匹配队列 Run → 项目锁序，避免与 0086 项目互斥触发器死锁。持久观测先保存独立调用、结果、用量和状态；仅已锁定分章的失败/未决观测延后 Run 级终态，避免提前撤销其他章节仍需的租约。 |
| 一次局部重试 | 每章先校验受信卡片和私有结果。已计量的缺件或无效结果、已计量且确认失败的 `MODEL_TURN_FAILED` / `MODEL_OUTPUT_SCHEMA_INVALID`、确认未发出的 `MODEL_SPAWN_FAILED` 可重试一次。原调用 `chapter-{id}-v1` 保留，另用 `chapter-{id}-retry-v1`，独立快照、目录及计量。其他已完成章节不重调。全文财务冲突不是重试理由。 |
| 暂停、取消、失败 | 暂停请求在领取前和写入意图时检查，停止分配新章，等待在途任务结算；取消和丢租约沿用 AbortSignal。未决调用优先转 `provider_reconcile`，不盲重发；未解除对账不能恢复或交付。其他最终失败不进入合并。所有执行均排空后再释放宿主尝试和共享目录。 |
| 时间 | 从原 `update_direct` 总活动时间扣留最后 15 分钟给合并、渲染及交付。模型进程期限取原单任务上限与剩余可用时间的较小值；在意图事务中复核，余量不足不开新调用。无发送的已完成调用可重放；合并前、返回交付前复核活动时间。暂停、排队沿用原计时政策。 |
| 恢复与交付 | 先复用完整 `model_generation` 候选，否则按逻辑调用逐章重放。必须全部章节有效，逐章与全文复核、财务严格检查、Word 接受/拒绝投影均通过；交付还要回读 `chapter-report.json` 与原清单比对，并通过原直编渲染等检查。若交付试图另起整篇修复或修改已验稿字节，拒绝。仅授权用户可下载一份修订稿。 |

## 离线复验

代码 `2f13182eeb4ac894f9799e5b86f12c031f2f5925`。Windows `npm run build` 通过（既有 Web 大包提示），`npm run check:contracts` 11/11。`$env:PYTHONPATH='python;python\tests'; python -B -m unittest test_chapters test_direct_delivery test_financial_occurrences` 65/65。`node --test --test-name-pattern='source commit, complete tree' scripts\verify-prospectus-acceptance.test.mjs` 1/1。

Linux Node 22、PostgreSQL 16、Azurite、LibreOffice、模拟 CLI，容器只共享断外网的本地回环网络，使用本次编译产物和仓库 Worker 安全配置。依赖与测试变量见[章节专题](./file-authoring-chapters.md)。从 `apps/worker` 执行：

```sh
node --test --test-concurrency=2 --test-reporter=spec dist/file-authoring-task-runtime.pg.test.js dist/file-authoring-task-runtime.test.js dist/file-authoring-workspace.test.js dist/model-generation-router.test.js dist/file-authoring-recovery.test.js dist/file-authoring-bad-input.test.js
```

66/66，0 跳过。`--test-concurrency` 只控制测试文件，不控制章节数。[九个合成端到端场景](../../apps/worker/src/file-authoring-task-runtime.pg.test.ts) 经 Fastify 注入、上传、锁定、领取、正式路由、模拟计量与真实存储回读：

- 整篇 1 次；六章 6 次，通过运行时起始时间与时长实测峰值 **4**。返回次序不同仍按原稿合并。成功案例经 LibreOffice 渲染、授权下载 SHA 核对、非所有者 404。生成检查点与逐章日志重放没有额外模型调用。
- 两章中一章越界，重试纠正后共 3 次，每次 150 模拟 tokens；再次越界则失败。正文与表格冲突也失败。未决与超时均暂停对账，恢复请求被拒、未重复调用；只剩一分钟时零调用。以上失败或未决情形均无交付。
- 在途请求期间由 API 暂停，已发出的调用完成计量。把配置改成 `whole` 后恢复同一**合成** Run，重新领取租约，仍按原计划完成六章，每章恰好一次。另有调度测试覆盖异常、取消、暂停、终止及排空。

## 证据边界

以下来自先前记录和协调方离线核对，**不是本轮新运行**。`6d7423e4` 任丘 06 串行 Run 有 21 张任务卡，完成前 10 张后第 11 个调用进入 `provider_reconcile`，在 150 分钟处暂停，未交付。10 份已有结果含 1,987 处编辑（正文 198，表格内 1,789）。旧版原稿锚点、原文、可编辑性和内存接受/拒绝投影检查通过；逆序仅给这 10 份结果，仍以 `CHAPTER_COVERAGE_INVALID` 拒绝。不能据此证明卡片摘要、全部章节、全文财务、最终 Word 或并行执行通过。[#2042](https://github.com/ITSophiaXu/BondBuddy/pull/2042) 属另一实现，其实测不能算作本 PR 的证据。

本轮没有读取客户文件、发起真实模型或供应商探针请求、恢复既有 Run、合并或部署。没有浏览器或人工业务签认。若后续另获授权，须用固定候选的新任务记录实际引擎锁、章节清单、模型与计量、并行区间、失败与重试、合并审计、渲染和下载哈希；未完成不能签发通过凭据。
