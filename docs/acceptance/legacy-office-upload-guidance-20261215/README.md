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
## 历史募集书及上传前格式说明补充（2026-12-15）

用户反馈独立的历史／参考募集书组件仍只提示 DOCX，没有解释旧版 DOC 的处理方式；同时要求材料上传前直接展示支持格式。本补充修改 prospectus-panel.ts 和 main.ts：

- 历史／参考募集书上传前说明支持 .docx，并提示旧版 .doc 用 Word/WPS 打开后另存为 .docx；选择 .doc（含大写 .DOC）后给出相同指引，指向已有“重新选择”按钮。
- 每个可选择文件的材料入口旁新增支持格式：Word（.docx）、Excel（.xlsx）、PDF、CSV、TXT、图片（.png、.jpg、.jpeg）与100MB上限。选择框以 aria-describedby 关联对应的可见说明。
- 格式支持范围不变；历史募集书仍仅支持 .docx，不把财务材料支持的 .xlsx/PDF 等错误地列入历史稿入口。

验证：web TypeScript/Vite 构建通过；现有历史稿/材料上传浏览器检查11 passed、0 failed、0 skipped；现有历史稿原型对照检查1 passed。额外复用现有 fixture 在1440/390视口检查：旧版历史稿拒绝且没有任何写请求；重新选择 .docx 可以保存；11个材料选择框逐一有格式说明与无障碍关联，共22项说明检查通过。均为synthetic材料与mock API，未调用模型，未执行真实Office转换；未新增自动化测试文件。

原型仍为开发基线4ed43e57中的 prospectus-reference.html；唯一有意偏离是用户本次明确要求的新提示及格式说明。原型/实现同尺寸截图如下。

| 视口 | 原型 | 实现（上传前说明） | 旧版 DOC 提示 | 财务材料格式说明 |
| --- | --- | --- | --- | --- |
| 1440×960 | ![原型桌面](prototype-empty-1440.png) | ![实现桌面](implementation-empty-1440.png) | ![旧DOC桌面](legacy-reference-1440.png) | ![材料桌面](material-formats-1440.png) |
| 390×960 | ![原型手机](prototype-empty-390.png) | ![实现手机](implementation-empty-390.png) | ![旧DOC手机](legacy-reference-390.png) | ![材料手机](material-formats-390.png) |
## 财务材料分区格式纠正（2026-12-15）

用户指出审计报告区不应直接套用支持图片的通用材料清单。本补充让财务材料角色 audit/financial/interimFinancial/notes 的网页新上传入口仅接受 .docx/.xlsx/PDF；格式说明、初次文件选择、替换选择器及选择/拖拽后的校验共用相同分区判断。拖入独立图片会明确提示该财务分区不支持图片，并列出可用格式；CSV/TXT同样不属于本财务入口格式。其他补充材料仍使用通用列表并允许图片。历史稿DOCX与旧版Office另存为指引保留。

该变更收窄募集书更新页的财务材料入口，不修改服务器通用上传契约，不处理既有材料，也不删除其他模块的OCR能力。

实测：从当前main.ts提取实际格式判断，财务4角色×8扩展名及非财务图片共33项检查通过；真实本地Edge的1440/390视口，审计区显示与选择器均为DOCX/XLSX/PDF，图片拖入没有创建上传请求，替换选择器同样限制该三类，重新选择PDF可保存，其他担保材料仍显示图片。全部使用synthetic材料与mock API，未调用模型。

| 桌面 | 手机 |
| --- | --- |
| ![财务区桌面](financial-formats-1440.png) | ![财务区手机](financial-formats-390.png) |

前述第二批截图中的通用财务格式说明是当时版本，当前以本节的分区格式清单为准。
## 分区格式说明去重（2026-12-15）

按用户截图反馈，将格式与100MB上限统一保留在每个材料分区的大标题下，删除每个上传卡片下的重复说明。原本没有分区说明的财务材料区和募投材料区也各显示一次；已有可选材料分区沿用原有格式文案并补上大小上限。各选择框通过 aria-describedby 共用所在分区的说明。财务DOCX/XLSX/PDF限制及其他材料图片支持不变，旧版Office错误指引不变。

web TypeScript/Vite构建通过，4项现有上传浏览器检查全部通过（0失败、0跳过）。额外检查1440/390两种视口，5个可上传材料分区各仅1条格式说明，11个选择框均关联所在分区说明，卡片内部重复说明数量为0，页面无横向溢出。均使用synthetic材料与mock API，没有模型调用。

此节是用户最新布局要求；前面保留的历史截图中卡片级说明已由本节替代。既有optional-materials.html与第一批原型对照作为基线，此次布局按用户明确要求收敛到分区说明。

| 区域 | 桌面 | 手机 |
| --- | --- | --- |
| 债务、授信与担保 | ![分区说明桌面](debt-section-1440.png) | ![分区说明手机](debt-section-390.png) |
| 审计报告及财务材料 | ![财务说明桌面](audit-section-1440.png) | ![财务说明手机](audit-section-390.png) |