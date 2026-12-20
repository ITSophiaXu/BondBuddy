import {integritySourceAllowed, type IntegritySite, type IntegritySubject} from '@bondbuddy/contracts';

export const INTEGRITY_EXTENSION_PROTOCOL = 'bb-integrity-ext-v1' as const;
export const INTEGRITY_EXTENSION_PING_TIMEOUT_MS = 300;

/**
 * Sites with CAPTCHA, slider verification, or login walls that require ~2s user cooperation
 * before the extension automatically captures screenshots and continues to the next site.
 */
export const CAPTCHA_OR_LOGIN_SITE_IDS: ReadonlySet<string> = new Set([
  'csrc',
  'mofcom',
  'customs-credit',
  'industry-credit',
  'judgments',
  'execution',
  'execution-dishonest',
  'execution-debtor',
  'execution-restriction',
]);

/**
 * Sites with WAF or datacenter-IP restrictions that the local browser extension can run
 * 100% hands-free on the user's residential/office IP.
 */
export const WAF_ONLY_EXTENSION_SITE_IDS: ReadonlySet<string> = new Set([
  'customs',
  'nmpa',
  'procurement-agency',
  'procurement-dishonest',
  'shcpe',
  'baidu',
  'baidu-negative',
]);

export const STATIC_CAPTCHA_SITE_IDS: ReadonlySet<string> = new Set([
  'mofcom',
  'customs-credit',
  'industry-credit',
  'execution',
]);

export type IntegrityCaptchaRecognizeRequest = {
  siteId: string;
  imageBase64: string;
};

export type IntegrityCaptchaRecognizeResponse = {
  configured: boolean;
  code: string | null;
};

/**
 * Union of all extension-assisted restricted sites.
 * Selecting only sites outside this set must NEVER trigger any extension or cooperation notice.
 */
export const RESTRICTED_EXTENSION_SITE_IDS: ReadonlySet<string> = new Set([
  ...CAPTCHA_OR_LOGIN_SITE_IDS,
  ...WAF_ONLY_EXTENSION_SITE_IDS,
]);

export function isRestrictedExtensionSite(siteId: string): boolean {
  return RESTRICTED_EXTENSION_SITE_IDS.has(siteId);
}

export function isCaptchaOrLoginSite(siteId: string): boolean {
  return CAPTCHA_OR_LOGIN_SITE_IDS.has(siteId);
}

export function getRestrictedSelectedSites(
  siteIds: readonly string[],
  sites: readonly Pick<IntegritySite, 'id' | 'name'>[],
): { id: string; name: string; kind: 'captcha_or_login' | 'waf_only' }[] {
  const byId = new Map(sites.map((site) => [site.id, site.name]));
  const result: { id: string; name: string; kind: 'captcha_or_login' | 'waf_only' }[] = [];
  for (const id of siteIds) {
    if (CAPTCHA_OR_LOGIN_SITE_IDS.has(id)) {
      result.push({ id, name: byId.get(id) ?? id, kind: 'captcha_or_login' });
    } else if (WAF_ONLY_EXTENSION_SITE_IDS.has(id)) {
      result.push({ id, name: byId.get(id) ?? id, kind: 'waf_only' });
    }
  }
  return result;
}

export function shouldPromptExtensionInstall(
  siteIds: readonly string[],
  extensionAvailable: boolean,
  dismissedForSession: boolean,
): boolean {
  if (extensionAvailable || dismissedForSession) return false;
  return siteIds.some((id) => RESTRICTED_EXTENSION_SITE_IDS.has(id));
}

export type RestrictedSiteNotice =
  | { kind: 'none' }
  | {
      kind: 'install_prompt';
      restrictedSites: { id: string; name: string; kind: 'captcha_or_login' | 'waf_only' }[];
      captchaSites: { id: string; name: string }[];
      wafSites: { id: string; name: string }[];
    }
  | {
      kind: 'cooperation_only';
      captchaSites: { id: string; name: string }[];
    };

/**
 * Determine which inline notice (if any) to show in the site selection area:
 * - Normal sites only -> 'none' (zero nagging).
 * - Any restricted site + extension absent + not dismissed -> 'install_prompt' (with CAPTCHA expectation if applicable).
 * - Any CAPTCHA/login site + extension installed (or install dismissed) -> 'cooperation_only' expectation notice.
 */
export function describeRestrictedSiteNotice(
  siteIds: readonly string[],
  sites: readonly Pick<IntegritySite, 'id' | 'name'>[],
  extensionAvailable: boolean,
  dismissedForSession: boolean,
): RestrictedSiteNotice {
  const restrictedSites = getRestrictedSelectedSites(siteIds, sites);
  if (!restrictedSites.length) return { kind: 'none' };
  const captchaSites = restrictedSites.filter((s) => s.kind === 'captcha_or_login').map(({ id, name }) => ({ id, name }));
  const wafSites = restrictedSites.filter((s) => s.kind === 'waf_only').map(({ id, name }) => ({ id, name }));

  if (!extensionAvailable && !dismissedForSession) {
    return { kind: 'install_prompt', restrictedSites, captchaSites, wafSites };
  }
  if (captchaSites.length) {
    return { kind: 'cooperation_only', captchaSites };
  }
  return { kind: 'none' };
}

export type IntegrityExtensionJob = {
  jobId: string;
  siteId: string;
  siteName: string;
  url: string;
  subjectName: string;
  query: string;
  minPages: number;
  requiresCooperation: boolean;
};

export type IntegrityExtensionBatchJob = {
  batchId: string;
  jobs: IntegrityExtensionJob[];
};

export type IntegrityExtensionCapture = {
  page: number;
  dataUrl: string;
  url: string;
  title: string;
  queried_at: string;
  text_excerpt: string;
  captureMode?: 'native_pixel' | 'fallback_snapshot';
};

export type IntegrityExtensionState =
  | { available: false }
  | { available: true; version: string };

export type IntegrityExtensionIncomingMessage =
  | { type: 'PONG'; requestId: string; ready: true; version: string }
  | { type: 'CAPTURE_STATUS'; jobId: string; stage: string; message: string }
  | { type: 'CAPTURE_PAGE'; jobId: string; batchId?: string; capture: IntegrityExtensionCapture }
  | { type: 'CAPTURE_DONE'; jobId: string; totalPages: number; lastUrl: string; completedAt: string }
  | { type: 'CAPTURE_CANCELLED'; jobId: string; reason: string }
  | { type: 'CAPTURE_ERROR'; jobId: string; message: string }
  | { type: 'BATCH_PROGRESS'; batchId: string; jobId: string; index: number; total: number; stage: string; message: string }
  | { type: 'BATCH_ITEM_DONE'; batchId: string; jobId: string; totalPages: number; lastUrl: string; completedAt: string }
  | { type: 'BATCH_ITEM_SKIPPED'; batchId: string; jobId: string; reason: string }
  | { type: 'BATCH_DONE'; batchId: string; completedCount: number; skippedCount: number; completedAt: string }
  | { type: 'BATCH_CANCELLED'; batchId: string; reason: string }
  | { type: 'BATCH_ERROR'; batchId: string; message: string }
  | { type: 'RECOGNIZE_CAPTCHA'; requestId: string; siteId: string; imageBase64: string };

export type IntegrityExtensionCaptureResult =
  | { status: 'completed'; captures: IntegrityExtensionCapture[]; lastUrl: string; completedAt: string }
  | { status: 'cancelled'; reason: string; captures: IntegrityExtensionCapture[] };

export type IntegrityExtensionBatchResult =
  | {
      status: 'completed';
      completedCount: number;
      skippedCount: number;
      capturesByJobId: Map<string, IntegrityExtensionCapture[]>;
      completedAt: string;
    }
  | {
      status: 'cancelled';
      reason: string;
      capturesByJobId: Map<string, IntegrityExtensionCapture[]>;
    };

export type WindowMessageTarget = {
  location: { origin: string };
  postMessage(message: unknown, targetOrigin: string): void;
  addEventListener(type: 'message', listener: (event: MessageEvent) => void): void;
  removeEventListener(type: 'message', listener: (event: MessageEvent) => void): void;
};

const MULTI_PAGE_SITE_IDS = new Set(['baidu', 'baidu-negative', 'judgments']);

/**
 * Direct search-entry URLs for portals whose root homepage is a news portal that requires
 * an extra navigation step before reaching the official search & CAPTCHA page.
 */
function resolveExtensionEntryUrl(siteId: string, rawUrl: string, query: string): string {
  if (siteId === 'baidu-negative' || siteId === 'baidu') {
    return `https://www.baidu.com/s?wd=${encodeURIComponent(query)}`;
  }
  if (siteId === 'mofcom') {
    try {
      const parsed = new URL(rawUrl);
      if (parsed.hostname === 'www.mofcom.gov.cn' && (parsed.pathname === '/' || parsed.pathname === '')) {
        return 'https://search.mofcom.gov.cn/';
      }
    } catch {
      // Fall through to validation below.
    }
  }
  return rawUrl;
}

function isHttpUrl(value: string): boolean {
  try {
    const parsed = new URL(value);
    return parsed.protocol === 'http:' || parsed.protocol === 'https:';
  } catch {
    return false;
  }
}

/**
 * Construct a strictly bounded job payload for the local browser extension.
 * Never includes personal identifiers, roles, cookies, or credentials.
 */
export function buildIntegrityExtensionJob(
  subject: Pick<IntegritySubject, 'name' | 'kind'>,
  site: Pick<IntegritySite, 'id' | 'name' | 'links' | 'queryTerms'>,
  options: { jobId?: string; url?: string; minPages?: number } = {},
): IntegrityExtensionJob {
  const subjectName = subject.name.trim();
  const siteId = site.id.trim();
  const siteName = site.name.trim();
  const query = site.queryTerms?.length ? [subjectName, ...site.queryTerms].join(' ') : subjectName;
  const url = resolveExtensionEntryUrl(siteId, (options.url ?? site.links[0]?.url ?? '').trim(), query);
  if (!subjectName) throw new Error('核查对象名称不能为空。');
  if (!siteId || !siteName) throw new Error('核查网站信息不完整。');
  if (!isHttpUrl(url)) throw new Error('核查网站链接无效。');
  const minPages = options.minPages ?? (MULTI_PAGE_SITE_IDS.has(siteId) ? 2 : 1);
  return {
    jobId: options.jobId ?? crypto.randomUUID(),
    siteId,
    siteName,
    url,
    subjectName,
    query,
    minPages: Number.isInteger(minPages) && minPages >= 1 && minPages <= 20 ? minPages : 1,
    requiresCooperation: isCaptchaOrLoginSite(siteId),
  };
}

/**
 * Construct a strictly bounded batch job payload for one-click hands-free execution.
 * Stably prioritizes CAPTCHA/login sites (requiresCooperation=true) FIRST so the user
 * finishes brief cooperation up front and can walk away for all remaining hands-free sites.
 * Every job item passes through buildIntegrityExtensionJob so personal identifiers can never leak.
 */
export function buildIntegrityExtensionBatchJob(
  items: readonly {
    subject: Pick<IntegritySubject, 'name' | 'kind'>;
    site: Pick<IntegritySite, 'id' | 'name' | 'links' | 'queryTerms'>;
    jobId?: string;
    url?: string;
    minPages?: number;
  }[],
  batchId?: string,
): IntegrityExtensionBatchJob {
  if (!items.length) throw new Error('没有可自动核查的受限网站。');
  const built = items.map((item) =>
    buildIntegrityExtensionJob(item.subject, item.site, {
      jobId: item.jobId,
      url: item.url,
      minPages: item.minPages,
    }),
  );
  const cooperationFirst = built.filter((job) => job.requiresCooperation);
  const handsFreeAfter = built.filter((job) => !job.requiresCooperation);
  return {
    batchId: batchId ?? crypto.randomUUID(),
    jobs: [...cooperationFirst, ...handsFreeAfter],
  };
}

export function batchCooperationProgress(
  jobs: readonly Pick<IntegrityExtensionJob, 'jobId' | 'requiresCooperation'>[],
  finishedJobIds: ReadonlySet<string>,
): { remainingCooperation: number; remainingHandsFree: number; message: string } {
  const remaining = jobs.filter((job) => !finishedJobIds.has(job.jobId));
  const remainingCooperation = remaining.filter((job) => job.requiresCooperation).length;
  const remainingHandsFree = remaining.length - remainingCooperation;
  if (remainingCooperation > 0) {
    return {
      remainingCooperation,
      remainingHandsFree,
      message: `优先处理需配合验证的网站（剩余 ${remainingCooperation} 站），完成后剩余网站将全自动运行，您可随时离开。`,
    };
  }
  if (remainingHandsFree > 0) {
    return {
      remainingCooperation: 0,
      remainingHandsFree,
      message: `需配合的网站已全部完成！剩余 ${remainingHandsFree} 个受限官网正在自动查询与截屏，您现在可以去做其他工作。`,
    };
  }
  return { remainingCooperation: 0, remainingHandsFree: 0, message: '' };
}

export function shouldAutoStartRestrictedBatch(input: {
  operation: 'check' | 'export';
  done: boolean;
  extensionAvailable: boolean;
  writable: boolean;
  restrictedCount: number;
  alreadyAutoStarted: boolean;
}): boolean {
  return (
    input.operation === 'check' &&
    !input.done &&
    input.extensionAvailable &&
    input.writable &&
    input.restrictedCount > 0 &&
    !input.alreadyAutoStarted
  );
}

export function resolveIntegrityExtensionStoreUrl(options: {
  edgeUrl?: string;
  chromeUrl?: string;
  userAgent?: string;
} = {}): string | null {
  const clean = (value?: string) => {
    const trimmed = (value ?? '').trim();
    if (!trimmed) return null;
    try {
      const parsed = new URL(trimmed);
      return parsed.protocol === 'https:' ? parsed.toString() : null;
    } catch {
      return null;
    }
  };
  const edge = clean(options.edgeUrl);
  const chrome = clean(options.chromeUrl);
  const isEdge = /Edg\//i.test(options.userAgent ?? '');
  return isEdge ? (edge ?? chrome) : (chrome ?? edge);
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return !!value && typeof value === 'object' && !Array.isArray(value);
}

function parseCapture(raw: unknown): IntegrityExtensionCapture | null {
  if (!isRecord(raw)) return null;
  if (
    typeof raw.page !== 'number' ||
    !Number.isInteger(raw.page) ||
    raw.page < 1 ||
    raw.page > 20 ||
    typeof raw.dataUrl !== 'string' ||
    !raw.dataUrl.startsWith('data:image/png;base64,') ||
    typeof raw.url !== 'string' ||
    !isHttpUrl(raw.url) ||
    typeof raw.title !== 'string' ||
    typeof raw.queried_at !== 'string' ||
    !Number.isFinite(Date.parse(raw.queried_at)) ||
    typeof raw.text_excerpt !== 'string'
  ) {
    return null;
  }
  const captureMode =
    raw.captureMode === 'native_pixel' || raw.captureMode === 'fallback_snapshot' ? raw.captureMode : undefined;
  return {
    page: raw.page,
    dataUrl: raw.dataUrl,
    url: raw.url,
    title: raw.title.slice(0, 200),
    queried_at: raw.queried_at,
    text_excerpt: raw.text_excerpt.slice(0, 2000),
    ...(captureMode ? { captureMode } : {}),
  };
}

/**
 * Validate messages crossing the window.postMessage boundary from the content script.
 */
export function parseIntegrityExtensionMessage(
  event: { source: unknown; origin: string; data: unknown },
  expectedSource: unknown,
  expectedOrigin: string,
): IntegrityExtensionIncomingMessage | null {
  if (!expectedOrigin || expectedOrigin === 'null') return null;
  if (event.source !== expectedSource) return null;
  if (event.origin !== expectedOrigin) return null;
  if (!isRecord(event.data)) return null;
  if (event.data.protocol !== INTEGRITY_EXTENSION_PROTOCOL || event.data.direction !== 'ext-to-page') {
    return null;
  }

  switch (event.data.type) {
    case 'PONG':
      if (event.data.ready !== true || typeof event.data.version !== 'string' || !event.data.version.trim()) {
        return null;
      }
      return {
        type: 'PONG',
        requestId: typeof event.data.requestId === 'string' ? event.data.requestId : '',
        ready: true,
        version: event.data.version.trim(),
      };
    case 'CAPTURE_STATUS':
      if (typeof event.data.jobId !== 'string' || typeof event.data.message !== 'string') return null;
      return {
        type: 'CAPTURE_STATUS',
        jobId: event.data.jobId,
        stage: typeof event.data.stage === 'string' ? event.data.stage : 'manual_needed',
        message: event.data.message,
      };
    case 'CAPTURE_PAGE': {
      if (typeof event.data.jobId !== 'string') return null;
      const capture = parseCapture(event.data.capture);
      if (!capture) return null;
      return {
        type: 'CAPTURE_PAGE',
        jobId: event.data.jobId,
        ...(typeof event.data.batchId === 'string' ? { batchId: event.data.batchId } : {}),
        capture,
      };
    }
    case 'CAPTURE_DONE':
      if (
        typeof event.data.jobId !== 'string' ||
        typeof event.data.totalPages !== 'number' ||
        !Number.isInteger(event.data.totalPages) ||
        event.data.totalPages < 1 ||
        typeof event.data.lastUrl !== 'string' ||
        !isHttpUrl(event.data.lastUrl) ||
        typeof event.data.completedAt !== 'string'
      ) {
        return null;
      }
      return {
        type: 'CAPTURE_DONE',
        jobId: event.data.jobId,
        totalPages: event.data.totalPages,
        lastUrl: event.data.lastUrl,
        completedAt: event.data.completedAt,
      };
    case 'CAPTURE_CANCELLED':
      if (typeof event.data.jobId !== 'string') return null;
      return {
        type: 'CAPTURE_CANCELLED',
        jobId: event.data.jobId,
        reason: typeof event.data.reason === 'string' ? event.data.reason : 'cancelled',
      };
    case 'CAPTURE_ERROR':
      if (typeof event.data.jobId !== 'string' || typeof event.data.message !== 'string') return null;
      return {
        type: 'CAPTURE_ERROR',
        jobId: event.data.jobId,
        message: event.data.message,
      };
    case 'BATCH_PROGRESS':
      if (
        typeof event.data.batchId !== 'string' ||
        typeof event.data.jobId !== 'string' ||
        typeof event.data.index !== 'number' ||
        typeof event.data.total !== 'number' ||
        typeof event.data.message !== 'string'
      ) {
        return null;
      }
      return {
        type: 'BATCH_PROGRESS',
        batchId: event.data.batchId,
        jobId: event.data.jobId,
        index: event.data.index,
        total: event.data.total,
        stage: typeof event.data.stage === 'string' ? event.data.stage : 'portal_opened',
        message: event.data.message,
      };
    case 'BATCH_ITEM_DONE':
      if (
        typeof event.data.batchId !== 'string' ||
        typeof event.data.jobId !== 'string' ||
        typeof event.data.totalPages !== 'number' ||
        typeof event.data.lastUrl !== 'string' ||
        !isHttpUrl(event.data.lastUrl) ||
        typeof event.data.completedAt !== 'string'
      ) {
        return null;
      }
      return {
        type: 'BATCH_ITEM_DONE',
        batchId: event.data.batchId,
        jobId: event.data.jobId,
        totalPages: event.data.totalPages,
        lastUrl: event.data.lastUrl,
        completedAt: event.data.completedAt,
      };
    case 'BATCH_ITEM_SKIPPED':
      if (typeof event.data.batchId !== 'string' || typeof event.data.jobId !== 'string') return null;
      return {
        type: 'BATCH_ITEM_SKIPPED',
        batchId: event.data.batchId,
        jobId: event.data.jobId,
        reason: typeof event.data.reason === 'string' ? event.data.reason : 'skipped',
      };
    case 'BATCH_DONE':
      if (
        typeof event.data.batchId !== 'string' ||
        typeof event.data.completedCount !== 'number' ||
        typeof event.data.skippedCount !== 'number' ||
        typeof event.data.completedAt !== 'string'
      ) {
        return null;
      }
      return {
        type: 'BATCH_DONE',
        batchId: event.data.batchId,
        completedCount: event.data.completedCount,
        skippedCount: event.data.skippedCount,
        completedAt: event.data.completedAt,
      };
    case 'BATCH_CANCELLED':
      if (typeof event.data.batchId !== 'string') return null;
      return {
        type: 'BATCH_CANCELLED',
        batchId: event.data.batchId,
        reason: typeof event.data.reason === 'string' ? event.data.reason : 'cancelled',
      };
    case 'BATCH_ERROR':
      if (typeof event.data.batchId !== 'string' || typeof event.data.message !== 'string') return null;
      return {
        type: 'BATCH_ERROR',
        batchId: event.data.batchId,
        message: event.data.message,
      };
    case 'RECOGNIZE_CAPTCHA':
      if (
        typeof event.data.requestId !== 'string' ||
        !event.data.requestId.trim() ||
        typeof event.data.siteId !== 'string' ||
        !STATIC_CAPTCHA_SITE_IDS.has(event.data.siteId) ||
        typeof event.data.imageBase64 !== 'string' ||
        event.data.imageBase64.length === 0 ||
        event.data.imageBase64.length > 280000
      ) {
        return null;
      }
      return {
        type: 'RECOGNIZE_CAPTCHA',
        requestId: event.data.requestId.trim(),
        siteId: event.data.siteId,
        imageBase64: event.data.imageBase64,
      };
    default:
      return null;
  }
}

export class IntegrityExtensionBridge {
  private readonly target: WindowMessageTarget | null;

  constructor(target?: WindowMessageTarget | null) {
    this.target = target === undefined ? (typeof window !== 'undefined' ? window : null) : target;
  }

  ping(timeoutMs = INTEGRITY_EXTENSION_PING_TIMEOUT_MS): Promise<IntegrityExtensionState> {
    const win = this.target;
    if (!win || !win.location?.origin || win.location.origin === 'null') {
      return Promise.resolve({ available: false });
    }
    const requestId = crypto.randomUUID();
    return new Promise((resolve) => {
      let settled = false;
      const done = (state: IntegrityExtensionState) => {
        if (settled) return;
        settled = true;
        clearTimeout(timer);
        win.removeEventListener('message', onMessage);
        resolve(state);
      };
      const onMessage = (event: MessageEvent) => {
        const msg = parseIntegrityExtensionMessage(event, win, win.location.origin);
        if (msg?.type === 'PONG' && (!msg.requestId || msg.requestId === requestId)) {
          done({ available: true, version: msg.version });
        }
      };
      const timer = setTimeout(() => done({ available: false }), timeoutMs);
      win.addEventListener('message', onMessage);
      try {
        win.postMessage(
          {
            protocol: INTEGRITY_EXTENSION_PROTOCOL,
            direction: 'page-to-ext',
            type: 'PING',
            requestId,
          },
          win.location.origin,
        );
      } catch {
        done({ available: false });
      }
    });
  }

  startCapture(
    job: IntegrityExtensionJob,
    callbacks: {
      onStatus?: (stage: string, message: string) => void;
      onPage?: (capture: IntegrityExtensionCapture, allCaptures: readonly IntegrityExtensionCapture[]) => void;
    } = {},
    signal?: AbortSignal,
  ): Promise<IntegrityExtensionCaptureResult> {
    const win = this.target;
    if (!win || !win.location?.origin || win.location.origin === 'null') {
      return Promise.reject(new Error('当前环境不支持本机浏览器插件通信。'));
    }
    if (signal?.aborted) {
      return Promise.reject(new DOMException('核查已取消。', 'AbortError'));
    }

    return new Promise((resolve, reject) => {
      const captures: IntegrityExtensionCapture[] = [];
      let settled = false;

      const cleanup = () => {
        win.removeEventListener('message', onMessage);
        signal?.removeEventListener('abort', onAbort);
      };

      const finishResolve = (result: IntegrityExtensionCaptureResult) => {
        if (settled) return;
        settled = true;
        cleanup();
        resolve(result);
      };

      const finishReject = (error: Error) => {
        if (settled) return;
        settled = true;
        cleanup();
        reject(error);
      };

      const onAbort = () => {
        this.cancelCapture(job.jobId);
        finishReject(new DOMException('核查已取消。', 'AbortError'));
      };

      const onMessage = (event: MessageEvent) => {
        const msg = parseIntegrityExtensionMessage(event, win, win.location.origin);
        if (!msg || !('jobId' in msg) || msg.jobId !== job.jobId) return;

        if (msg.type === 'CAPTURE_STATUS') {
          callbacks.onStatus?.(msg.stage, msg.message);
          return;
        }
        if (msg.type === 'CAPTURE_PAGE') {
          captures.push(msg.capture);
          callbacks.onPage?.(msg.capture, [...captures]);
          return;
        }
        if (msg.type === 'CAPTURE_DONE') {
          finishResolve({
            status: 'completed',
            captures,
            lastUrl: msg.lastUrl,
            completedAt: msg.completedAt,
          });
          return;
        }
        if (msg.type === 'CAPTURE_CANCELLED') {
          finishResolve({
            status: 'cancelled',
            reason: msg.reason,
            captures,
          });
          return;
        }
        if (msg.type === 'CAPTURE_ERROR') {
          finishReject(new Error(msg.message));
        }
      };

      signal?.addEventListener('abort', onAbort, { once: true });
      win.addEventListener('message', onMessage);
      win.postMessage(
        {
          protocol: INTEGRITY_EXTENSION_PROTOCOL,
          direction: 'page-to-ext',
          type: 'START_CAPTURE',
          job: {
            jobId: job.jobId,
            siteId: job.siteId,
            siteName: job.siteName,
            url: job.url,
            subjectName: job.subjectName,
            query: job.query,
            minPages: job.minPages,
            requiresCooperation: job.requiresCooperation,
          },
        },
        win.location.origin,
      );
    });
  }

  startBatchCapture(
    batch: IntegrityExtensionBatchJob,
    callbacks: {
      onProgress?: (info: { jobId: string; index: number; total: number; stage: string; message: string }) => void;
      onItemDone?: (jobId: string, captures: readonly IntegrityExtensionCapture[]) => void;
      onItemSkipped?: (jobId: string, reason: string) => void;
    } = {},
    signal?: AbortSignal,
  ): Promise<IntegrityExtensionBatchResult> {
    const win = this.target;
    if (!win || !win.location?.origin || win.location.origin === 'null') {
      return Promise.reject(new Error('当前环境不支持本机浏览器插件通信。'));
    }
    if (signal?.aborted) {
      return Promise.reject(new DOMException('批量核查已取消。', 'AbortError'));
    }

    return new Promise((resolve, reject) => {
      const capturesByJobId = new Map<string, IntegrityExtensionCapture[]>();
      let settled = false;

      const cleanup = () => {
        win.removeEventListener('message', onMessage);
        signal?.removeEventListener('abort', onAbort);
      };

      const finishResolve = (result: IntegrityExtensionBatchResult) => {
        if (settled) return;
        settled = true;
        cleanup();
        resolve(result);
      };

      const finishReject = (error: Error) => {
        if (settled) return;
        settled = true;
        cleanup();
        reject(error);
      };

      const onAbort = () => {
        this.cancelBatchCapture(batch.batchId);
        finishReject(new DOMException('批量核查已取消。', 'AbortError'));
      };

      const onMessage = (event: MessageEvent) => {
        const msg = parseIntegrityExtensionMessage(event, win, win.location.origin);
        if (!msg) return;

        if (msg.type === 'CAPTURE_PAGE' && msg.batchId === batch.batchId) {
          const list = capturesByJobId.get(msg.jobId) ?? [];
          list.push(msg.capture);
          capturesByJobId.set(msg.jobId, list);
          return;
        }
        if (msg.type === 'BATCH_PROGRESS' && msg.batchId === batch.batchId) {
          callbacks.onProgress?.({
            jobId: msg.jobId,
            index: msg.index,
            total: msg.total,
            stage: msg.stage,
            message: msg.message,
          });
          return;
        }
        if (msg.type === 'BATCH_ITEM_DONE' && msg.batchId === batch.batchId) {
          callbacks.onItemDone?.(msg.jobId, [...(capturesByJobId.get(msg.jobId) ?? [])]);
          return;
        }
        if (msg.type === 'BATCH_ITEM_SKIPPED' && msg.batchId === batch.batchId) {
          callbacks.onItemSkipped?.(msg.jobId, msg.reason);
          return;
        }
        if (msg.type === 'BATCH_DONE' && msg.batchId === batch.batchId) {
          finishResolve({
            status: 'completed',
            completedCount: msg.completedCount,
            skippedCount: msg.skippedCount,
            capturesByJobId,
            completedAt: msg.completedAt,
          });
          return;
        }
        if (msg.type === 'BATCH_CANCELLED' && msg.batchId === batch.batchId) {
          finishResolve({
            status: 'cancelled',
            reason: msg.reason,
            capturesByJobId,
          });
          return;
        }
        if (msg.type === 'BATCH_ERROR' && msg.batchId === batch.batchId) {
          finishReject(new Error(msg.message));
        }
      };

      signal?.addEventListener('abort', onAbort, { once: true });
      win.addEventListener('message', onMessage);
      win.postMessage(
        {
          protocol: INTEGRITY_EXTENSION_PROTOCOL,
          direction: 'page-to-ext',
          type: 'START_BATCH_CAPTURE',
          batch: {
            batchId: batch.batchId,
            jobs: batch.jobs.map((job) => ({
              jobId: job.jobId,
              siteId: job.siteId,
              siteName: job.siteName,
              url: job.url,
              subjectName: job.subjectName,
              query: job.query,
              minPages: job.minPages,
              requiresCooperation: job.requiresCooperation,
            })),
          },
        },
        win.location.origin,
      );
    });
  }

  attachCaptchaRecognizer(
    handler: (req: IntegrityCaptchaRecognizeRequest) => Promise<IntegrityCaptchaRecognizeResponse>,
  ): () => void {
    const win = this.target;
    if (!win || !win.location?.origin || win.location.origin === 'null') {
      return () => {};
    }
    const onMessage = (event: MessageEvent) => {
      const msg = parseIntegrityExtensionMessage(event, win, win.location.origin);
      if (!msg || msg.type !== 'RECOGNIZE_CAPTCHA') return;
      void Promise.resolve()
        .then(() => handler({ siteId: msg.siteId, imageBase64: msg.imageBase64 }))
        .catch(() => ({ configured: false, code: null }))
        .then((res) => {
          const code =
            typeof res?.code === 'string' && /^[A-Za-z0-9]{4}$/.test(res.code.trim())
              ? res.code.trim()
              : null;
          try {
            win.postMessage(
              {
                protocol: INTEGRITY_EXTENSION_PROTOCOL,
                direction: 'page-to-ext',
                type: 'CAPTCHA_RECOGNIZE_RESULT',
                requestId: msg.requestId,
                configured: Boolean(res?.configured),
                code,
              },
              win.location.origin,
            );
          } catch {
            // Ignore postMessage failure if page navigated away.
          }
        });
    };
    win.addEventListener('message', onMessage);
    return () => {
      win.removeEventListener('message', onMessage);
    };
  }

  cancelCapture(jobId: string): void {
    const win = this.target;
    if (!win || !win.location?.origin || win.location.origin === 'null') return;
    try {
      win.postMessage(
        {
          protocol: INTEGRITY_EXTENSION_PROTOCOL,
          direction: 'page-to-ext',
          type: 'CANCEL_CAPTURE',
          jobId,
        },
        win.location.origin,
      );
    } catch {
      // Ignore best-effort cancel errors.
    }
  }

  cancelBatchCapture(batchId: string): void {
    const win = this.target;
    if (!win || !win.location?.origin || win.location.origin === 'null') return;
    try {
      win.postMessage(
        {
          protocol: INTEGRITY_EXTENSION_PROTOCOL,
          direction: 'page-to-ext',
          type: 'CANCEL_BATCH_CAPTURE',
          batchId,
        },
        win.location.origin,
      );
    } catch {
      // Ignore best-effort cancel errors.
    }
  }
}

/** Convert a data:image/png;base64,... string into a File ready for UploadRecovery. */
export function dataUrlToPngFile(dataUrl: string, filename: string): File {
  const prefix = 'data:image/png;base64,';
  if (!dataUrl.startsWith(prefix)) {
    throw new Error('仅支持 PNG 格式的插件截图。');
  }
  const base64 = dataUrl.slice(prefix.length);
  const binary = atob(base64);
  const bytes = new Uint8Array(binary.length);
  for (let i = 0; i < binary.length; i += 1) {
    bytes[i] = binary.charCodeAt(i);
  }
  const safeName = filename.toLowerCase().endsWith('.png') ? filename : `${filename}.png`;
  return new File([bytes], safeName, { type: 'image/png' });
}

export type ClipboardLikeData = {
  items?: ArrayLike<{ kind?: string; type?: string; getAsFile(): File | null }>;
  files?: ArrayLike<File>;
};

const PASTE_MIME_EXT: Record<string, string> = {
  'image/png': 'png',
  'image/jpeg': 'jpg',
  'image/jpg': 'jpg',
};

/**
 * Solution 1 fallback: extract a pasted PNG/JPG screenshot from a Ctrl+V ClipboardEvent
 * and normalize its filename so beginIntegrityUpload accepts it.
 */
export function extractClipboardImageFile(
  clipboardData: ClipboardLikeData | null | undefined,
  filenamePrefix: string,
  now = new Date(),
): File | null {
  if (!clipboardData) return null;
  let rawFile: File | null = null;

  if (clipboardData.items) {
    for (let i = 0; i < clipboardData.items.length; i += 1) {
      const item = clipboardData.items[i];
      if (!item || (item.kind && item.kind !== 'file')) continue;
      const mime = (item.type || '').toLowerCase();
      if (mime in PASTE_MIME_EXT) {
        const candidate = item.getAsFile();
        if (candidate && candidate.size > 0) {
          rawFile = candidate;
          break;
        }
      }
    }
  }

  if (!rawFile && clipboardData.files) {
    for (let i = 0; i < clipboardData.files.length; i += 1) {
      const candidate = clipboardData.files[i];
      const mime = (candidate?.type || '').toLowerCase();
      if (candidate && candidate.size > 0 && mime in PASTE_MIME_EXT) {
        rawFile = candidate;
        break;
      }
    }
  }

  if (!rawFile) return null;
  const mime = (rawFile.type || 'image/png').toLowerCase();
  const ext = PASTE_MIME_EXT[mime] ?? 'png';
  const normalizedMime = ext === 'jpg' ? 'image/jpeg' : 'image/png';
  const stamp = [
    now.getFullYear(),
    String(now.getMonth() + 1).padStart(2, '0'),
    String(now.getDate()).padStart(2, '0'),
    '-',
    String(now.getHours()).padStart(2, '0'),
    String(now.getMinutes()).padStart(2, '0'),
    String(now.getSeconds()).padStart(2, '0'),
  ].join('');
  const cleanPrefix = filenamePrefix.replace(/[^a-zA-Z0-9_-]+/g, '-').replace(/^-|-$/g, '') || 'integrity';
  return new File([rawFile], `${cleanPrefix}-paste-${stamp}.${ext}`, { type: normalizedMime });
}

export function formatDatetimeLocal(isoString: string): string {
  const parsed = new Date(isoString);
  if (!Number.isFinite(parsed.getTime())) return '';
  const pad = (n: number) => String(n).padStart(2, '0');
  return `${parsed.getFullYear()}-${pad(parsed.getMonth() + 1)}-${pad(parsed.getDate())}T${pad(parsed.getHours())}:${pad(parsed.getMinutes())}`;
}

export function buildExtensionEvidenceNote(
  siteName: string,
  subjectName: string,
  captures: readonly IntegrityExtensionCapture[],
  pageIndex = 0,
): string {
  const current = captures[pageIndex] ?? captures[0];
  if (!current) return '';
  const parts = [
    `通过本机浏览器插件在「${siteName}」查询「${subjectName}」（第 ${current.page}/${captures.length} 页）。`,
  ];
  if (current.title.trim()) {
    parts.push(`页面标题：${current.title.trim()}`);
  }
  if (current.text_excerpt.trim()) {
    parts.push(`页面摘要：${current.text_excerpt.trim().slice(0, 400)}`);
  }
  return parts.join('\n');
}

/**
 * Ensure the submitted evidence URL passes integritySourceAllowed (avoiding HTTP 422 on
 * official search subdomains like search.mofcom.gov.cn or disclosure.cpisp.shcpe.com.cn)
 * while preserving the exact redirected URL in the evidence note for full provenance.
 */
export function resolveAllowedEvidenceUrlAndNote(
  site: IntegritySite,
  capturedUrl: string,
  baseNote: string,
): { url: string; note: string } {
  if (integritySourceAllowed(site, capturedUrl)) {
    return { url: capturedUrl, note: baseNote };
  }
  const canonicalUrl = site.links[0]?.url ?? capturedUrl;
  const note =
    canonicalUrl !== capturedUrl && capturedUrl.trim()
      ? `${baseNote}\n实际访问网址：${capturedUrl.trim()}`
      : baseNote;
  return { url: canonicalUrl, note };
}

/**
 * Solution 1 fallback: copy only the subject name (never identifier) and open the official portal.
 */
export async function copySubjectAndOpenPortal(
  subjectName: string,
  url: string,
  deps: {
    writeText?: (text: string) => Promise<void>;
    openWindow?: (url: string, target: string, features: string) => unknown;
  } = {},
): Promise<{ copied: boolean; opened: boolean }> {
  const text = subjectName.trim();
  let copied = false;
  if (text) {
    try {
      if (deps.writeText) {
        await deps.writeText(text);
        copied = true;
      } else if (typeof navigator !== 'undefined' && navigator.clipboard?.writeText) {
        await navigator.clipboard.writeText(text);
        copied = true;
      }
    } catch {
      copied = false;
    }
  }
  let opened = false;
  if (isHttpUrl(url)) {
    try {
      const opener = deps.openWindow ?? ((u, t, f) => window.open(u, t, f));
      opener(url, '_blank', 'noopener,noreferrer');
      opened = true;
    } catch {
      opened = false;
    }
  }
  return { copied, opened };
}
