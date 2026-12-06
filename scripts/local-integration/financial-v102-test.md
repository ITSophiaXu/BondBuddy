# PR #1813 / development/v1.0.2 本地测试

本分支从 development/v1.0.2 的 3a1940b8db3c2b3b65cb42553313d8f7386e6992 建立，纳入 PR #1813 的 bf6b7d906e51a7811300f4acdc43b39d6310af56；不部署生产。

专用实例 financial-pr1813-v102-20261206：网页 5414、API 3054、PostgreSQL 15474、Blob 10054，均使用本地接口。启动沿用 scripts/local-integration 的进程回执和目录/身份核验，不接管其他实例。通过 BB_LOCAL_WORKSPACE_ROOT 指定本机依赖及私有运行目录的父目录，BB_LOCAL_PYTHON 指定本机已安装 Python。私有运行目录及凭据不提交。

网页、API 和 worker 使用本分支源码；第三方依赖复用前核对 package-lock 相同，@bondbuddy 包指向本工作区。Linux worker 镜像从已验证本地依赖镜像叠加当前完整产品快照，保留 Codex 文件沙箱和模型隔离，不使用旧产品编译文件充当新版本。

本地测试模型为 Copilot Enterprise / gpt-6-sol / max，使用既有认证；应用账号和积分为独立测试数据，真实模型调用不是模拟。模型连接验证与真实生成/下载验证分别记录。完整财务质量及大型项目耗时仍按 PR 验证边界验收。

测试入口、账号、启动/停止和实际验证结果交付时保存在本实例私有 README 与验收记录。服务启动和健康检查不等于用户已验收。
