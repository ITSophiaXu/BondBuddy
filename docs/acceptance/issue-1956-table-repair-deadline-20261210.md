# Issue #1956：表格修复 deadline 与恢复身份修复

开发基线：`development/v1.0.3`，`de9ab6bd2cc24085102713dbc500d225dc9affa7`。原始缺陷复现为 `b46648c6`，复现脚本提交 `5d57ba23`。

产品修复提交：`d7416986250fac37a4fcdbae861e7d7a9b1b0ff3`。后续提交仅调整测试夹具的积分前置、登记契约测试入口及本报告，不更改产品实现。

## 修复结果

表格定向修复 `file-authoring-direct-table-repair-v1` 原先携带 deadline，却未被多个恢复身份白名单接受，导致在模型调用前报 `Invalid file authoring deadline`。

现在由 contracts 的同一身份定义统一以下位置：

- worker 的 durable 调用登记和 context rotation 开关；
- API 调用登记、结果分类与过期 deadline 的未发送结果处理；
- 恢复快照保存、恢复授权校验及自动对账；
- PostgreSQL 恢复候选扫描，以及恢复期间的用户暂停请求。

保留原有身份范围并增加表格修复。非法调用名、未开启恢复捕获的 deadline、非法时间、变化的旧 deadline 继续拒绝。没有删除时间限制或扩大任意工具调用的权限。

## 实测范围

Linux / Node.js v22.23.2 / PostgreSQL 16，在本次独立创建的测试数据库中运行；对象存储为内存 fixture，模型进程和沙箱预检为明确模拟，没有供应商请求、真实募集书生成或客户文件。

表格恢复回归真实执行了：

1. `codexModelStage → runContainedModelCall → CodexDurableJournal → recordPotentialCall`，成功持久化带原 deadline 的捕获记录。
2. 合成子进程完成结果保存；再次执行同一 stage 复用已完成调用，prepare 和模型 attempt 均只有一次。
3. payload 过大、输出字节上限、供应商输出上限、超时、上下文轮转五类恢复进入 SQL 扫描与自动恢复路径。
4. 原 deadline 继续绑定重试；延长 1 秒被拒绝，旧的未知用量未被改为零或已测量。
5. 表格修复轮转期间的用户暂停被保存，自动恢复停在 `user_paused`，明确恢复后才重新排队。
6. worker 保存与还原表格修复工作区；原 deadline 和工作文件字节保留。

## 验证记录

- contracts、domain、rule-pack-registry、rule-applicability-context、API、worker：TypeScript 编译通过。
- 契约回归：72 通过；新增身份校验测试 2 通过；182 个合成样例、12 个内部库样例、4 个数据生命周期样例通过。新增测试已加入 contracts 的默认检查脚本。
- 表格修复上下文轮转与原 deadline 恢复：1 通过。
- 文件恢复单元套件：13 通过，包含新增表格工作区保存/还原。
- Word 交付套件：9 通过。
- 真实 PostgreSQL 的 provider-output 恢复主用例及其新增 durable 表格修复子用例均通过；五类表格恢复、SQL 扫描和暂停保护断言均在该主用例内。
- 其余本地输出上限和超时恢复套件：最终 2 通过、0 失败、0 跳过，包含零积分恢复保护、未知用量、候选分页和钱包隔离。

PostgreSQL 结果分两次记录：provider-output 主用例及其 durable 表格修复子用例均通过；另外两个恢复主用例在调整夹具后独立复验通过，共 4 个通过的主/子用例。没有把早先夹具失败日志覆盖成成功记录。

测试夹具已按当前同企业更新准入补齐来源确认、目标报告期、直接编辑 worker 心跳及队列槽位，且维持零积分用例原有前置条件。

## 已有扩展回归问题

扩展套件不全绿。以下四个代表用例在本次修复前的 `de9ab6bd` 原实现、相同 Linux 环境中也失败，基线对照日志保留：

- native 文件沙箱预检失败；单独诊断显示 `/proc/1/environ` 未按预检要求被拒绝。本次没有修改沙箱权限。
- review/M4 图像调用的原有网关参数断言失败。
- 篇幅修复后的 Word 质量检查失败。
- 跨企业跨品种样例的 Word 预检失败。

不把这些失败改成跳过或通过，也不据合成子进程结果宣称真实 OS 沙箱或供应商验收完成。本次 PR 仅修复 #1956 的身份冲突及对应恢复链路。

## 集成与发布

没有新增依赖、公开 API schema 或数据库迁移。集成时需使用同一固定修复版本构建 contracts、API 与 worker。

代码完成，尚未部署，待统一发布。用户集成验收和真实供应商/真实样本检查尚未进行。
