# M1 worker boundaries

Free source-preflight parse/OCR attempts record measured document/page quantity and
processing time in the parse job checkpoint and one transactional
`platform.processing_cost` outbox event per `(job_id, stage, attempt)`. OCR pages
that could not be measured after a failed subprocess remain `null`; price remains
`unknown`, and these events never reserve or deduct user credits.

## File Authoring 运行工作区

`[Phase 1/4]` 只改模型尝试的文件组织：原先每次尝试各自下载原件、写知识、建索引，修复轮和续跑再重复一遍；
现在同一租约只准备一次，各尝试只读共享，宿主专用文件不进入模型可读的目录。

当前目录（`<work_root>/file-authoring/runs/run-*/`，租约内首次使用时创建，租约结束时删除）：

新建工作区的目录名为 `run-<真实 Run ID>-<6位随机后缀>`，可直接关联数据库 Run。
随机后缀仍由 `mkdtemp` 创建，确保同一个 Run 的不同租约不复用物理工作区。
容量统计和遗留回收兼容旧的 `run-<6位随机值>`；已有目录不改名。

| 路径 | 内容 | 模型权限 |
| --- | --- | --- |
| `shared/materials`、`shared/knowledge`、`shared/data` | 原件、知识、直编索引，每租约准备一次 | 只读 |
| `host/` | 锁定输入、直编财务清单 | 不可见 |
| `tasks/<任务>/attempt-*/` | 单次尝试的 cwd；其中 `materials/`、`knowledge/`、`data/` 是指向 `shared/` 的目录链接 | 仅 `scratch/`、`output/` 可写 |

提示词和工具继续使用 `materials/m0.docx` 等相对路径，不需要路径映射。
新 File Authoring 任务保留知识文件的原名及仓库相对目录，例如
`knowledge/exchange-bonds/drafts/sse-private/README.md`，不再编号为 `k0.md`。
非 Markdown 源生成的知识正文保留源路径并追加 `.md`，放在 `knowledge/` 下。
正文及 SHA256 仍取自锁定输入，不会补入链接指向的其他知识文件；
已有修复或续跑保留其输入快照中的旧编号路径，正在运行及已保留的目录不改名。
设计、安全约束和容量参数见 [File Authoring 工作区](../../docs/architecture/file-authoring-workspace.md)。

`[Phase 2/4]` 整篇和定向修复通过同一任务调度入口运行。任务声明指令、工具、候选文件和校验规则；
Runtime 管理工作区、模型调用、恢复和回读，`word_delivery` 保留最终验收权。
见[四阶段总纲](../../docs/architecture/file-authoring-roadmap.md)和[统一 Agent Task Runtime（含合成 E2E）](../../docs/architecture/file-authoring-task-runtime.md)。

### [Phase 3/4 + 4/4] 章节拆分、并行执行与合并

`BB_PROSPECTUS_ENGINE` 未设置时为 `whole`，仅另接受 `multi-chapter`。有 `update_direct` 槽位的 Worker 在 `input_lock` 锁定符合条件的新任务，恢复不重新选引擎。
正式生成和交付路由复用 [`chapterAcceptanceStages`](src/file-authoring-chapters.ts)：同一 Run 至多四章并行，共享只读输入，逐章独立计量，原序合并。
留出 15 分钟合并与交付预算；未决调用不得自动重发，缺章或冲突不回退为整篇或原文成功。模式回切只对未锁定的新任务生效。
见[四阶段总纲](../../docs/architecture/file-authoring-roadmap.md)、[章节专题](../../docs/architecture/file-authoring-chapters.md)和[并行执行与验收](../../docs/architecture/file-authoring-parallel.md)。

### 本地测试保留工作区

仅测试环境支持显式设置 worker 环境变量：

```text
NODE_ENV=test
BB_TEST_KEEP_AUTHORING_WORKSPACE=1
```

未设置、空值或 `0` 保持原来的自动清理；`1` 必须同时设置 `NODE_ENV=test`，
其他值或非测试环境启用会抛出 `AUTHORING_WORKSPACE_CONFIG_INVALID`。
开关在租约工作区创建时读取，保留该 Run 的共享输入、宿主文件和各次 Attempt（含失败、取消时已写入的内容），
不改变沙箱读写权限；Adapter 私有的 `home/`、`codex-home/` 和认证链接仍按原逻辑删除。
结束时输出 `authoring_workspace_retained_for_test` 日志及真实目录路径，并正常释放锁。

保留目录不改名，确保其中指向共享输入的绝对链接仍有效。
`.owner.lock` 中的 `retained_for_test` 标记使后续孤儿回收跳过该目录，即使之后关闭开关；
目录仍占用磁盘及工作区容量配额。检查完成后须确认任务已结束，再手动删除日志指出的那个 Run 目录，
不要删除整个工作区卷。保留内容包含客户材料，只在受控本地环境查看，不公开或提交到 Git。
该开关不能恢复此前已经清理的目录；源码修改也不会自动更新已经构建的测试镜像。

## Running the tests

`npm test -w @bondbuddy/worker` builds and runs every `dist/*.test.js` with the
default parallel `node --test` (one process per file). Database-bound suites
skip unless a migrated PostgreSQL 16 database is configured. Point
`BB_TEST_DATABASE_URL` at a disposable, fully migrated database; it is used
**only as a template** and must not contain pre-existing run/job rows. Each test file clones it (`CREATE DATABASE … TEMPLATE`,
see `src/test-database.ts`) and drops the clone with `WITH (FORCE)` when the file
ends. Suites that assert global outbox/job counts or install `bb_outbox`
triggers therefore cannot race each other. Requirements: the role needs
`CREATEDB`, the server must expose the `postgres` maintenance database, and
nothing else may hold a session on the template. Don't run the API or migrations against it
while the tests run. Suite-specific variables (`FACT_DECISION_TEST_DATABASE_URL`,
`BB_TEST_CODEX_DATABASE_URL`, …) still work and override the template for that
suite. Azurite suites also need `BB_TEST_AZURITE_CONNECTION_STRING`.

```sh
createdb bb_worker_template && DATABASE_URL=postgresql://…/bb_worker_template npm run migrate:api
BB_TEST_DATABASE_URL=postgresql://…/bb_worker_template \
BB_TEST_AZURITE_CONNECTION_STRING=UseDevelopmentStorage=true npm test -w @bondbuddy/worker
```

### The template must be empty

The template is a schema donor, not a shared test database. Its rows are copied
into every clone, and the real run/parse claim loops select globally queued jobs,
so a template that still holds rows (for example a database also used for local
development or for another suite) leaks foreign runs into every clone. Global
claim then returns a job for the wrong run: `runPipelineOnce` reports `idle`
because `claim` paused a stale test run, a freshly submitted run stays `queued`,
or `run-runtime` fails its first `active() === 0` check. These look like code
regressions but are environment setup failures; the fix is a fresh template, not
a code change. Do not run the API, migrations or other suites against it once it
is migrated.

```sh
createdb bb_worker_template
DATABASE_URL=postgresql://…/bb_worker_template npm run migrate:api
psql postgresql://…/bb_worker_template -c 'SELECT count(*) FROM bb_runs'   # must be 0
BB_TEST_DATABASE_URL=postgresql://…/bb_worker_template \
BB_TEST_AZURITE_CONNECTION_STRING=UseDevelopmentStorage=true \
node --test --test-concurrency=1 \
  apps/worker/dist/test-channel-runtime.test.js \
  apps/worker/dist/run-runtime.test.js \
  apps/worker/dist/runtime-parse-slots.test.js
```

`test-channel-runtime` and `run-runtime` read `BB_TEST_CHANNEL_DATABASE_URL` and
`BB_TEST_RUNTIME_DATABASE_URL` respectively, and `runtime-parse-slots` reads
`BB_TEST_RUNTIME_DATABASE_URL`, but each falls back to `BB_TEST_DATABASE_URL`
when its suite-specific variable is unset. Pointing that shared variable at a
dirty database therefore affects all three.

The #76 authorized PostgreSQL regression is separately opt-in. It reads only
the four `historical` DOCX paths and one manifest-registered financial file per
case, checks byte counts and SHA-256, then uses the Python parser, durable parse
job, profile repository, and API-owned difficulty repository against a cloned
database. Set `BB_RUN_AUTHORIZED_SAMPLE_PG_E2E=1`, `BB_TEST_DATABASE_URL` (or
`AUTHORIZED_SAMPLE_PG_TEST_DATABASE_URL`), and optionally `BB_PYTHON` when the
repository `.venv` is not available. The registered historical documents are
DOCX, so this regression records the platform-paid native parse event; it does
not exercise scan OCR or establish OCR accuracy or professional acceptance.

```sh
npm run build
BB_RUN_AUTHORIZED_SAMPLE_PG_E2E=1 \
BB_TEST_DATABASE_URL=postgresql://…/bb_worker_template \
BB_PYTHON=/path/to/python \
node --test apps/worker/dist/authorized-sample-pg-e2e.test.js
```

The #13 authorized upload-to-parse regression exercises one registered
`rq-202506-01` DOCX through the public Fastify upload routes, Azurite private
storage, the durable PostgreSQL parse job, the real Python parser, and an
independent OOXML check for registered p[4], p[65], and p[249] (table 2, row 28,
cell 3). It checks complete contiguous evidence ordinals, manifest size/SHA,
and owner-only job visibility. It does not establish deployment or
preproduction readiness, professional acceptance, or OCR behavior. Use a
disposable migrated PostgreSQL 16 template and disposable Azurite instance:

```sh
npm run build
BB_RUN_AUTHORIZED_RQ_UPLOAD_PARSE=1 \
BB_TEST_DATABASE_URL=postgresql://…/bb_worker_template \
BB_TEST_AZURITE_CONNECTION_STRING='UseDevelopmentStorage=true' \
BB_PYTHON=/path/to/python \
node --test apps/worker/dist/authorized-rq202506-upload-parse.integration.test.js
```

The separately opt-in #13 `authorized-qx-mixed-pdf-upload-parse.integration.test.ts`
is a fail-closed public-upload regression for registered `qx-202606-02`. The
preflight observes 74 interactive `/Sig` widget annotations and rejects the
bytes with `MATERIAL_FORMAT_UNSUPPORTED`; this test confirms a repeated PUT
cannot bypass inspection, foreign project/upload access is hidden, and rejected
bytes create neither a private Blob, material revision, nor durable parse job.
Structural inspection found no JavaScript, active annotation actions, or file
attachments, but this test does not cryptographically validate the PDF's
signatures. The separately opt-in
`authorized-qx-mixed-pdf-parser.integration.test.ts` remains the direct-parser
evidence for 74 pages, 2,283 native records, `needs_confirmation`, the scanned
page 3 gap and a native bbox source check; OCR is not run. These local regressions
are not a preproduction job replay, OCR accuracy result or professional
acceptance. Use disposable migrated PostgreSQL 16 and Azurite:

```sh
npm run build
BB_RUN_AUTHORIZED_QX_UPLOAD_PARSE=1 \
BB_TEST_DATABASE_URL=postgresql://…/bb_worker_template \
BB_TEST_AZURITE_CONNECTION_STRING='UseDevelopmentStorage=true' \
BB_PYTHON=/path/to/python \
node --test apps/worker/dist/authorized-qx-mixed-pdf-upload-parse.integration.test.js
```

The separately opt-in #13 `authorized-qx04-public-upload-parse.integration.test.ts`
checks registered `qx-202606-04` (`interimFinancial`) through the normal Fastify
upload/preflight path, Azurite private Blob, PostgreSQL 16 durable parse job,
real Python parser and persisted parse snapshot/evidence. It pins the manifest
size/SHA, parsed status and current 446-record output; identical PUT/completion
retries must reuse the same material/job, a native PDF bbox is independently
recovered from the original page, and foreign material/job reads return 404.
The PDF has native text; OCR is not invoked. This is local engineering evidence,
not preproduction replay or professional/financial acceptance. Use disposable
migrated PostgreSQL 16 and Azurite:

```sh
npm run build
BB_RUN_AUTHORIZED_QX04_UPLOAD_PARSE=1 \
BB_TEST_DATABASE_URL=postgresql://…/bb_worker_template \
BB_TEST_AZURITE_CONNECTION_STRING='UseDevelopmentStorage=true' \
BB_PYTHON=/path/to/python \
node --test apps/worker/dist/authorized-qx04-public-upload-parse.integration.test.js
```

The separately opt-in #13 `authorized-rq202509-xlsx-upload-parse.integration.test.ts`
checks registered `rq-202509-02` through the public Fastify start/PUT/complete
routes, private Azurite Blob, PostgreSQL 16 durable parse job, real Python XLSX
parser and persisted snapshot/evidence. It verifies manifest size/SHA, 22,014
contiguous evidence records, 3,821 cached formula result records remaining
unverified with `needs_confirmation`, separately counts formulas whose cache is
actually missing, and independently checks the registered B3 source anchor with
openpyxl. Identical PUT/completion retries reuse one material and parse job;
foreign project/material/job reads return 404. This is local engineering
evidence, not professional/financial acceptance. Use disposable migrated
PostgreSQL 16 and Azurite:

```sh
npm run build
BB_RUN_AUTHORIZED_RQ202509_XLSX_UPLOAD_PARSE=1 \
BB_TEST_DATABASE_URL=postgresql://…/bb_worker_template \
BB_TEST_AZURITE_CONNECTION_STRING='UseDevelopmentStorage=true' \
BB_PYTHON=/path/to/python \
node --test apps/worker/dist/authorized-rq202509-xlsx-upload-parse.integration.test.js
```

#31 的内部历史稿修改计划、锁定材料/事实读取入口、#34 消费约定及未完成验收项见 [HISTORICAL-UPDATE-HANDOFF.md](HISTORICAL-UPDATE-HANDOFF.md)。本切片不开放生产任务或生成 Word 成功成果。

`historical-native-recognition.ts` is a conservative #76 native-text
recognition seam. Given a trusted, immutable parser response and explicit
profile version, it derives source market/offering and evidenced financial
periods in the existing `@bondbuddy/contracts` Recognition shape. It requires
two distinct source passages in different sections/pages for market and
offering, keeps ambiguous or conflicting values pending, and never uses a
filename, cover/issuance date or rule citation as a financial cutoff. Its
provenance includes both the recognition and parser versions. OCR/model
assistance, API/UI, free-precheck cost logging and authorized real-material
acceptance remain #76 work.

`historical-material-precheck.ts` composes the authorized historical-role
parser, #13 parse-snapshot persistence and native recognition append. The
recognition write checks every cited field/period anchor against evidence rows
from the exact owner, project, material version and parser snapshot; period
extractor versions must also match the snapshot parser version and evidence
rows. Mixed-version snapshots fail closed. Non-empty correction
references are checked against the same material version and source parser
snapshot, while remaining `user_asserted` and `needs_confirmation`. Recognition
retries deduplicate by the trusted native-recognition/parser version, and the
composition reuses a profile only when its deployment parser version and parse
options match the stored snapshot. Failed parser snapshots with zero anchors
remain failed. Parser failure, OCR gaps and ambiguous native evidence remain
non-ready. The separate `recognizePersistedHistoricalOcr` path reads only the
latest private OCR review for the active owner/project/material version. It
retains OCR record IDs as anchors and binds `extractor_version` to both the
immutable OCR snapshot ID and result SHA-256. Before append, the repository
rereads and hash-checks that exact snapshot inside a transaction, verifies each
reference and recomputes recognition to reject caller-supplied values.
OCR-derived fields and periods always remain `needs_confirmation`; OCR user
corrections stay `user_asserted` in their own append-only records and are not
treated as recognized source facts. OCR profile corrections likewise append
as `user_asserted` and cannot make the profile ready. This is still an internal
function, not an upload-triggered job: it does not dispatch OCR, record
platform precheck cost or expose the source-profile API. A stored upload role
is not independent proof that a document belongs to this issuer; that still
needs evidence review.

`historical-profile-repository.ts` is the internal append-only #76 storage
seam. Migration `0013_m1_historical_profiles.sql` binds snapshots to an
owner/project/historical material version. Recognition retries are idempotent
by request and by native parser version; changed results for the same parser
version fail closed. Corrections append a new version with actor, reason and
evidence references, and an outbox event commits in the same transaction.
Existing market/offering callers remain valid; callers can omit either source
field and may instead provide a full replacement `reporting_periods` list with
per-period evidence references. Native-text references are checked against
the exact owner's original material-version/parser snapshot; OCR references
are checked against the hash-verified OCR result bound in provenance. A period correction
also replaces the derived latest cutoff, taking the maximum valid period end
only; corrected periods and cutoff remain `user_asserted` with uncertainty even
when anchors exist, and the profile remains `needs_confirmation`. Same-request
replay, stale profile versions and late-recognition protection remain in force.
No API route or UI is included; upload-triggered job activation, OCR/cost
logging and authorized real-material acceptance remain open.

`material-parser.ts` adds an internal #13 bridge from an owner/project-scoped,
immutable material version to the versioned Python parser. It verifies private
Blob bytes against the database size and SHA-256, stages them with restricted
permissions, rejects unsupported media and mismatched parser output, and removes
staged bytes even on failure. It is not a public upload/parse endpoint. Its
owner and material IDs must come from a trusted job context, not an HTTP body.
The bridge alone does not queue uploaded materials. The separate evidence
repository below persists parsed records; scanned images and PDF OCR remain
#14 work.

`no-history-word-bridge.ts` is a guarded #33 seam to the existing deterministic
`bondbuddy_no_history_word` renderer. It accepts only the versioned
`no-history-manuscript-draft-v1` model shape and a separately supplied target
fact-ID set derived from a trusted, same-run facts snapshot; IDs present only in
model JSON cannot authorize themselves. The renderer runs with stdin JSON in a
private `0700` temporary directory, bounded output buffers and a timeout. The
bridge reads only its fixed output name, verifies the strict summary schema,
writer version, counts, size, DOCX signature and SHA-256, then removes the
staging directory. It returns bytes and metadata pinned to the active run's
owner/project/input revision/hash, while explicitly recording that factual
correctness and delivery checks are still false. It is not installed in the
runtime pipeline and does not promote an artifact or mark a run successful.

The parser response validator now rejects malformed version/status fields,
duplicate evidence IDs, unlocatable or wrong-media anchors, fabricated DOCX
pages, out-of-range PDF pages, and incomplete warnings or uncertainty. The
bridge checks raw results for private Blob/staging references before schema
validation so a leak remains a distinct fail-closed error. Synthetic boundary
tests and a real Python subprocess contract test cover this seam; they do not
replace authorized customer-material acceptance for #13.

`parse-evidence-repository.ts` adds an internal #13 persistence seam. It
revalidates the parser response, rechecks the active owner/project/material
version and SHA inside the transaction, and stores response metadata plus
bounded per-record quote/locator/uncertainty rows. Immutable snapshots dedupe
by owner/project/material/version/parser version; request aliases with changed
options or changed parser output fail closed. Snapshot/evidence/request alias
and outbox event commit atomically. Reads require the exact owner, project,
material version and snapshot ID, and hide soft-deleted material. The
`parseAndPersistAuthorizedMaterial` composition still is not attached to an
upload queue or production job. PostgreSQL 16 integration uses synthetic
fixtures in an outer transaction and rolls them back. Migration 0014 was tested
after current `develop` migrations 0001–0010 and 0012–0013; after PR #116 adds
0011, repeat fresh and existing-upgrade migration validation.

`parse-cache.ts` is an internal #15 cache repository seam, not a production
processor or HTTP endpoint. Its caller must supply an owner ID from an
authenticated, trusted job and a material version already authorized for that
owner. The module never accepts client-supplied ownership as authorization.

Only complete `parsed` or `needs_confirmation` parser responses are cacheable.
Limited-page parses are rejected because `max_pages` is not part of the cache
identity. Lookups require the same owner, file SHA-256, parser version, OCR
version, and basis-correction version. A cache hit verifies the private Blob
length/hash and source response, then rebinds request and material IDs to the
current authorized material before returning it. A missing or corrupt Blob is
an error, not a successful miss. Staging paths are never stored.

The authorized material bridge optionally composes this cache after it checks
the current owned material metadata and private bytes. The production worker
runtime now installs that composition for parse jobs using its private Azure
Blob container and PostgreSQL pool. Cache Blob keys use a hashed owner
namespace, and lookups also require the exact owner in `bb_parse_cache`. A
same-owner, same-content parse can skip the Python subprocess when the
filename, project or material ID changes; a hit is rebound to the new request.
The parser identity comes from the shared `documentParserVersion()` setting
used by parse jobs (`BB_DOCUMENT_PARSER_VERSION`, with its shared code
default). Parse-enabled runtime startup requires `BB_PARSE_CACHE_OCR_VERSION`
and `BB_PARSE_CACHE_BASIS_VERSION`. The deployment template starts with
`bondbuddy-ocr-1.0.1` (the current v1 OCR processor version) and
`evidence-basis-v1`; bump these for OCR engine/language-data or evidence-basis
logic changes. These versions are required because those components currently
have no shared version configuration contract. Cache reads are bounded to the
parser's 64 MiB output limit. Cache failures are fail-closed rather than
treated as misses. Failed and page-limited parses are not cached. Synthetic bridge
tests cover same-account rename reuse, account isolation and corruption; when
`MATERIAL_CACHE_TEST_DATABASE_URL` points to a disposable migrated PostgreSQL
16 database and `.venv` is installed, a test also runs the actual Python
subprocess against synthetic material. Its Blob adapter remains in-memory.
An additional real-material regression is opt-in with
`BB_RUN_AUTHORIZED_SAMPLE_TESTS=1`. It reads the `rq-202509-01` historical DOCX
from the authorized sample manifest, verifies its declared byte count and
SHA-256, then exercises the actual Python subprocess and same-owner renamed
cache hit plus cross-owner isolation using in-memory cache repository/Blob
adapters. This is parser/cache regression evidence only; extracted text is not
logged and the test does not assert industry acceptance. The test also needs
the repository `.venv`.

Blob insertion precedes the idempotent database insert. A concurrent loser
removes only its own object after a conflict. If an insert fails ambiguously,
the worker checks whether its object key was committed before deleting; if the
database check itself is unavailable, the private object is left for
storage-lifecycle cleanup rather than risking deletion of a referenced cache.
`fact-repository.ts` is another internal #15 seam. It stores each fact source
as a separate immutable candidate, with an exact account/entity/scope/period/
currency/unit/basis/version key. Inserts require a material version in the
trusted owner/project scope whose SHA-256 matches the cited evidence; listing
is owner/project-scoped. Template and reference sources cannot become issuer
facts. Source-anchor review metadata and OCR uncertainty remain explicit.
The existing migration has no dedicated confidence column, so candidate
confidence is round-tripped in the per-anchor evidence JSON; a future schema
change should make it first-class before adding generic fact queries.

`fact-decision-repository.ts` is an internal append-only #15 conflict audit
seam. A trusted actor can record a versioned choice of an exact owner/project/
fact-key candidate or leave the group unresolved; the candidates and their
source statuses remain unchanged. Same-request retries return the same
decision, while a decision and its outbox event commit or roll back together.
Migration `0012_m1_fact_decisions.sql` rejects decision edits and freezes a
candidate once selected. A decision is not audit verification or permission to
generate; no public fact-resolution API or production processor uses it yet.
Its live PostgreSQL test uses synthetic candidates and a disposable database.

`credit-facility-supplement-repository.ts` remains as a worker compatibility
re-export of the API-owned #15 repository implementation; there is one storage
implementation. The API validates and preserves opaque source labels and
statement dates, including incomplete values needing confirmation, and records
only `user_asserted`, `needs_confirmation`, or `conflicted`; arithmetic
agreement is never verified or manuscript-ready. Source labels are not
independent authorization or evidence anchors. The owner-scoped API, exact
version reads, idempotent append, immutable predecessor chain and atomic outbox
are documented in `apps/api/README.md`; migration 0050 adds version ancestry
while retaining 0015 rows at version 1. PostgreSQL 16 API regression:
`CREDIT_FACILITY_SUPPLEMENT_API_TEST_DATABASE_URL` must point at a disposable,
fully migrated template; it verifies owner/project denial, replay/conflict,
revisions, pending/conflicted values, outbox and immutability. This slice does
not persist #18 conversation messages or pin these records into input revisions.

The fact repository has an optional live PostgreSQL 16 test. After applying
the repository migrations to a disposable database, set
`FACT_REPOSITORY_TEST_DATABASE_URL` when running the worker tests. Fixtures are
synthetic and rolled back. The current worker entry point still has no
production parse/fact processor, and #14 OCR plus authorized sample validation
remain outside this slice; it does not establish #15 acceptance.

`rq-q3-formula-candidate-extractor.ts` is an exact-hash #15 mapper for the
authorized `rq-202509-02` interim XLSX. It keeps the eight allowlisted
current-period formula cells as `external` `needs_confirmation` candidates with
mandatory `FORMULA_CACHE_VALUE_UNVERIFIED` and `FORMULA_SOURCE_CHAIN_UNVERIFIED`,
marks the two revenue cells as depending on an unauthorized external workbook,
and never promotes a cached value or external estimate to audited/verified. A
formula whose cache is genuinely absent, a statement title that conflicts on
consolidated vs parent scope, or an unrecognized parser version fails closed to
`needs_review` with a distinct reason code instead of a candidate.
`rq-q3-formula-fact-candidate.pg.integration.test.ts` is a synthetic
PostgreSQL 16 regression for the trusted producer: it persists eight
candidates, replays idempotently, blocks a foreign owner, fails the uncached
cell closed, and rejects a changed parser version. It needs only
`BB_TEST_DATABASE_URL` (no Azurite or authorized sample).

`rule-pack-release-ledger.ts` is an internal #19 persistence seam with an
append-only, hash-bound event history for test-channel release, withdrawal and
rollback. It only calls the domain publication gate with `channel: test`; it
cannot publish or select a production capability. Reviewer IDs and sample
classification remain untrusted fixture metadata until a trusted operator and
professional reviewer identity boundary is connected. Rollback binds to an
older event for the same pack and rechecks pack/source effective dates at the
rollback timestamp. Migration `0018_m1_rule_pack_release_ledger.sql` stores
each snapshot and its outbox event in one transaction. The optional live
PostgreSQL 16 test uses synthetic bundles and rolls its outer transaction back;
set `RULE_PACK_LEDGER_TEST_DATABASE_URL` after applying migrations.

Build dependencies first, then run `npm test -w @bondbuddy/worker` from the
repository root.

## #16 contained Codex adapter

`src/codex-adapter.ts` runs `codex exec --json` per attempt with an isolated `CODEX_HOME`, an empty cwd, a read-only sandbox and tool features disabled. It fails closed on any tool item (see `docs/M1-TECH-ARCHITECTURE.md`). It is not installed in `runOnce`. Unit tests replay the synthetic JSONL fixtures in `test-fixtures/codex/` through a fake `codex`. The durable test `codex-durable.test.ts` claims jobs globally, so it needs its own fresh, migrated database: `BB_TEST_CODEX_DATABASE_URL=... BB_TEST_AZURITE_CONNECTION_STRING=... npm test -w @bondbuddy/worker`.

Operator probe for the authorized host (in-memory journal, synthetic prompts only; prints the redacted attempt record):

```
BB_CODEX_BIN=/path/to/codex BB_CODEX_AUTH_FILE=/abs/auth.json npm run -w apps/worker probe:codex -- --prompt-file prompt.txt [--schema-file schema.json] [--material-file material.txt] [--timeout-ms 60000]
```

Use `BB_CODEX_CREDENTIAL_ENV=<NAME>` instead of `BB_CODEX_AUTH_FILE` when the key is provided by env. Point `BB_CODEX_BIN` at the real codex binary, not at a wrapper script that overrides `CODEX_HOME`.
