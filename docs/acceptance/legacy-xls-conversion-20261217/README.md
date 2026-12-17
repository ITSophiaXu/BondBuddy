# Legacy XLS upload conversion — local validation

Code: `50864a04f423bdb38d2febe8e000f4183f848166`; base: `6720ec1856a2cbec47fd7a51bd7ce719be079571` (`development/v1.0.3`). Later evidence-only commits do not change runtime code. This is development/self-test evidence, not deployment or user acceptance.

## Behavior

Spreadsheet-accepting material slots accept real BIFF `.xls`, preserve its immutable original and adopt only a verified `.xlsx`. This covers prospectus-update material uploads and project-QA supplements, including QA on other project kinds. Question lists and historical/adopted prospectuses remain Word-only. Refresh/retry retains the original upload identity; renamed identical uploads reuse the canonical material. Both original and conversion downloads remain available.

Pending text: `文件已上传，正在转换旧版 Excel 为 XLSX 并核对数据…`

Failure text: `旧版 Excel 自动转换或数据核对未通过。请用 Excel 或 WPS 打开原文件，另存为 .xlsx 后重新上传；请勿仅修改后缀。` A support reference may follow. DOC conversion failures continue to say Word/WPS and `.docx`.

## Validation

- Component builds passed: contracts, domain, rule-pack-registry, rule-applicability-context, API, worker and web. Final API/web rebuilds passed after additions; telemetry covers 1,274 controls in 146 files.
- `npm run check:contracts`: passed; 184 synthetic API examples, 12 internal-library examples, 4 lifecycle examples, and the script's 34 + 29 + 11 tests.
- Receipt and QA core contract tests: 7/7. A matching raw XLS is not accepted as a converted receipt; Excel remains invalid for Word-only core slots.
- Affected web unit tests: 179/179 (`api`, `upload-recovery`, `qa-upload-recovery`). Covers format-specific Save As guidance, generic browser MIME, refresh recovery, canonical receipts and refusing raw XLS success.
- Python/real Calc conversion: 18/18 on the final converter, in a read-only, disconnected container. Includes synthetic shared BIFF formulas, precision/cache preservation, dates, merged/hidden sheets, type/value changes, formula edits, encrypted/macro/external/invalid files.
- Full PostgreSQL/Azurite/Calc integration: 27/27 at `64a1fa3847c8d1c74e931df9bbc2628c1f40d8b8`. After the final Python-only temporary-file budget fix, all 10 XLS-related integration cases passed again at `50864a04f423bdb38d2febe8e000f4183f848166`. All selected tests ran; no skips, cancellations or TODOs. Dedicated internal Docker network, private test databases/storage, no production connections or model credentials. Covers direct/same-origin upload across update/QA/generation projects, durable 202→200 confirmation, duplicate reuse, source retention, invalid-file rejection and the real strict ops log forwarder. XLS rejection logs drained to zero and the evidence gate remained open.
- Browser contract fixtures: 7/7 (DOC regression plus XLS desktop 1440/mobile 390, reload, original download and failed conversion guidance). These prove UI behavior using synthetic API responses. The separate integration tests above exercise real API/storage/Calc without model calls.
- Three additional synthetic screenshot checks passed. Same viewport sizes for prototype and implementation; existing shell/runtime-only metadata differ. No new layout is introduced; format help adds XLS and conversion notices/downloads distinguish XLSX from DOCX.

An earlier broad web-unit run, before final additions, passed 1,153/1,155. The two telemetry/`<summary>` exact-regex failures in `authoring-continuation` and `review-timeline` were reproduced on the unchanged baseline (27/29 in the baseline fixture selection). This PR does not claim the entire web suite is green. Final affected tests above passed.

## Authorized local sample

The user-provided workbook was converted locally with the converter implementation in `2c23d635a600d99868858aabb22c65739876d697`. Its original SHA-256 remained unchanged. All 7 sheets, 353 formula locations/expressions and all cell values/formula caches passed verification. 106 numeric values/caches were restored from original IEEE doubles before independent exact comparison; no financial tolerance was relaxed. Only hashes/counts are archived in [verification.json](verification.json); neither customer original nor derivative is committed.

The final temporary-file budget fix changes only replacement of the intermediate derivative; it does not change numeric/formula logic. This is a conservative preservation check, not a financial audit or a promise of identical pagination, chart layout or styling. Unsupported complex files fail with Excel/WPS Save As guidance. Encrypted files require an unencrypted copy.

## UI evidence (all synthetic)

| Viewport | Prototype | Implementation |
| --- | --- | --- |
| 1440 × 1000 | [Prototype](prototype-1440.jpg) | [Converted XLS supplement](implementation-1440.jpg) |
| 390 × 1000 | [Prototype](prototype-390.jpg) | [Converted XLS supplement](implementation-390.jpg) |

[Failed XLS guidance, 1440 × 1000](failure-1440.jpg). Prototype and runtime source commit: `50864a04f423bdb38d2febe8e000f4183f848166`.

## Release handoff

Apply additive migration `0190_legacy_xls_conversion.sql` after 0188/0189. Build API/worker with LibreOffice Calc, xlrd and the documented Python libraries. Deploy compatible contracts to every strict consumer, especially ops log forwarding, before enabling new XLS uploads/web. Preserve original/derivative lifecycle handling and integrate #2022's financial format restrictions and section-level format help separately. Follow [the runbook](../../runbooks/legacy-doc-conversion.md).

No deployment, migration against a shared environment, generation job or model call was performed. Code complete; not deployed; awaiting unified integration, user acceptance and release. Local UI servers/test containers were stopped after validation.
