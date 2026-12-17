# BondBuddy 诚信核查助手（Chrome / Edge MV3 插件）

用于对反爬、WAF、验证码或需登录的受限官方诚信核查网站执行**本地真实浏览器无感自动/半自动核查**：
- **无验证码/仅 IP 限制网站**：自动打开官网 → 自动填词提交 → 自动等待结果稳定 → 自动截取原生像素 PNG（支持多页自动翻页）→ 自动回传至 BondBuddy 并关闭标签页，全程无需人工点击。
- **存在滑块/登录墙网站**：自动填词并前置窗口提示，用户仅需完成滑块或登录；结果出现后插件自动截屏、回传并继续下一站，无需手动点「截取」或「返回」。

## 权限与隐私边界

- 权限：`tabs`、`scripting`、`activeTab`、`storage`。
- `host_permissions` 中的 `<all_urls>` **仅用于**满足 Chromium MV3 对静默原生 `chrome.tabs.captureVisibleTab` 的权限校验；脚本注入与打开标签页均受严格白名单限制：
  - `content_scripts`（`bridge.js`）仅匹配 BondBuddy 域名。
  - `background.js` 在打开标签页、注入 `portal-assist.js` 与截屏前均严格校验目标域名在官方核查门户白名单内，拒绝一切非白名单 URL。
- 插件协议 `bb-integrity-ext-v1` 仅传递任务 ID、网站信息、主体名称与查询词，**不接收也不转发个人证件号（`identifier`）、Cookie 或登录凭据**。
- 不绕过验证码、滑块或登录墙。

## 本地加载（Edge / Chrome 开发者模式）

1. 打开 `edge://extensions`（Edge）或 `chrome://extensions`（Chrome）。
2. 打开右上角「开发人员模式」（Developer mode）。
3. 点击「加载解压缩的扩展」（Load unpacked），选择仓库中的 `apps/browser-extension` 目录。
4. 访问 BondBuddy（如 `https://82.157.56.228/` 或 `https://bondbuddy.gululai.com/`），进入项目的「诚信核查」结果页。
5. 页面自动探测插件后，点击「一键自动核查全部受限站」即可全自动顺序跑完队列。

## 企业分发方式

- **商店私有分发**：将 `apps/browser-extension` 打包为 ZIP 上传至 Microsoft Edge Add-ons 或 Chrome Web Store，并设为组织内部可见。
- **组策略强制安装**：自托管签名 `.crx` 与 `updates.xml`，通过 Edge/Chrome 企业策略 `ExtensionInstallForcelist` 下发至团队终端。
