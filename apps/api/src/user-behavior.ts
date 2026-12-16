import type { FastifyInstance, FastifyRequest } from "fastify";
import type { Pool, PoolClient } from "pg";
import {
  schemas,
  BEHAVIOR_LIMITS,
  type BehaviorBatch,
  type BehaviorQuery,
} from "@bondbuddy/contracts";
import { digest, missing, Problem, transaction } from "./data.js";
import { audit, operatorRoles } from "./log-ops.js";

type Identity = { userId: string; csrfVerified: boolean; sessionId?: string };
type Deps = {
  db: () => Pool;
  owner: (r: FastifyRequest) => Promise<string>;
  principal: (r: FastifyRequest) => Promise<Identity | null>;
  allowedOrigin?: string;
};
const invalid = () =>
  new Problem(422, "VALIDATION_FAILED", "Invalid behavior telemetry");
const iso = (d: any) => new Date(d).toISOString();
const count = (n: any) => Number(n ?? 0);
const utc = /^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d{1,6})?Z$/;
export function behaviorRange(q: BehaviorQuery) {
  const requestedTo = q.to ? new Date(q.to) : new Date(),
    to = new Date(Math.min(+requestedTo, Date.now())),
    from = q.from ? new Date(q.from) : new Date(to.getTime() - 30 * 86400000);
  if (
    (q.from && !utc.test(q.from)) ||
    (q.to && !utc.test(q.to)) ||
    !Number.isFinite(+from) ||
    !Number.isFinite(+to) ||
    +from >= +to ||
    +to - +from > 181 * 86400000
  )
    throw invalid();
  return {
    ...q,
    from: from.toISOString(),
    to: to.toISOString(),
    limit: Number(q.limit ?? 100),
  };
}
function filters(q: ReturnType<typeof behaviorRange>) {
  const params: unknown[] = [q.from, q.to],
    where = [
      "e.received_at >= $1::timestamptz",
      "e.received_at < $2::timestamptz",
    ];
  for (const [key, column] of [
    ["user_id", "owner_user_id"],
    ["feature", "feature"],
    ["kind", "kind"],
    ["availability", "availability"],
    ["control_id", "control_id"],
  ] as const)
    if (q[key]) {
      params.push(q[key]);
      where.push("e." + column + "=$" + params.length);
    }
  if (q.actor === "authenticated") where.push("e.owner_user_id IS NOT NULL");
  if (q.actor === "anonymous") where.push("e.owner_user_id IS NULL");
  return { where: where.join(" AND "), params };
}
export function behaviorCursor(
  value: string | undefined,
  mode: string,
  filterHash: string,
): { key: string[]; to: string; from: string } | null {
  if (!value) return null;
  try {
    const b = JSON.parse(Buffer.from(value, "base64url").toString("utf8"));
    if (
      b.mode !== mode ||
      b.filter !== filterHash ||
      !Array.isArray(b.key) ||
      b.key.some((v: unknown) => typeof v !== "string" || v.length > 256) ||
      !utc.test(b.to) ||
      !utc.test(b.from)
    )
      throw 0;
    return b;
  } catch {
    throw invalid();
  }
}
const cursor = (
  mode: string,
  filter: string,
  key: string[],
  q: ReturnType<typeof behaviorRange>,
) =>
  Buffer.from(
    JSON.stringify({ mode, filter, key, from: q.from, to: q.to }),
  ).toString("base64url");
function filterFingerprint(q: BehaviorQuery) {
  const { cursor: _, limit: __, from, to, ...rest } = q;
  return digest(
    JSON.stringify(
      Object.fromEntries(
        Object.entries({ ...rest, from: from ?? null, to: to ?? null }).sort(),
      ),
    ),
  );
}
function decodeRange(raw: BehaviorQuery, mode: string) {
  const fingerprint = filterFingerprint(raw),
    prior = behaviorCursor(raw.cursor, mode, fingerprint);
  if (prior && prior.key.length !== (mode === "summary" ? 7 : 2))
    throw invalid();
  return {
    q: behaviorRange({
      ...raw,
      ...(prior ? { from: prior.from, to: prior.to } : {}),
    }),
    fingerprint,
    prior,
  };
}
function groupKey(row: any): string[] {
  return [
    row.user_id ?? "",
    row.page,
    row.feature,
    row.control_id,
    row.choice_id ?? "",
    row.kind,
    row.availability,
  ];
}
export async function readBehavior(
  client: PoolClient,
  raw: BehaviorQuery,
  mode: "summary" | "events",
  auditId: string,
) {
  const { q, fingerprint, prior } = decodeRange(raw, mode),
    f = filters(q);
  const first = await client.query(
    "SELECT min(received_at) AS first FROM bb_user_behavior_events",
  );
  const coverage = {
    first_received_at: first.rows[0].first ? iso(first.rows[0].first) : null,
    from: q.from,
    to: q.to,
    retention_days: BEHAVIOR_LIMITS.retentionDays,
    semantics: "browser_intent_not_business_success" as const,
  };
  if (mode === "events") {
    const values = [...f.params];
    let continuation = "";
    if (prior) {
      values.push(prior.key[0], prior.key[1]);
      continuation =
        " AND (e.received_at,e.event_id)<($" +
        (values.length - 1) +
        "::timestamptz,$" +
        values.length +
        ")";
      if (!utc.test(prior.key[0])) throw invalid();
    }
    values.push(q.limit + 1);
    const found = await client.query(
      "SELECT e.*,u.username,to_char(e.received_at AT TIME ZONE 'UTC','YYYY-MM-DD\"T\"HH24:MI:SS.US\"Z\"') AS cursor_time FROM bb_user_behavior_events e LEFT JOIN bb_users u ON u.id=e.owner_user_id WHERE " +
        f.where +
        continuation +
        " ORDER BY e.received_at DESC,e.event_id DESC LIMIT $" +
        values.length,
      values,
    );
    const more = found.rows.length > q.limit,
      rows = found.rows.slice(0, q.limit),
      last = rows.at(-1);
    return {
      items: rows.map((r) => ({
        event_id: r.event_id,
        session_ref: r.session_hash.trim(),
        user_id: r.owner_user_id,
        username: r.username ?? null,
        page: r.page,
        feature: r.feature,
        control_id: r.control_id,
        choice_id: r.choice_id,
        kind: r.kind,
        availability: r.availability,
        sequence: r.sequence,
        client_time: iso(r.client_time),
        received_at: iso(r.received_at),
      })),
      next_cursor:
        more && last
          ? cursor(mode, fingerprint, [last.cursor_time, last.event_id], q)
          : null,
      coverage,
      audit_id: auditId,
    };
  }
  const totals = await client.query(
    "SELECT count(*) AS events,count(DISTINCT e.owner_user_id) AS users,count(DISTINCT e.session_hash) FILTER(WHERE e.owner_user_id IS NULL) AS anonymous FROM bb_user_behavior_events e WHERE " +
      f.where,
    f.params,
  );
  const groups = await client.query(
    "SELECT count(*) AS n FROM (SELECT 1 FROM bb_user_behavior_events e WHERE " +
      f.where +
      " GROUP BY e.owner_user_id,e.page,e.feature,e.control_id,e.choice_id,e.kind,e.availability) g",
    f.params,
  );
  const values = [...f.params];
  let continuation = "";
  if (prior) {
    values.push(...prior.key);
    continuation =
      " WHERE (COALESCE(user_id,''),page,feature,control_id,COALESCE(choice_id,''),kind,availability) > (" +
      prior.key.map((_, i) => "$" + (f.params.length + i + 1)).join(",") +
      ")";
  }
  values.push(q.limit + 1);
  const result = await client.query(
    "WITH grouped AS (SELECT e.owner_user_id AS user_id,e.page,e.feature,e.control_id,e.choice_id,e.kind,e.availability,count(*) AS count,min(e.received_at) AS first_at,max(e.received_at) AS last_at FROM bb_user_behavior_events e WHERE " +
      f.where +
      " GROUP BY e.owner_user_id,e.page,e.feature,e.control_id,e.choice_id,e.kind,e.availability) SELECT g.*,u.username FROM grouped g LEFT JOIN bb_users u ON u.id=g.user_id" +
      continuation +
      " ORDER BY COALESCE(user_id,''),page,feature,control_id,COALESCE(choice_id,''),kind,availability LIMIT $" +
      values.length,
    values,
  );
  const more = result.rows.length > q.limit,
    rows = result.rows.slice(0, q.limit),
    last = rows.at(-1);
  // Loss reports are scope-wide: never pretend they can be assigned to a specific feature.
  const losses = await client.query(
    "SELECT COALESCE(sum(dropped_events),0) AS n FROM bb_user_behavior_receipts WHERE received_at >= $1 AND received_at < $2" +
      (q.user_id ? " AND owner_user_id=$3" : "") +
      (q.actor === "anonymous"
        ? " AND owner_user_id IS NULL"
        : q.actor === "authenticated"
          ? " AND owner_user_id IS NOT NULL"
          : ""),
    q.user_id ? [q.from, q.to, q.user_id] : [q.from, q.to],
  );
  return {
    items: rows.map((r) => ({
      ...r,
      username: r.username ?? null,
      count: count(r.count),
      first_at: iso(r.first_at),
      last_at: iso(r.last_at),
    })),
    next_cursor:
      more && last ? cursor(mode, fingerprint, groupKey(last), q) : null,
    total_groups: count(groups.rows[0].n),
    total_events: count(totals.rows[0].events),
    authenticated_users: count(totals.rows[0].users),
    anonymous_sessions: count(totals.rows[0].anonymous),
    dropped_events: count(losses.rows[0].n),
    coverage,
    audit_id: auditId,
  };
}
export function installUserBehaviorRoutes(app: FastifyInstance, deps: Deps) {
  let ingestActive = 0,
    readActive = 0;
  app.post(
    "/api/v1/telemetry/events",
    {
      bodyLimit: BEHAVIOR_LIMITS.bodyBytes,
      schema: {
        body: schemas.BehaviorBatchRequest,
        response: { 202: schemas.BehaviorBatchResponse },
      },
    },
    async (r, reply) => {
      reply.header("cache-control", "no-store");
      if (!deps.allowedOrigin || r.headers.origin !== deps.allowedOrigin)
        throw new Problem(403, "CSRF_DENIED", "Origin check failed");
      const b = r.body as BehaviorBatch;
      if (
        new Set(b.events.map((e) => e.event_id)).size !== b.events.length ||
        b.events.some((e) => !Number.isFinite(Date.parse(e.client_time)))
      )
        throw invalid();
      let owner: string | null = null,
        session = "anonymous:" + digest(r.ip) + ":" + b.session_id;
      if (b.expected_user_id !== null) {
        const p = await deps.principal(r);
        if (
          !p ||
          !p.csrfVerified ||
          p.userId !== b.expected_user_id ||
          !p.sessionId
        )
          throw new Problem(
            401,
            "UNAUTHENTICATED",
            "Telemetry session changed",
          );
        owner = p.userId;
        session = p.sessionId + ":" + b.session_id;
      }
      if (ingestActive >= 4) {
        reply.header("retry-after", "2");
        throw new Problem(429, "RATE_LIMITED", "Telemetry busy");
      }
      ingestActive++;
      try {
        const sessionHash = digest(session),
          source = digest(owner ? "user:" + owner : "anonymous:" + r.ip),
          batchHash = digest(
            sessionHash +
              ":" +
              b.events
                .map((e) => e.event_id)
                .sort()
                .join(","),
          );
        const result = await transaction(deps.db(), async (c) => {
          await c.query("SET LOCAL statement_timeout='2s'");
          await c.query("SET LOCAL lock_timeout='250ms'");
          const rate = await c.query(
            "INSERT INTO bb_user_behavior_rate(source_hash,window_start,event_count) VALUES($1,date_trunc('minute',clock_timestamp()),$2) ON CONFLICT(source_hash,window_start) DO UPDATE SET event_count=bb_user_behavior_rate.event_count+EXCLUDED.event_count RETURNING event_count",
            [source, b.events.length],
          );
          if (
            count(rate.rows[0].event_count) >
            (owner
              ? BEHAVIOR_LIMITS.perMinute
              : BEHAVIOR_LIMITS.anonymousPerMinute)
          )
            throw new Problem(
              429,
              "RATE_LIMITED",
              "Telemetry rate limit reached",
            );
          // UUID deduplication is scoped to the same trusted actor and tab session.
          const prior = await c.query(
            "SELECT event_id,owner_user_id,session_hash FROM bb_user_behavior_events WHERE event_id=ANY($1::text[])",
            [b.events.map((e) => e.event_id)],
          );
          if (
            prior.rows.some(
              (e) =>
                e.owner_user_id !== owner ||
                e.session_hash.trim() !== sessionHash,
            )
          )
            throw invalid();
          await c.query(
            "INSERT INTO bb_user_behavior_events(event_id,owner_user_id,session_hash,sequence,kind,page,feature,control_id,choice_id,availability,frontend_version,client_time) SELECT e.event_id,$2,$3,e.sequence,e.kind,e.page,e.feature,e.control_id,e.choice_id,e.availability,$4,e.client_time FROM jsonb_to_recordset($1::jsonb) AS e(event_id text,sequence integer,kind text,page text,feature text,control_id text,choice_id text,availability text,client_time timestamptz) ON CONFLICT(event_id) DO NOTHING",
            [JSON.stringify(b.events), owner, sessionHash, b.frontend_version],
          );
          await c.query(
            "INSERT INTO bb_user_behavior_receipts(batch_hash,owner_user_id,session_hash,dropped_events) VALUES($1,$2,$3,$4) ON CONFLICT(batch_hash) DO NOTHING",
            [batchHash, owner, sessionHash, b.dropped_events],
          );
          return {
            accepted: b.events.map((e) => e.event_id),
            received_at: new Date().toISOString(),
          };
        });
        return reply.code(202).send(result);
      } finally {
        ingestActive--;
      }
    },
  );
  for (const mode of ["summary", "events"] as const)
    app.get(
      "/api/v1/admin/behavior/" + mode,
      {
        schema: {
          querystring: schemas.BehaviorQuery,
          response: {
            200:
              mode === "summary"
                ? schemas.BehaviorSummaryResponse
                : schemas.BehaviorEventsResponse,
          },
        },
      },
      async (r, reply) => {
        const actor = await deps.owner(r);
        if (!(await operatorRoles(deps.db(), actor)).has("log_reader"))
          throw missing();
        reply.header("cache-control", "private, no-store");
        if (readActive >= 2)
          throw new Problem(
            503,
            "ADMIN_INSPECTION_BUSY",
            "Telemetry queries busy",
          );
        readActive++;
        let c: PoolClient | undefined;
        try {
          const raw = r.query as BehaviorQuery;
          decodeRange(raw, mode);
          c = await deps.db().connect();
          const auditId = await audit(c, {
            actorId: actor,
            role: "log_reader",
            purpose: "user_behavior_" + mode,
            filter: raw,
            owner: raw.user_id,
          });
          await c.query("BEGIN ISOLATION LEVEL REPEATABLE READ READ ONLY");
          await c.query("SET LOCAL statement_timeout='10s'");
          const result = await readBehavior(c, raw, mode, auditId);
          await c.query("COMMIT");
          return result;
        } finally {
          if (c) {
            await c.query("ROLLBACK").catch(() => {});
            c.release();
          }
          readActive--;
        }
      },
    );
}
export async function purgeUserBehavior(
  pool: Pool,
  now = new Date(),
  ownerScope?: string,
) {
  return transaction(pool, async (c) => {
    const rows = await c.query(
      "DELETE FROM bb_user_behavior_events WHERE event_id IN (SELECT e.event_id FROM bb_user_behavior_events e LEFT JOIN bb_users u ON u.id=e.owner_user_id WHERE ($3::text IS NULL OR e.owner_user_id=$3) AND (e.received_at < $1::timestamptz - ($2::int * interval '1 day') OR u.status='closed') ORDER BY e.received_at LIMIT 10000)",
      [now, BEHAVIOR_LIMITS.retentionDays, ownerScope ?? null],
    );
    await c.query(
      "DELETE FROM bb_user_behavior_receipts WHERE ($3::text IS NULL OR owner_user_id=$3) AND (received_at < $1::timestamptz - ($2::int * interval '1 day') OR owner_user_id IN (SELECT id FROM bb_users WHERE status='closed'))",
      [now, BEHAVIOR_LIMITS.retentionDays, ownerScope ?? null],
    );
    await c.query(
      "DELETE FROM bb_user_behavior_rate WHERE window_start < $1::timestamptz - interval '1 day'",
      [now],
    );
    return rows.rowCount ?? 0;
  });
}
