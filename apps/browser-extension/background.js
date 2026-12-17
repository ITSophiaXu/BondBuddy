(() => {
  'use strict';

  const PROTOCOL = 'bb-integrity-ext-v1';
  const STORAGE_KEY = 'bb_active_integrity_session';
  const BONDBUDDY_TAB_MATCHES = [
    'https://bondbuddy.gululai.com/*',
    'https://82.157.56.228/*',
    'http://localhost/*',
    'http://127.0.0.1/*',
    'https://localhost/*',
    'https://127.0.0.1/*',
  ];

  // Serialize read-modify-write across concurrent humanTrack & autoTrack events.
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

  function makeTrack(name, jobs, windowId = null) {
    return {
      name,
      jobs,
      currentIndex: 0,
      tabId: null,
      windowId,
      extraTabIds: [],
      autoFillAttempted: false,
      userIntervened: name === 'human',
      captureCount: 0,
      lastUrl: jobs[0] ? jobs[0].url : '',
      closingTab: false,
      done: jobs.length === 0,
    };
  }

  function currentJobOf(track) {
    if (!track || track.done || !Array.isArray(track.jobs)) return null;
    return track.jobs[track.currentIndex] || null;
  }

  function isTabInTrack(track, tabId) {
    if (!track || typeof tabId !== 'number') return false;
    if (tabId === track.tabId) return true;
    return Array.isArray(track.extraTabIds) && track.extraTabIds.includes(tabId);
  }

  function findTrackForTab(session, tabId) {
    if (!session || !session.tracks || typeof tabId !== 'number') return null;
    if (isTabInTrack(session.tracks.human, tabId)) return session.tracks.human;
    if (isTabInTrack(session.tracks.auto, tabId)) return session.tracks.auto;
    return null;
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

  async function recordCaptureAndNotify(session, track, tab, dataUrl, captureMode, textExcerpt) {
    const job = currentJobOf(track);
    if (!job) return 0;
    const nextPage = (track.captureCount || 0) + 1;
    const queriedAt = new Date().toISOString();
    const url = tab.url || job.url;
    const title = typeof tab.title === 'string' ? tab.title.slice(0, 200) : '';
    const cleanExcerpt =
      typeof textExcerpt === 'string' ? textExcerpt.replace(/\s+/g, ' ').trim().slice(0, 2000) : '';

    track.captureCount = nextPage;
    track.lastUrl = url;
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

  async function closeExtraTabsQuietly(track) {
    const extras = Array.isArray(track.extraTabIds) ? track.extraTabIds : [];
    track.extraTabIds = [];
    for (const tid of extras) {
      if (typeof tid === 'number' && tid !== track.tabId) {
        try {
          await chrome.tabs.remove(tid);
        } catch {
          // Already closed.
        }
      }
    }
  }

  async function closeTrackResources(track) {
    await closeExtraTabsQuietly(track);
    track.closingTab = true;
    const tabId = track.tabId;
    const autoWinId = track.name === 'auto' ? track.windowId : null;
    track.tabId = null;
    if (track.name === 'auto') track.windowId = null;

    if (typeof autoWinId === 'number') {
      try {
        await chrome.windows.remove(autoWinId);
        return;
      } catch {
        // Window may already be closed; fall through to tab remove.
      }
    }
    if (typeof tabId === 'number') {
      try {
        await chrome.tabs.remove(tabId);
      } catch {
        // Already closed.
      }
    }
  }

  async function openTrackCurrentJob(session, track) {
    const job = currentJobOf(track);
    if (!job) {
      track.done = true;
      return;
    }
    await closeExtraTabsQuietly(track);

    let reused = false;
    if (typeof track.tabId === 'number') {
      try {
        await chrome.tabs.update(track.tabId, { url: job.url });
        reused = true;
      } catch {
        track.tabId = null;
      }
    }

    if (!reused) {
      if (track.name === 'auto') {
        // Dedicated unfocused background window — NEVER steals focus from user's main window.
        const win = await chrome.windows.create({
          url: job.url,
          focused: false,
          width: 1280,
          height: 900,
        });
        track.windowId = win.id;
        track.tabId = win.tabs && win.tabs[0] ? win.tabs[0].id : null;
      } else {
        const portalTab = await chrome.tabs.create({
          url: job.url,
          windowId: session.bondBuddyWindowId,
          active: true,
        });
        track.windowId = session.bondBuddyWindowId;
        track.tabId = portalTab.id;
      }
    }

    track.autoFillAttempted = false;
    track.userIntervened = track.name === 'human' || Boolean(job.requiresCooperation);
    track.captureCount = 0;
    track.lastUrl = job.url;
    track.closingTab = false;
    await setSession(session);

    const remainingHuman = session.tracks.human.done
      ? 0
      : Math.max(0, session.tracks.human.jobs.length - session.tracks.human.currentIndex);
    const remainingAuto = session.tracks.auto.done
      ? 0
      : Math.max(0, session.tracks.auto.jobs.length - session.tracks.auto.currentIndex);

    const statusMsg =
      session.mode === 'batch'
        ? track.name === 'auto'
          ? `后台全自动轨正在查询 ${job.siteName}（后台剩余 ${remainingAuto} 站${remainingHuman > 0 ? `；前台待配合 ${remainingHuman} 站` : ''}）`
          : `前台配合轨正在打开 ${job.siteName}（待配合剩余 ${remainingHuman} 站${remainingAuto > 0 ? `；另有 ${remainingAuto} 站正在后台自动并行查询` : ''}）`
        : `已在新标签页打开 ${job.siteName}，正在自动查询…`;

    if (session.mode === 'batch') {
      notifyBondBuddy(session.bondBuddyTabId, {
        type: 'BATCH_PROGRESS',
        batchId: session.batchId,
        jobId: job.jobId,
        index: session.completedCount + session.skippedCount,
        total: session.totalJobs,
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

  async function finalizeBatchIfBothDone(session) {
    if (!session.tracks.human.done || !session.tracks.auto.done) {
      await setSession(session);
      return;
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
    await focusTab(session.bondBuddyTabId, session.bondBuddyWindowId);
  }

  async function finishTrackItemAndAdvance(session, track, skippedReason = null) {
    const job = currentJobOf(track);
    if (!job) return;

    const totalPages = track.captureCount || 0;
    const lastUrl = track.lastUrl || job.url;
    const completedAt = new Date().toISOString();

    if (session.mode === 'single') {
      await closeTrackResources(track);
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

    track.currentIndex += 1;
    if (track.currentIndex >= track.jobs.length) {
      track.done = true;
      await closeTrackResources(track);
      await finalizeBatchIfBothDone(session);
      return;
    }

    await setSession(session);
    await openTrackCurrentJob(session, track);
  }

  async function escalateAutoJobToHumanTrack(session) {
    const autoTrack = session.tracks.auto;
    const humanTrack = session.tracks.human;
    const job = currentJobOf(autoTrack);
    if (!job) return;

    // Move this unexpectedly CAPTCHA-blocked job onto humanTrack and immediately advance autoTrack!
    const escalated = { ...job, requiresCooperation: true };
    const wasHumanDone = humanTrack.done;
    humanTrack.jobs.push(escalated);
    humanTrack.done = false;

    autoTrack.currentIndex += 1;
    if (autoTrack.currentIndex >= autoTrack.jobs.length) {
      autoTrack.done = true;
      await closeTrackResources(autoTrack);
    } else {
      await setSession(session);
      await openTrackCurrentJob(session, autoTrack);
    }

    if (wasHumanDone) {
      await setSession(session);
      await openTrackCurrentJob(session, humanTrack);
    } else {
      await setSession(session);
    }

    notifyBondBuddy(session.bondBuddyTabId, {
      type: 'BATCH_PROGRESS',
      batchId: session.batchId,
      jobId: job.jobId,
      index: session.completedCount + session.skippedCount,
      total: session.totalJobs,
      stage: 'captcha_detected',
      message: `${job.siteName} 检测到验证码/登录限制，已转入前台配合队列，后台自动轨继续查询其余网站。`,
    });
  }

  async function injectAssistant(tabId, session, track) {
    const job = currentJobOf(track);
    if (!job) return;
    try {
      const tab = await chrome.tabs.get(tabId);
      if (!tab || !isAllowedPortalUrl(tab.url || '')) {
        return;
      }
      await chrome.scripting.executeScript({
        target: { tabId },
        files: ['portal-assist.js'],
      });
      const autoFill = !track.autoFillAttempted;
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
            requiresCooperation: track.name === 'human' || Boolean(job.requiresCooperation),
          },
          autoFill,
          autoMode: track.name === 'auto' && !track.userIntervened && !job.requiresCooperation,
          userIntervened: track.name === 'human' || Boolean(track.userIntervened || job.requiresCooperation),
          captureCount: track.captureCount || 0,
          batchMode: session.mode === 'batch',
          batchIndex: track.currentIndex,
          batchTotal: track.jobs.length,
        },
        () => {
          void chrome.runtime.lastError;
        },
      );
    } catch (error) {
      const msg = error && error.message ? String(error.message) : '页面受限，请在新标签页手动操作。';
      notifyBondBuddy(session.bondBuddyTabId, {
        type: session.mode === 'batch' ? 'BATCH_PROGRESS' : 'CAPTURE_STATUS',
        ...(session.mode === 'batch'
          ? { batchId: session.batchId, index: session.completedCount + session.skippedCount, total: session.totalJobs }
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
      const track = findTrackForTab(session, tab && tab.id);
      if (!session || !track || !tab) return;
      try {
        const shot = await captureNativePixelPng(tab);
        const count = await recordCaptureAndNotify(session, track, tab, shot.dataUrl, shot.captureMode, '');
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
      const track = findTrackForTab(session, newTab.openerTabId);
      if (!track) return;
      const candidateUrl = newTab.pendingUrl || newTab.url || '';
      if (!candidateUrl || isAllowedPortalUrl(candidateUrl)) {
        const extras = Array.isArray(track.extraTabIds) ? track.extraTabIds : [];
        if (typeof track.tabId === 'number' && track.tabId !== newTab.id && !extras.includes(track.tabId)) {
          extras.push(track.tabId);
        }
        track.extraTabIds = extras;
        track.tabId = newTab.id;
        await setSession(session);
        try {
          const fresh = await chrome.tabs.get(newTab.id);
          if (fresh && fresh.status === 'complete' && isAllowedPortalUrl(fresh.url || '')) {
            await injectAssistant(newTab.id, session, track);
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
      let track = findTrackForTab(session, tabId);
      if (!track) {
        if (tab && tab.openerTabId && isAllowedPortalUrl(tab.url || '')) {
          track = findTrackForTab(session, tab.openerTabId);
          if (track) {
            const extras = Array.isArray(track.extraTabIds) ? track.extraTabIds : [];
            if (typeof track.tabId === 'number' && track.tabId !== tabId && !extras.includes(track.tabId)) {
              extras.push(track.tabId);
            }
            track.extraTabIds = extras;
            track.tabId = tabId;
            await setSession(session);
          }
        }
      }
      if (!track) return;
      await injectAssistant(tabId, session, track);
    });
  });

  chrome.tabs.onRemoved.addListener((tabId) => {
    void withSessionLock(async () => {
      const session = await getSession();
      if (!session) return;
      if (session.bondBuddyTabId === tabId) {
        await closeTrackResources(session.tracks.human);
        await closeTrackResources(session.tracks.auto);
        await setSession(null);
        return;
      }
      const track = findTrackForTab(session, tabId);
      if (!track || track.closingTab) return;
      if (track.tabId === tabId) {
        track.tabId = null;
        if (track.name === 'auto') track.windowId = null;
        await closeExtraTabsQuietly(track);
        if (session.mode === 'single') {
          const job = currentJobOf(track);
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
        // User manually closed the portal tab with ×: stop this track cleanly and NEVER respawn another tab.
        for (let i = track.currentIndex; i < track.jobs.length; i += 1) {
          const remainingJob = track.jobs[i];
          session.skippedCount = (session.skippedCount || 0) + 1;
          notifyBondBuddy(session.bondBuddyTabId, {
            type: 'BATCH_ITEM_SKIPPED',
            batchId: session.batchId,
            jobId: remainingJob.jobId,
            reason: 'portal_tab_closed',
          });
        }
        track.currentIndex = track.jobs.length;
        track.done = true;
        await finalizeBatchIfBothDone(session);
      } else {
        track.extraTabIds = (track.extraTabIds || []).filter((id) => id !== tabId);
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
          await closeTrackResources(previous.tracks.human);
          await closeTrackResources(previous.tracks.auto);
          if (previous.mode === 'batch') {
            notifyBondBuddy(previous.bondBuddyTabId, {
              type: 'BATCH_CANCELLED',
              batchId: previous.batchId,
              reason: 'superseded',
            });
          } else {
            const prevJob = currentJobOf(previous.tracks.human) || currentJobOf(previous.tracks.auto);
            if (prevJob) {
              notifyBondBuddy(previous.bondBuddyTabId, {
                type: 'CAPTURE_CANCELLED',
                jobId: prevJob.jobId,
                reason: 'superseded',
              });
            }
          }
        }

        const humanJobs = isBatch ? jobs.filter((j) => Boolean(j.requiresCooperation)) : jobs;
        const autoJobs = isBatch ? jobs.filter((j) => !j.requiresCooperation) : [];

        const session = {
          mode: isBatch ? 'batch' : 'single',
          batchId: isBatch ? message.batch.batchId : null,
          totalJobs: jobs.length,
          completedCount: 0,
          skippedCount: 0,
          bondBuddyTabId: senderTab.id,
          bondBuddyWindowId: senderTab.windowId,
          tracks: {
            human: makeTrack('human', humanJobs, senderTab.windowId),
            auto: makeTrack('auto', autoJobs, null),
          },
        };

        try {
          await setSession(session);
          // Start BOTH tracks in parallel: autoTrack runs in an unfocused background window while humanTrack opens in user's window!
          if (!session.tracks.auto.done) {
            await openTrackCurrentJob(session, session.tracks.auto);
          }
          if (!session.tracks.human.done) {
            await openTrackCurrentJob(session, session.tracks.human);
          }
          sendResponse({ ok: true });
        } catch (error) {
          await closeTrackResources(session.tracks.human);
          await closeTrackResources(session.tracks.auto);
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
        await closeTrackResources(session.tracks.human);
        await closeTrackResources(session.tracks.auto);
        await setSession(null);
        if (session.mode === 'batch') {
          notifyBondBuddy(session.bondBuddyTabId, {
            type: 'BATCH_CANCELLED',
            batchId: session.batchId,
            reason: 'cancelled_by_page',
          });
        } else {
          const job = currentJobOf(session.tracks.human) || currentJobOf(session.tracks.auto);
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
        const track = findTrackForTab(session, sender.tab && sender.tab.id);
        const job = currentJobOf(track);
        if (!session || !track || !job || !sender.tab) return;

        if (message.stage === 'autofilled' && !track.autoFillAttempted) {
          track.autoFillAttempted = true;
          await setSession(session);
        }

        if (message.type === 'ASSIST_NEEDS_HUMAN') {
          if (session.mode === 'batch' && track.name === 'auto') {
            await escalateAutoJobToHumanTrack(session);
            return;
          }
          if (!track.userIntervened) {
            track.userIntervened = true;
            await setSession(session);
          }
          await focusTab(sender.tab.id, sender.tab.windowId);
        }

        const payload = {
          type: session.mode === 'batch' ? 'BATCH_PROGRESS' : 'CAPTURE_STATUS',
          ...(session.mode === 'batch'
            ? { batchId: session.batchId, index: session.completedCount + session.skippedCount, total: session.totalJobs }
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
        const track = findTrackForTab(session, sender.tab && sender.tab.id);
        const job = currentJobOf(track);
        if (!session || !track || !job || !sender.tab) {
          sendResponse({ ok: false, error: '当前没有进行中的核查任务。' });
          return;
        }
        try {
          const shot = await captureNativePixelPng(sender.tab);
          const nextPage = await recordCaptureAndNotify(
            session,
            track,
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

    if (message.type === 'ASSIST_FINISH') {
      void withSessionLock(async () => {
        const session = await getSession();
        const track = findTrackForTab(session, sender.tab && sender.tab.id);
        if (!session || !track) {
          sendResponse({ ok: false, error: '当前没有进行中的核查任务。' });
          return;
        }
        if ((track.captureCount || 0) < 1) {
          sendResponse({ ok: false, error: '请先至少截取 1 页查询结果。' });
          return;
        }
        sendResponse({ ok: true });
        await finishTrackItemAndAdvance(session, track, null);
      });
      return true;
    }

    if (message.type === 'ASSIST_SKIP') {
      void withSessionLock(async () => {
        const session = await getSession();
        const track = findTrackForTab(session, sender.tab && sender.tab.id);
        if (!session || !track) {
          sendResponse({ ok: true });
          return;
        }
        sendResponse({ ok: true });
        await finishTrackItemAndAdvance(session, track, 'skipped_by_user');
      });
      return true;
    }

    if (message.type === 'ASSIST_CANCEL') {
      void withSessionLock(async () => {
        const session = await getSession();
        const track = findTrackForTab(session, sender.tab && sender.tab.id);
        if (!session || !track) {
          sendResponse({ ok: true });
          return;
        }
        sendResponse({ ok: true });
        await closeTrackResources(session.tracks.human);
        await closeTrackResources(session.tracks.auto);
        await setSession(null);
        if (session.mode === 'batch') {
          notifyBondBuddy(session.bondBuddyTabId, {
            type: 'BATCH_CANCELLED',
            batchId: session.batchId,
            reason: 'cancelled_by_user',
          });
        } else {
          const job = currentJobOf(track);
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
