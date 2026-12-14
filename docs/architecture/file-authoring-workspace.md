# BondBuddy File Authoring · Workspace 重构设计

## 第 1 层实现边界（2026-12-14）

| 范围 | 本层实际行为 |
|---|---|
| 工作区生命周期 | [Run 流水线](../../apps/worker/src/run-pipeline.ts)按租约持有一个 [FileAuthoringWorkspace](../../apps/worker/src/file-authoring-workspace.ts)，按需创建随机根目录。正常生成与 `word_delivery` 的修复在同一租约内复用；新租约从锁定输入和已授权快照重建，不接管旧目录。 |
| 原件和知识 | 当前整篇流程**串行移交**。宿主以 `rename` 在宿主目录和新任务 `cwd` 间移动已校验的单链接文件，不放开父目录权限。同哈希材料保留各自版本与角色，通常共用一份文件；旧快照锁定多个不同文件名时，需在本地按原布局还原。 |
| 每次尝试 | [Codex Adapter](../../apps/worker/src/codex-adapter.ts)保留独立进程目录、`HOME` 和 `CODEX_HOME`。新任务各有 `scratch` 和 `output`，仅按明确的修复输入或已授权快照恢复工作内容。宿主拒绝并发借出同一套原件。 |
| Direct 财务准备 | 正常生成和后续修复只构建一次索引与可信清单。宿主在模型运行前保留索引副本并冻结清单字节；可写的 `scratch/direct-material-index.jsonl` 仍按旧工具路径提供，不支持写时复制时需要普通副本。旧快照按原样恢复，未包含清单的快照不会补造清单。 |
| 清理 | 尝试结束清理任务目录，租约结束清理 Run 根目录；有界停机排空超时时，进程退出钩子只回收本进程登记的根目录。断电或 `SIGKILL` 不能保证执行钩子，未实现跨进程孤立目录回收。 |

**证据与目标分开。** [合成回归](../../apps/worker/src/file-authoring-format.test.ts)验证了同租约重试的下载次数、原件文件标识与输出隔离，以及整篇生成到逐表修复只触发一次 Python 财务索引构建。[恢复测试](../../apps/worker/src/file-authoring-recovery.test.ts)覆盖旧路径和旧清单行为。下文第一节描述改造前的基线，第二节是容量估算；后续多章目录、并发只读视图、统一 Runner、引擎开关和分章合并是目标设计，不是本层实现或生产实测。

## 设计目标

**一个 Run 一个业务工作区。** 多个 Agent 共享只读输入，各自拥有独立的轻量输出目录。

目标是减少重复下载、重复解析和本地磁盘峰值，避免并发写入冲突。首期仅重构 File Authoring 的整篇任务及修复调用，不同时上线分章。文中的多章目录、调度和切换开关是后续目标，不是已交付功能。

## 一、目前 BondBuddy 是如何创建工作区的？

以下现状基于 `development/v1.0.3` 的 `89e4f863`（2026-12-14）。Run 是用户提交的一次更新，Task 是整篇或其中一章，Attempt 是一次真正启动 Agent 的尝试。

目前确实是**每次 Codex Agent 执行尝试（Attempt）创建一个独立工作区**，但不是每次底层模型 HTTP 请求都创建一个。

| 层级 | 是否创建独立工作区 |
|---|---|
| 用户创建一次募集书更新任务（Run） | 没有统一的 Run 工作区 |
| Codex Agent 执行一次（Attempt） | 是 |
| Agent 内部多次调用模型 | 否 |
| Agent 内部执行 Python 工具 | 否 |
| 重新发起 Agent 修复任务 | 是 |
| 复用已完成的模型结果 | 否 |

#### 1. 创建工作区

[codex-adapter.ts 第 1030 行](https://github.com/ITSophiaXu/BondBuddy/blob/89e4f86309640d0abdf6476d7a148488a86c9866/apps/worker/src/codex-adapter.ts#L1030-L1035)

```typescript
const attemptDir = await mkdtemp(
  join(c.work_root, 'attempt-')
);

const cwd = join(attemptDir, 'cwd');
const home = join(attemptDir, 'home');
```

#### 2. 下载材料并初始化

[codex-adapter.ts 第 1054 行](https://github.com/ITSophiaXu/BondBuddy/blob/89e4f86309640d0abdf6476d7a148488a86c9866/apps/worker/src/codex-adapter.ts#L1052-L1056)

```typescript
await input.fileWorkspace.prepare(cwd);
```

这里会调用 [file-authoring-stage.ts 中的材料下载逻辑](https://github.com/ITSophiaXu/BondBuddy/blob/89e4f86309640d0abdf6476d7a148488a86c9866/apps/worker/src/file-authoring-stage.ts#L134-L168)。`loadUnifiedInput` 主要返回已校验的材料元数据和对象键，真正的原件下载发生在 `prepare`。

**Workspace 通过本地路径交给 Codex CLI。** Worker 把同一个 `cwd` 传给 [CLI 的 `--cd`](https://github.com/ITSophiaXu/BondBuddy/blob/89e4f86309640d0abdf6476d7a148488a86c9866/apps/worker/src/codex-adapter.ts#L377) 与 [子进程的 `cwd`](https://github.com/ITSophiaXu/BondBuddy/blob/89e4f86309640d0abdf6476d7a148488a86c9866/apps/worker/src/codex-adapter.ts#L615)，[Prompt 通过标准输入传递](https://github.com/ITSophiaXu/BondBuddy/blob/89e4f86309640d0abdf6476d7a148488a86c9866/apps/worker/src/codex-adapter.ts#L795)。传路径本身不复制文件，也不把整个工作区上传给模型。

#### 3. 执行结束后清理

[codex-adapter.ts 第 1211 行](https://github.com/ITSophiaXu/BondBuddy/blob/89e4f86309640d0abdf6476d7a148488a86c9866/apps/worker/src/codex-adapter.ts#L1210-L1212)

```typescript
finally {
  await rm(attemptDir, {
    recursive: true,
    force: true
  });
}
```

所以目前正常执行结束后不会一直保留这些工作区。

**真正的问题是并发时的峰值磁盘占用，以及重试时的重复下载和重复解析。**

## 二、如果直接基于现有代码进行章节并发，会有什么问题？

假设一份募集书的材料如下（示例，非实测）：

| 材料 | 大小 |
|---|---:|
| 历史募集书 | 30 MB |
| 年度财务报表 | 20 MB |
| 最近一期财务报表 | 10 MB |
| 审计报告 | 100 MB |
| 财务附注及其他材料 | 40 MB |
| **合计** | **200 MB** |

如果拆分成 17 个章节，每次调用原有完整工作区准备逻辑：

```mermaid
flowchart TD
    B[("Blob Storage<br/>200 MB")]

    B -->|下载 200 MB| A1["Chapter 1 Workspace"]
    B -->|下载 200 MB| A2["Chapter 2 Workspace"]
    B -->|下载 200 MB| A3["Chapter 3 Workspace"]
    B -->|下载 200 MB| A4["Chapter 4 Workspace"]

    A1 --> C1["重复建立索引"]
    A2 --> C2["重复建立索引"]
    A3 --> C3["重复建立索引"]
    A4 --> C4["重复建立索引"]

    style A1 fill:#ffe3e3,stroke:#d32f2f
    style A2 fill:#ffe3e3,stroke:#d32f2f
    style A3 fill:#ffe3e3,stroke:#d32f2f
    style A4 fill:#ffe3e3,stroke:#d32f2f
```

仅计算原始材料，不考虑临时文件、索引、模型日志和 Word 渲染：

| 场景 | 每次独立工作区 | 一个 Run 共享工作区 |
|---|---:|---:|
| 1 份募集书，4 章并发 | 800 MB | 200 MB |
| 1 份募集书，8 章并发 | 1.6 GB | 200 MB |
| 4 份募集书，每份 4 章并发 | 3.2 GB | 800 MB |
| 17 章累计材料下载量 | 3.4 GB | 200 MB |
| 17 章均尝试 3 次的累计下载量 | 10.2 GB | 200 MB |

表中前三行是原件同时驻盘的峰值，后两行是累计下载量。按十进制 1 GB = 1,000 MB 计算，假设每次独立尝试都完整下载、同一 Run 的共享工作区持续可用。这是并发改造前后的理论对比，不是当前整篇线上实测。单次整篇首次成功时，两种方式都只需约 200 MB 原件。

**估算口径：** 原件大小为 S、并发章节数为 C、实际执行尝试为 A。直接并发原逻辑时，原件峰值约为 C × S，累计下载约为 A × S；共享后两者在一次有效工作区生命周期内均为 S。进程迁移后按锁定版本重建，不承诺跨机器永久免下载。

因此，章节并发优化之前，确实应该先解决 Workspace 的复用问题。

---

## 三、推荐方案：One Run, One Workspace

一个用户提交的募集书更新任务对应一个物理工作区。

不同 Agent 在这个工作区中拥有自己的任务子目录，但不重复存储原始材料。

```mermaid
flowchart TD
    Blob[("Blob Storage")]

    Blob -->|只下载一次| R

    subgraph R["Run Workspace — 一份募集书一个工作区"]
        subgraph Shared["Shared — 共享只读区域"]
            M["materials<br/>原始材料"]
            K["knowledge<br/>知识库"]
            D["DocIR<br/>章节及原稿结构"]
            F["Financial Data<br/>财务台账及附注"]
            T["Tools<br/>公共工具"]
        end

        subgraph Tasks["Tasks — 独立可写区域"]
            A1["Task c01<br/>scratch + output"]
            A2["Task c02<br/>scratch + output"]
            A3["Task c03<br/>scratch + output"]
            AN["Task cN<br/>scratch + output"]
        end

        Shared -->|只读| A1
        Shared -->|只读| A2
        Shared -->|只读| A3
        Shared -->|只读| AN

        A1 --> Merge["Host Merge"]
        A2 --> Merge
        A3 --> Merge
        AN --> Merge

        Merge --> O["最终 Word 及摘要"]
    end

    O --> Storage[("Blob Storage")]

    style Shared fill:#e8f6e8,stroke:#43a047
    style Tasks fill:#e5f1ff,stroke:#4285d4
    style Merge fill:#fff2cc,stroke:#d6a400
```

核心原则：

- **一个 Run 一个物理工作区。**
- 一份原始材料只保存一次。
- 一份知识库只保存一次。
- 财务材料只解析一次。
- 每个 Agent 拥有独立的模型上下文。
- 每个 Agent 只能修改自己的输出。
- 工作区由宿主统一创建和销毁。

---

## 四、优化后的工作目录结构

我建议整篇和分章模式都采用同一套目录规范。

```text
work-root\
└── run-001\
    │
    ├── shared\                         # 共享只读区域
    │   ├── input.json
    │   │
    │   ├── materials\                  # 下载一次
    │   │   ├── m0.docx
    │   │   ├── m1.xlsx
    │   │   ├── m2.xlsx
    │   │   └── m3.pdf
    │   │
    │   ├── knowledge\                  # 准备一次
    │   │   ├── k0.md
    │   │   └── k1.md
    │   │
    │   ├── data\                       # 抽取一次
    │   │   ├── ledger.json
    │   │   ├── notes.json
    │   │   ├── period_mapping.json
    │   │   └── material-index.jsonl
    │   │
    │   ├── docir\                      # 拆分一次
    │   │   ├── manifest.json
    │   │   └── sections\
    │   │       ├── c01.md
    │   │       ├── c02.md
    │   │       └── c03.md
    │   │
    │   └── tools\                      # 公共工具
    │       ├── docfacts.py
    │       ├── docfind.py
    │       ├── doclint.py
    │       └── direct_batch.py
    │
    ├── tasks\                          # 轻量任务目录
    │   │
    │   ├── c01\
    │   │   ├── input.json
    │   │   ├── task.md
    │   │   ├── scratch\
    │   │   └── output\
    │   │       ├── chapter.md
    │   │       └── report.json
    │   │
    │   ├── c02\
    │   │   ├── input.json
    │   │   ├── task.md
    │   │   ├── scratch\
    │   │   └── output\
    │   │
    │   └── c03\
    │       ├── input.json
    │       ├── task.md
    │       ├── scratch\
    │       └── output\
    │
    ├── host\                           # 仅宿主访问
    │   ├── financial-plan.json
    │   ├── validation\
    │   ├── committed\
    │   └── merge\
    │
    └── output\                         # 最终交付
        ├── tracked.docx
        ├── delivery.md
        └── consistency-report.json
```

其中 `shared`、`host`、`tasks` 三个区域的权限不同。

| 目录 | 宿主 | 当前章节 Agent | 其他章节 Agent |
|---|---|---|---|
| `shared/materials` | 读写 | 按需只读 | 按需只读 |
| `shared/knowledge` | 读写 | 只读 | 只读 |
| `shared/data` | 读写 | 只读 | 只读 |
| `shared/docir` | 读写 | 当前授权章节只读 | 各自授权章节只读 |
| `shared/tools` | 读写 | 只读 | 只读 |
| `tasks/c01/scratch` | 读写 | 读写 | 不可访问 |
| `tasks/c01/output` | 读写 | 读写 | 不可访问 |
| `host` | 读写 | 不可访问 | 不可访问 |
| `output` 最终成果 | 读写 | 不可访问 | 不可访问 |

**共享工作区不等于所有 Agent 可以随意读写同一个目录。** 宿主准备并冻结公共输入，按任务授权只读资源。Agent 的 `cwd` 仍指向本轮任务子目录，不指向整个 Run 根。共享的是数据，不是对话历史。

**路径兼容。** 现有 `direct_batch.py` 会校验材料相对路径，`checkedFile` 会核验真实路径、文件类型和链接数。必须保持这些约束，不通过放开父目录、任意链接或全量复制解决兼容问题。共享区只保存可供任务读取的索引，财务验收依据保存在宿主私有区域。

---

## 五、整篇和分章模式如何统一？

我们甚至可以让它们的目录结构完全一致。

### 5.1 整篇模式

```env
BB_PROSPECTUS_ENGINE=whole
```

```text
run-001\
├── shared\
│   ├── materials\
│   ├── knowledge\
│   ├── data\
│   └── tools\
│
├── tasks\
│   └── whole\
│       ├── input.json
│       ├── task.md
│       ├── scratch\
│       └── output\
│           ├── tracked.docx
│           └── delivery.md
│
├── host\
└── output\
```

### 5.2 分章模式

```env
BB_PROSPECTUS_ENGINE=multi-chapter
```

```text
run-002\
├── shared\
│   ├── materials\
│   ├── knowledge\
│   ├── data\
│   ├── docir\
│   └── tools\
│
├── tasks\
│   ├── c01\
│   ├── c02\
│   ├── c03\
│   └── c04\
│
├── host\
└── output\
```

两者唯一的目录结构差异是任务数量及实际需要准备的内容。

| 属性 | 整篇模式 | 分章模式 |
|---|---:|---:|
| Run Workspace | 1 | 1 |
| 原始材料副本 | 1 | 1 |
| 材料下载轮次 | 1 | 1 |
| 知识准备轮次 | 1 | 1 |
| 财务准备轮次 | 1 | 1 |
| Task 数量 | 1 | N |
| 独立 Agent 上下文 | 1 | N |
| Agent Runtime 实现 | 1 | 1 |
| 最终募集书 | 1 | 1 |

以上是正常单次执行的目标设计。

---

## 六、Agent 重试时也不需要重新创建完整工作区

例如第五章执行失败。

```text
tasks\
└── c05\
    ├── input.json
    ├── task.md
    ├── scratch\
    ├── output\
    └── feedback.json
```

第一次执行时生成：

```text
output\
├── chapter.md
└── report.json
```

宿主检查发现 L10 财务期间错误，生成反馈：

```json
{
  "task_id": "c05",
  "attempt": 2,
  "errors": [
    {
      "rule": "L10",
      "block_id": "t0123",
      "message": "2025年末列引用了2024年末数据"
    }
  ]
}
```

下一次执行仍然复用：

- 原始材料。
- 财务台账。
- 章节原文。
- 已保存的修改结果。
- 宿主校验反馈。

但新一轮输出应使用独立的临时结果目录，或者由宿主先保存上一轮结果并清空本轮目标，避免误将上一次遗留的文件识别为本次成功输出。

```mermaid
flowchart LR
    A["Task c05"]
    B["第一次执行"]
    C["宿主校验"]
    D["生成 feedback.json"]
    E["第二次执行"]
    F["校验通过"]
    G["提交章节结果"]

    A --> B --> C
    C -->|失败| D --> E --> F
    C -->|通过| G
    F --> G

    S["共享材料及财务台账"] --> B
    S --> E

    style S fill:#e8f6e8,stroke:#43a047
```

不需要为了修正一个数字重新下载整套材料。上图以内容修正成功为例：同一请求重放先查持久化记录，真实修正使用独立请求标识和新一轮输出。调用状态不明确时先对账，不盲目重发。目录示例中的 `tasks/c05` 表示逻辑任务，实际执行可在其下使用带唯一标识的尝试目录。

---

## 七、如何在代码层面实现？

### 7.1 将 Workspace 生命周期从 Codex Adapter 提升到宿主

#### 现在

```typescript
async function runCodexProcess() {
  const workspace = await createWorkspace();

  try {
    await downloadMaterials(workspace);
    await prepareInputs(workspace);
    await executeAgent(workspace);
    await collectOutputs(workspace);
  } finally {
    await removeWorkspace(workspace);
  }
}
```

以上是当前生命周期的简化示意。实际创建与清理位于 `runContainedModelCall` 的尝试循环，`runCodexProcess` 负责启动子进程。

#### 优化后

```typescript
async function runFileAuthoring(ctx: StageContext) {
  const workspace = await createRunWorkspace(ctx);

  try {
    await prepareSharedInputs(ctx, workspace);

    const strategy = getAuthoringStrategy(ctx);

    const tasks = await strategy.buildTasks(workspace);

    const results = await runAuthoringTasks(
      ctx,
      workspace,
      tasks
    );

    const document = await strategy.postProcess(
      workspace,
      results
    );

    return await persistResult(ctx, document);

  } finally {
    await disposeRunWorkspace(workspace);
  }
}
```

统一 Agent Runtime：

```typescript
async function executeAuthoringTask(
  ctx: StageContext,
  workspace: RunWorkspace,
  task: AuthoringTask
) {
  const taskWorkspace = await prepareTaskWorkspace(
    workspace,
    task
  );

  return executeCodexAgent({
    cwd: taskWorkspace.root,
    readonlyInputs: taskWorkspace.sharedInputs,
    writableDirectories: [
      taskWorkspace.scratch,
      taskWorkspace.output
    ],
    task
  });
}
```

这里是建议的接口设计，并非现有代码。实际宿主必须跨越 `model_generation` 和 `word_delivery` 内的修复调用持有业务工作区；只有等所有子进程停止、成果或必要证据已持久化后才能回收。

建议保留 Codex 自己的轻量临时运行环境，例如独立的 `home`、`codex-home` 和进程运行文件，但不要在里面复制整份业务材料。

**业务工作区和 Codex 进程运行环境应该解耦。**

### 7.2 涉及修改的文件

| 文件 | 修改内容 |
|---|---|
| `file-authoring-workspace.ts` | 新增 Run Workspace 创建、下载、共享数据准备及销毁 |
| `authoring-task-runner.ts` | 统一任务工作目录、执行和重试 |
| `multi-chapter-stage.ts` | 分章准备、校验、合并 |
| `file-authoring-stage.ts` | 抽取当前材料下载逻辑，调用公共 Workspace |
| `codex-adapter.ts` | 支持宿主提供的任务目录，区分临时目录所有权 |
| `codex-file-permissions.ts` | 支持指定共享只读输入及任务独立写入权限 |
| `file-authoring-recovery.ts` | 避免恢复快照重复保存公共材料 |
| `direct-financial-workspace.ts` | 财务索引及清单提升至 Run 级别 |

当前其他业务仍可继续使用原有 Adapter 自动创建工作区的模式，只对 File Authoring 增加宿主管理工作区的能力，减少对问答、审核等任务的影响。

---

## 八、磁盘空间管理还需要考虑什么？

仅仅一个 Run 一个工作区还不够，我建议同时加入以下四个机制。

#### 1. 任务结束及时清理

| 状态 | 清理策略 |
|---|---|
| 成功 | 成果持久化并回读验证后清理 |
| 失败 | 保存必要诊断和恢复证据后清理 |
| 用户取消 | 停止全部相关 Agent 后清理 |
| 暂停 | 保存恢复快照后释放本地磁盘 |
| Worker 异常退出 | 由宿主回收确认已失效的孤立工作区 |

#### 2. 已完成章节及时释放空间

章节完成后，不需要一直保留：

```text
scratch\
模型临时文件
中间调试脚本
重复的尝试输出
```

只需要保留经过校验的：

```text
chapter.md
report.json
validation.json
```

以及必要的持久化调用记录和恢复证据。

#### 3. 不要将本地工作区当作持久化存储

建议保持：

| 数据 | 存储位置 |
|---|---|
| 原始用户材料 | Blob Storage |
| 已完成章节结果 | Blob Storage 或受控持久化存储 |
| 任务状态和检查点 | PostgreSQL |
| 模型调用及用量 | PostgreSQL |
| 执行过程文件 | 本地 Run Workspace |
| 最终 Word | Blob Storage |

Worker 重启或任务迁移到其他机器时，可以基于可信快照重建工作区，而不是依赖原机器的磁盘。

#### 4. 磁盘容量和并发联合控制

调度章节时，除了模型并发容量，还需要考虑：

- 可用磁盘空间。
- 当前 Run 的材料大小。
- 已生成的 DocIR 和财务台账大小。
- 活跃 Agent 的临时文件。
- 最终 Word 导出和 LibreOffice 渲染空间。

尤其是现有 `direct-docx-delivery.ts` 在 Word 渲染阶段还会创建额外的临时目录。这部分峰值也需要计算进去。

---

#### 5. 分阶段交付与验收

| 交付层 | 本层范围 | 验收依据 |
|---|---|---|
| 1 · Workspace | 先服务现有整篇和修复链路，不开启分章 | 同一执行周期每份材料只下载一次；校验输入与索引复用、不同尝试输出隔离、异常清理、旧恢复行为兼容 |
| 2 · 统一执行 | 先让一张整篇 Task 走公共 Runner | 保留原调用标识、Prompt、计量、取消与交付行为，不引入第二套 SDK |
| 3 · 文档能力 | Python 准备、验章、合并与导出 | 合成材料覆盖章节边界、修订还原、遗漏或越界拒绝；不依赖模型执行 |
| 4 · 分章接入 | 单变量选择、首章验证、有限并发与局部修正 | 默认整篇，恢复不切换引擎；校验不同章节同名文件互不覆盖、用量可核对、失败不发布半成品 |

测试时分别记录材料下载字节、索引构建次数、共享目录物理占用、活跃任务临时写入、交付渲染峰值和回收后残留。异常回收必须核对租约、目录归属和在途进程；不得按目录年龄直接删除活跃工作区。

## 九、最终推荐架构

工作区重构遵循以下五个原则：

| 设计项 | 最终方案 |
|---|---|
| **One Run, One Workspace** | 一次募集书更新只有一个业务工作区 |
| **One Input, One Copy** | 原始材料和共享准备数据在本地只保留一份 |
| **One Task, One Writable Scope** | 每个任务拥有自己的轻量写入范围 |
| **One Runtime** | 整篇和分章共用同一套 Agent 执行代码 |
| **One Delivery** | 无论执行多少章节，只交付一份最终募集书 |

**共享的是文件和可信数据，隔离的是模型上下文、任务输出及执行状态。**

这样既能避免多章节并发带来的磁盘空间放大问题，也能保留各个 Agent 独立执行和独立恢复的能力。
