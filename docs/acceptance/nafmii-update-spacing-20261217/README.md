# 交易商协会表单间距修复

用户在本会话指出说明段落和折叠项间距忽远忽近。本次只调整局部布局：阶段、更新方式各为一个字段组；确认勾选和结果提示归入更新方式；三个补充折叠项放入连续分组，去掉网格gap及说明外边距的叠加。

- 修改前固定提交：bd155d7b505a6f6f9180c1c5778279d574f8d9b3。
- 修改后源码与本目录随同一个修复提交交付，固定版本见PR #2068的本次head；原型复用同一渲染控件及update-form.css，原型页面nafmii-update-flow.html本身未另复制样式。
- 受影响页面：apps/web/src/nafmii-update-fields.ts、update-form.css；原字段、知识、校验、API及生成范围无变更。

## 间距与实测

字段组间24px；控件与说明8px；结果提示上方12px；折叠标题上下12px，相邻折叠项无额外网格gap。复选框取消普通文本框的40px最小高度，保留16px方框与文字顶端对齐。

| 测量位置（CSS像素） | 修改前 | 修改后 |
| --- | --- | --- |
| 阶段说明末尾至更新方式标签 | 42 | 24 |
| 未选方式时说明末尾至结果提示 | 52 | 12 |
| 结果提示至首个折叠分隔线 | 42 | 24 |
| 相邻折叠项外部间距 | 21 | 0 |

简易状态中，说明和结果之间还包含真实的基准确认勾选行，因此总高度不应与未选状态相等。每个字段组和提示的基础间距保持一致。完整数值见before-metrics.json与after-metrics.json。

## 截图

| 视口／状态 | 修改前 | 修改后 | 同版原型 |
| --- | --- | --- | --- |
| 1440×1000，未选更新方式 | [前](before-desktop-empty.png) | [后](after-desktop-empty.png) | [原型](prototype-desktop.png) |
| 1440×1000，简易 | [前](before-desktop-simple.png) | [后](after-desktop-simple.png) | 同上 |
| 390×844，未选更新方式 | [前](before-mobile-empty.png) | [后](after-mobile-empty.png) | [原型](prototype-mobile.png) |
| 390×844，简易 | [前](before-mobile-simple.png) | [后](after-mobile-simple.png) | 同上 |

截图裁取相同协会控件范围，不含页面侧栏；原型初始为简易模式，未选状态只用于实现前后对比。实现截图基于本地真实web/API上的合成项目，在私有浏览器中仅覆盖该合成项目的GET展示状态，不提交保存，不改用户体验项目。该截图不能代替真实保存链路验收；此前真实API/数据库的v2保存记录仍属其原固定提交。

## 已执行验证

- npm run build -w @bondbuddy/web通过，含TypeScript及telemetry覆盖检查；Vite仅既有体积提示。
- 现有nafmii-update-flow.spec.ts的5项Edge回归全部通过：四阶段、手动选择与注释、保存恢复、方案／中介字段、条件担保、市场切换、原型显示。HTTP fixture为synthetic。
- 桌面／手机、未选／简易四种状态均实测，无横向溢出；已人工查看桌面及手机的修改后截图。
- 本次没有新增测试或模型／联网调用，没有后端或数据库改动；未重复执行无关测试。上批记录的旧source-guide套件兼容问题没有在本次修复，也不重新记作通过。

本地入口仍为http://localhost:5268。状态：代码与本地样式完成，尚未部署，待用户验收及统一发布。
