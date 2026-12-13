# 2026-12-13 usage billing review correction

New billing remains off; #2010 remains Draft. This repair is not a deployment or customer/document acceptance. It adds no service, broker, spool or generic billing eligibility engine.

## Already-merged foundation repair

The authoritative auditor recognizes llm_usage_markup_v1: outstanding allocations equal prepared-request holds, gross debits equal allocation charges and settle events, cumulative reserves equal charges/releases/outstanding holds, costs equal billed request costs, and refunds match correction events. The task cap is only a maximum. Quote ownership, input/run identity and cap checks cover credit and QA source quotes. Real drift still causes the original durable isolation; old incidents are not automatically cleared. QA's SQL quote guard had also rejected the new policy entirely; migration 0182 adds a scoped owned/pinned QA cap branch while preserving its legacy checks.

The shared classifier lists explicit platform faults. User/credit controls and MODEL_CANCELLED are not platform faults; terminal cancellation itself keeps the already documented full-refund policy. A resumed attempt's first request is conservatively platform-paid for rereading, while later productive requests remain billable. The Draft worker and finalizer consume this same policy; they do not infer fault from attempt_no or any non-null code.

Related foundation corrections: debit in the promotional/expiry order used by hold and release in reverse order; test_completed releases outstanding holds. Retry metadata is stored on the existing reservation (attempts/next-at/safe error code), with a 30s claim and 5–300s backoff. Due-time ordering plus SKIP LOCKED avoids head-of-line starvation. Failed writes emit structured logs without provider text. A test keeps twenty failures pending and still settles the twenty-first task.

## Draft consumer correction

#2010 additionally excludes normal pauses from platform retry counts, uses database clock for lease checks before and after money admission, and requires the displayed policy version plus active enrollment on first authoring/QA execution. Existing runs remain exactly replayable with enrollment off. Unexecuted pilot quotes cannot enroll via an old script that never saw the terms.

Platform/task budgets, pricing/calendar, recording and request-bound verification have explicit failure codes/messages. They fail and refund instead of asking users to repeatedly resume. User pause and credit exhaustion use the existing checkpoint controls. Daily maintenance warns about active/configured calendar coverage below seven days; calendar scan failures do not block finalization. A post-admission disconnected client emits an unknown receipt immediately. Refunded fees display net consumption.

## Verification boundary

Real PostgreSQL tests cover audit/scan health at reservation/hold/debit/unknown/refund, deliberate drift remaining isolated, owned QA quotes, real pause/resume and verified synthetic Word success retaining charges, platform failures refunding, ordered lots, fair finalization retries, and test-only terminal release. The Draft native synthetic CLI/HTTP test survives seven pauses, exempts the first reread, charges new work, finishes verified Word delivery and keeps a nonzero settled bill; a +24h worker-clock skew still admits under the valid database lease. Platform allowance exhaustion ends with the correct reason and refunds.

A completely empty local database ran all foundation migrations through 0182, including the new pre/post finalizer and QA-guard assertions. The Linux CI workflow uses fresh PostgreSQL 16 and OpenSSL to execute the existing HTTPS-through-CONNECT path; Windows's missing OpenSSL is not reported as a Linux pass. CI results belong to their actual PR commit, and both PRs stay open for review.

All inputs/results are synthetic and isolated. Real DeepSeek calls: zero. No production or Tencent test-server deployment. Real representative prospectus continuity/quality, customer acceptance, official rate/K/output limit approval remain required before enabling billing. Showing public unit prices/deciding whether to display K, usage-normalization versioning/compressed response bounds and historical approximate costing remain explicit followups.

## Formal integration order and migrations

1. Review the independent foundation repair and merge it to development/v1.0.3 only after checks/review; do not enable billing.
2. Integrate #1980 at its fixed head with the repaired foundation, then rebase/update #2010. The current writer has only closing drain(). Add non-closing flush() that waits for the captured tail and surfaces a latched persistent failure; drain() closes only at final shutdown. Admission awaits flush(), and recording failure consistently maps to a platform billing fault. Test queued writes, persistent failure/overflow, zero further upstream dispatches, and already-completed artifact preservation. This is still pending; no claim that #1980 has been merged.
3. Validate the combined candidate and real representative documents before marking #2010 ready or enabling billing. Do not auto-merge the Draft.
4. For future develop integration, the inspected develop head is 1460958713f83a9e24aecb6c516d910877d07c39 and its last migration is 0201. The planned mapping is 0179_usage_request_dispatch -> 0202_usage_request_dispatch, 0180_usage_wallet -> 0203_usage_wallet, 0181_usage_quote_snapshot -> 0204_usage_quote_snapshot, and 0182_usage_finalization_retry -> 0205_usage_finalization_retry. These are planned target filenames, not already-applied or globally reserved migrations. Recheck occupancy at integration and allocate fresh consecutive numbers if another change takes them.
5. Replay the target develop migrations in an empty isolated database, inspect the resulting finalizer/quote guard and revalidate all old policies. Text-anchor counts plus pre/post branch assertions must fail if that version differs; changing the filenames alone is not integration verification. The executor keys by full filename and can safely apply late 0178; numeric lateness is not itself a failure.
