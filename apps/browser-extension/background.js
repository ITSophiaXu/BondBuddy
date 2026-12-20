(() => {
  'use strict';

  const PROTOCOL = 'bb-integrity-ext-v1';
  const STORAGE_KEY = 'bb_active_integrity_session';
  const STATIC_CAPTCHA_SITE_IDS = new Set(['mofcom', 'customs-credit', 'industry-credit', 'execution']);
  const pendingCaptchaResolvers = new Map();
  const BONDBUDDY_TAB_MATCHES = [
    'https://bondbuddy.gululai.com/*',
    'https://82.157.56.228/*',
    'http://localhost/*',
    'http://127.0.0.1/*',
    'https://localhost/*',
    'https://127.0.0.1/*',
  ];

  let sessionQueue = Promise.resolve();
  function withSessionLock(fn) {
    const next = sessionQueue.then(fn, fn);
    sessionQueue = next.catch(() => {});
    return next;
  }

  async function injectBridgeIntoOpenBondBuddyTabs() {
    try {
      const tabs = await chrome.tabs.query({ url: BONDBUDDY_TAB_MATCHES });
      for (const tab of tabs) {
        if (typeof tab.id !== 'number') continue;
        try {
          await chrome.scripting.executeScript({
            target: { tabId: tab.id },
            files: ['bridge.js'],
          });
        } catch {
          // Tab may be discarded or navigating; ignore per-tab errors cleanly.
        }
      }
    } catch {
      // Ignore query failures.
    }
  }

  chrome.runtime.onInstalled.addListener(() => {
    void injectBridgeIntoOpenBondBuddyTabs();
  });

  chrome.runtime.onStartup.addListener(() => {
    void injectBridgeIntoOpenBondBuddyTabs();
  });

  const ALLOWED_PORTAL_ROOT_DOMAINS = [
    'csrc.gov.cn',
    'mofcom.gov.cn',
    'customs.gov.cn',
    'ccgp.gov.cn',
    'nmpa.gov.cn',
    'court.gov.cn',
    'baidu.com',
    'shcpe.com.cn',
    'bcp12312.org.cn',
  ];

  function isAllowedPortalUrl(urlString) {
    try {
      const parsed = new URL(urlString);
      if (parsed.protocol !== 'http:' && parsed.protocol !== 'https:') return false;
      const host = parsed.hostname.toLowerCase();
      if (host === 'localhost' || host === '127.0.0.1') return true;
      return ALLOWED_PORTAL_ROOT_DOMAINS.some((root) => host === root || host.endsWith('.' + root));
    } catch {
      return false;
    }
  }

  async function getSession() {
    const data = await chrome.storage.session.get(STORAGE_KEY);
    return data[STORAGE_KEY] || null;
  }

  async function setSession(session) {
    if (session) {
      await chrome.storage.session.set({ [STORAGE_KEY]: session });
    } else {
      await chrome.storage.session.remove(STORAGE_KEY);
    }
  }

  function currentJobOf(session) {
    if (!session || !Array.isArray(session.jobs)) return null;
    return session.jobs[session.currentIndex] || null;
  }

  function isManagedPortalTab(session, tabId) {
    if (!session || typeof tabId !== 'number') return false;
    if (tabId === session.portalTabId) return true;
    return Array.isArray(session.extraTabIds) && session.extraTabIds.includes(tabId);
  }

  function notifyBondBuddy(tabId, payload) {
    if (typeof tabId !== 'number') return;
    chrome.tabs.sendMessage(tabId, { protocol: PROTOCOL, ...payload }, () => {
      void chrome.runtime.lastError;
    });
  }

  async function focusTab(tabId, windowId) {
    try {
      if (typeof windowId === 'number') {
        const win = await chrome.windows.get(windowId);
        if (!win.focused) {
          await chrome.windows.update(windowId, { focused: true });
        }
      }
      if (typeof tabId === 'number') {
        const tab = await chrome.tabs.get(tabId);
        if (!tab.active) {
          await chrome.tabs.update(tabId, { active: true });
        }
      }
    } catch {
      // Tab or window may have been closed.
    }
  }

  /**
   * Capture a silent native pixel PNG of the allowlisted portal tab via chrome.tabs.captureVisibleTab.
   */
  async function captureNativePixelPng(tab) {
    if (!tab || !isAllowedPortalUrl(tab.url || '')) {
      throw new Error('当前标签页不在受限官网白名单域名内，拒绝截屏。');
    }
    const dataUrl = await chrome.tabs.captureVisibleTab(tab.windowId, { format: 'png' });
    if (typeof dataUrl !== 'string' || !dataUrl.startsWith('data:image/png;base64,')) {
      throw new Error('原生像素截屏返回为空。');
    }
    return { dataUrl, captureMode: 'native_pixel', method: 'captureVisibleTab' };
  }

  async function recordCaptureAndNotify(session, tab, dataUrl, captureMode, textExcerpt) {
    const job = currentJobOf(session);
    if (!job) return 0;
    const nextPage = (session.captureCount || 0) + 1;
    const queriedAt = new Date().toISOString();
    const url = tab.url || job.url;
    const title = typeof tab.title === 'string' ? tab.title.slice(0, 200) : '';
    const cleanExcerpt =
      typeof textExcerpt === 'string' ? textExcerpt.replace(/\s+/g, ' ').trim().slice(0, 2000) : '';

    session.captureCount = nextPage;
    session.lastUrl = url;
    await setSession(session);

    notifyBondBuddy(session.bondBuddyTabId, {
      type: 'CAPTURE_PAGE',
      jobId: job.jobId,
      ...(session.mode === 'batch' ? { batchId: session.batchId } : {}),
      capture: {
        page: nextPage,
        dataUrl,
        url,
        title,
        queried_at: queriedAt,
        text_excerpt: cleanExcerpt,
        captureMode,
      },
    });
    return nextPage;
  }

  async function closeExtraTabsQuietly(session) {
    const extras = Array.isArray(session.extraTabIds) ? session.extraTabIds : [];
    session.extraTabIds = [];
    for (const tid of extras) {
      if (typeof tid === 'number' && tid !== session.portalTabId) {
        try {
          await chrome.tabs.remove(tid);
        } catch {
          // Already closed.
        }
      }
    }
  }

  async function closePortalTabQuietly(session) {
    await closeExtraTabsQuietly(session);
    if (typeof session.portalTabId !== 'number') return;
    const tabId = session.portalTabId;
    session.closingPortalTab = true;
    session.portalTabId = null;
    await setSession(session);
    try {
      await chrome.tabs.remove(tabId);
    } catch {
      // Already closed.
    }
  }

  async function openCurrentJobTab(session) {
    const job = currentJobOf(session);
    if (!job) return;
    await closeExtraTabsQuietly(session);

    // Reuse ONE single portal tab inside the user's current browser window (no second popup window).
    let reused = false;
    if (typeof session.portalTabId === 'number') {
      try {
        await chrome.tabs.update(session.portalTabId, { url: job.url });
        reused = true;
      } catch {
        session.portalTabId = null;
      }
    }
    if (!reused) {
      const portalTab = await chrome.tabs.create({
        url: job.url,
        windowId: session.bondBuddyWindowId,
        active: true,
      });
      session.portalTabId = portalTab.id;
    }

    session.autoFillAttempted = false;
    session.userIntervened = Boolean(job.requiresCooperation);
    session.captureCount = 0;
    session.lastUrl = job.url;
    session.closingPortalTab = false;
    await setSession(session);

    const remainingJobs = session.jobs.slice(session.currentIndex);
    const remainingCoop = remainingJobs.filter((item) => item.requiresCooperation).length;
    const remainingHandsFree = remainingJobs.length - remainingCoop;
    const statusMsg =
      session.mode === 'batch'
        ? remainingCoop > 0
          ? `优先处理需配合验证的网站（剩余 ${remainingCoop} 站）：正在打开 ${job.siteName}，完成后剩余网站将全自动运行，您可随时离开。`
          : `人工配合已完成，正在自动查询剩余受限官网（剩余 ${remainingHandsFree} 站，当前：${job.siteName}），您现在可以放心离开。`
        : `已在新标签页打开 ${job.siteName}，正在自动查询…`;

    if (session.mode === 'batch') {
      notifyBondBuddy(session.bondBuddyTabId, {
        type: 'BATCH_PROGRESS',
        batchId: session.batchId,
        jobId: job.jobId,
        index: session.currentIndex,
        total: session.jobs.length,
        stage: 'portal_opened',
        message: statusMsg,
      });
    } else {
      notifyBondBuddy(session.bondBuddyTabId, {
        type: 'CAPTURE_STATUS',
        jobId: job.jobId,
        stage: 'portal_opened',
        message: statusMsg,
      });
    }
  }

  async function finishCurrentItemAndAdvance(session, skippedReason = null) {
    const job = currentJobOf(session);
    if (!job) return;

    const totalPages = session.captureCount || 0;
    const lastUrl = session.lastUrl || job.url;
    const completedAt = new Date().toISOString();

    if (session.mode === 'single') {
      await closePortalTabQuietly(session);
      await setSession(null);
      if (skippedReason) {
        notifyBondBuddy(session.bondBuddyTabId, {
          type: 'CAPTURE_CANCELLED',
          jobId: job.jobId,
          reason: skippedReason,
        });
      } else {
        notifyBondBuddy(session.bondBuddyTabId, {
          type: 'CAPTURE_DONE',
          jobId: job.jobId,
          totalPages,
          lastUrl,
          completedAt,
        });
      }
      await focusTab(session.bondBuddyTabId, session.bondBuddyWindowId);
      return;
    }

    if (skippedReason) {
      session.skippedCount = (session.skippedCount || 0) + 1;
      notifyBondBuddy(session.bondBuddyTabId, {
        type: 'BATCH_ITEM_SKIPPED',
        batchId: session.batchId,
        jobId: job.jobId,
        reason: skippedReason,
      });
    } else {
      session.completedCount = (session.completedCount || 0) + 1;
      notifyBondBuddy(session.bondBuddyTabId, {
        type: 'BATCH_ITEM_DONE',
        batchId: session.batchId,
        jobId: job.jobId,
        totalPages,
        lastUrl,
        completedAt,
      });
    }

    session.currentIndex += 1;
    if (session.currentIndex >= session.jobs.length) {
      const summary = {
        type: 'BATCH_DONE',
        batchId: session.batchId,
        completedCount: session.completedCount || 0,
        skippedCount: session.skippedCount || 0,
        completedAt: new Date().toISOString(),
      };
      await closePortalTabQuietly(session);
      await setSession(null);
      notifyBondBuddy(session.bondBuddyTabId, summary);
      await focusTab(session.bondBuddyTabId, session.bondBuddyWindowId);
      return;
    }

    await setSession(session);
    await openCurrentJobTab(session);
  }

  function isBrowserErrorUrl(rawUrl) {
    return typeof rawUrl === 'string' && /^(?:chrome-error|edge-error):\/\/|^about:neterror/i.test(rawUrl);
  }

  async function injectAssistant(tabId, session) {
    const job = currentJobOf(session);
    if (!job) return;
    let tab = null;
    try {
      tab = await chrome.tabs.get(tabId);
      if (!tab) return;
      if (isBrowserErrorUrl(tab.url || '')) {
        if (session.mode === 'batch' && tab.status === 'complete') {
          await finishCurrentItemAndAdvance(session, 'tls_or_error_page');
        }
        return;
      }
      if (!isAllowedPortalUrl(tab.url || '')) {
        return;
      }
      await chrome.scripting.executeScript({
        target: { tabId },
        files: ['portal-assist.js'],
      });
      const autoFill = !session.autoFillAttempted;
      chrome.tabs.sendMessage(
        tabId,
        {
          type: 'INIT_ASSIST',
          job: {
            jobId: job.jobId,
            siteId: job.siteId,
            siteName: job.siteName,
            subjectName: job.subjectName,
            query: job.query,
            minPages: job.minPages,
            requiresCooperation: Boolean(job.requiresCooperation),
          },
          autoFill,
          autoMode: !session.userIntervened && !job.requiresCooperation,
          userIntervened: Boolean(session.userIntervened || job.requiresCooperation),
          captureCount: session.captureCount || 0,
          batchMode: session.mode === 'batch',
          batchIndex: session.currentIndex,
          batchTotal: session.jobs.length,
        },
        () => {
          void chrome.runtime.lastError;
        },
      );
    } catch (error) {
      const msg = error && error.message ? String(error.message) : '页面受限，请在新标签页手动操作。';
      if (
        session.mode === 'batch' &&
        tab &&
        tab.status === 'complete' &&
        /error page|chrome-error|edge-error|cannot access/i.test(msg)
      ) {
        await finishCurrentItemAndAdvance(session, 'tls_or_error_page');
        return;
      }
      notifyBondBuddy(session.bondBuddyTabId, {
        type: session.mode === 'batch' ? 'BATCH_PROGRESS' : 'CAPTURE_STATUS',
        ...(session.mode === 'batch'
          ? { batchId: session.batchId, index: session.currentIndex, total: session.jobs.length }
          : {}),
        jobId: job.jobId,
        stage: 'manual_needed',
        message: msg,
      });
    }
  }

  chrome.action.onClicked.addListener((tab) => {
    void withSessionLock(async () => {
      const session = await getSession();
      if (!session || !tab || !isManagedPortalTab(session, tab.id)) return;
      try {
        const shot = await captureNativePixelPng(tab);
        const count = await recordCaptureAndNotify(session, tab, shot.dataUrl, shot.captureMode, '');
        chrome.tabs.sendMessage(tab.id, { type: 'ASSIST_CAPTURE_UPDATED', count }, () => {
          void chrome.runtime.lastError;
        });
      } catch {
        // Ignore manual toolbar capture failure.
      }
    });
  });

  chrome.tabs.onCreated.addListener((newTab) => {
    void withSessionLock(async () => {
      const session = await getSession();
      if (!session || typeof newTab.id !== 'number' || !newTab.openerTabId) return;
      if (!isManagedPortalTab(session, newTab.openerTabId)) return;
      const candidateUrl = newTab.pendingUrl || newTab.url || '';
      if (!candidateUrl || isAllowedPortalUrl(candidateUrl)) {
        const extras = Array.isArray(session.extraTabIds) ? session.extraTabIds : [];
        if (typeof session.portalTabId === 'number' && session.portalTabId !== newTab.id && !extras.includes(session.portalTabId)) {
          extras.push(session.portalTabId);
        }
        session.extraTabIds = extras;
        session.portalTabId = newTab.id;
        await setSession(session);
        try {
          const fresh = await chrome.tabs.get(newTab.id);
          if (fresh && fresh.status === 'complete' && isAllowedPortalUrl(fresh.url || '')) {
            await injectAssistant(newTab.id, session);
          }
        } catch {
          // Tab may have closed before load completed.
        }
      }
    });
  });

  chrome.tabs.onUpdated.addListener((tabId, changeInfo, tab) => {
    if (changeInfo.status !== 'complete' && !changeInfo.url) return;
    void withSessionLock(async () => {
      const session = await getSession();
      if (!session) return;
      if (!isManagedPortalTab(session, tabId)) {
        if (tab && tab.openerTabId && isManagedPortalTab(session, tab.openerTabId) && isAllowedPortalUrl(tab.url || '')) {
          const extras = Array.isArray(session.extraTabIds) ? session.extraTabIds : [];
          if (typeof session.portalTabId === 'number' && session.portalTabId !== tabId && !extras.includes(session.portalTabId)) {
            extras.push(session.portalTabId);
          }
          session.extraTabIds = extras;
          session.portalTabId = tabId;
          await setSession(session);
        } else {
          return;
        }
      }
      await injectAssistant(tabId, session);
    });
  });

  chrome.tabs.onRemoved.addListener((tabId) => {
    void withSessionLock(async () => {
      const session = await getSession();
      if (!session) return;
      if (session.bondBuddyTabId === tabId) {
        await closePortalTabQuietly(session);
        await setSession(null);
        return;
      }
      if (!isManagedPortalTab(session, tabId) || session.closingPortalTab) return;
      if (session.portalTabId === tabId) {
        session.portalTabId = null;
        await closeExtraTabsQuietly(session);
        if (session.mode === 'single') {
          const job = currentJobOf(session);
          await setSession(null);
          if (job) {
            notifyBondBuddy(session.bondBuddyTabId, {
              type: 'CAPTURE_CANCELLED',
              jobId: job.jobId,
              reason: 'portal_tab_closed',
            });
          }
          return;
        }
        // User manually closed the portal tab with ×: stop cleanly and NEVER respawn another tab.
        for (let i = session.currentIndex; i < session.jobs.length; i += 1) {
          const remainingJob = session.jobs[i];
          session.skippedCount = (session.skippedCount || 0) + 1;
          notifyBondBuddy(session.bondBuddyTabId, {
            type: 'BATCH_ITEM_SKIPPED',
            batchId: session.batchId,
            jobId: remainingJob.jobId,
            reason: 'portal_tab_closed',
          });
        }
        const summary = {
          type: 'BATCH_DONE',
          batchId: session.batchId,
          completedCount: session.completedCount || 0,
          skippedCount: session.skippedCount || 0,
          completedAt: new Date().toISOString(),
        };
        await setSession(null);
        notifyBondBuddy(session.bondBuddyTabId, summary);
      } else {
        session.extraTabIds = (session.extraTabIds || []).filter((id) => id !== tabId);
        await setSession(session);
      }
    });
  });

  chrome.runtime.onMessage.addListener((message, sender, sendResponse) => {
    if (!message || typeof message !== 'object') return false;

    if (message.type === 'START_CAPTURE' || message.type === 'START_BATCH_CAPTURE') {
      void withSessionLock(async () => {
        const senderTab = sender.tab;
        if (!senderTab || typeof senderTab.id !== 'number') {
          sendResponse({ ok: false, error: '无法定位 BondBuddy 页面标签。' });
          return;
        }
        const isBatch = message.type === 'START_BATCH_CAPTURE';
        const jobs = isBatch ? message.batch?.jobs : [message.job];
        if (!Array.isArray(jobs) || !jobs.length || jobs.some((j) => !j || !isAllowedPortalUrl(j.url))) {
          sendResponse({ ok: false, error: '存在不在本机插件白名单域名内的网站，请改用网页直达补证。' });
          return;
        }

        const previous = await getSession();
        if (previous) {
          await closePortalTabQuietly(previous);
          if (previous.mode === 'batch') {
            notifyBondBuddy(previous.bondBuddyTabId, {
              type: 'BATCH_CANCELLED',
              batchId: previous.batchId,
              reason: 'superseded',
            });
          } else {
            const prevJob = currentJobOf(previous);
            if (prevJob) {
              notifyBondBuddy(previous.bondBuddyTabId, {
                type: 'CAPTURE_CANCELLED',
                jobId: prevJob.jobId,
                reason: 'superseded',
              });
            }
          }
        }

        const session = {
          mode: isBatch ? 'batch' : 'single',
          batchId: isBatch ? message.batch.batchId : null,
          jobs,
          currentIndex: 0,
          completedCount: 0,
          skippedCount: 0,
          bondBuddyTabId: senderTab.id,
          bondBuddyWindowId: senderTab.windowId,
          portalTabId: null,
          extraTabIds: [],
          autoFillAttempted: false,
          userIntervened: Boolean(jobs[0].requiresCooperation),
          captureCount: 0,
          lastUrl: jobs[0].url,
          closingPortalTab: false,
        };
        try {
          await openCurrentJobTab(session);
          sendResponse({ ok: true });
        } catch (error) {
          await setSession(null);
          sendResponse({
            ok: false,
            error: error && error.message ? String(error.message) : '打开官网标签页失败。',
          });
        }
      });
      return true;
    }

    if (message.type === 'CANCEL_CAPTURE' || message.type === 'CANCEL_BATCH_CAPTURE') {
      void withSessionLock(async () => {
        const session = await getSession();
        if (!session) {
          sendResponse({ ok: true });
          return;
        }
        await closePortalTabQuietly(session);
        await setSession(null);
        if (session.mode === 'batch') {
          notifyBondBuddy(session.bondBuddyTabId, {
            type: 'BATCH_CANCELLED',
            batchId: session.batchId,
            reason: 'cancelled_by_page',
          });
        } else {
          const job = currentJobOf(session);
          if (job) {
            notifyBondBuddy(session.bondBuddyTabId, {
              type: 'CAPTURE_CANCELLED',
              jobId: job.jobId,
              reason: 'cancelled_by_page',
            });
          }
        }
        sendResponse({ ok: true });
      });
      return true;
    }

    if (message.type === 'ASSIST_STATUS' || message.type === 'ASSIST_NEEDS_HUMAN') {
      void withSessionLock(async () => {
        const session = await getSession();
        const job = currentJobOf(session);
        if (!session || !job || !sender.tab || !isManagedPortalTab(session, sender.tab.id)) return;
        if (message.stage === 'autofilled' && !session.autoFillAttempted) {
          session.autoFillAttempted = true;
          await setSession(session);
        }
        if (message.type === 'ASSIST_NEEDS_HUMAN') {
          if (!session.userIntervened) {
            session.userIntervened = true;
            await setSession(session);
          }
          await focusTab(sender.tab.id, sender.tab.windowId);
        }
        const payload = {
          type: session.mode === 'batch' ? 'BATCH_PROGRESS' : 'CAPTURE_STATUS',
          ...(session.mode === 'batch'
            ? { batchId: session.batchId, index: session.currentIndex, total: session.jobs.length }
            : {}),
          jobId: job.jobId,
          stage: typeof message.stage === 'string' ? message.stage : 'captcha_detected',
          message: typeof message.message === 'string' ? message.message : '',
        };
        notifyBondBuddy(session.bondBuddyTabId, payload);
      });
      return false;
    }

    if (message.type === 'ASSIST_CAPTURE_PAGE') {
      void withSessionLock(async () => {
        const session = await getSession();
        const job = currentJobOf(session);
        if (!session || !job || !sender.tab || !isManagedPortalTab(session, sender.tab.id)) {
          sendResponse({ ok: false, error: '当前没有进行中的核查任务。' });
          return;
        }
        try {
          const shot = await captureNativePixelPng(sender.tab);
          const nextPage = await recordCaptureAndNotify(
            session,
            sender.tab,
            shot.dataUrl,
            shot.captureMode,
            message.textExcerpt,
          );
          sendResponse({
            ok: true,
            count: nextPage,
            needMorePages: nextPage < (job.minPages || 1),
            captureMode: shot.captureMode,
            method: shot.method,
          });
        } catch (error) {
          sendResponse({
            ok: false,
            error: error && error.message ? String(error.message) : '原生像素截屏失败。',
          });
        }
      });
      return true;
    }

    if (message.type === 'ASSIST_RECOGNIZE_CAPTCHA') {
      void withSessionLock(async () => {
        const session = await getSession();
        if (
          !session ||
          !sender.tab ||
          !isManagedPortalTab(session, sender.tab.id) ||
          typeof session.bondBuddyTabId !== 'number' ||
          !STATIC_CAPTCHA_SITE_IDS.has(message.siteId) ||
          typeof message.imageBase64 !== 'string' ||
          message.imageBase64.length === 0 ||
          message.imageBase64.length > 280000
        ) {
          sendResponse({ ok: false, configured: false, code: null });
          return;
        }
        const requestId =
          typeof crypto !== 'undefined' && typeof crypto.randomUUID === 'function'
            ? crypto.randomUUID()
            : `cap-${Date.now()}-${Math.random().toString(36).slice(2, 10)}`;
        const timer = setTimeout(() => {
          const entry = pendingCaptchaResolvers.get(requestId);
          if (!entry) return;
          pendingCaptchaResolvers.delete(requestId);
          entry.resolve({ ok: false, configured: false, code: null });
        }, 12000);
        pendingCaptchaResolvers.set(requestId, {
          resolve: sendResponse,
          timer,
        });
        notifyBondBuddy(session.bondBuddyTabId, {
          type: 'RECOGNIZE_CAPTCHA',
          requestId,
          siteId: message.siteId,
          imageBase64: message.imageBase64,
        });
      });
      return true;
    }

    if (message.type === 'CAPTCHA_RECOGNIZE_RESULT') {
      const requestId = typeof message.requestId === 'string' ? message.requestId : '';
      const entry = pendingCaptchaResolvers.get(requestId);
      if (entry) {
        clearTimeout(entry.timer);
        pendingCaptchaResolvers.delete(requestId);
        const code =
          typeof message.code === 'string' && /^[A-Za-z0-9]{4}$/.test(message.code.trim())
            ? message.code.trim()
            : null;
        entry.resolve({ ok: true, configured: Boolean(message.configured), code });
      }
      sendResponse({ ok: true });
      return false;
    }

    if (message.type === 'ASSIST_FINISH') {
      void withSessionLock(async () => {
        const session = await getSession();
        if (!session || !sender.tab || !isManagedPortalTab(session, sender.tab.id)) {
          sendResponse({ ok: false, error: '当前没有进行中的核查任务。' });
          return;
        }
        if ((session.captureCount || 0) < 1) {
          sendResponse({ ok: false, error: '请先至少截取 1 页查询结果。' });
          return;
        }
        sendResponse({ ok: true });
        await finishCurrentItemAndAdvance(session, null);
      });
      return true;
    }

    if (message.type === 'ASSIST_SKIP') {
      void withSessionLock(async () => {
        const session = await getSession();
        if (!session || !sender.tab || !isManagedPortalTab(session, sender.tab.id)) {
          sendResponse({ ok: true });
          return;
        }
        sendResponse({ ok: true });
        const skipReason = typeof message.reason === 'string' && message.reason.trim() ? message.reason.trim() : 'skipped_by_user';
        await finishCurrentItemAndAdvance(session, skipReason);
      });
      return true;
    }

    if (message.type === 'ASSIST_CANCEL') {
      void withSessionLock(async () => {
        const session = await getSession();
        if (!session || !sender.tab || !isManagedPortalTab(session, sender.tab.id)) {
          sendResponse({ ok: true });
          return;
        }
        sendResponse({ ok: true });
        await closePortalTabQuietly(session);
        await setSession(null);
        if (session.mode === 'batch') {
          notifyBondBuddy(session.bondBuddyTabId, {
            type: 'BATCH_CANCELLED',
            batchId: session.batchId,
            reason: 'cancelled_by_user',
          });
        } else {
          const job = currentJobOf(session);
          if (job) {
            notifyBondBuddy(session.bondBuddyTabId, {
              type: 'CAPTURE_CANCELLED',
              jobId: job.jobId,
              reason: 'cancelled_by_user',
            });
          }
        }
        await focusTab(session.bondBuddyTabId, session.bondBuddyWindowId);
      });
      return true;
    }

    return false;
  });
})();
