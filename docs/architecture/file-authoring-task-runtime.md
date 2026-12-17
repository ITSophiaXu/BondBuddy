# [Phase 2/4] 统一 Agent Task Runtime

[四阶段实施与验收总纲](./file-authoring-roadmap.md) · [Phase 1 工作区](./file-authoring-workspace.md) · [Worker](../../apps/worker/README.md)

**状态（2026-12-15）：整篇、篇幅修复及直编财务／逐表修复已接入；合成 E2E 通过，真实案例未验收。**
本次按用户确认从 [#2016](https://github.com/ITSophiaXu/BondBuddy/pull/2016) 的 `f19841c5f6adb9740f36a1623173a3b78e368aad` 独立开发。Phase 1 仍须单独验收，Phase 3、4 未启动。本文所称“候选”是模型尝试的持久结果，不是已发布成果。

## 谁决定做什么，谁负责执行

```mermaid
flowchart TD
    P["runPipelineOnce：领取租约，持有 Run 工作区"] --> S["fileAuthoringStage"]
    S --> D{"仅恢复交付？"}
    D -->|是| R["readCheckpointedProviderResult：不调用模型"]
    D -->|否| T["声明一个 whole 或 repair Task"]
    T --> Q["dispatchAuthoringTasks：按序调度"]
    Q --> E["executeAuthoringTask：授权恢复、指令、预算、候选校验"]
    E --> M["codexModelStage：Prompt 快照、租约复核、持久调用日志"]
    M -->|已完成| J["按逻辑调用 ID 重放"]
    M -->|需新尝试| W["openAttempt / prepare：共享输入链接和独立 cwd"]
    W --> C["原 Codex CLI、Gateway 和用量记录"]
    C -->|完成| O["核对输入，收集声明文件，私有 Blob 回读"]
    C -->|符合条件的中断| F["onFailure：保存恢复证据，等待授权"]
    O --> J
    J --> H["word_delivery：宿主验收或拒绝"]
    R --> H
    H -->|原政策允许定向修复| S
    H -->|通过| A["原提升和下载授权"]
```

图中省略了 `finally`：Adapter 每次释放尝试，`runPipelineOnce` 在租约结束时排空尝试并回收根目录。日志重放不要求原物理工作区存在。仅恢复交付时缺少持久结果直接报 `WORD_DELIVERY_UNAVAILABLE`，不会转回生成。

## 输入、输出与边界

| 位置 | 实际责任 |
| --- | --- |
| [`file-authoring-stage.ts`](../../apps/worker/src/file-authoring-stage.ts) | 从锁定 `UnifiedInput` 选择基线、格式与交付策略。声明 `AuthoringTask`，提供本 Run 的 `prepareInputs`、逐轮 `prepareAttempt`、受信提示与工具、`wordOutputs`、`summarize`、`validFileResult`。修复只从已绑定的私有引用读取反馈和上轮草稿。 |
| [`file-authoring-task-runtime.ts`](../../apps/worker/src/file-authoring-task-runtime.ts) | 校验计划中调用 ID 与 Prompt 阶段名的唯一性；依次执行，每个任务独立调用原 `codexModelStage`。设置 `model_gateway=enforce`，沿用配置的请求上限（默认 2 MiB）。模型阶段保留快照、调用意图、计量、对账与重放；暂停、失败和停止不继续启动后继任务。 |
| [`file-authoring-workspace.ts`](../../apps/worker/src/file-authoring-workspace.ts) | 同一有效租约首次准备 `shared/` 和 `host/`；后续尝试复用固定路径与锁定输入。每轮只在自己的 cwd 建立 `materials/`、`knowledge/`、`data/` 只读目录链接和可写的 `scratch/`、`output/`。无工作区的平铺目录仅用于注入的测试适配器。 |
| [`file-authoring-task-output.ts`](../../apps/worker/src/file-authoring-task-output.ts) | 只收集声明的普通单链接文件，限制大小；宿主指定的原稿、锁定输入、模板或财务计划不从模型输出替代。按归属、Run、调用、摘要和文件名保存并回读核对。缺件保留受限诊断和拒绝结果；存储错误不是已完成的交付。 |

`AuthoringTaskResult<Version>` 保留 `version`、`input_hash`、`files`（私有键、SHA-256、字节数）、`summary` 与可选 `error`。整篇及修复沿用 `codex-file-word-v1`。调度返回有序的 `{id, outcome}`，单任务直接交还原 `outcome`，不把数组写进 `model_generation` 检查点。`done` 可以是已计量、但缺件的 `WORD_QUALITY_REJECTED` 候选。只有宿主 `word_delivery` 能决定交付。

| 场景 | 逻辑调用 ID | 原 Prompt 阶段 |
| --- | --- | --- |
| 整篇 | `file-authoring-v1` | `file_authoring_v1` |
| 篇幅修复 | `file-authoring-size-repair-{round}` | `file_authoring_size_repair_{round}` |
| 直编定向修复 | `file-authoring-direct-{financial或table}-repair-v1` | `file_authoring_direct_{financial或table}_repair` |

首次获得容量并开始准备时锁定期限。授权续跑核对原调用、快照、输入和截止时间，Prompt 阶段附 `_resume_` 与尝试 ID 摘要前 12 位；不改逻辑调用 ID。已完成的调用可在预算过期后重放。受控编辑仍交操作日志由宿主重建，直编仍交修订稿由宿主渲染及核对，历史双稿和新任务单修订稿策略不变。

**限制：** 生产一次仅声明一个任务。`part` 仅用于模拟多个小任务，验证输入复用与结果隔离；不注册为可授权续跑的 Word 调用，不启用整篇 Stop 钩子。没有新增 Python SDK、分章算法、引擎开关、并发调度或章节检查点。模拟任务不证明真实分章可用。

**所有任务一致的执行规则（2026-12-16）：** Runtime 不再按 `scope` 区分防护，差别只来自任务自己声明的属性。

- 单次输出上限：“分小步输出”只作为输出超限后的重试指令（整篇为 `FILE_AUTHORING_OUTPUT_LIMIT_RETRY`，章节见 Phase 4），不进入普通提示。曾尝试对所有任务始终加入该规则（`FILE_AUTHORING_INCREMENTAL_OUTPUT`），真实运行中模型改为大量小轮次，请求次数约为 1.7–1.9 倍，单次请求超过 2 MiB 网关上限（任丘 6 月整篇 372–437 → 710 次，章节 c05 被拒），已撤回。
- `recoverable`：调用可保存中断快照、经授权后从快照续跑，必须使用可恢复调用 ID（`isFileAuthoringRecoveryCallId`）。默认整篇与修复为是、`part` 为否；`checkTask` 校验两者一致，`onFailure` 只依此传给 Adapter。
- `completionCheck`：是否启用整篇 Word 完成度 Stop 检查，默认同上。
- 恢复授权、计费处置与作业状态仍按现有单调用规则：一个作业的未决调用决定作业暂停或失败。分章等多调用计划需要按任务处置调用结果，见 Phase 4。

## 离线复验

代码提交 `83bf417388bb532668c0737ef05022b201dd9d34`，与固定基线分开编译。Windows 执行 `npm run build` 和 `npm run check:contracts`；后者 11/11。Linux Worker 容器使用 Node 22、Python、原 Codex 沙箱预检和 LibreOffice。仅使用合成材料、模拟 CLI、一次性 PostgreSQL 16 和 Azurite；三个进程共享断外网的独立网络命名空间，没有宿主端口或真实凭据。

在项目根构建后，从 `apps/worker` 运行下列命令。设置 `BONDBUDDY_TEST_PYTHON=/opt/venv/bin/python`、`BONDBUDDY_TEST_CODEX_SANDBOX=/usr/local/bin/codex`，`BB_TEST_DATABASE_URL` 指向已迁移且允许克隆的测试库，`BB_TEST_AZURITE_CONNECTION_STRING` 指向本地模拟器。缺少环境导致跳过时不算通过。

```sh
node --test --test-concurrency=2 --test-reporter=spec dist/file-authoring-task-runtime.pg.test.js dist/file-authoring-task-runtime.test.js
```

- 新增 6/6：同租约整篇到篇幅修复、两个模拟任务隔离、缺件与错误回读、租约丢失与取消、冲突／暂停／失败／错误重放，以及 API 到修订稿下载的合成 E2E。
- E2E 经 Fastify 注入、上传采用、锁定、排队和 Worker 领取，走真实持久日志、沙箱预检、直编宿主检查和下载。重放后只有一条 `file-authoring-v1` 完成观测，模拟用量 150 tokens，Gateway 上游请求为 0。单修订稿下载摘要一致，非所有者访问被拒绝。不是浏览器操作或真实供应商计量。
- 扩大回归按用例去重：基线 87/90、候选 93/96，均无跳过。同样三项失败：旧跨品种双稿 API 用例在锁定时返回 422、篇幅修复用例宿主质量拒绝、跨发行人跨品种用例预检拒绝。未改变准入或质量政策以使旧用例通过。

没有使用客户材料、真实模型或生产服务；未验证真实财务覆盖、业务正确性、浏览器下载及真实中断恢复。真实案例的 Run、计量、渲染、修订还原、下载与工作区专项证据须按总纲分别记录。本次结果不是放行、合并或部署依据。
