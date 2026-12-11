# Provider-independent Codex task profiles

Issue: #1971.

`apps/worker/src/codex-task-profiles.ts` owns the business instructions for text,
material-backed authoring, review, image transcription and file authoring. Both
Copilot and DeepSeek select the same role, including recovery calls. File
instructions are exported from `file-authoring-instructions.ts`; they are not
maintained separately in provider catalogs.

Image builds run `deploy/m1/scripts/build-task-model-catalogs.mjs` against the
compiled profiles. It generates ten runtime catalogs from the role capability
templates and DeepSeek wire metadata. The adapter also sets the pinned CLI's
`instructions` override, so initial, compacted and resumed calls retain the role.
Updating these files requires rebuilding the worker image, rather than editing
an independently deployed prompt file.

The providers retain their authentication, model identity, reasoning parameters
and patch wire capability. Both use ordinary Responses declarations and direct
tools: testing Codex 0.167.0 showed that Responses Lite could omit registered MCP
tools, while code mode could expose execution tools to a text-only role. Only
file authoring enables shell/file tools. Materials and review retain their
separate read-only MCP allowlists. Image and text calls have no local tools;
explicit research calls retain the existing bounded web-search path.

The adapter rejects mixed task roles. Existing sandbox permissions, registered
tool implementations, continuation protocol,
timeouts and delivery checks are retained. Catalog image modalities describe the
client protocol; they do not prove a supplier model supports vision.

Validation: 82 targeted worker tests and ten native CLI protocol tests passed
with the pinned Linux Codex 0.167.0. The native matrix exercises both providers
and all five roles against a synthetic loopback Responses server, checks actual
instructions/tool declarations and image attachment, and makes each file role
write/read a scratch file across compaction. These tests make no real supplier
calls and do not establish DeepSeek output quality or one-hour delivery. Those
claims require separately archived real-model task results.

Run the matrix in a built worker image as its unprivileged user:

```
BB_TEST_CODEX_BIN=/usr/local/bin/codex node --test deploy/m1/scripts/task-model-protocol.test.mjs
```

Deployments must include all generated catalogs and the matching compiled worker.
Reverting this change means restoring the previous whole worker image; copying
only an adapter or a single catalog is not a supported rollout.

## Context policy by supplier, model and task role (#1982)

Business instructions remain shared. `apps/worker/src/codex-context-profiles.ts`
owns the versioned numeric context policy, keyed by `model_provider`, `model_id`
and `task_role`. The current version is `codex-context-20261211-v1`:

| Provider / model | Roles | Declared / maximum context | Auto-compaction tokens |
| --- | --- | --- | --- |
| copilot_enterprise / gpt-6-sol | file | 1,000,000 / 1,000,000 | 128,000 (unchanged) |
| copilot_enterprise / gpt-6-sol | text, materials, review, image | 1,000,000 / 1,000,000 | 900,000 (unchanged) |
| deepseek / deepseek-flash | all five roles | 1,000,000 / 1,000,000 | 256,000 |

K is decimal tokens. Each row is independent; neither windows nor thresholds
must match another provider, model or role. This is a declared client policy,
not proof of supplier capacity, real tokenization or improved output quality.

The catalog generator overwrites capability-template numeric limits from this
same policy. Initial calls, automatic compaction and resumed calls select the
same tuple. A trusted operator may set `BB_CODEX_CONTEXT_CONFIG_JSON` to a JSON
object with `version` and a complete `profiles` array for the routes it enables.
Every row contains the six tuple/limit fields above. Values must be positive
safe integers, `auto_compact_token_limit < context_window <= max_context_window`;
unknown fields, duplicate tuples and missing explicitly configured tuples fail
closed. Bump the version when changing policy; a canonical SHA-256 also detects
content changes under a reused version label. For a runtime override the adapter
derives a private per-process catalog from its trusted image catalog so its
maximum ceiling and CLI overrides agree. No model content configures this.

Unregistered legacy/custom model routes without an explicit policy keep their
previous 1M and 128K(file)/900K(other) limits, recorded with
`profile_source=legacy_compatibility`; they do not borrow a registered model's
row or imply that the custom supplier supports those limits.

Before spawn, `bb_model_attempt_execution_configs.context_config` records the
provider, model, role, numeric limits, context version, policy content hash and
profile source under the original task/attempt identity. The selected-config
hash includes this snapshot. Review-assistant calls use their existing separate
lease/attempt table's new `execution_config` field. Evidence failure prevents
spawn. Retry, schema re-ask and host recovery produce separate attempt records;
completed result replay creates no fictitious new call. Cancellation retains
already-written evidence. Old records remain null (unknown), never retrofilled.

Apply additive migration `0179_model_context_config.sql` before the new worker.
It is independent of #1980's reserved 0178 migration. Old workers can continue
writing null fields and application rollback keeps the additive columns. No
production migration or deployment is performed by this development PR.

Native protocol tests retain shared role/tool isolation while checking each
provider's own limits. Synthetic responses cross the selected file threshold;
text/materials/review CLI rollouts expose independently configured windows (700K DeepSeek
versus 1M Copilot in the test). These are synthetic protocol checks, not a
real-supplier long-document performance or content acceptance test.

The read-only `scripts/diagnostics/model-context-comparison.sql` exports one
row per attempt (including the latest bounded observation without double
counting repeated observations). It takes psql `owner_user_id` and `run_id`
variables and does not invoke models.

For comparisons, join `bb_model_attempt_execution_configs` to
`bb_model_call_attempts` by `attempt_id`; use owner/run/logical_call/attempt keys
and the JSON snapshot, not today's environment or PR head, to identify actual
settings. Keep wall time, requests, compactions, usage and document quality as
separate observations. Existing archive rules still bind each generated file
to the exact commit, inputs, model/prompt/configuration fingerprints and run ID.
