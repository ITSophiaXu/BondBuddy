# DOC upload conversion — #2059

Development base: `development/v1.0.3` at `4bc4643d6ddf486f2ae807d4298a6811a6f3cd92`. User approved implementing this PR on 2026-12-16. Development and local verification only; not deployed to Tencent test or production. User batch acceptance remains pending.

## User-visible behavior

- Update-project historical/reference prospectuses and issuer materials accept `.doc` and `.docx`. DOC is converted asynchronously before becoming usable. Original DOC and converted DOCX have separate download actions and identities.
- During conversion: “文件已上传，正在转换旧版 Word 为 DOCX…”. A refresh resumes the same upload, and an unfinished conversion cannot become the adopted original.
- On failure: “旧版 Word 自动转换未完成。请用 Word 或 WPS 打开文件，另存为 .docx 后重新上传；请勿仅修改后缀。” The prospectus panel permits a new DOCX selection after terminal failure.
- `.xls` conversion is excluded; manual-save-to-XLSX instructions remain applicable. QA's independent DOC rejection and DOCX requirements are preserved.
- Format help remains at section level. No extra conversion panel, wizard step or per-card format help is added.

## Evidence

All committed screenshots/fixtures are synthetic. Backend tests use isolated PostgreSQL 16 clones, Azurite 3.35, Linux Node 22 and LibreOffice Writer 7.4.7; conversion tests ran as non-root with read-only root filesystem, no added capabilities and 768 MiB / 1 CPU. The private test network has no internet gateway. No DeepSeek, model generation, payment or production requests were made.

| Check | Result |
| --- | --- |
| Real DOC upload/conversion + QA regression | 15/15 passed: same-origin/direct confirmation, original/canonical download hashes, source privacy, paragraph/table/header/footer content, duplicate/replay, encrypted/invalid input, capacity retry, shared-source retention, orphan cleanup, reupload after deletion, corrupted output, expired lease |
| Existing HTTPS signed direct upload suite | 8/8 passed against local TLS Azurite, including real signed PUT and create-only restrictions |
| Web receipt/recovery unit tests | 170/170 passed |
| Legacy-DOC/source/QA contract tests | 9/9 passed |
| Prospectus-panel browser suite | 32/32 passed, including conversion refresh and terminal failure replacement |
| Existing confirmation/reuse/prospectus API regressions | 18/18 passed |
| Update material DOC/XLS browser test | 1/1 passed: conversion progress, both downloads immediately and after refresh, XLS Save As guidance |
| Builds and required checks | contracts/API/worker/web builds, `npm run check:contracts`, `npm run check:telemetry` passed (1,273 controls) |
| Final migration/code smoke | all migrations through 0188 applied to a fresh database; 3/3 final conversion/reuse/QA smoke cases passed |

The DOC direct-confirmation test uses a stub upload-ticket URL and real storage adapter writes; the separate HTTPS suite exercises actual signed PUT. Neither is a real Tencent COS browser upload certification.

The user's original 235,008-byte DOC was converted privately, offline, without committing either file. The 30,591-byte result passed strict DOCX inspection and could be opened by python-docx (33 tables). This is conversion/readability evidence, not page-by-page layout or full financial-data acceptance.

## Prototype comparison

The corresponding prototype is `product-prototype/public/prospectus-reference.html`; implementation is `apps/web/src/prospectus-panel.ts`. This PR updates the same prototype for DOC acceptance, conversion metadata and the original/converted download labels, based on the user's approved automatic-conversion request. Existing layout and flow are retained. The demo remains explicitly synthetic and does not upload or convert bytes.

Same-size desktop/mobile comparisons and exact tested commit are recorded with the screenshots. Existing version-detail contents are live metadata in implementation and synthetic text in prototype; they are not proof of actual model execution or layout fidelity.

Code and prototype snapshot: `92869b3754e4cf54e33082c2a43bdc556d546af7`; subsequent evidence-only commits do not change runtime code. Both empty-state screenshot pairs match. Converted-state implementation also includes the existing current-version-change notice after refresh; the prototype shows the neutral saved snapshot. No new layout/step deviation is introduced by this feature.

| State / width | Prototype | Implementation |
| --- | --- | --- |
| Empty / 1440 | [prototype](prototype-empty-1440.png) | [implementation](implementation-empty-1440.png) |
| Empty / 390 | [prototype](prototype-empty-390.png) | [implementation](implementation-empty-390.png) |
| Converted / 1440 | [prototype](prototype-converted-1440.png) | [implementation](implementation-converted-1440.png) |
| Converted / 390 | [prototype](prototype-converted-390.png) | [implementation](implementation-converted-390.png) |

## Broader regression limits

The full web unit run was 1,150/1,152 passed. The same two telemetry-attribute-sensitive assertions failed on the clean base (1,148/1,150): [#2063](https://github.com/ITSophiaXu/BondBuddy/issues/2063). Three older API fixture failures were also reproduced on clean base: role-copy missing relationship confirmation [#2064](https://github.com/ITSophiaXu/BondBuddy/issues/2064), and two lifecycle tests missing audit-PDF quality preparation [#2065](https://github.com/ITSophiaXu/BondBuddy/issues/2065). These are not reported as passing.

An exploratory complete material-upload browser run also had four older delayed-receipt/independent-processing assertions fail; those scenarios were not repaired or certified in this feature. The passing browser claims above are the named prospectus and DOC/XLS cases. Earlier local HTTP-emulator signing failures were resolved by rerunning the actual HTTPS suite against TLS Azurite (8/8); an early QA old-upload async-routing regression was fixed and its complete suite now passes.

Representative commands (with isolated test database/storage environment configured):

```sh
npm run build -w @bondbuddy/contracts
npm run build -w @bondbuddy/api
npm run build -w @bondbuddy/worker
npm run build -w @bondbuddy/web
npm run check:contracts
npm run check:telemetry
node --test apps/api/dist/legacy-doc-conversion.pg.test.js apps/api/dist/qa-upload-format.test.js
node --test apps/api/dist/direct-upload.pg.test.js
node --test apps/api/dist/upload-confirmation.pg.test.js apps/api/dist/upload-reuse.test.js apps/api/dist/prospectus-upload.test.js
```

## Release handoff

Apply migration 0188; rebuild/update contracts, API and confirmation worker before web. See [runtime and rollback notes](../../runbooks/legacy-doc-conversion.md). #2022 is a separate, unmerged formatting-hints PR already on the test site; combined integration must keep its financial-only formats and single section-level hint while replacing its old DOC rejection with conversion. Production deployment remains with the designated release chat after user batch acceptance.

The independently tested combination is available on `test/legacy-doc-compat-20261216` at [9339980a4a29c07804fbcb0a24607bbca298839a](https://github.com/ITSophiaXu/BondBuddy/commit/9339980a4a29c07804fbcb0a24607bbca298839a). It ports only #2022's four commits onto the same base, resolves current telemetry/QA and new DOC overlaps, and passes the web build plus 4/4 targeted browser cases. This is a reviewable integration reference, not a deployment or production release PR. The feature PR itself does not include #2022's commits. Compare the resolved `main.ts`/`prospectus-panel.ts` when integrating; a blind merge can restore the old DOC rejection.
