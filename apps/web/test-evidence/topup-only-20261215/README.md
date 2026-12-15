# 按需充值 UI 与订阅购买区移除

页面代码版本：`89ad2d7d4cac99686d404985e52011a99ca59bc6`。手机截图测试随后在 e485ad85 统一到390×844；页面代码未再变更。
基线及原型版本：`74f44dcb2d8e920a2bf085ec8da7772b2f6fd3c8`（development/v1.0.3）。
日期：2026-12-15；Windows + Microsoft Edge；实际页面与合成 HTTP 响应。

## 行为与范围

按用户本次截图要求移除整个订阅购买区，包括月付/年付选择、套餐卡片和升级/续订入口。充值区优先展示，支付方式、金额和付款按钮采用同一网格行，统一44px高度；窄屏换行。快捷金额、到账积分预览和限额说明独立排列。

已有订阅的权益明细、管理与停止续费、原订单核对和退款记录保留。历史未决订阅付款只沿用已保存的原付款意图，不通过新套餐入口创建。没有后端、公共契约、依赖或数据库迁移变更。

原型仍包含旧订阅售卖区；本次偏离依据为用户2026-12-15直接要求和截图标记。原型未修改。对应源码为 apps/web/src/subscription-billing-page.ts 与 .css；原型为 product-prototype/public/account-credits.html、subscription-account-prototype.js、subscription-experience-prototype.css。

## 同尺寸截图

| 视口 | 改前实现 | 原型 | 改后实现 | 充值区详情 |
| --- | --- | --- | --- | --- |
| 1440×960 | [改前](before-account-1440.png) | [原型](prototype-account-1440.png) | [改后](topup-only-1440.png) | [详情](topup-aligned-1440.png) |
| 390×844 | [改前](before-account-390.png) | [原型](prototype-account-390.png) | [改后](topup-only-390.png) | [详情](topup-aligned-390.png) |

截图均为 synthetic 数据。900、768、650、320px截图一并保留。手机390×844在统一视口后另行复验1通过；这是上述60个不同用例之一，不重复计数。

## 验证结果

- 共享包与API依赖编译完成；web TypeScript检查和Vite生产构建通过。
- 公共契约样例：182份合成样例＋12份内部库样例及恢复/冲突/用量不变量验证通过。
- 付款意图、任务恢复、旧协议兼容单元测试：37通过，0失败，0跳过。
- 订阅/充值浏览器回归：60个不同用例全部取得通过结果，0跳过。包括6个屏宽的精确对齐断言、无订阅售卖入口、旧订阅管理、精确金额与输入校验、快捷金额、多标签防重、原单取消竞态、付款返回、退款、轮询与IME编辑保护。
- 额外导航回归：3通过、1个基线失败。该失败在未修改的74f44dcb页面上再次复现，记录于 [#2035](https://github.com/ITSophiaXu/BondBuddy/issues/2035)，本PR不修改该导航模块。

浏览器结果由三次定向执行组成：首次7个布局/管理用例全通过；随后57个账户/导航用例55通过、2失败，其中一个是已移除订阅卡片的过时断言（已更新，单独复验1通过），另一个是#2035基线失败。保留首次失败日志和复验日志，不将首次执行写成全通过。

命令（工作区根目录；BB_E2E_BASE_URL=http://127.0.0.1:5187，BB_E2E_BROWSER_CHANNEL=msedge）：

```powershell
node node_modules/typescript/bin/tsc -p apps/web/tsconfig.json --noEmit
# Vite build 在 apps/web 下执行
node ../../node_modules/vite/bin/vite.js build
node packages/contracts/dist/check-examples.js
node node_modules/typescript/bin/tsc -p apps/web/tsconfig.test.json
node --test apps/web/dist-test/checkout-intent.test.js apps/web/dist-test/billing-task-recovery.test.js apps/web/dist-test/billing-recovery-wire.test.js
node node_modules/@playwright/test/cli.js test -c apps/web/playwright.config.ts subscription-account.spec.ts --grep 'topup-only|existing subscription management'
node node_modules/@playwright/test/cli.js test -c apps/web/playwright.config.ts subscription-account.spec.ts billing-navigation.spec.ts --grep-invert 'topup-only|existing subscription management'
node node_modules/@playwright/test/cli.js test -c apps/web/playwright.config.ts subscription-account.spec.ts --grep 'account refresh keeps the simplified'
```

未调用真实支付、DeepSeek或其他模型，未连接生产账务或生产数据库。代码完成，尚未部署，待统一发布；用户尚未验收。