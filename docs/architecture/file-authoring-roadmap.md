# BondBuddy File Authoring 四阶段实施与验收总纲

**当前阶段：Phase 3/4 + 4/4 · 文档拆分合并与分章执行接入**　｜　**状态：#2016、#2032、#2042 合并代码在全部同品种测试数据上两种引擎均通过真实验收**　｜　2026-12-17

本总纲用于募集书更新的 File Authoring 大文件任务。阶段编号以本文为准。每次实现都要标注所属阶段并附上本总纲；原则上当前阶段的真实案例端到端验收通过后，才能开始下一阶段的开发和 PR。

**本次例外（2026-12-15 用户确认）：** 允许以 [#2016](https://github.com/ITSophiaXu/BondBuddy/pull/2016) 的固定提交 `f19841c5f6adb9740f36a1623173a3b78e368aad` 为基线，独立开发 Phase 2 并提交 PR。只调整开发顺序，不豁免验收。Phase 1 仍需单独核对工作区专项与真实案例，Phase 2 的合成结果不替代任何阶段的真实验收。

**进展（2026-12-15）：** 用户要求按阶段依次提交 PR，每个 PR 基于上一阶段，上一阶段真实案例通过后才开始下一阶段代码。Phase 2（#2032，rebase 到 `8d38b606`）在任丘06-二期真实案例上生成成功、宿主检查通过、PR #1796 评分落在历史范围内，据此开始 Phase 3。

**进展（2026-12-16）：** 用户确认 Phase 3 与 Phase 4 合并开发、合并为一个 PR（#2042，base 为 #2032）。Phase 3 单独的顺序执行版本 71 分钟只完成 17 章中的 5 章，无法在 `update_direct` 2.5 小时作业上限内完成，已被 Phase 4 的并发版本取代。任丘06 同一输入：分章两轮均通过三项标准（#1796 整体对齐 / 应改改对 74.5 / 53.4、71.9 / 48.5），整篇两轮 63.0 / 36.4（模型波动）与 67.6 / 45.5。

**进展（2026-12-17）：** 用全部测试数据（任丘 6 月 / 9 月上交所私募、浙江交投上交所公募、沧州交通 PPN、沧州港务中期票据；中捷农场跨品种由产品入口拦截）在两种引擎下各跑一轮，期间修复：Phase 1 伪装 `.docx` 参考材料导致共享索引失败（#2016）；章节调用改为按调用结算、失败章节保留原文并写明原因、不阻塞整篇（#2042）；曾在 #2032 加入的始终生效“分小步输出”规则因请求膨胀超过 2 MiB 上限而撤回，改为只在超限重试时使用。最终轮（`cbfc4056`）10 个运行全部成功、宿主检查通过，任丘 6 月分章 73.3 / 50.0、整篇 70.1 / 45.4（#1796 整体对齐 / 应改改对）。

## 四阶段总览

按照我们最后确定的技术实施方案，分为以下四个阶段：

| 阶段 | 名称 | 核心目标 | 当前状态 |
| --- | --- | --- | --- |
| **Phase 1** | [Workspace 重构](./file-authoring-workspace.md) | 一个 Run 一个工作区，共享只读输入，独立任务输出 | 🟡 单独真实验收未放行；后续阶段真实运行已覆盖 4 个沙箱并发只读（#2042） |
| **Phase 2** | [统一 Agent Runtime](./file-authoring-task-runtime.md) | 整篇与分章共用一套 Agent 执行代码 | 🟡 整篇与修复已接入；任丘06 真实对照未见回退（#2032） |
| **Phase 3** | [文档拆分及合并](./file-authoring-docir.md) | 引入 DocIR、财务抽取、章节校验和 Word 合并 | ✅ 任丘06 真实验收通过（与 Phase 4 合并于 #2042） |
| **Phase 4** | [分章执行正式接入](./file-authoring-docir.md#并发预算重试与重放) | 单变量切换、章节并发、独立重试及统一交付 | ✅ 全部同品种测试数据（5 案例）两种引擎真实验收通过；单章失败保留原文、按调用结算在真实运行中触发（#2042） |

## Phase 1：Workspace 重构

**解决资源共享问题。**

- 一个 Run 一个物理工作区。
- 原始材料只下载一次，位置始终固定。
- 财务数据和材料索引只准备一次。
- 多个 Agent 共享只读输入。
- 每个 Task 拥有独立的 scratch 和 output。
- 宿主统一管理工作区生命周期。

核心文件：

```text
file-authoring-workspace.ts
file-authoring-stage.ts
codex-adapter.ts
codex-file-permissions.ts
direct-financial-workspace.ts
workspace.py
```

**本阶段边界：** 先让现有整篇生成与修复复用同一份输入，验证多个任务可同时只读访问。不是通过 `rename` 串行借出原件，也不是让所有 Agent 共享一个可写 `cwd`。这里的“一次”指同一有效工作区的生命周期；跨机器恢复按锁定版本重建。此阶段不启用分章业务路由。

## Phase 2：统一 Agent Runtime

**解决代码复用问题。**

整篇和分章使用同一个 Agent 执行框架，仅任务内容、输入输出要求和后处理不同。

```text
Whole Mode
    Tasks = [WholeDocument]

Multi-Chapter Mode
    Tasks = [Chapter1, Chapter2, ..., ChapterN]
```

统一：

- `AuthoringTask` 输入契约。
- `AuthoringTaskResult` 输出契约。
- `executeAuthoringTask()` 执行逻辑。
- Codex CLI、Model Gateway、计量及恢复。

不再引入第二套 Python Codex SDK。

**本阶段边界：** 先让整篇任务使用公共入口，并证明原有修复、恢复和交付行为不变。共用执行代码不代表共用模型上下文。

## Phase 3：文档拆分及合并

**解决大文件结构化处理问题。**

复用 `bondbuddy-multi-chapter` 的文档处理能力。

```mermaid
flowchart LR
    A["历史募集书"] --> B["DocIR 拆分"]
    C["财务材料"] --> D["财务事实抽取"]
    B --> E["章节任务卡"]
    D --> E
    E --> F["章节处理结果"]
    F --> G["章节校验"]
    G --> H["全文一致性检查"]
    H --> I["合并及 Word 导出"]
```

提供四个核心接口：

| 接口 | 功能 |
| --- | --- |
| `prepare` | 拆分章节、抽取财务数据、生成任务卡 |
| `validate` | 独立校验章节结果 |
| `merge` | 按原始顺序合并章节 |
| `export` | 生成带修订痕迹的 Word |

**本阶段边界：** 宿主在授权真实案例上验证拆分、验章、合并和修订导出。缺章、重复、越界或关键事实冲突不能作为成功成果交付。使用现有 Runtime 做验收，不提前启用正式分章路由。

**实际实现（2026-12-15）：** 四个接口对应 `bondbuddy_docir.host` 的 `prepare`、`check`、`assemble` 命令；各章作为 Phase 2 的 `part` 任务执行（Phase 3 顺序，Phase 4 起最多 4 章并发），Phase 3 落地时仅由测试开关 `BB_TEST_DOCIR_CHAPTERS` 替换直编首个候选（Phase 4 已改为正式开关 `BB_PROSPECTUS_ENGINE` 并删除该测试开关），合并结果交原 `word_delivery`。详见[专题文档](./file-authoring-docir.md)。

## Phase 4：分章执行正式接入

**解决最终端到端执行问题。**

只使用一个环境变量：

```env
BB_PROSPECTUS_ENGINE=whole
```

或者：

```env
BB_PROSPECTUS_ENGINE=multi-chapter
```

```mermaid
flowchart TD
    A["BondBuddy Run"]
    B["Phase 1：统一 Workspace"]
    C{"执行模式"}

    A --> B --> C

    C -->|whole| D["整篇 Task"]
    C -->|multi-chapter| E["Phase 3：DocIR 拆分"]

    E --> F1["Chapter 1"]
    E --> F2["Chapter 2"]
    E --> FN["Chapter N"]

    D --> G["Phase 2：统一 Agent Runtime"]
    F1 --> G
    F2 --> G
    FN --> G

    G --> H{"后处理"}
    H -->|整篇| I["Word 成果"]
    H -->|分章| J["章节校验与合并"]
    J --> I

    I --> K["统一验收及交付"]

    style B fill:#e8f6e8,stroke:#43a047
    style E fill:#e5f1ff,stroke:#4285d4
    style G fill:#fff2cc,stroke:#d6a400
    style J fill:#f4e8ff,stroke:#9254de
```

**本阶段边界：** 未配置时默认 `whole`。宿主在执行前锁定实际模式；已有任务恢复时沿用原选择，不因配置变更或章节失败而静默切换。两种模式最终交付同一份募集书的修订版。

**实际实现（2026-12-15）：** `BB_PROSPECTUS_ENGINE=whole|multi-chapter`，worker 启动时校验。`multi-chapter` 的选择写入 Run 检查点，`whole` 以整篇提示快照检查点为准。章节最多 4 个并发；模型超时等单章失败只消耗该章一次尝试，3 次未过保留原文；作业剩余时间扣除 20 分钟交付预留后才开始新尝试；暂停时不领取新章节，恢复时已完成章节从调用日志重放。详见[专题文档](./file-authoring-docir.md)。

**与目标设计的差异（2026-12-16）：**

- 分章复用 Phase 1 工作区：`FileAuthoringWorkspace.ready()` 在首个章节任务前完成一次准备，DocIR 规划产物在 `host/docir/`，台账与附注只发布一次到 `shared/data/docir/`（`99d18bdb`）。分章模式仍建立直编索引，因为它与交付所需的宿主财务清单由同一遍生成。
- 分章没有走 `dispatchAuthoringTasks`：`runDocirChapters` 负责并发、单章失败隔离和逐章校验后的动态重试，直接调用 `executeAuthoringTask`。执行代码共用，调度规则有两份。
- Phase 3 边界中的“关键事实冲突”目前不阻断交付：全文一致性问题与材料冲突写入待确认，与未通过校验而保留原文的章节一起随修订稿交付。
- 财务数据有两套表示：整篇用的宿主财务清单与 DocIR 台账，来自同一批材料分别抽取；统一属于四阶段之后的“全局事实中心”。

## 实施及验收顺序

```mermaid
flowchart TD
    A["Phase 1：Workspace 重构"]
    B{"真实案例 E2E 通过？"}
    C["Phase 2：统一 Agent Runtime"]
    D{"真实案例 E2E 通过？"}
    E["Phase 3：文档拆分及合并"]
    F{"真实案例 E2E 通过？"}
    G["Phase 4：分章执行接入"]
    H{"真实案例 E2E 通过？"}
    I["完成整体架构优化"]

    A --> B
    A -.->|本次仅允许独立开发和 PR| C
    B -->|失败| A
    B -->|通过| C
    C --> D
    D -->|失败| C
    D -->|Phase 1 和 2 均通过后| E
    E --> F
    F -->|失败| E
    F -->|通过| G
    G --> H
    H -->|失败| G
    H -->|通过| I

    style A fill:#fff2cc,stroke:#d6a400
    style I fill:#e8f6e8,stroke:#43a047
```

每个阶段独立开发、小步 Commit、独立 PR、对应架构文档。虚线仅代表本次开发例外，不是验收通过路径。

| 阶段 | 在真实案例全链路之外，还需证明 |
| --- | --- |
| Phase 1/4 | 跟踪下载次数、文件位置、索引构建次数、并发只读与输出隔离、磁盘峰值和退出清理。若真实任务未触发重试，须单列未覆盖项与补充验证 |
| Phase 2/4 | 整篇真实请求通过公共 Runner，调用、计量、恢复和已交付 Word 可追溯到同一 Run |
| Phase 3/4 | 章节覆盖与原稿一致，校验和合并结果可复核，拒绝修订还原原稿，接受修订对应预期更新 |
| Phase 4/4 | 对同一业务输入验证两种模式、并发上限、单章重试和回退；不重复调用已完成任务，不发布半成品 |

**放行条件：** 记录实际代码 SHA、授权案例和目标期、Run ID、真实模型与用量、实际 API／Worker／数据库／存储链路、渲染与下载、修订还原、财务核验、各阶段专项结果及剩余问题。合成数据、模拟响应、离线回放和旧版运行只能作为补充证据。未运行、结果不完整或有未解决的验收失败项，均不得标为通过。真实模型调用须遵循当次授权。

## 每次实现如何标注与附文档

**固定引用：** `docs/architecture/file-authoring-roadmap.md`。每次实现使用 `[Phase N/4]` 标明所属阶段，附上本总纲及该阶段的专题文档。阶段状态在总览中统一维护，阶段编号不随 PR 编号改变。

| 位置 | 标注与引用规则 |
| --- | --- |
| Commit | 在保留仓库提交格式的同时注明阶段，例如 `refactor(worker): [Phase 1/4] 固定共享输入路径`。一笔提交只处理一个可独立评审的改动 |
| PR | 标题带阶段，正文附当前版本的总纲与专题文档链接，列出实现范围、未覆盖项、验收结论与证据；保留仓库原有 PR 模板 |
| 阶段架构文档 | 开头写明阶段、状态，并用同目录相对链接引用总纲。区分目标设计与实际实现 |
| 实现交接与验收报告 | 首行注明阶段并附总纲，列明对应 SHA、验证结果及是否放行。公开说明只用脱敏汇总，不附客户原件和私有运行数据 |

**Phase 2 示例（格式示意，非验收凭据）：**

```markdown
[Phase 2/4] 统一 Agent Runtime · 独立推进
阶段总纲：[四阶段实施与验收](./file-authoring-roadmap.md)
专题设计：[统一 Agent Task Runtime](./file-authoring-task-runtime.md)
验收结论：Phase 1、2 分别验收；Phase 3、4 暂停。
```

## 四阶段以外的优化

之前讨论的**智能增量更新、全局事实中心、章节依赖 DAG、自动跳过无需修改章节**，则属于上述四个阶段完成后的进一步性能优化，不混入当前基础架构重构。
