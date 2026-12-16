import { test, expect, type Page } from "@playwright/test";
import { randomUUID } from "node:crypto";
import { readFile } from "node:fs/promises";
import { Pool } from "pg";
import { BEHAVIOR_CONTROLS } from "@bondbuddy/contracts";
import { createServer } from "../../api/dist/server.js";
import { isolatedTestDatabase } from "../../api/dist/test-database.js";
import { grantOperator } from "../../api/dist/log-ops.js";
import {
  fixture,
  install,
  assertFixture,
} from "./authoring-source-guide-fixtures";
const connection = await isolatedTestDatabase(undefined, "behavior-browser");
test.skip(!connection, "Requires isolated local BB_TEST_DATABASE_URL");
let pool: Pool, app: ReturnType<typeof createServer>;
const a = "synthetic-source-guide-owner",
  b = "synthetic-behavior-owner-b";
let active: string | null = a;
const origin = process.env.BB_E2E_BASE_URL ?? "http://127.0.0.1:5173";
const control = Object.entries(BEHAVIOR_CONTROLS).find(([,v])=>v.label.startsWith('复核募集书'))![0];
const requests: any[] = [];
let loseAck = false;
test.beforeAll(async () => {
  if (!connection) return;
  pool = new Pool({ connectionString: connection });
  for (const [id, name] of [
    [a, "synthetic_behavior_a"],
    [b, "synthetic_behavior_b"],
  ])
    await pool.query("INSERT INTO bb_users(id,username) VALUES($1,$2)", [
      id,
      name,
    ]);
  await grantOperator(pool, {
    userId: a,
    role: "log_reader",
    grantedBy: "synthetic-browser-test",
    reasonCode: "synthetic_test",
  });
  app = createServer({
    pool,
    allowedOrigin: origin,
    principal: async () =>
      active
        ? {
            userId: active,
            csrfVerified: true,
            sessionId: "synthetic-session-" + active,
          }
        : null,
  });
});
test.afterAll(async () => {
  if (app) await app.close();
  if (pool) await pool.end();
});
test.beforeEach(async () => {
  active = a;
  loseAck = false;
  requests.length = 0;
  await pool.query("DELETE FROM bb_user_behavior_events");
  await pool.query("DELETE FROM bb_user_behavior_receipts");
});
async function wire(page: Page) {
  await page.route("**/api/v1/telemetry/events", async (route) => {
    const payload = route.request().postDataJSON();
    requests.push(payload);
    const response = await app.inject({
      method: "POST",
      url: "/api/v1/telemetry/events",
      headers: { origin },
      payload,
    });
    if (loseAck) {
      loseAck = false;
      await route.fulfill({
        status: 503,
        body: "simulated lost acknowledgement",
      });
      return;
    }
    await route.fulfill({
      status: response.statusCode,
      headers: { "content-type": "application/json" },
      body: response.body,
    });
  });
}
async function harness(page: Page) {
  await wire(page);
  await page.route("**/behavior-harness*", (route) =>
    route.fulfill({
      contentType: "text/html",
      body:
        '<!doctype html><html><body><a id="review" data-telemetry-id="' +
        control +
        '" href="#review">复核募集书</a><button id="normal" data-telemetry-id="' +
        control +
        '">普通入口</button><button id="disabled" disabled data-telemetry-id="' +
        control +
        '">不可操作</button><form data-telemetry-id="' +
        control +
        '"><input name="password" type="password" data-telemetry-id="' +
        control +
        '"><input type="file" id="file" data-telemetry-id="' +
        control +
        '"><button id="submit" data-telemetry-id="' +
        control +
        '">提交</button></form></body></html>',
    }),
  );
  await page.goto("/behavior-harness#tasks");
  await page.evaluate(
    async ({ owner }) => {
      (window as any).behaviorOwner = owner;
      const telemetryPath = "/src/behavior-telemetry.ts";
      const telemetry = await import(telemetryPath);
      (window as any).behaviorTelemetry = telemetry;
      telemetry.installBehaviorTelemetry(() => (window as any).behaviorOwner);
      telemetry.trackBehaviorPage();
      const soonPath = "/src/coming-soon.ts";
      const soon = await import(soonPath);
      soon.installComingSoon();
      document
        .querySelector("form")!
        .addEventListener("submit", (e) => e.preventDefault());
    },
    { owner: a },
  );
}
async function rows() {
  return (
    await pool.query(
      "SELECT * FROM bb_user_behavior_events ORDER BY received_at,event_id",
    )
  ).rows;
}
async function flush(page: Page) {
  await page.evaluate(() => (window as any).behaviorTelemetry.flushBehavior());
}
test("real click → capture before coming-soon interceptor → Fastify → PG → correct per-user counts", async ({
  page,
}) => {
  await harness(page);
  for (let i = 0; i < 2; i++) {
    await page.locator("#review").click();
    await expect(page.getByRole("dialog")).toBeVisible();
    await page.getByRole("button", { name: "知道了" }).click();
  }
  await flush(page);
  await expect
    .poll(
      async () =>
        (await rows()).filter(
          (r) => r.feature === "review" && r.kind === "click",
        ).length,
    )
    .toBe(2);
  const clicks = (await rows()).filter(
    (r) => r.feature === "review" && r.kind === "click",
  );
  expect(
    clicks.every(
      (r) => r.owner_user_id === a && r.availability === "coming_soon",
    ),
  ).toBe(true);
  expect(await page.evaluate(() => location.hash)).toBe("#tasks");
  const result = await app.inject({
    method: "GET",
    url: "/api/v1/admin/behavior/summary?feature=review&kind=click",
  });
  expect(result.statusCode).toBe(200);
  expect(result.json().total_events).toBe(2);
  expect(result.json().items[0].username).toBe("synthetic_behavior_a");
});
test("form, file and disabled attempts are captured; secrets and filename never enter payloads", async ({
  page,
}) => {
  await harness(page);
  await page.locator("[name=password]").fill("Private-password-907");
  await page
    .locator("#file")
    .setInputFiles({
      name: "客户机密文件.docx",
      mimeType: "application/octet-stream",
      buffer: Buffer.from("PRIVATE_CONTENT_883"),
    });
  await page.locator("#submit").click();
  await page.locator("#disabled").click({ force: true });
  await flush(page);
  await expect
    .poll(async () => (await rows()).some((r) => r.kind === "submit"))
    .toBe(true);
  await expect
    .poll(async () => (await rows()).some((r) => r.kind === "disabled_click"))
    .toBe(true);
  await expect
    .poll(async () => (await rows()).some((r) => r.kind === "change"))
    .toBe(true);
  for (const forbidden of [
    "Private-password-907",
    "客户机密文件",
    "PRIVATE_CONTENT_883",
    "password=",
  ])
    expect(JSON.stringify(requests)).not.toContain(forbidden);
});
test("lost acknowledgement retries original IDs without double counting; anonymous and switched users stay separate", async ({
  page,
}) => {
  await harness(page);
  await flush(page);
  loseAck = true;
  await page.locator("#normal").click();
  await flush(page);
  await expect
    .poll(
      async () =>
        requests.filter((r) => r.events.some((e: any) => e.kind === "click"))
          .length,
      { timeout: 10000 },
    )
    .toBeGreaterThanOrEqual(2);
  expect((await rows()).filter((r) => r.kind === "click").length).toBe(1);
  active = b;
  await page.evaluate((owner) => ((window as any).behaviorOwner = owner), b);
  await page.locator("#normal").click();
  await flush(page);
  await expect
    .poll(
      async () => (await rows()).filter((r) => r.owner_user_id === b).length,
    )
    .toBe(1);
  active = null;
  await page.evaluate(() => ((window as any).behaviorOwner = null));
  await page.locator("#normal").click();
  await flush(page);
  await expect
    .poll(
      async () => (await rows()).filter((r) => r.owner_user_id === null).length,
    )
    .toBe(1);
  const loginClick = (await rows()).find(
    (r) => r.owner_user_id === a && r.kind === "click",
  );
  expect(loginClick).toBeTruthy();
});
test("actual admin page filters and exports complete real PG aggregates", async ({
  page,
}) => {
  const s = fixture();
  await install(page, s);
  await wire(page);
  await page.route("**/api/v1/admin/behavior/**", async (route) => {
    const response = await app.inject({
      method: "GET",
      url:
        new URL(route.request().url()).pathname +
        new URL(route.request().url()).search,
      headers: { origin },
    });
    await route.fulfill({
      status: response.statusCode,
      headers: { "content-type": "application/json" },
      body: response.body,
    });
  });
  const event = {
    event_id: randomUUID(),
    sequence: 1,
    kind: "click",
    page: "home",
    feature: "review",
    control_id: control,
    availability: "coming_soon",
    client_time: new Date().toISOString(),
  };
  const posted = await app.inject({
    method: "POST",
    url: "/api/v1/telemetry/events",
    headers: { origin },
    payload: {
      session_id: randomUUID(),
      expected_user_id: a,
      frontend_version: "synthetic-test-v1",
      dropped_events: 0,
      events: [event, { ...event, event_id: randomUUID(), sequence: 2 }],
    },
  });
  expect(posted.statusCode).toBe(202);
  await page.goto("/#/admin/behavior");
  await expect(
    page.getByRole("heading", { name: "用户行为统计", exact: true }),
  ).toBeVisible();
  await expect(page.locator("table")).toContainText("synthetic_behavior_a");
  await page.locator("[name=feature]").selectOption("review");
  await page.getByRole("button", { name: "查询", exact: true }).click();
  await expect(page.locator("table")).toContainText("复核募集书");
  await expect(page.locator("table tbody tr")).toHaveCount(1);
  await expect(page.locator("table tbody tr")).toContainText("2");
  const download = page.waitForEvent("download");
  await page.getByRole("button", { name: "导出完整汇总 CSV" }).click();
  const file = await download;
  const content = await readFile((await file.path())!, "utf8");
  expect(content).toContain("synthetic_behavior_a");
  expect(content).toContain("复核募集书");
  expect(content).toContain('"2"');
  if(process.env.BB_BEHAVIOR_EVIDENCE)await page.screenshot({path:process.env.BB_BEHAVIOR_EVIDENCE,fullPage:true});
  await page.locator('[data-telemetry-id="main.admin-users-upcoming"]').click({force:true});
  await page.evaluate(async()=>{const p='/src/behavior-telemetry.ts';await (await import(p)).flushBehavior();});
  await expect.poll(async()=> (await rows()).some(r=>r.control_id==='main.admin-users-upcoming'&&r.kind==='disabled_click'&&r.availability==='coming_soon')).toBe(true);
  await assertFixture(page);
});

test("missing randomUUID and denied browser storage cannot break feature entry clicks", async ({
  page,
}) => {
  await page.addInitScript(() => {
    Object.defineProperty(crypto, "randomUUID", { value: undefined });
    Storage.prototype.getItem = () => {
      throw Error("storage denied");
    };
    Storage.prototype.setItem = () => {
      throw Error("storage denied");
    };
  });
  await harness(page);
  await page.locator("#normal").click();
  await flush(page);
  await expect
    .poll(async () => (await rows()).filter((r) => r.kind === "click").length)
    .toBe(1);
});

test('standalone payment-return account link is tracked without collecting provider query data',async({page})=>{
 await wire(page);await page.route('**/api/v1/me',r=>r.fulfill({json:{user_id:a,session_status:'active'}}));
 await page.goto('/payment/alipay/return.html?private_provider_value=must-not-be-recorded');
 await expect(page.getByRole('link',{name:'返回账户查看订单'})).toBeVisible();
 await expect.poll(async()=> (await rows()).some(r=>r.page==='billing'&&r.owner_user_id===a)).toBe(true);
 await page.getByRole('link',{name:'返回账户查看订单'}).evaluate(el=>el.addEventListener('click',e=>e.preventDefault()));
 await page.getByRole('link',{name:'返回账户查看订单'}).click();await page.evaluate(async()=>{const p='/src/behavior-telemetry.ts';await (await import(p)).flushBehavior();});
 await expect.poll(async()=> (await rows()).some(r=>r.control_id==='html.payment.alipay.return.a-1'&&r.kind==='click'&&r.owner_user_id===a)).toBe(true);
 expect(JSON.stringify(requests)).not.toContain('must-not-be-recorded');expect(JSON.stringify(requests)).not.toContain('private_provider_value');
});
