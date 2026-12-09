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
