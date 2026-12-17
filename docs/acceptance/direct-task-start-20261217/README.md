# 任务直接启动验收记录

Issue #2076。基线 development/v1.0.3：f9f74a1931cb32bf66d7d966de16b0f149ed7160；开发分支 fix/integrity-direct-start-20261217。完整交付 commit 以关联开发 PR 为准。

## 已验证

- 全仓 npm run build 通过，最终前端 build 与埋点覆盖检查通过。
- npm run check:contracts 通过。
- 本次直接启动定向浏览器测试：52 通过，0 失败，0 跳过。
- 项目问答准备与上传顺序：17；诚信核查付费请求、幂等与恢复：16；募集书更新：9；问答／核查商业范围报价：8；诚信核查桌面／手机预留隐藏与回执恢复：2。
- 覆盖历史固定积分、整份问答、商业范围报价及自动报价兼容入口；验证待报价、过期、已拒绝或不可承接不执行、同轮原请求恢复、余额拒绝、本地持久化失败与账号隔离。

## 复验命令

在 apps/web 下启动独立 Vite（node ../../node_modules/vite/bin/vite.js --host 127.0.0.1 --port 5198 --strictPort），设置 BB_E2E_BASE_URL=http://127.0.0.1:5198 后运行：

~~~text
node ../../node_modules/playwright/cli.js test project-qa-single-start.spec.ts qa-materials-explicit-start.spec.ts
node ../../node_modules/playwright/cli.js test integrity-continuation.spec.ts --grep "paid|one click|repeated start|definitive|unknown draft"
node ../../node_modules/playwright/cli.js test project-execution.spec.ts --grep "commercial scope authoring|automatic authoring|double click and editing locks|M2 exact balance|M2 balance refresh|ready input saves"
node ../../node_modules/playwright/cli.js test commerce-task-scopes.spec.ts --grep "QA|integrity"
node ../../node_modules/playwright/cli.js test integrity-direct-start.spec.ts
~~~

## 对照截图

同一合成核查项目，1440×960 与 390×960 浏览器视口：
- integrity-start-before：固定基线组件，存在开始确认弹框与预留金额。
- integrity-start-after：修改后名单准备页，开始按钮保留且隐藏预留金额。
- integrity-running-after：修改后的合成排队任务页，服务器 DTO 仍含 reserved_points，页面不显示预留金额。

截图测试可通过 BB_DIRECT_START_EVIDENCE_DIR 指定输出目录。仅固定基线组件通过本地 Vite 读取，其他样式与依赖均沿用同一工作区，以隔离本次界面改动。

## 边界和剩余验收

全部浏览器用例使用合成 HTTP 响应；没有启动 worker、真实官网查询、模型调用、真实积分冻结／结算或生产数据库操作。后端预约／结算代码没有修改，无迁移和新增依赖。

扩展旧前端套件曾触达本次未改动的人工补证和文件同步入口用例：旧补证用例寻找已不存在的表单，文件同步入口受现行开放范围限制，未计入上述52项通过结果。本次不声称完整前端套件通过。相关开始用例所需的旧积分数值协议、募集书引用、同企业／同品种确认和 XLS 支持前置已与当前代码对齐。

最终统一验收待办：在统一本地集成版中由用户实际验收三项开始入口；按独立授权验证真实后端链路。代码完成，尚未部署，待统一发布。
