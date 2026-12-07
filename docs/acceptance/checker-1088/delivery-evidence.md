# Financial delivery evidence (series 9/10)

Base: development/v1.0.3 + series 1–8. Refs #1088 and #1797.

The existing artifact quality_status continues to describe file availability;
financial_delivery separately records the financial verdict, final artifact hash,
whether the audit binds to the actual paired bytes, and user acceptance (not
recorded). A prior/intermediate passed report cannot establish a final-byte pass.
The shared schema is defined once in packages/contracts. Old records remain
readable without the additive evidence field. Detailed issues stay attached to
the fixed denominator, with human-readable pending items and a private full audit.
No database migration or billing/global run-enum changes.

The final Python ZIP readback is audited after host edits and clean/accepted-view
comparison. Recovery, single revision and legacy pairs use the same path. A plan
is no longer the condition for bypassing a financial verdict: detailed working
findings use the same working-draft projection regardless of plan presence.

Validation: full contracts/domain/registry/applicability/API/worker/web builds;
106 synthetic financial tests; 7 direct-delivery tests; 19 worker delivery tests;
2 Playwright tests including existing prototype comparison at 1920/1440/390 px.
Screenshots below use synthetic HTTP fixtures, not a real generated task.

The existing prototype is product-prototype/public/authoring-results.html at
ada18d0de. Download cards, navigation and summary panels retain their layout.
The result-summary panel adds the authorized distinction between file download,
financial review and user acceptance. The API-backed new state is outside the
old prototype's static content. No new user workflow or confirmation is added.

![Desktop](financial-status-1440.png)
![Mobile](financial-status-390.png)

Private original-model replay has also begun. It preserves accepted/rejected
views but exposes an idempotence defect in earlier series slices; that is being
fixed and revalidated in slice 10. These status tests are not full financial
acceptance or new-model validation. No issues are closed; no production changes.
