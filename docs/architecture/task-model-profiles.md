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
tool implementations, 128k file compaction threshold, continuation protocol,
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
