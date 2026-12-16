# 项目问答旧版 Office 上传拒绝与转换指引

Issue：#2047。初始基线：`development/v1.0.3` / `350880a7a`；交付前已对齐新主线 `00197625cb22ed03eb328c312e874a83ba5d2c55`。固定修复代码提交：`1d497150427c1d426691bbf5fa817d6ce6c70c86`。相关的募集书更新页面指引为 #2021 / PR #2022；本次使用独立分支修复问答入口，不依赖该 PR 已合并或已发布。

## 最终行为

- 问题清单只接受 DOCX/PDF；补充材料只接受 DOCX/XLSX/PDF。格式与单份 100 MB 限制分别在对应入口说明一次。
- 文件选择与拖拽经过同一校验。DOC/XLS 在读取字节、建立上传日志或请求上传前被拒绝，提示在 Word/Excel/WPS 中“另存为”对应新格式，不能只修改后缀。
- 问题清单入口误选 XLS 时，另外说明转换后的 XLSX 应从“补充项目材料”入口上传，避免转换后仍不满足问题清单格式。
- 错误显示在相应上传按钮旁，不生成虚假的保存进度或需取消的待办。混合批次先整体校验；随后可直接选择合法文件上传。格式、空文件、超过 100 MB 和传输异常分别提示。
- QA 类型项目的服务端在创建、续期、收字节和完成上传时拒绝旧格式，使用稳定公开错误标识传递转换指引。MIME 为旧 Word 或扩展名为大写 DOC/XLS 同样拒绝；XLS 会在 MIME schema 校验前得到明确格式提示。
- 已完成的上传回执和历史任务不变。v1 DOC 待办仍可读取和取消，未保存旧格式不再显示无效的等待/重试按钮；新格式上传恢复流程保留。

## 验证

全部验证均为本机独立环境、合成材料；没有生产变更、真实模型调用或用户代提交。

| 范围 | 结果与边界 |
| --- | --- |
| contracts/domain/registry/context/API TypeScript 编译 | 通过；本分支独立 workspace 链接 |
| 最终 Web TypeScript 与 Vite 生产构建 | 通过；保留既有大 bundle 提示 |
| 公共契约示例 | 182 个 synthetic + 12 个内部库示例及 recovery/conflict/usage invariants 通过 |
| API 真实 PostgreSQL/Azurite 回归 | 新增 QA 上传策略用例通过；原募集书策略用例通过。覆盖拒绝不预留上传、DOCX/XLSX/PDF 实际字节保存、旧上传 session/PUT/complete 拒绝、已完成 DOC 回执重放及不创建任务 |
| 错误映射和 v1 上传恢复单测 | 46 passed / 0 failed / 0 skipped，包含不信任服务端自由文案的转换指引 |
| 最终定向浏览器回归 | 9 个独立用例通过：新格式策略 3、上传/成果页面 2、单页准备 3、补料入口可用性 1；Edge，1440/390/320 视口，mock API |
| 新增格式浏览器场景 | DOC/DOC/XLS 大小写、两入口选择、两入口拖拽、混合批次不上传、误选 XLS 后的正确入口、XLSX 直接替换、旧 DOC 待办取消 |

### 既有回归限制

扩展检查发现 3 个旧用例失败。在固定基线 `350880a7a` 的未修改 `project-qa-workspace.ts` / `qa-upload-recovery.ts` 上，以只读 Vite transform 对照重跑，同样 3 个失败，错误一致：

1. `project-qa-document-ux.spec.ts` 的“PDF source upload starts only free preparation”仍预期旧免费识别请求；当前入口使用整份清单保存/直接回答逻辑。
2. `qa-upload-11th.spec.ts` 的“supplementary upload restores…”在 1440/390 各一项：PUT 结果未知且 complete 持续 503 的夹具仍等待立即可点击的恢复按钮，而当前上传确认会继续轮询。

这些不是本次引入的回归。本次没有修改旧免费识别、定价或长时上传轮询行为，也没有把该扩展套件称为全部通过。原始失败与固定基线 JSON 留在本次私有 work 目录。后续应将旧夹具迁移到现行流程并单独处理其范围。

## 原型与实际页面

对应既有原型 `product-prototype/public/qa-document.html`、`qa-materials.html`。仅同步用户本次明确要求的新上传格式；没有改变定价、生成流程或页面布局。下列原型仍含既有每题价格等历史文案，不能当作现行计费规范。本次对照关注上传控件及格式说明，生成/费用相关既有差异不在本修复范围。

| 视口 | 原型上传区 | 实际上传区 |
| --- | --- | --- |
| 1440 | ![原型桌面](qa-upload-prototype-1440.png) | ![实际桌面](qa-upload-component-1440.png) |
| 390 | ![原型手机](qa-upload-prototype-390.png) | ![实际手机](qa-upload-component-390.png) |

实际补料 XLS 拒绝，错误位于上传按钮旁，合法替换不需要清理伪待办：

| 桌面 | 手机 |
| --- | --- |
| ![桌面 XLS 指引](qa-xls-1440.png) | ![手机 XLS 指引](qa-xls-390.png) |

无数据库迁移、无新增依赖、无 worker 改动。API 与 web 发布时包含对应共享 contracts 编译产物。开发和自测完成，尚未部署，待统一发布；本地整批集成及用户验收待进行。
