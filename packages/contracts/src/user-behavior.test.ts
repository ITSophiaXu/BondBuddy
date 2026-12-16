import { test } from "node:test";
import assert from "node:assert/strict";
import { FormatRegistry } from "@sinclair/typebox";
import { Value } from "@sinclair/typebox/value";
import { userBehaviorSchemas, BEHAVIOR_CONTROLS } from "./user-behavior.js";
const event = {
  event_id: "98d8a533-4088-47be-93ed-b6e383c757ed",
  sequence: 1,
  kind: "click",
  page: "home",
  feature: "review",
  control_id: Object.keys(BEHAVIOR_CONTROLS)[0],
  availability: "coming_soon",
  client_time: "2026-12-16T00:00:00.000Z",
};
const report = {
  session_id: event.event_id,
  expected_user_id: null,
  frontend_version: "test-v1",
  dropped_events: 0,
  events: [event],
};
FormatRegistry.Set("uuid", (value) => /^[a-f0-9-]{36}$/i.test(value));
FormatRegistry.Set("date-time", (value) => Number.isFinite(Date.parse(value)));
// Value.Check requires explicit format registrations in the existing runtime; enum and privacy checks are independent of formats.
test("behavior contract uses finite safe identifiers and disallows free-text fields", () => {
  assert.equal(
    Value.Check(userBehaviorSchemas.BehaviorBatchRequest, report),
    true,
  );
  assert.equal(
    Value.Check(userBehaviorSchemas.BehaviorBatchRequest, {
      ...report,
      events: [{ ...event, control_id: "private-user-text" }],
    }),
    false,
  );
  assert.equal(
    Value.Check(userBehaviorSchemas.BehaviorBatchRequest, {
      ...report,
      events: [{ ...event, password: "secret" }],
    }),
    false,
  );
  assert.equal(
    Value.Check(userBehaviorSchemas.BehaviorQuery, {
      feature: "review",
      kind: "click",
      limit: "200",
    }),
    true,
  );
  assert.equal(
    Value.Check(userBehaviorSchemas.BehaviorQuery, {
      feature: "private-customer-name",
    }),
    false,
  );
  assert.equal(
    Value.Check(userBehaviorSchemas.BehaviorQuery, {
      url: "https://example.invalid",
    }),
    false,
  );
  assert.equal(
    Value.Check(userBehaviorSchemas.BehaviorQuery, { limit: "201" }),
    false,
  );
  assert.ok(Object.keys(BEHAVIOR_CONTROLS).length > 1000);
});
