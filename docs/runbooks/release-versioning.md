# BondBuddy 开发与发版

| 长期分支 | 收什么代码 | 怎样更新 | 对应环境 |
| --- | --- | --- | --- |
| [test/staging](https://github.com/ITSophiaXu/BondBuddy/tree/test/staging) | 待验收功能 | 开发者通过 PR 三方合并，再自主部署 | 共享内测站 |
| [main](https://github.com/ITSophiaXu/BondBuddy/tree/main) | 验收通过的单项变更 | 原功能分支 PR，附内测证据，CI 和审阅均通过 | 无直接部署 |
| [production](https://github.com/ITSophiaXu/BondBuddy/tree/production) | 正式站已核验版本 | 指定发布负责人按授权快进，打不可变注释标签 | [正式站](https://bondbuddy.gululai.com) |

## 从开发到合并

1. `git fetch origin` 后从 `origin/main` 创建独立工作区和 `feat/<需求>` 或 `fix/<问题>`。每个分支只做一项。旧开发 PR 先对比文件、依赖与迁移，再移植和复测。保留历史，不批量改目标或关闭。
2. 本地自测后，向 `test/staging` 提 PR，使用 Create a merge commit。若冲突，从最新内测分支建一次性集成分支，三方合入功能提交并逐项解决，保持原功能分支干净。不能把其他人的待测功能带入正式候选。
3. 合并后开发者自行运行 `bb-test-deploy update`，再查 `bb-test-deploy status`。核对实际组件版本、部署序号、pending 为 false、运行状态与登记一致。按功能做正向、负向和已有功能回归。记录内测 PR、功能 SHA、实测组件、测试范围、验收人和结论。构建通过、合并、部署、验收分别记录。
4. 通过后从原功能分支向 `main` 提第二份 PR。审阅人核对上述证据及最终差异，CI 通过后合并。若功能提交变化，重新联测。禁止把整个内测分支反向合入主干。两边合并后再删除已无引用的临时分支。热修和正式发布后，用独立 PR 把差异对齐到共享内测，避免覆盖其他工作。

## 谁来审阅

- 主干实行 AI 初审后再由至少一名其他人员批准。提交者使用的 Codex 先审完整差异、测试、回归、受影响模块和未解决问题，将实际审阅范围、结论与完整 head SHA 写入 PR。代码变动须重审，未执行不得填通过。不要为此调用 DeepSeek。人工批准不能由 AI 评论代替。
- 诚信核查负责人是 GitHub @wemmaling。其他人提交涉及该模块的 PR，合入 main 前须由她审阅批准，该批准可计入一人要求。专属路径由 CODEOWNERS 管理。共享入口、计费、路由或通用文件如影响诚信核查，也须在 AI 初审中标明并交给她审阅。她本人提交时由其他合格审阅人批准，不得自批。已有部署门禁等路径沿用各自负责人。内测联测不增加人工审批。

若改动跨多个负责人范围，每个范围都须满足相应要求。变更路径以目标分支的 [.github/CODEOWNERS](../../.github/CODEOWNERS) 为准。GitHub 根据路径匹配，无法从通用文件名判定业务语义，审阅时同时检查共享文件。调整负责人先核对账号及写权限。不得让未运行的 AI 审阅显示为已通过。

## 正式发布清单

- 每周或按功能批次评估一次，选低峰期。兼容功能递增次版本并把修复位归零，缺陷修复递增修复位，重大不兼容变更递增主版本。预发布用 `-rc.N`。发版日历、CI、审阅、内测通过均不能代替用户验收和本批授权。
- 指定发布负责人从已测 `main` 冻结完整 SHA、tree、组件和迁移清单。对比 `production` 与候选，逐项确认验收、回归、无阻塞的 P0/P1。存量未验收改动先通过修正 PR 隔离并复测。检查 `git merge-base --is-ancestor origin/production <SHA>`。禁止直接使用可变分支头构建或整体晋升内测分支。
- 仅发布负责人在获授权后开正式审核 PR，方向为 `main → production`。锁定审阅的源提交，有新提交须重新确认。不要提前点击合并，不用 squash、rebase 或网页额外生成的合并提交冒充已构建版本。
- 按[部署门禁](../../deploy/shared/README.md)使用同一发布锁，保存当前组件与状态摘要，核对在途任务、备份、恢复演练、回滚和迁移兼容性，排空后切换。正式站优先用同一源码构建所有应用，逐一核对实际镜像 ID、运行文件、健康检查、关键功能及任务处理。不能写入真实客户材料、私有主机路径、凭据或完整状态到 Git。
- 正式站核验完成后，在同一发布窗口获取最新的私有 `bb-prod-deploy status`，对照准确批次和部署序号。执行下面的预览，确认后追加 `--publish`。远端 production 与新标签应同时指向已验证的提交，回读注释标签及组件来源，核对 PR 已合并或按实际快进结果归档。补齐 GitHub Release 和私有清单，记录前后版本、差异链接、验证与回滚条件。发布与 Git 写入跨系统，任何一步未完成均单独标识并暂停下一批。

```sh
git fetch origin --tags
python deploy/shared/record_production.py "$PREVIOUS" "$VERSION" "$VERIFIED_SHA" "$PRIVATE_STATUS"
git log --oneline "$PREVIOUS..$VERSION"
git diff --stat "$PREVIOUS" "$VERSION"
```

工具只归档版本，不部署。它验证输入状态与 Git，不能替代发布负责人现场核对状态时效、授权和验收。只允许快进，使用预期旧值防止并发覆盖。拒绝重用标签、状态漂移、未决部署、来源不明或不完整的组件。遇到推送失败，先回读远端和实际运行版本，禁止盲目重试、强推、删除或改写标签。若仍有组件沿用其他提交，在标签说明、Release 和清单明确逐个来源，保留相应源码标签并单独比较。

## 紧急热修与回滚

从当前 `production` 开 `hotfix/<短名称>`，只做目标修复，使用字母数字、下划线和短横线。原提交先经内测 PR、定向验证和审阅。管理员仅对本批把正式策略的 integration_ref 固定到该热修分支，沿用完整生产批准、回归和锁。禁止夹带主干或其他合并。正式版本归档时追加 `--hotfix`，完成后恢复 main 策略，立即回合主干和内测。回滚优先保障线上安全，核对旧镜像、配置、数据库兼容性，在锁内执行。把回退内容形成向前的新提交，重验、发新补丁标签。不得把旧镜像误标为新源码或用旧库覆盖新数据。

## 首次切换与历史查询

2026-12-20 从原开发提交 `f3c705269` 建立 main。旧 develop、development/*、master、release/* 仅供历史追溯。迁移期间既有 PR 逐项处理。旧部署工具及策略须由指定负责人在首次发布前配套升级、演练并核实，不得只改策略绕过旧检查。

基线 [v2.4.1](https://github.com/ITSophiaXu/BondBuddy/releases/tag/v2.4.1) 的 web、api、ops 对应 `4d790eb5`，worker、worker-parse、worker-review 用 `35efa02d`。这次遗留的双源码版本需同时查 [主站差异](https://github.com/ITSophiaXu/BondBuddy/compare/v2.4.0...v2.4.1) 和 [Worker 差异](https://github.com/ITSophiaXu/BondBuddy/compare/v2.4.0-worker-compat...v2.4.1-worker-compat)。分支头只标识主站源码，六组件以实机和私有清单为准。下一批先核对兼容差异再统一来源。
