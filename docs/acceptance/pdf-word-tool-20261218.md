# PDF转Word工具：开发验收

状态：开发与自测交付，尚未部署，待统一发布。用户已确认体验方案，不等于已验收本批集成代码或真实OCR效果。本批真实DeepSeek调用为0。

## 版本与范围

- 运行时代码测试提交：`04e2dc410fb51eaaec68cfc024318fe87f256f24`。
- 开发基线：`9ab739dd6ebefcb372ed07121c3e90f04fc8ef97`，`development/v1.0.3`；由初始`451871d0d` rebase，期间主线新增仅共享部署适配器，不涉及本功能业务文件。
- 分支：`feat/pdf-to-word-tool-20261218`；后续提交补充文档、对照截图、CI及无额外依赖的合成PDF fixture；运行时代码与本提交一致，不用后来的PR head替换实际运行版本。
- 独立原型：[`docs/prototypes/pdf-word-download.html`](../prototypes/pdf-word-download.html)，SHA256 `76dbf5b592a2584d7fbfc35af9dd3ffc84d33f18fb4d2b6a654e720eaae3b171`。来自本chat用户2026-12-18确认的下载版；已去掉站内预览及OCR供应商同意步骤。

交付包括小工具导航、独立上传、项目扫描件安全暂存/带入、明确开始、持久队列、逐页OCR/原生表格、进度恢复、Word/原PDF下载、部分稿标注、取消、鉴权、到期清理及埋点。最终材料仍通过原项目上传入口提交，转换不自动启动募集书更新。

## 自动化验证

环境：Windows，Node 24.24，Python 3.12.16 bundled runtime，本任务独立PostgreSQL仅监听127.0.0.1:55438，独立空模板库及每组自动克隆库，内存Blob。浏览器使用本机Edge。未连接生产库或生产存储，不发短信、不使用真实模型。

| 检查 | 命令/方式 | 结果与边界 |
|---|---|---|
| 新迁移 | 全新本地库执行`node db/migrate.mjs` | 最终0191与完整迁移链可应用；不代表生产角色已部署 |
| 全仓编译 | `npm run build` | contracts/domain/registries/API/worker/web通过；Vite有大包体提示 |
| 契约门禁 | `npm run check:contracts` | 34+29+11项测试，184条公开合成例、12条内部例及4条生命周期例通过 |
| 转换公共契约 | `node --test packages/contracts/dist/pdf-word.test.js` | 2项；浏览器无需额外UUID format registry，无OCR同意字段 |
| 新增后台集成 | `node --test apps/worker/dist/pdf-word.integration.test.js` | 7项；实际Fastify/PG/Python/DOCX，OCR响应为合成 |
| 原QA/扫描准入回归 | `project-qa-pdf.test.js`及`scanned-pdf-upload.test.js` | 19项；含QA直用保留、官方协议、未知请求不重发及无效PDF拒绝 |
| Python结构/转换 | `python -B -m unittest python/tests/test_pdf_word.py -v` | 7项；原生表格、金额符号、合并、多行表头、空白/0/破折号、Markdown、结构错误、电子页后备和328页检查 |
| 浏览器 | `BB_E2E_BROWSER_CHANNEL=msedge npx playwright test tests/pdf-word.spec.ts`（apps/web） | 5项；模拟API。上传不自动识别、带入无需重传、开始后恢复、下载、提示去重及1440/390px布局 |
| 埋点 | web构建中的`check:telemetry` | 1288项稳定控件目录；新增工具页及点击标识已登记 |

后台7项具体覆盖：混合PDF两页到两张原生Word表格；同步PUT和直传异步确认的扫描件保留；提交后崩溃不重发；截断输出为部分稿；取消后的迟到回执不采用；过期来源和未链接临时对象清理。下载和开始跨owner均拒绝，变更保留同源/CSRF校验，未产生任何业务材料版本。

所有合成供应商请求都由注入fetcher返回；API Key仅使用明确的`synthetic-only`值，不访问官方服务。浏览器测试下载字节是UI合成fixture，实际DOCX结构与下载由后台集成及下述Word检查验证。

## 界面对照

同尺寸对照位于`evidence/pdf-word-tool-20261218/`：

| 画面 | 1440px | 390px |
|---|---|---|
| 用户确认原型 | [原型桌面](../../evidence/pdf-word-tool-20261218/prototype-1440.png) | [原型手机](../../evidence/pdf-word-tool-20261218/prototype-390.png) |
| 实际生产前端代码，部分稿fixture | [实施桌面](../../evidence/pdf-word-tool-20261218/implementation-1440.png) | [实施手机](../../evidence/pdf-word-tool-20261218/implementation-390.png) |

流程与原型保持一致：工具入口、文件带入、开始、后台进度、Word下载、返回项目。实际页面沿用主线现有侧栏/顶栏和按钮样式，并补转换记录、到期时间和部分失败页。选中文件/下载结果排在上传其他PDF之前；没有对照预览、编辑或模型授权控件。参考图为完整完成态，实施图特意展示部分稿的失败页及工作稿文案，不将二者视为相同识别结果。

## Word可视检查

使用最终Python转换器生成纯合成两页稿，通过独立隐藏Microsoft Word实例打开、导出PDF，再逐页渲染查看，实际为2页、2张原生表格。检查负号、空白、零、破折号和跨行/列合并表头，无超宽、裁切或重叠。

- [第1页：电子PDF表格](../../evidence/pdf-word-tool-20261218/word-page-1.png)
- [第2页：OCR合成富布局表格](../../evidence/pdf-word-tool-20261218/word-page-2.png)

合成Word/PDF原文件留在本地工作区，未提交客户材料或真实生成成果。渲染只用于开发验证，产品没有站内预览依赖。

## 统一验收与发布剩余项

- 真实审计报告扫描页的金额、行列、负号、期间、单位和复杂表格识别效果：未执行，须单独取得本次DeepSeek调用范围及费用同意。
- 328页验证的是本地全文页数/上限检查；未宣称已完成整份数百页真实OCR性能压测。
- 生产Blob、运行角色、新迁移及API/worker开关一致性，转换费用及开放时间由统一发布批次检查。默认开关关闭，不修改既有固定计价。
- 关闭浏览器恢复、未知付费提交、取消和部分稿已做工程测试；不提供一键付费重识别，不把成功转换或下载当作专业核验。

运行配置、保留/清理与回滚见[runbook](../runbooks/pdf-word-tool.md)。

CI新增`pdf-word-pr.yml`，对本功能路径自动执行构建、空库迁移、上述定向回归和Chromium界面测试；仅使用合成供应商和本地服务，没有供应商secret或真实模型开关。合成PDF改用项目已有pypdf生成，无新增运行时或测试依赖。远端CI实际结果另以PR checks为准。


## 全文积分计费补充验收（本次PR更新）

本次从最新`development/v1.0.3`的`25b3d0d7c`创建独立工作区，再三方合并原PR #2087。用户最终确认仅全文转换，每原PDF页10积分，无选页、预览或模型接入勾选；报价冻结、交付页结算、未交付页释放、已完成成果复用、消费记录和按页质量退分在同一钱包中处理。新增迁移`0192_pdf_word_page_credits.sql`，旧接受任务不追扣。

界面原型同步更新`docs/prototypes/pdf-word-download.html`，实际网页报价/余额不足/部分稿截图位于`evidence/pdf-word-billing-20261218/`。浏览器测试API为模拟；后台回归使用全新本地PostgreSQL、真实PDF/Word和实际积分账本，只有供应商响应是合成数据，不能将网页fixture冒充真实扣款。

固定旧版本`b35c8eeec5401900ff7775f168fbcbbd10c986e6`此前已在用户明确同意的6页/6次/1元范围内做过真实OCR。候选电子版交叉对照418个金额一致，同时发现主体/科目文字识别及Word分页问题，分别登记#2094、#2095，仍未解决。该真实调用凭据属于旧版本，不作为本次新增计费版本的真实模型金样，也不扩大或续用调用授权；本次PR更新真实模型调用为0。

最终代码版本、各组检查和计数随`evidence/pdf-word-billing-20261218/validation.json`登记。代码交付、用户验收和统一发布分别记录；本次不部署。


扩展回归边界：现有`task-refunds.pg.test.ts`的合成成果未携带0171迁移已要求的`result.questions`，在实际进入售后函数前被交付门禁拒绝；本PR只补齐夹具问题清单，未放宽生产交付校验。另执行了未修改的`billing.pg.test.ts`，其默认“相似企业原稿新编制”夹具被当前主线“仅支持同企业更新”规则拒绝，尚未进入积分预留；该历史场景需单独重构，不因本功能恢复已关闭的新编制。此项登记为[#2101](https://github.com/ITSophiaXu/BondBuddy/issues/2101)，保留为已知主线测试失配，不计为通过，也不纳入本PR新增的PDF计费CI门禁。共享钱包的现行HTTP/int64、消费历史、隔离保护及质量售后另行实际执行。
