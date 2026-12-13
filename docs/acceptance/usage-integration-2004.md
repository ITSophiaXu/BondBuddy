# #2004: small opt-in usage integration

This change reuses the existing API, worker gateway, wallet, queue/checkpoints and fee areas. It adds no service, broker, daemon, replay spool, commercial dashboard or new task navigation. It does not change authoring prompts or claim the existing document-success defects are solved.

## Release state and scope

- Code / synthetic integration: implemented; fixed commit and actual test results are recorded in the PR.
- Real representative prospectus delivery, failed long-task regression, content/Word desktop inspection and user acceptance: pending. Do not equate synthetic requests or screenshots with these results.
- Live supplier price/calendar verification, historical missing-usage analysis/cost distribution and approved K/prepayment allowance: pending. There is no seeded live price, K, model limit or automatic enrollment.
- New enrollment defaults off. No DeepSeek request or production/test-server deployment is authorized by this change. Real DeepSeek calls in this development: zero.

## Minimal release configuration

`BB_USAGE_BILLING_ENABLED=1`, an explicit comma-separated `BB_USAGE_BILLING_OWNERS` allowlist, and `BB_USAGE_BILLING_SNAPSHOT` are all required to offer new billing. The snapshot is the shared UsageBillingSnapshot type: version, verified CNY rate/calendar, multiplier_bps, cap_points, budget_points, platform_budget_units, acceptance_ref, and request_limits { context_tokens, output_tokens, prepay_cost_units, verified_source_ref }. Each commercial value must come from the approved release record. There are deliberately no example live prices or default K to accidentally deploy. Missing/invalid configuration prevents pilot quotation; it does not silently substitute prices.

Authoring freezes the offer into a newly inserted quote (0181), presents the policy/cap for confirmation and copies it into the immutable reservation. Existing quotes/tasks retain their original policy. Caps cannot exceed the source quote. New pilot enrollment covers credit and automatic-catalog **update** tasks; manual accepted RMB quotes and other task types remain on their accepted terms. The unique quote constraint means an already quoted input stays on its original policy until a new input/quote is created.

QA is additionally gated by `BB_USAGE_BILLING_QA_ENABLED=1`. Free preparation stays free. Whole-list, legacy per-question and automatic-catalog answers share the wallet module and an explicit quote policy version. The saved draft pins the offer; saving changed inputs invalidates it. The exact policy version is retained through uncertain-request recovery. Older clients without a policy version retain old billing. Included free followups and manual RMB scope quotes keep their existing commitments. Default clients do not gain another quote HTTP dependency or modal.

New executions require the displayed policy version, an active switch/owner allowlist and the same frozen offer. Older authoring clients cannot enroll merely because their quote contains a usage snapshot. Disabling enrollment blocks unexecuted pilot quotes; already created runs keep their snapshot. The worker always reads that task snapshot; the API's bounded finalization retry always runs, including with enrollment off. QA also rechecks active enrollment on first submission; an existing run remains exactly replayable after the switch changes.

## Admission and accounting boundaries

Every billed HTTP request uses the actual dispatch timestamp and frozen Beijing calendar for settlement. The current model/provider and request model must match the snapshot. The gateway is mandatory for enrolled attempts, with bounded write retries. An explicit output cap is applied to opted-in JSON requests before forwarding and reflected in measured shape. Unsupported bodies stop locally. No price cap/limit is imposed on old tasks by this feature.

The platform allowance uses the verified full model context and output cap, at the larger peak/off-peak prices, so queueing across a tariff boundary cannot under-reserve. It is conservative at the frozen card, **not an authoritative supplier invoice/balance**. The user hold uses the separately approved prepay_cost_units allowance. Excess is platform-borne permanently, including later requests; there is no deferred debt. Thus a theoretical 1M context does not require the user to prepay its full cost. Product-cap continuation is platform-paid; an independently lower task or platform budget stops the task as a platform failure and refunds prior charges, with an explicit reason. This budget/deadline is the first bounded protection against ineffective loops; no new progress engine is added.

Local rejection stops the native CLI promptly rather than repeatedly forwarding 402. Actual credit shortage uses the existing credit pause; user pause remains a control. Platform/configuration safety stops fail/refund with a typed reason, never masquerading as user pause. The existing API maintenance warns about calendar coverage within seven days. File tasks capture their existing workspace and use the exact current recovery evidence before resuming the same reservation. A failed/incomplete capture never authorizes a blind retry. Pure read-only QA uses a durable local-stop disposition. Unknown usage remains unknown, and a new attempt never claims the old one consumed zero.

Only confirmed request usage is billed. Cumulative task rounding, held points, source lots, release/refund events and immutable receipt hashes are shared with #2003. Only explicitly classified platform faults refund **the entire task**, even if it eventually succeeds. User/credit pauses and cancellation error codes are not platform faults. The first resumed request is conservatively platform-paid for rereading; subsequent new requests remain billable. Normal pauses do not consume the platform automatic-retry budget. Unsuccessful/cancelled tasks also refund all charges. This deliberately sacrifices pilot revenue to avoid charging platform inefficiency; profitability is not established by the code.

The existing Word delivery guards still determine business success. Independent accounting retry cannot roll back that state or remove its artifact. Read views expose finalization_pending while the existing API timer retries at most 20 due terminal reservations per tick. A 30-second claim, persisted attempts/next retry/error code and 5–300 second backoff let later rows proceed; failures emit structured logs. The fee block shows confirmed/held/cap/refund and leaves download controls available. No estimated stream counters are presented as actual cost.

## Dependencies and validation boundary

Apply 0179, 0180, 0181, then 0182 before enabling the corresponding API/worker/web combination. No migration was applied to production. Keep the enrollment switch off during integration and real-document acceptance. Coordinate with #1980's shared evidence writer rather than integrating that unrelated PR automatically; its adapter retry section overlaps the small bounded retry introduced by #2008.

Private same-size evidence is under work/usage-billing-design-20261212/ui-evidence (1440 and 390 widths). Browser tests use synthetic public responses; PG/HTTP/native-CLI tests use an isolated real PostgreSQL and loopback synthetic provider. They prove engineering behavior, not professional content quality or live DeepSeek delivery. Historical cost replay tooling was delivered in #2008; a complete historical run and published profitability measurement are still pending.


## 2026-12-13 review correction

The independent repair PR fixes the already-merged #2009 auditor/settlement foundation and is intentionally left for review. This Draft consumes the same explicit platform/control policy and adds consumer checks. No review finding has been treated as approval to enable billing or deploy. Exact source-lot priority and reverse release are preserved. QA's SQL quote guard now explicitly recognizes an owned immutable usage cap without relaxing its legacy branches. test_completed releases outstanding holds. Admission-after-disconnect produces a receipt immediately. Refunded fees display net consumption.

The new Linux CI uses fresh PostgreSQL 16 migrations and OpenSSL for the local HTTPS-through-CONNECT test. Local Windows skips are not reported as Linux validation. #1980 queue integration and develop migration renumbering remain formal-integration work, as detailed in the review repair note. Actual representative document quality/stability and pricing approval remain pending.

## 2026-12-13 user decision: platform failure without delivery is free

The user explicitly confirmed that platform failure must not be charged when the user has received no result. Release all outstanding holds and automatically refund all prior task debits; upstream API cost remains platform-borne. Late receipts cannot reopen the refunded customer bill. Existing normal-pause recovery must still charge subsequent productive work after successful delivery. The current implementation retains this conservative policy; no billing algorithm was changed for this documentation update.

See [the product decision](../product-decisions/2026-12-13-usage-billing-platform-failure.md). The review attachment's proposal to retain charges on platform failure is superseded. Its K=35, adjustable limits, no-confirmation and voluntary-cancellation proposals have not been approved by this decision. Enrollment remains off and #2010 stays Draft.

## 2026-12-13 global billing scope

The user confirmed a single usage-credit lifecycle across all BondBuddy functions, beyond updates and project QA. See [the global decision and complete entry-point inventory](../product-decisions/2026-12-13-global-usage-billing.md). New paid executions must reuse the existing reservation/admission/receipt/finalization functions and fee component; source-specific code supplies identity, input, delivery and approved parameters. No new billing service, broker or per-feature billing engine is introduced.

This is an approved scope change, not a claim that all adapters are complete. Current runtime wiring still covers update and project QA only. New authoring, review/revision, M4 paid QA/documents, generated-file/workpaper batches, linked-file checks/patches and integrity remain pending. Their quote guards/audit, legacy settlement, pause/recovery, included-rights and batch paths must be adapted and tested together so the wallet is never double-charged or mis-isolated. Existing free functions stay free and accepted legacy contracts/tasks keep their terms. Do not silently charge a confirmed usage task via the old tariff.

The code/synthetic results above apply only to their recorded implemented paths. Enrollment stays off, #2010 stays Draft and prospectus stability remains the primary release gate. No new runtime or price configuration was changed for this scope documentation.
