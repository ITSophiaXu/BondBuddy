import { test } from "node:test";
import assert from "node:assert/strict";
import { randomUUID } from "node:crypto";
import { Pool } from "pg";
import { BEHAVIOR_CONTROLS, BEHAVIOR_LIMITS } from "@bondbuddy/contracts";
import { createServer } from "./server.js";
import { grantOperator } from "./log-ops.js";
import { isolatedTestDatabase } from "./test-database.js";
import { behaviorRange, purgeUserBehavior } from "./user-behavior.js";
const connection = await isolatedTestDatabase();
const ORIGIN = "http://behavior.test";
const control = Object.keys(BEHAVIOR_CONTROLS).find(
  (k) => k !== "page" && k !== "unmapped",
)!;
const event = (overrides: Record<string, unknown> = {}) => ({
  event_id: randomUUID(),
  sequence: 1,
  kind: "click",
  page: "home",
  feature: "review",
  control_id: control,
  availability: "coming_soon",
  client_time: new Date().toISOString(),
  ...overrides,
});
const batch = (owner: string | null, events = [event()]) => ({
  session_id: randomUUID(),
  expected_user_id: owner,
  frontend_version: "synthetic-test-v1",
  dropped_events: 0,
  events,
});
test("behavior time windows reject invalid, inverted and unbounded ranges", () => {
  assert.throws(() =>
    behaviorRange({
      from: "2026-01-01T00:00:00.000Z",
      to: "2026-12-01T00:00:00.000Z",
    }),
  );
  assert.throws(() => behaviorRange({ from: "not-a-date" }));
  assert.throws(() =>
    behaviorRange({
      from: "2026-01-02T00:00:00.000Z",
      to: "2026-01-01T00:00:00.000Z",
    }),
  );
  assert.equal(behaviorRange({ limit: "2" }).limit, 2);
});
test(
  "PG behavior intake: distinct clicks, retry dedupe, trusted identity, anonymous actors, strict privacy, audited pagination and purge",
  { skip: !connection, timeout: 120000 },
  async () => {
    const pool = new Pool({ connectionString: connection });
    const a = "behavior_a_" + randomUUID(),
      b = "behavior_b_" + randomUUID(),
      reader = "behavior_reader_" + randomUUID();
    for (const [index, id] of [a, b, reader].entries())
      await pool.query("INSERT INTO bb_users(id,username) VALUES($1,$2)", [
        id,
        "behavior_" +
          index +
          "_" +
          randomUUID().replaceAll("-", "").slice(0, 10),
      ]);
    let active: string | null = a,
      csrf = true;
    const app = createServer({
      pool,
      allowedOrigin: ORIGIN,
      principal: async () =>
        active
          ? {
              userId: active,
              csrfVerified: csrf,
              sessionId: "session-" + active,
            }
          : null,
    });
    const send = (
      method: "GET" | "POST",
      url: string,
      payload?: any,
      origin = ORIGIN,
    ) => app.inject({ method, url, payload, headers: { origin } });
    try {
      const first = batch(a),
        second = { ...first, events: [event({ sequence: 2 })] };
      const posted = await send("POST", "/api/v1/telemetry/events", first);
      assert.equal(posted.statusCode, 202, posted.body);
      assert.equal(
        (await send("POST", "/api/v1/telemetry/events", first)).statusCode,
        202,
      );
      assert.equal(
        (await send("POST", "/api/v1/telemetry/events", second)).statusCode,
        202,
      );
      assert.equal(
        (
          await pool.query(
            "SELECT count(*)::int n FROM bb_user_behavior_events WHERE owner_user_id=$1",
            [a],
          )
        ).rows[0].n,
        2,
      );
      const same = batch(a, [event()]);
      await Promise.all([
        send("POST", "/api/v1/telemetry/events", same),
        send("POST", "/api/v1/telemetry/events", same),
      ]);
      assert.equal(
        (
          await pool.query(
            "SELECT count(*)::int n FROM bb_user_behavior_events WHERE event_id=$1",
            [same.events[0].event_id],
          )
        ).rows[0].n,
        1,
      );
      assert.equal(
        (await send("POST", "/api/v1/telemetry/events", batch(b))).statusCode,
        401,
      );
      csrf = false;
      assert.equal(
        (await send("POST", "/api/v1/telemetry/events", batch(a))).statusCode,
        401,
      );
      csrf = true;
      assert.equal(
        (
          await send(
            "POST",
            "/api/v1/telemetry/events",
            batch(a),
            "https://other.invalid",
          )
        ).statusCode,
        403,
      );
      for (const payload of [
        { ...batch(a), user_id: b },
        { ...batch(a), url: "https://example.invalid/?password=secret" },
        batch(a, [event({ password: "secret" })]),
        batch(a, [event({ control_id: "customer-private-text" })]),
        batch(a, [event({ choice_id: "customer-private-text" })]),
        batch(a, [event({ page: "/#/projects/private-id" })]),
      ])
        assert.equal(
          (await send("POST", "/api/v1/telemetry/events", payload)).statusCode,
          422,
        );
      const anon = batch(null);
      assert.equal(
        (await send("POST", "/api/v1/telemetry/events", anon)).statusCode,
        202,
      );
      assert.equal(
        (
          await pool.query(
            "SELECT owner_user_id FROM bb_user_behavior_events WHERE event_id=$1",
            [anon.events[0].event_id],
          )
        ).rows[0].owner_user_id,
        null,
      );
      active = null;
      assert.equal(
        (await send("POST", "/api/v1/telemetry/events", batch(a))).statusCode,
        401,
      );
      active = b;
      assert.equal(
        (
          await send(
            "POST",
            "/api/v1/telemetry/events",
            batch(b, [event({ feature: "qa", availability: "available" })]),
          )
        ).statusCode,
        202,
      );
      assert.equal(
        (await send("GET", "/api/v1/admin/behavior/summary")).statusCode,
        404,
      );
      await grantOperator(pool, {
        userId: reader,
        role: "log_reader",
        grantedBy: "synthetic-test",
        reasonCode: "synthetic_test",
      });
      active = reader;
      const summary = await send(
        "GET",
        "/api/v1/admin/behavior/summary?limit=1",
      );
      assert.equal(summary.statusCode, 200, summary.body);
      assert.equal(summary.headers["cache-control"], "private, no-store");
      assert.equal(summary.json().total_events, 5);
      assert.equal(summary.json().authenticated_users, 2);
      assert.equal(summary.json().anonymous_sessions, 1);
      assert.equal(summary.json().total_groups, 3);
      let next = summary.json().next_cursor;
      const keys = [JSON.stringify(summary.json().items[0])];
      while (next) {
        const page = await send(
          "GET",
          "/api/v1/admin/behavior/summary?limit=1&cursor=" +
            encodeURIComponent(next),
        );
        assert.equal(page.statusCode, 200, page.body);
        keys.push(JSON.stringify(page.json().items[0]));
        next = page.json().next_cursor;
      }
      assert.equal(new Set(keys).size, 3);
      const filtered = await send(
        "GET",
        "/api/v1/admin/behavior/summary?user_id=" +
          a +
          "&feature=review&kind=click&availability=coming_soon",
      );
      assert.equal(filtered.statusCode, 200, filtered.body);
      assert.equal(filtered.json().total_events, 3);
      assert.equal(filtered.json().items[0].count, 3);
      assert.ok(filtered.json().items[0].username);
      assert.equal(
        (
          await send("GET", "/api/v1/admin/behavior/summary?actor=anonymous")
        ).json().total_events,
        1,
      );
      await pool.query(
        "UPDATE bb_user_behavior_events SET received_at=date_trunc('milliseconds',clock_timestamp())+sequence*interval '1 microsecond'",
      );
      const seen = new Set<string>();
      let timelineCursor: string | undefined;
      do {
        const result = await send(
          "GET",
          "/api/v1/admin/behavior/events?limit=1" +
            (timelineCursor
              ? "&cursor=" + encodeURIComponent(timelineCursor)
              : ""),
        );
        assert.equal(result.statusCode, 200, result.body);
        for (const row of result.json().items) {
          assert.ok(!seen.has(row.event_id));
          seen.add(row.event_id);
        }
        timelineCursor = result.json().next_cursor ?? undefined;
      } while (timelineCursor);
      assert.equal(
        seen.size,
        5,
        "microsecond cursor must not skip adjacent events in one millisecond",
      );
      const timeline = await send(
        "GET",
        "/api/v1/admin/behavior/events?limit=2",
      );
      assert.equal(timeline.statusCode, 200, timeline.body);
      assert.equal(timeline.json().items.length, 2);
      assert.equal(
        (
          await send(
            "GET",
            "/api/v1/admin/behavior/events?actor=anonymous&limit=2&cursor=" +
              encodeURIComponent(timeline.json().next_cursor),
          )
        ).statusCode,
        422,
      );
      for (const query of [
        "limit=201",
        "limit=0",
        "unknown=secret",
        "from=bad",
        "cursor=bad",
      ])
        assert.equal(
          (await send("GET", "/api/v1/admin/behavior/events?" + query))
            .statusCode,
          422,
        );
      const audit = await pool.query(
        "SELECT count(*)::int n FROM bb_log_access_audit WHERE actor_id=$1 AND purpose LIKE 'user_behavior_%'",
        [reader],
      );
      assert.ok(audit.rows[0].n >= 6);
      assert.equal(
        await purgeUserBehavior(pool, new Date(Date.now() + 181 * 86400000), a),
        3,
      );
      assert.equal(
        (
          await pool.query(
            "SELECT count(*)::int n FROM bb_user_behavior_events",
          )
        ).rows[0].n,
        2,
      );
      await pool.query(
        "UPDATE bb_users SET status='closed',closed_at=now() WHERE id=$1",
        [b],
      );
      assert.equal(await purgeUserBehavior(pool), 1);
    } finally {
      await app.close();
      await pool.end();
    }
  },
);

test(
  "telemetry ingestion stays bounded and rate limits cannot create business operations",
  { skip: !connection, timeout: 60000 },
  async () => {
    const pool = new Pool({ connectionString: connection });
    const app = createServer({
      pool,
      allowedOrigin: ORIGIN,
      principal: async () => null,
    });
    try {
      const send = (b: any) =>
        app.inject({
          method: "POST",
          url: "/api/v1/telemetry/events",
          headers: { origin: ORIGIN },
          payload: b,
        });
      assert.equal(
        (
          await send(
            batch(
              null,
              Array.from({ length: BEHAVIOR_LIMITS.batchSize + 1 }, () =>
                event(),
              ),
            ),
          )
        ).statusCode,
        422,
      );
      assert.equal(
        (
          await send({
            ...batch(null),
            extra: "x".repeat(BEHAVIOR_LIMITS.bodyBytes),
          })
        ).statusCode,
        422,
      );
      let limited = false;
      for (let i = 0; i < 12; i++) {
        const result = await send(
          batch(
            null,
            Array.from({ length: 40 }, () => event()),
          ),
        );
        if (result.statusCode === 429) {
          limited = true;
          break;
        }
        assert.equal(result.statusCode, 202, result.body);
      }
      assert.ok(limited);
      assert.equal(
        (
          await pool.query(
            "SELECT count(*)::int n FROM bb_operations WHERE operation_kind LIKE '%behavior%' OR operation_kind LIKE '%telemetry%'",
          )
        ).rows[0].n,
        0,
      );
    } finally {
      await app.close();
      await pool.end();
    }
  },
);
