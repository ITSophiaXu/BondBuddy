(() => {
  'use strict';

  if (window.__BB_INTEGRITY_BRIDGE_LOADED__) return;
  window.__BB_INTEGRITY_BRIDGE_LOADED__ = true;

  const PROTOCOL = 'bb-integrity-ext-v1';
  const VERSION = '0.2.0';
  const ALLOWED_HOSTS = new Set([
    'bondbuddy.gululai.com',
    '82.157.56.228',
    'localhost',
    '127.0.0.1',
  ]);
  const ALLOWED_JOB_KEYS = new Set([
    'jobId',
    'siteId',
    'siteName',
    'url',
    'subjectName',
    'query',
    'minPages',
    'requiresCooperation',
  ]);
  const FORBIDDEN_KEYS = new Set([
    'identifier',
    'idNumber',
    'id_number',
    'cookies',
    'cookie',
    'credentials',
    'password',
    'token',
    'authorization',
  ]);

  function isAllowedOrigin(origin) {
    try {
      const parsed = new URL(origin);
      if (parsed.protocol !== 'https:' && parsed.protocol !== 'http:') return false;
      if (!ALLOWED_HOSTS.has(parsed.hostname)) return false;
      if (parsed.hostname !== 'localhost' && parsed.hostname !== '127.0.0.1' && parsed.protocol !== 'https:') {
        return false;
      }
      return true;
    } catch {
      return false;
    }
  }

  function postToPage(payload) {
    if (!isAllowedOrigin(window.location.origin)) return;
    window.postMessage(
      {
        protocol: PROTOCOL,
        direction: 'ext-to-page',
        ...payload,
      },
      window.location.origin,
    );
  }

  function sanitizeJob(raw) {
    if (!raw || typeof raw !== 'object' || Array.isArray(raw)) {
      return { error: '核查任务参数无效。' };
    }
    for (const key of Object.keys(raw)) {
      if (FORBIDDEN_KEYS.has(key) || !ALLOWED_JOB_KEYS.has(key)) {
        return { error: `不允许传递字段：${key}` };
      }
    }
    const jobId = typeof raw.jobId === 'string' ? raw.jobId.trim() : '';
    const siteId = typeof raw.siteId === 'string' ? raw.siteId.trim() : '';
    const siteName = typeof raw.siteName === 'string' ? raw.siteName.trim() : '';
    const url = typeof raw.url === 'string' ? raw.url.trim() : '';
    const subjectName = typeof raw.subjectName === 'string' ? raw.subjectName.trim() : '';
    const query = typeof raw.query === 'string' ? raw.query.trim() : '';
    const minPages =
      typeof raw.minPages === 'number' && Number.isInteger(raw.minPages) && raw.minPages >= 1 && raw.minPages <= 20
        ? raw.minPages
        : 1;
    const requiresCooperation = Boolean(raw.requiresCooperation);

    if (!jobId || jobId.length > 128 || !siteId || siteId.length > 128) {
      return { error: '核查任务标识不完整。' };
    }
    if (!siteName || siteName.length > 200 || !subjectName || subjectName.length > 200 || !query || query.length > 400) {
      return { error: '核查对象或网站名称无效。' };
    }
    try {
      const parsed = new URL(url);
      if (parsed.protocol !== 'http:' && parsed.protocol !== 'https:') {
        return { error: '仅支持 http/https 官网链接。' };
      }
    } catch {
      return { error: '官网链接格式无效。' };
    }

    return {
      job: {
        jobId,
        siteId,
        siteName,
        url,
        subjectName,
        query,
        minPages,
        requiresCooperation,
      },
    };
  }

  function sanitizeBatch(raw) {
    if (!raw || typeof raw !== 'object' || Array.isArray(raw)) {
      return { error: '批量核查参数无效。' };
    }
    const batchId = typeof raw.batchId === 'string' ? raw.batchId.trim() : '';
    if (!batchId || batchId.length > 128 || !Array.isArray(raw.jobs) || !raw.jobs.length || raw.jobs.length > 100) {
      return { error: '批量核查队列为空或超出上限。' };
    }
    const jobs = [];
    for (const item of raw.jobs) {
      const checked = sanitizeJob(item);
      if (checked.error) return { error: checked.error };
      jobs.push(checked.job);
    }
    return { batch: { batchId, jobs } };
  }

  window.addEventListener('message', (event) => {
    if (event.source !== window) return;
    if (event.origin !== window.location.origin) return;
    if (!isAllowedOrigin(event.origin)) return;

    const msg = event.data;
    if (!msg || typeof msg !== 'object') return;
    if (msg.protocol !== PROTOCOL || msg.direction !== 'page-to-ext') return;

    if (msg.type === 'PING') {
      postToPage({
        type: 'PONG',
        requestId: typeof msg.requestId === 'string' ? msg.requestId : '',
        ready: true,
        version: VERSION,
      });
      return;
    }

    if (msg.type === 'START_CAPTURE') {
      const result = sanitizeJob(msg.job);
      if (result.error) {
        postToPage({
          type: 'CAPTURE_ERROR',
          jobId: msg.job && typeof msg.job.jobId === 'string' ? msg.job.jobId : '',
          message: result.error,
        });
        return;
      }
      chrome.runtime.sendMessage({ type: 'START_CAPTURE', job: result.job }, (response) => {
        if (chrome.runtime.lastError) {
          postToPage({
            type: 'CAPTURE_ERROR',
            jobId: result.job.jobId,
            message: chrome.runtime.lastError.message || '插件后台未响应。',
          });
          return;
        }
        if (response && response.ok === false) {
          postToPage({
            type: 'CAPTURE_ERROR',
            jobId: result.job.jobId,
            message: response.error || '无法启动本机浏览器核查。',
          });
        }
      });
      return;
    }

    if (msg.type === 'START_BATCH_CAPTURE') {
      const result = sanitizeBatch(msg.batch);
      if (result.error) {
        postToPage({
          type: 'BATCH_ERROR',
          batchId: msg.batch && typeof msg.batch.batchId === 'string' ? msg.batch.batchId : '',
          message: result.error,
        });
        return;
      }
      chrome.runtime.sendMessage({ type: 'START_BATCH_CAPTURE', batch: result.batch }, (response) => {
        if (chrome.runtime.lastError) {
          postToPage({
            type: 'BATCH_ERROR',
            batchId: result.batch.batchId,
            message: chrome.runtime.lastError.message || '插件后台未响应。',
          });
          return;
        }
        if (response && response.ok === false) {
          postToPage({
            type: 'BATCH_ERROR',
            batchId: result.batch.batchId,
            message: response.error || '无法启动一键批量核查。',
          });
        }
      });
      return;
    }

    if (msg.type === 'CANCEL_CAPTURE' && typeof msg.jobId === 'string' && msg.jobId.trim()) {
      chrome.runtime.sendMessage({ type: 'CANCEL_CAPTURE', jobId: msg.jobId.trim() }, () => {
        void chrome.runtime.lastError;
      });
      return;
    }

    if (msg.type === 'CANCEL_BATCH_CAPTURE' && typeof msg.batchId === 'string' && msg.batchId.trim()) {
      chrome.runtime.sendMessage({ type: 'CANCEL_BATCH_CAPTURE', batchId: msg.batchId.trim() }, () => {
        void chrome.runtime.lastError;
      });
      return;
    }

    if (msg.type === 'CAPTCHA_RECOGNIZE_RESULT' && typeof msg.requestId === 'string' && msg.requestId.trim()) {
      const code =
        typeof msg.code === 'string' && /^[A-Za-z0-9]{4}$/.test(msg.code.trim())
          ? msg.code.trim()
          : null;
      chrome.runtime.sendMessage(
        {
          type: 'CAPTCHA_RECOGNIZE_RESULT',
          requestId: msg.requestId.trim(),
          configured: Boolean(msg.configured),
          code,
        },
        () => {
          void chrome.runtime.lastError;
        },
      );
    }
  });

  chrome.runtime.onMessage.addListener((message) => {
    if (!message || typeof message !== 'object' || message.protocol !== PROTOCOL) return;
    const { protocol: _ignored, ...rest } = message;
    postToPage(rest);
  });
})();
