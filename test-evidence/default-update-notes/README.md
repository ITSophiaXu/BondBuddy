# 募集书更新默认补充说明

按用户 2026-12-09 的要求，新建“更新募集说明书”项目时，预填对照组 B 的完整约束提示词。文本随项目创建保存，并直接显示在材料页原有的“募集书更新补充说明”输入框中。用户可修改或删空；删空保存为 null，刷新不重新填入。已有项目的自定义说明、空值和历史消息不批量改写。复核入口不使用该默认值。

原型：`product-prototype/public/authoring-materials-entry.html`。实现：`apps/web/src/main.ts`、`apps/web/src/project-conversation.ts`、`apps/web/src/update-default-notes.ts`。基线为 `293c260c0db8dbb95283463c857da03121b6331c`；原型与实现的修改均在本 PR 提交中。

同尺寸截图（1440 × 960、390 × 960 视口，截取原有补充说明面板）：

| 宽度 | 原型 | 实现 |
| --- | --- | --- |
| 1440 | [原型](default-prototype-1440.png) | [实现](default-implementation-1440.png) |
| 390 | [原型](default-prototype-390.png) | [实现](default-implementation-390.png) |

已逐图检查：提示词一致，输入框可编辑、可滚动、可缩放，按钮与自动保存状态在原有位置；未新增页面或步骤。原型同步了现有自动保存文案和操作。

验证使用 Windows、Node 22、本机 Edge，真实页面配合 synthetic HTTP API；不连接生产数据库，不调用模型，不作为募集书内容质量或用户集成验收。

- `npm run build`：全工作区构建通过。
- `npm run check:contracts`：通过。
- 相关浏览器回归 7/7 通过：创建后预填、默认内容刷新保留、替换内容保存、删空刷新保留、失败重试，以及保留默认/立即删空后的明确开始；包含桌面与手机界面。
- 补充说明完整回归第一轮 23 通过、1 失败。唯一失败项为既有 `no uploaded prospectus requires no source fields and can start authoring`，预期 execute 次数 1、实际 0；临时还原本 PR 涉及的两份运行时代码到基线后复跑，出现完全相同失败，随后恢复 PR 代码。该失败未计为通过，未修改该测试或无历史稿行为。

无 API/schema、数据库迁移、worker 或依赖变更。代码完成，尚未部署，待统一发布。

## 2026-12-10 助手需求覆盖修复（#1957）

PR 首版 c762cd28b 的默认编辑器未随项目补充说明同步，采用助手需求后再次编辑会覆盖该需求。新增用例在修复前因输入框缺少已采用需求而失败，确认可捕获本次回归。

修复：采用助手需求前保存项目和补充说明；等待来源绑定结束后再次保存，且将说明保存放在项目保存之后，以包含等待期间继续输入的文字。采用时同步没有未保存内容的初始说明编辑器，后续编辑从合并后的文本继续。带来源路径同时移除了现有契约不接受的旧字段 has_historical_prospectus，来源仍由既有材料绑定与复制流程处理。

最终验证：
- 新增 5 项真实浏览器 / synthetic API 回归通过：采用后编辑与刷新、采用前未保存文本、来源绑定期间输入、保存失败重试、保存其他原稿信息期间输入。来源绑定场景复用目标项目已经保存的同哈希材料，不宣称验证了新的真实文件传输。
- 补充说明套件执行 30 项，30 通过；显式排除前文已经在原基线复现的 1 项旧失败，未将它计为通过。
- 命令：BB_E2E_BASE_URL=http://127.0.0.1:5936 BB_E2E_BROWSER_CHANNEL=msedge playwright test project-conversation.spec.ts --grep-invert 'no uploaded prospectus requires no source fields and can start authoring'。
- npm run build -w @bondbuddy/web 通过。

原默认提示词、worker、接口/schema、数据库与依赖均无新增改动。本轮范围为需求覆盖回归；首版其他 review 建议未在本轮作为已解决事项。代码完成，尚未部署，待统一发布。
