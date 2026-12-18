> 2026-12-18 最新用户规则：原发行市场始终显示且手选必填，位于两个确认问题上方；原品种下拉框在所有状态均移除。同品种只推导品种，不推导市场。内测已更新并真实验证，开发9项/集成15项回归通过。下文旧隐藏市场方案仅为历史，不是当前行为。

![当前市场置顶桌面](market-top-1440.png)

![当前市场置顶手机](market-top-390.png)

> 2026-12-18 用户进一步纠正：两项下拉框默认隐藏，仅明确选择不同企业/品种时展开。开发源码226200293，构建和9项回归通过；内测集成15项及最终9项复验通过，真实API保存刷新、持续编辑和旧草稿修复通过，生产未部署。以下12月17日记录保留为历史。

![默认隐藏桌面](default-hidden-1440.png)

![默认隐藏手机](default-hidden-390.png)

# 同企业同品种确认后的原稿信息卡片

关联问题：#2079。基线：`development/v1.0.3`，`f9f74a1931cb32bf66d7d966de16b0f149ed7160`。原型入口：`product-prototype/public/source-update-scope.html`；实现：`apps/web/src/source-prospectus.ts`、`main.ts`。截图与测试取自本 PR 的实现及共用卡片原型，未混用其他工作区。

用户于 2026-12-17 明确确认本次交互调整：选择同企业、同品种后隐藏原发行市场和原品种两个下拉框，不再重复输入。两项数据仍须保存。

## 自动化验证

- `npm run build`：所有 workspace 构建成功，含 API、worker、网页类型检查及 Vite 正式打包。首次仅构建网页因新工作区缺少本地 API/domain dist 失败；按依赖顺序完成全构建后通过。
- `npm run check:telemetry`：通过，保留原控件编号；生成目录新增条件容器的动作键。
- `BB_E2E_BASE_URL=http://127.0.0.1:5189 BB_E2E_BROWSER_CHANNEL=msedge npx playwright test source-confirmed-type.spec.ts update-scope-availability.spec.ts`（工作目录 `apps/web`）：8 passed / 0 failed / 0 skipped，最终功能复验 33.1 秒。截图排除固定底栏后，旧草稿截图用例另复验 1 passed。
- `git diff --check`：通过。

验证包含两种确认顺序、SSE/private 与 NAFMII/MTN、保存刷新、报告期编辑、取消同品种、旧草稿补齐、跨市场声明保留、过期确认及活动任务不改写。合成 HTTP 夹具校验草稿、锁定输入及固定报价请求携带的市场/品种，报价返回零余额并确认没有执行请求。没有真实 API/数据库/存储/worker 业务运行，没有模型调用或支付。

## 1440 × 1100 视口

共用卡片原型：

![原型桌面](prototype-supported-1440.png)

真实网页组件配合合成接口：

![实现桌面](confirmed-source-1440.png)

## 390 × 1100 视口

![原型手机](prototype-supported-390.png)

![实现手机](confirmed-source-390.png)

原型与实现均不再显示两个下拉框，确认、报告期及完整性提示顺序一致。宿主可用宽度、既有主题色和合成期间数据不同；没有新增交互偏离。实现截图仅隐藏卡片范围外的固定任务底栏和助手浮层，避免截图遮挡；不改变卡片布局。两种视口均无页面横向溢出。

无数据库迁移、依赖、公共契约或价格变化。代码完成，尚未部署，待统一发布。最终统一验收待办：测试站整批用户实际操作验收及指定发布 chat 统一发布。
