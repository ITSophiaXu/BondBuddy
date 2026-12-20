# BondBuddy 共享部署门禁

适用于所有协作者及 AI，内测和正式环境分开维护版本与授权。

## 内测开发者自主部署

用户于2026-12-18明确：内测先合并，再由开发者自主部署，不要求所有者逐次介入。管理员在测试专用适配器配置中设置 `"deployment_mode": "merged-test"` 后，wemmaling、lily0101 与日常部署账号使用：

```sh
sudo /usr/local/bin/bb-test-deploy update
# 也可限定本批组件，避免重建无关组件：
sudo /usr/local/bin/bb-test-deploy update web,api
sudo /usr/local/bin/bb-test-deploy logs build
sudo /usr/local/bin/bb-test-deploy logs deploy
sudo /usr/local/bin/bb-test-deploy logs controller
```

`update` 自动读取共享 `test/staging` 的最新合并提交，完成 prepare 与原有部署事务。仍校验版本、保留PR、构建产物与离线回归，但不要求人工质量凭据或旧组件的管理员来源登记；新构建的实际提交/镜像继续记账，未改组件保持原样。它不会签发真实模型质量凭据，也不会为测试自动调用模型。构建日志从源码盘点/补取、容器准备一直记录到镜像打包，包含阶段、耗时、超时上限和脱敏错误；控制器诊断通过固定的 logs controller 读取，完整原始 traceback 留在管理员私密日志中。测试失败可由开发者自行查看有界构建日志与固定策略错误，再修复并合并；不需要所有者代查每次构建错误。

`merged-test` 只接受 `environment=test`。未启用此模式的现有配置保持原有凭据规则；正式授权与生产门禁完全不受此模式影响。下文涉及原有人工质量凭据或来源预先登记的描述，仅适用于严格配置或正式发布，不是自主内测的前置审批。

本目录提供公共事务引擎、固定入口、旧发布脚本接入点和离线失败演练。**仓库代码存在不代表服务器已启用**：生产/测试的私有适配器、实际版本初始登记、分支保护与权限切换必须完成下方接入验收。示例配置中的 adapter 路径是接口约定，不是已安装程序；缺失时引擎拒绝发布，不降级执行手工命令。

## CI 构建产物与快速内测更新

启用测试专用 ci_candidates_required 后，合并前 CI 编译全部应用并执行门禁和21项 Chromium 合成回归；test/staging 的最终合并提交再次经 CI 检查后，输出绑定 commit/tree/依赖摘要的运行包。两个检查都通过才由独立上传 job 发送到专用 forced-SSH 数据入口。包使用稳定tar和受限rsync做块增量传送，完整文件仍经SHA校验及root私密快照封存；不会在每次普通代码更新中重传约95MB未变知识库。该身份只有固定暂存目录的受限写入和固定导入命令，没有 shell、端口转发或应用切换权限；CI导入可按固定配方预备不可变组件镜像，不能启动/替换应用服务；开发者原来的 sudo 权限不变。

CI 完成后仍使用 bb-test-deploy update worker 等入口。CI发布阶段预备所有允许组件的镜像，以完整commit/tree、运行包摘要、组件名和实际基础镜像ID密封缓存。测试机校验精确版本和包摘要，复用编译、浏览器回归及预备镜像，保留约两秒的本机控制器自测、当前版本/运行文件校验、同一部署锁、备份、排空、切换、就绪等待与恢复。CI包或预备镜像未到、基础镜像已变化、其他 commit/tree、依赖变化、报告失败/跳过或文件被修改时会明确拒绝；不静默把检查当作通过，也不转为需要所有者签发凭据。

服务器不会为 CI 运行包再归档/补取全部 Git blob，不重复 npm 编译和浏览器回归。后台镜像仍从实际当前基础镜像打包，未指定组件保持原样。运行包、CI run ID、摘要及所含回归报告可由仓库协作者在 Shared deployment safeguards 的 Actions 产物/日志中查看。首次接入需由管理员安装专用接收入口及 CI 专用密钥；不能把本地代码存在当作服务器已启用。

这一步只自动构建和传送产物，应用部署继续由开发者发起；监听 test/staging 的串行自动应用部署是后续独立步骤。耗时以实际回执为准，冷启动和任务排空不承诺固定一分钟。

## 测试站验证码视觉配置

管理员可在测试专用适配器 root 配置中登记 `captcha_vision`，只包含 `api_url=https://api.deepseek.com/v1/chat/completions` 与 `model=deepseek-flash`。该精确 ID 的图片输入能力须由既有账户的 `/v1/models` 查询确认；列表查询不证明识别效果或授权真实调用测试。

原公共 `update api,worker` 流程给选中的 API/worker 注入 `BB_CAPTCHA_VISION_API_URL`、`BB_CAPTCHA_VISION_MODEL`，并从当前固定 Compose 的 worker `DEEPSEEK_API_KEY` 复用 `BB_CAPTCHA_VISION_API_KEY`。不从 manifest 接受密钥或供应商地址，不修改出口、其他模型配置或正式环境。仍须有对应提交的 CI 产物，并走版本校验、锁、备份、排空、切换与健康检查；不能直接修改运行 Compose 或登记摘要绕过事务。

## 开发者和 AI 每次发布前

1. 从最新 `development/v1.0.3` 建独立开发分支，先 PR 到 `test/staging`，内测验收后原分支再 PR 到 `main`。常规正式候选从 main 固定，核验后同步 production 和标签。见[发版规范](../../docs/runbooks/release-versioning.md)。`test/staging` 是可重现的累积候选，不是生产分支。
2. 在干净的独立集成工作区 fetch 最新共享分支和 PR 的完整 head，通过三方 `git merge --no-ff` 集成。冲突逐段处理；不使用整份旧同名文件覆盖，不用 `checkout --theirs` 批量解决。再次合并最新共享 tip，经过检查后普通 push，**不允许 force-push**。受保护分支要求 PR 时，推独立集成分支并建面向该共享分支的 PR，检查通过后由合并队列/人员合并。
3. 读取服务器 `bb-test-deploy status` 或 `bb-prod-deploy status`，保留其完整版本和 `state_sha256`，按固定集成 commit/tree 构建并验证实际组件产物。候选 manifest 包含全部组件镜像 ID、各组件 source commit、全部仍在测/已发布 PR 和功能回归 ID；不以 PR 最新 head、可变镜像 tag 或遗留 `current-version.json` 代替实际版本。
4. 日常内测使用 `sudo /usr/local/bin/bb-test-deploy update`，手动清单入口保留兼容。正式仅已获该批授权的发布执行人可调用 `bb-prod-deploy`；新增入口不扩展正式权限。
5. 已有他人先部署时，旧候选会被 generation/state/runtime 校验拒绝。重新读取状态、合并、构建验证，不能改数字冒充新候选。部署成功、自测通过、用户验收、允许生产发布分别登记。

首次尚未有 `test/staging` 时，不直接从开发主线建空白测试站覆盖现有环境。先固定实际混合组件、重建累积源码、修复已知丢失功能、验证字节与行为，然后登记初始共享基线。2026-12-18 #2077 的历史仍在但功能退步，尤其不能作为“祖先关系已验证”的健康基线直接采纳。

## 事务与门禁

`gate.py deploy --policy <管理员配置> --manifest <候选>` 在服务器**同一把部署锁**内执行：

- 验证环境、完整当前状态摘要和发布序号；实时 snapshot 必须与登记的全部组件/config/schema 指纹一致。
- 从固定 BondBuddy origin 拉取环境指定分支；目标必须等于本次 fetched tip，tree 匹配，包含当前集成提交及新旧 PR 提交。常规正式候选分支是 `main`，已发布分支是 `production`，不能直接把整个内测分支晋升到正式。
- 管理员安装的 `preflight` 重新核对精确 commit/tree/manifest 的测试和产物证据，所有必需回归非空、全通过、无跳过/取消/TODO。已登记的 PR 和检查不能静默删除；更改/退休需要单独审核和管理员基线变更。
- 验证备份 SHA、异地读回及隔离恢复凭据；关闭相关接单并检查全部受影响任务/解析/队列租约及外部进程。超时或无法确认安全时拒绝切换。
- 持久化 pending 记录，复核运行版本未变化，调用受信 apply、health，再核对实际镜像/config/schema 与目标 manifest 完全一致，恢复接单，写 journal 和新版本。
- 失败只调用密封的上一版本恢复适配器；不自动恢复旧数据库。恢复不能验证时保留 pending、保持接单关闭，拒绝继续发布。进程中断使用 `recover`，不会把已经提交成功的事务误回滚，也不允许恢复覆盖更晚的登记。

Git 祖先与 PR 标签只是历史证据。后续正常提交仍可能把旧代码放回来，因此行为回归是独立的必需项。`/ready` 也不证明开始交互、扩展取证、上传转换和原稿选择功能保留。#2077 的合成 Chromium 测试已列入公共 workflow；其他已保留功能由对应环境的 required_checks 和适配器登记补齐，不能假称这些都已自动覆盖。

## Manifest 和初始状态格式

JSON 使用 `schema_version: "bondbuddy-shared-deploy-v1"`。

初始状态由管理员核对实际容器和代码后登记，字段为：

```json
{
  "schema_version": "bondbuddy-shared-deploy-v1",
  "environment": "test",
  "generation": 1,
  "integration_commit": "完整40位SHA",
  "integration_tree": "完整40位tree",
  "component_sources": {"web": "完整40位源码SHA", "api": "完整40位源码SHA"},
  "included_prs": {"2077": "已合入的完整PR head"},
  "required_checks": ["task-start-and-reservations", "retained-staging-features", "prospectus-quality"],
  "snapshot": {
    "components": {"web": "sha256:64位实际镜像ID", "api": "sha256:64位实际镜像ID"},
    "config_sha256": "64位实际生效配置摘要",
    "schema_sha256": "64位完整迁移清单摘要"
  }
}
```

候选保留 `schema_version/environment/included_prs/required_checks/component_sources/snapshot`，增加：`integration_ref`、`integration_commit`、`integration_tree`、`expected_generation`、`expected_state_sha256`。后两个取自 status；snapshot 是计划切换后的**全部**组件/config/schema。没变化的镜像不能改写 source；更新的组件必须从固定集成 commit 构建。真实状态含哪些组件就列全哪些，不能照抄上面的两个示意组件。

摘要统一使用 `gate.digest(value)`：JSON key 排序、ASCII 转义、无多余空白的 UTF-8 SHA256，不使用文件排版作为状态摘要。

## 管理员适配器契约

适配器代码及配置由管理员安装，调用方 manifest 不得指定命令、脚本、Compose 路径或任意 Docker 参数。每次通过 stdin 接收 JSON：`transaction_id`、`manifest_sha256`、`manifest`、`before`；恢复时另有 `operation: rollback`。stdout 只返回单个 JSON。stderr/输出不向普通调用方转发，以免泄露私有配置。超时/失败会阻断；不得用固定 `passed` 占位程序上线。全局锁已由引擎持有，适配器不得再次争用同一把锁；如保留角色锁，获取顺序固定为全局锁→角色锁，不能反向。

| Hook | 必须实际完成并返回 |
|---|---|
| snapshot | 实际运行的全组件不可变 image ID，生效配置 SHA、完整 schema/迁移清单 SHA；格式即 snapshot，不能只回显 manifest 或读取遗留标签 |
| preflight | 从精确候选运行/验证已有质量门禁与功能回归，核对镜像/产物字节来自该 tree；返回下述完整 receipt。构建及候选测试使用低权限隔离身份，不以 root 执行候选任意脚本 |
| backup | 实际备份并验证异地副本及隔离恢复；返回 status=passed、backup_sha256、off_host_verified=true、restore_verified=true |
| drain | 关闭新增工作入口，检查受影响的运行、排队、解析及外部执行；无法确认时失败。单次 active_runs=0 不足够 |
| apply | 只应用已声明组件/配置及审核迁移，保留其余运行设置；复用当前环境既有发布器，返回 status=passed |
| health | 验证 ready、相关 worker 与不收费的实际功能冒烟；恢复时检查旧运行版本。返回 status=passed |
| rollback | 先判断 DB/对象身份兼容，只恢复密封的上一组件/配置；不覆盖新业务数据。不能安全恢复则失败并保持接单关闭 |
| resume | 确认对应健康版本后恢复接单；返回 status=passed。必须幂等 |

preflight receipt 包含 `status: passed`、相同的 `integration_commit/integration_tree/manifest_sha256` 和 `checks` 数组。每项必须包含 `id/status/tests/passed/failed/skipped/cancelled/todo/evidence_sha256`；tests 为正整数，passed=tests，其余计数均0。JSON“通过”本身不是可信凭据，**受信适配器必须核对原始测试日志、产物及已有质量 receipt**，不能接受上传者自填通过。

真实 DeepSeek 不由此工具自动调用；质量证据缺失则失败。用户对本次模型范围/费用及生产批次的授权，仍走现有流程。不能为满足新门禁伪造通过、扩大旧授权或自动请求充值。

## 正式批次授权

生产还需管理员私有 approvals 目录中 `<manifest_sha256>.json`：

```json
{
  "status": "approved",
  "environment": "production",
  "manifest_sha256": "本批完整manifest摘要",
  "integration_commit": "本批已合main的固定SHA",
  "user_authorization_reference": "用户验收与本批上线明确授权的私有记录引用",
  "expires_at": "带时区的实际有效截止时间"
}
```

该文件由原有正式管理员根据真实授权制作，不能由候选自动生成，也不能提交私有授权材料到 Git。换 commit、产物、基线或 manifest 后旧授权不适用。该门禁是额外的批次核对，不替代原质量、用户验收和发布 chat 职责。

## 服务器接入与权限切换

1. 先测试再正式，均先只读盘点：实际组件/镜像、源码、迁移、私有配置摘要、运行任务和现用发布/回退路径。生产的多角色/多主机适配器须在**一个协调器和同一部署锁**下统筹；不能两台各有一份独立“当前版本”。跨机受信调用需安装对应事务核验，不用传一个可自填环境变量当授权。
2. 完成并测试当前环境全部真实适配器，复用既有备份、质量和角色发布安全机制。验证普通成功、候选过期、漏 PR、同文件行为回退、任务未排空、健康失败及 DB 不兼容恢复。没有这些适配器/证据，不启用正式入口。
3. 管理员安装 gate.py 到 `/opt/bondbuddy-deploy/`、固定 launcher 到 `/usr/local/bin/`，从 example 单独制作私有 policy；所有配置/状态/审批及父目录 root 管理、不可被部署账号替换。状态/日志600，私有目录700，程序755。`entry-policy.json` 是本机 policy 的独立 root 文件，不能是用户可改链接。
4. 在独立集成 PR 审核并初始化正确的 `test/staging`，为它和 `main` 开启禁止 force-push/删除、要求更新到最新 base 和必需 CI 检查。门禁文件采用 CODEOWNERS 审核时，先确认至少两位授权维护者及作者不能自审的安排，避免 owner 自己的 PR 无人能批。保留现有保护，不盲目替换。GitHub 设置必须回读确认；本 PR 不宣称规则已启用。
5. 先验证新入口及 SSH/只读状态日志可用，再按本次具体授权收紧日常部署账号 sudo；只保留固定 launcher，检查 docker/lxd/可写发布脚本等旁路。保留 owner 应急管理。当前无限 sudo 未收回时，不能声称技术上不可绕过。
6. 已接入服务器的旧 deploy.sh/deploy-role.sh/rollback.sh 看到固定 `/etc/bondbuddy-deploy/entry-policy.json` 后，只接受 gate 密封的对应 apply/rollback 事务；该检查没有环境变量开关。未接入的本地/历史环境保持兼容，但 AGENTS 要求停止手工共享发布、先接入，不能把兼容模式称为已受控。
7. 接入公共规则需要发布 PR 合入并让各工作区 fetch 最新 AGENTS；不会即时更新其他已运行 AI。没有明确授权，不自动给其他人或其他 chat 发消息。

## 本地验证

```text
python3 -m unittest discover -s deploy/shared -p 'test_*.py' -v
```

演练使用合成 hook、临时 Git 仓库及真实跨进程锁。它验证门禁自身的状态、拒绝及恢复行为，不代表云端适配器、真实模型质量、用户验收或生产接入已通过。公共 workflow 另用合成 HTTP 在真实 Chromium 保护 #2077 页面行为，无真实 worker/模型/积分调用。

## 单机内测适配器

`compose_adapter.py` 仅接受绑定到独立内测 origin 的 JSON Compose，明确拒绝正式环境。它读取实际容器及运行文件（含挂载覆盖）、完整 schema 与迁移清单；变更只允许准备清单中的镜像及对应 release SHA。恢复使用切换前的原始 Compose 字节，不恢复旧数据库。迁移与依赖变化需要独立审核，不能借普通发布隐式执行。

安装后的日常入口为：

```sh
sudo /usr/local/bin/bb-test-deploy status
sudo /usr/local/bin/bb-test-deploy prepare <test/staging完整SHA> web
sudo /usr/local/bin/bb-test-deploy deploy <prepare返回的manifest路径>
sudo /usr/local/bin/bb-test-deploy logs web
```

`prepare` 自行拉取共享分支并在同一锁内构建、封存候选，不接受开发者上传的镜像或通过凭据。`build_candidate.py` 只执行固定的 root 管理构建配方；候选脚本在无网络、无宿主挂载、无凭据、有限资源的临时容器内以 UID 65532 运行。依赖缓存由 Linux CI 产生，校验压缩包及 package-lock SHA。浏览器回归必须有足量实际成功结果，缺失/跳过/失败/重试异常均拒绝。

应用变更沿用既有、绑定精确 commit/tree 的质量凭据；凭据由原有受控发布者审核登记，普通部署账号不能自填。缺失时停止并报告，不自动调用模型。历史混合镜像按组件逐个重建核实，未核实的组件禁止替换；不能把前端字节一致冒充所有后端来源已归一。

`prepare <sha> none` 只用于管理员接入与基础设施验收，要求镜像、配置、schema、实际运行文件完全不变，仍执行真实备份/异地读回/隔离恢复、版本门禁和健康检查；它不签发新的应用或模型质量凭据，也不表示新业务已验收。`status` 同时返回实际快照及与登记是否一致，`logs` 仅允许指定应用组件最近100行。`recover` 只处理本门禁留下的密封 pending 事务。


## 独立内测迁移批次

镜像更新不隐式执行迁移。管理员先逐项审阅兼容性，在固定私有 `reviewed_migrations_directory` 下登记批次 JSON（root 管理、不可被部署账号替换）：`environment=test`、与内测相同的 `origin`、最新已合 `test/staging` 的完整 `commit`、`migrations` 文件名→SHA256、`backward_compatible=true` 和实际 `user_authorization_reference`。此文件不得包含凭据或任意命令。

公共入口 `bb-test-deploy migrate <batch-id>` 校验合并源码及逐文件字节，在无网络临时 PostgreSQL 中恢复当前内测数据库并试迁移，之后验证异地备份及隔离恢复、取得同一部署锁、关闭接单并排空；整批 SQL 与迁移记录使用同一事务提交。成功后仅将实际 schema 指纹登记为新基线，应用镜像和来源保持原样，再走常规 `update`。不得恢复旧库回退数据。若 SQL 失败且实际 schema 未变，恢复旧服务接单；无法核实则保留 pending 并保持接单关闭。

中断使用 `bb-test-deploy migrate-recover`：只承认完全匹配试迁移的 schema，或确认整批尚未生效；不重发 SQL、不自动恢复数据库。普通发布与迁移使用同一个 pending 文件及锁，互相阻断。仅内测 `merged-test` 可用，不扩展正式权限。

管理员可在私有适配器中登记 `environment_overrides`，目前仅接受已批准服务的 `BB_PDF_WORD_ENABLED` 为字符串 `0`/`1`。更新这些服务时，开关与镜像及完整配置摘要在同一发布事务落地；未选服务不改配置。不接受 OCR 开关、模型凭据或任意环境变量；真实模型调用另行授权。
