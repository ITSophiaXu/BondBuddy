# [Phase 1/4] Workspace 重构

**状态：重新开发中。离线专项已通过，扩大回归仍有基线失败；未做真实案例 E2E，不放行 Phase 2。**

阶段总纲：[File Authoring 四阶段实施与验收](./file-authoring-roadmap.md) · [Worker 开发约定](../../apps/worker/README.md)

本阶段只改 File Authoring 的文件组织和生命周期。整篇模式仍用已有 Codex CLI、Model Gateway、调用日志、计量、恢复授权、财务算法和 Word 检查。没有新增分章路由、统一 Runner、DocIR 解析或公开契约。下文的并发是工作区能力和合成验证，不表示生产整篇任务已经拆分执行。

## 从旧目录到当前实现

基线 `89e4f86309640d0abdf6476d7a148488a86c9866` 中，Adapter 为每次执行创建 `attempt-*/cwd`、`home` 和 `codex-home`。宿主在 cwd 下载材料、写知识和工具、做格式准备或直编索引；收集文件后整个 attempt 被删除。`word_delivery` 需要定向修复时再次进入生成，原工作区已不存在。把这种做法直接扩展到多任务会重复下载和解析；共用可写 cwd 又会覆盖同名文件。

现在 `runPipelineOnce` 为本次 claim 持有 `FileAuthoringWorkspace`。实际根在首次需要执行文件任务时才创建；已有完整结果的纯重放不为此重新下载原件。一个 Run、一个有效租约、一个物理根。不同尝试**同时访问同一份文件**，不移动原件、不做软硬链接、不用特权挂载，也不把整个根交给 Agent。

```text
${BB_PARSE_STAGING_DIR 或 config.work_root}/file-authoring/
├── attempt-<随机值>/                   Adapter 私有，逐轮删除
│   ├── home/
│   └── codex-home/
└── runs/
    ├── .admission.lock                仅串行化准入、过期清理和根删除
    └── run-<随机值>/                  仅宿主持有，名称不是可恢复标识
        ├── .owner.lock
        ├── shared/
        │   ├── input.json             宿主锁定输入，非 Agent 工作目录
        │   ├── materials/m0.docx …    原始文件，含授权续改成果
        │   ├── knowledge/k0.md …
        │   ├── data/
        │   │   ├── direct-material-index.jsonl   直编
        │   │   └── template-manifest.json       受控编辑
        │   ├── docir/                 仅预留，未授权、无拆分数据
        │   └── tools/                 公共 Python 工具，按模式安装
        ├── tasks/<taskId>/attempt-<随机值>/       本轮 cwd
        │   ├── input.json             保留 v1 原字节和逻辑路径
        │   ├── shared-inputs.json     宿主只读映射，绑定 input.json 的 SHA-256
        │   ├── task.md
        │   ├── fixed-edit.md、authoring-batch-policy.json   按策略
        │   ├── quality-feedback.json、previous/             按修复类型
        │   ├── scratch/               仅本轮可写：脚本、工作记录、PDF 页缓存、游标
        │   └── output/                仅本轮可写：候选稿或操作日志
        ├── host/
        │   ├── financial-plan.json    直编宿主清单，旧任务可能没有
        │   ├── validation/            质量、渲染、逐表与兼容财务检查的临时目录
        │   ├── committed/             已收集且读回核验的私有文件引用，不代表验收
        │   └── merge/                 受控编辑操作重放临时区，不执行章节合并
        └── output/                    仅宿主写入：通过交付检查的 tracked、按策略的 clean
```

`taskId` 现在取已有逻辑调用 ID，例如 `file-authoring-v1`、`file-authoring-size-repair-1` 或 `file-authoring-direct-table-repair-v1`。随机的物理尝试名不改变账务、调用 ID 或检查点语义。准备阶段只建立所需模式的文件，不生成尚不存在的财务事实中心或 DocIR。少量输入描述和指令逐轮写入，原件、知识、索引及工具不按尝试复制。

```mermaid
flowchart TD
    L["领取 Run，绑定 owner / project / revision / hash / lease"] --> J{"持久结果可复用？"}
    J -->|是| D["word_delivery：按锁定引用重放"]
    J -->|否| P["首次准备：校验原件、写知识、生成所需索引"]
    P --> S["shared：单份固定只读文件"]
    P --> H["host：私有财务计划及检查区"]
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

## 输入、路径和权限

| 旧工作区路径 | 本阶段路径与访问规则 |
| --- | --- |
| `cwd/materials/*`、`cwd/knowledge/*` | `shared/materials/*`、`shared/knowledge/*`。`input.json`、续跑引用、图像工具仍用 `materials/m0.docx` 等逻辑名；直接文件访问加 `../../../shared/` 前缀。 |
| `cwd/*.py` | `../../../shared/tools/*.py`。例如 `python ../../../shared/tools/direct_batch.py search --terms '["报告期"]'`。运行时目录说明也适用于旧的固定提示，不改写旧快照。 |
| `scratch/direct-material-index.jsonl` | `shared/data/direct-material-index.jsonl`。宿主一次建立，`search` 直接读取，任务内 `index` 返回复用信息。模型自己写的同名 scratch 文件不是索引。 |
| `cwd/template-manifest.json` | `shared/data/template-manifest.json`。受控编辑仍从锁定原稿检查并重放操作。 |
| `scratch/.host-financial-occurrences.json` | `host/financial-plan.json`。恢复协议保留旧键名，实际字节来自宿主；不在新尝试的可写区恢复此文件。 |
| `cwd/output/*` | 每轮独立目录。仅宿主读取声明的普通单链接文件，保留原大小上限、归属、摘要、持久化与读回检查；最终输出与候选稿分离。 |

`file-authoring-stage.ts` 生成清单，`workspace.py` 从固定目录层次推导共享位置，不接受调用方传入的任意共享根。材料和知识必须同时出现在清单和锁定输入中。`direct_batch` 的编辑计划仍限于工作区；`fixed_edit`、预检、反向核查、PDF、图片和续跑分别保留原有路径、文件、摘要或页缓存校验。Stop 只检查当前尝试的必需文件；存在性不等于质量通过。

`codex-file-permissions.ts` 仅在现有文件编制权限上增加 `materials`、`knowledge`、`data`、`tools` 四个只读目录。当前 cwd 只读，唯有其中 `scratch` 和 `output` 可写；不授权整个 Run、`shared` 根、`host`、其他尝试或最终输出。沿用最小运行时、禁网和实际 CLI 启动前探针，探针失败时不创建供应商意图。文件模式不是同 UID 任务的隔离边界，必须配合实际沙箱。其他业务不获得这些新增权限。

## 生命周期、恢复和限制

1. `run-pipeline.ts` 复用现有心跳、终止信号和每次调用的输入校验。`file-authoring-workspace.ts` 绑定用户、项目、Run、输入版本和哈希、job、租约 token 与信号。并发调用等待同一准备 Promise；准备失败不发出尝试，不发布半成品。原件校验失败或索引不可用时报错，不静默复制整包或降级为可写共享区。
2. 重试前复核文件身份，收集及失败快照前核对只读输入摘要。受控编辑保留修订时间；修复仅从已有绑定和私有 Blob 注入必要的草稿、操作日志、逐表记录及反馈，不扫描旧目录。新任务和恢复都不能由模型选择宿主路径。收集候选、质量通过、持久交付是三个不同的状态。
3. 已授权恢复仍验证原 attempt、逻辑调用、输入、截止时间、文件键、大小和摘要。新快照只保存锁定输入、可恢复工作及必要的私有计划，不复制物理共享索引。旧快照中的索引先核验再丢弃，按锁定原件重建；旧任务没有宿主计划时不把新计划冒充旧证据。已完成调用走原日志重放，纯交付重放仍能只靠持久化引用运行。
4. Adapter 在 `finally` 释放本轮 cwd、home 和 codex-home。宿主停止接收新尝试并等待已发出的尝试释放，再清理根。成功、失败、暂停、取消和租约结束都经过管道 `finally`。换机、进程退出或换租约后不复用旧目录；**一次准备是同一有效租约内的保证**，不是永久缓存。
5. Linux `flock` 保护活跃根。新准入时仅清理已登记、标记至少 30 分钟且能取得独占锁的遗留根。无标记目录不猜测删除。最多 64 个受管根；准入按材料声明大小（缺失时每份按 100 MiB）、每根额外 384 MiB、已有预留及至少 384 MiB 空闲判断。不是文件系统硬配额；大输出、渲染、OCR 或异常终止仍需容量监控。无后续准入时不会主动扫描旧根。

## 离线证据与估算边界（2026-12-14）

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
