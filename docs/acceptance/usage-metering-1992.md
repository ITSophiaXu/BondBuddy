# #1992 — request usage and exact CNY pricing

This adds an opt-in gateway admission seam, bounded persistence retries, bounded gzip/br/deflate response metering, request dispatch timestamps, and a shared exact pricing function. Existing runs do not opt into usage billing. No live price, calendar, multiplier or billing enrollment is seeded.

Rates use explicit verified CNY cards and a complete workday calendar over a bounded interval. Dispatch time selects the Beijing slot per request; frozen retail and later supplier cards can be evaluated independently. Missing cache details at different rates, invalid counters and uncovered dates are unknown. Reasoning already included in output is not added twice. Costs retain 16 decimal units and task points round only after accumulation.

Migration: 0179 adds nullable `dispatched_at` to existing HTTP usage evidence. Old records remain unknown for exact dispatch-time replay; no attempt-time fallback is claimed as actual billing. 0178 belongs to pending #1980. This PR does not merge or claim the rest of #1980; its shared evidence writer should replace the small retry compatibility block when integrated. No persistent spool or separate service.

After building contracts, `node scripts/billing/offline-usage-costs.mjs <local-rows.json> <local-rate-card.json> <new-local-report.json>` performs local-only replay. It does not overwrite outputs, contact providers or mutate wallets. Rows require real provider/model/dispatch/usage provenance. Customer inputs, reports, official rate originals and account data stay private. Missing history and unsuccessful tasks cannot establish profitable or stable delivery. Actual historical replay and representative real document acceptance remain pending; synthetic tests establish code behavior only.

Integration remains disabled until verified rate/calendar, explicit K/cap and business acceptance. API/worker migrations and adapter must be deployed together later by the designated release chat. No DeepSeek calls or deployment are performed for this PR.
