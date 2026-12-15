# 旧版 Office 上传操作指引

Issue：#2021。开发基线：development/v1.0.3，4ed43e573e2d9a597a49af1ef0c84451ab2b5258。

在募集书更新材料区选择 .doc、.xls 时，分别说明旧版格式暂不支持，并提示使用 Word、Excel 或 WPS 打开，通过“另存为”保存为 .docx、.xlsx 后，点击已有“选择其他文件”按钮重新上传；提醒不能仅修改后缀。其他不支持格式列明 Word（.docx）、Excel（.xlsx）、PDF、CSV、TXT 和图片。

用户已在本次任务明确要求修改文案。对应现有入口为 apps/web/src/main.ts 的材料上传区；原型为 product-prototype/public/upload-ux-unified.html 和 optional-materials.html，两者均按上述固定基线核对。唯一有意偏离为用户指定的错误文案；布局、入口和操作层级沿用原有组件。

## 验证

- 补齐本工作区公共类型、domain、rule-pack-registry、rule-applicability-context 和 API 编译产物后，npm run build -w @bondbuddy/web 通过。首次直接构建 web 因缺少这些生成文件失败；补齐后未修改源码或检查规则，TypeScript 与 Vite 均通过。Vite 保留既有大 bundle 提示。
- 现有浏览器检查：BB_E2E_BASE_URL=http://127.0.0.1:5187、BB_E2E_BROWSER_CHANNEL=msedge；node node_modules/@playwright/test/cli.js test --config apps/web/playwright.config.ts apps/web/tests/upload.spec.ts --grep "unsupported local file|reference and audit upload areas|optional materials expose"：4 passed，0 failed，0 skipped。
- 从当前 main.ts 提取并执行实际 declaredMediaType：.doc、大小写 .XLS、历史角色 .doc 得到正确转换指引；.docx、.xlsx 保持原声明类型；.bin 列明支持格式。6 场景通过。
- 复用 upload.spec.ts 现有合成 API fixture，在本地 Edge 逐一操作 .doc/.xls × 1440/390 两个视口：新提示包含正确另存格式；页面没有横向溢出；旧文件没有发起上传；点击“选择其他文件”后新 .docx/.xlsx 保存成功。4 场景通过。

所有浏览器材料均为 synthetic，API 为 mock；没有执行真实 Office 转换、生产上传、计费或模型调用。新格式替换只验证已有界面与上传链路的模拟响应，不证明真实文档内容解析。没有新增自动化测试文件。

## 截图

桌面与手机视口分别为 1440×960 和 390×960，以下为实际页面错误行截图。

| 文件 | 桌面 | 手机 |
| --- | --- | --- |
| DOC | ![DOC 桌面](doc-1440.png) | ![DOC 手机](doc-390.png) |
| XLS | ![XLS 桌面](xls-1440.png) | ![XLS 手机](xls-390.png) |

同视口的原型与实现材料区对照，来自现有 optional materials 浏览器检查；错误行另见上图。

| 视口 | 原型 | 实现 |
| --- | --- | --- |
| 1440×960 | ![原型桌面](prototype-1440-0.png) | ![实现桌面](implementation-1440-0.png) |
| 390×960 | ![原型手机](prototype-390-0.png) | ![实现手机](implementation-390-0.png) |

开发与自测完成，尚未部署，待统一发布；用户验收待进行。