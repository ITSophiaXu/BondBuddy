# 表格定向修复 deadline 校验冲突：运行复现

首次发现及复现日期：2026-12-10（北京时间）。

状态：运行复现已确认；本次只添加复现测试与报告，未修改产品实现，未修复、未部署。

## 固定版本与运行环境

- 复现基线：本地 `development/v1.0.3`，`b46648c6972c2750fcccd56afe9df1de6d8a8147`（Merge PR #1812）。这不是对当前生产部署状态的判断。
- 独立分支：`test/file-workspace-deadline-repro-20261210`。
- 实际测试运行：Windows，Node.js v22.14.0；Python 使用本机已有运行时和 lxml。
- 基线的 contracts、domain、rule-pack-registry、rule-applicability-context、API、worker 均通过 TypeScript 编译。产品源码相对固定基线无差异。

## 实际复现过程

1. 构造合成历史 DOCX，含一张一行的表；构造有修订标记的候选 DOCX，将这张表的唯一一行标记删除。
2. 运行真实 Python `direct_table_audit`：`source_tables=1`、`retained_source_tables=0`、删除一张表，问题为 `missing_or_duplicate_decision`。
3. 运行真实 `fileAuthoringDeliveryStage`，使用明确标注的页数渲染、财务通过测试桩，真实表格审计触发自动定向修复。
4. 实际进入 `fileAuthoringStage` 的 `kind:'table'`，完成输入/原件/修复反馈/输出工作区准备，产生未来的 `deadlineAt`。
5. 真实链路 `codexModelStage → runContainedModelCall → CodexDurableJournal.recordIntent → recordPotentialCall` 抛出：

```text
status: 422
code: VALIDATION_FAILED
message: Invalid file authoring deadline
```

此错误发生在新模型调用 intent 持久化和模型进程启动之前。测试中模型进程启动次数为 **0**，没有模型调用或费用。

自动修复没有返回一个可忽略的 `kind:'fail'`，而是抛出异常；异常从修复阶段传出交付阶段，阻止本轮交付。

## 缺陷位置及因果链

以下行号均对应固定基线。

| 位置 | 实际行为 |
| --- | --- |
| `apps/worker/src/file-authoring-stage.ts:121` | 生成调用名 `file-authoring-direct-table-repair-v1`。 |
| `apps/worker/src/file-authoring-stage.ts:133` | 准备文件工作区时设置 deadline；`:295` 通过 getter 将其传出。 |
| `apps/worker/src/file-authoring-stage.ts:422` | 源稿含表、有审计问题且没有成功表格修复检查点时，自动触发表格修复。 |
| `apps/worker/src/run-pipeline.ts:554` | 恢复白名单只包含普通生成、篇幅修复、财务修复；遗漏表格修复，故 `fileAuthoringRecoveryCapture=false`，但仍传递 deadline getter。 |
| `apps/worker/src/durable-probe-journal.ts:40` | 将上述标记和 deadline 原样交给 API 队列。 |
| `apps/api/src/queue.ts:264` | 恢复身份白名单同样遗漏表格修复。 |
| `apps/api/src/queue.ts:267` | 有 deadline 且未开启恢复捕获时直接抛 422，构成此次失败的直接触发点。 |
| `apps/worker/src/codex-adapter.ts:1049` | intent 登记先于模型进程启动，故模型尚未运行就失败。 |

精确表述：这里不是“任意 fileWorkspace 必然携带 deadline”；是 `fileAuthoringStage` 新增的表格修复路径设置了 deadline，而多处恢复身份白名单没有同步扩展。

## 运行对照

以下仅比较队列的参数校验结果。通过校验的对照在数据库连接测试哨兵处主动结束，不声称完成真实数据库写入。

| 调用 | 捕获标记 | deadline | 实测 |
| --- | --- | --- | --- |
| 普通生成 `file-authoring-v1` | true | 有 | 通过参数校验，抵达数据库边界 |
| 篇幅修复 `file-authoring-size-repair-1` | true | 有 | 同上 |
| 财务修复 `file-authoring-direct-financial-repair-v1` | true | 有 | 同上 |
| 表格修复 `file-authoring-direct-table-repair-v1` | false | 有 | 422 `Invalid file authoring deadline`，未访问数据库 |
| 表格修复 | false | 无 | 通过参数校验，抵达数据库边界 |
| 表格修复 | true | 有 | 422 `Invalid file recovery capture identity`，未访问数据库 |

因此，仅强行把恢复捕获标记改为 true 也不能解决问题；删除 deadline 虽可越过本处校验，但会改变超时/恢复约束，不作为已验证修复方案。

## 任务层运行结果

另用真实 `runPipelineOnce` 和真实 `recordPotentialCall` 校验错误运行任务异常路由，任务生命周期写入用测试桩记录；未连接队列数据库，也未实际等待租约或循环执行三个真实任务。

| 默认最大尝试次数 3 | 实际路由结果 |
| --- | --- |
| `lease.attempts=1` | 返回 `retry`，调用 `releaseLease(...,'lease_released')`。 |
| `lease.attempts=3` | 返回 `failed`，调用 `finish(...,'failed',{errorCode:'DATA_UNAVAILABLE',failedStage:'word_delivery'})`。 |

两种情况下意外错误诊断都保留 `VALIDATION_FAILED`。问题是调用名和固定校验的确定性冲突，重试不会自动修正；最终还会被通用错误码遮蔽。

## 测试结果与运行方法

共 **6 项通过，0 失败，0 跳过**：参数对照矩阵、真实 Python 表格审计、真实修复调用链、交付自动修复链、worker 首次尝试路由、worker 最后尝试路由。

先安装项目依赖，依次构建 contracts、domain、rule-pack-registry、rule-applicability-context、API 和 worker。将 `BONDBUDDY_TEST_PYTHON` 指向可导入 lxml 的 Python；在仓库根目录执行：

```powershell
node --experimental-test-module-mocks --test --test-concurrency=1 scripts/reproduce-file-workspace-deadline.test.mjs scripts/reproduce-file-workspace-deadline-routing.test.mjs
```

测试会将实际审计、异常堆栈、任务路由和合成文件写入本地忽略目录 `work/deadline-repro/`。没有使用客户原件。

真实执行范围：表格审计、文件准备和 deadline 生成、修复编排、durable journal 参数传递、队列参数校验、worker 异常路由。

模拟边界：Linux 模型沙箱预检、既有调用查询、数据库/快照读取、对象存储、页数渲染、财务通过结果、任务 claim/renew/release/finish 和 tracing 持久化。测试未验证真实供应商、生产环境、完整页面操作、真实数据库账务或实际部署。

## 修复验收建议（本次未实施）

- 统一声明允许恢复的文件编制调用，覆盖 table repair，排查 worker、API、恢复快照、context rotation、自动重试等重复名单，避免仅修一处。
- 在真实 durable journal/队列路径下验证表格修复成功发起、deadline 不丢失且重试不延长，并继续保留非法身份/非法时间拒绝。
- 验证自动修复后的重新审计、恢复检查点回放及未知用量处理；不能只使用 MemoryCodexJournal 宣称覆盖了 API 校验。
- 本次缺陷与 #1802 的表格内容丢失相关，但根因和可独立修复范围不同，应单独登记，不能据本次复现关闭 #1802。
