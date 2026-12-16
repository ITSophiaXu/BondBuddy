# Direct Word financial checking without writeback

Set `BB_DIRECT_FINANCIAL_WRITEBACK=0` on the authoring worker to keep financial checking read-only. Only the exact values `0` and `1` are accepted. The default is `1`, preserving existing behavior until an operator deliberately disables writeback. This change alone does not change any deployed environment.

With `0`, the host audits the frozen financial plan against the model Word, keeps its findings and denominator, records zero corrections, and does not run the financial repair function. Both Python delivery and the worker reject any change to the checked tracked Word bytes. The audit JSON records `writeback_enabled=false`. Saved financial-model-repair checkpoints and automatic financial model-repair rounds are not used in this mode. Table retention, page-count, input binding, and revision rejection/acceptance checks remain in place. Separate table/size repair policies are unchanged.

This switch does not establish that the frozen financial expectations or model output are correct, fix PDF fact extraction, change public contracts, reprice tasks, or change financial mismatch delivery policy. Existing pending-review findings remain visible. These are separate follow-up scopes under #1825.

The Python entry point also accepts `--financial-writeback 0` or `1`; the worker passes its resolved setting explicitly. Direct Python callers without that argument use the environment setting.

With writeback enabled, an unresolved neighbouring ratio is not by itself a reason to add a period list to a series already introduced by relative reporting language. A retained historical series can still require explicit dates to distinguish it from updated amounts. Unverified ratios remain unresolved; leaving a date implicit does not certify its period or count as a correction.

## Offline validation

Use saved inputs only. No provider credentials or running API/database are needed:

```text
PYTHONPATH=python python scripts/replay-direct-financial-writeback.py --baseline BASELINE.docx --model MODEL.docx --plan PLAN.json --author REVISION_AUTHOR --prior-delivery OLD_DELIVERY.docx --output NEW_DIRECTORY
```

The runner renders both modes using the same baseline/model/plan and writes separate artifacts and checks. It asserts that the disabled mode's Word SHA equals the model SHA, corrections are zero, and every model-edited cell restored to baseline by the old delivery is preserved. The output directory must be new. Treat retained findings as unverified, not as financial acceptance. Customer files, statistics, and local paths must stay outside Git and public PR bodies; only synthetic tests and generic commands belong in the repository.
