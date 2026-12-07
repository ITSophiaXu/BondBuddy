# Issue #1088 四批修复交付

用户已明确选择 `development/v1.0.3` 为基线，固定起点为
`ada18d0de58387eb3100b7f73c3416a56f6f0c70`。十个 PR 依次叠加，均为开发稿；
不能单凭本文件、自动化测试或 PR 合并推定用户验收、全稿质量通过或生产发布。

| 批次 | 顺序 | PR | 范围 |
|---|---:|---|---|
| 1 | 1 | #1826 | 冻结独立验收账本、保留分母、补对和改坏分列 |
| 1 | 2 | #1827 | 独立来源核验、暂存写回及局部回滚 |
| 1 | 3 | #1829 | 计量、范围、父子层级及总分项身份 |
| 2 | 4 | #1830 | 来源概念统一、续表及显式值状态 |
| 2 | 5 | #1834 | 日期角色、期间绑定与日期去重 |
| 3 | 6 | #1844 | 生成前固定披露要求、分类承接 |
| 3 | 7 | #1845 | 差额、增长率、占比及来源依赖 |
| 3 | 8 | #1846 | 改写定位与最小事实回填 |
| 4 | 9 | #1847 | 最终文件哈希审计、财务状态和文件可获取分列 |
| 4 | 10 | #1851 | 真实回放发现的通用修正、回归入口及隔离验证工具 |

本 PR 补充：同一行毛额/准备/净额分别绑定，按交易对手/业务列识别重复科目，
仅按明确的纵向合并继承身份；人民币和显式外币不能互换。没有身份或有冲突时不猜值。
正文改写后按明确期间定位金额，历史差额不能成为本期差额的替换位置；
同期间分类向量不能冒充多年期间向量。补充期间及占比正文重复执行不再累积。
这些规则不包含客户名、固定金额、年份、表号或物理行号分支。

独立可见表格勾稽的纯函数来自 PR #1843 固定提交
`006f021762f5973d74b093c2aaaf7bd61707e03b`，仅复用关系验证，未整体导入该 PR 的写回策略。
本系列与 #1843 重叠，合并前必须按最终实现协调，不能将两个核心改动直接重复叠加。
#1818 没有纳入；#1816 的既有修复通过 #1819 基线保留。

## 已执行验证

- 124 项 `test_financial*.py` 通过，含应改、正确不动、缺证不猜、歧义不乱写及参数变化。
- 26 项 `test_direct*.py` 通过；Windows 子进程须显式设置 `PYTHONIOENCODING=utf-8` 和绝对 `PYTHONPATH`。
- 19 项 worker 交付/财务状态测试、2 项实例隔离测试通过。
- contracts、domain、registry、applicability、API、worker TypeScript 编译及 web 构建通过。
- PR #1847 的 2 项浏览器测试和桌面/手机对照见 [delivery-evidence.md](delivery-evidence.md)，为合成 API 场景。

私有原件离线回放包括三个项目及 #1819 最新 A/PPN 模型稿。每份材料先核对 SHA-256，
同一代码版本固定后检查拒绝修订还原、清洁版等于接受视图和重复执行稳定性。
五份回放在相同模块哈希 `b97d630616b8978956fb6b6802e7261aee1b10a277c2a128243d87500b027100`
下均通过修订还原、清洁版一致和幂等。模型原稿回放不是新模型生成，也不是独立财务通过。
新检查器计划分母与独立 395/771 人工集合分别记录，不能互相代替。

## 可复跑入口

```powershell
$env:PYTHONPATH=(Join-Path $PWD 'python')
$env:PYTHONIOENCODING='utf-8'
python -X utf8 -m unittest discover -s python/tests -p 'test_financial*.py' -q
python -X utf8 -m unittest discover -s python/tests -p 'test_direct*.py' -q
node --test scripts/local-integration/isolation-profile.test.mjs
python -X utf8 scripts/financial-replay.py --capture PRIVATE_CAPTURE --output PRIVATE_NEW_DIRECTORY
# 相同模型原稿比较旧宿主，固定导出的源码中须含 python/：
python -X utf8 scripts/financial-replay.py --capture PRIVATE_CAPTURE --output PRIVATE_BASELINE_DIRECTORY --implementation-root PINNED_SOURCE
python -X utf8 scripts/financial-score-capture.py --reference PRIVATE_REFERENCE --scorer FROZEN_SCORER --candidate FINAL_DOCX --output PRIVATE_SCORE
python -X utf8 scripts/financial-cohort-observe.py --ledger REVIEWED_LEDGER --ledger-sha256 FROZEN_SHA --reference-document REVIEWED_DOCX --candidate FINAL_DOCX --scorer FROZEN_SCORER --output PRIVATE_OBSERVATIONS
```

原件、金额和位置账本、模型日志及认证文件不提交仓库。自动对齐的观察保留全部分母，
定位失败为 uncovered；其结果仍需复核，不能把自动对齐当作独立人工签认。
最新实测、已知限制及合成稿页面见 [integration-evidence.md](integration-evidence.md)。

`validation-*` 本地实例必须显式指定独立 runtime root 和端口基数。
启动脚本拒绝接管其他进程；数据库、对象存储、测试积分均为独立本地数据。
本 PR 没有数据库迁移或新增产品依赖。

独立本地合成验证可用同一组隔离环境变量执行 `BB_LOCAL_CASE=synthetic-financial`
及 `node scripts/local-integration/run-direct-sample.mjs`；得到 run ID 后设置
`BB_LOCAL_RUN_ID` 执行 `node scripts/local-integration/verify-direct-sample.mjs`。
它实际登录、上传、排队、调用模型、读取最终 DTO、按单双稿策略下载并校验哈希、刷新恢复及检查另一测试用户权限。
测试账号、数据目录和端口仅属于这个独立实例。最初脚本等待已删除的模板按钮而超时，
已按当前页面修正；该失败没有当作产品或模型生成通过。

相同原模型稿按 ABBA 顺序测得宿主补改：基线 4.94 / 4.12 秒，候选 24.05 / 25.79 秒。
此结果仅含宿主 `repair_document`，各自计划固定且分母不同（3548 / 3679）。
新增安全核验有明显耗时成本，不能称为性能无退步或完整端到端性能通过。
外部固定评分器的全文机器指标仍有 missed/history-altered 等失败候选；
自动对齐器对原 396 位置存在未覆盖和参考稿自身无法核准项，不能替代395人工集合完整复核。

## 未通过或尚待完成的验收

原 33 项问题、396/395 共同可判集合、771 PPN 集合、历史 63 位置和最初三类问题全部保留。
现阶段不能据自评 correct 数量宣称全稿修复；来源子主体、复杂缺损表头、多个同时存在的范围限定、
额外新增金额的完整独立核查仍有限制。旧冻结计划不能凭新身份自动视为已安全重建。
回滚支持独立段落/整表，尚未普遍实现同表逐期间最小回滚。

固定候选版的完整独立评分、真正留出项目、真实新生成、Word 受影响页面、恢复兼容、
完整链路性能和用户验收分别记录，缺失项目不得签发通过结论。本系列不关闭 #1088。
尚未部署，待统一发布。
