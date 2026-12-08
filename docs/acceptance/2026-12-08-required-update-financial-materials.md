# #1894：更新募集书财务材料必填 Fix

用户于 2026-12-08 在 PR #1824 本地测试中要求：没有财务报表／审计报告不能开始更新。修复在该 PR 的同一隔离开发工作区完成，沿用 `development/v1.0.3` 基线。

## 修复范围

- 前端材料就绪状态与提交控制器都检查已保存的报告。缺件时保留草稿，禁用开始按钮，并显示统一的补充材料提示。
- 服务端对新输入锁定、报价和新任务执行使用同一份 contracts 规则；旧输入不能绕过新执行检查。无报告的拒绝不会创建 run、报价、积分预留或扣费。
- 至少一份 `audit`、`financial` 或 `interimFinancial` 报告可满足上传存在性门槛；仅有历史／参考稿、附注、科目明细及其他资料不能满足。已删除、内部模板和未保存材料不计入。
- 不改变已有任务的恢复和幂等重放路径。此次仅检查上传存在性及既有分类；不把文件存在等同于内容、期间覆盖或财务事实已经审核。

产品依据为用户本轮明确要求与 `docs/product-decisions/2026-12-08-required-update-financial-materials.md`。界面仍使用当前材料区和底部操作栏，不改变布局；原型的审计／财务材料要求参见基线 `37ea28f93` 的 `product-prototype/public/project-workspace.js` 中 `uploads` 和 `assess`。开始按钮禁用行为按本轮用户要求补齐。

## 自动化验证

Windows 本地 Node.js 构建和 Chromium；API PostgreSQL 测试在 Linux Docker 中，使用单独迁移后的 template 数据库及各测试文件的私有克隆；不连接用户验收数据库执行测试写入。

- contracts、domain、规则包、API、worker 编译，网页 TypeScript 检查和 Vite 构建通过。Vite 保留既有包体大小提示。
- 网页单元测试：1,143 pass / 0 fail / 0 skip，包含提交控制器过期状态与新补件提示。
- contracts 定向测试：2 pass / 0 fail / 0 skip，覆盖报告角色、未保存／已删除／模板排除及公开错误识别。
- API 定向测试：18 pass / 0 fail / 0 skip，包含 3 项真实 PostgreSQL 回归：无原稿仍按原门槛拒绝、缺财务材料的锁定／报价／执行均拒绝且无费用副作用、报告角色放行与省略／删除材料后的拒绝。
- Chromium：8 pass / 0 fail / 0 skip，覆盖财务门槛、原稿必填、同企业／同品种限制和三个“即将上线”入口。此组使用明确的 synthetic HTTP 夹具，不代表真实上传或模型生成验收。

复现命令使用包内已有 TypeScript、Node test runner 及 Playwright。重点文件：`packages/contracts/src/update-financial-materials.test.ts`、`apps/api/src/required-update-financial-materials*.test.ts`、`apps/web/src/required-update-financial-materials.test.ts`、`apps/web/src/project-execution-upload.test.ts`、`apps/web/tests/required-update-financial-materials.spec.ts`。API 运行时必须配置独立迁移模板 `BB_TEST_DATABASE_URL`，未配置产生 skip 不算上述通过证据。

## 本地集成与发布边界

同一 `localhost:5210` 环境将更新到固定 Fix commit，并在保留用户账号、积分及项目的情况下，另外建立合成财务门槛项目做真实上传复验。固定提交、镜像、实际检查结果与截图记录在本地 `work/local-pr1824/` 中；最终交付只对实际完成的检查作声明。

无数据库迁移、无新增依赖。代码完成，尚未部署，待统一发布。最终统一验收待办：用户实际验收当前测试版；真实模型生成与报告质量按单独范围验收。
