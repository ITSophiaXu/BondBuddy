import {
  BEHAVIOR_CONTROLS,
  BEHAVIOR_PAGES,
  BEHAVIOR_CHOICE_LABELS,
  type BehaviorPage,
  type BehaviorSummary,
  type BehaviorEvents,
} from "@bondbuddy/contracts";
import { ApiClient, ApiError, friendlyError } from "./api.js";
import { esc } from "./ui.js";
const date = (v: string) =>
  new Intl.DateTimeFormat("zh-CN", {
    timeZone: "Asia/Shanghai",
    dateStyle: "medium",
    timeStyle: "short",
  }).format(new Date(v));
const kinds: Record<string, string> = {
  click: "点击入口",
  submit: "提交表单",
  change: "更改选项或字段",
  disabled_click: "尝试点击禁用入口",
  page_view: "访问页面",
};
const availability: Record<string, string> = {
  available: "已开放",
  coming_soon: "即将上线",
  disabled: "当时不可操作",
};
const choices: Record<string, string> = {
  ...BEHAVIOR_CHOICE_LABELS,
  true: "是",
  false: "否",
  same_issuer: "同企业",
  different_issuer: "不同企业",
  retry: "重试",
  remove: "移除",
  cancel: "取消",
  replace: "替换",
  reselect: "重新选择",
  reconcile: "核对状态",
};
const controls: Record<string, { label: string; source: string }> =
  BEHAVIOR_CONTROLS;
const pages: Record<string, string> = BEHAVIOR_PAGES;
const label = (id: string) => controls[id]?.label ?? id;
function utcDay(offset = 0) {
  return new Date(Date.now() + offset * 86400000).toISOString().slice(0, 10);
}
const select = (
  name: string,
  entries: Record<string, string>,
  selected: string,
) =>
  '<select data-telemetry-id="admin-behavior.select-001" name="' +
  name +
  '"><option value="">全部</option>' +
  Object.entries(entries)
    .map(
      ([v, t]) =>
        '<option value="' +
        esc(v) +
        '"' +
        (v === selected ? " selected" : "") +
        ">" +
        esc(t) +
        "</option>",
    )
    .join("") +
  "</select>";
const csv = (v: unknown) =>
  '"' +
  String(v ?? "")
    .replace(/^[=+@-]/, "'$&")
    .replaceAll('"', '""') +
  '"';
export class AdminBehaviorPage {
  private filters = {
    from: utcDay(-29),
    to: utcDay(),
    user_id: "",
    feature: "",
    kind: "click",
    availability: "",
    actor: "all",
  };
  private summary?: BehaviorSummary;
  private events?: BehaviorEvents;
  private mode: "summary" | "events" = "summary";
  private error = "";
  private busy = false;
  private forbidden = false;
  private epoch = 0;
  private controller = new AbortController();
  private control = "";
  constructor(
    private api: ApiClient,
    private shell: (s: string, section: string) => void,
    private active: () => boolean,
  ) {}
  dispose() {
    this.epoch++;
    this.controller.abort();
  }
  async render() {
    this.draw();
    await this.load();
  }
  private query(cursor?: string, limit = 100) {
    const p = new URLSearchParams({
      from: this.filters.from + "T00:00:00.000Z",
      to: new Date(
        new Date(this.filters.to + "T00:00:00.000Z").getTime() + 86400000,
      ).toISOString(),
      limit: String(limit),
    });
    for (const [k, v] of Object.entries(this.filters))
      if (!["from", "to"].includes(k) && v) p.set(k, v);
    if (this.control) p.set("control_id", this.control);
    if (cursor) p.set("cursor", cursor);
    return "?" + p;
  }
  private async load(cursor?: string) {
    const epoch = ++this.epoch;
    this.busy = true;
    this.error = "";
    this.draw();
    try {
      const result = await this.api.request<any>(
        "GET",
        "/admin/behavior/" + this.mode + this.query(cursor),
        undefined,
        {},
        this.controller.signal,
      );
      if (!this.active() || epoch !== this.epoch) return;
      if (this.mode === "summary") this.summary = result;
      else this.events = result;
    } catch (e) {
      if (!this.active() || epoch !== this.epoch) return;
      this.forbidden = e instanceof ApiError && e.status === 404;
      this.error = friendlyError(e, "read");
    } finally {
      if (this.active() && epoch === this.epoch) {
        this.busy = false;
        this.draw();
      }
    }
  }
  private draw() {
    if (!this.active()) return;
    if (this.forbidden) {
      this.shell(
        '<h1>用户行为统计</h1><p role="alert">此账号没有日志读取权限，或该环境尚未部署此功能。</p>',
        "projects",
      );
      return;
    }
    const data = this.mode === "summary" ? this.summary : this.events,
      coverage = data?.coverage;
    this.shell(
      '<section class="admin-dashboard"><div class="admin-dashboard-page-title"><div><h1>用户行为统计</h1><p>查看哪个用户操作了什么功能、多少次，以及按时间排列的行为明细。</p></div><a data-telemetry-id="admin-behavior.a-002" class="btn secondary" href="#/admin/dashboard">返回运营看板</a></div>' +
        '<p class="notice">这里记录浏览器操作意图。点击不代表任务执行或扣费成功；未登录访客单独统计，历史未采集的行为无法补记。</p>' +
        (this.error ? '<p role="alert">' + esc(this.error) + "</p>" : "") +
        '<form data-telemetry-id="admin-behavior.form-003" data-behavior-filters class="admin-dashboard-filters admin-dashboard-filter-grid"><label class="admin-dashboard-field">开始日期（UTC）<input data-telemetry-id="admin-behavior.input-004" type="date" name="from" required value="' +
        this.filters.from +
        '"></label><label class="admin-dashboard-field">结束日期（UTC）<input data-telemetry-id="admin-behavior.input-005" type="date" name="to" required value="' +
        this.filters.to +
        '"></label><label class="admin-dashboard-field">用户 ID<input data-telemetry-id="admin-behavior.input-006" name="user_id" value="' +
        esc(this.filters.user_id) +
        '" placeholder="留空查看全部用户"></label><label class="admin-dashboard-field">功能' +
        select("feature", pages, this.filters.feature) +
        '</label><label class="admin-dashboard-field">操作' +
        select("kind", kinds, this.filters.kind) +
        '</label><label class="admin-dashboard-field">入口状态' +
        select("availability", availability, this.filters.availability) +
        '</label><label class="admin-dashboard-field">用户类型' +
        select(
          "actor",
          { all: "全部", authenticated: "已登录用户", anonymous: "未登录访客" },
          this.filters.actor,
        ) +
        '</label><button data-telemetry-id="admin-behavior.button-007" class="btn primary" ' +
        (this.busy ? "disabled" : "") +
        ">查询</button></form>" +
        (this.control
          ? "<p>限定入口：" +
            esc(label(this.control)) +
            ' <button data-telemetry-id="admin-behavior.button-008" data-behavior-clear-control>清除入口筛选</button></p>'
          : "") +
        '<p><button data-telemetry-id="admin-behavior.button-009" class="btn secondary" data-behavior-mode="summary">按用户和功能汇总</button> <button data-telemetry-id="admin-behavior.button-010" class="btn secondary" data-behavior-mode="events">操作时间线</button> <button data-telemetry-id="admin-behavior.button-011" class="btn secondary" data-behavior-export="csv" ' +
        (this.busy ? "disabled" : "") +
        '>导出完整汇总 CSV</button> <button data-telemetry-id="admin-behavior.button-012" class="btn secondary" data-behavior-export="json" ' +
        (this.busy ? "disabled" : "") +
        ">导出完整汇总 JSON</button></p>" +
        (coverage
          ? "<p>统计窗口：" +
            esc(date(coverage.from)) +
            " 至 " +
            esc(date(coverage.to)) +
            "（结束时间不含）。当前保留数据最早于 " +
            (coverage.first_received_at
              ? esc(date(coverage.first_received_at))
              : "尚无数据") +
            "；保留 " +
            coverage.retention_days +
            " 天。</p>"
          : "") +
        (this.summary && this.mode === "summary"
          ? "<p><strong>" +
            this.summary.total_events.toLocaleString() +
            " 次操作</strong> · " +
            this.summary.authenticated_users +
            " 位登录用户 · " +
            this.summary.anonymous_sessions +
            " 个访客会话 · 当前 " +
            this.summary.items.length +
            " / " +
            this.summary.total_groups +
            ' 个统计分组。</p><p class="muted">本窗口浏览器报告的未送达或丢弃事件 ' +
            this.summary.dropped_events +
            " 条（按时间与用户范围统计，不能归到具体功能）；未成功上报的其他操作数量未知。</p>"
          : "") +
        '<section class="admin-dashboard-panel"><div class="admin-dashboard-table">' +
        (this.mode === "summary" ? this.summaryTable() : this.eventsTable()) +
        "</div></section>" +
        (data?.next_cursor
          ? '<button data-telemetry-id="admin-behavior.button-013" class="btn secondary" data-behavior-more ' +
            (this.busy ? "disabled" : "") +
            ">下一页</button>"
          : "") +
        (this.busy ? '<p role="status">正在读取…</p>' : "") +
        "</section>",
      "projects",
    );
    const form = document.querySelector<HTMLFormElement>(
      "[data-behavior-filters]",
    );
    form
      ?.querySelectorAll<HTMLInputElement | HTMLSelectElement>("input,select")
      .forEach((el) => {
        el.disabled = this.busy;
      });
    form?.addEventListener("submit", (e) => {
      e.preventDefault();
      const f = new FormData(form);
      for (const k of Object.keys(
        this.filters,
      ) as (keyof typeof this.filters)[])
        this.filters[k] = String(f.get(k) ?? "");
      this.summary = undefined;
      this.events = undefined;
      void this.load();
    });
    document.querySelectorAll<HTMLElement>("[data-behavior-mode]").forEach(
      (b) =>
        (b.onclick = () => {
          this.mode = b.dataset.behaviorMode as typeof this.mode;
          void this.load();
        }),
    );
    document
      .querySelector("[data-behavior-more]")
      ?.addEventListener(
        "click",
        () => void this.load(data?.next_cursor ?? undefined),
      );
    document.querySelectorAll<HTMLElement>("[data-behavior-user]").forEach(
      (b) =>
        (b.onclick = () => {
          this.filters.user_id = b.dataset.behaviorUser ?? "";
          void this.load();
        }),
    );
    document.querySelectorAll<HTMLElement>("[data-behavior-control]").forEach(
      (b) =>
        (b.onclick = () => {
          this.control = b.dataset.behaviorControl ?? "";
          void this.load();
        }),
    );
    document
      .querySelector("[data-behavior-clear-control]")
      ?.addEventListener("click", () => {
        this.control = "";
        void this.load();
      });
    document
      .querySelectorAll<HTMLElement>("[data-behavior-export]")
      .forEach(
        (b) =>
          (b.onclick = () =>
            void this.export(b.dataset.behaviorExport as "csv" | "json")),
      );
  }
  private summaryTable() {
    const rows = this.summary?.items ?? [];
    return (
      "<table><thead><tr><th>用户</th><th>功能 / 入口</th><th>操作</th><th>状态</th><th>次数</th><th>首次 / 最近（北京时间）</th></tr></thead><tbody>" +
      rows
        .map(
          (r) =>
            "<tr><td>" +
            (r.user_id
              ? '<button data-telemetry-id="admin-behavior.button-014" class="admin-dashboard-link" data-behavior-user="' +
                esc(r.user_id) +
                '">' +
                esc(r.username ?? r.user_id) +
                '</button><small class="admin-dashboard-sub">' +
                esc(r.user_id) +
                "</small>"
              : "未登录访客") +
            "</td><td>" +
            esc(pages[r.feature]) +
            ' / <button data-telemetry-id="admin-behavior.button-015" class="admin-dashboard-link" data-behavior-control="' +
            esc(r.control_id) +
            '">' +
            esc(label(r.control_id)) +
            "</button>" +
            (r.choice_id
              ? " · " + esc(choices[r.choice_id] ?? r.choice_id)
              : "") +
            '<small class="admin-dashboard-sub">所在页面：' +
            esc(pages[r.page]) +
            "</small></td><td>" +
            esc(kinds[r.kind]) +
            "</td><td>" +
            esc(availability[r.availability]) +
            "</td><td>" +
            r.count +
            "</td><td>" +
            esc(date(r.first_at)) +
            "<br>" +
            esc(date(r.last_at)) +
            "</td></tr>",
        )
        .join("") +
      "</tbody></table>" +
      (rows.length ? "" : "<p>当前范围暂无已采集数据。</p>")
    );
  }
  private eventsTable() {
    const rows = this.events?.items ?? [];
    return (
      "<table><thead><tr><th>接收时间（北京时间）</th><th>用户</th><th>功能 / 入口</th><th>操作与状态</th><th>浏览器时间 / 会话顺序</th></tr></thead><tbody>" +
      rows
        .map(
          (r) =>
            "<tr><td>" +
            esc(date(r.received_at)) +
            "</td><td>" +
            esc(r.username ?? r.user_id ?? "未登录访客") +
            "</td><td>" +
            esc(pages[r.feature]) +
            " / " +
            esc(label(r.control_id)) +
            (r.choice_id
              ? " · " + esc(choices[r.choice_id] ?? r.choice_id)
              : "") +
            "</td><td>" +
            esc(kinds[r.kind]) +
            " / " +
            esc(availability[r.availability]) +
            "</td><td>" +
            esc(date(r.client_time)) +
            " / " +
            esc(r.session_ref.slice(0, 12)) +
            " / " +
            r.sequence +
            "</td></tr>",
        )
        .join("") +
      "</tbody></table>" +
      (rows.length ? "" : "<p>当前范围暂无已采集数据。</p>")
    );
  }
  private async export(format: "csv" | "json") {
    const epoch = ++this.epoch;
    this.busy = true;
    this.error = "";
    this.draw();
    try {
      const items: BehaviorSummary["items"] = [];
      let next: string | undefined, first: BehaviorSummary | undefined;
      do {
        const result: BehaviorSummary = await this.api.request(
          "GET",
          "/admin/behavior/summary" + this.query(next, 200),
          undefined,
          {},
          this.controller.signal,
        );
        if (!this.active() || epoch !== this.epoch) return;
        first ??= result;
        items.push(...result.items);
        next = result.next_cursor ?? undefined;
      } while (next);
      if (!first) return;
      const content =
        format === "json"
          ? JSON.stringify(
              {
                ...first,
                items,
                next_cursor: null,
                exported_at: new Date().toISOString(),
              },
              null,
              2,
            )
          : "\uFEFF" +
            [
              [
                "用户ID",
                "用户名",
                "功能",
                "入口编号",
                "入口名称",
                "所在页面",
                "操作",
                "选项",
                "状态",
                "次数",
                "首次接收时间UTC",
                "最近接收时间UTC",
              ],
              ...items.map((r) => [
                r.user_id,
                r.username,
                pages[r.feature],
                r.control_id,
                label(r.control_id),
                pages[r.page],
                kinds[r.kind],
                r.choice_id,
                availability[r.availability],
                r.count,
                r.first_at,
                r.last_at,
              ]),
            ]
              .map((row) => row.map(csv).join(","))
              .join("\r\n");
      const url = URL.createObjectURL(
          new Blob([content], {
            type:
              format === "json" ? "application/json" : "text/csv;charset=utf-8",
          }),
        ),
        a = document.createElement("a");
      a.dataset.telemetryId = "admin-behavior.runtime-016";
      a.dataset.telemetryId = "admin-behavior.export-download";
      a.href = url;
      a.download = "bondbuddy-user-behavior-" + utcDay() + "." + format;
      a.click();
      setTimeout(() => URL.revokeObjectURL(url), 1000);
    } catch (e) {
      if (this.active() && epoch === this.epoch)
        this.error = friendlyError(e, "read");
    } finally {
      if (this.active() && epoch === this.epoch) {
        this.busy = false;
        this.draw();
      }
    }
  }
}
