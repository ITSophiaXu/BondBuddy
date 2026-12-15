# 注册协议区域与协议正文重设计

## 范围与依据

用户于2026-12-15提供注册页截图，要求去掉展示的版本号，并重新设计协议区域、认真调整用户协议与隐私说明。同日进一步要求移除隐私政策顶部“你的项目资料，由你管理”提示卡，并明确确认用户材料和数据不会用于大模型训练。

基线：development/v1.0.3，4ed43e573。原型对照：同一基线 product-prototype/public/privacy.html 与 credit-terms.html 为旧本机演示页，仅参考文档分层；本次用户截图和明确重设计要求为界面与文案依据，不沿用演示数据或本机存储承诺。

## 最终行为

- 注册页以独立卡片展示《用户协议》和《隐私政策》，默认不勾选；在新标签页阅读，保留原注册表单。
- 页面不展示协议版本号；继续读取 API terms_version，并原样随 accepted_terms_version 提交。未配置协议时仍禁止注册。
- 新增 /#/terms；/#/data-policy 展示完整隐私政策，登录前后均可阅读；原 /#/account?section=data 的账号设置入口保留。
- 用户协议说明服务范围、账号与资料授权、成果复核、费用规则入口、资料管理及服务调整。
- 隐私政策从用户可理解的用途与管理方式出发，明确账号隔离、上传不公开、不默认加入共享参考库；如实说明平台存储处理、模型服务商处理及资料并非只在用户设备上。
- 保存与清理期限继续从 /api/v1/data-policy 读取；接口失败不展示猜测期限；支持联系方式只使用 /api/v1/auth/agreement 的配置。
- 隐私政策移除顶部宣传式提示卡，在正文明确“你的材料和数据不会用于大模型训练。”；用户协议的资料授权段和账号设置中的处理说明同步保持一致。此项为用户本次明确确认的产品承诺。
- 不承诺仅本地处理、端到端加密、即时清除所有副本等未核实能力。

## WorkBuddy 结构参考与适配

用户进一步要求借鉴WorkBuddy的写法，更新BondBuddy两份正文。已阅读的官方国内PC版原文：

- 软件许可及服务协议（页面更新于2026-11-19）：https://rule.tencent.com/rule/202603180001
- 隐私保护指引PC端（页面更新于2026-11-30）：https://privacy.qq.com/document/preview/771d9a58551449e9a7e7445ebfe04966

借鉴“服务协议与隐私分开、按功能说明处理目的和数据范围、单独说明第三方协作和用户权利”的组织方式。正文为BondBuddy重新编写，不复制腾讯的主体、司法管辖、免责、积分退费或实际功能。

最终用户协议包含服务范围、账号授权、资料权利、任务成果、积分费用、隐私保密、停止使用、调整及争议处理；隐私正文按账号、材料与AI、模型训练、第三方、Cookie与本地存储、期限、删除、备份、安全与行权、更新及联系说明。

保留用户明确确认的“不用于大模型训练”承诺，单独成节，并解释覆盖材料、对话、补充要求与任务生成内容；未引入WorkBuddy的体验优化开关、记忆、远程控制、自定义模型或企业管理员权限。未展示版本号，也未恢复已删除的顶部提示卡。

事实核对：auth.ts的登录及密码哈希；upload-recovery.ts的浏览器本地恢复；data-lifecycle契约与deletion-lifecycle.ts的存储、模型处理及清理窗口；当前诚信核查代码的主体信息查询。未根据参考产品推定BondBuddy部署地域、数据出境或企业级加密能力。

## 上线交接

代码完成后由指定集成及发布 chat 按既定流程处理。协议正文已改变，上线这批内容时应同步设置新的内部 BB_TERMS_VERSION，记录实际部署 commit 与协议内容对应关系；版本号仍不展示给用户。本 PR 不修改部署环境或数据库，不代表已完成现有账号重新同意机制。

本次未调用 DeepSeek 或其他真实模型，浏览器测试全部使用 synthetic API。截图中的30天/180天等为合成配置示例，实际页面以当前API配置为准。

## 验证

- `npm run build`：全工作区构建通过，Vite提示现有主包体积较大，无构建错误。
- 注册与隐私单元测试：5 passed / 0 failed / 0 skipped；`tsc -p apps/web/tsconfig.test.json` 后运行 `node --test apps/web/dist-test/register.test.js apps/web/dist-test/data-policy.test.js`。
- Playwright：`register.spec.ts` 7项与 `data-policy.spec.ts` 3项，共10 passed / 0 failed / 0 skipped。使用临时配置和系统空闲端口，Vite运行当前工作区；API均为测试内synthetic fixture。覆盖登录前后协议访问、注册提交保留内部版本、默认不勾选、375px窄屏、打开协议保留表单、配置读取失败及原资料删除链路。
- 旧data-policy删除用例缺少当前工作区恢复所需的tasks和prospectus-versions响应；补齐fixture后保留原删除请求断言并通过，未修改产品删除逻辑。
- `npm run check:contracts`：通过；34+29+11项测试、182个synthetic与12个内部库示例、4个数据生命周期示例。
- `git diff --check`：通过。
- 已检查实际截图：注册卡片的桌面与390px手机排版、用户协议、隐私政策。对照用户截图，去掉版本与冗长协议名，改为双入口卡片；其他注册字段和主操作保持。

用户补充要求后的复验：前端build、上述5项相关单元测试与10项浏览器回归再次全部通过；重新生成并检查协议截图，顶部提示卡已移除，不用于大模型训练的承诺位于正文。无真实模型调用。

借鉴WorkBuddy结构后的验证：前端构建、5项相关单元测试与10项浏览器回归通过；现有浏览器用例补充验证训练承诺在用户协议、正常隐私页和期限接口失败时均可读，已移除的提示卡未恢复。已检查完整页面及训练说明局部截图。

页面证据：[注册卡片](registration-privacy-20261215/registration-detail.png)、[手机注册](registration-privacy-20261215/registration-mobile.png)、[隐私政策](registration-privacy-20261215/privacy-policy.png)、[用户协议](registration-privacy-20261215/user-agreement.png)、[训练说明局部](registration-privacy-20261215/privacy-training-detail.png)。

交付状态：开发与自测完成；代码完成，尚未部署，待统一发布。用户验收待进行。
