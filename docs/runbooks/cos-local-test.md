# COS 本地测试（开发 PR #1775）

本流程在独立 PostgreSQL 和私有 COS **测试桶**上运行 BondBuddy Web、API、worker 与上传确认消费者。材料字节真实写入 COS；解析和生成效果不因本流程自动获得验收。不要连接生产数据库、正式桶或生产 Azure Blob。

## 准备

- Node.js 22、Docker Desktop、项目依赖（仓库根目录执行 `npm ci`）。
- 北京 `ap-beijing` 的两个私有、未启用版本控制的测试桶：`bb-cos-migration-app-test-<APPID>` 和 `bb-cos-migration-backup-test-<APPID>`。不要复用正式桶。
- 只限上述测试桶的 COS 子用户凭据。通过本机私密环境注入 `BB_COS_SECRET_ID`、`BB_COS_SECRET_KEY`，不要写进仓库、终端历史、PR 或日志。CAM 策略须按官方映射与目标身份实际调用核验；现有成功记录只适用于已测试的身份和两个桶。
- 空闲的本地端口 `3028`、`5198`、`55432`。

## 启动（PowerShell，仓库根目录）

```powershell
docker run --rm -d --name bb-cos-local --label com.bondbuddy.cos-local=1 `
  -e POSTGRES_USER=bb_cos_it -e POSTGRES_PASSWORD=synthetic-local-only `
  -e POSTGRES_DB=bb_cos_it -p 127.0.0.1:55432:5432 postgres:16-alpine
for ($i=0; $i -lt 30; $i++) {
  docker exec bb-cos-local pg_isready -U bb_cos_it -d bb_cos_it *> $null
  if ($LASTEXITCODE -eq 0) { break }
  Start-Sleep -Seconds 1
}
if ($LASTEXITCODE -ne 0) { throw 'Local PostgreSQL did not become ready' }

$env:BB_TEST_DATABASE_URL='postgresql://bb_cos_it:synthetic-local-only@127.0.0.1:55432/bb_cos_it'
$env:DATABASE_URL=$env:BB_TEST_DATABASE_URL
node db/migrate.mjs

$env:BB_STORAGE_PROVIDER='cos'
$env:AZURE_STORAGE_CONNECTION_STRING=''
$env:BB_DIRECT_BLOB_UPLOADS='0'
$env:BB_COS_LIVE_TEST_ACK='isolated-test-bucket'
$env:BB_COS_REGION='ap-beijing'
$env:BB_COS_BUCKET='bb-cos-migration-app-test-<APPID>'
$env:BB_COS_BACKUP_BUCKET='bb-cos-migration-backup-test-<APPID>'
# 从本机私密来源向当前进程注入 BB_COS_SECRET_ID / BB_COS_SECRET_KEY。

npm run build --workspace @bondbuddy/api
npm run build --workspace @bondbuddy/worker
npm run build --workspace @bondbuddy/web
node --test --test-concurrency=1 apps/api/dist/cos-material-flow.live.test.js apps/worker/dist/cos-material-parse.live.test.js
node scripts/cos-local-preview.mjs
```

最后一条命令保持运行，准备好后打印本地地址和**仅供这份数据库使用**的合成账号。打开 `http://127.0.0.1:5198`，登录、创建项目并上传合成 DOCX；刷新后确认材料仍显示为服务器已保存。测试会写入真实 COS 测试桶；请在测试结束后核对并清理自己创建的对象。自动化的两个 live 测试使用随机前缀并在结束时清理。

## 停止与边界

在运行预览的终端按 `Ctrl+C`，再执行 `docker rm -f bb-cos-local`。端口、桶名或数据库名不符合脚本的隔离约束时，预览会拒绝启动。上述预览流程本身只验证 COS 模式的上传、读取、隔离与 worker 合成解析切片。2026-11-29 已在含 PR #1770 的独立组合分支完成真实模型和 COS 的完整任务技术链路，结果见 [无迁移切换交接](cos-cutover-no-migration.md)；本批不迁移生产 Azure 历史对象。

## 完整生成任务的 COS 对账

上述预览只启动 `parse` worker，API 未开启 `BB_RUN_RUNTIME_ENABLED`，所以页面会显示执行能力未就绪。做真实募集书 E2E 时，先在**同一个隔离数据库和 COS 测试桶**启动已通过真实模型/文件沙箱探针的 Linux `update` worker，确认心跳与 `BB_WORKER_RUN_KINDS=update`，再以 `BB_RUN_RUNTIME_ENABLED=1` 重启本地 API。不能只打开 API 开关而没有 worker；也不要启用付费模式却不配置价格。

任务成功后，在上述同一套私密环境变量下运行只读对账：

```powershell
node scripts/cos-verify-local-run.mjs <run-id>
```

脚本只允许本地 `bb_cos_it` 数据库、北京 COS 测试桶和明确的 `BB_COS_LIVE_TEST_ACK=isolated-test-bucket`。它按任务锁定的材料版本逐一读回 COS 对象并核对 SHA-256，再核对两份可交付 Word 的质量状态、读回证据、字节数和哈希。此项证明存储与交付一致性；Word 内容质量及用户在网页下载的实际体验仍须另行验收。
