# File Authoring：One Run, One Workspace（共享只读输入）

本文描述**已实现**的结构与规则（分支 `feat/run-shared-workspace`，基于 `development/v1.0.3` @ `89e4f86`）。
目标：同一租约内的多次模型调用（适配器重试、篇幅修复轮、逐表 / 交付修复、多章并发）只下载一次原件、只构建一次财务索引，并且所有任务**同时只读**同一份输入。

## 1. 目录结构（实际）

```
<BB_PARSE_STAGING_DIR 或 BB_CODEX_WORK_ROOT>/file-authoring-runs/
└─ run-<随机>/                          一个租约一个（RunWorkspace），租约结束整体删除
   ├─ shared/                           只读输入（目录 0500、文件 0400）；Codex 权限 = read
   │  ├─ .read-probe                    沙箱自检：必须可读、且不能在 shared/ 新建文件
   │  ├─ materials/m0.docx …            原件，按“路径 + 哈希”只写一次
   │  ├─ knowledge/k0.md …              知识文本，同样只写一次
   │  └─ financial/direct-material-index.jsonl   直接管线材料索引，每个租约只构建一次
   ├─ host/                             宿主私有（不在沙箱可读范围）
   │  ├─ financial-plan.json            冻结的财务计划
   │  └─ staging/                       下载暂存
   └─ tasks/
      └─ attempt-<id>/                  每次模型调用一个（由 Codex 适配器创建、结束即删）
         ├─ cwd/                        Agent 工作目录（Codex 权限：cwd 只读，scratch/output 可写）
         │  ├─ materials → ../../../shared/materials     宿主创建的目录链接（Windows 为 junction）
         │  ├─ knowledge → ../../../shared/knowledge
         │  ├─ .workspace.json          宿主声明：链接名 → 目标、可读根目录、共享索引路径（只读）
         │  ├─ input.json  task.md  *.py（含 workspace_paths.py）  previous/ …   本任务文件
         │  ├─ scratch/                 可写；含本任务的财务计划与索引副本（恢复快照与改造前一致）
         │  └─ output/                  可写
         └─ home/                       Codex 进程文件（会话、日志），与业务目录分离
```

## 2. 每个任务看到什么、能做什么

| 路径 | 来源 | Agent 权限 | 说明 |
|---|---|---|---|
| `cwd/materials/*`、`cwd/knowledge/*` | 链接到 `shared/` | 只读 | 多个任务同时读取同一份字节，不复制、不移动 |
| `cwd/input.json`、`task.md`、辅助脚本 | 本任务写入 | 只读 | `input.json` 不含任何共享路径，修复轮的逐字段比较不受影响 |
| `cwd/.workspace.json` | 本任务写入 | 只读 | Agent 无法新增或改写链接声明 |
| `cwd/scratch`、`cwd/output` | 本任务 | 可写 | 与改造前相同 |
| `shared/` 其他内容、`host/`、其他任务目录 | — | 不可读 / 不可写 | 由 `bb_file` 权限配置保证 |

## 3. 路径规则（TS `workspace-paths.ts` 与 Python `workspace_paths.py` 一致）

一个以 cwd 为基准的相对路径被接受，当且仅当：

1. 不是绝对路径，不含 `\`、空段、`.`、`..`；
2. 若第一段是 `.workspace.json` 声明的链接：该链接确实是链接，其真实路径等于声明目标，且目标位于声明的可读根目录内；其后每一段都不是链接；最终真实路径等于“目标 + 剩余路径”；
3. 否则沿用旧规则：位于 cwd 内、每一段都不是链接、真实路径等于路径本身。

使用处：`file-authoring-stage.ts` 的 `checkedFile`（收集阶段核对原件哈希、读取基准稿）、`authoring-image-tools.ts`（bb_images 逐段检查从链接目标开始）、Python `direct_batch`（读取材料、基准稿）、`fixed_edit`（基准稿）、`quality`、`reverse_audit`。scratch / output 的写入检查不放宽。

## 4. 沙箱

- `filePermissionArgs(cwd, readRoots)`：在 `bb_file` 中为每个共享根目录增加 `"<shared>"="read"`；共享根若等于或位于 cwd 内则拒绝运行。
- `verifyFilePermissions(..., readRoots)`：原有检查不变，另实测每个共享根 `.read-probe` 可读、在共享根新建文件失败；任一不满足即拒绝运行，不回退到完全访问。

## 5. 生命周期

- `run-pipeline.ts` 每个租约创建一个 `RunWorkspace`，放入 `StageContext.runWorkspace`，在租约的 `finally` 中删除（成功、失败、暂停、丢失租约、停机均覆盖）；单独调用的阶段（无流水线）自建并在结束时删除。
- 绑定租约令牌、Run、项目、输入版本与哈希；不同租约或输入版本绝不复用。
- 同名不同哈希 → `INPUT_REVISION_CONFLICT`；向 `shared/` 的写入串行化，读取不加锁。
- 进程退出钩子删除本进程的运行目录；worker 启动时 `sweepRunWorkspaces` 删除超过 24 小时、且不属于本进程的 `run-*`（覆盖 SIGKILL / OOM）。

## 6. 财务索引只构建一次

第一个任务在自己的 cwd 运行 `direct_batch.py index`；索引发布到 `shared/financial/`（只读），计划存入 `host/`。后续任务各得一份 scratch 副本（索引与计划），因此失败恢复快照的内容与改造前完全一致；`direct_batch search` 优先读 scratch 副本，缺失时读 `.workspace.json` 声明的共享索引。

## 7. 与 PR #2012（rename 移交）的区别

| | PR #2012 | 本实现 |
|---|---|---|
| 输入位置 | 尝试间在宿主目录，尝试中移入 cwd | 始终在 `shared/`，cwd 只放链接 |
| 并发 | 同时只能借给一个尝试（`AUTHORING_WORKSPACE_BUSY`） | 任意多个任务同时只读 |
| 每次借出 | 重新读全文件算哈希、rename 两次 | 无移动；收集阶段照旧核对哈希 |
| 归还失败的影响 | 可能覆盖成功结果、污染后续尝试 | 无归还步骤 |
| 路径检查 | 不改（文件确实在 cwd 内） | 放宽为“cwd 或宿主声明的共享目录” |

## 8. 修改的文件

- 新增：`apps/worker/src/run-workspace.ts`、`workspace-paths.ts`、`python/bondbuddy_file_authoring/workspace_paths.py`
- 修改：`file-authoring-stage.ts`（落地到 shared、链接、财务索引一次、`work_root` → `run-*/tasks`、`readRoots`）、`codex-adapter.ts`（`readRoots` 透传到权限与自检）、`codex-file-permissions.ts`、`authoring-image-tools.ts`、`run-pipeline.ts`、`runtime.ts`（启动清扫）、Python `direct_batch.py`、`fixed_edit.py`、`quality.py`、`reverse_audit.py`
- 测试：`run-workspace.test.ts`（7 项）、`run-workspace-stage.test.ts`（2 项，真实 prepare + Python）、`python/tests/test_workspace_paths.py`（6 项）、`test_direct_batch.py`（独立运行时复制 `workspace_paths.py`）

## 9. 未做 / 待验证

- 分章模式的拆章、调度与合并（多任务并发读取已由本结构支持并测试）。
- 真实 Linux Codex 沙箱（`codex sandbox` + `bb_file`）下的 `.read-probe` 自检与链接解析，需要在部署环境或容器中验证。
- 格式准备（`fixed_edit prepare` 生成的 `template-manifest.json`）仍按任务执行，可作为后续缓存项。
