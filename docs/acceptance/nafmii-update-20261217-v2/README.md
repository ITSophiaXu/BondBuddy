# 输入表及简易更新注释：v2验证记录

本记录对应PR #2068的v2提交；原型、实现、知识和截图随同一提交固定。初版nafmii-update-20261217目录保留为历史，不作为当前四阶段UX说明。基于最新development/v1.0.3重放后复验。

## 覆盖范围

四阶段、显式选择全文／简易、常驻注释、最新基准确认、报告期提示、创新／担保／分期方案、五类中介角色、条件担保上传、开始生成后外部核实、证据引用和续跑复用。方案及中介未确定项不推定为否或不存在。

- contracts/API/worker定向测试：48项，全部通过。覆盖新旧快照、方式冲突、知识及SHA、担保材料门槛、公开来源防伪、会计师候选、未知供应商状态暂停、结构化来源ID校验。
- 前端单元：v2重放前1150/1150通过；最后调整仅基准稿提示，重放后另复验构建及关联浏览器用例。
- 重放后Edge浏览器回归：9/9通过（协会5、必需财务1、必需参考稿3）。保存恢复、四阶段与注释、方案与中介、条件担保入口、沪深回归及既有材料要求；HTTP fixture为synthetic。
- 构建：contracts/API/worker/web通过；Vite仅既有体积提示。公共契约及telemetry检查通过。
- 真实本地API/数据库的v2保存刷新验证另记录于本地环境work/local-2068/verification.json；使用单独synthetic项目，保留用户体验项目输入。

## 原型对照

| 视口 | 原型 | 实现 |
| --- | --- | --- |
| 1440×1000 | [原型](prototype-desktop.png) | [实现](implementation-desktop.png) |
| 390×844 | [原型](prototype-mobile.png) | [实现](implementation-mobile.png) |

已人工查看实现两种尺寸，说明可读，无横向溢出。增量原型共享控件，整体页面和实际项目不同，不声称逐像素一致或用户已验收。需求及变更来自本会话用户对输入表的明确要求。受影响页面为update-form.ts、main.ts、project-execution.ts。

## 扩展检查发现的历史测试限制

额外执行authoring-source-guide.spec.ts，9项失败：其relation定位仍按旧单个select假设，当前页面已是两个radio；另有快照把telemetry正常写入的sessionStorage也要求完全不变。该套件、fixture、source-prospectus.ts和behavior-telemetry.ts均与本次base无差异。未在本PR扩展修复这套历史测试，不能把该项记为通过；相关日志保留于work/nafmii-v2-final-source-browser.log。直接相关的协会、必需财务和必需参考稿测试单独列计。

## 未执行范围

外部查询使用模拟供应商与工具事件，未执行真实模型／联网查询或真实客户成果验证；不能据此声称公开核实质量或生成质量验收通过。最新会计师名称不能从已有审计记录明确取得时保留待核实。材料入口校验不证明文件正文齐全及期间一致，生成阶段仍实际核对。未调用DeepSeek。

无数据库迁移、无新增依赖。新NAFMII任务需web/API/worker/knowledge同批集成；旧任务按原不可变输入恢复。代码完成，尚未部署，待用户验收和指定发布chat统一发布。
