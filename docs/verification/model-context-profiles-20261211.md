# Provider/model/role context configuration verification

Date: 2026-12-11. Scope: #1982, related to #1971 and #1981.
Base: development/v1.0.3 at bb3f3e1f673b018eef534da9a8a64e2da67c3ee9.

## Resulting behavior

Context windows and compaction thresholds now come from a versioned tuple
(provider, model, task role). Business instructions/tool policy remain shared.
DeepSeek/deepseek-flash uses 256,000 compaction tokens for all five roles.
Copilot/gpt-6-sol remains 128,000 for file authoring and 900,000 otherwise.
Default declared/maximum windows remain 1,000,000 but can differ independently.
The context configuration version is codex-context-20261211-v1.

The same resolver populates generated catalogs and explicit CLI parameters.
Runtime operator overrides derive a matching private catalog before spawn.
The exact selected tuple, numeric limits, policy version/content SHA and source
are committed before spawn. The selected-config SHA includes this snapshot.
Task and review-assistant attempts use their existing separate leases/stores.
Write failure prevents spawn; cancellation keeps prior evidence, and historical
null values remain unknown. Completed replay does not fabricate a new call.

## Validation

Linux, Node 22.23.4, pinned actual Codex CLI 0.167.0, dedicated PostgreSQL 16
and Azurite 3.35.0. The Docker network had no external egress; suppliers and
material fixtures were synthetic. No real supplier or customer task was run.
API/worker and their four dependency packages compiled successfully.

| Check | Result |
| --- | --- |
| Worker context, role, adapter and exec-log suites | 75 pass, 0 fail/skip |
| Dedicated database durable/assistant suites | 24 pass, 0 fail/skip |
| Native five-role/two-provider matrix and existing Copilot file protocol | 14 pass, 0 fail/skip |
| Contract suites | 74 pass (34+29+11), 0 fail/skip |
| Contract examples | 182 synthetic + 12 internal, invariants pass |
| Read-only comparison SQL | Parses/executes against migrated test schema |
| Test/source fingerprints | All 14 changed executable source/test/migration files match container bytes |

The new same-provider/different-model assertions passed in a focused five-test
rerun. The ten-case native matrix was rerun after strengthening the actual
compaction boundary assertions: DeepSeek 255,000 does not compact and 257,000
does; Copilot 127,000 does not compact and 129,000 does. Each file path compacts
once only after crossing its own limit, then reads saved progress. Scripted
usage checks the CLI mechanism, not supplier tokenization or model quality.
Text/material/review rollout events report 700,000 for the synthetic DeepSeek
override and 1,000,000 for Copilot. Image/file ephemeral paths retain their
existing isolation; their catalog and pre-spawn snapshots are also checked.

Database tests cover cancellation evidence retention, immutable job config
rows, assistant config storage, scope/lease protections and injected config
write failure with zero child/model sends. A read-only comparison query joins
the latest observation per attempt, avoiding duplicate observation counting.

Commands (inside the isolated test runner):

```sh
npm run build -w @bondbuddy/api
npm run build -w @bondbuddy/worker
node db/migrate.mjs
node --test apps/worker/dist/codex-context-profiles.test.js apps/worker/dist/codex-task-profiles.test.js apps/worker/dist/codex-adapter.test.js apps/worker/dist/codex-exec-log.test.js
node --test apps/worker/dist/codex-durable.test.js apps/worker/dist/review-assistant.test.js
BB_TEST_CODEX_BIN=/usr/local/bin/codex node --test deploy/m1/scripts/task-model-protocol.test.mjs apps/worker/dist/codex-copilot-file-protocol.test.js
npm run check:contracts
```

First-run environment/fixture failures were retained locally: the repository's
legacy Docker ignore excluded the build context; the reused runtime cache lacked
the tsc executable link, one prototype module and the legacy test bwrap lookup
path; image tests initially requested non-ephemeral mode contrary to their
existing boundary. These were fixed in the test harness/fixture and rerun, not
counted as passing on the first attempt. The first comparison SQL used attempt
rather than observation token columns; the corrected query was executed against
PostgreSQL. Private local logs and source hashes remain in this worktree's
ignored work/context-* files. None contains customer material or real keys.

## Integration and release boundary

Apply additive migration 0179_model_context_config.sql before the new worker.
It depends on the existing execution-config and assistant tables, not #1980's
reserved 0178 migration. Existing workers accept the nullable columns; application
rollback keeps them. No dependency upgrade, public contract or UI change.

This is the independent full configuration change requested in #1982. It is not
the #1970 hotfix control branch and does not transplant #1970. Per the user's
later explicit urgent-batch instructions in #1981, this broader configuration,
version recording and migration are excluded from that batch; #1979/#1980 are
also excluded. The hotfix's sole integration candidate remains its control PR.
This work does not change those batch-specific release gates or authorization.

Code and self-tests complete; not deployed, awaiting separate integration and
unified release. No claim is made about real DeepSeek output, long-document
quality, performance improvement, user acceptance or production deployment.
