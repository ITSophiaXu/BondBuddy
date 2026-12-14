# File Authoring：整篇与分章共用的任务执行架构

**第 2 层，2026-12-14。** 当前募集书 File Authoring 仍按整篇执行。每次生成或已获准的修复各提交一个 `whole` 任务，复用同一个 Runner。分章的目标是由宿主生成 N 张任务卡，走同一执行路径，最后合成一个整稿候选。**本层没有分章路由、引擎开关、章节算法或并发执行。**

一个 Run 仍对应一次用户任务。Task 是 Worker 内部的一次逻辑调用，不是新订单、队列任务或可下载版本。一次调用中的工具操作和多次模型请求也不是多个 Task。原件复用与回收见[工作区设计](file-authoring-workspace.md)。

## 当前路径

```mermaid
flowchart TD
    A["fileAuthoringStage：检查锁定输入与恢复依据"] --> B{"仅恢复交付？"}
    B -->|是| R["读取并验证已登记结果，不调用模型"]
    B -->|否| C["整篇策略：生成一张 whole 任务卡"]
    C --> D["runAuthoringTasks：检查标识，按序派发"]
    D --> E["executeAuthoringTask：指令、网关策略、文件回调"]
    E --> F["codexModelStage：Prompt 快照与持久调用记录"]
    F -->|可复用| G["返回原结果与 checkpoint"]
    F -->|需执行| H["Adapter：新 cwd → prepare → Codex CLI / Gateway"]
    H -->|正常完成| I["collect：核对输入，收集声明文件，私有存储回读"]
    H -->|符合保存条件| J["onFailure：校验并尝试保存工作快照"]
    I --> K["整篇 finish：组装原 FileAuthoringResult"]
    K --> G
    J --> L["沿用原失败或对账流程；快照本身不授权重发"]
    G --> M["AuthoringTaskResult：保留原 StageOutcome"]
    M -->|done| N["word_delivery：宿主独立检查候选"]
    R -->|已验证| N
    N -->|允许定向修复| C
    N -->|通过| O["按原交付策略登记成果"]
```

[整篇策略](../../apps/worker/src/file-authoring-stage.ts)负责基线、材料与知识、适用规则、格式、修复反馈及交付判断。[Runner](../../apps/worker/src/authoring-task-runner.ts)不选择业务策略，也不直接启动模型。它把可信指令和文件回调交给原 [codexModelStage](../../apps/worker/src/run-pipeline.ts) 与 [Adapter](../../apps/worker/src/codex-adapter.ts)。模型通过本机 CLI 的相对路径读写，Prompt 走标准输入；不把整个工作区或文件引用作为第二份模型响应。

## 输入与结果契约

| `AuthoringTask` 字段 | 作用 |
|---|---|
| `taskId`、`scope`、`runId`、`inputHash` | 标识任务及范围，执行前比对当前 Run 和输入哈希。`chapter` 只保留类型接入点。 |
| `name`、`logicalCallId`、`templateVersion`、`resultSchemaVersion` | 沿用 Prompt 阶段键、调用身份和版本。列表中任务 ID、阶段名、逻辑调用 ID 各自不能重复。 |
| `input.openAttempt`、`input.prepareFiles` | 整篇借用宿主的独立 cwd；小型输入可以省略借用，由 Adapter 创建 cwd。准备函数按尝试返回只读原件路径及摘要 `originals`、宿主保留的字节或原件路径 `hostFiles`，以及可选的保存前处理。 |
| `instructions`、`tools` | 同一份可信文本用于构造 Prompt 和写入 `task.md`、可选 `fixed-edit.md`。工具只从宿主白名单复制。材料、知识、用户说明和恢复记录仍是数据。 |
| `expectedOutputs`、`finish`、`validate` | 声明文件名、是否必需及是否来自宿主。Runner 收集后由策略生成业务结果，未声明的模型文件不入库。重放沿用同一校验器。 |

每次实际执行先建独立 `scratch/` 和 `output/`。整篇继续生成 `codex-file-input-v1` 的 `input.json`；已锁定的旧路径、修订日期、旧版财务索引及缺失清单的处理不变。宿主文件不能用模型写入的同名输出代替。收集和失败保存都先核对当前尝试的 cwd 和输入摘要。

| 整篇路径 | 收集时必需的文件 | 宿主后续职责 |
|---|---|---|
| Direct DOCX | `tracked.docx`、原始 `baseline.docx`、`input.json` | 复用冻结财务清单（如有），检查修订、财务、逐表和渲染结果 |
| 受控格式 | 原始 `baseline.docx`、`input.json`、`operations.json` | 用受信工具重建 Word，不接受模型自行生成的 Word 替代操作日志 |
| 其他仅修订稿 | `tracked.docx`、`input.json` | 继续核对来源及质量，不向用户多交清洁稿 |
| 历史双稿 | `tracked.docx`、`clean.docx` | 沿用历史交付检查与基线策略 |

表中只列收集器的最低要求。Direct 完成钩子仍要求 `delivery.md`，并不把钩子检查等同于交付检查。`table-decisions.json` 等辅助文件按原规则消费。模型输出限于普通单链接文件，按类型限制大小，写入当前 owner/project/run 和调用 ID 下的私有存储并校验 SHA-256 回读。缺少必需项时保留已收集文件、私有诊断和 `WORD_QUALITY_REJECTED`，不因缺稿再买一次调用。

`AuthoringTaskResult` 带上任务身份和原 `outcome`；`candidate` 是校验器认可的 `outcome.value` 引用，不是新持久化对象。`done` 只表示调用已有结果，**候选仍可能带 `error`**。未取得候选、候选带错误或收到取消信号时，不再派发下一张卡。整篇直接返回原阶段结果，`word_delivery` 仍单独持久化。用量、未知状态和对账只读原调用记录，不在 Runner 再计量。

## 失败、修复与重放

- 首次生成保留 `file-authoring-v1`。篇幅修复用 `file-authoring-size-repair-<轮次>`，财务和逐表修复分别用 `file-authoring-direct-financial-repair-v1`、`file-authoring-direct-table-repair-v1`。反馈轮次与同一逻辑调用的重放不能混用。
- 新调用在实际准备时锁定截止时间；已有结果可直接复用，不因过期重新准备。只有[现有许可范围](../../packages/contracts/src/recovery-capture.ts)内的逻辑调用才接入工作快照保存。按[恢复校验](../../apps/worker/src/file-authoring-recovery.ts)核对审计决定、输入、尝试和原截止时间后才能续跑。待对账、暂停、失败、停止状态原样返回。
- 同租约的整篇与修复串行借用原件，Adapter 在尝试结束归还。禁止并发借出或将 Run 根目录设为 cwd。`word_pair_delivery_recovery` 只读已登记结果，不存在时失败，不能回退到生成。

## 后续分章边界（未实现）

```mermaid
flowchart LR
    A["同一锁定快照"] --> B["整篇：1 张任务卡"]
    A -.-> C["目标：按原稿范围生成 N 张小任务卡"]
    B --> D["同一个 Runner / Adapter / Gateway"]
    C -.-> D
    D --> E["整篇候选"]
    D -.-> F["目标：验章、按原文顺序合并、导出一次修订稿"]
    F -.-> E
    E --> G["同一 word_delivery"]
```

后续由宿主分配章节范围、只读证据、独立调用 ID 和允许的工具；先验证首章实际落盘的正文与报告，再扩展到完整计划。需要另行实现章节完成钩子、恢复授权与预算、范围和覆盖校验、合并及导出。未验证隔离和多个任务同时写检查点前保持串行；不把整篇的原件移交方案直接并行化。失败不隐式改跑整篇，不发布局部结果。Python 可处理文档，不另起 Agent、模型 SDK 或账单。

[Runner 与恢复测试](../../apps/worker/src/file-authoring-recovery.test.ts)中的小型任务为合成输入，覆盖同名输出隔离、缺件停止、待对账、过期尝试和输入篡改。[整篇测试](../../apps/worker/src/file-authoring-format.test.ts)覆盖实际指令、生成与修复复用、受控编辑和交付。它们不代表分章已上线、真实模型验收或生产发布。
