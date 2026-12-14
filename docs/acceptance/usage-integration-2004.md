# #2004: shared usage billing integration

Approved commercial rule: [K=60, no price ceiling](../product-decisions/2026-12-14-usage-billing-k60-uncapped.md). This supersedes previous cap/K text in earlier acceptance notes. Reuse the API, gateway, PostgreSQL, wallet and request receipts; no new service or generic billing engine.

## Scope and enrollment

Only update/project-QA wiring is implemented in this Draft. The [global entry inventory](../product-decisions/2026-12-13-global-usage-billing.md) still contains pending adapters. Do not claim all functions are wired.

Enrollment requires BB_USAGE_BILLING_ENABLED=1, an explicit owner allowlist and a verified BB_USAGE_BILLING_SNAPSHOT. QA additionally retains its existing switch. All switches default off. K is centrally approved as 600000 basis points: omit multiplier_bps to use that value or explicitly supply "600000". Another explicit multiplier is rejected. cap_points/budget_points must be omitted or JSON null for new offers; old capped configuration is rejected.

A complete snapshot still needs version, verified CNY rate/calendar, platform_budget_units, acceptance_ref and verified request_limits including prepay_cost_units. No supplier price, calendar, output/prepay limit or live account enrollment is seeded by approving K. Execution validates the displayed policy version, active switch/owner and exact offer. Created runs retain their immutable snapshot; old fixed/RMB contracts and included free rights are not repriced.

## Accounting and safety

Each request freezes only its approved prepayment before upstream dispatch. Confirmed usage uses actual dispatch time and the task's frozen peak/off-peak card. Cumulative task rounding and idempotent receipt hashes are shared; cache/reasoning are not double-counted.

New uncapped settlement has no original-quote or total-task price ceiling. Actual usage beyond prepayment additionally freezes available wallet funds with a reserve event and debits them in the same transaction. Other tasks' frozen points are unavailable. An unfunded difference stays platform-borne; future requests pause and recharge never pursues the old shortfall. Legacy capped snapshots retain the old behavior.

Unknown receipts release holds, bill zero and do not occupy safety budget after completion. Prepared in-flight requests still reserve their upper cost. Gateway/recording/config failures stop with explicit platform reasons. Supplier/output/safety controls are operational protection, not free continuation after a commercial cap.

Current finalization refunds failed/cancelled tasks and tasks with classified platform faults. Normal pauses do not trigger successful-task refunds. One recovery reread request is platform-paid; later work is billable. Existing workspace recovery/lease checks and repeated-pause retry protections remain. The broader success-after-platform-fault refund policy and terminal late-receipt behavior remain disclosed limitations.

## Database and release

Apply migrations 0179–0183 to the fixed isolated candidate before enabling it. 0183 represents uncapped reservations with JSON-null cap/budget and points=0 as unused legacy amount metadata; it is not a zero bill or a giant fake ceiling. Nullable DTOs expose absence of a ceiling. Source quote ownership/input proof, request/allocation/event audits and true-drift isolation remain mandatory. Manual RMB contracts keep their delivery policy; automatic catalog enrollment requires an exact owned usage snapshot.

Independent accounting retry remains: 10-second scan, 20 due rows, 30-second claim, persisted attempts and 5–300 second backoff. An accounting error cannot delete an artifact or undo an already verified business terminal state.

#1980 shared writer/non-closing flush integration, global adapters, paid-scope/free-followup evidence across new usage prices, real representative document continuity/quality and user acceptance remain prerequisites. Synthetic wallet tests are not real content acceptance. Future develop migration numbering must be rechecked.

Code/test results belong to the commit recorded on #2010. The PR stays Draft, enrollment remains off; this development performs no real model call, deployment or production migration.
