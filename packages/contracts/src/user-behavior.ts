import { Type, type Static, type TSchema } from "@sinclair/typebox";
import {
  BEHAVIOR_CONTROLS,
  BEHAVIOR_CHOICES,
  BEHAVIOR_CHOICE_LABELS,
} from "./behavior-catalog.js";
export {
  BEHAVIOR_CONTROLS,
  BEHAVIOR_CHOICES,
  BEHAVIOR_CHOICE_LABELS,
} from "./behavior-catalog.js";
import {BEHAVIOR_PAGES,BEHAVIOR_KINDS,BEHAVIOR_AVAILABILITY,BEHAVIOR_LIMITS,type BehaviorPage} from './behavior-metadata.js';
export * from './behavior-metadata.js';
const obj = <T extends Record<string, TSchema>>(p: T) =>
  Type.Object(p, { additionalProperties: false });
const literalEnum = <T extends string>(keys: readonly T[]) =>
  Type.String({
    pattern:
      "^(?:" +
      keys.map((k) => k.replace(/[.*+?^$\{\}()|[\]\\]/g, "\\$&")).join("|") +
      ")$",
  }) as ReturnType<typeof Type.String> & { static: T };
const id = Type.String({
  pattern: "^[A-Za-z0-9_-]{1,128}$",
  minLength: 1,
  maxLength: 128,
});
const utc = Type.String({ format: "date-time", maxLength: 40 });
const page = literalEnum(Object.keys(BEHAVIOR_PAGES) as BehaviorPage[]);
const control = literalEnum(
  Object.keys(BEHAVIOR_CONTROLS) as (keyof typeof BEHAVIOR_CONTROLS)[],
);
export const BehaviorEventSchema = obj({
  event_id: Type.String({ format: "uuid" }),
  sequence: Type.Integer({ minimum: 1, maximum: 2147483647 }),
  kind: literalEnum(BEHAVIOR_KINDS),
  page,
  feature: page,
  control_id: control,
  choice_id: Type.Optional(literalEnum(BEHAVIOR_CHOICES)),
  availability: literalEnum(BEHAVIOR_AVAILABILITY),
  client_time: utc,
});
const query = obj({
  from: Type.Optional(utc),
  to: Type.Optional(utc),
  user_id: Type.Optional(id),
  actor: Type.Optional(
    literalEnum(["all", "authenticated", "anonymous"] as const),
  ),
  feature: Type.Optional(page),
  kind: Type.Optional(literalEnum(BEHAVIOR_KINDS)),
  availability: Type.Optional(literalEnum(BEHAVIOR_AVAILABILITY)),
  control_id: Type.Optional(control),
  cursor: Type.Optional(Type.String({ maxLength: 2048 })),
  limit: Type.Optional(
    Type.String({ pattern: "^(?:[1-9][0-9]?|1[0-9]{2}|200)$" }),
  ),
});
const row = obj({
  user_id: Type.Union([id, Type.Null()]),
  username: Type.Union([Type.String(), Type.Null()]),
  page,
  feature: page,
  control_id: control,
  choice_id: Type.Union([Type.String(), Type.Null()]),
  kind: literalEnum(BEHAVIOR_KINDS),
  availability: literalEnum(BEHAVIOR_AVAILABILITY),
  count: Type.Integer({ minimum: 0 }),
  first_at: utc,
  last_at: utc,
});
const detail = obj({
  event_id: Type.String(),
  session_ref: Type.String({ pattern: "^[a-f0-9]{64}$" }),
  user_id: Type.Union([id, Type.Null()]),
  username: Type.Union([Type.String(), Type.Null()]),
  page,
  feature: page,
  control_id: control,
  choice_id: Type.Union([Type.String(), Type.Null()]),
  kind: literalEnum(BEHAVIOR_KINDS),
  availability: literalEnum(BEHAVIOR_AVAILABILITY),
  sequence: Type.Integer(),
  client_time: utc,
  received_at: utc,
});
const coverage = obj({
  first_received_at: Type.Union([utc, Type.Null()]),
  from: utc,
  to: utc,
  retention_days: Type.Integer(),
  semantics: Type.Literal("browser_intent_not_business_success"),
});
export const userBehaviorSchemas = {
  BehaviorBatchRequest: obj({
    session_id: Type.String({ format: "uuid" }),
    expected_user_id: Type.Union([id, Type.Null()]),
    frontend_version: Type.String({
      pattern: "^[A-Za-z0-9._-]{1,64}$",
      maxLength: 64,
    }),
    dropped_events: Type.Integer({ minimum: 0, maximum: 2147483647 }),
    events: Type.Array(BehaviorEventSchema, {
      minItems: 1,
      maxItems: BEHAVIOR_LIMITS.batchSize,
    }),
  }),
  BehaviorBatchResponse: obj({
    accepted: Type.Array(Type.String(), {
      maxItems: BEHAVIOR_LIMITS.batchSize,
    }),
    received_at: utc,
  }),
  BehaviorQuery: query,
  BehaviorSummaryResponse: obj({
    items: Type.Array(row),
    next_cursor: Type.Union([Type.String(), Type.Null()]),
    total_groups: Type.Integer(),
    total_events: Type.Integer(),
    authenticated_users: Type.Integer(),
    anonymous_sessions: Type.Integer(),
    dropped_events: Type.Integer(),
    coverage,
    audit_id: Type.String(),
  }),
  BehaviorEventsResponse: obj({
    items: Type.Array(detail),
    next_cursor: Type.Union([Type.String(), Type.Null()]),
    coverage,
    audit_id: Type.String(),
  }),
} as const;
export type BehaviorEvent = Static<typeof BehaviorEventSchema>;
export type BehaviorBatch = Static<
  typeof userBehaviorSchemas.BehaviorBatchRequest
>;
export type BehaviorQuery = Static<typeof query>;
export type BehaviorSummary = Static<
  typeof userBehaviorSchemas.BehaviorSummaryResponse
>;
export type BehaviorEvents = Static<
  typeof userBehaviorSchemas.BehaviorEventsResponse
>;
