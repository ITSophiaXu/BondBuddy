# [Phase 1/4] Workspace 重构

**Phase 1 状态：离线专项已通过，扩大回归仍有基线失败；本阶段真实案例 E2E 尚未单独放行。** 后续阶段的真实运行已使用本工作区并覆盖多沙箱并发只读，见文末“Phase 3/4 对工作区的使用”。 2026-12-15 用户单独允许基于本阶段 PR 推进 [Phase 2 开发与 PR](./file-authoring-task-runtime.md)，不代表本阶段已通过验收。下文调用图、路径归属及复验记录对应 Phase 1 基线。

阶段总纲：[File Authoring 四阶段实施与验收](./file-authoring-roadmap.md) · [Worker 开发约定](../../apps/worker/README.md)

本阶段只改 File Authoring 的文件组织和生命周期。整篇模式仍用已有 Codex CLI、Model Gateway、调用日志、计量、恢复授权、财务算法和 Word 检查。没有新增分章路由、统一 Runner、DocIR 解析或公开契约。下文的并发是工作区能力和合成验证，不表示生产整篇任务已经拆分执行。

## 从旧目录到当前实现

基线 `89e4f86309640d0abdf6476d7a148488a86c9866` 中，Adapter 为每次执行创建 `attempt-*/cwd`、`home` 和 `codex-home`。宿主在 cwd 下载材料、写知识和工具、做格式准备或直编索引；收集文件后整个 attempt 被删除。`word_delivery` 需要定向修复时再次进入生成，原工作区已不存在。把这种做法直接扩展到多任务会重复下载和解析；共用可写 cwd 又会覆盖同名文件。

现在 `runPipelineOnce` 为本次 claim 持有 `FileAuthoringWorkspace`。实际根在首次需要执行文件任务时才创建；已有完整结果的纯重放不为此重新下载原件。一个 Run、一个有效租约、一个物理根。不同尝试**同时访问同一份文件**：每个尝试的 cwd 里有指向 `shared/` 的目录链接（Linux 为目录符号链接，Windows 为无需特权的 junction），不移动或复制原件、不用特权挂载，也不把整个根交给 Agent。

```text
${BB_PARSE_STAGING_DIR 或 config.work_root}/file-authoring/
├── attempt-<随机值>/                   Adapter 私有，逐轮删除
│   ├── home/
│   └── codex-home/
└── runs/
    ├── .admission.lock                仅串行化准入、过期清理和根删除
    └── run-<真实Run ID>-<随机值>/     仅宿主持有，随机后缀隔离各次租约
        ├── .owner.lock
        ├── shared/                    只能包含下面三个目录（SHARED_DIRECTORIES），整体授予沙箱只读
        │   ├── materials/m0.docx …    原始文件，含授权续改成果
        │   ├── knowledge/k0.md …
        │   └── data/
        │       ├── direct-material-index.jsonl   直编，宿主每租约建立一次
        │       └── docir/ledger.json、notes.json  [Phase 4] 仅分章：DocIR 台账与附注，全 Run 一份
        ├── host/                      仅宿主可见，不授予沙箱
        │   ├── input.json             宿主锁定输入
        │   ├── financial-plan.json    直编宿主清单，旧任务可能没有
        │   └── docir/                 [Phase 4] 仅分章：DocIR 规划（prep、prepare.json）与逐章校验文件
        └── tasks/<taskId>/attempt-<随机值>/       本轮 cwd
            ├── materials -> ../../../shared/materials   目录链接
            ├── knowledge -> ../../../shared/knowledge   目录链接
            ├── data      -> ../../../shared/data        目录链接
            ├── input.json             保留 v1 原字节和相对路径
            ├── shared-inputs.json     宿主只读声明：共享文件及摘要，绑定 input.json 的 SHA-256
            ├── task.md、辅助脚本（read_material.py 等，与基线相同）
            ├── template-manifest.json、fixed-edit.md、authoring-batch-policy.json   受控编辑，按策略
            ├── quality-feedback.json、previous/             按修复类型
            ├── scratch/               仅本轮可写：脚本、工作记录、PDF 页缓存、游标
            └── output/                仅本轮可写：候选稿或操作日志
```

`taskId` 现在取已有逻辑调用 ID，例如 `file-authoring-v1`、`file-authoring-size-repair-1` 或 `file-authoring-direct-table-repair-v1`。随机的物理尝试名不改变账务、调用 ID 或检查点语义。准备阶段只建立所需模式的文件，不生成尚不存在的财务事实中心或 DocIR。原件、知识和直编索引不按尝试复制；输入描述、指令、几 KB 的辅助脚本和受控编辑的模板清单仍逐轮写入 cwd，与基线位置相同，因此提示词无需改写路径。宿主侧质量检查、渲染、财务核对和格式重放保持基线做法（各自的临时目录），不在本阶段改动。

```mermaid
flowchart TD
    L["领取 Run，绑定 owner / project / revision / hash / lease"] --> J{"持久结果可复用？"}
    J -->|是| D["word_delivery：按锁定引用重放"]
    J -->|否| P["首次准备：校验原件、写知识、生成所需索引"]
    P --> S["shared：单份固定只读文件"]
    P --> H["host：锁定输入与私有财务计划"]
    S -->|只读| A["任务 A / 尝试 1"]
    S -->|可同时只读| B["任务 B / 尝试 1"]
    A --> X["A 的 scratch 和 output"]
    B --> Y["B 的 scratch 和 output"]
    X --> C["宿主验输入、收集候选、私有 Blob 读回"]
    Y --> C
    C --> D
    H --> D
    D -->|已授权定向修复| R["新尝试：仅注入绑定草稿及反馈"]
    S --> R
    R --> C
    D -->|通过| O["宿主最终输出、原有提升与下载授权"]
    O --> F["排空尝试并回收根"]
    D -->|失败、取消、暂停或租约结束| F
```

## 函数调用关系

上方为调度者，下方按阶段分组：每租约一次的准备、每次尝试的 cwd 与启动、Agent 在沙箱内经链接读取、收集恢复与清理。`containedModelCall` 出边上的数字 1–5 是一次尝试内的调用顺序；实线为直接调用，虚线为 Agent 进程内的调用或等待关系。

```mermaid
flowchart TB
  classDef new fill:#fbe6da,stroke:#c2410c,color:#2b2622
  classDef mod fill:#ffffff,stroke:#c2410c,color:#2b2622
  classDef py fill:#eef3fb,stroke:#4a6fa5,color:#2b2622

  subgraph P0["调度"]
    direction TB
    RP["runPipelineOnce<br/>run-pipeline.ts"]:::mod
    ST["fileAuthoringStage.run<br/>file-authoring-stage.ts"]:::mod
    CM["containedModelCall<br/>codex-adapter.ts"]:::mod
  end

  subgraph P1["租约准备（每租约一次）"]
    direction TB
    NW["new FileAuthoringWorkspace<br/>file-authoring-workspace.ts"]:::new
    LD["workspace.load → loadUnifiedInput<br/>file-authoring-workspace.ts"]:::new
    OA["openAttempt<br/>file-authoring-stage.ts"]:::new
    OP["workspace.open<br/>file-authoring-workspace.ts"]:::new
    AD["admit · reserveBytes · workspaceLimits<br/>file-authoring-workspace.ts"]:::new
    PI["prepareInputs<br/>file-authoring-stage.ts"]:::new
    RF["recoverFinancialPlan<br/>file-authoring-recovery.ts"]:::new
    PD["prepareDirectFinancialWorkspace<br/>direct-financial-workspace.ts"]:::mod
    IX["direct_batch.py index --input<br/>direct_batch.py"]:::py
  end

  subgraph P2["每次尝试：cwd 与启动"]
    direction TB
    PR["prepare(cwd)<br/>file-authoring-stage.ts"]:::mod
    LK["attempt.link()<br/>file-authoring-workspace.ts"]:::new
    WB["writeSharedBinding<br/>file-authoring-workspace.ts"]:::new
    VP["verifyFilePermissions<br/>codex-file-permissions.ts"]:::mod
    FP["filePermissionArgs<br/>codex-file-permissions.ts"]:::mod
    RC["runCodexProcess → buildCodexArgs<br/>codex-adapter.ts"]:::mod
  end

  subgraph P3["沙箱内经链接读取（Agent）"]
    direction TB
    IM["callAuthoringImageTool → sharedImage<br/>authoring-image-tools.ts"]:::new
    PT["continuation · fixed_edit · preflight<br/>reverse_audit · direct_batch"]:::py
    SI["shared_input → _linked_directory<br/>workspace.py"]:::py
  end

  subgraph P4["收集、恢复与清理"]
    direction TB
    CO["collect · onFailure<br/>file-authoring-stage.ts"]:::mod
    VI["verifyInputs<br/>file-authoring-stage.ts"]:::new
    SR["saveFileAuthoringRecovery<br/>file-authoring-recovery.ts"]:::mod
    RL["attempt.release → removeAttempt<br/>file-authoring-workspace.ts"]:::new
    CL["workspace.close<br/>file-authoring-workspace.ts"]:::new
  end

  RP --> ST -->|codexModelStage| CM
  RP --> NW
  ST --> LD
  CM -->|1| OA --> OP --> AD
  OP -->|首次| PI
  PI --> PD --> IX
  PI -->|旧快照恢复| RF
  CM -->|2| PR
  PR --> LK
  PR --> WB
  CM -->|3| VP --> FP
  CM -->|4| RC --> FP
  RC -.->|Agent 调用| IM
  RC -.->|Agent 调用| PT --> SI
  CM -->|5| CO
  CO --> VI
  CO -->|失败快照| SR
  CM -->|finally| RL
  RP -->|finally| CL
  CL -.->|等待未释放的尝试| RL
```

图例：橙底为本 PR 新增，白底为修改，蓝底为 Python 工具。

| 函数 | 作用 |
| --- | --- |
| `FileAuthoringWorkspace`（`load` / `open` / `close`） | 绑定本次租约；输入只加载一次；`open` 首次准入并准备 `shared/`，之后每次核对指纹、检查 `shared/` 白名单并发放空的尝试目录；`close` 等待尝试释放后默认删除整个 Run 根，显式测试保留开关例外，锁仍正常释放。 |
| `admit` · `reserveBytes` · `workspaceLimits` | 在 `.admission.lock` 下统计活跃根与预留、清理过期遗留根，按可配置的上限、预留和最低空闲判断是否准入。 |
| `openAttempt` · `prepareInputs` | 编制阶段交给 Adapter 的回调：前者向工作区申请尝试，后者在首次准入时把原件、知识、直编索引写入 `shared/`，锁定输入与财务清单写入 `host/`。 |
| `prepare(cwd)` · `attempt.link()` · `writeSharedBinding` | 每次尝试：建立三个目录链接，写入 `input.json`、`shared-inputs.json`（共享文件摘要）、提示词、辅助脚本和模板清单。 |
| `verifyFilePermissions` · `filePermissionArgs` | 授予本 Run 的 `shared/` 只读，并在实际沙箱中探测：经链接可读，写 `shared/`、读 `host/` 与所有者锁均被拒绝。 |
| `sharedImage` · `shared_input` | Agent 侧读取共享文件的唯一例外入口：名称须在绑定文件和锁定输入中登记，链接须仍指向本 Run 的 `shared/`。 |
| `verifyInputs` · `collect` · `saveFileAuthoringRecovery` | 收集前核对共享文件与每轮写入的只读文件未变；失败快照保留宿主财务清单，不保存可写索引。 |
| `removeAttempt` | 先解除目录链接再删除尝试目录，避免删除时进入 `shared/`。 |

新建工作区的物理根名称包含真实 Run ID 和独立随机后缀，用于关联业务记录但不作为恢复标识。
同一个 Run 换租约时仍创建新根，不复用旧目录；准入和遗留回收同时识别旧的纯随机名称与新名称。

## 输入、路径和权限

| 旧工作区路径 | 本阶段路径与访问规则 |
| --- | --- |
| `cwd/materials/*`、`cwd/knowledge/*` | 物理位置为 `shared/materials/*`、`shared/knowledge/*`，经 cwd 中的同名目录链接访问。`input.json`、续跑引用、图像工具和 Agent 命令都照旧用 `materials/m0.docx` 等相对路径，不需要前缀或映射。 |
| `cwd/*.py` | 不变，仍逐轮复制到 cwd 根目录。直编额外复制 `workspace.py`，供 `direct_batch.py` 经链接读取 `data/`。 |
| `scratch/direct-material-index.jsonl` | `data/direct-material-index.jsonl`（即 `shared/data/`）。宿主每租约建立一次，`search` 直接读取，任务内 `index` 返回复用信息；`direct-task.md` 写明此路径。旧任务恢复且索引不存在时仍在 scratch/ 重建。 |
| `cwd/template-manifest.json` | 不变，逐轮在 cwd 生成。 |
| `scratch/.host-financial-occurrences.json` | `host/financial-plan.json`。恢复协议保留旧键名，实际字节来自宿主；不在新尝试的可写区恢复此文件。 |
| `cwd/output/*` | 每轮独立目录。仅宿主读取声明的普通单链接文件，保留原大小上限、归属、摘要、持久化与读回检查。 |

基线工具大多拒绝穿出 cwd 或经过链接的路径。`workspace.py` 的 `shared_input()` 是唯一例外：名称须在 `shared-inputs.json` 中声明摘要、在锁定输入中固定，且所经链接仍指向本 Run 的 `shared/` 下同名目录；链接被改指他处时即使字节相同也拒绝。`continuation`、`fixed_edit`、预检、反向核查和 `direct_batch` 经它读取共享文件；`read_material`、`pdf_pages`、`check` 只检查文件本身，经链接即可读取，代码与基线相同。TS 侧图像工具按同一规则定位 `shared/`。Stop 只检查当前尝试的必需文件；存在性不等于质量通过。

`codex-file-permissions.ts` 在现有文件编制权限上整体授予本 Run 的 `shared/` 只读（先核对它确为该尝试所属 Run 的 `shared/`）。`shared/` 内容由准入时的白名单检查约束：只允许 `SHARED_DIRECTORIES`，否则不发放尝试。当前 cwd 只读，唯有其中 `scratch` 和 `output` 可写；不授权整个 Run、`host`、其他尝试。启动前探针在实际沙箱中确认：经链接与直接读 `shared/` 结果一致，写 `shared/`、读 `host/` 及所有者锁均被拒绝；探针失败时不创建供应商意图。文件模式不是同 UID 任务的隔离边界，必须配合实际沙箱。其他业务不获得这些新增权限。

**新增共享目录：** 在 `file-authoring-workspace.ts` 的 `SHARED_DIRECTORIES` 中追加名称，在编制阶段的准备回调中写入文件并登记摘要，更新 `file-authoring-workspace.test.ts` 的白名单测试；如需 Python 工具读取，同步 `workspace.py` 的 `LINKS` 与名称规则。宿主专用文件放 `host/`。

## 生命周期、恢复和限制

1. `run-pipeline.ts` 复用现有心跳、终止信号和每次调用的输入校验。`file-authoring-workspace.ts` 绑定用户、项目、Run、输入版本和哈希、job、租约 token 与信号。并发调用等待同一准备 Promise；准备失败不发出尝试，不发布半成品。原件校验失败或索引不可用时报错，不静默复制整包或降级为可写共享区。
2. 重试前复核文件身份，收集及失败快照前核对只读输入摘要。受控编辑保留修订时间；修复仅从已有绑定和私有 Blob 注入必要的草稿、操作日志、逐表记录及反馈，不扫描旧目录。新任务和恢复都不能由模型选择宿主路径。收集候选、质量通过、持久交付是三个不同的状态。
3. 已授权恢复仍验证原 attempt、逻辑调用、输入、截止时间、文件键、大小和摘要。新快照只保存锁定输入、可恢复工作及必要的私有计划，不复制物理共享索引。旧快照中的索引先核验再丢弃，按锁定原件重建；旧任务没有宿主计划时不把新计划冒充旧证据。已完成调用走原日志重放，纯交付重放仍能只靠持久化引用运行。
4. Adapter 在 `finally` 释放本轮 cwd、home 和 codex-home。宿主停止接收新尝试并等待已发出的尝试释放，再清理根。成功、失败、暂停、取消和租约结束都经过管道 `finally`。换机、进程退出或换租约后不复用旧目录；**一次准备是同一有效租约内的保证**，不是永久缓存。
5. Linux `flock` 保护活跃根。新准入时仅清理已登记、标记至少 30 分钟且能取得独占锁的遗留根。无标记目录不猜测删除。受管根上限、每根额外预留和最低空闲可配置：`BB_AUTHORING_WORKSPACE_MAX_RUNS`（默认 64）、`BB_AUTHORING_WORKSPACE_HEADROOM_MB`（默认 384）、`BB_AUTHORING_WORKSPACE_MIN_FREE_MB`（默认 384）；非正整数视为配置错误。准入按材料声明大小（缺失时每份按 100 MiB）、每根额外预留、已有预留及最低空闲判断。不是文件系统硬配额；大输出、渲染、OCR 或异常终止仍需容量监控。无后续准入时不会主动扫描旧根。

## 离线证据与估算边界（2026-12-14）

> 下表对应改为目录链接之前的实现（当时 `shared/` 还含 `input.json`、`tools/` 与 `data/template-manifest.json`），保留作对照。目录链接版本的复验见文末。

代码 `d0e445d444027595c286b54f3656afcdd382fe66`，对照 `89e4f86309640d0abdf6476d7a148488a86c9866`。只用合成材料；没有真实客户、供应商调用、生产系统或发布凭据。

| 项目 | 实测结果 |
| --- | --- |
| 并发与隔离 | 固定 Codex CLI 0.167.0 的两个 Linux sandbox 实际重叠打开同一 inode，摘要一致；不能写原件或当前输入，不能读写兄弟输出及宿主计划。同名输出分别保存，释放一轮后另一轮仍可用。另测失效 token、准备异常、取消、带锁根、无锁遗留根和容量不足。 |
| 整篇到修复 | 合成逐表修复和篇幅修复各两轮。两例分别只加载、下载原件一次；用 Node 子进程事件计数，实际 `direct_batch index` 或 `fixed_edit prepare` 各一次。前后路径、inode、ctime 和 SHA-256 不变。修复触发条件是合成的，逐表案例的渲染与审计返回是模拟值。 |
| 完整 Adapter | WSL Docker 等价 Worker 镜像分别装入上述两个版本的完整 Worker 编译产物及对应 Python 包；运行用户 `node`（UID 1000），Node 22.24.0、Python 3.11.2、原 `/opt/venv` 与 CLI 包装，使用仓库 `deploy/local-prelaunch/security/codex-seccomp.json`、只读根、`cap_drop ALL`、`no-new-privileges`、断网。两版未经改动的权限预检、内存日志、合成 CLI、真实固定编辑及 Word 质量检查都通过；各读取原件一次、Gateway 请求 0、退出后残留尝试和 Run 根均为 0。不是生产 AppArmor 验收。 |
| 扩大回归对照 | Docker 基线 47/49，新版 54/56；裸 WSL Worker 98/100。两项同名旧失败为篇幅修复后质量拒绝、跨发行人跨品种预检拒绝。Python 六组合成用例基线 165、新版 166；两边均 3 失败、5 错误、1 跳过，涉及原有 `document_size` 模块缺失、章节/篇幅预期和本地 OCR 条件。跳过的扫描 PDF 用例在两版镜像内均用本地 Tesseract 5.3.0 补跑通过。裸 WSL 直接执行完整探针两版均 `AUTHORING_FILE_SANDBOX_UNAVAILABLE`，不能用权限专项通过替代；以匹配的本地 Worker 容器另行验证如上。 |

**空间估算：** 若共享输入为 S，第 i 个活跃尝试的工作数据为 Wᵢ，宿主临时和最终输出为 H，则新设计约为 `S + ΣWᵢ + H`；旧设计 N 轮并存约为 `N × S + ΣWᵢ + H`。这不是节省比例或耗时承诺。Word 重放、持久化读回、格式产物和模型自行产生的中间数据仍有成本。

**空间采样：** 在上述新版 Docker 的临时 staging 卷，用一份合成 DOCX 和 4 MiB 合成文本，两个沙箱各自真实执行 `direct_batch.py apply`，两份原件各读取一次，两个同名修订稿摘要不同。两轮写完、释放前 `du -s -B1`：根 8,667,136 字节，shared 8,609,792 字节，每轮 24,576 字节，host 4,096 字节；释放一轮后根 8,642,560 字节。仅为该时点的分配空间，**不是峰值、生产磁盘或真实业务规模**。

专项复验可在匹配的离线 Worker 中设置 `BONDBUDDY_TEST_PYTHON=/opt/venv/bin/python`、`BONDBUDDY_TEST_CODEX_SANDBOX=/usr/local/bin/codex`，从 `apps/worker` 执行：

```sh
node --test dist/codex-file-authoring.test.js dist/file-authoring-workspace.test.js \
  dist/file-authoring-recovery.test.js dist/file-authoring-format.test.js \
  dist/file-authoring-bad-input.test.js dist/file-authoring-completion.test.js
```

上述命令包含已列明的两个基线失败。真实案例须另行授权，记录固定 SHA、材料范围、实际 Run、模型与用量、API/数据库/存储、下载与渲染、修订还原、财务核验、重试覆盖和磁盘峰值。未完成这些步骤前，不开启后续阶段，不将离线结果标为真实验收通过。

## 目录链接版本复验（2026-12-14，`72da5db9`）

| 项目 | 结果 |
| --- | --- |
| Windows 全量 Worker | 1314 项：1061 通过、40 失败、213 跳过；同机对照 `cec1bfae` 1312 项、40 失败，失败清单逐条相同，新增 2 项为平台无关用例（容量配置、授权范围）。 |
| WSL（AlmaLinux 10，Node 22.23.4，Python 3.12.12） | 工作区专项全部通过：容量配置、只授权本 Run 的 `shared/`、单次准备与链接发放、释放不影响 `shared/`、`shared/` 白名单、运行数上限、过期根清理、准备失败或取消；图像工具、恢复相关用例通过。`codex-file-authoring` 6 项因裸 WSL 无实际沙箱报 `AUTHORING_FILE_SANDBOX_UNAVAILABLE`，与上表旧版现象一致。 |
| Python `test_direct_batch` | Windows（junction）与 WSL（符号链接）均 7/7 通过，含链接被改指他处时拒绝读取。 |
| 未覆盖 | 真实 Codex 沙箱下的两轮并发读取与启动前探针（需 `BONDBUDDY_TEST_CODEX_SANDBOX`）、Docker 等价 Worker 镜像、真实案例 E2E。（并发读取已在下节的真实运行中覆盖） |

## Phase 3/4 对工作区的使用（2026-12-16）

`[Phase 4/4]` 分章模式（`BB_PROSPECTUS_ENGINE=multi-chapter`）与整篇共用本工作区，不另建目录：

- `FileAuthoringWorkspace.ready()`：与 `open` 相同的准入与一次准备，但不发放尝试目录；`close()` 同样等待它结束。分章在首个章节任务前调用它完成规划。
- 准备回调在整篇的 `prepareInputs` 之后运行 `host prepare`，产物写入 `host/docir/`；`ledger.json`、`notes.json` 复制到 `shared/data/docir/` 并加入共享文件摘要，每次收集前与其他共享文件一同核对。
- 每章每次尝试的 `taskId` 为逻辑调用 ID `docir-<章>-a<n>`，即 `tasks/docir-c05-a1/attempt-*`。章节工作区在该尝试的 `output/docir/`，经 `task.json` 指向 `../../data/docir/`（尝试目录的 `data` 链接），不复制台账。

| 真实运行（任丘06，17 章，4 并发） | 结果 |
| --- | --- |
| `5b9e7efb`（规划在系统临时目录，台账逐次复制） | 观测器链接检查 32,607 次、材料摘要检查 4,454 次，异常 0；`tasks/` 30 MB |
| `99d18bdb`（规划在 `host/docir/`，台账共享） | 材料摘要检查 3,875 次，链接、摘要与锁定输入异常 0；尝试目录中台账副本 0；`tasks/` 8.3 MB，`shared/` 5.2 MB，`host/` 11 MB |

分章模式仍会建立直编索引：它与交付财务核对所需的 `host/financial-plan.json` 由同一遍 `direct_batch.py index` 生成。
