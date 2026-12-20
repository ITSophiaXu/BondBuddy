## 分支与验收

- [ ] 联测 PR → `test/staging`，列出原功能分支与完整提交，三方合并保留历史
- [ ] 主干 PR → `main`，附联测 PR、相同功能提交、实测组件、部署序号、验收人和结论
- [ ] 正式审核 → `production`，仅指定发布负责人，附批次授权、前后版本、固定提交、回滚方案

勾选本次对应阶段。禁止将整个内测分支合回主干，正式审核不提前移动 production。参见[开发与发版规范](https://github.com/ITSophiaXu/BondBuddy/blob/main/docs/runbooks/release-versioning.md)。

## AI 初审与负责人

- AI 初审工具、完整 head SHA、检查范围与结论（通过或需修复）
- 发现的问题、修复证据、剩余风险
- 是否影响诚信核查（含共享文件），对应 CODEOWNERS 负责人
- 主干需在初审后由一名其他人员批准，涉及诚信核查时由 wemmaling 审阅其他人的变更

## Issue

<!-- 完整解决本 Issue 的负责范围才写 Fixes #编号；部分修复、阶段性交付或关联问题写 Refs #编号。 -->
<!-- Bug PR 同步更新 Issue 的修复跟踪与标签，规范见 docs/BUG-REPORTING.md。 -->

Refs #

## Bug 修复跟踪（非 Bug PR 写“不适用”）

- 修复范围：完整 / 部分 / 不适用
- 已覆盖与剩余验收项：
- 合并后同步：Issue 的 Fix PR、commit/时间、测试证据、`fix:*` 与 `release:*` 标签
- 发布与验收：代码完成，尚未部署，待统一发布；最终统一验收待办：

## 变更与已覆盖的验收项

-

## 契约 / 迁移变化

- [ ] 无
- [ ] 有（说明，并请受影响负责人确认）：

## 界面影响

- [ ] 不改变用户可见的页面、步骤、状态或文案
- [ ] 改变了。已附同尺寸原型/实现对照截图，原型 commit：``，实现 commit：``
  - 偏离原型之处及确认人（没有则写“无”）：
- [ ] 修改了 `product-prototype/public/`。受影响的已迁移页面：；已在前端 Issue 登记新原型 commit

## 证据

-

## 剩余依赖 / 未解决事项

-
