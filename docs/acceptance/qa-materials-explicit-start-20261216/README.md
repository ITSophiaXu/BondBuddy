# 项目问答先备齐材料、再开始回答

关联缺陷：#2053。用户于 2026-12-16 明确确认先上传问题清单、募集说明书和其他项目材料，再点击“开始回答”。

代码和原型提交：`3bf377c0f1c27e7a187688dfe10dd6c40ed81795`；基线 `b92d620c5176db0bcf9c1f7d867ec9b2a084ed32`，PR base 为 `development/v1.0.3`。

## 最终行为

- 问题清单和补充材料使用全站共用标准上传区，点击和整个虚线区拖拽等效，明确显示“或将文件拖到这里”。问题清单支持 DOCX/PDF；其他材料支持 DOCX/XLSX/PDF，每份最多 100 MB。
- 初始页显示“其他项目材料（选填）”入口。材料与问题清单可任意顺序上传；补料自动选入本轮，整批上传完成后保存服务端草稿。刷新或恢复原文件都不自动开始回答。
- 募集说明书沿用“上传或选择募集说明书”入口；已采用但未选入本轮时显示“用于本轮回答”。明确选择或上传后选入本轮。
- 点“开始回答”后沿用固定 ¥120 的费用确认，再提交一个识别、回答及回填的一体任务。不存在问题清单或未选入当前募集书时不能开始。历史任务和旧报价快照保持原口径。
- 后端允许无 source/preparation 的材料草稿，禁止伪造问题或借用 followup；继续验证项目可用集合、版本/hash、用户归属和 expected_revision。开始/报价接口仍拒绝缺少问题清单。
- 保留 #2049 的 DOC/XLS 拒绝和“另存为”转换提示。本分支从最新主线 cherry-pick 了 #2049 实现提交 1d497150427c1d426691bbf5fa817d6ce6c70c86（本分支为 b75a2bd36）；#2049 尚未合入时，该前置修复随本 PR 一并可审阅。

## 验证

Windows / Node 22.14 / Edge Playwright；全部为合成数据，后端使用单独的本地 PostgreSQL 16。没有连接生产库，没有 worker 或真实模型请求，DeepSeek 调用 0。

| 范围 | 命令 / 用例 | 结果 |
| --- | --- | --- |
| 浏览器 | qa-materials-explicit-start.spec.ts、qa-office-upload.spec.ts、project-qa-materials.spec.ts、project-qa-single-start.spec.ts | 29 pass / 0 fail / 0 skip |
| 上传恢复单测 | qa-upload-recovery、qa-recovery-cache、qa-recovery-journal、qa-continuation | 63 pass / 0 fail / 0 skip |
| 真实 PostgreSQL/API | qa-staged-materials、project-qa-history | 2 pass / 0 fail / 0 skip |
| 构建 | contracts、domain、rule-pack-registry、rule-applicability-context、api、web | 通过；web 保留已有大 bundle 提示 |
| 公共契约 | npm run check:examples -w @bondbuddy/contracts | 通过 |

新增回归覆盖：无清单先上传材料；清单先上传后补料；多文件和拖拽；服务端保存后刷新；source/supplement 原文件重选恢复；材料先后顺序不改变准确引用；点击前不创建 prepare/answer；确认后只创建一次回答；无募集书拦截；其他项目/失效版本/hash 和过期修订拒绝。

浏览器网络与输出均为合成夹具，证明页面、请求及恢复行为，不代表真实模型回答质量；数据库用例为真实 API/数据库。未运行全仓库测试。历史免费识别及持续 503 旧夹具差异见上一批 qa-office-upload-20261216 记录，不在本次统计中冒充通过。

## 同尺寸原型对照

原型：product-prototype/public/qa-materials.html。实现：apps/web/src/project-qa-workspace.ts / .css，均固定在上述提交；产品流程变化由用户本轮确认。对照为相同 viewport 1440×960 和 390×960，按同一 qa-page 宽度截取组件；图片高度随内容变化。

| 宽度 | 原型 | 实现 |
| --- | --- | --- |
| 1440 | ![原型桌面](prototype-1440.png) | ![实现桌面](implementation-1440.png) |
| 390 | ![原型手机](prototype-390.png) | ![实现手机](implementation-390.png) |

核对：三步顺序、募集书入口、标准拖拽区、始终可见补料区、格式提示、回答要求、费用及开始按钮一致；手机无横向溢出。实现使用真实应用壳和现有全站表单样式，项目/状态提示来自 API；原型为静态合成示例。未引入新的导航或页面。

## 交付与发布边界

代码和自测完成，尚未部署，待统一发布；用户尚未验收本批新流程。无数据库迁移、无新运行依赖；需配套发布 API 与 web，旧 API 不支持材料先上传的草稿保存。worker 无改动。

测试站此前 #2049 的上传格式修复仍是上一批版本，本次没有执行测试站或生产部署。最终统一验收待办：用户实际选择/拖拽问题清单、上传或选择募集书、先补料后上传清单、刷新恢复并开始回答。真实模型质量和正式成果验收另外执行，DeepSeek 需本次具体授权。
