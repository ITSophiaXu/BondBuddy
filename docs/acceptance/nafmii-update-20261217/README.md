# 交易商协会手动更新范围：开发验收记录

- 基线：development/v1.0.3，5748fdda812c504505975b7755eddb2ec023933f（2026-12-17 fetch复核）。
- 分支：feat/nafmii-update-flow-20261217。代码、知识、原型与本记录同一PR提交，具体commit以PR固定head为准。
- 需求及确认人：用户在本会话明确要求手动UX优先、输入判断不新增后端解析，并提交补充更新流程和编制知识的PR。
- 原型：product-prototype/public/nafmii-update-flow.html；受影响页面：apps/web/src/update-form.ts、main.ts、project-execution.ts。增量原型共享控件，基于既有source-update-scope.html模式；同尺寸对照用于检查实际显示，不能冒充独立设计评审或用户验收。

## 已执行验证

- 全仓 `npm run build` 通过；后续改动对contracts、worker、web分别复验构建。Vite仅有既有大包体积提示。
- `npm run check:contracts` 通过：182个合成公开样例、12个内部参考库样例、数据生命周期及独立契约检查。
- 40项contracts/API/worker定向测试通过：阶段与年报/季报矩阵、最新年度基准确认、年末冲突、知识适用及SHA、任务快照锁定、JSONB字段顺序、旧任务兼容、直接Word生成入口范围指令。
- 9项Playwright/Edge浏览器测试通过：手动输入即时显示、保存及刷新恢复、年末冲突、市场切换、材料必需、来源范围、在途控制、原型及桌面/手机无横向溢出。API使用严格校验的synthetic HTTP fixture，不代表真实数据库/存储端到端验收。
- 新选择项复用既有项目保存，没有新增识别、OCR或模型请求；浏览器测试断言输入选择期间没有这些POST及执行/报价请求。
- `npm run test:unit -w @bondbuddy/web` 最终1150/1150通过，无跳过。为兼容新增共享函数，补齐提交控制器测试注入；另两项旧HTML断言允许既有telemetry属性，不改变测试的期间/动作语义。

## 页面截图

| 视口 | 增量原型 | 实现 |
| --- | --- | --- |
| 1440×1000 | [原型](prototype-desktop.png) | [实现](implementation-desktop.png) |
| 390×844 | [原型](prototype-mobile.png) | [实现](implementation-mobile.png) |

已人工查看实现两种尺寸，无裁切或横向溢出；原型以独立页面展示相同增量，页面整体布局与正式工作区不同，不声称逐像素一致。

## 发布与未执行范围

无数据库迁移、无新增依赖。新NAFMII任务需要web、API、worker及knowledge文件同批集成；旧在途任务按旧不可变输入恢复，不自动补写方式或知识。发布及回滚由指定发布chat安排。

未调用DeepSeek或其他真实模型，未生成真实客户募集书，不把模拟输出当成真实模型效果。不连接生产数据库，不执行生产部署、迁移或重启。知识源文中缺材料即可写无变化、正文更新说明等冲突采用产品现行禁止编造及修订版Word交付规则，MTN骨架不覆盖其他工具专项要求。

状态：开发与自测交付；代码完成，尚未部署，待统一本地集成、用户验收和统一发布。
