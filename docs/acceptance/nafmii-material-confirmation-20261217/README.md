# 材料上传后的确认：两步流程修正

用户指出第一步项目信息里要求勾选“已上传”与实际顺序矛盾。本次将基准稿和担保人审计材料的确认均后移到材料页；信息页只提示下一步材料要求，不要求先勾选才能继续。

基线为bdd1c52548ff9215757b1d24978ab829a337ce20。源码、原型、截图及本记录随同一修复提交交付，最终固定提交登记在PR #2068及前端Issue #361。原型复用生产渲染控件和样式，不冒充独立设计评审或用户已验收。

## 当前交互

1. 信息页手动选择阶段、更新方式，填写方案。简易更新在材料未就绪时显示“已选择”，提示下一步提供材料；材料页页头保留用户选择，不回退显示全文。
2. 第二步的基准确认位于历史／参考募集书区域下方，担保审计确认位于对应担保人材料列表下方。文件没有服务器保存回执时只提示先上传，不显示勾选。
3. 保存文件后才显示确认框。勾选通过既有Draft串行保存，刷新恢复；不自动识别文件内容，不把存在文件当作内容完整或报告期正确。
4. 回到信息页改项目名称等无关字段保留确认。报告期变化清除两处；阶段／方式／市场／品种变更清除基准确认，担保选择／名称变更清除担保确认。本页开始换稿或重新选择担保文件清除对应旧确认。
5. 任务运行或提交结果未确认时只读；开始前仍要求确认及所需材料存在。v2 schema、已有任务范围和不可变快照不变，无迁移和新增依赖。

## 已执行验证

- contracts、web构建通过，含TypeScript及telemetry检查（1294个已登记控件）。Vite仅既有体积提示。
- 前端单元1154/1154通过；contracts/API/worker关联14项通过。
- 相关浏览器10项通过（协会6、原稿必需3、财务必需1）；最后的只读锁定及提示调整后协会6项再次通过。HTTP fixture为synthetic。
- 本地真实web/API/PostgreSQL/Azurite：独立合成项目实际上传3个小型DOCX（两次原稿、一次担保材料占位），验证信息页无上传确认、文件保存后才出现、两处确认保存刷新恢复、无关字段编辑保留、更换基准稿清除旧确认，以及原体验项目未变化。文件均明示合成测试，不是真实募集书或审计报告，不证明业务内容齐全。
- 首次实测发现本地未启动上传保存确认消费，材料停在202待保存；随后只在该本地环境启用既有upload.complete_requested处理后复验通过，没有启动生成worker或模型。最终结果及测试源码指纹见local-upload-verification.json，详细原始日志保留于work/nafmii-confirmation-live.log。
- 未点击执行募集书更新，未运行真实模型、DeepSeek或公开查询。前次旧source-guide套件兼容问题不属于本次修复，也不记作通过。

## 同尺寸原型及实现

| 视口 | 信息页原型 | 信息页实现 | 材料页原型 | 材料页实现 | 担保确认实现 |
| --- | --- | --- | --- | --- | --- |
| 1440×1000 | [原型](prototype-details-desktop.png) | [实现](implementation-details-desktop.png) | [原型](prototype-materials-desktop.png) | [实现](implementation-materials-desktop.png) | [担保](implementation-guarantor-desktop.png) |
| 390×844 | [原型](prototype-details-mobile.png) | [实现](implementation-details-mobile.png) | [原型](prototype-materials-mobile.png) | [实现](implementation-materials-mobile.png) | [担保](implementation-guarantor-mobile.png) |

已人工查看材料页桌面和手机截图，确认框位于已保存文件后；浏览器检查未发现横向溢出。原型使用明确标注的合成文件展示状态，不上传文件或产生服务器保存记录。

本地入口仍为http://localhost:5268。状态：代码与自测完成，本地可验收；尚未部署，待用户验收和统一发布。
