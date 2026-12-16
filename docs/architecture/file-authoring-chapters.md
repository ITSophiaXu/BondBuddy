# [Phase 3/4 + 4/4] 原稿分章、全文校验与修订合并

[四阶段总纲](./file-authoring-roadmap.md) · [Workspace](./file-authoring-workspace.md) · [Task Runtime](./file-authoring-task-runtime.md) · [Worker 入口](../../apps/worker/src/file-authoring-chapters.ts)

**状态：合成链路通过；真实案例未验收。** 用户确认在 [#2039](https://github.com/ITSophiaXu/BondBuddy/pull/2039) 继续 [Phase 4 并行执行](./file-authoring-parallel.md)。本页描述共享的 DocIR 与宿主检查，默认仍为整篇。

## 前置证据

按本次交接，任丘 06 的既有真实 Run 在 `b5a9a733` 经一次审计恢复，已走通模型 → 修订 Word → 下载与哈希核对。合并口径其他应收款同句的「占流动资产比例」无法解析，旧规则保留整句。固定模型候选和财务计划在 `f19841c5`、`b5a9a733`、`a4791838` 离线回放的完整审计相同。用户据此允许技术推进，不是财务质量通过。本阶段以 [#2032](https://github.com/ITSophiaXu/BondBuddy/pull/2032) 的 `a479183866428fd068213eb791a654cb3ae93331` 为基线；不把该回放算作在此 SHA 的同一真实模型运行。

## 数据和信任边界

参考 [DocIR POC `d7a685b`](https://github.com/lily0101/bondbuddy-multi-chapter/tree/d7a685b08ba6391d23bb58a181755197293d3ebe) 的原稿分章、位置锚点、前置内容、任务卡与全文同源检查。没有移植 SDK、项目目录、样本或整套 Markdown 转换器。采用本仓库的 Word 和财务模块：模型只交锚点差异，未编辑的原 XML 无需经模型转写。

1. **prepare** — [`declareWordTask`](../../apps/worker/src/file-authoring-stage.ts) 复用原输入锁、原件摘要、规则与知识，首次 `workspace.open` 建立固定 `shared/`、`host/input.json`、`host/financial-plan.json`。原 `direct_batch.py index` 只跑一次。宿主在 `chapter-host` 的私有尝试目录准备清单和任务卡，不把宿主目录授予模型。
2. **DocIR** — [`chapters.py`](../../python/bondbuddy_file_authoring/chapters.py) 以原稿有效视图为基准，按正文物理位置识别短「第…节／章」及一级标题，排除目录样式、域和带页码的目录行。前置内容单列 `ch0000`，不硬编码章数，重复标题按位置区分。`p00004` 是第 4 个正文块；`t00008/r1/c1/p0` 是第 8 块表格内从零计数的物理行、格和段落。不展平合并单元格。未知块原位保留，标题、域、图形等受保护。没有可识别章节直接失败。
3. **任务与 validate** — 每章一个 `part`，逻辑 ID `chapter-{id}-v1`。`chapter.json` 含原期、目标期、表期间映射、相关固定位置与选中事实及其来源、未决项；金额基础单位元，显示须按单位和精度换算。卡片含输入、原稿和财务计划摘要。任务独享 `scratch/` 与 `output/`，必须提交 `chapter.json` 和 `delivery.md`。沿用 `dispatchAuthoringTasks`、原 CLI、Gateway、快照、持久调用日志、计量和私有 Blob 回读。`part` 保留执行时限，但不伪造整篇续跑捕获或登记恢复期限。
4. **merge** — 宿主从授权引用回读每章结果，逐卡 `validate`，核对版本、章 ID、卡片 SHA-256、锚点归属、可编辑性、原文及唯一性。按原清单、块、段落顺序合并，不按返回顺序。未改锚点隐式保留；无改动章也必须交空 `edits`，整稿无修订则拒绝。缺章、额外章、重复、跨章、伪造原文与过期结果均不能导出。
5. **export** — 用 `Patcher` 对原包作 `w:del` / `w:ins` 修改，仅允许宿主按计划补入有来源的新科目行。拒绝本轮修订必须还原原稿有效视图（包括表格、合并、嵌入对象和其他故事），不是 ZIP 字节比较；接受后按原锚点逐项核对计划值，新增行另外按财务计划核验。全文使用 `financial_occurrences.audit` 的原始分母，拒绝错填、漏填、已知值失配或丢失；对同口径、同期间、同单位和精度的主要科目检查保留值冲突，对已改块补查可识别的新增金额。不能匹配的无来源项保留 `unresolved` / `uncovered`，不冒充财务通过。
6. **交付** — `chapter-report.json` 记录原序卡片摘要、块数、编辑锚点、补行及覆盖摘要。宿主候选随 `model_generation` 检查点保存，整阶段重放复用结果；检查点前中断按逐章调用日志重放。原 `word_delivery` 复查、渲染并授权下载单修订稿。拒绝另起整篇模型修复，交付阶段若改变已验候选字节也拒绝。持久候选或已计量的调用不是成功交付。

模型提交示例（仅示意，摘要必须取本轮卡片原字节）：

```json
{"version":"chapter-edits-v1","id":"ch0003","card_sha256":"<64 hex>","edits":[{"id":"t00005/r1/c1/p0","before":"50.00","after":"100.00"}]}
```

## Phase 3 离线复验（历史版本 `6d7423e4`）

从根目录运行 `npm run build`、`npm run check:contracts`。Python 使用 `python` 和 `python/tests` 为模块搜索路径，执行 `python -B -m unittest test_chapters test_direct_delivery test_financial_occurrences`。仅合成数据，含顺序、未知/重复/漏章、换源、跨章、冲突、待补行和真实 OOXML 接受/拒绝投影。

在已迁移且可克隆的临时 PostgreSQL 16、Azurite、Node 22、Python、LibreOffice 和仓库 Codex 容器配置下，设置 `BB_TEST_DATABASE_URL`、`BB_TEST_AZURITE_CONNECTION_STRING`、`BONDBUDDY_TEST_PYTHON`、`BONDBUDDY_TEST_CODEX_SANDBOX`。从 `apps/worker` 执行：

```sh
node --test --test-concurrency=1 --test-reporter=spec dist/file-authoring-task-runtime.pg.test.js dist/file-authoring-task-runtime.test.js dist/file-authoring-workspace.test.js
```

[集成用例](../../apps/worker/src/file-authoring-task-runtime.pg.test.ts) 通过 Fastify 上传、锁定、排队、领取，原整篇一调用；两章成功样例的正文和表格均从 50.00 改到 100.00 万元，重放后仍只有两条完成观测，各 150 模拟 tokens。经宿主渲染、摘要核对与跨用户拒绝访问。反例正文 51.00、表格 100.00，调用已计量但 `CHAPTER_FINANCIAL_MISMATCH`，无可下载成果。跳过不算通过。没有真实供应商请求、客户材料或浏览器验收。

## 验收入口

Phase 4 应走[正式入口和固定模式](./file-authoring-parallel.md#选择与锁定)，不要在默认 Worker 外自行拼接模型执行。下列显式注入仅说明 `6d7423e4` 串行测试如何执行，不是新版并行验收步骤，也不授权重跑。

必须使用固定候选和**隔离的单案例测试库、私有存储、专用 Worker 组**，只排入一个新 `update_direct`，无其他消费者、无旧任务或恢复记录。`runPipelineOnce` 按任务类别领取而非按 ID 领取；`runId` 是领取后的校验，不是队列过滤器。不得在共享队列试跑。沿用既有 API 完成登录、材料采用、原稿信息、目标期间、输入锁、执行授权和测试心跳。需要 `unified_v1`、DOCX、`direct-docx-v1`、`direct-docx-rules-v2`、`revision_only_v1`；不是 PDF 重建或审阅续改入口。

在 `apps/worker` 已构建的隔离验收驱动内，`pool`、`blobs` 和 `runId` 取自这一次授权，沿用相同的 Worker 绑定和环境，不传 `model` 或模拟 `command`：

```js
import {workerRuntimeOptionsFromEnv} from './dist/runtime.js';
import {createMaterialsReadyStage, inputLockStage, runPipelineOnce} from './dist/run-pipeline.js';
import {chapterAcceptanceStages} from './dist/file-authoring-chapters.js';

const options = workerRuntimeOptionsFromEnv(pool, blobs);
const status = await runPipelineOnce({
  pool, blobs, runKinds: ['update_direct'], leaseSeconds: options.leaseSeconds,
  workerInstanceId: options.workerId, workerHostId: options.workerHostId,
  reviewedContextLoader: options.reviewedContextLoader,
  testRuleCapabilityLoader: options.testRuleCapabilityLoader,
  loadGenerationIssuerBinding: options.loadGenerationIssuerBinding,
  produceTargetPeriodCandidates: options.produceTargetPeriodCandidates,
  stages: [inputLockStage, createMaterialsReadyStage(options.factCandidateProducer),
           ...chapterAcceptanceStages({runId})]
});
```

按总纲保留代码 SHA、Run ID、输入/原稿哈希、模型和实际用量、逐章日志与清单、覆盖及剩余项、渲染、下载哈希和人工接受／拒绝修订证据。需逐章对照原稿标题与块边界，核对表内外同一金额、期间、合并/母公司口径和未决项。只看到 `succeeded` 或整篇调用 `file-authoring-v1` 不算本阶段通过。

**已知限制：** 每个章节一张卡，不做长章再分片；卡片及单章 JSON 各限 32 MiB。嵌套表、内容控件、结构级重排等不开放给模型；无可靠锚点或不能安全补行时不猜测。现有财务识别并非任意自然语言的事实证明；不因机械验收通过而免除未识别金额、复杂同句比例和专业质量复核。旧版真实案例的部分回放与当前证据分开记录，见[证据边界](./file-authoring-parallel.md#证据边界)。
