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
  let userControlMode = false;
  let busy = false;
  let statusText = '正在初始化自动核查…';
  let watcher = null;
  let settleTimer = null;
  let autoCapturedThisPage = false;
  let sawBlocker = false;
  let beforeCaptchaSnapshot = null;
  let postCaptchaObserver = null;
  let postCaptchaInterval = null;
  let autoCountdownTimer = null;
  let autoCountdownSeconds = 0;
  let autoCountdownCancelled = false;
  let navigatedAfterCaptcha = false;
  let staticCaptchaAttempts = 0;
  let staticCaptchaBusy = false;

  const STATIC_CAPTCHA_SITE_IDS = new Set(['mofcom', 'customs-credit', 'industry-credit', 'execution']);
  const MAX_STATIC_CAPTCHA_ATTEMPTS = 2;
  const SLIDER_OR_LOGIN_RE = /拖动滑块|滑动拼图|向右滑动|请先登录|扫码登录|账号密码登录|手机号登录|登录后查看|登录后继续/;
  const CAPTCHA_RE = /captcha|验证码|滑块验证|滑动验证|拼图验证|geetest|nc_1|yidun|tcaptcha|安全验证|人机验证|图形验证/i;
  const LOGIN_WALL_TEXT_RE = /请先登录|扫码登录|账号密码登录|手机号登录|登录后查看|登录后继续/;
  const CAPTCHA_ERROR_RE = /验证码错误|验证码不正确|验证失败|请重新输入验证码|校验失败/;
  const SETTLED_RESULT_RE = /未查询到|没有相关结果|暂无数据|共\s*0\s*条|查询结果|条记录|记录列表/;
  const WAF_BLOCKED_RE = /sorry,?\s*you have been blocked|you are unable to access|403 forbidden|access denied|访问受到安全防护限制|您的访问被拒绝|请求被拦截|无权访问/i;
  const NON_BLOCKER_RE = /result|verified|passed|success/i;
  const EXCLUDE_INPUT_RE = /captcha|验证码|yzm|verifycode|checkcode|imgcode|authcode|vcode|randcode|smscode|password|pwd|phone|mobile|email|短信|身份证/i;
  const CREDIT_CODE_ONLY_RE = /统一社会信用代码|组织机构代码|注册号/;
  const SEARCH_HINT_RE = /search|query|keyword|kw|wd|q\b|name|entname|company|subject|企业|主体|名称|关键字|关键词|搜索|查询/i;
  const SUBMIT_HINT_RE = /search|query|submit|搜索|查询|检索|查一下|确定/i;
  const NEXT_PAGE_RE = /^(?:下一页|下页|next|nextpage)[>»\s]*$|^[>»]$/i;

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

  function isBlankOrWafChallenge() {
    const text = compactText(document.body && document.body.innerText ? document.body.innerText : '');
    if (text.length < 30 && !findBestSearchInput()) return true;
    if (/正在安全检查|请稍候|checkingyourbrowser|justamoment/i.test(text) && !findBestSearchInput()) return true;
    return false;
  }

  function isWafBlockedPage() {
    const text = (document.body && document.body.innerText ? document.body.innerText : '').slice(0, 4000);
    return WAF_BLOCKED_RE.test(text) && !findBestSearchInput();
  }

  function hasBlockerOnPage() {
    // Real login wall: visible password input (never a small header "登录/注册" link).
    const pwdInputs = document.querySelectorAll('input[type="password"]');
    for (const pwd of pwdInputs) {
      if (isVisible(pwd) && !pwd.closest(`#${HOST_ID}`)) return true;
    }

    const candidates = document.querySelectorAll(
      '[id*="captcha" i], [class*="captcha" i], [id*="geetest" i], [class*="geetest" i], [id*="yidun" i], [class*="yidun" i], [id*="nc_1" i], [class*="nc_1" i], [id*="verify" i], [class*="verify" i], [id*="yzm" i], [class*="yzm" i], [id*="slider-captcha" i], [class*="slider-captcha" i], iframe[src*="captcha" i], iframe[src*="verify" i], canvas[class*="captcha" i], canvas[id*="captcha" i], img[src*="captcha" i], img[src*="yzm" i], img[id*="captcha" i], img[id*="code" i]',
    );
    for (const el of candidates) {
      if (!isVisible(el) || el.closest(`#${HOST_ID}`)) continue;
      const rect = el.getBoundingClientRect();
      if (rect.width < 28 || rect.height < 20) continue;
      const idClass = `${el.id || ''} ${el.className || ''}`;
      if (NON_BLOCKER_RE.test(idClass)) continue;
      const attrs = `${idClass} ${el.getAttribute('placeholder') || ''} ${el.getAttribute('aria-label') || ''} ${el.getAttribute('src') || ''} ${(el.textContent || '').slice(0, 120)}`;
      if (CAPTCHA_RE.test(attrs) || /yzm|verifycode|slider.*verify|verify.*slider/i.test(attrs)) return true;
    }
    const bodyText = (document.body && document.body.innerText ? document.body.innerText : '').slice(0, 3000);
    if (/请完成.*验证|拖动滑块|滑动拼图|向右滑动|人机验证|请输入验证码|图形验证码/.test(bodyText)) return true;
    if (LOGIN_WALL_TEXT_RE.test(bodyText)) return true;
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
    const compactMeta = compactText(meta);
    if (CREDIT_CODE_ONLY_RE.test(compactMeta) && !SEARCH_HINT_RE.test(compactMeta)) return -1;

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
    const primary = [...scope.querySelectorAll('button, input[type="submit"], input[type="image"], input[type="button"], [role="button"], a')];
    for (const btn of primary) {
      if (!isVisible(btn) || btn.closest(`#${HOST_ID}`)) continue;
      const compact = compactText(`${btn.textContent || ''} ${btn.value || ''} ${btn.getAttribute('aria-label') || ''} ${btn.getAttribute('alt') || ''}`);
      const attrs = `${btn.id || ''} ${btn.className || ''}`;
      if (btn.type === 'submit' || btn.type === 'image' || SUBMIT_HINT_RE.test(compact) || SUBMIT_HINT_RE.test(attrs)) {
        return btn;
      }
    }
    // Many Chinese government SPAs (e.g. CSRC neris.csrc.gov.cn) render the search button as a styled <span> or <div>.
    const clickable = [...scope.querySelectorAll('span, div')];
    for (const el of clickable) {
      if (!isVisible(el) || el.closest(`#${HOST_ID}`) || el.children.length > 3) continue;
      const compact = compactText(el.textContent || '');
      const attrs = `${el.id || ''} ${el.className || ''}`;
      const isExactSubmitLabel = /^(?:搜索|查询|检索|查一下|确定)$/.test(compact);
      if (isExactSubmitLabel && (/btn|button|search|query|submit/i.test(attrs) || window.getComputedStyle(el).cursor === 'pointer')) {
        return el;
      }
    }
    // Adjacent icon-only search trigger (e.g. MOFCOM homepage magnifying glass icon next to input).
    const inputRect = input.getBoundingClientRect();
    const inputCenterY = inputRect.top + inputRect.height / 2;
    const iconCandidates = [...scope.querySelectorAll('button, a, span, i, img, svg, div[onclick]')];
    for (const el of iconCandidates) {
      if (el === input || !isVisible(el) || el.closest(`#${HOST_ID}`)) continue;
      const rect = el.getBoundingClientRect();
      if (rect.width > 80 || rect.height > 64) continue;
      const centerY = rect.top + rect.height / 2;
      if (Math.abs(centerY - inputCenterY) > Math.max(inputRect.height, 44)) continue;
      const gapRight = rect.left - inputRect.right;
      const gapLeft = inputRect.left - rect.right;
      const adjacent = (gapRight >= -inputRect.width * 0.25 && gapRight <= 64) || (gapLeft >= -inputRect.width * 0.25 && gapLeft <= 64);
      if (!adjacent) continue;
      const tag = el.tagName.toLowerCase();
      const attrs = `${el.id || ''} ${el.className || ''} ${el.getAttribute('src') || ''} ${el.getAttribute('alt') || ''}`;
      if (
        tag === 'button' ||
        tag === 'a' ||
        tag === 'i' ||
        tag === 'svg' ||
        tag === 'img' ||
        el.hasAttribute('onclick') ||
        /search|icon|btn|magnif|submit|query/i.test(attrs) ||
        window.getComputedStyle(el).cursor === 'pointer'
      ) {
        return el;
      }
    }
    return null;
  }

  function submitSearchInput(input) {
    const submitBtn = findSubmitButton(input);
    if (submitBtn) {
      submitBtn.click();
      return true;
    }
    if (input.form) {
      if (typeof input.form.requestSubmit === 'function') {
        input.form.requestSubmit();
      } else {
        input.form.submit();
      }
      return true;
    }
    for (const type of ['keydown', 'keypress', 'keyup']) {
      input.dispatchEvent(new KeyboardEvent(type, { key: 'Enter', code: 'Enter', keyCode: 13, which: 13, bubbles: true }));
    }
    return false;
  }

  function findCaptchaInput() {
    const candidates = document.querySelectorAll(
      '#captchaValue, input[id*="captcha" i], input[name*="captcha" i], input[id*="yzm" i], input[name*="yzm" i], input[placeholder*="验证码"]',
    );
    for (const el of candidates) {
      if (el instanceof HTMLInputElement && isVisible(el) && !el.disabled && !el.readOnly && !el.closest(`#${HOST_ID}`)) {
        return el;
      }
    }
    return null;
  }

  function focusCaptchaInputIfPresent() {
    const el = findCaptchaInput();
    if (el) {
      el.focus();
      return true;
    }
    return false;
  }

  function hasSliderOrLoginWall() {
    const pwdInputs = document.querySelectorAll('input[type="password"]');
    for (const pwd of pwdInputs) {
      if (isVisible(pwd) && !pwd.closest(`#${HOST_ID}`)) return true;
    }
    const sliderEls = document.querySelectorAll(
      '[id*="geetest" i], [class*="geetest" i], [id*="yidun" i], [class*="yidun" i], [id*="nc_1" i], [class*="nc_1" i], [id*="tcaptcha" i], [class*="tcaptcha" i], [id*="slider-captcha" i], [class*="slider-captcha" i]',
    );
    for (const el of sliderEls) {
      if (isVisible(el) && !el.closest(`#${HOST_ID}`)) return true;
    }
    const bodyText = (document.body && document.body.innerText ? document.body.innerText : '').slice(0, 3000);
    return SLIDER_OR_LOGIN_RE.test(bodyText);
  }

  function findCaptchaImage() {
    const candidates = document.querySelectorAll(
      'img[src*="captcha" i], img[src*="yzm" i], img[src*="verify" i], img[src*="code" i], img[id*="captcha" i], img[id*="yzm" i], img[class*="captcha" i], img[class*="yzm" i], img[alt*="验证码"]',
    );
    for (const img of candidates) {
      if (!(img instanceof HTMLImageElement)) continue;
      if (!isVisible(img) || img.closest(`#${HOST_ID}`)) continue;
      if (img.complete && img.naturalWidth >= 20 && img.naturalHeight >= 12) {
        return img;
      }
    }
    return null;
  }

  function captureCaptchaImageBase64(img) {
    try {
      const width = Math.min(Math.max(img.naturalWidth || img.width || 0, 20), 400);
      const height = Math.min(Math.max(img.naturalHeight || img.height || 0, 12), 200);
      const canvas = document.createElement('canvas');
      canvas.width = width;
      canvas.height = height;
      const ctx = canvas.getContext('2d');
      if (!ctx) return null;
      ctx.drawImage(img, 0, 0, width, height);
      const dataUrl = canvas.toDataURL('image/png');
      const prefix = 'data:image/png;base64,';
      if (!dataUrl.startsWith(prefix)) return null;
      const raw = dataUrl.slice(prefix.length);
      return raw.length > 0 && raw.length <= 270000 ? raw : null;
    } catch {
      return null;
    }
  }

  function tryAutoSolveStaticCaptcha(job, searchInput) {
    if (!job || !STATIC_CAPTCHA_SITE_IDS.has(job.siteId)) return false;
    if (staticCaptchaBusy || staticCaptchaAttempts >= MAX_STATIC_CAPTCHA_ATTEMPTS) return false;
    if (hasSliderOrLoginWall()) return false;
    const captchaInput = findCaptchaInput();
    const captchaImg = findCaptchaImage();
    if (!captchaInput || !captchaImg) return false;
    const imageBase64 = captureCaptchaImageBase64(captchaImg);
    if (!imageBase64) return false;

    staticCaptchaAttempts += 1;
    staticCaptchaBusy = true;
    userControlMode = true;
    statusText = `正在自动识别 4 位图形验证码（第 ${staticCaptchaAttempts}/${MAX_STATIC_CAPTCHA_ATTEMPTS} 次）…`;
    renderBar();

    chrome.runtime.sendMessage(
      { type: 'ASSIST_RECOGNIZE_CAPTCHA', siteId: job.siteId, imageBase64 },
      (res) => {
        staticCaptchaBusy = false;
        if (chrome.runtime.lastError || !currentJob || currentJob.jobId !== job.jobId) return;
        const code = res && res.ok && typeof res.code === 'string' && /^[A-Za-z0-9]{4}$/.test(res.code.trim()) ? res.code.trim() : null;
        if (!code) {
          focusCaptchaInputIfPresent();
          enterActiveUserControl('自动识别未命中，已定位到验证码框。请输入 4 位验证码并查询，检测到结果后将自动截屏。');
          return;
        }
        setNativeValue(captchaInput, code);
        statusText = `已自动识别验证码（${code}）并提交查询，正在等待结果页…`;
        renderBar();
        startPostCaptchaWatch({ navigated: false });
        submitSearchInput(searchInput || captchaInput);

        setTimeout(() => {
          if (!currentJob || currentJob.jobId !== job.jobId || autoCapturedThisPage || autoCountdownSeconds > 0) return;
          if (!hasBlockerOnPage() && !CAPTCHA_ERROR_RE.test(extractPageExcerpt())) return;
          if (staticCaptchaAttempts < MAX_STATIC_CAPTCHA_ATTEMPTS) {
            const freshImg = findCaptchaImage();
            if (freshImg) {
              freshImg.click();
              setTimeout(() => {
                if (currentJob && currentJob.jobId === job.jobId && !autoCapturedThisPage && !tryAutoSolveStaticCaptcha(job, findBestSearchInput())) {
                  focusCaptchaInputIfPresent();
                  enterActiveUserControl('验证码自动重试未通过，已定位到验证码框。请输入 4 位验证码并查询。');
                }
              }, 700);
              return;
            }
          }
          focusCaptchaInputIfPresent();
          enterActiveUserControl('验证码自动识别未通过，已定位到验证码框。请输入 4 位验证码并查询，检测到结果后将自动截屏。');
        }, 1800);
      },
    );
    return true;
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

  function stopPostCaptchaWatch() {
    if (postCaptchaObserver) {
      postCaptchaObserver.disconnect();
      postCaptchaObserver = null;
    }
    if (postCaptchaInterval) {
      clearInterval(postCaptchaInterval);
      postCaptchaInterval = null;
    }
  }

  function clearAutoCountdown() {
    if (autoCountdownTimer) {
      clearTimeout(autoCountdownTimer);
      autoCountdownTimer = null;
    }
    autoCountdownSeconds = 0;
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
    stopPostCaptchaWatch();
    clearAutoCountdown();
  }

  function teardownBar() {
    stopWatcher();
    const existing = document.getElementById(HOST_ID);
    if (existing) existing.remove();
    currentJob = null;
    captureCount = 0;
    busy = false;
    autoCapturedThisPage = false;
    sawBlocker = false;
    beforeCaptchaSnapshot = null;
    autoCountdownCancelled = false;
    navigatedAfterCaptcha = false;
    staticCaptchaAttempts = 0;
    staticCaptchaBusy = false;
  }

  function isPostCaptchaAutoCaptureEligible(job) {
    return Boolean(job && job.siteId !== 'judgments' && (job.minPages || 1) <= 1);
  }

  function startAutoCaptureCountdown() {
    if (!currentJob || busy || autoCapturedThisPage || autoCountdownCancelled || autoCountdownSeconds > 0) return;
    stopPostCaptchaWatch();
    autoCountdownSeconds = 2;
    const actionLabel = batchMode ? '自动截屏并进入下一站' : '自动截屏并回传';
    statusText = `已检测到查询结果，${autoCountdownSeconds} 秒后${actionLabel}…`;
    renderBar();

    const tick = () => {
      autoCountdownTimer = null;
      if (!currentJob || autoCountdownCancelled || autoCapturedThisPage) return;
      if (hasBlockerOnPage() || CAPTCHA_ERROR_RE.test(extractPageExcerpt())) {
        clearAutoCountdown();
        statusText = '检测到验证尚未完成，请完成验证后继续。';
        renderBar();
        startPostCaptchaWatch({ navigated: false });
        return;
      }
      autoCountdownSeconds -= 1;
      if (autoCountdownSeconds > 0) {
        statusText = `已检测到查询结果，${autoCountdownSeconds} 秒后${actionLabel}…`;
        renderBar();
        autoCountdownTimer = setTimeout(tick, 1000);
        return;
      }
      autoCapturedThisPage = true;
      performNativeCapture((res) => {
        if (res && res.ok) {
          chrome.runtime.sendMessage({ type: 'ASSIST_FINISH' }, () => {
            void chrome.runtime.lastError;
            teardownBar();
          });
        } else {
          autoCapturedThisPage = false;
        }
      });
    };

    autoCountdownTimer = setTimeout(tick, 1000);
  }

  function checkPostCaptchaSettled() {
    if (!currentJob || busy || autoCapturedThisPage || autoCountdownCancelled || autoCountdownSeconds > 0) return;
    if (!isPostCaptchaAutoCaptureEligible(currentJob) || captureCount > 0) return;
    if (isBlankOrWafChallenge()) return;

    const blockerNow = hasBlockerOnPage();
    const currentText = extractPageExcerpt();
    if (blockerNow) {
      sawBlocker = true;
      beforeCaptchaSnapshot = { url: window.location.href, text: currentText };
      return;
    }

    if (!navigatedAfterCaptcha && !sawBlocker) return;
    if (CAPTCHA_ERROR_RE.test(currentText)) return;

    const urlChanged = beforeCaptchaSnapshot ? window.location.href !== beforeCaptchaSnapshot.url : false;
    const textChangedMaterially = beforeCaptchaSnapshot
      ? currentText !== beforeCaptchaSnapshot.text &&
        (Math.abs(currentText.length - beforeCaptchaSnapshot.text.length) >= 24 || SETTLED_RESULT_RE.test(currentText))
      : false;
    const hasSettledOutput = navigatedAfterCaptcha || urlChanged || textChangedMaterially || SETTLED_RESULT_RE.test(currentText);
    if (!hasSettledOutput) return;

    startAutoCaptureCountdown();
  }

  function startPostCaptchaWatch(options = {}) {
    if (!currentJob || !isPostCaptchaAutoCaptureEligible(currentJob) || autoCountdownCancelled || autoCapturedThisPage || captureCount > 0) {
      return;
    }
    stopPostCaptchaWatch();
    navigatedAfterCaptcha = Boolean(options.navigated);
    sawBlocker = hasBlockerOnPage();
    beforeCaptchaSnapshot = { url: window.location.href, text: extractPageExcerpt() };

    if (document.body) {
      postCaptchaObserver = new MutationObserver(() => {
        checkPostCaptchaSettled();
      });
      postCaptchaObserver.observe(document.body, { childList: true, subtree: true, attributes: true });
    }
    postCaptchaInterval = setInterval(() => {
      checkPostCaptchaSettled();
    }, 600);

    if (navigatedAfterCaptcha && !sawBlocker) {
      setTimeout(() => checkPostCaptchaSettled(), 350);
    }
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

  function performNativeCapture(onDone, options = {}) {
    if (busy || !currentJob) return;
    busy = true;
    statusText = options.stayForPagination ? '正在截取本页，完成后可继续翻页…' : '正在截取原生像素 PNG…';
    renderBar();
    const host = ensureHost();
    const excerpt = extractPageExcerpt();
    host.style.visibility = 'hidden';

    setTimeout(() => {
      chrome.runtime.sendMessage({ type: 'ASSIST_CAPTURE_PAGE', textExcerpt: excerpt }, (res) => {
        host.style.visibility = 'visible';
        busy = false;
        if (chrome.runtime.lastError || !res || !res.ok) {
          statusText =
            (res && res.error) ||
            (chrome.runtime.lastError && chrome.runtime.lastError.message) ||
            '截屏失败，请重试。';
          renderBar();
          if (onDone) onDone({ ok: false });
          return;
        }
        captureCount = res.count;
        if (options.stayForPagination) {
          statusText = `已截第 ${captureCount} 页。可点击官网「下一页」后继续截取，或点击「完成此站」进入下一站。`;
        } else if (userControlMode) {
          statusText = `已截第 ${captureCount} 页，正在进入下一站…`;
        } else {
          statusText = res.needMorePages
            ? `已自动截取第 ${captureCount} 页，正在自动翻页…`
            : `已自动截取 ${captureCount} 页，正在回传 BondBuddy…`;
        }
        renderBar();
        if (onDone) onDone(res);
      });
    }, 90);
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

  function enterActiveUserControl(message) {
    if (!currentJob) return;
    stopWatcher();
    userControlMode = true;
    const autoEligible = isPostCaptchaAutoCaptureEligible(currentJob) && !autoCountdownCancelled && captureCount === 0;
    statusText =
      message ||
      (autoEligible
        ? '请完成验证码/查询，检测到结果后将自动倒计时 2 秒截屏并进入下一站（也可随时手动点击截取）。'
        : '完成验证码/查询并核对结果后，请点击下方「截取本页并下一站」或「截取本页（继续翻页）」。');
    chrome.runtime.sendMessage({
      type: 'ASSIST_NEEDS_HUMAN',
      stage: 'captcha_detected',
      message: `${currentJob.siteName} 等待您完成验证并点击悬浮条截屏。`,
    });
    renderBar();
    if (autoEligible) {
      startPostCaptchaWatch({ navigated: false });
    }
  }

  function watchForHumanVerification() {
    enterActiveUserControl();
  }

  function isPreQueriedResultsUrl() {
    try {
      const parsed = new URL(window.location.href);
      if (parsed.hostname.endsWith('baidu.com') && parsed.pathname === '/s' && parsed.searchParams.get('wd')) {
        return true;
      }
    } catch {
      // Ignore URL parse error.
    }
    return false;
  }

  function attemptAutoFillAndRun(job, isRetry = false) {
    if (isWafBlockedPage()) {
      if (batchMode) {
        chrome.runtime.sendMessage({ type: 'ASSIST_SKIP', reason: 'waf_blocked_ip' }, () => {
          void chrome.runtime.lastError;
          teardownBar();
        });
      } else {
        enterActiveUserControl('当前网络 IP 被官网拦截（如开启了海外 VPN/代理请关闭后重试），可手动处理或取消。');
      }
      return;
    }

    if (isBlankOrWafChallenge()) {
      statusText = '检测到官网安全检查/加载中，正在等待页面跳转完成后自动填词…';
      chrome.runtime.sendMessage({ type: 'ASSIST_STATUS', stage: 'waf_loading', message: statusText });
      renderBar();
      return;
    }

    if (isPreQueriedResultsUrl()) {
      chrome.runtime.sendMessage({ type: 'ASSIST_STATUS', stage: 'autofilled', message: '已直达检索结果页，正在自动截屏…' });
      if (hasBlockerOnPage()) {
        enterActiveUserControl();
        return;
      }
      statusText = `已直达「${job.siteName}」检索结果页，正在自动截屏并翻页（无需您操作）…`;
      renderBar();
      scheduleAutoCapture(450);
      return;
    }

    const input = findBestSearchInput();
    if (!input && !isRetry) {
      // Async SPAs (e.g. Vue/React government portals) may mount the search input slightly after document load.
      setTimeout(() => {
        if (currentJob && currentJob.jobId === job.jobId) {
          attemptAutoFillAndRun(job, true);
        }
      }, 650);
      return;
    }
    const blocker = hasBlockerOnPage();
    const filled = Boolean(input);

    if (input) {
      input.focus();
      setNativeValue(input, job.query);
    }

    if (blocker || userControlMode) {
      // If there is NO CAPTCHA on the current page (e.g. MOFCOM homepage before redirecting to search.mofcom.gov.cn,
      // or CSRC before clicking 搜索 to pop up the slider), submit automatically so the user lands directly on the CAPTCHA!
      if (!blocker && input) {
        chrome.runtime.sendMessage({ type: 'ASSIST_STATUS', stage: 'autofilled', message: '已自动填入查询词并触发查询。' });
        submitSearchInput(input);
      } else if (blocker) {
        if (tryAutoSolveStaticCaptcha(job, input)) {
          return;
        }
        focusCaptchaInputIfPresent();
      }
      enterActiveUserControl(
        filled
          ? blocker
            ? '已填入查询词并定位到验证码框。完成验证并确认结果后，点击「截取本页并下一站」或「截取本页（继续翻页）」。'
            : '已填入查询词并触发查询。如出现验证码请完成验证，确认结果后点击「截取本页并下一站」或「截取本页（继续翻页）」。'
          : '未自动定位到搜索框，请直接粘贴企业名称完成查询后点击截取。',
      );
      return;
    }

    if (!input) {
      enterActiveUserControl('未识别到搜索框，请手动查询后点击下方「截取本页并下一站」或「跳过」。');
      return;
    }

    const beforeUrl = window.location.href;
    const beforeText = extractPageExcerpt();
    chrome.runtime.sendMessage({ type: 'ASSIST_STATUS', stage: 'autofilled', message: statusText });
    renderBar();
    submitSearchInput(input);

    // Handle SPA / in-page submit or async CAPTCHA popup on WAF-only sites.
    setTimeout(() => {
      if (!currentJob || autoCapturedThisPage || userControlMode) return;
      if (hasBlockerOnPage()) {
        enterActiveUserControl();
        return;
      }
      if (window.location.href !== beforeUrl || extractPageExcerpt() !== beforeText) {
        scheduleAutoCapture(450);
      } else {
        setTimeout(() => {
          if (!currentJob || autoCapturedThisPage || userControlMode) return;
          if (hasBlockerOnPage()) {
            enterActiveUserControl();
            return;
          }
          if (window.location.href !== beforeUrl || extractPageExcerpt() !== beforeText) {
            scheduleAutoCapture(350);
          } else {
            enterActiveUserControl();
          }
        }, 1200);
      }
    }, 800);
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
          <span class="title">${userControlMode ? 'BondBuddy 核查助手' : '全自动核查中 · 无需您操作'}</span>
          <span class="count" data-bb-count>${batchBadge}已截 ${captureCount}${minPagesHint}</span>
        </div>
        <div class="meta"></div>
        <div class="status" role="status" data-bb-status></div>
        ${
          autoCountdownSeconds > 0
            ? `<div class="actions">
          <button type="button" class="skip" data-bb-action="cancel-auto" ${busy ? 'disabled' : ''}>取消自动（手动控制）</button>
          ${batchMode ? `<button type="button" class="cancel" data-bb-action="skip" ${busy ? 'disabled' : ''}>跳过</button>` : ''}
        </div>`
            : userControlMode
              ? `<div class="actions">
          <button type="button" class="capture" data-bb-action="capture-next" ${busy ? 'disabled' : ''}>${batchMode ? '截取本页并下一站' : '截取本页并回传'}</button>
          <button type="button" class="skip" data-bb-action="capture-more" ${busy ? 'disabled' : ''}>截取本页（继续翻页）</button>
          ${captureCount > 0 ? `<button type="button" class="skip" data-bb-action="finish" ${busy ? 'disabled' : ''}>完成此站</button>` : ''}
          ${batchMode ? `<button type="button" class="cancel" data-bb-action="skip" ${busy ? 'disabled' : ''}>跳过</button>` : ''}
          <button type="button" class="cancel" data-bb-action="cancel" ${busy ? 'disabled' : ''}>取消</button>
        </div>`
              : ''
        }
      </div>
    `;

    shadow.querySelector('.meta').textContent = `${currentJob.siteName} · ${currentJob.subjectName}`;
    shadow.querySelector('[data-bb-status]').textContent = statusText;

    shadow.querySelector('[data-bb-action="cancel-auto"]')?.addEventListener('click', () => {
      clearAutoCountdown();
      stopPostCaptchaWatch();
      autoCountdownCancelled = true;
      userControlMode = true;
      statusText = '已切换为手动控制。核对结果后，请点击下方「截取本页并下一站」或「截取本页（继续翻页）」。';
      renderBar();
    });

    shadow.querySelector('[data-bb-action="capture-next"]')?.addEventListener('click', () => {
      stopPostCaptchaWatch();
      clearAutoCountdown();
      autoCapturedThisPage = true;
      performNativeCapture((res) => {
        if (res && res.ok) {
          chrome.runtime.sendMessage({ type: 'ASSIST_FINISH' }, () => {
            void chrome.runtime.lastError;
            teardownBar();
          });
        } else {
          autoCapturedThisPage = false;
        }
      });
    });

    shadow.querySelector('[data-bb-action="capture-more"]')?.addEventListener('click', () => {
      stopPostCaptchaWatch();
      clearAutoCountdown();
      autoCountdownCancelled = true;
      performNativeCapture(null, { stayForPagination: true });
    });

    shadow.querySelector('[data-bb-action="finish"]')?.addEventListener('click', () => {
      if (busy || captureCount < 1) return;
      chrome.runtime.sendMessage({ type: 'ASSIST_FINISH' }, () => {
        void chrome.runtime.lastError;
        teardownBar();
      });
    });

    shadow.querySelector('[data-bb-action="skip"]')?.addEventListener('click', () => {
      if (busy) return;
      chrome.runtime.sendMessage({ type: 'ASSIST_SKIP' }, () => {
        void chrome.runtime.lastError;
        teardownBar();
      });
    });

    shadow.querySelector('[data-bb-action="cancel"]')?.addEventListener('click', () => {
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
      userControlMode = Boolean(message.userIntervened || message.job.requiresCooperation);
      autoCapturedThisPage = false;
      autoCountdownCancelled = false;
      staticCaptchaAttempts = 0;
      staticCaptchaBusy = false;
      clearAutoCountdown();
      stopPostCaptchaWatch();

      if (message.autoFill) {
        statusText = userControlMode
          ? '正在自动定位搜索框并填入查询词…'
          : `正在自动查询并截屏「${currentJob.siteName}」（第 ${batchIndex + 1}/${batchTotal} 站），无需您介入，完成后将自动进入下一站…`;
        renderBar();
        setTimeout(() => attemptAutoFillAndRun(currentJob), 250);
      } else if (userControlMode) {
        // After homepage redirects to a CAPTCHA search page (e.g. www.mofcom -> search.mofcom),
        // ensure the query box is populated if empty and focus the CAPTCHA input immediately.
        const input = findBestSearchInput();
        if (input && !input.value.trim()) {
          setNativeValue(input, currentJob.query);
        }
        const blockerNow = hasBlockerOnPage();
        if (captureCount === 0 && blockerNow && tryAutoSolveStaticCaptcha(currentJob, input)) {
          return;
        }
        const focusedCaptcha = blockerNow && focusCaptchaInputIfPresent();
        statusText =
          captureCount > 0
            ? `已截 ${captureCount} 页。翻页后可继续点「截取本页（继续翻页）」，或点「完成此站」进入下一站。`
            : focusedCaptcha
              ? '已定位到验证码输入框。请输入验证码并查询，检测到结果后将自动倒计时 2 秒截屏并进入下一站。'
              : '结果页已加载。核对结果后，请点击「截取本页并下一站」或「截取本页（继续翻页）」。';
        renderBar();
        if (captureCount === 0 && isPostCaptchaAutoCaptureEligible(currentJob)) {
          startPostCaptchaWatch({ navigated: !blockerNow });
        }
      } else if (isWafBlockedPage()) {
        if (batchMode) {
          chrome.runtime.sendMessage({ type: 'ASSIST_SKIP', reason: 'waf_blocked_ip' }, () => {
            void chrome.runtime.lastError;
            teardownBar();
          });
        } else {
          enterActiveUserControl('当前网络 IP 被官网拦截（如开启了海外 VPN/代理请关闭后重试），可手动处理或取消。');
        }
      } else if (isBlankOrWafChallenge()) {
        statusText = '检测到官网安全检查/加载中，正在等待结果页完成…';
        renderBar();
      } else if (hasBlockerOnPage()) {
        enterActiveUserControl();
      } else {
        statusText = '页面已加载，正在自动截取原生像素截图…';
        renderBar();
        scheduleAutoCapture(450);
      }
    }
  });
})();
