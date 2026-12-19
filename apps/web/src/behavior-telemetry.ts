import { comingSoonFeature } from "./coming-soon.js";
import {
  BEHAVIOR_CONTROLS,
  BEHAVIOR_CHOICES,
  BEHAVIOR_LIMITS,
  type BehaviorPage,
} from "@bondbuddy/contracts/behavior-metadata";
import type {BehaviorBatch,BehaviorEvent} from "@bondbuddy/contracts";
const KEY = "bb_behavior_v1";
function uuid() {
  if (typeof globalThis.crypto?.randomUUID === "function")
    return globalThis.crypto.randomUUID();
  const bytes = new Uint8Array(16);
  if (globalThis.crypto?.getRandomValues)
    globalThis.crypto.getRandomValues(bytes);
  else for (let i = 0; i < 16; i++) bytes[i] = Math.floor(Math.random() * 256);
  bytes[6] = (bytes[6] & 15) | 64;
  bytes[8] = (bytes[8] & 63) | 128;
  const hex = [...bytes].map((b) => b.toString(16).padStart(2, "0")).join("");
  return [
    hex.slice(0, 8),
    hex.slice(8, 12),
    hex.slice(12, 16),
    hex.slice(16, 20),
    hex.slice(20),
  ].join("-");
}

type Queued = { owner: string | null; event: BehaviorEvent };
type State = {
  session: string;
  sequence: number;
  lost: number;
  queue: Queued[];
  batch?: BehaviorBatch;
};
let installed = false,
  identity: () => string | null = () => null,
  state: State,
  timer: ReturnType<typeof setTimeout> | undefined,
  inflight = false,
  retry = 0,
  lastPage = "";
const controls: Record<string, { label: string; source: string }> =
  BEHAVIOR_CONTROLS;
const choices = new Set<string>(BEHAVIOR_CHOICES);
const fresh = (): State => ({
  session: uuid(),
  sequence: 0,
  lost: 0,
  queue: [],
});
function restore(): State {
  try {
    const raw = JSON.parse(sessionStorage.getItem(KEY) ?? "null");
    if (
      raw &&
      typeof raw.session === "string" &&
      /^[a-f0-9-]{36}$/i.test(raw.session) &&
      Number.isSafeInteger(raw.sequence) &&
      Number.isSafeInteger(raw.lost) &&
      raw.lost >= 0 &&
      Array.isArray(raw.queue) &&
      raw.queue.length <= BEHAVIOR_LIMITS.pending
    )
      return raw;
  } catch {}
  return fresh();
}
function save() {
  try {
    if(!state.queue.some(q=>q.owner!==null)){sessionStorage.removeItem(KEY);return;}
    sessionStorage.setItem(KEY, JSON.stringify(state));
  } catch {
    /* Storage denial never blocks a user action; the bounded in-memory queue still works. */
  }
}
export function behaviorPage(hash: string, path = "/"): BehaviorPage {
  if (path.startsWith("/admin")) return "admin";
  if (path.startsWith("/payment")) return "billing";
  const route = hash.replace(/^#\/?/, "").split("?")[0];
  if (!route || route === "tasks" || route === "dashboard") return "home";
  if (/^projects\/[^/]+\/materials\/[^/]+\/ocr$/.test(route)) return "ocr";
  if (/^projects\/[^/]+\/review/.test(route)) return "review";
  if (/^projects\/[^/]+\/files/.test(route)) return "files";
  if (/^projects\/[^/]+/.test(route)) return "update";
  if (/^artifacts\//.test(route)) return "artifact";
  const fixed: Record<string, BehaviorPage> = {
    projects: "projects",
    new: "new_project",
    update: "update",
    review: "review",
    generate: "generation",
    generation: "generation",
    consistency: "consistency",
    workpapers: "workpapers",
    materials: "workpapers",
    qa: "qa",
    integrity: "integrity",
    account: "account",
    billing: "billing",
    login: "login",
    register: "register",
    reset: "recovery",
    recovery: "recovery",
    terms: "terms",
    "data-policy": "privacy",
    "tools/pdf-word": "pdf_word",
    "admin/dashboard": "admin",
    "admin/behavior": "behavior",
    "billing/prices": "prices",
    "billing/task-refunds": "refunds",
  };
  return fixed[route] ?? (route.startsWith("payment/") ? "billing" : "unknown");
}
function currentPage() {
  return behaviorPage(location.hash, location.pathname);
}
function feature(el: Element, page: BehaviorPage): BehaviorPage {
  const soon =
    el.closest<HTMLElement>("[data-coming-soon]")?.dataset.comingSoon;
  const known: Record<string, BehaviorPage> = {
    复核募集书: "review",
    文件生成: "generation",
    文件一致性检查: "consistency",
  };
  if (soon && known[soon]) return known[soon];
  const business =
    el.getAttribute("data-business") ?? el.getAttribute("data-kind");
  if (
    business &&
    [
      "update",
      "review",
      "generation",
      "qa",
      "integrity",
      "workpapers",
    ].includes(business)
  )
    return business as BehaviorPage;
  const a = el.closest("a[href]");
  if (a instanceof HTMLAnchorElement) {
    try {
      const url = new URL(a.href, location.href);
      return url.origin === location.origin
        ? behaviorPage(url.hash, url.pathname)
        : "external";
    } catch {}
  }
  return page;
}
function choice(el: Element) {
  // Only compile-time enum tokens can leave the browser. No textContent, field text, filenames or arbitrary dataset values.
  const values = [
    el.getAttribute("data-action"),
    el.getAttribute("data-upload-action"),
    el.getAttribute("data-view"),
    el.getAttribute("data-tab"),
    el.getAttribute("data-business"),
    el.getAttribute("data-kind"),
  ];
  if (
    el instanceof HTMLSelectElement ||
    (el instanceof HTMLInputElement && ["radio", "checkbox"].includes(el.type))
  )
    values.unshift(el.value);
  for (const attr of el.attributes)
    if (
      /^data-(?:.*-)?(?:action|view|tab|business|kind|mode|type)$/.test(
        attr.name,
      )
    )
      values.push(attr.value);
  const selected = values.find(
    (v): v is (typeof BEHAVIOR_CHOICES)[number] => v !== null && choices.has(v),
  );
  if (selected) return selected;
  return [...el.attributes]
    .map((a) => "action." + a.name)
    .find((key): key is (typeof BEHAVIOR_CHOICES)[number] => choices.has(key));
}
function collect(
  kind: BehaviorEvent["kind"],
  el?: Element,
  page?: BehaviorPage,
) {
  if (!installed) return;
  try {
    const p = page ?? currentPage(),
      f = el ? feature(el, p) : p,
      id = el?.getAttribute("data-telemetry-id") ?? (el ? "unmapped" : "page");
    const anchor = el?.closest("a[href]");
    const unavailable =
      !!(
        anchor instanceof HTMLAnchorElement &&
        comingSoonFeature(new URL(anchor.href, location.href).hash)
      ) ||
      (["review", "generation", "consistency"].includes(f) && f !== p) ||
      !!el?.closest('[data-coming-soon],[data-telemetry-state="coming_soon"]') ||
      (el?.getAttribute("data-source-field") === "relation" &&
        choice(el) === "different_issuer") ||
      (el?.getAttribute("data-source-field") === "same_offering" &&
        choice(el) === "false");
    const event: BehaviorEvent = {
      event_id: uuid(),
      sequence: ++state.sequence,
      kind,
      page: p,
      feature: f,
      control_id: (id in controls
        ? id
        : "unmapped") as BehaviorEvent["control_id"],
      ...(el && choice(el) ? { choice_id: choice(el) } : {}),
      availability:
        unavailable
          ? "coming_soon"
          : kind === "disabled_click"
            ? "disabled"
            : "available",
      client_time: new Date().toISOString(),
    };
    if (state.queue.length >= BEHAVIOR_LIMITS.pending) {
      state.lost++;
      save();
      return;
    }
    state.queue.push({ owner: identity(), event });
    save();
    schedule(250);
  } catch {
    /* Advisory telemetry must not break navigation, upload, billing or logout. */
  }
}
function schedule(ms: number) {
  if (timer || inflight) return;
  timer = setTimeout(() => {
    timer = undefined;
    void flushBehavior();
  }, ms);
}
export function resetBehaviorTelemetry(){
 if(!installed)return;clearTimeout(timer);timer=undefined;state=fresh();lastPage='';retry=0;try{sessionStorage.removeItem(KEY);}catch{}
}
export function trackBehaviorPage(page?: BehaviorPage) {
  if (!installed) return;
  const p = page ?? currentPage(),
    key = String(identity()) + ":" + p + ":" + location.hash;
  if (key === lastPage) return;
  lastPage = key;
  collect("page_view", undefined, p);
}
export async function flushBehavior(keepalive = false) {
  if (!installed || inflight || !state.queue.length) return;
  clearTimeout(timer);
  timer = undefined;
  inflight = true;
  try {
    if (!state.batch) {
      const owner = state.queue[0].owner;
      state.batch = {
        session_id: state.session,
        expected_user_id: owner,
        frontend_version:
          import.meta.env.VITE_BB_FRONTEND_VERSION ?? "web-behavior-v1",
        dropped_events: state.lost,
        events: state.queue
          .filter((q) => q.owner === owner)
          .slice(0, BEHAVIOR_LIMITS.batchSize)
          .map((q) => q.event),
      };
      save();
    }
    const batch = state.batch;
    // Old-account events are discarded, never relabelled as actions by the new account.
    if (
      batch.expected_user_id !== null &&
      batch.expected_user_id !== identity()
    ) {
      dropBatch(batch);
      retry = 0;
      return;
    }
    const csrf = document.cookie
      .split("; ")
      .find((v) => v.startsWith("bb_csrf="))
      ?.slice(8);
    const response = await fetch("/api/v1/telemetry/events", {
      method: "POST",
      credentials: "same-origin",
      cache: "no-store",
      keepalive,
      headers: {
        "Content-Type": "application/json",
        ...(csrf ? { "X-BB-CSRF": csrf } : {}),
      },
      body: JSON.stringify(batch),
      signal: AbortSignal.timeout(8000),
    });
    if(state.session!==batch.session_id)return;
    if (response.ok) {
      const result = await response.json();
      if (
        !Array.isArray(result.accepted) ||
        batch.events.some((e) => !result.accepted.includes(e.event_id))
      )
        throw Error("Telemetry acknowledgement incomplete");
      const ids = new Set(batch.events.map((e) => e.event_id));
      state.queue = state.queue.filter((q) => !ids.has(q.event.event_id));
      state.lost = Math.max(0, state.lost - batch.dropped_events);
      state.batch = undefined;
      retry = 0;
      save();
    } else if ([400, 401, 403, 413, 422].includes(response.status)) {
      dropBatch(batch);
      retry = 0;
    } else {
      retry = Math.min(60000, Math.max(1000, retry * 2));
    }
  } catch {
    retry = Math.min(60000, Math.max(1000, retry * 2));
  } finally {
    inflight = false;
    if (state.queue.length) schedule(retry || 250);
  }
}
function dropBatch(batch: BehaviorBatch) {
  const ids = new Set(batch.events.map((e) => e.event_id));
  state.queue = state.queue.filter((q) => !ids.has(q.event.event_id));
  state.lost += batch.events.length;
  state.batch = undefined;
  save();
}
export function installBehaviorTelemetry(getIdentity: () => string | null) {
  if (installed) return;
  installed = true;
  identity = getIdentity;
  state = restore();
  const actionable =
    'a[href],button,input,select,textarea,summary,[role="button"],[role="tab"],[role="menuitem"],[role="switch"]';
  const element = (e: Event) =>
    e.target instanceof Element ? e.target.closest(actionable) : null;
  window.addEventListener(
    "click",
    (e) => {
      if (!e.isTrusted) return;
      const el = element(e);
      if (!el || el.matches(':disabled,[aria-disabled="true"]')) return;
      if (
        el instanceof HTMLInputElement &&
        !["radio", "checkbox", "button", "submit", "reset", "file"].includes(
          el.type,
        )
      )
        return;
      if (el instanceof HTMLTextAreaElement || el instanceof HTMLSelectElement)
        return;
      collect("click", el);
      const id = el.getAttribute("data-telemetry-id") ?? "";
      if (/退出/.test(controls[id]?.label ?? "")) void flushBehavior(true);
    },
    true,
  );
  window.addEventListener(
    "pointerdown",
    (e) => {
      if (!e.isTrusted) return;
      const el = element(e);
      if (el?.matches(':disabled,[aria-disabled="true"]'))
        collect("disabled_click", el);
    },
    true,
  );
  window.addEventListener(
    "submit",
    (e) => {
      if (e.isTrusted && e.target instanceof HTMLFormElement) {
        collect("submit", e.target);
        void flushBehavior(true);
      }
    },
    true,
  );
  window.addEventListener(
    "change",
    (e) => {
      if (
        e.isTrusted &&
        e.target instanceof Element &&
        e.target.matches("input,select,textarea")
      )
        collect("change", e.target);
    },
    true,
  );
  window.addEventListener("pagehide", () => {
    save();
    void flushBehavior(true);
  });
  document.addEventListener("visibilitychange", () => {
    if (document.visibilityState === "hidden") void flushBehavior(true);
  });
  window.addEventListener("online", () => {
    retry = 0;
    void flushBehavior();
  });
  if (state.queue.length) schedule(250);
}
