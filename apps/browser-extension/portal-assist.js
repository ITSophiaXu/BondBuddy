(() => {
  'use strict';

  if (window.__bbIntegrityAssistListenerAttached) return;
  window.__bbIntegrityAssistListenerAttached = true;

  const HOST_ID = 'bb-integrity-assist-host';
  let currentJob = null;
  let captureCount = 0;
  let batchMode = false;
  let batchIndex = 0;
  let batchTotal = 1;
  let busy = false;
  let statusText = '正在初始化自动核查…';
  let watcher = null;
  let settleTimer = null;
  let autoCapturedThisPage = false;

  const CAPTCHA_RE = /captcha|验证码|滑块|滑动|拼图|slider|geetest|nc_1|安全验证|人机验证|请登录|账号登录|login/i;
  const NON_BLOCKER_RE = /result|verified|passed|success/i;
  const EXCLUDE_INPUT_RE = /captcha|验证码|yzm|verify|code|password|pwd|phone|mobile|email|短信/i;
  const SEARCH_HINT_RE = /search|query|keyword|kw|wd|q\b|name|entname|company|subject|企业|主体|名称|关键字|关键词|搜索|查询/i;
  const SUBMIT_HINT_RE = /search|query|submit|搜索|查询|检索|查一下|确定/i;
  const NEXT_PAGE_RE = /^(?:下一页|下页|next|nextpage|»|>)$/i;

  function compactText(value) {
    return String(value || '').replace(/\s+/g, '').trim();
  }

  function isVisible(el) {
    if (!el || !(el instanceof HTMLElement)) return false;
    const style = window.getComputedStyle(el);
    if (style.display === 'none' || style.visibility === 'hidden' || Number(style.opacity) === 0) return false;
    const rect = el.getBoundingClientRect();
    return rect.width >= 16 && rect.height >= 14;
  }

  function hasBlockerOnPage() {
    const candidates = document.querySelectorAll(
      '[id*="captcha" i], [class*="captcha" i], [id*="slider" i], [class*="slider" i], [id*="verify" i], [class*="verify" i], [id*="login" i], [class*="login" i], iframe, canvas',
    );
    for (const el of candidates) {
      if (!isVisible(el) || el.closest(`#${HOST_ID}`)) continue;
      const idClass = `${el.id || ''} ${el.className || ''}`;
      if (NON_BLOCKER_RE.test(idClass)) continue;
      const attrs = `${idClass} ${el.getAttribute('placeholder') || ''} ${el.getAttribute('aria-label') || ''} ${(el.textContent || '').slice(0, 120)}`;
      if (CAPTCHA_RE.test(attrs)) return true;
    }
    const bodyText = (document.body && document.body.innerText ? document.body.innerText : '').slice(0, 3000);
    // Only treat bodyText as a blocker when the page actually shows a visible CAPTCHA/login prompt.
    if (/请完成.*验证|拖动滑块|滑动拼图|人机验证|请先登录|扫码登录/.test(bodyText)) return true;
    return false;
  }

  function scoreSearchInput(el) {
    if (!isVisible(el) || el.closest(`#${HOST_ID}`)) return -1;
    if (el.disabled || el.readOnly) return -1;
    const tag = el.tagName.toLowerCase();
    if (tag === 'input') {
      const type = (el.type || 'text').toLowerCase();
      if (!['text', 'search', ''].includes(type)) return -1;
    }
    const rect = el.getBoundingClientRect();
    if (rect.width < 60 || rect.height < 18) return -1;

    const meta = [
      el.id,
      el.name,
      el.getAttribute('placeholder'),
      el.getAttribute('aria-label'),
      el.getAttribute('title'),
      el.getAttribute('role'),
      el.className,
    ]
      .filter(Boolean)
      .join(' ');

    if (EXCLUDE_INPUT_RE.test(meta)) return -1;

    let score = 10;
    if ((el.type || '').toLowerCase() === 'search') score += 40;
    if ((el.getAttribute('role') || '').toLowerCase() === 'searchbox') score += 40;
    if (SEARCH_HINT_RE.test(compactText(meta)) || SEARCH_HINT_RE.test(meta)) score += 30;
    if (rect.top >= 0 && rect.top <= window.innerHeight * 0.65) score += 15;
    if (rect.width >= 180) score += 10;
    return score;
  }

  function findBestSearchInput() {
    const inputs = [...document.querySelectorAll('input, textarea, [role="searchbox"]')];
    let best = null;
    let bestScore = -1;
    for (const el of inputs) {
      const score = scoreSearchInput(el);
      if (score > bestScore) {
        bestScore = score;
        best = el;
      }
    }
    return best;
  }

  function setNativeValue(el, value) {
    const proto = el instanceof HTMLTextAreaElement ? HTMLTextAreaElement.prototype : HTMLInputElement.prototype;
    const descriptor = Object.getOwnPropertyDescriptor(proto, 'value');
    if (descriptor && typeof descriptor.set === 'function') {
      descriptor.set.call(el, value);
    } else {
      el.value = value;
    }
    el.dispatchEvent(new Event('input', { bubbles: true }));
    el.dispatchEvent(new Event('change', { bubbles: true }));
  }

  function findSubmitButton(input) {
    const scope = input.form || input.parentElement?.parentElement || document;
    const buttons = [...scope.querySelectorAll('button, input[type="submit"], input[type="button"], [role="button"], a')];
    for (const btn of buttons) {
      if (!isVisible(btn) || btn.closest(`#${HOST_ID}`)) continue;
      const compact = compactText(`${btn.textContent || ''} ${btn.value || ''} ${btn.getAttribute('aria-label') || ''}`);
      const attrs = `${btn.id || ''} ${btn.className || ''}`;
      if (btn.type === 'submit' || SUBMIT_HINT_RE.test(compact) || SUBMIT_HINT_RE.test(attrs)) {
        return btn;
      }
    }
    return null;
  }

  function findNextPageControl() {
    const candidates = [...document.querySelectorAll('a, button, [role="button"]')];
    for (const el of candidates) {
      if (!isVisible(el) || el.closest(`#${HOST_ID}`)) continue;
      if (el.disabled || el.getAttribute('aria-disabled') === 'true') continue;
      const text = compactText(el.textContent || el.getAttribute('aria-label') || '');
      const rel = (el.getAttribute('rel') || '').toLowerCase();
      if (rel === 'next' || NEXT_PAGE_RE.test(text) || text.includes('下一页')) {
        return el;
      }
    }
    return null;
  }

  function extractPageExcerpt() {
    const text = document.body && document.body.innerText ? document.body.innerText : '';
    return text.replace(/\s+/g, ' ').trim().slice(0, 1500);
  }

  function stopWatcher() {
    if (watcher) {
      watcher.disconnect();
      watcher = null;
    }
    if (settleTimer) {
      clearTimeout(settleTimer);
      settleTimer = null;
    }
  }

  function teardownBar() {
    stopWatcher();
    const existing = document.getElementById(HOST_ID);
    if (existing) existing.remove();
    currentJob = null;
    captureCount = 0;
    busy = false;
    autoCapturedThisPage = false;
  }

  function ensureHost() {
    let host = document.getElementById(HOST_ID);
    if (!host) {
      host = document.createElement('div');
      host.id = HOST_ID;
      host.setAttribute('data-bb-integrity-assist', '1');
      host.style.cssText = 'all:initial;position:fixed;right:18px;bottom:18px;z-index:2147483647;font-family:-apple-system,BlinkMacSystemFont,"Segoe UI","PingFang SC","Microsoft YaHei",sans-serif;';
      document.documentElement.appendChild(host);
    }
    if (!host.shadowRoot) {
      host.attachShadow({ mode: 'open' });
    }
    return host;
  }

  function performNativeCapture(onDone) {
    if (busy || !currentJob) return;
    busy = true;
    statusText = '正在自动截取原生像素 PNG…';
    renderBar();
    const host = ensureHost();
    const excerpt = extractPageExcerpt();
    host.style.visibility = 'hidden';

    requestAnimationFrame(() => {
      requestAnimationFrame(() => {
        chrome.runtime.sendMessage({ type: 'ASSIST_CAPTURE_PAGE', textExcerpt: excerpt }, (res) => {
          host.style.visibility = 'visible';
          busy = false;
          if (chrome.runtime.lastError || !res || !res.ok) {
            statusText =
              (res && res.error) ||
              (chrome.runtime.lastError && chrome.runtime.lastError.message) ||
              '自动截屏失败，可点击「立即截取」重试。';
            renderBar();
            if (onDone) onDone({ ok: false });
            return;
          }
          captureCount = res.count;
          statusText = res.needMorePages
            ? `已自动截取第 ${captureCount} 页，正在自动翻页…`
            : `已自动截取 ${captureCount} 页，正在回传 BondBuddy…`;
          renderBar();
          if (onDone) onDone(res);
        });
      });
    });
  }

  function runAutoCaptureStep() {
    if (!currentJob || autoCapturedThisPage || busy) return;
    if (hasBlockerOnPage()) {
      watchForHumanVerification();
      return;
    }
    autoCapturedThisPage = true;
    stopWatcher();
    performNativeCapture((res) => {
      if (!res || !res.ok) {
        autoCapturedThisPage = false;
        return;
      }
      if (res.needMorePages) {
        const nextBtn = findNextPageControl();
        if (nextBtn) {
          const beforeUrl = window.location.href;
          const beforeText = extractPageExcerpt();
          nextBtn.click();
          // Support both full navigation (handled by tabs.onUpdated) and SPA in-page pagination.
          setTimeout(() => {
            if (!currentJob) return;
            if (window.location.href !== beforeUrl || extractPageExcerpt() !== beforeText) {
              autoCapturedThisPage = false;
              scheduleAutoCapture(350);
            }
          }, 900);
          return;
        }
      }
      // All required pages captured (or no more pages) -> auto-finish & advance batch!
      chrome.runtime.sendMessage({ type: 'ASSIST_FINISH' }, () => {
        void chrome.runtime.lastError;
        teardownBar();
      });
    });
  }

  function scheduleAutoCapture(delayMs = 350) {
    if (settleTimer) clearTimeout(settleTimer);
    settleTimer = setTimeout(() => {
      settleTimer = null;
      runAutoCaptureStep();
    }, delayMs);
  }

  function watchForHumanVerification() {
    if (!currentJob) return;
    statusText = '请完成验证/登录后无需其他操作，插件将自动截屏并继续下一站。';
    chrome.runtime.sendMessage({
      type: 'ASSIST_NEEDS_HUMAN',
      stage: 'captcha_detected',
      message: `${currentJob.siteName} 需要人工完成验证码/登录，完成后将自动截屏并继续。`,
    });
    renderBar();

    stopWatcher();
    watcher = new MutationObserver(() => {
      if (!currentJob || autoCapturedThisPage || busy) return;
      if (!hasBlockerOnPage()) {
        stopWatcher();
        statusText = '检测到验证已完成，正在等待结果稳定并自动截屏…';
        renderBar();
        scheduleAutoCapture(400);
      }
    });
    watcher.observe(document.documentElement, {
      childList: true,
      subtree: true,
      attributes: true,
      attributeFilter: ['style', 'class', 'hidden'],
    });
  }

  function attemptAutoFillAndRun(job) {
    const input = findBestSearchInput();
    const blocker = hasBlockerOnPage();

    if (input) {
      input.focus();
      setNativeValue(input, job.query);
    }

    if (blocker) {
      watchForHumanVerification();
      return;
    }

    if (!input) {
      statusText = '未识别到搜索框，正在等待结果稳定并自动截屏…';
      renderBar();
      scheduleAutoCapture(500);
      return;
    }

    const beforeUrl = window.location.href;
    const beforeText = extractPageExcerpt();
    const submitBtn = findSubmitButton(input);
    statusText = '已自动填入查询词并提交，结果加载后将自动截屏回传…';
    chrome.runtime.sendMessage({ type: 'ASSIST_STATUS', stage: 'autofilled', message: statusText });
    renderBar();

    if (submitBtn) {
      submitBtn.click();
    } else if (input.form) {
      if (typeof input.form.requestSubmit === 'function') {
        input.form.requestSubmit();
      } else {
        input.form.submit();
      }
    } else {
      input.dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter', code: 'Enter', keyCode: 13, bubbles: true }));
    }

    // Handle SPA / in-page submit where no full page navigation occurs.
    setTimeout(() => {
      if (!currentJob || autoCapturedThisPage) return;
      if (hasBlockerOnPage()) {
        watchForHumanVerification();
        return;
      }
      if (window.location.href !== beforeUrl || extractPageExcerpt() !== beforeText) {
        scheduleAutoCapture(350);
      } else {
        // Still on same page after submit (e.g. already showing results)
        scheduleAutoCapture(450);
      }
    }, 650);
  }

  function renderBar() {
    if (!currentJob) return;
    const host = ensureHost();
    const shadow = host.shadowRoot;
    const batchBadge = batchMode ? `队列 ${batchIndex + 1}/${batchTotal} · ` : '';
    const minPagesHint = currentJob.minPages > 1 ? `/${currentJob.minPages} 页` : ' 页';

    shadow.innerHTML = `
      <style>
        .bar {
          width: 372px;
          max-width: calc(100vw - 32px);
          background: #ffffff;
          color: #1f2d3d;
          border: 1px solid #cfe0db;
          border-top: 3px solid #078b80;
          border-radius: 10px;
          box-shadow: 0 10px 28px rgba(15, 35, 50, 0.18);
          padding: 12px 14px;
          box-sizing: border-box;
          font-size: 13px;
          line-height: 1.5;
        }
        .head {
          display: flex;
          align-items: center;
          justify-content: space-between;
          gap: 8px;
          margin-bottom: 6px;
        }
        .title {
          font-weight: 600;
          color: #078b80;
          font-size: 13px;
        }
        .count {
          background: #eef6f3;
          color: #078b80;
          border-radius: 999px;
          padding: 2px 8px;
          font-size: 12px;
          font-weight: 600;
          white-space: nowrap;
        }
        .meta {
          font-size: 12px;
          color: #4a5a6a;
          margin-bottom: 6px;
          word-break: break-all;
        }
        .status {
          font-size: 12px;
          color: #253547;
          background: #f6f9f8;
          border-radius: 6px;
          padding: 6px 8px;
          margin-bottom: 10px;
        }
        .actions {
          display: flex;
          gap: 8px;
          flex-wrap: wrap;
        }
        button {
          font: inherit;
          font-size: 12px;
          border-radius: 6px;
          padding: 6px 10px;
          cursor: pointer;
          border: 1px solid transparent;
          font-weight: 600;
        }
        button:disabled {
          opacity: 0.5;
          cursor: not-allowed;
        }
        .capture {
          background: #078b80;
          color: #ffffff;
        }
        .skip {
          background: #eef6f3;
          color: #078b80;
          border-color: #b7d7cf;
        }
        .cancel {
          background: transparent;
          color: #69727c;
          border-color: #dce2e6;
        }
      </style>
      <div class="bar" role="region" aria-label="BondBuddy 诚信核查助手">
        <div class="head">
          <span class="title">BondBuddy 自动核查助手</span>
          <span class="count" data-bb-count>${batchBadge}已截 ${captureCount}${minPagesHint}</span>
        </div>
        <div class="meta"></div>
        <div class="status" role="status" data-bb-status></div>
        <div class="actions">
          <button type="button" class="capture" data-bb-action="capture" ${busy ? 'disabled' : ''}>立即截取</button>
          ${batchMode ? `<button type="button" class="skip" data-bb-action="skip" ${busy ? 'disabled' : ''}>跳过本站</button>` : ''}
          <button type="button" class="cancel" data-bb-action="cancel" ${busy ? 'disabled' : ''}>取消</button>
        </div>
      </div>
    `;

    shadow.querySelector('.meta').textContent = `${currentJob.siteName} · ${currentJob.subjectName}`;
    shadow.querySelector('[data-bb-status]').textContent = statusText;

    shadow.querySelector('[data-bb-action="capture"]').addEventListener('click', () => {
      autoCapturedThisPage = false;
      performNativeCapture((res) => {
        if (res && res.ok && !res.needMorePages) {
          chrome.runtime.sendMessage({ type: 'ASSIST_FINISH' }, () => {
            void chrome.runtime.lastError;
            teardownBar();
          });
        }
      });
    });

    shadow.querySelector('[data-bb-action="skip"]')?.addEventListener('click', () => {
      if (busy) return;
      chrome.runtime.sendMessage({ type: 'ASSIST_SKIP' }, () => {
        void chrome.runtime.lastError;
        teardownBar();
      });
    });

    shadow.querySelector('[data-bb-action="cancel"]').addEventListener('click', () => {
      if (busy) return;
      chrome.runtime.sendMessage({ type: 'ASSIST_CANCEL' }, () => {
        void chrome.runtime.lastError;
        teardownBar();
      });
    });
  }

  chrome.runtime.onMessage.addListener((message) => {
    if (!message || typeof message !== 'object') return;
    if (message.type === 'TEARDOWN_ASSIST') {
      teardownBar();
      return;
    }
    if (message.type === 'ASSIST_CAPTURE_UPDATED' && typeof message.count === 'number') {
      captureCount = message.count;
      statusText = `已截取第 ${captureCount} 页（原生像素截图）。`;
      renderBar();
      return;
    }
    if (message.type === 'INIT_ASSIST' && message.job) {
      currentJob = message.job;
      captureCount = typeof message.captureCount === 'number' ? message.captureCount : 0;
      batchMode = Boolean(message.batchMode);
      batchIndex = typeof message.batchIndex === 'number' ? message.batchIndex : 0;
      batchTotal = typeof message.batchTotal === 'number' ? message.batchTotal : 1;
      autoCapturedThisPage = false;

      if (message.autoFill) {
        statusText = '正在自动定位搜索框并填入查询词…';
        renderBar();
        setTimeout(() => attemptAutoFillAndRun(currentJob), 120);
      } else if (hasBlockerOnPage()) {
        watchForHumanVerification();
      } else {
        statusText = '页面已加载，正在自动截取原生像素截图…';
        renderBar();
        scheduleAutoCapture(350);
      }
    }
  });
})();
