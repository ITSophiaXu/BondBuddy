# 按需充值布局修复验证

关联缺陷：[#2034](https://github.com/ITSophiaXu/BondBuddy/issues/2034)。

开发基线与原型基线：74f44dcb2d8e920a2bf085ec8da7772b2f6fd3c8（development/v1.0.3）。受测代码提交：3d15b3a19b25630d847cf325bc3c96808ff4458e。本目录随后添加的文件仅为验证记录和合成截图。

充值区采用共用网格，支付方式、金额和提交按钮底部对齐；清除通用支付方式标签的上下外边距及按钮固定顶部偏移。快捷金额、到账积分和金额限制紧随输入区。标题说明保持相邻，窄屏按阅读顺序排列。

原型入口：product-prototype/public/account-credits.html?subscription=1；原型实现与页面共同使用 product-prototype/public/subscription-billing.css。正式实现入口：/#/account，源文件 apps/web/src/subscription-billing-page.ts。原型中支付渠道和提交按钮明确为模拟，其余本次布局同尺寸对照一致。

验证环境：Windows，Node 22.14.0，Edge，独立 Vite 端口 5284，全部为合成 API 数据。

- contracts、domain、rule-pack-registry、rule-applicability-context、api 构建通过；web 类型检查及 Vite 生产构建通过。
- 现有回归：BB_E2E_BASE_URL=http://127.0.0.1:5284 BB_E2E_BROWSER_CHANNEL=msedge node node_modules/@playwright/test/cli.js test --config=apps/web/playwright.config.ts subscription-account.spec.ts --grep='topup|recharge|subscription preview'：11 passed，0 failed，0 skipped。
- 额外几何与交互检查：1440、1024、960、820、650、390、320 CSS 像素宽，无横向溢出；桌面主控件底部对齐，快捷金额与金额输入区左侧对齐。960 CSS 像素对应 1440 窗口在150%浏览器缩放时的等效布局宽度，本次未通过浏览器工具栏实际切换缩放比例。
- 金额12.18显示1,218积分；快捷500显示50,000积分；10000.01被现有表单校验拦截；几何检查全程POST请求为0。
- 人工查看实际页面与原型的桌面、手机截图，通过本次对齐、分组和溢出检查。用户视觉验收尚未完成。

| 同尺寸对照 | 页面 | 原型 |
| --- | --- | --- |
| 1440 × 960 | ![页面桌面](topup-desktop.png) | ![原型桌面](prototype-desktop.png) |
| 390 × 844 | ![页面手机](topup-mobile.png) | ![原型手机](prototype-mobile.png) |

仅修改前端布局和对应原型。无数据库迁移、依赖变更、支付协议或计价变更；未调用模型，未执行真实支付。

代码完成，尚未部署，待统一发布。最终统一验收待办：用户视觉验收及发布后实站布局核验。
