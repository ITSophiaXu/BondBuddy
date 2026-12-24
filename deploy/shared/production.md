# 正式双机部署接入与演练

本目录代码只在正式管理员安装并完成验收后生效。内测站继续使用原来的单机入口。主机的 gate.py 持有全局锁、唯一正式版本登记和 pending 事务。执行机只存单批会话记录，拒绝错误事务、重复切换和已关闭批次的回退。

## 首次接入

1. 先在隔离双机演练。对照 GitHub Release 核对主站和兼容版 Worker 的镜像、实际文件和源码。两台分别运行 `python3 -I production_inventory.py main` 与 `python3 -I production_inventory.py execution`。用 `production_inventory.combine` 合并两份私有清点结果。保留辅助容器，区分两个出口。六应用必须有代码指纹。仅凭镜像标签不能初始化登记。
2. 在无在途部署的窗口，核对现有正式锁 inode 和权限。将锁归入 root 控制的目录，旧发布工具与新入口必须锁定同一 inode。未能确认旧通道已收口前禁止启用。按共享 README 在两端以管理员身份安装 gate.py、production_adapter.py、production_inventory.py 到 /opt/bondbuddy-deploy。安装文件取自已审阅的固定 main，核对摘要。仅主机开放 bb-prod-deploy；执行机通过单独的受限 SSH 身份使用固定命令 `/usr/bin/python3 -I /opt/bondbuddy-deploy/production_adapter.py peer`。限制来源、禁用 PTY、代理及转发，禁止任意远程命令。独立固定主机公钥。不得复用开发者私钥或授予日常账号额外权限。
3. 在主机 /etc/bondbuddy-deploy/execution.ssh 固定别名 bb-execution、主机、专用身份及 known_hosts。两台 /etc/bondbuddy-deploy/production.json 指定相同正式环境与审批要求。参考 production-policy.example.json，真实 lock_file 复用原正式锁。仅主机安装私有仓库和正式入口策略。按共享 README 登记完整基线，所有生效的 PR、检查和各组件来源必须可查。应用不明、漂移或旧任务未排空时暂停。
4. 两台 /etc/bondbuddy-deploy/two-host.json 包含 environment 为 production，role 为 main 或 execution，private 和 batches 为独立绝对目录。主机另有 backup_env（原异地备份专用配置）、quality_verifier（安装的 verify_quality.mjs，旁边配套同版质量脚本和依赖）、marker 为 /var/lib/bondbuddy-admission/closed.json、admission_probe 为 https://bondbuddy.gululai.com/__bb_admission。执行机 restore_image 为已核验且与主机相同 PostgreSQL 主版本和扩展的本地不可变镜像 ID。私有配置、审批和批次文件 root 600，私有目录 700，禁止可替换链接。接单标记的独立目录 root 755，仅需 Caddy 可检查文件存在。
5. 单独备份现有 Caddy 配置。在正式站的业务代理之前引入 production-admission.caddy，保留其他域名、证书和路由。先做 caddy adapt 和 validate，再在维护窗口安装、复核与演练。对空 POST 探针逐态验证 204/open 与 503/closed，并用无业务副作用的测试路径核对实际写入拒绝和只读就绪检查。禁止只创建文件便宣称已关停接单。未接入探针会中止正式发布。

## 批次封存

管理员按固定源码、测试和真实镜像封存。两台 batches 下以完整 manifest SHA256 建目录。不得让被部署代码直接写入此目录、审批或门禁程序。请求只传批准清单及所绑定的旧登记，不接受上传者传入的新命令或路径。

- 两端 batch.json 包含 manifest_sha256、commit、tree、old 和 new（分别含 main、execution 两个清点结果）、required_free_bytes（按角色算入临时镜像、备份、恢复和回滚余量）、max_dump_bytes、compose。compose 下按 old/new 和服务名记录审核后的单服务 Compose JSON 文件 SHA256。将既有叠加配置逐服务解析为独立文件，保留实际外部网络、卷与环境，防止变量被二次展开。逐文件人工核对解析结果、入口、挂载和资源限制，不接受候选自行指定 Compose。使用可复核的镜像 ID。被选服务有 NAME.old.json、NAME.new.json 和 NAME.build.json，后者含 component、commit、tree、image、runtime_sha256、manifest_sha256 和 NAME.build.log 的 log_sha256。
- 主机 preflight.json 遵循共享门禁回执格式。每项 ID.json 绑定 manifest_sha256、commit、tree、check、cases（唯一 id 和实际 status），raw_sha256 指向 ID.log，回执 evidence_sha256 为该 JSON 的字节摘要。真实质量凭据另存 quality.json，由已有质量验证器核对。管理员必须核验原始记录与低权限隔离构建。空记录、缺失样本或复用旧版本凭据不得放行。
- 本批登记 pdf-word-electronic。仅允许已核验的电子版转换，API 和 Worker 关闭扫描 OCR。新增 SQL 只允许 0191_pdf_word_tools.sql 和 0192_pdf_word_page_credits.sql，按 Git 原始字节在两端封存。batch.json 的 migrations 为文件名至 SHA256 字典，backward_compatible 只在兼容性演练成功后由管理员确认。无迁移批次 migrations 为空对象。两端审批的 manifest、有效期和私有授权引用由正式管理员分别核验。审批不进仓库。
- 备份使用当前生产 API 镜像的异地上传和读回工具。隔离恢复经已固定主机身份的通道直传执行机，在禁网且不暴露端口的临时 PostgreSQL 内校验数据库并试迁移。恢复演练仅使用获准的数据处理区域。清理临时容器和副本，保留正式备份。执行机可用空间不足或备份超出已审范围均拒绝。

## 切换与恢复

使用现有 bb-prod-deploy status、deploy 和 recover。先核对正式 PR、main 最新提交、完整清单、审批、备份恢复、接单探针和所有角色的任务与心跳。先切执行机，后切主机，复核运行字节、配置、就绪、入口及 Worker 心跳后恢复接单。按业务执行不收费的验证，成功后才归档 production、版本标签和 Release。

异常时不恢复旧库。已提交兼容迁移后，只有新结构完全匹配、原应用可兼容且没有新转换记录时才允许保留结构并回退应用。清单、数据库、接单状态或异机回执不明时保留 pending，由管理员核实。演练至少覆盖成功、过期、并发、错主机、漏组件、PR 保留、恢复副本失败、未排空、健康失败、兼容与不兼容回退和中断恢复。测试通过、正式接入、业务部署与版本归档分别记录。
