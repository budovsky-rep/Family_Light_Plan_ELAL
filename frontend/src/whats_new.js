(() => {
  'use strict';

  const SEEN_STORAGE_KEY = 'fvp_whats_new_seen_v1';
  const CONTENT_URL = '/whats_new.json';

  // Capture Service Worker control synchronously at boot BEFORE DOMContentLoaded
  // registers /sw.js, preventing first-visit race false positives.
  const hadSwControllerAtBoot = Boolean(
    typeof navigator !== 'undefined' &&
      navigator.serviceWorker &&
      navigator.serviceWorker.controller
  );

  function getScrollBehavior() {
    try {
      if (
        typeof window !== 'undefined' &&
        typeof window.matchMedia === 'function' &&
        window.matchMedia('(prefers-reduced-motion: reduce)').matches
      ) {
        return 'auto';
      }
    } catch (_err) {
      // Ignore matchMedia errors
    }
    return 'smooth';
  }

  function getLocale() {
    const lang =
      typeof document !== 'undefined' && document.documentElement
        ? String(document.documentElement.getAttribute('lang') || '').toLowerCase()
        : 'he';
    return lang === 'en' ? 'en' : 'he';
  }

  function readSeenId() {
    try {
      if (typeof localStorage === 'undefined') return null;
      const val = localStorage.getItem(SEEN_STORAGE_KEY);
      return val && String(val).trim() ? String(val).trim() : null;
    } catch (_err) {
      return null;
    }
  }

  function writeSeenId(entryId) {
    if (!entryId) return;
    try {
      if (typeof localStorage !== 'undefined') {
        localStorage.setItem(SEEN_STORAGE_KEY, String(entryId));
      }
    } catch (_err) {
      // Ignore storage access errors in restricted contexts
    }
  }

  function toEnglishBannerTitle(titleEn) {
    const clean = String(titleEn || '').trim();
    if (!clean) return '';
    // Keep all-caps acronyms intact (e.g. EL AL), sentence-case normal words
    if (/^[A-Z][a-z]/.test(clean)) {
      return clean.charAt(0).toLowerCase() + clean.slice(1);
    }
    return clean;
  }

  const COPY = {
    he: {
      entryLabel: 'מה חדש',
      dialogTitle: 'מה חדש ב-breezyflights',
      closeLabel: 'סגור',
      dotLabel: 'יש עדכון חדש',
      kindNew: 'חדש',
      kindImproved: 'שיפור',
      bannerPrefix: 'חדש:',
      bannerDismiss: 'הבנתי'
    },
    en: {
      entryLabel: "What's new",
      dialogTitle: "What's new on breezyflights",
      closeLabel: 'Close',
      dotLabel: 'New update available',
      kindNew: 'New',
      kindImproved: 'Improved',
      bannerPrefix: 'New:',
      bannerDismiss: 'Got it'
    }
  };

  function executeOpenOneWaySearch() {
    try {
      if (window.FVP_M6 && typeof window.FVP_M6.closeDedicatedWorkspace === 'function') {
        window.FVP_M6.closeDedicatedWorkspace();
      }
      if (window.FVP_BRIDGE && typeof window.FVP_BRIDGE.setMobileActiveTab === 'function') {
        window.FVP_BRIDGE.setMobileActiveTab('search', { scrollTop: false });
      }
      if (window.FVP_BRIDGE && typeof window.FVP_BRIDGE.setDateMode === 'function') {
        window.FVP_BRIDGE.setDateMode('ONE_WAY_SEARCH');
      }
      const searchZone = document.getElementById('zone-search');
      const owTab = document.getElementById('tab-mode-oneway');
      const scrollTarget = owTab || searchZone;
      if (scrollTarget && typeof scrollTarget.scrollIntoView === 'function') {
        scrollTarget.scrollIntoView({ block: 'nearest', behavior: getScrollBehavior() });
      }
      const focusTarget =
        (owTab && !owTab.closest('[hidden]') ? owTab : null) ||
        document.getElementById('btn-ow-dir-outbound');
      if (focusTarget && typeof focusTarget.focus === 'function') {
        focusTarget.focus();
      }
    } catch (_err) {
      // Fail gracefully without noisy console errors
    }
  }

  function executeOpenCabinFilter() {
    try {
      if (window.FVP_BRIDGE && typeof window.FVP_BRIDGE.openCabinFilter === 'function') {
        window.FVP_BRIDGE.openCabinFilter();
      }
    } catch (_err) {
      // Fail gracefully without noisy console errors
    }
  }

  function executeOpenAlerts() {
    try {
      if (window.FVP_BRIDGE && typeof window.FVP_BRIDGE.closeAllOverlaysForHome === 'function') {
        window.FVP_BRIDGE.closeAllOverlaysForHome();
      }
      if (window.FVP_M6 && typeof window.FVP_M6.openHunterView === 'function') {
        window.FVP_M6.openHunterView();
      }
    } catch (_err) {
      // Fail gracefully without noisy console errors
    }
  }

  function executeOpenFeedback() {
    try {
      if (window.FVP_FEEDBACK && typeof window.FVP_FEEDBACK.open === 'function') {
        window.FVP_FEEDBACK.open(null);
      }
    } catch (_err) {
      // Fail gracefully without noisy console errors
    }
  }

  const SUPPORTED_CTA_ACTIONS = Object.freeze({
    OPEN_ONE_WAY_SEARCH: executeOpenOneWaySearch,
    OPEN_CABIN_FILTER: executeOpenCabinFilter,
    OPEN_ALERTS: executeOpenAlerts,
    OPEN_FEEDBACK: executeOpenFeedback
  });

  function isValidEntry(entry) {
    if (!entry || typeof entry !== 'object') return false;
    if (typeof entry.id !== 'string' || !entry.id.trim()) return false;
    if (typeof entry.published_on !== 'string' || !/^\d{4}-\d{2}-\d{2}$/.test(entry.published_on)) {
      return false;
    }
    if (entry.kind !== 'NEW' && entry.kind !== 'IMPROVED') return false;
    if (typeof entry.major !== 'boolean') return false;
    if (typeof entry.title_he !== 'string' || !entry.title_he.trim()) return false;
    if (typeof entry.title_en !== 'string' || !entry.title_en.trim()) return false;
    if (typeof entry.body_he !== 'string' || !entry.body_he.trim()) return false;
    if (typeof entry.body_en !== 'string' || !entry.body_en.trim()) return false;
    return true;
  }

  function validatePayload(data) {
    if (!data || typeof data !== 'object') return null;
    if (data.schema_version !== 1) return null;
    if (!Array.isArray(data.entries) || data.entries.length === 0) return null;
    for (let i = 0; i < data.entries.length; i += 1) {
      if (!isValidEntry(data.entries[i])) return null;
    }
    return data.entries;
  }

  function getActionHandler(entry) {
    if (!entry || !entry.cta || typeof entry.cta !== 'object') return null;
    const actionId = entry.cta.action;
    if (typeof actionId !== 'string' || !Object.prototype.hasOwnProperty.call(SUPPORTED_CTA_ACTIONS, actionId)) {
      return null;
    }
    if (typeof entry.cta.label_he !== 'string' || !entry.cta.label_he.trim()) return null;
    if (typeof entry.cta.label_en !== 'string' || !entry.cta.label_en.trim()) return null;
    return SUPPORTED_CTA_ACTIONS[actionId];
  }

  const wnState = {
    initialized: false,
    entries: [],
    hasUnread: false,
    bannerEntry: null,
    hadSwControllerAtBoot,
    lastOpenerEl: null,
    suppressNextFocusRestore: false,
    elements: {
      desktopBtn: null,
      desktopLabel: null,
      desktopDot: null,
      mobileMoreBtn: null,
      mobileMoreLabel: null,
      mobileMoreDot: null,
      mobileDockDot: null,
      banner: null,
      dialog: null,
      dialogTitle: null,
      dialogClose: null,
      boardList: null
    }
  };

  function computeInitialVisibility(entries) {
    const newestId = entries[0].id;
    const seenId = readSeenId();
    if (seenId) {
      const seenIdx = entries.findIndex((entry) => entry.id === seenId);
      const unread = seenIdx === -1 ? entries.slice() : entries.slice(0, seenIdx);
      wnState.hasUnread = unread.length > 0;
      wnState.bannerEntry = unread.find((entry) => entry.major === true) || null;
      return;
    }
    if (hadSwControllerAtBoot) {
      // Returning launch visitor (SW already controlled the page before boot)
      wnState.hasUnread = true;
      wnState.bannerEntry = entries.find((entry) => entry.major === true) || null;
      return;
    }
    // Brand-new visitor: show no dot/banner and immediately seed seen key
    wnState.hasUnread = false;
    wnState.bannerEntry = null;
    writeSeenId(newestId);
  }

  function markAllSeen() {
    if (wnState.entries.length > 0) {
      writeSeenId(wnState.entries[0].id);
    }
    wnState.hasUnread = false;
    wnState.bannerEntry = null;
    syncIndicatorsAndBanner();
  }

  function syncIndicatorsAndBanner() {
    const copy = COPY[getLocale()];
    const showDots = Boolean(wnState.hasUnread);
    const dotElements = [
      wnState.elements.desktopDot,
      wnState.elements.mobileMoreDot,
      wnState.elements.mobileDockDot
    ];
    dotElements.forEach((dot) => {
      if (!dot) return;
      dot.setAttribute('aria-label', copy.dotLabel);
      if (showDots) {
        dot.removeAttribute('hidden');
      } else {
        dot.setAttribute('hidden', '');
      }
    });
    renderBanner();
  }

  function renderBanner() {
    const banner = wnState.elements.banner;
    if (!banner) return;
    const entry = wnState.bannerEntry;
    if (!entry) {
      banner.setAttribute('hidden', '');
      banner.textContent = '';
      return;
    }
    const loc = getLocale();
    const copy = COPY[loc];
    const titleText = loc === 'en' ? toEnglishBannerTitle(entry.title_en) : entry.title_he;

    banner.textContent = '';

    const copySpan = document.createElement('span');
    copySpan.className = 'wn-banner-copy';
    copySpan.textContent = `${copy.bannerPrefix} ${titleText}`;
    banner.appendChild(copySpan);

    const actionsWrap = document.createElement('div');
    actionsWrap.className = 'wn-banner-actions';

    const actionHandler = getActionHandler(entry);
    if (actionHandler) {
      const ctaBtn = document.createElement('button');
      ctaBtn.type = 'button';
      ctaBtn.className = 'wn-banner-cta';
      ctaBtn.id = 'btn-whats-new-banner-cta';
      ctaBtn.textContent = loc === 'en' ? entry.cta.label_en : entry.cta.label_he;
      ctaBtn.addEventListener('click', () => {
        markAllSeen();
        actionHandler();
      });
      actionsWrap.appendChild(ctaBtn);
    }

    const dismissBtn = document.createElement('button');
    dismissBtn.type = 'button';
    dismissBtn.className = 'wn-banner-dismiss';
    dismissBtn.id = 'btn-whats-new-dismiss';
    dismissBtn.textContent = copy.bannerDismiss;
    dismissBtn.addEventListener('click', () => {
      markAllSeen();
    });
    actionsWrap.appendChild(dismissBtn);

    banner.appendChild(actionsWrap);
    banner.removeAttribute('hidden');
  }

  function renderBoardEntries() {
    const list = wnState.elements.boardList;
    if (!list) return;
    const loc = getLocale();
    const copy = COPY[loc];
    list.textContent = '';

    wnState.entries.forEach((entry) => {
      const li = document.createElement('li');
      li.className = 'wn-board-row';
      li.setAttribute('data-entry-id', entry.id);

      const meta = document.createElement('div');
      meta.className = 'wn-row-meta';

      const status = document.createElement('span');
      status.className =
        entry.kind === 'NEW'
          ? 'wn-status-badge wn-status-new'
          : 'wn-status-badge wn-status-improved';
      status.textContent = entry.kind === 'NEW' ? copy.kindNew : copy.kindImproved;
      meta.appendChild(status);

      const dateEl = document.createElement('time');
      dateEl.className = 'wn-row-date';
      dateEl.setAttribute('datetime', entry.published_on);
      dateEl.setAttribute('dir', 'ltr');
      dateEl.textContent = entry.published_on;
      meta.appendChild(dateEl);

      const content = document.createElement('div');
      content.className = 'wn-row-content';

      const title = document.createElement('h3');
      title.className = 'wn-row-title';
      title.textContent = loc === 'en' ? entry.title_en : entry.title_he;
      content.appendChild(title);

      const body = document.createElement('p');
      body.className = 'wn-row-body';
      body.textContent = loc === 'en' ? entry.body_en : entry.body_he;
      content.appendChild(body);

      const actionHandler = getActionHandler(entry);
      if (actionHandler) {
        const ctaWrap = document.createElement('div');
        ctaWrap.className = 'wn-row-cta-wrap';

        const ctaBtn = document.createElement('button');
        ctaBtn.type = 'button';
        ctaBtn.className = 'wn-row-cta';
        ctaBtn.setAttribute('data-wn-action', entry.cta.action);
        ctaBtn.textContent = loc === 'en' ? entry.cta.label_en : entry.cta.label_he;
        ctaBtn.addEventListener('click', () => {
          closeDialog({ suppressFocusRestore: true });
          actionHandler();
        });
        ctaWrap.appendChild(ctaBtn);
        content.appendChild(ctaWrap);
      }

      li.appendChild(meta);
      li.appendChild(content);
      list.appendChild(li);
    });
  }

  function renderAll() {
    if (!wnState.initialized) return;
    const loc = getLocale();
    const copy = COPY[loc];
    if (wnState.elements.desktopLabel) {
      wnState.elements.desktopLabel.textContent = copy.entryLabel;
    }
    if (wnState.elements.mobileMoreLabel) {
      wnState.elements.mobileMoreLabel.textContent = copy.entryLabel;
    }
    if (wnState.elements.dialogTitle) {
      wnState.elements.dialogTitle.textContent = copy.dialogTitle;
    }
    if (wnState.elements.dialogClose) {
      wnState.elements.dialogClose.setAttribute('aria-label', copy.closeLabel);
    }
    syncIndicatorsAndBanner();
    renderBoardEntries();
  }

  function openDialog(openerEl) {
    const dialog = wnState.elements.dialog;
    if (!dialog) return;

    const mobileMoreSheet = document.getElementById('mobile-more-sheet');
    const openedFromMobileMore = Boolean(
      openerEl && mobileMoreSheet && mobileMoreSheet.contains(openerEl)
    );
    if (openedFromMobileMore) {
      if (window.FVP_BRIDGE && typeof window.FVP_BRIDGE.setMobileMoreOpen === 'function') {
        window.FVP_BRIDGE.setMobileMoreOpen(false);
      }
      wnState.lastOpenerEl = document.getElementById('btn-mobile-dock-more');
    } else if (openerEl && typeof openerEl.focus === 'function') {
      wnState.lastOpenerEl = openerEl;
    } else {
      wnState.lastOpenerEl =
        wnState.elements.desktopBtn || document.getElementById('btn-mobile-dock-more');
    }

    markAllSeen();
    renderBoardEntries();

    if (!dialog.open) {
      if (typeof dialog.showModal === 'function') {
        dialog.showModal();
      } else {
        dialog.setAttribute('open', '');
      }
    }
  }

  function closeDialog(opts) {
    const dialog = wnState.elements.dialog;
    if (!dialog || !dialog.open) return;
    wnState.suppressNextFocusRestore = Boolean(opts && opts.suppressFocusRestore);
    if (typeof dialog.close === 'function') {
      dialog.close();
    } else {
      dialog.removeAttribute('open');
    }
  }

  function isElementFocusable(el) {
    if (!el || !el.isConnected || typeof el.focus !== 'function') return false;
    if (el.closest('[hidden]')) return false;
    try {
      const style = window.getComputedStyle(el);
      if (style.display === 'none' || style.visibility === 'hidden') return false;
    } catch (_err) {
      // Ignore computed style errors
    }
    return true;
  }

  function mountUi() {
    if (wnState.initialized) return;

    // 1. Desktop header entry inside nav.desktop-zone-nav before #desktop-menu-wrap
    const desktopNav = document.querySelector('nav.desktop-zone-nav');
    if (desktopNav) {
      const btn = document.createElement('button');
      btn.type = 'button';
      btn.id = 'btn-whats-new';
      btn.className = 'desktop-nav-btn wn-nav-btn';
      btn.setAttribute('aria-haspopup', 'dialog');
      btn.setAttribute('aria-controls', 'whats-new-dialog');

      const labelSpan = document.createElement('span');
      labelSpan.className = 'wn-nav-label';
      btn.appendChild(labelSpan);

      const dotSpan = document.createElement('span');
      dotSpan.id = 'whats-new-dot';
      dotSpan.className = 'wn-dot';
      dotSpan.setAttribute('role', 'img');
      dotSpan.setAttribute('hidden', '');
      btn.appendChild(dotSpan);

      btn.addEventListener('click', () => openDialog(btn));

      const menuWrap = document.getElementById('desktop-menu-wrap');
      if (menuWrap && menuWrap.parentNode === desktopNav) {
        desktopNav.insertBefore(btn, menuWrap);
      } else {
        desktopNav.appendChild(btn);
      }
      wnState.elements.desktopBtn = btn;
      wnState.elements.desktopLabel = labelSpan;
      wnState.elements.desktopDot = dotSpan;
    }

    // 2. Mobile "More" sheet item after #btn-mobile-more-alerts
    const mobileAlertsBtn = document.getElementById('btn-mobile-more-alerts');
    const mobileMoreList = document.querySelector('#mobile-more-sheet .mobile-more-list');
    if (mobileMoreList) {
      const moreBtn = document.createElement('button');
      moreBtn.type = 'button';
      moreBtn.id = 'btn-mobile-more-whats-new';
      moreBtn.className = 'mobile-more-item wn-mobile-more-item';
      moreBtn.setAttribute('aria-haspopup', 'dialog');
      moreBtn.setAttribute('aria-controls', 'whats-new-dialog');

      const iconSpan = document.createElement('span');
      iconSpan.className = 'mobile-more-icon';
      iconSpan.setAttribute('aria-hidden', 'true');
      iconSpan.textContent = '✨';
      moreBtn.appendChild(iconSpan);

      const labelSpan = document.createElement('span');
      labelSpan.className = 'mobile-more-label';
      moreBtn.appendChild(labelSpan);

      const dotSpan = document.createElement('span');
      dotSpan.id = 'whats-new-mobile-more-dot';
      dotSpan.className = 'wn-dot';
      dotSpan.setAttribute('role', 'img');
      dotSpan.setAttribute('hidden', '');
      moreBtn.appendChild(dotSpan);

      moreBtn.addEventListener('click', () => openDialog(moreBtn));

      if (mobileAlertsBtn && mobileAlertsBtn.parentNode === mobileMoreList) {
        mobileAlertsBtn.insertAdjacentElement('afterend', moreBtn);
      } else {
        mobileMoreList.appendChild(moreBtn);
      }
      wnState.elements.mobileMoreBtn = moreBtn;
      wnState.elements.mobileMoreLabel = labelSpan;
      wnState.elements.mobileMoreDot = dotSpan;
    }

    // 3. Mobile dock unread indicator (<span> inside #btn-mobile-dock-more)
    const mobileDockMore = document.getElementById('btn-mobile-dock-more');
    if (mobileDockMore) {
      const dockDot = document.createElement('span');
      dockDot.id = 'whats-new-mobile-dot';
      dockDot.className = 'wn-dock-dot';
      dockDot.setAttribute('role', 'img');
      dockDot.setAttribute('hidden', '');
      mobileDockMore.appendChild(dockDot);
      wnState.elements.mobileDockDot = dockDot;
    }

    // 4. Single-line returning-visitor banner inside #zone-results before #inventory-freshness-banner
    const zoneResults = document.getElementById('zone-results');
    if (zoneResults) {
      const banner = document.createElement('div');
      banner.id = 'whats-new-banner';
      banner.className = 'wn-results-banner';
      banner.setAttribute('role', 'status');
      banner.setAttribute('hidden', '');
      const freshnessBanner = document.getElementById('inventory-freshness-banner');
      if (freshnessBanner && freshnessBanner.parentNode === zoneResults) {
        zoneResults.insertBefore(banner, freshnessBanner);
      } else {
        zoneResults.appendChild(banner);
      }
      wnState.elements.banner = banner;
    }

    // 5. Native <dialog id="whats-new-dialog"> appended to document.body
    const dialog = document.createElement('dialog');
    dialog.id = 'whats-new-dialog';
    dialog.className = 'wn-dialog';
    dialog.setAttribute('aria-labelledby', 'whats-new-dialog-title');

    const surface = document.createElement('div');
    surface.className = 'wn-dialog-surface';

    const header = document.createElement('div');
    header.className = 'wn-dialog-header';

    const title = document.createElement('h2');
    title.id = 'whats-new-dialog-title';
    title.className = 'wn-dialog-title';
    header.appendChild(title);

    const closeBtn = document.createElement('button');
    closeBtn.type = 'button';
    closeBtn.id = 'btn-whats-new-close';
    closeBtn.className = 'wn-dialog-close';
    closeBtn.textContent = '✕';
    closeBtn.addEventListener('click', () => closeDialog());
    header.appendChild(closeBtn);

    const boardList = document.createElement('ol');
    boardList.id = 'whats-new-board-list';
    boardList.className = 'wn-board-list';

    surface.appendChild(header);
    surface.appendChild(boardList);
    dialog.appendChild(surface);

    // Prevent Escape from bubbling into app.js global overlay keydown handler
    dialog.addEventListener('keydown', (ev) => {
      if (ev.key === 'Escape') {
        ev.stopPropagation();
      }
    });

    // Backdrop click closes dialog
    dialog.addEventListener('click', (ev) => {
      if (ev.target === dialog) {
        closeDialog();
      }
    });

    // Restore focus cleanly on close (unless closing to navigate via CTA)
    dialog.addEventListener('close', () => {
      if (wnState.suppressNextFocusRestore) {
        wnState.suppressNextFocusRestore = false;
        return;
      }
      const candidates = [
        wnState.lastOpenerEl,
        wnState.elements.desktopBtn,
        document.getElementById('btn-mobile-dock-more')
      ];
      for (let i = 0; i < candidates.length; i += 1) {
        if (isElementFocusable(candidates[i])) {
          candidates[i].focus();
          break;
        }
      }
    });

    document.body.appendChild(dialog);
    wnState.elements.dialog = dialog;
    wnState.elements.dialogTitle = title;
    wnState.elements.dialogClose = closeBtn;
    wnState.elements.boardList = boardList;

    // Observe <html lang> mutations to re-render HE/EN synchronously
    if (typeof MutationObserver !== 'undefined' && document.documentElement) {
      const observer = new MutationObserver(() => {
        renderAll();
      });
      observer.observe(document.documentElement, {
        attributes: true,
        attributeFilter: ['lang']
      });
    }

    wnState.initialized = true;
    renderAll();
  }

  async function initWhatsNew() {
    if (typeof fetch !== 'function' || typeof document === 'undefined' || !document.body) {
      return;
    }
    try {
      const response = await fetch(CONTENT_URL, { cache: 'no-cache' });
      if (!response || !response.ok) return;
      const data = await response.json();
      const entries = validatePayload(data);
      if (!entries) return;
      wnState.entries = entries;
      computeInitialVisibility(entries);
      mountUi();
    } catch (_err) {
      // Graceful degradation: on any fetch/parse/schema failure, create no DOM and log nothing
    }
  }

  if (typeof window !== 'undefined') {
    window.FVP_WHATS_NEW = {
      open: (openerEl) => openDialog(openerEl || null),
      close: (opts) => closeDialog(opts),
      refresh: () => renderAll(),
      getState: () => ({
        initialized: wnState.initialized,
        entryCount: wnState.entries.length,
        hasUnread: wnState.hasUnread,
        bannerEntryId: wnState.bannerEntry ? wnState.bannerEntry.id : null,
        hadSwControllerAtBoot: wnState.hadSwControllerAtBoot,
        seenId: readSeenId()
      }),
      SUPPORTED_CTA_ACTIONS: Object.keys(SUPPORTED_CTA_ACTIONS)
    };
  }

  if (typeof document !== 'undefined') {
    if (document.readyState === 'loading') {
      document.addEventListener('DOMContentLoaded', () => {
        initWhatsNew();
      });
    } else {
      initWhatsNew();
    }
  }
})();
