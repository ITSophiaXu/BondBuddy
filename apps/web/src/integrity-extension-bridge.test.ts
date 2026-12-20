import assert from 'node:assert/strict';
import {test} from 'node:test';
import {
  INTEGRITY_EXTENSION_PROTOCOL,
  IntegrityExtensionBridge,
  batchCooperationProgress,
  buildExtensionEvidenceNote,
  buildIntegrityExtensionBatchJob,
  buildIntegrityExtensionJob,
  copySubjectAndOpenPortal,
  dataUrlToPngFile,
  describeRestrictedSiteNotice,
  extractClipboardImageFile,
  getRestrictedSelectedSites,
  parseIntegrityExtensionMessage,
  resolveAllowedEvidenceUrlAndNote,
  resolveIntegrityExtensionStoreUrl,
  shouldAutoStartRestrictedBatch,
  shouldPromptExtensionInstall,
  type WindowMessageTarget,
} from './integrity-extension-bridge.js';

class MockWindow implements WindowMessageTarget {
  readonly location: { origin: string };
  readonly posted: { message: unknown; targetOrigin: string }[] = [];
  private listeners = new Set<(event: MessageEvent) => void>();

  constructor(origin = 'https://bondbuddy.gululai.com') {
    this.location = { origin };
  }

  postMessage(message: unknown, targetOrigin: string): void {
    this.posted.push({ message, targetOrigin });
  }

  addEventListener(_type: 'message', listener: (event: MessageEvent) => void): void {
    this.listeners.add(listener);
  }

  removeEventListener(_type: 'message', listener: (event: MessageEvent) => void): void {
    this.listeners.delete(listener);
  }

  dispatchIncoming(data: unknown, options: { source?: unknown; origin?: string } = {}): void {
    const event = {
      source: 'source' in options ? options.source : this,
      origin: options.origin ?? this.location.origin,
      data,
    } as MessageEvent;
    for (const listener of [...this.listeners]) {
      listener(event);
    }
  }
}

const TINY_PNG_DATA_URL =
  'data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII=';

test('ping detects installed extension and silently times out when absent', async () => {
  const presentWindow = new MockWindow();
  const presentBridge = new IntegrityExtensionBridge(presentWindow);
  const pingPromise = presentBridge.ping(100);
  const sent = presentWindow.posted[0]?.message as { requestId: string; type: string; protocol: string };
  assert.equal(sent.protocol, INTEGRITY_EXTENSION_PROTOCOL);
  assert.equal(sent.type, 'PING');
  presentWindow.dispatchIncoming({
    protocol: INTEGRITY_EXTENSION_PROTOCOL,
    direction: 'ext-to-page',
    type: 'PONG',
    requestId: sent.requestId,
    ready: true,
    version: '0.2.0',
  });
  assert.deepEqual(await pingPromise, { available: true, version: '0.2.0' });

  const absentWindow = new MockWindow();
  const absentBridge = new IntegrityExtensionBridge(absentWindow);
  assert.deepEqual(await absentBridge.ping(25), { available: false });
});

test('on-demand install prompt and CAPTCHA cooperation expectation follow site classification', () => {
  const catalog = [
    { id: 'tax', name: '国家税务总局' },
    { id: 'pbc', name: '中国人民银行' },
    { id: 'csrc', name: '证券期货市场失信记录查询平台' },
    { id: 'nmpa', name: '国家药品监督管理局' },
  ];

  // 1. Selecting ONLY normal sites -> ZERO install prompt and ZERO cooperation notice
  assert.equal(shouldPromptExtensionInstall(['tax', 'pbc'], false, false), false);
  assert.deepEqual(getRestrictedSelectedSites(['tax', 'pbc'], catalog), []);
  assert.deepEqual(describeRestrictedSiteNotice(['tax', 'pbc'], catalog, false, false), { kind: 'none' });
  assert.deepEqual(describeRestrictedSiteNotice(['tax', 'pbc'], catalog, true, false), { kind: 'none' });

  // 2. Selecting restricted sites when extension is absent -> install prompt with both CAPTCHA & WAF subsets
  assert.equal(shouldPromptExtensionInstall(['tax', 'csrc', 'nmpa'], false, false), true);
  const installNotice = describeRestrictedSiteNotice(['tax', 'csrc', 'nmpa'], catalog, false, false);
  assert.equal(installNotice.kind, 'install_prompt');
  if (installNotice.kind === 'install_prompt') {
    assert.deepEqual(installNotice.captchaSites, [{ id: 'csrc', name: '证券期货市场失信记录查询平台' }]);
    assert.deepEqual(installNotice.wafSites, [{ id: 'nmpa', name: '国家药品监督管理局' }]);
  }

  // 3. Selecting a CAPTCHA/login site EVEN WHEN extension IS installed -> cooperation expectation notice!
  const coopInstalled = describeRestrictedSiteNotice(['tax', 'csrc'], catalog, true, false);
  assert.deepEqual(coopInstalled, {
    kind: 'cooperation_only',
    captchaSites: [{ id: 'csrc', name: '证券期货市场失信记录查询平台' }],
  });

  // 4. Selecting ONLY a WAF-only site when extension IS installed -> no notice needed (100% hands-free)
  assert.deepEqual(describeRestrictedSiteNotice(['tax', 'nmpa'], catalog, true, false), { kind: 'none' });

  // 5. Dismissing install prompt hides install prompt, while CAPTCHA sites still show cooperation expectation
  assert.equal(shouldPromptExtensionInstall(['csrc'], false, true), false);
  assert.deepEqual(describeRestrictedSiteNotice(['csrc'], catalog, false, true), {
    kind: 'cooperation_only',
    captchaSites: [{ id: 'csrc', name: '证券期货市场失信记录查询平台' }],
  });
});

test('incoming message parser rejects foreign origins, foreign sources, and wrong protocols', () => {
  const win = new MockWindow('https://82.157.56.228');
  const validPong = {
    protocol: INTEGRITY_EXTENSION_PROTOCOL,
    direction: 'ext-to-page',
    type: 'PONG',
    requestId: 'req-1',
    ready: true,
    version: '0.2.0',
  };

  assert.equal(parseIntegrityExtensionMessage({ source: {}, origin: win.location.origin, data: validPong }, win, win.location.origin), null);
  assert.equal(parseIntegrityExtensionMessage({ source: win, origin: 'https://evil.example', data: validPong }, win, win.location.origin), null);
  assert.equal(
    parseIntegrityExtensionMessage(
      { source: win, origin: win.location.origin, data: { ...validPong, protocol: 'other-v1' } },
      win,
      win.location.origin,
    ),
    null,
  );
  assert.equal(
    parseIntegrityExtensionMessage(
      { source: win, origin: win.location.origin, data: { ...validPong, direction: 'page-to-ext' } },
      win,
      win.location.origin,
    ),
    null,
  );
  assert.deepEqual(
    parseIntegrityExtensionMessage({ source: win, origin: win.location.origin, data: validPong }, win, win.location.origin),
    { type: 'PONG', requestId: 'req-1', ready: true, version: '0.2.0' },
  );
});

test('buildIntegrityExtensionBatchJob and START_BATCH_CAPTURE never leak personal identifier and stream item completions', async () => {
  const subjectWithSecret = {
    id: 'subj-person-1',
    kind: 'person' as const,
    name: '合成人员张三',
    identifier: '110101199001011234',
    role: '董事',
    province: '北京',
    city: '北京市',
  };
  const batch = buildIntegrityExtensionBatchJob(
    [
      {
        subject: subjectWithSecret,
        site: {
          id: 'nmpa',
          name: '国家药品监督管理局',
          links: [{ label: '官网入口', url: 'https://www.nmpa.gov.cn/' }],
        },
        jobId: 'job-nmpa',
      },
      {
        subject: subjectWithSecret,
        site: {
          id: 'judgments',
          name: '中国裁判文书网',
          links: [{ label: '官网入口', url: 'https://wenshu.court.gov.cn/' }],
        },
        jobId: 'job-judgments',
      },
    ],
    'batch-001',
  );

  assert.equal(batch.jobs.length, 2);
  // Human-first priority queue: judgments (CAPTCHA/login) runs BEFORE nmpa (WAF-only)
  assert.deepEqual(
    batch.jobs.map((j) => j.siteId),
    ['judgments', 'nmpa'],
  );
  assert.equal(batch.jobs[0].requiresCooperation, true);
  assert.equal(batch.jobs[0].minPages, 2);
  assert.equal(batch.jobs[1].requiresCooperation, false);
  assert.equal(batch.jobs[1].minPages, 1);
  assert.equal(JSON.stringify(batch).includes(subjectWithSecret.identifier), false);

  const win = new MockWindow();
  const bridge = new IntegrityExtensionBridge(win);
  const completedJobs: string[] = [];
  const batchPromise = bridge.startBatchCapture(batch, {
    onItemDone: (jobId) => completedJobs.push(jobId),
  });

  const wirePayload = JSON.stringify(win.posted[0]?.message);
  assert.equal(wirePayload.includes(subjectWithSecret.identifier), false);
  assert.equal((win.posted[0]?.message as { type: string }).type, 'START_BATCH_CAPTURE');

  win.dispatchIncoming({
    protocol: INTEGRITY_EXTENSION_PROTOCOL,
    direction: 'ext-to-page',
    type: 'CAPTURE_PAGE',
    batchId: 'batch-001',
    jobId: 'job-nmpa',
    capture: {
      page: 1,
      dataUrl: TINY_PNG_DATA_URL,
      url: 'https://www.nmpa.gov.cn/search?q=test',
      title: '国家药监局检索',
      queried_at: '2026-12-16T10:00:00.000Z',
      text_excerpt: '无处罚记录',
      captureMode: 'native_pixel',
    },
  });
  win.dispatchIncoming({
    protocol: INTEGRITY_EXTENSION_PROTOCOL,
    direction: 'ext-to-page',
    type: 'BATCH_ITEM_DONE',
    batchId: 'batch-001',
    jobId: 'job-nmpa',
    totalPages: 1,
    lastUrl: 'https://www.nmpa.gov.cn/search?q=test',
    completedAt: '2026-12-16T10:00:02.000Z',
  });
  win.dispatchIncoming({
    protocol: INTEGRITY_EXTENSION_PROTOCOL,
    direction: 'ext-to-page',
    type: 'BATCH_DONE',
    batchId: 'batch-001',
    completedCount: 1,
    skippedCount: 1,
    completedAt: '2026-12-16T10:00:05.000Z',
  });

  const result = await batchPromise;
  assert.equal(result.status, 'completed');
  assert.equal(result.completedCount, 1);
  assert.deepEqual(completedJobs, ['job-nmpa']);
  assert.equal(result.capturesByJobId.get('job-nmpa')?.[0]?.captureMode, 'native_pixel');

  const pngFile = dataUrlToPngFile(TINY_PNG_DATA_URL, 'nmpa-page-1');
  assert.equal(pngFile.type, 'image/png');
  assert.ok(pngFile.size > 0);

  const note = buildExtensionEvidenceNote('国家药品监督管理局', subjectWithSecret.name, result.capturesByJobId.get('job-nmpa')!, 0);
  assert.match(note, /国家药品监督管理局/);
  assert.equal(note.includes(subjectWithSecret.identifier), false);
});

test('human-first priority queue stably orders CAPTCHA/login sites before WAF-only sites and reports handoff progress', () => {
  const subject = { name: '合成发行人有限公司', kind: 'company' as const };
  const makeSite = (id: string) => ({
    id,
    name: id,
    links: [{ label: '官网', url: `https://${id}.example.gov.cn/` }],
  });
  const batch = buildIntegrityExtensionBatchJob([
    { subject, site: makeSite('nmpa'), jobId: 'j-nmpa' },
    { subject, site: makeSite('customs-credit'), jobId: 'j-customs-credit' },
    { subject, site: makeSite('csrc'), jobId: 'j-csrc' },
    { subject, site: makeSite('procurement-agency'), jobId: 'j-ccgp' },
    { subject, site: makeSite('mofcom'), jobId: 'j-mofcom' },
  ]);

  assert.deepEqual(
    batch.jobs.map((j) => j.siteId),
    ['customs-credit', 'csrc', 'mofcom', 'nmpa', 'procurement-agency'],
  );
  assert.deepEqual(
    batch.jobs.map((j) => j.requiresCooperation),
    [true, true, true, false, false],
  );

  const initial = batchCooperationProgress(batch.jobs, new Set());
  assert.equal(initial.remainingCooperation, 3);
  assert.equal(initial.remainingHandsFree, 2);
  assert.match(initial.message, /优先处理需配合验证的网站（剩余 3 站）/);

  const handsFreePhase = batchCooperationProgress(batch.jobs, new Set(['j-customs-credit', 'j-csrc', 'j-mofcom']));
  assert.equal(handsFreePhase.remainingCooperation, 0);
  assert.equal(handsFreePhase.remainingHandsFree, 2);
  assert.match(handsFreePhase.message, /需配合的网站已全部完成！剩余 2 个受限官网正在自动查询与截屏/);

  assert.equal(
    resolveIntegrityExtensionStoreUrl({
      edgeUrl: 'https://microsoftedge.microsoft.com/addons/detail/bondbuddy/abc',
      chromeUrl: 'https://chromewebstore.google.com/detail/bondbuddy/xyz',
      userAgent: 'Mozilla/5.0 Edg/131.0.0.0',
    }),
    'https://microsoftedge.microsoft.com/addons/detail/bondbuddy/abc',
  );
  assert.equal(resolveIntegrityExtensionStoreUrl({ edgeUrl: 'javascript:alert(1)' }), null);

  // Auto-start triggers only once for an active running check with extension + unattached restricted sites
  assert.equal(
    shouldAutoStartRestrictedBatch({
      operation: 'check',
      done: false,
      extensionAvailable: true,
      writable: true,
      restrictedCount: 3,
      alreadyAutoStarted: false,
    }),
    true,
  );
  assert.equal(
    shouldAutoStartRestrictedBatch({
      operation: 'check',
      done: false,
      extensionAvailable: true,
      writable: true,
      restrictedCount: 3,
      alreadyAutoStarted: true,
    }),
    false,
  );
  assert.equal(
    shouldAutoStartRestrictedBatch({
      operation: 'check',
      done: true,
      extensionAvailable: true,
      writable: true,
      restrictedCount: 3,
      alreadyAutoStarted: false,
    }),
    false,
  );
  assert.equal(
    shouldAutoStartRestrictedBatch({
      operation: 'export',
      done: false,
      extensionAvailable: true,
      writable: true,
      restrictedCount: 3,
      alreadyAutoStarted: false,
    }),
    false,
  );
});

test('Solution 1 fallback handles Ctrl+V clipboard PNG paste and copy+open', async () => {
  const pastedBlob = new File([new Uint8Array([137, 80, 78, 71, 13, 10, 26, 10])], 'image.png', { type: 'image/png' });
  const extracted = extractClipboardImageFile(
    {
      items: [
        { kind: 'string', type: 'text/plain', getAsFile: () => null },
        { kind: 'file', type: 'image/png', getAsFile: () => pastedBlob },
      ],
    },
    'csrc',
    new Date(2026, 11, 16, 9, 30, 5),
  );
  assert.ok(extracted);
  assert.equal(extracted.name, 'csrc-paste-20261216-093005.png');
  assert.equal(extracted.type, 'image/png');
  assert.equal(extracted.size, 8);

  assert.equal(
    extractClipboardImageFile({ items: [{ kind: 'file', type: 'application/pdf', getAsFile: () => pastedBlob }] }, 'csrc'),
    null,
  );

  let copiedText = '';
  let openedUrl = '';
  const fallback = await copySubjectAndOpenPortal('合成发行人有限公司', 'https://neris.csrc.gov.cn/shixinchaxun/', {
    writeText: async (value) => {
      copiedText = value;
    },
    openWindow: (url) => {
      openedUrl = url;
    },
  });
  assert.deepEqual(fallback, { copied: true, opened: true });
  assert.equal(copiedText, '合成发行人有限公司');
  assert.equal(openedUrl, 'https://neris.csrc.gov.cn/shixinchaxun/');

  // Single-site builder also never leaks identifier and maps mofcom homepage to search.mofcom.gov.cn
  const singleJob = buildIntegrityExtensionJob(
    { name: '合成人员', kind: 'person', identifier: '999999199001019999' } as never,
    { id: 'mofcom', name: '商务部', links: [{ label: '官网', url: 'https://www.mofcom.gov.cn/' }] },
  );
  assert.equal(JSON.stringify(singleJob).includes('999999199001019999'), false);
  assert.equal(singleJob.url, 'https://search.mofcom.gov.cn/');

  // Official search subdomain redirect falls back to canonical portal URL for API validation while preserving exact URL in note
  const mofcomSite = {
    id: 'mofcom',
    name: '中华人民共和国商务部',
    group: '金融监管',
    topic: '商务领域监管与信用公告',
    links: [{ label: '官网入口', url: 'https://www.mofcom.gov.cn/' }],
  };
  const redirected = resolveAllowedEvidenceUrlAndNote(
    mofcomSite,
    'https://search.mofcom.gov.cn/search/?acSuggest=test',
    '基础说明',
  );
  assert.equal(redirected.url, 'https://www.mofcom.gov.cn/');
  assert.match(redirected.note, /实际访问网址：https:\/\/search\.mofcom\.gov\.cn\/search\/\?acSuggest=test/);

  const exact = resolveAllowedEvidenceUrlAndNote(mofcomSite, 'https://www.mofcom.gov.cn/article/1', '基础说明');
  assert.equal(exact.url, 'https://www.mofcom.gov.cn/article/1');
  assert.equal(exact.note, '基础说明');

  // baidu-negative builds "<issuer> 负面" query and routes directly to https://www.baidu.com/s?wd=...
  const baiduJob = buildIntegrityExtensionJob(
    { name: '东营市城市建设发展集团有限公司', kind: 'company' },
    {
      id: 'baidu-negative',
      name: '百度负面舆情查询（前 2 页）',
      queryTerms: ['负面'],
      links: [{ label: '官网入口', url: 'https://www.baidu.com/' }],
    },
  );
  assert.equal(baiduJob.query, '东营市城市建设发展集团有限公司 负面');
  assert.equal(baiduJob.url, `https://www.baidu.com/s?wd=${encodeURIComponent('东营市城市建设发展集团有限公司 负面')}`);
  assert.equal(baiduJob.minPages, 2);
});

test('RECOGNIZE_CAPTCHA relay enforces static-site allowlist, bounds, and fail-closed fallback', async () => {
  const win = new MockWindow();
  const bridge = new IntegrityExtensionBridge(win);

  // Reject slider/login sites and oversized payloads at the message parser boundary.
  assert.equal(
    parseIntegrityExtensionMessage(
      {
        source: win,
        origin: win.location.origin,
        data: {
          protocol: INTEGRITY_EXTENSION_PROTOCOL,
          direction: 'ext-to-page',
          type: 'RECOGNIZE_CAPTCHA',
          requestId: 'req-bad-site',
          siteId: 'csrc',
          imageBase64: 'iVBORw0KGgo=',
        },
      },
      win,
      win.location.origin,
    ),
    null,
  );
  assert.equal(
    parseIntegrityExtensionMessage(
      {
        source: win,
        origin: win.location.origin,
        data: {
          protocol: INTEGRITY_EXTENSION_PROTOCOL,
          direction: 'ext-to-page',
          type: 'RECOGNIZE_CAPTCHA',
          requestId: 'req-too-big',
          siteId: 'mofcom',
          imageBase64: 'A'.repeat(280001),
        },
      },
      win,
      win.location.origin,
    ),
    null,
  );

  // Valid static CAPTCHA request relays to authenticated handler and posts validated 4-char code back.
  const calls: { siteId: string; imageBase64: string }[] = [];
  const detach = bridge.attachCaptchaRecognizer(async (req) => {
    calls.push(req);
    if (req.siteId === 'customs-credit') return { configured: true, code: '4R3X' };
    if (req.siteId === 'mofcom') return { configured: true, code: 'invalid-too-long' };
    throw new Error('backend unavailable');
  });

  win.dispatchIncoming({
    protocol: INTEGRITY_EXTENSION_PROTOCOL,
    direction: 'ext-to-page',
    type: 'RECOGNIZE_CAPTCHA',
    requestId: 'req-1',
    siteId: 'customs-credit',
    imageBase64: 'iVBORw0KGgo=',
  });
  win.dispatchIncoming({
    protocol: INTEGRITY_EXTENSION_PROTOCOL,
    direction: 'ext-to-page',
    type: 'RECOGNIZE_CAPTCHA',
    requestId: 'req-2',
    siteId: 'mofcom',
    imageBase64: 'iVBORw0KGgo=',
  });
  win.dispatchIncoming({
    protocol: INTEGRITY_EXTENSION_PROTOCOL,
    direction: 'ext-to-page',
    type: 'RECOGNIZE_CAPTCHA',
    requestId: 'req-3',
    siteId: 'execution',
    imageBase64: 'iVBORw0KGgo=',
  });

  await new Promise((r) => setTimeout(r, 20));
  detach();

  assert.equal(calls.length, 3);
  const replies = win.posted.map((p) => p.message as Record<string, unknown>);
  assert.deepEqual(replies[0], {
    protocol: INTEGRITY_EXTENSION_PROTOCOL,
    direction: 'page-to-ext',
    type: 'CAPTCHA_RECOGNIZE_RESULT',
    requestId: 'req-1',
    configured: true,
    code: '4R3X',
  });
  assert.deepEqual(replies[1], {
    protocol: INTEGRITY_EXTENSION_PROTOCOL,
    direction: 'page-to-ext',
    type: 'CAPTCHA_RECOGNIZE_RESULT',
    requestId: 'req-2',
    configured: true,
    code: null,
  });
  assert.deepEqual(replies[2], {
    protocol: INTEGRITY_EXTENSION_PROTOCOL,
    direction: 'page-to-ext',
    type: 'CAPTCHA_RECOGNIZE_RESULT',
    requestId: 'req-3',
    configured: false,
    code: null,
  });
});
