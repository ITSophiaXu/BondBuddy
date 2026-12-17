# 项目问答接入 DOC 自动转换

固定测试代码 `5f53fb2cb3605e0b24feb8b73e161af4239bedd4`，基于最新 `development/v1.0.3` 的 `5748fdda812c504505975b7755eddb2ec023933f`。本目录是 PR #2066 的项目问答补充证据，2026-12-17 开发、自测完成，**项目问答扩展尚未部署，用户本批验收待进行**。

## 行为和边界

- 问题清单、募集说明书、其他补充材料均可选取或拖入 `.doc`，通过原有上传确认通道自动转换。只在严格DOCX检查和私有存储回读通过后保存、采用规范稿。原DOC单独保留，页面提供“下载 DOC 原件”和“下载转换稿”。
- 问答明确记录不可变 `conversion_target=docx`，覆盖问答复用其他类型项目的情况；其他上传客户端原有行为保留。历史已保存的原始DOC不会静默改写，需重新上传完成转换才可作为新回答依据。
- 原始上传声明及转换稿分别校验，刷新、重试、未知PUT回执和重复文件沿用原上传；不能把DOC哈希误作DOCX哈希，也不能直接将尚未转换的DOC加入回答依据。
- 失败保留当前准备，提示用Word/WPS另存为DOCX，允许取消本机上传后选择DOCX。XLS仍需另存为XLSX，PDF仅可作为补充材料，核心问题清单和募集书仍需要可读取的Word。
- 原上传区和显式“开始回答”流程保留；上传不发起问题识别、回答或收费。复杂旧Word的排版与数字仍需人工核对。

## 验证

| 范围 | 结果与边界 |
| --- | --- |
| 真实原生转换/API | 18/18，Linux LibreOffice Writer、隔离PostgreSQL/Azurite；包含QA同源/直传、其他类型项目显式转换、规范稿保存和刷新、来源隐私、两个下载、复用、错误/加密、租约与缓存、生命周期、XLS拒绝和旧完成回执。显式转换选项不可变、非DOC不能申请转换也通过。直传票据由夹具提供，实际写入真实对象存储适配器，不冒充COS签名实测。 |
| 浏览器 | 48/48，真实前端/ApiClient，模拟HTTP；覆盖三个入口、转换中刷新、未知PUT不重传、失败替换、规范稿与原件下载入口、XLS指引、核心PDF拒绝、补料PDF、上传顺序、保存、进度及显式开始。不能替代实站COS验收。 |
| 上传恢复单元 | 144/144；DOC来源绑定、不同哈希/大小的回执、QA原轮次/顺序/CAS、未完成转换不得采用。 |
| 契约专项 | 6/6；允许DOC入站和只允许DOCX作为已保存核心依据分别验证。 |
| 构建和检查 | contracts/API/worker/web初始构建通过，最后变更后contracts/API/web再构建；contract examples和telemetry（1274入口）、diff检查通过。0188/0189在全新隔离库迁移通过。 |

全部真实后端测试容器在专用断网网络，不传模型凭据；转换子进程非root、只读根目录、1 CPU/1GiB限制。没有DeepSeek、其他模型、支付、短信或生产调用。未执行整仓库回归或真实问答生成；此前PR范围外的历史失败见原始验收记录，不将专项通过写为整仓全绿。

首轮浏览器启动参数导致测试地址不通，修正本地Vite端口后执行正式回归。正式首轮的2个XLS提示测试使用相同文件名导致locator多匹配，修正夹具；1个API旧回执断言改为等待现有异步确认；未知PUT期间的进度断言按真实“确认中”状态修正。最终结果为本目录日志所列，未删除失败后重跑的事实。

## 同尺寸原型对照

原型为 `product-prototype/public/qa-materials.html?state=converted` 和 `qa-prospectus.html`；实现为 `project-qa-workspace.ts`、`qa-reference-materials.ts`、`prospectus-panel.ts`。沿用三个入口、文件行和分区布局；本次只扩展格式及转换来源/下载。原型明确为合成交互，不转换或上传字节。双方使用不同的合成文件和选中状态，截图比较位置、可见说明和换行，不将原型文字当真实后端结果。用户已要求的DOC支持是本次行为变更，没有新增步骤或布局偏离。

| 宽度 | 原型转换态 | 实现合成上传后 |
| --- | --- | --- |
| 1440 | [原型](prototype-converted-1440.png) | [实现](qa-converted-1440.png) |
| 390 | [原型](prototype-converted-390.png) | [实现](qa-converted-390.png) |

## 复现及发布交接

```sh
npm run build
npm run check:contracts
node scripts/telemetry-catalog.mjs --check
node --test packages/contracts/dist/legacy-doc.test.js packages/contracts/dist/project-qa.test.js
npx tsc -p apps/web/tsconfig.test.json
node --test apps/web/dist-test/qa-upload-recovery.test.js apps/web/dist-test/upload-recovery.test.js apps/web/dist-test/upload-confirmation-client.test.js
# 配置独立BB_TEST_DATABASE_URL/BB_TEST_AZURITE_CONNECTION_STRING以及LibreOffice/olefile后：
node --test --test-concurrency=1 apps/api/dist/legacy-doc-conversion.pg.test.js apps/api/dist/qa-upload-format.test.js
# apps/web目录，已启动独立Vite，BB_E2E_BASE_URL指向该地址：
npx playwright test tests/qa-doc-conversion.spec.ts tests/qa-core-docx.spec.ts tests/qa-office-upload.spec.ts tests/qa-materials-explicit-start.spec.ts tests/qa-prospectus-auto-use.spec.ts
```

新部署需先应用0188和0189，再更新API及上传确认consumer/worker，最后更新web。0188在腾讯内测已应用，本批需额外0189。原件/转换稿的保留及回退规则见 [运行手册](../../runbooks/legacy-doc-conversion.md)。有转换材料后保留兼容后台，不直接回退到只认同一哈希的旧版本。

腾讯内测仍运行更新项目那一批固定候选 `6ff36ffe8ccad777fb8589c5f49c33878485f2da`；**该部署不包含本次QA扩展**。本次没有合并PR或执行任何站点部署。后续由指定发布chat集成、用户验收并按授权发布。
