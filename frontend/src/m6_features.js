/* ==========================================================================
   M6/M7 Frontend Workspace & Features Module (`BonusFlights`)
   Covers:
     - First-Party Beacons (`open_proposal`, `outbound_booking_click`, `page_visit`)
     - Private Admin Analytics Console (`/admin/analytics`)
     - Full-Width Live Favorites Workspace (`/?view=favorites`)
     - Redesigned Bonus Seat Alerts Watch Board (`/?view=hunter`)
     - Contextual Search Entry Points (0-Results Radar Card & Non-Zero Hunter Strip)
     - Lossless `fvp_pending_oauth_intent_v2` Continuity
   Zero third-party scripts, zero analytics cookies, strict Hebrew RTL & BiDi isolation.
   ========================================================================== */
(function () {
  'use strict';

  const INTENT_KEY = 'fvp_pending_oauth_intent_v2';
  const IGNORE_ANALYTICS_KEY = 'fvp_ignore_analytics_v1';
  const PAGE_VISIT_SENT_KEY = 'fvp_page_visit_sent_v1';
  const UTM_CONTEXT_KEY = 'fvp_utm_ctx_v1';
  const ALERT_OPENED_SESSION_KEY = 'fvp_alert_opened_ids_v1';
  const ALERT_ATTR_CONTEXT_KEY = 'fvp_alert_attr_ctx_v1';
  const HUNTER_SEARCH_HANDOFF_KEY = 'fvp_hunter_search_handoff_v1';
  const UTM_CONTEXT_TTL_MS = 24 * 60 * 60 * 1000;
  const UTM_KEYS = ['utm_source', 'utm_medium', 'utm_campaign', 'utm_content', 'utm_term'];
  const ALERT_ATTR_TTL_MS = 60 * 60 * 1000;
  const HUNTER_HANDOFF_TTL_MS = 20 * 60 * 1000;
  const INTENT_TTL_MS = 10 * 60 * 1000;
  const QUICK_DEST_CODES = ['ROM', 'ATH', 'LON', 'PAR', 'BKK', 'NYC'];
  const AIRPORT_TO_METRO = {
    FCO: 'ROM',
    CIA: 'ROM',
    LHR: 'LON',
    LTN: 'LON',
    LGW: 'LON',
    CDG: 'PAR',
    ORY: 'PAR',
    JFK: 'NYC',
    EWR: 'NYC',
    NRT: 'TYO',
    HND: 'TYO',
    MXP: 'MIL',
    LIN: 'MIL',
    BGY: 'MIL',
    RMO: 'KIV',
    MIA: 'MIA_AREA',
    FLL: 'MIA_AREA'
  };

  const m6State = {
    // Favorites (Live M3)
    favorites: [],
    favoritesTotalCount: 0,
    favoritesBookableCount: 0,
    favoritesUnavailableCount: 0,
    favoritesLastSyncAt: null,
    favoritesLoading: false,

    // Bonus Seat Alerts (Live M4)
    alerts: [],
    alertsMeta: {
      totalUnseenMatches: 0,
      activeCount: 0,
      matchedCount: 0,
      maxActive: 15,
      lastBonusSyncAt: null,
      lastSyncAgeHours: null,
      syncHealthStatus: 'empty',
      notificationsEnabled: false,
      emailConfigured: false,
      notificationEmail: '',
      emailVerified: false
    },
    alertsLoading: false,
    checkingAllAlerts: false,
    checkingAlertIds: new Set(),
    confirmDeleteAlertId: null,
    editingAlertId: null,
    huntFormOpen: false,
    huntFormDismissed: false,
    huntFormDraft: null,
    huntFormError: null,
    huntFormErrorField: null,
    huntDestFilter: '',
    huntDestDropdownOpen: false,
    highlightAlertId: null,
    radarAnywhereSelected: [],

    // Workspace Navigation & Admin
    dedicatedView: null, // null | 'favorites' | 'hunter' | 'admin_analytics' | 'demand_heatmap'
    lastWorkspaceTab: 'favorites',
    demandHeatmapEnabled: true,
    demandFeatureChecked: false,
    demandHeatmap: {
      mode: 'months',
      onlyAvailable: false,
      loading: false,
      error: null,
      data: null,
      fetchSeq: 0,
      selectedCell: null,
      mobileSelectedCol: null
    },
    adminRange: '1d',
    adminTab: 'overview',
    adminBriefingFilter: 'all',
    adminAiBriefing: null,
    adminAiBriefingKey: '',
    adminAiBriefingLoading: false,
    adminAiBriefingError: null,
    adminAiBriefingReqSeq: 0,
    adminAiBriefingPollTimer: null,
    adminAiBriefingAutoTriggeredKeys: new Set(),
    adminDataCache: null,
    adminSettingsLoaded: false,
    adminSettingsData: null,
    adminSettingsSaving: false,
    adminMailingOverview: null,
    adminMailingDraft: null,
    adminMailingCandidates: [],
    adminMailingType: 'tuesday_deal',
    adminMailingOverride: '',
    adminMailingSubjectHe: '',
    adminMailingIntroHe: '',
    adminMailingSubjectDirty: false,
    adminMailingIntroDirty: false,
    adminMailingPreviewLocale: 'he',
    adminMailingPreviewViewport: 'desktop',
    adminMailingHistoryFilter: 'all',
    adminMailingDraftLoading: false,
    adminMailingTestSending: false,
    adminMailingSendConfirmOpen: false,
    adminMailingSending: false,
    adminMailingPollTimer: null,
    adminMailingPollFailures: 0,
    adminExcludeAdmin: true,
    adminResetPanelOpen: false,
    adminResetMode: 'before',
    adminResetCutoffLocal: '',
    adminResetConfirmPending: false,
    adminResetSubmitting: false,
    adminRenderSeq: 0,
    adminCrossFilter: null,
    pageVisitSent: false,
    utmContext: null,
    alertOpenedIds: new Set(),
    alertAttrContext: null,
    hunterSearchHandoff: null,
    sentOpenProposalKeys: new Set(),
    savingFavoriteKeys: new Set(),
    deletingFavoriteIds: new Set(),
    deletingAlertIds: new Set(),
    markingSeenAlertIds: new Set(),
    togglingAlertIds: new Set(),
    togglingEmailChannel: false,
    loadedForUserId: null,
    intentResumed: false
  };

  function bridge() {
    return window.FVP_BRIDGE || null;
  }

  function isHe() {
    const b = bridge();
    return !b || !b.getState || b.getState().locale !== 'en';
  }

  function esc(val) {
    return String(val == null ? '' : val)
      .replace(/&/g, '&amp;')
      .replace(/</g, '&lt;')
      .replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;')
      .replace(/'/g, '&#39;');
  }

  function viewportBucket() {
    const w = window.innerWidth || 1280;
    if (w < 768) return 'mobile';
    if (w < 1024) return 'tablet';
    return 'desktop';
  }

  function showToast(msg, isErrorOrVariant) {
    const isError = isErrorOrVariant === true || isErrorOrVariant === 'error';
    const root = document.getElementById('m6-toast-root');
    if (!root) return;
    const el = document.createElement('div');
    el.className = 'm6-toast' + (isError ? ' is-error' : '');
    el.setAttribute('role', 'status');
    el.textContent = msg;
    root.appendChild(el);
    setTimeout(() => {
      if (el.parentNode) el.parentNode.removeChild(el);
    }, 4200);
  }

  function formatExistingMatchesAlertToast(matchedN, he, willEmail, isUpdate = false) {
    const count = Math.max(1, Number(matchedN) || 1);
    const emailActive = willEmail !== false;
    if (he) {
      const followUp = emailActive
        ? 'נשלח מייל רק כשייפתחו מושבים חדשים בסנכרון הבא.'
        : 'נעדכן באתר רק כשייפתחו מושבים חדשים בסנכרון הבא.';
      if (isUpdate) {
        const foundPart =
          count === 1
            ? 'השינוי נשמר — נמצאה אפשרות קיימת אחת במאגר.'
            : `השינוי נשמר — נמצאו ${count} אפשרויות קיימות במאגר.`;
        return `${foundPart} ${followUp}`;
      }
      const foundPart =
        count === 1
          ? 'נמצאה אפשרות קיימת אחת במאגר — הצגנו אותה כאן.'
          : `נמצאו ${count} אפשרויות קיימות במאגר — הצגנו אותן כאן.`;
      return `${foundPart} ${followUp}`;
    }
    const followUp = emailActive
      ? "We'll email you only when new seats open on a future sync."
      : "We'll update you on site only when new seats open on a future sync.";
    const optWord = count === 1 ? 'option' : 'options';
    if (isUpdate) {
      return `Alert updated — found ${count} existing ${optWord} in inventory. ${followUp}`;
    }
    return `Found ${count} existing ${optWord} in inventory — shown here. ${followUp}`;
  }

  function showActionToast(message, actions, opts) {
    const root = document.getElementById('m6-toast-root');
    if (!root) return null;
    const options = opts && typeof opts === 'object' ? opts : {};
    const isError = options.isError === true;
    const durationMs = Math.max(1200, Number(options.durationMs) || 8000);
    const replaceExisting = options.replaceActionToasts !== false;

    if (replaceExisting) {
      root.querySelectorAll('.m6-toast.is-action-toast').forEach((existing) => {
        if (typeof existing._dismissActionToast === 'function') {
          existing._dismissActionToast();
        } else if (existing.parentNode) {
          existing.parentNode.removeChild(existing);
        }
      });
    }

    const el = document.createElement('div');
    el.className = 'm6-toast is-action-toast' + (isError ? ' is-error' : '');
    el.setAttribute('role', 'status');
    el.setAttribute('data-action-toast', 'true');

    const msgSpan = document.createElement('span');
    msgSpan.className = 'm6-toast-message';
    msgSpan.textContent = String(message || '');
    el.appendChild(msgSpan);

    const actionsWrap = document.createElement('div');
    actionsWrap.className = 'm6-toast-actions';

    let dismissed = false;
    let timerId = null;
    let remainingMs = durationMs;
    let startedAt = 0;

    const clearTimer = () => {
      if (timerId !== null) {
        clearTimeout(timerId);
        timerId = null;
      }
    };

    const dismiss = () => {
      if (dismissed) return;
      dismissed = true;
      clearTimer();
      if (el.parentNode) el.parentNode.removeChild(el);
    };
    el._dismissActionToast = dismiss;

    const startTimer = () => {
      if (dismissed) return;
      clearTimer();
      startedAt = Date.now();
      timerId = setTimeout(dismiss, Math.max(1200, remainingMs));
    };

    const pauseTimer = () => {
      if (dismissed || timerId === null) return;
      clearTimer();
      const elapsed = Math.max(0, Date.now() - startedAt);
      remainingMs = Math.max(1200, remainingMs - elapsed);
    };

    const resumeTimer = () => {
      if (dismissed) return;
      const isHovered = typeof el.matches === 'function' && el.matches(':hover');
      const isFocusedInside = document.activeElement && el.contains(document.activeElement);
      if (!isHovered && !isFocusedInside) {
        startTimer();
      }
    };

    const buttons = [];
    (Array.isArray(actions) ? actions : []).forEach((act) => {
      if (!act || !act.label) return;
      const btn = document.createElement('button');
      btn.type = 'button';
      btn.className = 'm6-toast-action-btn' + (act.variant ? ` is-${String(act.variant)}` : '');
      if (act.id) btn.setAttribute('data-toast-action', String(act.id));
      btn.textContent = String(act.label);
      btn.addEventListener('click', (ev) => {
        ev.preventDefault();
        ev.stopPropagation();
        if (dismissed || btn.disabled) return;
        buttons.forEach((b) => {
          b.disabled = true;
        });
        dismiss();
        if (typeof act.onClick === 'function') {
          act.onClick();
        }
      });
      buttons.push(btn);
      actionsWrap.appendChild(btn);
    });

    if (buttons.length > 0) {
      el.appendChild(actionsWrap);
    }

    el.addEventListener('mouseenter', pauseTimer);
    el.addEventListener('mouseleave', resumeTimer);
    el.addEventListener('focusin', pauseTimer);
    el.addEventListener('focusout', () => {
      setTimeout(resumeTimer, 0);
    });

    root.appendChild(el);
    startTimer();
    return { dismiss, el };
  }

  function getTodayIso() {
    if (typeof window !== 'undefined' && window.__FVP_REFERENCE_DATE__) {
      const cand = String(window.__FVP_REFERENCE_DATE__).trim().slice(0, 10);
      if (/^\d{4}-\d{2}-\d{2}$/.test(cand)) return cand;
    }
    const now = new Date();
    const y = now.getFullYear();
    const m = String(now.getMonth() + 1).padStart(2, '0');
    const d = String(now.getDate()).padStart(2, '0');
    return `${y}-${m}-${d}`;
  }

  function addDaysIso(isoStr, deltaDays) {
    const m = /^(\d{4})-(\d{2})-(\d{2})/.exec(String(isoStr || '').trim());
    if (!m) return isoStr;
    const utcMs = Date.UTC(Number(m[1]), Number(m[2]) - 1, Number(m[3])) + Number(deltaDays) * 86400000;
    const dt = new Date(utcMs);
    return `${dt.getUTCFullYear()}-${String(dt.getUTCMonth() + 1).padStart(2, '0')}-${String(dt.getUTCDate()).padStart(2, '0')}`;
  }

  function formatTimestampLocal(isoStr) {
    if (!isoStr) return '';
    try {
      const dt = new Date(isoStr);
      if (Number.isNaN(dt.getTime())) return String(isoStr).slice(0, 16);
      const locale = isHe() ? 'he-IL' : 'en-GB';
      return new Intl.DateTimeFormat(locale, {
        timeZone: 'Asia/Jerusalem',
        day: '2-digit',
        month: '2-digit',
        hour: '2-digit',
        minute: '2-digit',
        hour12: false
      }).format(dt);
    } catch (_e) {
      return String(isoStr).slice(0, 16).replace('T', ' ');
    }
  }

  const SHORT_MONTHS_HE_WITH_BET = [
    'בינו׳', 'בפבר׳', 'במרץ', 'באפר׳', 'במאי', 'ביונ׳',
    'ביול׳', 'באוג׳', 'בספט׳', 'באוק׳', 'בנוב׳', 'בדצמ׳'
  ];
  const SHORT_MONTHS_EN = [
    'Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun',
    'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'
  ];

  function formatToastDateRange(startIso, endIso, useHe) {
    const he = typeof useHe === 'boolean' ? useHe : isHe();
    const parseIso = (isoStr) => {
      const m = /^(\d{4})-(\d{2})-(\d{2})/.exec(String(isoStr || '').trim());
      if (!m) return null;
      const y = Number(m[1]);
      const mo = Number(m[2]);
      const d = Number(m[3]);
      if (mo < 1 || mo > 12 || d < 1 || d > 31) return null;
      return { y, mo, d };
    };
    const s = parseIso(startIso);
    const e = parseIso(endIso || startIso);
    if (!s || !e) {
      if (!endIso || startIso === endIso) return formatShortDate(startIso);
      return `${formatShortDate(startIso)}–${formatShortDate(endIso)}`;
    }
    const months = he ? SHORT_MONTHS_HE_WITH_BET : SHORT_MONTHS_EN;
    const mStart = months[s.mo - 1];
    const mEnd = months[e.mo - 1];
    if (s.y === e.y && s.mo === e.mo) {
      if (s.d === e.d) return `${s.d} ${mStart}`;
      return `${s.d}–${e.d} ${mStart}`;
    }
    return `${s.d} ${mStart}–${e.d} ${mEnd}`;
  }

  function formatShortDate(isoStr) {
    const m = /^(\d{4})-(\d{2})-(\d{2})/.exec(String(isoStr || ''));
    if (!m) return String(isoStr || '');
    return `${m[3]}/${m[2]}/${m[1].slice(2)}`;
  }

  function getDestCatalog() {
    const b = bridge();
    if (b && typeof b.getDestinationCatalog === 'function') {
      const list = b.getDestinationCatalog();
      if (Array.isArray(list) && list.length > 0) return list;
    }
    return [
      { code: 'ROM', labelHe: 'רומא, איטליה', labelEn: 'Rome, Italy', shortHe: 'רומא', shortEn: 'Rome', icon: '🏛️' },
      { code: 'ATH', labelHe: 'אתונה, יוון', labelEn: 'Athens, Greece', shortHe: 'אתונה', shortEn: 'Athens', icon: '🏺' },
      { code: 'LON', labelHe: 'לונדון, בריטניה', labelEn: 'London, UK', shortHe: 'לונדון', shortEn: 'London', icon: '🎡' },
      { code: 'PAR', labelHe: 'פריז, צרפת', labelEn: 'Paris, France', shortHe: 'פריז', shortEn: 'Paris', icon: '🗼' },
      { code: 'BKK', labelHe: 'בנגקוק, תאילנד', labelEn: 'Bangkok, Thailand', shortHe: 'בנגקוק', shortEn: 'Bangkok', icon: '🛕' },
      { code: 'NYC', labelHe: 'ניו יורק, ארה״ב', labelEn: 'New York, USA', shortHe: 'ניו יורק', shortEn: 'New York', icon: '🗽' }
    ];
  }

  function resolveDestDisplay(code, useHeOverride) {
    const he = typeof useHeOverride === 'boolean' ? useHeOverride : isHe();
    const norm = String(code || '').trim().toUpperCase();
    const mapped = AIRPORT_TO_METRO[norm] || norm;
    const cat = getDestCatalog();
    const hit = cat.find((c) => c.code === norm) || cat.find((c) => c.code === mapped);
    if (hit) {
      return {
        code: hit.code,
        name: he ? hit.shortHe : hit.shortEn,
        fullLabel: he ? hit.labelHe : hit.labelEn,
        icon: hit.icon || '✈️'
      };
    }
    return { code: norm, name: norm, fullLabel: norm, icon: '✈️' };
  }

  function normalizeDestCodeForCatalog(code) {
    const norm = String(code || '').trim().toUpperCase();
    if (!norm || norm === 'ANYWHERE') return '';
    const cat = getDestCatalog();
    if (cat.some((c) => c.code === norm)) return norm;
    if (AIRPORT_TO_METRO[norm] && cat.some((c) => c.code === AIRPORT_TO_METRO[norm])) {
      return AIRPORT_TO_METRO[norm];
    }
    return norm;
  }

  function getHolidayCatalog() {
    const b = bridge();
    if (b && typeof b.getUpcomingHolidaysCatalog === 'function') {
      const list = b.getUpcomingHolidaysCatalog();
      if (Array.isArray(list) && list.length > 0) return list;
    }
    return [
      { holiday_code: 'PESACH', target_year: 2027, label_he: 'חופשת פסח', label_en: 'Passover Break' },
      { holiday_code: 'SHAVUOT', target_year: 2027, label_he: 'חופשת שבועות', label_en: 'Shavuot Break' },
      { holiday_code: 'SUMMER_JUNE_20_30', target_year: 2027, label_he: 'החופש הגדול — 20–30 ביוני', label_en: 'Summer Break — June 20–30' },
      { holiday_code: 'SUMMER_JULY', target_year: 2027, label_he: 'החופש הגדול — יולי', label_en: 'Summer Break — July' },
      { holiday_code: 'SUMMER_AUGUST', target_year: 2027, label_he: 'החופש הגדול — אוגוסט', label_en: 'Summer Break — August' },
      { holiday_code: 'ROSH_HASHANAH', target_year: 2027, label_he: 'ראש השנה', label_en: 'Rosh Hashanah' },
      { holiday_code: 'SUKKOT', target_year: 2027, label_he: 'חופשת סוכות', label_en: 'Sukkot Break' },
      { holiday_code: 'HANUKKAH', target_year: 2027, label_he: 'חופשת חנוכה', label_en: 'Hanukkah Break' }
    ];
  }

  const HOLIDAY_DISPLAY_LABELS = {
    BEST_YEAR_MAXIMIZER: { he: 'החופשה הכי משתלמת בשנה הקרובה', en: 'Best Value Vacation This Year' },
    WEEKEND_GETAWAY: { he: 'סופ״שים (ה׳–ש׳)', en: 'Weekends (Thu–Sat)' },
    PESACH: { he: 'פסח', en: 'Passover' },
    SUKKOT: { he: 'סוכות', en: 'Sukkot' },
    HANUKKAH: { he: 'חנוכה', en: 'Hanukkah' },
    ROSH_HASHANAH: { he: 'ראש השנה', en: 'Rosh Hashanah' },
    SHAVUOT: { he: 'שבועות', en: 'Shavuot' },
    PURIM: { he: 'פורים', en: 'Purim' },
    YOM_HAATZMAUT: { he: 'יום העצמאות', en: 'Independence Day' },
    LAG_BAOMER: { he: 'ל״ג בעומר', en: 'Lag BaOmer' },
    SUMMER_JUNE_20_30: { he: 'תחילת החופש הגדול (20–30 ביוני)', en: 'Early Summer Break (Jun 20–30)' },
    SUMMER_JULY: { he: 'יולי (חופש גדול)', en: 'Summer Break — July' },
    SUMMER_AUGUST: { he: 'אוגוסט (חופש גדול)', en: 'Summer Break — August' },
    YOM_KIPPUR_SUKKOT: { he: 'יום כיפור וסוכות', en: 'Yom Kippur & Sukkot' },
    YOM_KIPPUR_SUKKOT_BRIDGE: { he: 'גשר כיפור–סוכות', en: 'Yom Kippur–Sukkot Bridge' },
    ROSH_HASHANAH_KIPPUR_BRIDGE: { he: 'גשר ראש השנה–כיפור', en: 'Rosh Hashanah–Yom Kippur Bridge' },
    FULL_TISHREI: { he: 'חגי תשרי', en: 'All Tishrei Holidays' }
  };

  function resolveHolidayDisplayLabel(code, labelHe, he) {
    const norm = String(code || '').trim().toUpperCase();
    const mapped = HOLIDAY_DISPLAY_LABELS[norm];
    if (he) {
      if (labelHe && String(labelHe).trim() && String(labelHe).trim().toUpperCase() !== norm) {
        return String(labelHe).trim();
      }
      return (mapped && mapped.he) || String(labelHe || norm);
    }
    return (mapped && mapped.en) || String(norm);
  }

  function formatCabinLabelForLocale(cabin, useHe) {
    const he = typeof useHe === 'boolean' ? useHe : isHe();
    const c = String(cabin || 'ECONOMY').trim().toUpperCase();
    if (he) {
      return { ECONOMY: 'תיירים', PREMIUM: 'פרימיום', BUSINESS: 'עסקים' }[c] || c;
    }
    return { ECONOMY: 'Economy', PREMIUM: 'Premium', BUSINESS: 'Business' }[c] || c;
  }

  function formatCabinListForLocale(cabins, useHe) {
    const valid = ['ECONOMY', 'PREMIUM', 'BUSINESS'];
    const arr = Array.isArray(cabins) ? cabins : [cabins];
    const seen = new Set();
    arr.forEach((raw) => {
      const c = String(raw || '').trim().toUpperCase();
      if (valid.includes(c)) seen.add(c);
    });
    const list = seen.size > 0 ? valid.filter((c) => seen.has(c)) : ['ECONOMY'];
    return list.map((c) => formatCabinLabelForLocale(c, useHe)).join(' + ');
  }

  function formatCabinLabel(cabin) {
    return formatCabinLabelForLocale(cabin, isHe());
  }

  function formatDirectionLabel(dir) {
    const d = String(dir || 'BOTH_DIRECTIONS').trim().toUpperCase();
    if (isHe()) {
      return {
        BOTH_DIRECTIONS: '⇄ הלוך ושוב בבונוס',
        ANY_DIRECTION: '→/← גם כיוון אחד',
        OUTBOUND_ONLY: '→ הלוך בלבד',
        INBOUND_ONLY: '← חזור בלבד'
      }[d] || d;
    }
    return {
      BOTH_DIRECTIONS: '⇄ Round-trip award',
      ANY_DIRECTION: '→/← Any direction',
      OUTBOUND_ONLY: '→ Outbound only',
      INBOUND_ONLY: '← Return only'
    }[d] || d;
  }

  function formatCleanApiErrorMessage(parsed, status) {
    const he = isHe();
    const p = parsed && typeof parsed === 'object' ? parsed : {};
    const code = String(p.error_code || p.error || '').trim();
    if (he && typeof p.message_he === 'string' && p.message_he.trim()) {
      return p.message_he.trim();
    }
    if (!he && typeof p.detail === 'string' && p.detail.trim()) {
      return p.detail.trim();
    }
    if (code === 'email_not_verified') {
      return he
        ? 'יש לאמת את כתובת המייל בחשבון ה-Google שלך לפני הפעלת התראות מייל (ניתן להמשיך במעקב באתר בלבד).'
        : 'Please verify your Google account email before enabling email alerts (you can continue with in-app tracking only).';
    }
    if (code === 'invalid_destinations') {
      return he
        ? 'נא לבחור בין יעד אחד ל-5 יעדים תקפים של אל על.'
        : 'Please select 1 to 5 valid EL AL destinations.';
    }
    if (code === 'invalid_dates') {
      return he
        ? 'טווח התאריכים אינו תקין — נא לבחור תאריכים עתידיים תקינים.'
        : 'Invalid date range — please choose valid future dates.';
    }
    if (code === 'alert_limit_reached') {
      return he
        ? 'הגעת למכסה של 15 התראות פעילות. השהו או מחקו התראה כדי להוסיף חדשה.'
        : 'Maximum 15 active alerts reached. Pause or delete one first.';
    }
    if (typeof p.message_he === 'string' && p.message_he.trim()) {
      return p.message_he.trim();
    }
    if (typeof p.detail === 'string' && p.detail.trim()) {
      return p.detail.trim();
    }
    if (typeof p.error === 'string' && p.error.trim() && !/^\s*[\[{]/.test(p.error)) {
      return he ? 'הפעולה לא הושלמה — נא לבדוק את הפרטים ולנסות שוב.' : p.error.trim();
    }
    if (status === 401 || status === 403) {
      return he ? 'אין הרשאה לביצוע פעולה זו — נא להתחבר מחדש.' : 'Authorization required — please sign in again.';
    }
    if (status === 422) {
      return he ? 'חלק מהשדות אינם תקינים — נא לבדוק ולנסות שוב.' : 'Some fields are invalid — please review and try again.';
    }
    return he ? 'הפעולה לא הושלמה — נא לנסות שוב.' : 'Request could not be completed — please try again.';
  }

  function normalizeBridgeApiError(err) {
    const out = err instanceof Error ? err : new Error(String(err || 'Request failed'));
    let parsed = out.payload && typeof out.payload === 'object' ? out.payload : null;
    if (!parsed && typeof out.bodyText === 'string' && out.bodyText.trim()) {
      try {
        const candidate = JSON.parse(out.bodyText);
        if (candidate && typeof candidate === 'object') parsed = candidate;
      } catch (_ignore) {
        parsed = null;
      }
    }
    out.payload = parsed || {};
    out.message = formatCleanApiErrorMessage(out.payload, out.status);
    return out;
  }

  async function apiReq(method, path, body) {
    const b = bridge();
    if (b && b.apiSend && method !== 'GET') {
      try {
        return await b.apiSend(method, path, body);
      } catch (err) {
        throw normalizeBridgeApiError(err);
      }
    }
    if (b && b.apiGet && method === 'GET') {
      try {
        return await b.apiGet(path);
      } catch (err) {
        throw normalizeBridgeApiError(err);
      }
    }
    const st = b && b.getState ? b.getState() : null;
    const headers = { Accept: 'application/json' };
    if (method !== 'GET') headers['Content-Type'] = 'application/json';
    if (st && st.auth && st.auth.csrfToken && method !== 'GET') {
      headers['X-CSRF-Token'] = st.auth.csrfToken;
    }
    if (isDeviceAnalyticsIgnored()) {
      headers['X-Analytics-Ignore'] = '1';
    }
    const resp = await fetch(path, {
      method,
      headers,
      credentials: 'same-origin',
      body: method !== 'GET' ? JSON.stringify(body || {}) : undefined
    });
    const text = await resp.text();
    let parsed = {};
    try {
      parsed = text ? JSON.parse(text) : {};
    } catch (_e) {
      parsed = {};
    }
    if (!resp.ok) {
      const err = new Error(formatCleanApiErrorMessage(parsed, resp.status));
      err.status = resp.status;
      err.bodyText = text;
      err.payload = parsed;
      throw err;
    }
    if (
      method === 'POST' &&
      path === '/api/v1/alerts' &&
      typeof window.bfMetaTrack === 'function'
    ) {
      window.bfMetaTrack('Lead', {
        content_name: 'bonus_seat_alert',
        content_category:
          body && body.destination_iata ? String(body.destination_iata) : 'ANY'
      });
    }
    return parsed;
  }

  // ------------------------------------------------------------------------
  // 1. First-Party Beacons (`POST /api/v1/analytics/events`)
  //    Zero tracking cookies; localStorage opt-out + organic page_visit gate
  // ------------------------------------------------------------------------
  function isDeviceAnalyticsIgnored() {
    try {
      return typeof localStorage !== 'undefined' && localStorage.getItem(IGNORE_ANALYTICS_KEY) === '1';
    } catch (_e) {
      return false;
    }
  }

  function setDeviceAnalyticsIgnored(ignored) {
    try {
      if (typeof localStorage === 'undefined') return false;
      if (ignored) {
        localStorage.setItem(IGNORE_ANALYTICS_KEY, '1');
      } else {
        localStorage.removeItem(IGNORE_ANALYTICS_KEY);
      }
      return true;
    } catch (_e) {
      return false;
    }
  }

  function sendBeaconEvent(eventType, data, opts) {
    try {
      if (isDeviceAnalyticsIgnored()) return false;
      const payload = Object.assign(
        {
          event_type: eventType,
          locale: isHe() ? 'he' : 'en',
          viewport_bucket: viewportBucket()
        },
        data || {}
      );
      const bodyStr = JSON.stringify(payload);
      // Prefer same-origin fetch(..., { keepalive: true }) across ALL beacon types so
      // iOS WebKit (Safari & Chrome on iOS) reliably sends Sec-Fetch-Site: same-origin
      // and avoids navigator.sendBeacon application/json Blob quirks.
      const useBeaconFirst = Boolean(opts && opts.useSendBeacon);
      if (!useBeaconFirst && typeof fetch === 'function') {
        fetch('/api/v1/analytics/events', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: bodyStr,
          keepalive: true,
          credentials: 'same-origin'
        }).catch(() => {});
        return true;
      }
      if (navigator.sendBeacon) {
        const blob = new Blob([bodyStr], { type: 'text/plain;charset=UTF-8' });
        if (navigator.sendBeacon('/api/v1/analytics/events', blob)) return true;
      }
      if (typeof fetch === 'function') {
        fetch('/api/v1/analytics/events', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: bodyStr,
          keepalive: true,
          credentials: 'same-origin'
        }).catch(() => {});
        return true;
      }
      return false;
    } catch (_e) {
      // Telemetry must never disrupt user flows
      return false;
    }
  }

  function extractClientReferrerHost() {
    try {
      const rawRef = String(document.referrer || '').trim();
      if (!rawRef) return '';
      const parsed = new URL(rawRef);
      const refHost = String(parsed.hostname || '')
        .trim()
        .toLowerCase()
        .replace(/\.$/, '')
        .replace(/^www\./, '');
      if (!refHost) return '';
      const selfHost = String((window.location && window.location.hostname) || '')
        .trim()
        .toLowerCase()
        .replace(/\.$/, '')
        .replace(/^www\./, '');
      if (selfHost && refHost === selfHost) return '';
      return refHost;
    } catch (_e) {
      return '';
    }
  }

  function detectDisplayMode() {
    try {
      if (
        (typeof window.matchMedia === 'function' &&
          window.matchMedia('(display-mode: standalone)').matches) ||
        (typeof window.navigator !== 'undefined' && window.navigator.standalone === true)
      ) {
        return 'pwa';
      }
    } catch (_e) {
      // Ignore matchMedia errors
    }
    return 'browser';
  }

  function readSessionJson(key) {
    try {
      if (typeof sessionStorage === 'undefined') return null;
      const raw = sessionStorage.getItem(key);
      if (!raw) return null;
      return JSON.parse(raw);
    } catch (_e) {
      return null;
    }
  }

  function writeSessionJson(key, value) {
    try {
      if (typeof sessionStorage === 'undefined') return;
      sessionStorage.setItem(key, JSON.stringify(value));
    } catch (_e) {
      // Ignore SecurityError / QuotaExceededError; m6State holds in-memory fallback
    }
  }

  function removeSessionKey(key) {
    try {
      if (typeof sessionStorage === 'undefined') return;
      sessionStorage.removeItem(key);
    } catch (_e) {
      // Ignore sessionStorage errors
    }
  }

  function sanitizeUtmVal(raw) {
    const s = String(raw || '')
      .replace(/[\x00-\x1f\x7f<>"'`]+/g, '')
      .trim()
      .toLowerCase();
    if (!s) return '';
    if (s.includes('@') && s.includes('.')) return '';
    return s.replace(/\s+/g, '_').slice(0, 80);
  }

  function captureUtmFromLocation() {
    try {
      const search = (window.location && window.location.search) || '';
      if (!search) return getActiveUtmContext();
      const params = new URLSearchParams(search);
      const found = {};
      UTM_KEYS.forEach((k) => {
        const val = sanitizeUtmVal(params.get(k));
        if (val) found[k] = val;
      });
      if (found.utm_source || found.utm_campaign) {
        const ctx = Object.assign({ ts: Date.now() }, found);
        m6State.utmContext = ctx;
        writeSessionJson(UTM_CONTEXT_KEY, ctx);
        return found;
      }
      return getActiveUtmContext();
    } catch (_e) {
      return getActiveUtmContext();
    }
  }

  function getActiveUtmContext() {
    try {
      const now = Date.now();
      let ctx = m6State.utmContext;
      if (!ctx || typeof ctx !== 'object') {
        ctx = readSessionJson(UTM_CONTEXT_KEY);
        if (ctx && typeof ctx === 'object') {
          m6State.utmContext = ctx;
        }
      }
      if (!ctx || typeof ctx !== 'object') return null;
      if (now - Number(ctx.ts || 0) > UTM_CONTEXT_TTL_MS) {
        m6State.utmContext = null;
        removeSessionKey(UTM_CONTEXT_KEY);
        return null;
      }
      const clean = {};
      UTM_KEYS.forEach((k) => {
        const val = sanitizeUtmVal(ctx[k]);
        if (val) clean[k] = val;
      });
      if (!clean.utm_source && !clean.utm_campaign) return null;
      return clean;
    } catch (_e) {
      return null;
    }
  }

  function buildPageVisitDedupToken(todayUtc, utmCtx) {
    if (!utmCtx) return todayUtc;
    const sig = ['utm_source', 'utm_medium', 'utm_campaign', 'utm_content']
      .map((k) => sanitizeUtmVal(utmCtx[k]))
      .join('|');
    return sig && sig !== '|||' ? `${todayUtc}|${sig}` : todayUtc;
  }

  function hasSentAlertOpenedInSession(alertId) {
    const key = String(alertId || '__generic__');
    if (m6State.alertOpenedIds.has(key)) return true;
    const list = readSessionJson(ALERT_OPENED_SESSION_KEY);
    if (Array.isArray(list) && list.includes(key)) {
      m6State.alertOpenedIds.add(key);
      return true;
    }
    return false;
  }

  function markAlertOpenedInSession(alertId) {
    const key = String(alertId || '__generic__');
    m6State.alertOpenedIds.add(key);
    const existing = readSessionJson(ALERT_OPENED_SESSION_KEY);
    const nextList = Array.isArray(existing) ? existing.filter((x) => typeof x === 'string') : [];
    if (!nextList.includes(key)) {
      nextList.push(key);
    }
    writeSessionJson(ALERT_OPENED_SESSION_KEY, nextList.slice(-50));
  }

  function saveAlertAttributionContext(alertId, entrySource) {
    const ctx = {
      alert_id: String(alertId || '').trim(),
      entry_source: entrySource === 'email' || entrySource === 'email_footer' ? entrySource : 'in_app',
      ts: Date.now()
    };
    m6State.alertAttrContext = ctx;
    writeSessionJson(ALERT_ATTR_CONTEXT_KEY, ctx);
  }

  function getActiveAlertAttributionContext(alertId) {
    const now = Date.now();
    let ctx = m6State.alertAttrContext;
    if (!ctx || typeof ctx !== 'object') {
      ctx = readSessionJson(ALERT_ATTR_CONTEXT_KEY);
      if (ctx && typeof ctx === 'object') {
        m6State.alertAttrContext = ctx;
      }
    }
    if (!ctx || typeof ctx !== 'object') return null;
    if (now - Number(ctx.ts || 0) > ALERT_ATTR_TTL_MS) {
      m6State.alertAttrContext = null;
      removeSessionKey(ALERT_ATTR_CONTEXT_KEY);
      return null;
    }
    const wantId = String(alertId || '').trim();
    const ctxId = String(ctx.alert_id || '').trim();
    if (wantId && ctxId && wantId !== ctxId) return null;
    return ctx;
  }

  function getActiveAlertEntrySource(alertId) {
    const ctx = getActiveAlertAttributionContext(alertId);
    if (ctx && (ctx.entry_source === 'email' || ctx.entry_source === 'email_footer')) {
      return ctx.entry_source;
    }
    return 'in_app';
  }

  function saveHunterSearchHandoff(alertId, destinationIata, entrySource) {
    const handoff = {
      alert_id: String(alertId || '').trim(),
      destination_iata: String(destinationIata || '').trim().toUpperCase(),
      entry_source: entrySource === 'email' || entrySource === 'email_footer' ? entrySource : 'in_app',
      ts: Date.now()
    };
    m6State.hunterSearchHandoff = handoff;
    writeSessionJson(HUNTER_SEARCH_HANDOFF_KEY, handoff);
  }

  function clearHunterSearchAttribution() {
    m6State.hunterSearchHandoff = null;
    removeSessionKey(HUNTER_SEARCH_HANDOFF_KEY);
  }

  function destMatchesMetro(codeA, codeB) {
    const a = String(codeA || '').trim().toUpperCase();
    const b = String(codeB || '').trim().toUpperCase();
    if (!a || !b) return false;
    if (a === b) return true;
    const mA = AIRPORT_TO_METRO[a] || a;
    const mB = AIRPORT_TO_METRO[b] || b;
    return mA === mB;
  }

  function getActiveHunterSearchHandoff(proposalDestIata) {
    const now = Date.now();
    let handoff = m6State.hunterSearchHandoff;
    if (!handoff || typeof handoff !== 'object') {
      handoff = readSessionJson(HUNTER_SEARCH_HANDOFF_KEY);
      if (handoff && typeof handoff === 'object') {
        m6State.hunterSearchHandoff = handoff;
      }
    }
    if (!handoff || typeof handoff !== 'object') return null;
    if (now - Number(handoff.ts || 0) > HUNTER_HANDOFF_TTL_MS) {
      clearHunterSearchAttribution();
      return null;
    }
    const hDest = String(handoff.destination_iata || '').trim().toUpperCase();
    const pDest = String(proposalDestIata || '').trim().toUpperCase();
    if (hDest && hDest !== 'ANYWHERE' && pDest && pDest !== 'ANYWHERE') {
      if (!destMatchesMetro(hDest, pDest)) return null;
    }
    return handoff;
  }

  function triggerPageVisitCheck(opts) {
    try {
      const currPath = (window.location.pathname || '/').replace(/\/+$/, '') || '/';
      if (currPath === '/admin/analytics') return false;
      if (isDeviceAnalyticsIgnored()) return false;
      if (m6State.pageVisitSent) return false;
      const hasTrustedGesture = Boolean(
        m6State.hasHumanInteraction || (opts && opts.trustedGesture === true)
      );
      if (!hasTrustedGesture) return false;
      const todayUtc = new Date().toISOString().slice(0, 10);
      const utmCtx = captureUtmFromLocation();
      const visitDedupToken = buildPageVisitDedupToken(todayUtc, utmCtx);
      try {
        if (
          typeof sessionStorage !== 'undefined' &&
          sessionStorage.getItem(PAGE_VISIT_SENT_KEY) === visitDedupToken
        ) {
          m6State.pageVisitSent = true;
          return false;
        }
      } catch (_ssReadErr) {
        // Continue with in-memory guard if sessionStorage is unavailable
      }
      if (typeof navigator !== 'undefined' && navigator.webdriver) return false;
      if (document.visibilityState !== 'visible') return false;
      if (document.prerendering) return false;
      if (Number(window.innerWidth || 0) <= 0) return false;

      m6State.pageVisitSent = true;
      try {
        if (typeof sessionStorage !== 'undefined') {
          sessionStorage.setItem(PAGE_VISIT_SENT_KEY, visitDedupToken);
        }
      } catch (_ssWriteErr) {
        // Ignore sessionStorage restrictions
      }
      const refHost = extractClientReferrerHost() || 'direct';
      const dispMode = detectDisplayMode();
      const pvMeta = Object.assign(
        {
          path: currPath,
          source: 'client_js',
          display_mode: dispMode
        },
        utmCtx || {}
      );
      return sendBeaconEvent(
        'page_visit',
        {
          referrer_host: refHost,
          display_mode: dispMode,
          metadata: pvMeta
        },
        { preferFetch: true }
      );
    } catch (_e) {
      return false;
    }
  }

  function scheduleOrganicPageVisit() {
    if (m6State.pageVisitSent) return;
    const currPath = (window.location.pathname || '/').replace(/\/+$/, '') || '/';
    if (currPath === '/admin/analytics') return;
    if (isDeviceAnalyticsIgnored()) return;
    if (typeof navigator !== 'undefined' && navigator.webdriver) return;
    try {
      const todayUtc = new Date().toISOString().slice(0, 10);
      const utmCtx = captureUtmFromLocation();
      const visitDedupToken = buildPageVisitDedupToken(todayUtc, utmCtx);
      if (
        typeof sessionStorage !== 'undefined' &&
        sessionStorage.getItem(PAGE_VISIT_SENT_KEY) === visitDedupToken
      ) {
        m6State.pageVisitSent = true;
        return;
      }
    } catch (_ssErr) {
      // Continue with in-memory guard
    }

    // Require at least one browser-trusted human interaction (ev.isTrusted === true)
    // before emitting page_visit, eliminating 15-min headless/synthetic monitor probes
    // that load `/` with spoofed mobile Chrome UAs and zero real gestures.
    const gestureEvents = ['pointerdown', 'pointermove', 'touchstart', 'wheel', 'scroll', 'keydown'];
    const listenerOpts = { passive: true, capture: true };

    const detachGestureListeners = () => {
      gestureEvents.forEach((evName) => {
        window.removeEventListener(evName, onHumanGesture, listenerOpts);
      });
    };

    const onReveal = () => {
      if (triggerPageVisitCheck() || m6State.pageVisitSent) {
        document.removeEventListener('visibilitychange', onReveal);
        document.removeEventListener('prerenderingchange', onReveal);
      }
    };

    function onHumanGesture(ev) {
      if (!ev || ev.isTrusted !== true) return;
      m6State.hasHumanInteraction = true;
      detachGestureListeners();
      if (triggerPageVisitCheck({ trustedGesture: true }) || m6State.pageVisitSent) {
        return;
      }
      if (document.visibilityState !== 'visible' || document.prerendering) {
        document.addEventListener('visibilitychange', onReveal);
        if (document.prerendering) {
          document.addEventListener('prerenderingchange', onReveal, { once: true });
        }
      }
    }

    gestureEvents.forEach((evName) => {
      window.addEventListener(evName, onHumanGesture, listenerOpts);
    });
  }

  function recordOpenProposalBeacon(proposal, trigger) {
    if (!proposal) return;
    const pid = String(proposal.id || '');
    const key = `${pid}:${trigger}`;
    if (m6State.sentOpenProposalKeys.has(key)) return;
    m6State.sentOpenProposalKeys.add(key);
    const it = proposal.itinerary || {};
    const flightDateRef =
      it.departure_date ||
      it.return_date ||
      (proposal && proposal.flight_date) ||
      it.flight_date ||
      '';
    const activeUtm = getActiveUtmContext();
    const opMeta = { trigger: String(trigger || 'expand') };
    if (activeUtm) {
      if (activeUtm.utm_source) opMeta.utm_source = activeUtm.utm_source;
      if (activeUtm.utm_campaign) opMeta.utm_campaign = activeUtm.utm_campaign;
      if (activeUtm.utm_content) opMeta.utm_content = activeUtm.utm_content;
    }
    sendBeaconEvent('open_proposal', {
      proposal_id: pid || undefined,
      destination_iata: it.destination_iata || undefined,
      travel_month: flightDateRef ? String(flightDateRef).slice(0, 7) : undefined,
      holiday_code: Array.isArray(proposal.associated_holiday_codes) && proposal.associated_holiday_codes[0]
        ? String(proposal.associated_holiday_codes[0])
        : undefined,
      metadata: opMeta
    });
    if (typeof window.bfMetaTrack === 'function') {
      window.bfMetaTrack('ViewContent', {
        content_type: 'flight_proposal',
        content_ids: it.destination_iata ? [String(it.destination_iata)] : undefined
      });
    }
  }

  function recordOutboundBookingBeacon(proposal, target, variant, extraOpts) {
    const extra = extraOpts && typeof extraOpts === 'object' ? extraOpts : {};
    const it = (proposal && proposal.itinerary) || {};
    const destIata = it.destination_iata || (proposal && proposal.destination_iata) || undefined;
    const flightDateRef =
      it.departure_date ||
      it.return_date ||
      (proposal && proposal.flight_date) ||
      it.flight_date ||
      '';

    let resolvedSource = 'search';
    let resolvedAlertId = extra.alert_id || (proposal && proposal._fvpAlertId) || '';
    let resolvedEntrySource = extra.alert_entry_source || '';

    if (extra.source) {
      resolvedSource = String(extra.source);
    } else if (proposal && proposal._fvpAnalyticsSource) {
      resolvedSource = String(proposal._fvpAnalyticsSource);
    } else if (
      (proposal && String(proposal.id || '').startsWith('hunter-')) ||
      m6State.dedicatedView === 'hunter'
    ) {
      resolvedSource = 'hunter_alert';
    } else if (m6State.dedicatedView === 'favorites') {
      resolvedSource = 'favorites';
    } else {
      const handoff = getActiveHunterSearchHandoff(destIata);
      if (handoff) {
        resolvedSource = 'hunter_alert';
        if (!resolvedAlertId && handoff.alert_id) resolvedAlertId = handoff.alert_id;
        if (!resolvedEntrySource && handoff.entry_source) resolvedEntrySource = handoff.entry_source;
      }
    }

    const meta = {
      cta_variant: String(variant || 'full_party'),
      bonus_coverage: String(it.bonus_direction_coverage || 'NONE'),
      source: resolvedSource
    };
    const activeUtmOut = getActiveUtmContext();
    if (activeUtmOut) {
      if (activeUtmOut.utm_source) meta.utm_source = activeUtmOut.utm_source;
      if (activeUtmOut.utm_campaign) meta.utm_campaign = activeUtmOut.utm_campaign;
      if (activeUtmOut.utm_content) meta.utm_content = activeUtmOut.utm_content;
    }
    if (resolvedSource === 'hunter_alert') {
      if (resolvedAlertId) {
        meta.alert_id = String(resolvedAlertId);
      }
      meta.alert_entry_source =
        resolvedEntrySource === 'email' || resolvedEntrySource === 'email_footer'
          ? resolvedEntrySource
          : getActiveAlertEntrySource(resolvedAlertId);
    }

    sendBeaconEvent('outbound_booking_click', {
      proposal_id: proposal && proposal.id ? String(proposal.id) : undefined,
      destination_iata: destIata,
      travel_month: flightDateRef ? String(flightDateRef).slice(0, 7) : undefined,
      holiday_code:
        proposal && Array.isArray(proposal.associated_holiday_codes) && proposal.associated_holiday_codes[0]
          ? String(proposal.associated_holiday_codes[0])
          : undefined,
      outbound_target: target || 'ELAL_BOOKING',
      metadata: meta
    });
    if (typeof window.bfMetaTrack === 'function') {
      window.bfMetaTrack(
        'OutboundElAlClick',
        {
          destination_iata: destIata || undefined,
          source: resolvedSource
        },
        true
      );
    }
  }

  // ------------------------------------------------------------------------
  // 2. Lossless Guest-to-Signed-In Continuity (`fvp_pending_oauth_intent_v2`)
  // ------------------------------------------------------------------------
  function captureSearchStateSnapshot() {
    const b = bridge();
    const st = b && b.getState ? b.getState() : {};
    const holSel = document.getElementById('select-direct-holiday');
    const holOpt = holSel && holSel.selectedOptions && holSel.selectedOptions[0];
    return {
      dateSelectionMode: st.dateSelectionMode || 'HOLIDAY_DIRECT_INTENT',
      uiDateMode:
        b && typeof b.getUiDateMode === 'function'
          ? b.getUiDateMode()
          : (st.dateSelectionMode || 'HOLIDAY_DIRECT_INTENT'),
      searchDirection: st.searchDirection || 'ROUND_TRIP',
      dateWindowMode: st.dateWindowMode || 'EXACT',
      flexWindowStart: st.flexWindowStart || null,
      flexWindowEnd: st.flexWindowEnd || null,
      flexMinNights: st.flexMinNights != null ? Number(st.flexMinNights) : 6,
      flexMaxNights: st.flexMaxNights != null ? Number(st.flexMaxNights) : 8,
      smartPreset: st.smartPreset || 'BEST_YEAR_MAXIMIZER',
      weekendFlexDays: st.weekendFlexDays != null ? Number(st.weekendFlexDays) : 1,
      directHolidayCode: (holSel && holSel.value) || 'BEST_YEAR_MAXIMIZER',
      directTargetYear: holOpt && holOpt.dataset && holOpt.dataset.year ? Number(holOpt.dataset.year) : null,
      depDate: (document.getElementById('input-dep-date') || {}).value || null,
      retDate: (document.getElementById('input-ret-date') || {}).value || null,
      flexDays: Number((document.getElementById('input-flex-days') || {}).value || 2),
      destinations: b && b.getSelectedDestinationCodes ? b.getSelectedDestinationCodes() : ['ANYWHERE'],
      minNights: Number((document.getElementById('input-min-nights') || {}).value || 4),
      maxNights: Number((document.getElementById('input-max-nights') || {}).value || 7),
      bridgeDays: Number((document.getElementById('input-bridge-days') || {}).value || 3),
      selectedCabins: Array.isArray(st.selectedCabins) ? st.selectedCabins.slice() : []
    };
  }

  function savePendingOAuthIntent(pendingAction) {
    const b = bridge();
    const st = b && b.getState ? b.getState() : {};
    if (b && b.syncProfileStateFromDom) b.syncProfileStateFromDom();
    const prof = st.profile || { adults_count: 2, matmid_points_balance: 0, children: [] };
    const envelope = {
      version: 2,
      created_at_ms: Date.now(),
      ttl_ms: INTENT_TTL_MS,
      profile_draft: {
        adults_count: Number(prof.adults_count || 2),
        matmid_points_balance: Number(prof.matmid_points_balance || 0),
        children: (prof.children || []).map((c) => ({
          child_age_years: Number(c.child_age_years ?? 6),
          framework_type: c.framework_type || null
        }))
      },
      search_state: captureSearchStateSnapshot(),
      pending_action: pendingAction
    };
    try {
      sessionStorage.setItem(INTENT_KEY, JSON.stringify(envelope));
    } catch (_e) {
      // Ignore restricted storage
    }
  }

  function startOAuthWithIntent(pendingAction) {
    const b = bridge();
    const st = b && b.getState ? b.getState() : {};
    const canSignIn = Boolean(st.auth && (st.auth.oauthConfigured || st.auth.testMode));
    if (!canSignIn) {
      showToast(
        isHe()
          ? 'התחברות Google טרם הוגדרה בשרת זה.'
          : 'Google OAuth is not configured on this server yet.',
        true
      );
      return;
    }
    savePendingOAuthIntent(pendingAction);
    try {
      sessionStorage.setItem('bf_meta_oauth_pending', String(Date.now()));
    } catch (_mErr) {
      // Ignore sessionStorage restrictions
    }
    const lang = isHe() ? 'he' : 'en';
    const loginUrl = `/api/v1/auth/google/login?lang=${encodeURIComponent(lang)}&return_to=${encodeURIComponent('/?resume_intent=1')}`;
    window.location.assign(loginUrl);
  }

  function restoreSearchStateDom(searchState) {
    if (!searchState || typeof searchState !== 'object') return;
    const b = bridge();
    const st = b && b.getState ? b.getState() : null;
    const uiMode = searchState.uiDateMode || searchState.dateSelectionMode;
    if (uiMode && b && b.setDateMode) {
      if (uiMode === 'ONE_WAY_SEARCH') {
        b.setDateMode('ONE_WAY_SEARCH', {
          direction: searchState.searchDirection || 'OUTBOUND_ONLY'
        });
      } else {
        b.setDateMode(uiMode);
      }
    }
    const setVal = (id, v) => {
      const el = document.getElementById(id);
      if (el && v != null && v !== '') {
        el.value = String(v);
        el.dispatchEvent(new Event('input', { bubbles: true }));
      }
    };
    setVal('input-dep-date', searchState.depDate);
    setVal('input-ret-date', searchState.retDate);
    setVal('input-flex-days', searchState.flexDays);
    setVal('input-min-nights', searchState.minNights);
    setVal('input-max-nights', searchState.maxNights);
    setVal('input-bridge-days', searchState.bridgeDays);
    if (st) {
      if (searchState.flexWindowStart) st.flexWindowStart = String(searchState.flexWindowStart);
      if (searchState.flexWindowEnd) st.flexWindowEnd = String(searchState.flexWindowEnd);
      if (searchState.flexMinNights != null && Number.isFinite(Number(searchState.flexMinNights))) {
        st.flexMinNights = Number(searchState.flexMinNights);
      }
      if (searchState.flexMaxNights != null && Number.isFinite(Number(searchState.flexMaxNights))) {
        st.flexMaxNights = Number(searchState.flexMaxNights);
      }
    }
    if (searchState.dateWindowMode && b && typeof b.setDateWindowMode === 'function') {
      b.setDateWindowMode(searchState.dateWindowMode);
    } else if (st && searchState.dateWindowMode) {
      st.dateWindowMode = searchState.dateWindowMode;
    }
    if (searchState.directHolidayCode) {
      setVal('select-direct-holiday', searchState.directHolidayCode);
    }
    if (searchState.smartPreset && b && typeof b.setSmartPreset === 'function') {
      b.setSmartPreset(searchState.smartPreset, {
        holidayCode: searchState.directHolidayCode || undefined
      });
    } else if (st && searchState.smartPreset) {
      st.smartPreset = searchState.smartPreset;
    }
    if (searchState.weekendFlexDays != null && b && typeof b.setWeekendFlexDays === 'function') {
      b.setWeekendFlexDays(Number(searchState.weekendFlexDays));
    } else if (st && searchState.weekendFlexDays != null) {
      st.weekendFlexDays = Number(searchState.weekendFlexDays);
    }
    if (Array.isArray(searchState.selectedCabins) && b && typeof b.setSelectedCabins === 'function') {
      b.setSelectedCabins(searchState.selectedCabins);
    }
  }

  function cleanResumeQueryParam() {
    try {
      const u = new URL(window.location.href);
      if (u.searchParams.has('resume_intent')) {
        u.searchParams.delete('resume_intent');
        window.history.replaceState(null, '', u.pathname + (u.search ? u.search : ''));
      }
    } catch (_e) {
      // ignore
    }
  }

  async function resumePendingOAuthIntentIfAny() {
    if (m6State.intentResumed) return;
    m6State.intentResumed = true;
    let raw = null;
    try {
      raw = sessionStorage.getItem(INTENT_KEY);
    } catch (_e) {
      return;
    }
    if (!raw) return;

    let env = null;
    try {
      env = JSON.parse(raw);
    } catch (_e) {
      sessionStorage.removeItem(INTENT_KEY);
      return;
    }

    const nowMs = Date.now();
    if (!env || env.version !== 2 || nowMs - Number(env.created_at_ms || 0) > Number(env.ttl_ms || INTENT_TTL_MS)) {
      sessionStorage.removeItem(INTENT_KEY);
      cleanResumeQueryParam();
      return;
    }

    const b = bridge();
    const st = b && b.getState ? b.getState() : {};
    const isAuthed = Boolean(st.auth && st.auth.authenticated);

    if (!isAuthed) {
      restoreSearchStateDom(env.search_state);
      return;
    }

    sessionStorage.removeItem(INTENT_KEY);
    cleanResumeQueryParam();
    restoreSearchStateDom(env.search_state);

    const act = env.pending_action;
    if (!act || !act.type) return;

    try {
      if (act.type === 'SAVE_FAVORITE' && act.payload && act.payload.proposal_snapshot) {
        const saved = await apiReq('POST', '/api/v1/favorites', act.payload);
        await refreshAccountShortlistAndAlerts();
        const city = isHe() ? saved.destination_city_he : saved.destination_city_en;
        showToast(
          isHe()
            ? `התחברת בהצלחה — החופשה ל${city} נשמרה למועדפים`
            : `Signed in — ${city} trip saved to favorites`
        );
      } else if (act.type === 'CREATE_ALERT' && act.payload) {
        const wantsEmail = act.payload.notify_email !== false;
        const onAlertResumedCreated = (created) => {
          openHunterView({ highlightAlertId: created && created.id });
          const matchedN = Number((created && created.live_matches_count) || 0);
          showToast(
            matchedN > 0
              ? formatExistingMatchesAlertToast(matchedN, isHe(), Boolean(created && created.notify_email))
              : (isHe() ? 'ההתראה הופעלה ונבדקה מול המלאי — נעדכן בסנכרון הבא.' : 'Alert active and checked against live inventory.')
          );
        };
        if (!wantsEmail || st.notificationsOptIn || act.payload.enable_notifications) {
          const created = await apiReq('POST', '/api/v1/alerts', act.payload);
          await refreshAccountShortlistAndAlerts();
          onAlertResumedCreated(created);
        } else {
          openAlertConsentModal(act.payload, onAlertResumedCreated);
        }
      } else if (act.type === 'OPEN_FAVORITES') {
        openFavoritesView();
      } else if (act.type === 'OPEN_HUNTER') {
        openHunterView(act.payload || null);
      } else if (act.type === 'OPEN_HUNTER_PREFILL') {
        const prefillObj = act.payload && act.payload.prefill ? act.payload.prefill : (act.payload || null);
        openHunterView(prefillObj ? { prefill: prefillObj } : null);
      }
    } catch (err) {
      const code = (err && err.payload && (err.payload.error_code || err.payload.error)) || '';
      if (code === 'notifications_opt_in_required') {
        openAlertConsentModal(act.payload, (created) => {
          openHunterView({ highlightAlertId: created && created.id });
          const matchedN = Number((created && created.live_matches_count) || 0);
          showToast(
            matchedN > 0
              ? formatExistingMatchesAlertToast(matchedN, isHe(), Boolean(created && created.notify_email))
              : (isHe() ? 'ההתראה הופעלה ונבדקה מול המלאי — נעדכן בסנכרון הבא.' : 'Alert active and checked against live inventory.')
          );
        });
      } else if (code === 'duplicate_alert') {
        openHunterView({ highlightAlertId: err.payload.existing_alert_id });
        showToast(isHe() ? 'התראה זהה כבר פעילה אצלך — סימנו אותה ברשימה.' : 'An identical alert is already active.');
      } else if (code === 'alert_limit_reached') {
        showToast(isHe() ? 'הגעת למכסה של 15 התראות פעילות. השהו או מחקו התראה כדי להוסיף חדשה.' : 'Maximum 15 active alerts reached. Pause or delete one first.', true);
      } else {
        showToast(err.message || (isHe() ? 'שגיאה בהשלמת הפעולה' : 'Could not complete action'), true);
      }
    }
  }

  // ------------------------------------------------------------------------
  // 3. Live Data Sync (`GET /api/v1/favorites` + `GET /api/v1/alerts`) & Badges
  // ------------------------------------------------------------------------
  function applyFavoritesPayload(favData) {
    if (!favData || typeof favData !== 'object') return;
    m6State.favorites = Array.isArray(favData.items) ? favData.items : [];
    m6State.favoritesTotalCount = Number(favData.total_count ?? favData.count ?? m6State.favorites.length);
    m6State.favoritesBookableCount = Number(
      favData.bookable_count ?? m6State.favorites.filter((i) => i && i.is_bookable).length
    );
    m6State.favoritesUnavailableCount = Number(
      favData.unavailable_count ?? m6State.favorites.filter((i) => i && !i.is_bookable).length
    );
    m6State.favoritesLastSyncAt = favData.last_bonus_sync_at || null;
  }

  function applyAlertsPayload(alData) {
    if (!alData || typeof alData !== 'object') return;
    const b = bridge();
    const st = b && b.getState ? b.getState() : null;
    let derivedSyncAgeHours = null;
    if (alData.last_sync_age_hours != null && Number.isFinite(Number(alData.last_sync_age_hours))) {
      derivedSyncAgeHours = Number(alData.last_sync_age_hours);
    } else if (alData.last_bonus_sync_at) {
      const parsedSyncMs = Date.parse(String(alData.last_bonus_sync_at));
      if (Number.isFinite(parsedSyncMs)) {
        derivedSyncAgeHours = Math.max(0, (Date.now() - parsedSyncMs) / 3600000);
      }
    }
    m6State.alerts = Array.isArray(alData.alerts) ? alData.alerts : [];
    const nextNotifEnabled = Boolean(alData.notifications_enabled);
    m6State.alertsMeta = {
      totalUnseenMatches: Number(alData.total_unseen_matches || 0),
      activeCount: Number(
        alData.active_count ?? m6State.alerts.filter((a) => a.status === 'ACTIVE' || a.status === 'TRIGGERED').length
      ),
      matchedCount: Number(
        alData.matched_count ?? m6State.alerts.filter((a) => a.status === 'TRIGGERED').length
      ),
      maxActive: Number(alData.max_active || 15),
      lastBonusSyncAt: alData.last_bonus_sync_at || null,
      lastSyncAgeHours: derivedSyncAgeHours,
      syncHealthStatus: String(alData.sync_health_status || 'empty'),
      notificationsEnabled: nextNotifEnabled,
      emailConfigured: Boolean(alData.email_configured),
      notificationEmail: alData.notification_email || (st && st.auth && st.auth.user && st.auth.user.email) || '',
      emailVerified: Boolean(alData.email_verified)
    };
    if (st) st.notificationsOptIn = nextNotifEnabled;
    const optEl = document.getElementById('input-notifications-opt-in');
    if (optEl) optEl.checked = nextNotifEnabled;
  }

  async function refreshAccountShortlistAndAlerts() {
    const b = bridge();
    const st = b && b.getState ? b.getState() : null;
    if (!st || !st.auth || !st.auth.authenticated) {
      m6State.favorites = [];
      m6State.favoritesTotalCount = 0;
      m6State.favoritesBookableCount = 0;
      m6State.favoritesUnavailableCount = 0;
      m6State.favoritesLastSyncAt = null;
      m6State.alerts = [];
      m6State.alertsMeta.totalUnseenMatches = 0;
      m6State.alertsMeta.activeCount = 0;
      m6State.alertsMeta.matchedCount = 0;
      m6State.loadedForUserId = null;
      updateNavBadges();
      if (m6State.dedicatedView === 'favorites' || m6State.dedicatedView === 'hunter') {
        renderWorkspaceView();
      }
      return;
    }
    try {
      const [favData, alData] = await Promise.all([
        apiReq('GET', '/api/v1/favorites'),
        apiReq('GET', '/api/v1/alerts')
      ]);
      applyFavoritesPayload(favData);
      applyAlertsPayload(alData);
      m6State.loadedForUserId = st.auth.user ? st.auth.user.id : 'authed';
      updateNavBadges();
      syncProposalFavoriteButtons();
      if (m6State.dedicatedView === 'favorites' || m6State.dedicatedView === 'hunter') {
        renderWorkspaceView();
      }
    } catch (_e) {
      // Non-fatal
    }
  }

  async function refreshFavoritesOnly() {
    const b = bridge();
    const st = b && b.getState ? b.getState() : null;
    if (!st || !st.auth || !st.auth.authenticated) return false;
    if (m6State.favoritesLoading) return false;
    m6State.favoritesLoading = true;
    if (m6State.dedicatedView === 'favorites') renderWorkspaceView();
    try {
      const favData = await apiReq('GET', '/api/v1/favorites');
      applyFavoritesPayload(favData);
      updateNavBadges();
      syncProposalFavoriteButtons();
      return true;
    } catch (err) {
      showToast(err.message || (isHe() ? 'רענון המועדפים נכשל' : 'Failed to refresh favorites'), true);
      return false;
    } finally {
      m6State.favoritesLoading = false;
      if (m6State.dedicatedView === 'favorites') renderWorkspaceView();
    }
  }

  async function refreshAlertsOnly() {
    const b = bridge();
    const st = b && b.getState ? b.getState() : null;
    if (!st || !st.auth || !st.auth.authenticated) return;
    m6State.alertsLoading = true;
    if (m6State.dedicatedView === 'hunter') renderWorkspaceView();
    try {
      const alData = await apiReq('GET', '/api/v1/alerts');
      applyAlertsPayload(alData);
      updateNavBadges();
    } catch (err) {
      showToast(err.message || (isHe() ? 'טעינת ההתראות נכשלה' : 'Failed to load alerts'), true);
    } finally {
      m6State.alertsLoading = false;
      if (m6State.dedicatedView === 'hunter') renderWorkspaceView();
    }
  }

  function updateNavBadges() {
    const favCnt = m6State.favorites.length;
    const unseenCnt = Number(m6State.alertsMeta.totalUnseenMatches || 0);
    const activeCnt = Number(m6State.alertsMeta.activeCount || 0);

    const favBadge = document.getElementById('m6-nav-favorites-badge');
    if (favBadge) {
      favBadge.textContent = String(favCnt);
      if (favCnt > 0) favBadge.removeAttribute('hidden');
      else favBadge.setAttribute('hidden', '');
    }

    const alertBadgeIds = ['m6-nav-hunter-badge', 'm6-menu-alerts-badge', 'm6-mobile-more-alerts-badge'];
    const he = isHe();
    const unseenLabel =
      unseenCnt > 0
        ? (he
            ? (unseenCnt === 1 ? 'התאמה חדשה אחת למושבי בונוס' : `${unseenCnt} התאמות חדשות למושבי בונוס`)
            : (unseenCnt === 1 ? '1 new bonus seat match' : `${unseenCnt} new bonus seat matches`))
        : '';
    alertBadgeIds.forEach((badgeId) => {
      const badgeEl = document.getElementById(badgeId);
      if (!badgeEl) return;
      if (unseenCnt > 0) {
        badgeEl.textContent = String(unseenCnt);
        badgeEl.classList.add('is-unseen');
        badgeEl.setAttribute('title', unseenLabel);
        badgeEl.setAttribute('aria-label', unseenLabel);
        badgeEl.removeAttribute('hidden');
      } else {
        badgeEl.textContent = '0';
        badgeEl.classList.remove('is-unseen');
        badgeEl.removeAttribute('title');
        badgeEl.removeAttribute('aria-label');
        badgeEl.setAttribute('hidden', '');
      }
    });

    const acctBadge = document.getElementById('m6-account-nav-badge');
    if (acctBadge) {
      if (unseenCnt > 0) {
        acctBadge.textContent = String(unseenCnt);
        acctBadge.classList.add('is-unseen');
        acctBadge.setAttribute('title', unseenLabel);
        acctBadge.setAttribute('aria-label', unseenLabel);
        acctBadge.removeAttribute('hidden');
      } else {
        acctBadge.textContent = '0';
        acctBadge.classList.remove('is-unseen');
        acctBadge.removeAttribute('title');
        acctBadge.removeAttribute('aria-label');
        acctBadge.setAttribute('hidden', '');
      }
    }

    const mobSavedBadge = document.getElementById('m6-mobile-saved-badge');
    if (mobSavedBadge) {
      mobSavedBadge.textContent = String(favCnt);
      mobSavedBadge.classList.remove('is-unseen');
      if (favCnt > 0) mobSavedBadge.removeAttribute('hidden');
      else mobSavedBadge.setAttribute('hidden', '');
    }

    const mobBadge = document.getElementById('m6-mobile-dossier-badge');
    if (mobBadge) {
      const mobVal = unseenCnt > 0 ? unseenCnt : favCnt + activeCnt;
      mobBadge.textContent = String(mobVal);
      mobBadge.classList.toggle('is-unseen', unseenCnt > 0);
      if (mobVal > 0) mobBadge.removeAttribute('hidden');
      else mobBadge.setAttribute('hidden', '');
    }
  }

  function syncNavActiveStates() {
    const isFav = m6State.dedicatedView === 'favorites';
    const isHunt = m6State.dedicatedView === 'hunter';
    const isDemand = m6State.dedicatedView === 'demand_heatmap';
    const isAdminView = m6State.dedicatedView === 'admin_analytics';
    const isWs = isFav || isHunt;

    const favBtn = document.getElementById('btn-open-favorites');
    const huntBtn = document.getElementById('btn-open-hunter');
    const menuAlertsBtn = document.getElementById('btn-menu-alerts');
    const mobMoreAlertsBtn = document.getElementById('btn-mobile-more-alerts');
    const menuDemandBtn = document.getElementById('btn-menu-demand-heatmap');
    const mobMoreDemandBtn = document.getElementById('btn-mobile-more-demand-heatmap');
    const menuAdminBtn = document.getElementById('btn-menu-admin');
    const mobMoreAdminBtn = document.getElementById('btn-mobile-more-admin');
    const mobSavedBtn = document.getElementById('btn-mobile-dock-saved');
    const mobBtn = document.getElementById('btn-mobile-dock-dossier');

    if (favBtn) {
      favBtn.classList.toggle('active', isFav);
      favBtn.setAttribute('aria-current', isFav ? 'page' : 'false');
    }
    if (huntBtn) {
      huntBtn.classList.toggle('active', isHunt);
      huntBtn.setAttribute('aria-current', isHunt ? 'page' : 'false');
    }
    if (menuAlertsBtn) {
      menuAlertsBtn.classList.toggle('active', isHunt);
      menuAlertsBtn.setAttribute('aria-current', isHunt ? 'page' : 'false');
    }
    if (mobMoreAlertsBtn) {
      mobMoreAlertsBtn.classList.toggle('active', isHunt);
      mobMoreAlertsBtn.setAttribute('aria-current', isHunt ? 'page' : 'false');
    }
    if (menuDemandBtn) {
      menuDemandBtn.classList.toggle('active', isDemand);
      menuDemandBtn.setAttribute('aria-current', isDemand ? 'page' : 'false');
    }
    if (mobMoreDemandBtn) {
      mobMoreDemandBtn.classList.toggle('active', isDemand);
      mobMoreDemandBtn.setAttribute('aria-current', isDemand ? 'page' : 'false');
    }
    if (menuAdminBtn) {
      menuAdminBtn.classList.toggle('active', isAdminView);
      menuAdminBtn.setAttribute('aria-current', isAdminView ? 'page' : 'false');
    }
    if (mobMoreAdminBtn) {
      mobMoreAdminBtn.classList.toggle('active', isAdminView);
      mobMoreAdminBtn.setAttribute('aria-current', isAdminView ? 'page' : 'false');
    }
    if (mobSavedBtn) {
      mobSavedBtn.classList.toggle('active', isFav);
      mobSavedBtn.setAttribute('aria-current', isFav ? 'page' : 'false');
    }
    if (isWs || isDemand || isAdminView) {
      ['btn-mobile-dock-search', 'btn-mobile-dock-results', 'btn-mobile-dock-more'].forEach((id) => {
        const bEl = document.getElementById(id);
        if (bEl) {
          bEl.classList.remove('active');
          bEl.removeAttribute('aria-current');
        }
      });
    }
    if (mobBtn) {
      mobBtn.classList.toggle('active', isWs);
      if (isWs || isDemand) {
        document.querySelectorAll('.mobile-dock-btn[data-dock-zone]').forEach((bEl) => {
          bEl.classList.remove('active');
        });
      }
    }
  }

  function syncDemandHeatmapMenuVisibility() {
    const disabled = m6State.demandHeatmapEnabled === false;
    ['btn-menu-demand-heatmap', 'btn-mobile-more-demand-heatmap'].forEach((id) => {
      const el = document.getElementById(id);
      if (!el) return;
      if (disabled) {
        el.setAttribute('hidden', '');
      } else {
        el.removeAttribute('hidden');
      }
    });
  }

  async function syncDemandHeatmapFeatureFlag(sessionData) {
    const b = bridge();
    const st = b && b.getState ? b.getState() : null;
    let flag = undefined;
    if (sessionData && typeof sessionData.demand_heatmap_enabled === 'boolean') {
      flag = sessionData.demand_heatmap_enabled;
    } else if (st && st.auth && typeof st.auth.demandHeatmapEnabled === 'boolean') {
      flag = st.auth.demandHeatmapEnabled;
    } else if (st && st.auth && typeof st.auth.demand_heatmap_enabled === 'boolean') {
      flag = st.auth.demand_heatmap_enabled;
    } else if (st && typeof st.demandHeatmapEnabled === 'boolean') {
      flag = st.demandHeatmapEnabled;
    } else if (st && typeof st.demand_heatmap_enabled === 'boolean') {
      flag = st.demand_heatmap_enabled;
    }

    if (typeof flag === 'boolean') {
      m6State.demandHeatmapEnabled = flag;
      m6State.demandFeatureChecked = true;
      syncDemandHeatmapMenuVisibility();
      return;
    }

    syncDemandHeatmapMenuVisibility();
    if (m6State.demandFeatureChecked) return;
    m6State.demandFeatureChecked = true;
    try {
      const sess = await apiReq('GET', '/api/v1/auth/session');
      if (sess && typeof sess.demand_heatmap_enabled === 'boolean') {
        m6State.demandHeatmapEnabled = sess.demand_heatmap_enabled;
        syncDemandHeatmapMenuVisibility();
      }
    } catch (_e) {
      // Keep default visible if session endpoint check fails
    }
  }

  function normalizeFlightNumber(val) {
    return String(val || '').replace(/\s+/g, '').trim().toUpperCase();
  }

  function extractLegFlightNumber(obj, side) {
    if (!obj || typeof obj !== 'object') return '';
    const fieldName = side === 'inbound' ? 'inbound_flight_number' : 'outbound_flight_number';
    const legsField = side === 'inbound' ? 'inbound_legs' : 'outbound_legs';
    const direct = normalizeFlightNumber(obj[fieldName]);
    if (direct) return direct;
    const sources = [
      obj.itinerary,
      obj.live_proposal && obj.live_proposal.itinerary,
      obj.live_proposal,
      obj.proposal_snapshot && obj.proposal_snapshot.itinerary,
      obj.proposal_snapshot
    ];
    for (let i = 0; i < sources.length; i += 1) {
      const src = sources[i];
      if (!src || typeof src !== 'object') continue;
      const fromField = normalizeFlightNumber(src[fieldName]);
      if (fromField) return fromField;
      const legs = Array.isArray(src[legsField]) ? src[legsField] : null;
      if (legs && legs.length > 0 && legs[0] && typeof legs[0] === 'object') {
        const fromLeg = normalizeFlightNumber(legs[0].flight_number);
        if (fromLeg) return fromLeg;
      }
    }
    return '';
  }

  function isProposalSaved(proposal) {
    if (!proposal || !m6State.favorites.length) return null;
    const it = proposal.itinerary || {};
    const pid = String(proposal.id || '');
    const dest = String(it.destination_iata || '').trim().toUpperCase();
    const retOrig = String(it.return_origin_iata || dest).trim().toUpperCase();
    const dep = String(it.departure_date || '').slice(0, 10);
    const ret = String(it.return_date || '').slice(0, 10);
    const pCov = String(it.bonus_direction_coverage || '').trim().toUpperCase();
    const pIsOw = Boolean(
      proposal.is_one_way ||
      it.is_one_way ||
      pCov === 'OUTBOUND_ONLY' ||
      pCov === 'INBOUND_ONLY' ||
      Boolean(dep) !== Boolean(ret)
    );
    const pOwDir = pIsOw
      ? (String(proposal.one_way_direction || it.one_way_direction || '').trim().toUpperCase() ||
          (pCov === 'INBOUND_ONLY' || (!dep && Boolean(ret)) ? 'INBOUND' : 'OUTBOUND'))
      : '';
    const pOutFlt = extractLegFlightNumber(proposal, 'outbound');
    const pInFlt = extractLegFlightNumber(proposal, 'inbound');
    return (
      m6State.favorites.find((f) => {
        if (pid && f.source_proposal_id && f.source_proposal_id === pid) return true;
        if (pid && f.live_proposal && String(f.live_proposal.id || '') === pid) return true;
        const fDest = String(f.destination_iata || '').trim().toUpperCase();
        const fRetOrig = String(f.return_origin_iata || fDest).trim().toUpperCase();
        const fDep = String(f.departure_date || '').slice(0, 10);
        const fRet = String(f.return_date || '').slice(0, 10);
        const fCov = String(f.bonus_direction_coverage || '').trim().toUpperCase();
        const fIsOw = Boolean(f.is_one_way || Boolean(fDep) !== Boolean(fRet));
        const fOwDir = fIsOw
          ? (String(f.one_way_direction || '').trim().toUpperCase() ||
              (fCov === 'INBOUND_ONLY' || (!fDep && Boolean(fRet)) ? 'INBOUND' : 'OUTBOUND'))
          : '';
        if (pIsOw !== fIsOw) return false;
        if (pIsOw && pOwDir !== fOwDir) return false;
        if (
          fDest !== dest ||
          fRetOrig !== retOrig ||
          fDep !== dep ||
          fRet !== ret ||
          !Boolean(dep || ret)
        ) {
          return false;
        }
        const fOutFlt = extractLegFlightNumber(f, 'outbound');
        const fInFlt = extractLegFlightNumber(f, 'inbound');
        if ((!pIsOw || pOwDir === 'OUTBOUND') && pOutFlt && fOutFlt && pOutFlt !== fOutFlt) {
          return false;
        }
        if ((!pIsOw || pOwDir === 'INBOUND') && pInFlt && fInFlt && pInFlt !== fInFlt) {
          return false;
        }
        return true;
      }) || null
    );
  }

  function resolveSavedFavoriteForTrigger(proposal, triggerEl) {
    if (triggerEl && m6State.favorites.length) {
      const cardEl =
        typeof triggerEl.closest === 'function' ? triggerEl.closest('[data-proposal-key]') : null;
      const rawKey = String(
        (typeof triggerEl.getAttribute === 'function' && triggerEl.getAttribute('data-proposal-key')) ||
          (cardEl && cardEl.getAttribute('data-proposal-key')) ||
          ''
      ).trim();
      if (rawKey.startsWith('fav:')) {
        const favIdFromKey = rawKey.slice(4);
        if (favIdFromKey) {
          const byKey = m6State.favorites.find((f) => f && String(f.id || '') === favIdFromKey);
          if (byKey) return byKey;
        }
      }
      const favWrap =
        typeof triggerEl.closest === 'function' ? triggerEl.closest('.m6-fav-card-wrap') : null;
      const favIdFromWrap = favWrap ? String(favWrap.getAttribute('data-fav-id') || '').trim() : '';
      if (favIdFromWrap) {
        const byWrap = m6State.favorites.find((f) => f && String(f.id || '') === favIdFromWrap);
        if (byWrap) return byWrap;
      }
    }
    return isProposalSaved(proposal);
  }

  function syncProposalFavoriteButtons() {
    const b = bridge();
    document.querySelectorAll('.btn-save-favorite').forEach((btn) => {
      let prop = null;
      if (b && typeof b.resolveProposalFromTrigger === 'function') {
        prop = b.resolveProposalFromTrigger(btn);
      } else {
        const st = b && b.getState ? b.getState() : null;
        const idx = Number(btn.getAttribute('data-proposal-idx'));
        prop = st && Array.isArray(st.visibleRenderableProposals) ? st.visibleRenderableProposals[idx] : null;
      }
      if (!prop) return;
      const saved = resolveSavedFavoriteForTrigger(prop, btn);
      btn.classList.toggle('is-saved', Boolean(saved));
      btn.setAttribute('aria-pressed', saved ? 'true' : 'false');
      btn.setAttribute(
        'aria-label',
        saved
          ? (isHe() ? 'הסרת חופשה מהמועדפים' : 'Remove trip from favorites')
          : (isHe() ? 'שמירת חופשה למועדפים' : 'Save trip to favorites')
      );
      const iconEl = btn.querySelector('.btn-save-favorite-icon');
      const lblEl = btn.querySelector('.btn-save-favorite-label');
      if (iconEl) iconEl.textContent = saved ? '♥' : '♡';
      if (lblEl) lblEl.textContent = saved ? (isHe() ? 'שמור' : 'Saved') : isHe() ? 'שמירה' : 'Save';
    });
  }

  // ------------------------------------------------------------------------
  // 4. Lightweight Overlay Modals (Guest Value Sheet, Email Opt-In & One-Way Alert)
  // ------------------------------------------------------------------------
  let lastOverlayOpener = null;
  let activeOneWayModalCtx = null;
  let activeValueSheetCtx = null;
  let activeAlertConsentCtx = null;

  function maxIsoDate(a, b) {
    const sa = String(a || '').slice(0, 10);
    const sb = String(b || '').slice(0, 10);
    if (!sa) return sb;
    if (!sb) return sa;
    return sb > sa ? sb : sa;
  }

  function clampInboundSearchStart(retIso, todayIso) {
    const ret = String(retIso || '').slice(0, 10);
    if (!ret) return ret;
    const today = String(todayIso || getTodayIso()).slice(0, 10);
    const clamped = maxIsoDate(today, addDaysIso(ret, -5));
    return clamped > ret ? ret : clamped;
  }

  function resolveOneWayModalErrorText(modalState, he) {
    if (!modalState || typeof modalState !== 'object') return '';
    const code = String(modalState.errorCode || '').trim();
    if (code === 'invalid_exact_date') {
      return he ? 'נא לבחור תאריך יעד תקין.' : 'Please choose a valid target date.';
    }
    if (code === 'past_exact_date') {
      return he ? 'תאריך היעד חייב להיות היום או בעתיד.' : 'Target date must be today or in the future.';
    }
    if (code === 'invalid_range_dates') {
      return he ? 'נא לבחור תאריכי התחלה וסיום תקינים.' : 'Please choose valid start and end dates.';
    }
    if (code === 'past_range_dates') {
      return he ? 'נא לבחור תאריכים מהיום ואילך.' : 'Please choose dates from today onward.';
    }
    if (code === 'end_before_start') {
      return he ? 'תאריך הסיום חייב להיות בתאריך ההתחלה או אחריו.' : 'End date must be on or after the start date.';
    }
    if (code === 'alert_limit_reached') {
      return he
        ? 'הגעת למכסה של 15 התראות פעילות. השהו או מחקו התראה כדי להוסיף חדשה.'
        : 'Maximum 15 active alerts reached. Pause or delete one first.';
    }
    if (code === 'invalid_dates') {
      return he
        ? (modalState.errorFallbackHe || 'נא לבחור תאריכים תקינים.')
        : (modalState.errorFallbackEn || 'Please choose valid dates.');
    }
    if (code === 'invalid_seats') {
      return he
        ? (modalState.errorFallbackHe || 'מספר המושבים חייב להיות בין 1 ל-8.')
        : (modalState.errorFallbackEn || 'Required seats must be between 1 and 8.');
    }
    if (code === 'not_found') {
      return he
        ? 'ההתראה כבר אינה קיימת (ייתכן שנמחקה).'
        : 'This alert no longer exists (it may have been deleted).';
    }
    if (code === 'notifications_opt_in_required') {
      return he
        ? 'התראות המייל בחשבונך כבויות כרגע. לחצו שוב על "שמירת השינוי" כדי לאשר הפעלת מייל, או בטלו את הסימון למעקב באתר בלבד.'
        : 'Email alerts are currently off for your account. Click "Save change" again to confirm enabling email, or uncheck it for on-site tracking only.';
    }
    if (code) {
      return he
        ? (modalState.errorFallbackHe || modalState.errorFallback || 'שמירת ההתראה נכשלה')
        : (modalState.errorFallbackEn || modalState.errorFallback || 'Could not save alert');
    }
    return String(modalState.errorMsg || '');
  }

  function closeOverlay(opts) {
    const root = document.getElementById('m6-overlay-root');
    if (root) root.innerHTML = '';
    activeOneWayModalCtx = null;
    activeValueSheetCtx = null;
    activeAlertConsentCtx = null;
    const shouldRestore = !opts || opts.restoreFocus !== false;
    const opener = lastOverlayOpener;
    lastOverlayOpener = null;
    if (shouldRestore && opener && opener.isConnected && typeof opener.focus === 'function') {
      try {
        opener.focus();
      } catch (_e) {
        // ignore focus errors
      }
    }
  }

  function openContextualValueSheet(kind, titleOrResolver, pendingAction) {
    const root = document.getElementById('m6-overlay-root');
    if (!root) return;
    activeOneWayModalCtx = null;
    activeAlertConsentCtx = null;
    activeValueSheetCtx = { kind, titleOrResolver, pendingAction };
    if (!lastOverlayOpener) {
      lastOverlayOpener = document.activeElement || null;
    }
    const he = isHe();
    const titleText =
      typeof titleOrResolver === 'function'
        ? String(titleOrResolver(he) || '')
        : titleOrResolver && typeof titleOrResolver === 'object'
          ? String(he ? (titleOrResolver.he || titleOrResolver.en || '') : (titleOrResolver.en || titleOrResolver.he || ''))
          : String(titleOrResolver || '');
    const promiseText = he
      ? 'כל נתוני החיפוש, הרכב הנוסעים וההצעה שבחרת יישמרו אוטומטית וימתינו לך מיד עם החזרה.'
      : 'Your search filters, travelers, and chosen trip will be preserved automatically and ready when you return.';
    const ctaText = he ? 'המשך עם Google לשמירה' : 'Continue with Google to Save';
    const cancelText = he ? 'המשך כאורח' : 'Continue as Guest';

    root.innerHTML = `
      <div class="m6-backdrop" data-m6-close="1"></div>
      <div class="m6-modal" id="m6-value-sheet-modal" role="dialog" aria-modal="true" aria-label="${esc(titleText)}">
        <div class="m6-modal-header">
          <strong>${kind === 'alert' ? '🎯' : '♥'} ${esc(titleText)}</strong>
          <button type="button" class="m6-modal-close" data-m6-close="1" aria-label="${he ? 'סגירה' : 'Close'}">✕</button>
        </div>
        <div class="m6-modal-body">
          <p style="margin:0;font-size:0.95rem;line-height:1.55;">${esc(promiseText)}</p>
          <div class="m6-modal-actions">
            <button type="button" class="m6-btn-secondary" data-m6-close="1">${esc(cancelText)}</button>
            <button type="button" class="m6-btn-primary" id="m6-btn-oauth-continue">${esc(ctaText)}</button>
          </div>
        </div>
      </div>
    `;
    const btnGo = document.getElementById('m6-btn-oauth-continue');
    if (btnGo) {
      btnGo.addEventListener('click', () => startOAuthWithIntent(pendingAction));
    }
  }

  function openAlertConsentModal(alertPayload, onDone) {
    const root = document.getElementById('m6-overlay-root');
    if (!root) return;
    activeOneWayModalCtx = null;
    activeValueSheetCtx = null;
    activeAlertConsentCtx = { alertPayload, onDone };
    if (!lastOverlayOpener) {
      lastOverlayOpener = document.activeElement || null;
    }
    const he = isHe();
    const b = bridge();
    const st = b && b.getState ? b.getState() : {};
    const email = m6State.alertsMeta.notificationEmail || (st.auth && st.auth.user && st.auth.user.email) || '';
    root.innerHTML = `
      <div class="m6-backdrop" data-m6-close="1"></div>
      <div class="m6-modal" id="m6-alert-consent-modal" role="dialog" aria-modal="true" aria-label="${he ? 'בחירת אופן ההתראה' : 'Choose Alert Delivery'}">
        <div class="m6-modal-header">
          <strong>🔔 ${he ? 'בחירת אופן ההתראה למושבי הבונוס' : 'Choose Bonus-Seat Alert Delivery'}</strong>
          <button type="button" class="m6-modal-close" data-m6-close="1" aria-label="${he ? 'סגירה' : 'Close'}">✕</button>
        </div>
        <div class="m6-modal-body">
          <p style="margin:0;font-size:0.92rem;line-height:1.55;">
            ${
              he
                ? 'אפשר להפעיל גם שליחת מייל לכתובת בחשבון ה-Google שלך, או להמשיך במעקב חי בתוך האתר בלבד.'
                : 'You can enable email alerts to your verified Google email, or continue tracking live in-app only.'
            }
          </p>
          <div style="font-size:0.86rem;color:var(--m6-ink-secondary);">
            ${he ? 'כתובת מייל מאומתת:' : 'Verified Google email:'} <strong class="m6-num" dir="ltr">${esc(email)}</strong>
          </div>
          <div class="m6-modal-actions">
            <button type="button" class="m6-btn-secondary" id="m6-consent-inapp-only">📱 ${he ? 'מעקב באתר בלבד' : 'In-App Only'}</button>
            <button type="button" class="m6-btn-primary" id="m6-consent-enable-email">✉️ ${he ? 'אישור מייל והפעלת התראה' : 'Allow Email & Activate'}</button>
          </div>
        </div>
      </div>
    `;

    const btnInApp = document.getElementById('m6-consent-inapp-only');
    const btnEmail = document.getElementById('m6-consent-enable-email');
    let consentSubmitting = false;

    const submitChoice = async (withEmail) => {
      if (consentSubmitting) return;
      consentSubmitting = true;
      [btnInApp, btnEmail].forEach((el) => {
        if (!el) return;
        el.disabled = true;
        el.setAttribute('aria-busy', 'true');
      });
      const finalPayload = Object.assign({}, alertPayload, {
        notify_email: Boolean(withEmail),
        enable_notifications: Boolean(withEmail)
      });
      try {
        const res = await apiReq('POST', '/api/v1/alerts', finalPayload);
        if (withEmail) {
          if (st) st.notificationsOptIn = true;
          const mainOptIn = document.getElementById('input-notifications-opt-in');
          if (mainOptIn) mainOptIn.checked = true;
        }
        closeOverlay();
        await refreshAccountShortlistAndAlerts();
        if (typeof onDone === 'function') onDone(res);
      } catch (err) {
        const heNow = isHe();
        const code = (err && err.payload && (err.payload.error_code || err.payload.error)) || '';
        if (code === 'duplicate_alert') {
          closeOverlay();
          openHunterView({ highlightAlertId: err.payload.existing_alert_id });
          showToast(heNow ? 'התראה זהה כבר פעילה אצלך — סימנו אותה ברשימה.' : 'An identical alert is already active.');
        } else {
          showToast(err.message || (heNow ? 'שגיאה ביצירת ההתראה' : 'Could not create alert'), true);
        }
      } finally {
        consentSubmitting = false;
        [btnInApp, btnEmail].forEach((el) => {
          if (!el) return;
          el.disabled = false;
          el.removeAttribute('aria-busy');
        });
      }
    };

    if (btnInApp) btnInApp.addEventListener('click', () => submitChoice(false));
    if (btnEmail) btnEmail.addEventListener('click', () => submitChoice(true));
  }

  function resolveOneWayAlertContext(proposal, opts) {
    const it = (proposal && proposal.itinerary) || {};
    const optDir = String((opts && opts.missingDirection) || '').trim().toUpperCase();
    const cov = String(it.bonus_direction_coverage || '').trim().toUpperCase();
    const depIso = String(it.departure_date || '').slice(0, 10);
    const retIso = String(it.return_date || '').slice(0, 10);
    let missingDir = 'OUTBOUND_ONLY';
    if (optDir === 'OUTBOUND_ONLY' || optDir === 'INBOUND_ONLY') {
      missingDir = optDir;
    } else if (
      cov === 'INBOUND_ONLY' ||
      String(proposal.one_way_direction || it.one_way_direction || '').toUpperCase() === 'INBOUND' ||
      (!depIso && Boolean(retIso))
    ) {
      missingDir = 'OUTBOUND_ONLY';
    } else if (
      cov === 'OUTBOUND_ONLY' ||
      String(proposal.one_way_direction || it.one_way_direction || '').toUpperCase() === 'OUTBOUND' ||
      (Boolean(depIso) && !retIso)
    ) {
      missingDir = 'INBOUND_ONLY';
    }

    const today = getTodayIso();
    const existingDateIso =
      missingDir === 'OUTBOUND_ONLY'
        ? (retIso || String(proposal.flight_date || it.flight_date || '').slice(0, 10) || addDaysIso(today, 21))
        : (depIso || String(proposal.flight_date || it.flight_date || '').slice(0, 10) || addDaysIso(today, 21));

    const rawDest =
      missingDir === 'INBOUND_ONLY'
        ? (it.return_origin_iata || it.destination_iata || '')
        : (it.destination_iata || it.return_origin_iata || '');
    const catalogDest = normalizeDestCodeForCatalog(rawDest) || String(rawDest || '').trim().toUpperCase();
    const originIata = String(it.origin_iata || 'TLV').trim().toUpperCase() || 'TLV';

    let defaultRangeStart;
    let defaultRangeEnd;
    let defaultExactDate;
    if (missingDir === 'OUTBOUND_ONLY') {
      defaultRangeStart = maxIsoDate(today, addDaysIso(existingDateIso, -10));
      defaultRangeEnd = maxIsoDate(defaultRangeStart, addDaysIso(existingDateIso, -3));
      defaultExactDate = maxIsoDate(today, addDaysIso(existingDateIso, -7));
    } else {
      defaultRangeStart = maxIsoDate(today, addDaysIso(existingDateIso, 3));
      defaultRangeEnd = maxIsoDate(defaultRangeStart, addDaysIso(existingDateIso, 10));
      defaultExactDate = maxIsoDate(today, addDaysIso(existingDateIso, 7));
    }

    const rawCabin = String(it.primary_cabin || 'ECONOMY').trim().toUpperCase();
    const defaultCabin = ['ECONOMY', 'PREMIUM', 'BUSINESS'].includes(rawCabin) ? rawCabin : 'ECONOMY';
    return {
      missingDir,
      existingDateIso,
      catalogDest,
      originIata,
      defaultRangeStart,
      defaultRangeEnd,
      defaultExactDate,
      defaultCabin
    };
  }

  function normalizeFilteredOneWayCabins(rawCabins) {
    const valid = ['ECONOMY', 'PREMIUM', 'BUSINESS'];
    if (!Array.isArray(rawCabins) || rawCabins.length === 0) return [];
    const seen = new Set();
    rawCabins.forEach((raw) => {
      const c = String(raw || '').trim().toUpperCase();
      if (valid.includes(c)) seen.add(c);
    });
    if (seen.size === 0 || seen.size >= valid.length) return [];
    return valid.filter((c) => seen.has(c));
  }

  function canAutoEnableEmailForCurrentUser(st) {
    if (m6State.loadedForUserId) {
      return Boolean(
        m6State.alertsMeta.notificationsEnabled &&
        m6State.alertsMeta.emailConfigured &&
        m6State.alertsMeta.emailVerified
      );
    }
    return Boolean(
      st &&
      st.notificationsOptIn &&
      st.auth &&
      st.auth.emailShareConfigured &&
      st.auth.user &&
      st.auth.user.email_verified !== false
    );
  }

  function buildOneWayAlertPayload(proposal, opts) {
    const options = opts && typeof opts === 'object' ? opts : {};
    const b = bridge();
    const st = b && b.getState ? b.getState() : {};
    const pax = b && b.getSeatedPassengersSummary ? b.getSeatedPassengersSummary() : { seatedCount: 2 };
    const ctx = resolveOneWayAlertContext(proposal, options);
    const isAuthed = Boolean(st.auth && st.auth.authenticated);
    const he = isHe();

    let preferredCabins = [ctx.defaultCabin];
    if (!options.fromFavorite) {
      const criteria = b && typeof b.getCurrentSearchCriteria === 'function' ? b.getCurrentSearchCriteria() : null;
      const lastQ = criteria && criteria.lastSearchQuery ? criteria.lastSearchQuery : null;
      const rawCabins = lastQ ? lastQ.preferred_cabins : (criteria && criteria.preferredCabins);
      const executedFiltered = normalizeFilteredOneWayCabins(rawCabins);
      if (executedFiltered.length > 0) {
        preferredCabins = executedFiltered;
      }
    }

    const seatsVal = Math.max(1, Math.min(8, Number((pax && pax.seatedCount) || 2)));
    const winStart = ctx.defaultRangeStart;
    const winEnd = ctx.defaultRangeEnd;
    const destInfo = resolveDestDisplay(ctx.catalogDest, he);
    const isMissingOutbound = ctx.missingDir === 'OUTBOUND_ONLY';
    const dirTextShort = isMissingOutbound
      ? (he ? 'הלוך בלבד' : 'Outbound only')
      : (he ? 'חזור בלבד' : 'Return only');
    const dateTag = winStart === winEnd ? formatShortDate(winStart) : `${formatShortDate(winStart)}–${formatShortDate(winEnd)}`;
    const alertName = `${destInfo.name} · ${dirTextShort} (${dateTag})`.slice(0, 120);

    let notifyEmail;
    if (typeof options.notifyEmail === 'boolean') {
      notifyEmail = options.notifyEmail;
    } else if (isAuthed) {
      notifyEmail = canAutoEnableEmailForCurrentUser(st);
    } else {
      notifyEmail = true;
    }

    const payload = {
      alert_name: alertName,
      origin_iata: ctx.originIata,
      destination_iatas: [ctx.catalogDest],
      date_selection_mode: 'SPECIFIC_DATES',
      window_start_date: winStart,
      window_end_date: winEnd,
      min_trip_nights: 1,
      max_trip_nights: 14,
      required_seats: seatsVal,
      preferred_cabins: preferredCabins.slice(),
      match_direction: ctx.missingDir,
      allow_split_cabin: true,
      include_sundor_flights: true,
      avoid_shabbat_and_yom_kippur: false,
      notify_email: Boolean(notifyEmail),
      enable_notifications: false,
      created_from_zero_bonus: false
    };
    return { ctx, payload };
  }

  function buildOneWayGuestTitleResolver(ctx, payload) {
    const isMissingOutbound = ctx.missingDir === 'OUTBOUND_ONLY';
    const seatsVal = Math.max(1, Math.min(8, Number((payload && payload.required_seats) || 2)));
    const winStart = (payload && payload.window_start_date) || ctx.defaultRangeStart;
    const winEnd = (payload && payload.window_end_date) || ctx.defaultRangeEnd;
    const cabins =
      payload && Array.isArray(payload.preferred_cabins) && payload.preferred_cabins.length > 0
        ? payload.preferred_cabins
        : [ctx.defaultCabin];
    return (useHe) => {
      const he = Boolean(useHe);
      const dName = resolveDestDisplay(ctx.catalogDest, he).name;
      const dateRange = formatToastDateRange(winStart, winEnd, he);
      const seatsTxt = he
        ? `${seatsVal} ${seatsVal === 1 ? 'מושב' : 'מושבים'}`
        : `${seatsVal} ${seatsVal === 1 ? 'seat' : 'seats'}`;
      const cabinsTxt = formatCabinListForLocale(cabins, he);
      if (isMissingOutbound) {
        return he
          ? `הפעלת התראת מושבי בונוס להלוך אל ${dName} · ${dateRange} · ${seatsTxt} · ${cabinsTxt}`
          : `Enable Outbound Bonus Seat Alert to ${dName} · ${dateRange} · ${seatsTxt} · ${cabinsTxt}`;
      }
      return he
        ? `הפעלת התראת מושבי בונוס לחזור מ${dName} · ${dateRange} · ${seatsTxt} · ${cabinsTxt}`
        : `Enable Return Bonus Seat Alert from ${dName} · ${dateRange} · ${seatsTxt} · ${cabinsTxt}`;
    };
  }

  async function createOneWayAlertInOneClick(proposal, btnEl, opts) {
    if (!proposal) return;
    if (btnEl && (btnEl.disabled || (btnEl.dataset && btnEl.dataset.busy === '1'))) return;
    const options = opts && typeof opts === 'object' ? opts : {};
    if (btnEl) {
      if (btnEl.dataset) btnEl.dataset.busy = '1';
      btnEl.disabled = true;
      btnEl.setAttribute('aria-busy', 'true');
    }

    recordOpenProposalBeacon(proposal, 'oneway_alert');
    const { ctx, payload } = buildOneWayAlertPayload(proposal, options);

    const buildCreatedToastMsg = (created) => {
      const heNow = isHe();
      const dName = resolveDestDisplay(ctx.catalogDest, heNow).name;
      const isMissingOutbound = ctx.missingDir === 'OUTBOUND_ONLY';
      const dirDest = isMissingOutbound
        ? (heNow ? `הלוך אל ${dName}` : `outbound to ${dName}`)
        : (heNow ? `חזור מ${dName}` : `return from ${dName}`);
      const ws = (created && created.window_start_date) || payload.window_start_date;
      const we = (created && created.window_end_date) || payload.window_end_date;
      const dateRange = formatToastDateRange(ws, we, heNow);
      const seatsN = Math.max(1, Math.min(8, Number((created && created.required_seats) || payload.required_seats || 2)));
      const seatsTxt = heNow
        ? `${seatsN} ${seatsN === 1 ? 'מושב' : 'מושבים'}`
        : `${seatsN} ${seatsN === 1 ? 'seat' : 'seats'}`;
      const cabinsArr =
        created && Array.isArray(created.preferred_cabins) && created.preferred_cabins.length > 0
          ? created.preferred_cabins
          : payload.preferred_cabins;
      const cabinsTxt = formatCabinListForLocale(cabinsArr, heNow);
      const willEmail = Boolean(created && created.notify_email);
      const matchedN = Number((created && created.live_matches_count) || 0);
      const channelTxt = heNow
        ? (willEmail
            ? (matchedN > 0 ? 'נעדכן גם במייל רק כשייפתחו מושבים חדשים' : 'נעדכן גם במייל')
            : 'עדכון באתר בלבד')
        : (willEmail
            ? (matchedN > 0 ? "we'll also email you only when new seats open" : "we'll also email you")
            : 'updates on the site only');
      const details = `${dirDest} · ${dateRange} · ${seatsTxt} · ${cabinsTxt} · ${channelTxt}`;
      if (matchedN > 0) {
        const prefix = heNow
          ? (matchedN === 1
              ? '🎉 נוצרה התראה, וכבר נמצאה טיסה מתאימה אחת'
              : `🎉 נוצרה התראה, וכבר נמצאו ${matchedN} טיסות מתאימות`)
          : (matchedN === 1
              ? '🎉 Alert created, and 1 matching flight is already available'
              : `🎉 Alert created, and ${matchedN} matching flights are already available`);
        return `${prefix} · ${details}`;
      }
      return heNow ? `🔔 נוצרה התראה: ${details}` : `🔔 Alert created: ${details}`;
    };

    const presentCreatedActionToast = (created) => {
      const heNow = isHe();
      const createdId = created && created.id ? String(created.id) : '';
      const actions = [];
      if (createdId) {
        actions.push({
          id: 'change',
          label: heNow ? 'שינוי' : 'Change',
          variant: 'primary',
          onClick: () => {
            openOneWayAlertModal(proposal, {
              opener: btnEl || null,
              missingDirection: ctx.missingDir,
              fromFavorite: Boolean(options.fromFavorite),
              editAlertId: createdId,
              savedAlert: created
            });
          }
        });
        actions.push({
          id: 'undo',
          label: heNow ? 'בטל' : 'Undo',
          variant: 'secondary',
          onClick: async () => {
            try {
              await apiReq('DELETE', `/api/v1/alerts/${encodeURIComponent(createdId)}`);
              await refreshAccountShortlistAndAlerts();
              showToast(isHe() ? 'ההתראה בוטלה.' : 'Alert removed.');
            } catch (delErr) {
              if (delErr && delErr.status === 404) {
                await refreshAccountShortlistAndAlerts();
                showToast(isHe() ? 'ההתראה בוטלה.' : 'Alert removed.');
                return;
              }
              showToast(
                isHe()
                  ? 'הביטול לא הצליח. ההתראה עדיין פעילה, ואפשר למחוק אותה ברשימת ההתראות.'
                  : "Undo didn't go through. The alert is still active; you can delete it in your alerts list.",
                true
              );
            }
          }
        });
      }
      showActionToast(buildCreatedToastMsg(created), actions, { durationMs: 8000 });
    };

    try {
      const created = await apiReq('POST', '/api/v1/alerts', payload);
      await refreshAccountShortlistAndAlerts();
      presentCreatedActionToast(created);
    } catch (err) {
      const heNow = isHe();
      const code = (err && err.payload && (err.payload.error_code || err.payload.error)) || '';
      if (err && err.status === 401) {
        const guestPayload = Object.assign({}, payload, { notify_email: true, enable_notifications: false });
        lastOverlayOpener = btnEl || null;
        openContextualValueSheet('alert', buildOneWayGuestTitleResolver(ctx, guestPayload), {
          type: 'CREATE_ALERT',
          payload: guestPayload
        });
      } else if (code === 'notifications_opt_in_required') {
        lastOverlayOpener = btnEl || null;
        openAlertConsentModal(payload, async (created) => {
          await refreshAccountShortlistAndAlerts();
          presentCreatedActionToast(created);
        });
      } else if (code === 'duplicate_alert') {
        openHunterView({ highlightAlertId: err.payload && err.payload.existing_alert_id });
        showToast(heNow ? 'התראה זהה כבר פעילה אצלך — סימנו אותה ברשימה.' : 'An identical alert is already active.');
      } else if (code === 'alert_limit_reached') {
        showToast(
          heNow
            ? 'הגעת למכסה של 15 התראות פעילות. השהו או מחקו התראה כדי להוסיף חדשה.'
            : 'Maximum 15 active alerts reached. Pause or delete one first.',
          true
        );
      } else {
        showToast((err && err.message) || (heNow ? 'שמירת ההתראה נכשלה' : 'Could not save alert'), true);
      }
    } finally {
      if (btnEl) {
        if (btnEl.dataset) delete btnEl.dataset.busy;
        btnEl.disabled = false;
        btnEl.removeAttribute('aria-busy');
      }
    }
  }

  function openOneWayAlertModal(proposal, opts) {
    const root = document.getElementById('m6-overlay-root');
    if (!root || !proposal) return;

    const options = opts && typeof opts === 'object' ? opts : {};
    const editAlertId = options.editAlertId ? String(options.editAlertId).trim() : '';
    const isEditMode = Boolean(editAlertId);
    if (!options._draftState && !isEditMode) {
      recordOpenProposalBeacon(proposal, 'oneway_alert');
    }
    if (options.opener) {
      lastOverlayOpener = options.opener;
    } else if (!lastOverlayOpener) {
      lastOverlayOpener = document.activeElement || null;
    }

    const b = bridge();
    const st = b && b.getState ? b.getState() : {};
    const pax = b && b.getSeatedPassengersSummary ? b.getSeatedPassengersSummary() : { seatedCount: 2 };
    const ctx = resolveOneWayAlertContext(proposal, options);
    const isAuthed = Boolean(st.auth && st.auth.authenticated);
    const savedAlert =
      options.savedAlert ||
      (isEditMode ? (m6State.alerts.find((a) => a && String(a.id) === editAlertId) || null) : null);
    const defaultNotify = isAuthed
      ? canAutoEnableEmailForCurrentUser(st)
      : true;

    let initialDraft;
    if (options._draftState) {
      initialDraft = options._draftState;
    } else if (isEditMode && savedAlert) {
      const ws = String(savedAlert.window_start_date || ctx.defaultRangeStart).slice(0, 10);
      const we = String(savedAlert.window_end_date || ctx.defaultRangeEnd).slice(0, 10);
      const savedCabinsRaw = Array.isArray(savedAlert.preferred_cabins) ? savedAlert.preferred_cabins : [ctx.defaultCabin];
      const validCabins = ['ECONOMY', 'PREMIUM', 'BUSINESS'];
      const savedCabins = savedCabinsRaw
        .map((c) => String(c || '').trim().toUpperCase())
        .filter((c, i, arr) => validCabins.includes(c) && arr.indexOf(c) === i);
      const normCabins = savedCabins.length > 0 ? savedCabins : [ctx.defaultCabin];
      initialDraft = {
        dateMode: ws === we ? 'EXACT' : 'RANGE',
        rangeStart: ws,
        rangeEnd: we,
        exactDate: ws === we ? ws : ctx.defaultExactDate,
        seats: Math.max(1, Math.min(8, Number(savedAlert.required_seats || pax.seatedCount || 2))),
        cabin: normCabins[0],
        originalCabins: normCabins.slice(),
        cabinEdited: false,
        notifyEmail: Boolean(savedAlert.notify_email),
        errorCode: null,
        errorFallback: '',
        errorFallbackHe: '',
        errorFallbackEn: '',
        errorMsg: '',
        errorField: null,
        submitting: false
      };
    } else {
      initialDraft = {
        dateMode: 'RANGE', // 'RANGE' | 'EXACT'
        rangeStart: ctx.defaultRangeStart,
        rangeEnd: ctx.defaultRangeEnd,
        exactDate: ctx.defaultExactDate,
        seats: Math.max(1, Math.min(8, Number(pax.seatedCount || 2))),
        cabin: ctx.defaultCabin,
        originalCabins: [ctx.defaultCabin],
        cabinEdited: false,
        notifyEmail: defaultNotify,
        errorCode: null,
        errorFallback: '',
        errorFallbackHe: '',
        errorFallbackEn: '',
        errorMsg: '',
        errorField: null,
        submitting: false
      };
    }
    const modalState = initialDraft;

    activeValueSheetCtx = null;
    activeAlertConsentCtx = null;
    activeOneWayModalCtx = { proposal, options, modalState };

    const renderModal = (focusSelector) => {
      const he = isHe();
      const stLive = b && b.getState ? b.getState() : {};
      const authedNow = Boolean(stLive.auth && stLive.auth.authenticated);
      const todayIso = getTodayIso();
      const destInfo = resolveDestDisplay(ctx.catalogDest);
      const origName = ctx.originIata === 'TLV' ? (he ? 'תל אביב' : 'Tel Aviv') : ctx.originIata;
      const isMissingOutbound = ctx.missingDir === 'OUTBOUND_ONLY';

      const modalTitle = isEditMode
        ? (he ? 'שינוי ההתראה' : 'Change alert')
        : isMissingOutbound
          ? (he ? 'התראת מושבי בונוס — כיוון הלוך' : 'Bonus Seat Alert — Outbound')
          : (he ? 'התראת מושבי בונוס — כיוון חזור' : 'Bonus Seat Alert — Return');

      const dirPillText = isMissingOutbound
        ? (he ? `הלוך בלבד · ${origName} ← ${destInfo.name}` : `Outbound only · ${origName} → ${destInfo.name}`)
        : (he ? `חזור בלבד · ${destInfo.name} ← ${origName}` : `Return only · ${destInfo.name} → ${origName}`);

      const contextText = isMissingOutbound
        ? (he
            ? 'בהתאמה לטיסת החזור הקיימת ב־'
            : 'Paired with your existing return flight on ')
        : (he
            ? 'בהתאמה לטיסת ההלוך הקיימת ב־'
            : 'Paired with your existing outbound flight on ');

      const isRange = modalState.dateMode !== 'EXACT';
      const dateInputsHtml = isRange
        ? `
          <div class="m6-ow-dates-grid">
            <div class="m6-form-field">
              <label class="m6-form-label" for="m6-ow-date-start">${he ? 'מתאריך:' : 'From date:'}</label>
              <input type="date" id="m6-ow-date-start" class="m6-input ${modalState.errorField === 'dates' ? 'is-invalid' : ''}" dir="ltr" min="${esc(todayIso)}" value="${esc(modalState.rangeStart)}" />
            </div>
            <div class="m6-form-field">
              <label class="m6-form-label" for="m6-ow-date-end">${he ? 'עד תאריך:' : 'Until date:'}</label>
              <input type="date" id="m6-ow-date-end" class="m6-input ${modalState.errorField === 'dates' ? 'is-invalid' : ''}" dir="ltr" min="${esc(todayIso)}" value="${esc(modalState.rangeEnd)}" />
            </div>
          </div>
        `
        : `
          <div class="m6-form-field">
            <label class="m6-form-label" for="m6-ow-date-exact">${he ? 'תאריך יעד מדויק:' : 'Exact target date:'}</label>
            <input type="date" id="m6-ow-date-exact" class="m6-input ${modalState.errorField === 'dates' ? 'is-invalid' : ''}" dir="ltr" min="${esc(todayIso)}" value="${esc(modalState.exactDate)}" />
          </div>
        `;

      const seatsNum = Math.max(1, Math.min(8, Number(modalState.seats || 2)));
      const twoPlusHtml =
        seatsNum >= 3
          ? `<div class="m6-two-plus-disclosure">
               ℹ️ ${
                 he
                   ? `מחשבון אל על מציג עד <span class="m6-num" dir="ltr">2+</span> מושבים. נתריע מיד כשייפתחו <span class="m6-num" dir="ltr">2+</span> כדי שתוכלו לוודא מקום לכל ${seatsNum} הנוסעים.`
                   : `EL AL's calculator shows up to <span class="m6-num" dir="ltr">2+</span> seats. We'll alert you as soon as <span class="m6-num" dir="ltr">2+</span> open to verify all ${seatsNum} seats.`
               }
             </div>`
          : '';

      const verifiedEmail = authedNow
        ? (m6State.alertsMeta.notificationEmail || (stLive.auth && stLive.auth.user && stLive.auth.user.email) || '')
        : '';
      const isNotifEnabled = m6State.loadedForUserId
        ? Boolean(m6State.alertsMeta.notificationsEnabled)
        : Boolean(stLive && stLive.notificationsOptIn);
      const emailHintHtml = !authedNow
        ? `<p class="m6-form-hint">${he ? 'נבקש התחברות מהירה עם Google בשלב הבא לשמירת ההתראה.' : 'You will sign in with Google on the next step to save this alert.'}</p>`
        : modalState.notifyEmail && !isNotifEnabled
          ? `<p class="m6-form-hint">${he ? 'סימון זה יפעיל התראות מייל עבור חשבונך — ניתן לכבות בכל רגע.' : 'Checking this enables email alerts for your account (can be disabled anytime).'}</p>`
          : !m6State.alertsMeta.emailConfigured
            ? `<p class="m6-form-hint">${he ? 'המעקב באתר פעיל מיד; שליחת מייל תפעל עם חיבור שרת הדוא״ל.' : 'In-app tracking works immediately; email activates once SMTP is configured.'}</p>`
            : '';

      const activeErrorText = resolveOneWayModalErrorText(modalState, he);
      const submitLabel = isEditMode
        ? (modalState.submitting
            ? (he ? 'שומר שינוי...' : 'Saving change...')
            : (he ? 'שמירת השינוי' : 'Save change'))
        : modalState.submitting
          ? (he ? 'שומר התראה...' : 'Saving alert...')
          : authedNow
            ? (he ? '🔔 שמור התראה' : '🔔 Save Alert')
            : (he ? '🔔 המשך לשמירת ההתראה' : '🔔 Continue to Save Alert');

      root.innerHTML = `
        <div class="m6-backdrop" data-m6-close="1"></div>
        <div
          class="m6-modal m6-ow-alert-modal"
          id="m6-oneway-alert-modal"
          role="dialog"
          aria-modal="true"
          aria-labelledby="m6-ow-modal-title"
          data-missing-direction="${esc(ctx.missingDir)}"
          data-destination-code="${esc(ctx.catalogDest)}"
          ${isEditMode ? `data-edit-alert-id="${esc(editAlertId)}"` : ''}
          tabindex="-1"
        >
          <div class="m6-modal-header">
            <strong id="m6-ow-modal-title">🔔 ${esc(modalTitle)}</strong>
            <button type="button" class="m6-modal-close" data-m6-close="1" aria-label="${he ? 'סגירה' : 'Close'}">✕</button>
          </div>
          <form class="m6-modal-body" id="m6-ow-alert-form" novalidate>
            <div class="m6-ow-summary-strip">
              <div class="m6-ow-summary-top">
                <span class="m6-ow-summary-dest">
                  <span aria-hidden="true">${esc(destInfo.icon)}</span>
                  <span>${esc(destInfo.fullLabel)}</span>
                </span>
                <span class="m6-ow-summary-dir-pill">${esc(dirPillText)}</span>
              </div>
              <div class="m6-ow-summary-context">
                ${esc(contextText)}<strong class="m6-num" dir="ltr">${esc(formatShortDate(ctx.existingDateIso))}</strong>
              </div>
            </div>

            ${activeErrorText ? `<p class="m6-form-error" id="m6-ow-alert-error" role="alert">⚠️ ${esc(activeErrorText)}</p>` : ''}

            <div class="m6-form-field">
              <span class="m6-form-label">${he ? 'מועד מעקב לכיוון החסר:' : 'When to watch for the missing leg:'}</span>
              <div class="m6-mode-tabs m6-ow-mode-tabs" role="tablist">
                <button type="button" role="tab" aria-selected="${isRange ? 'true' : 'false'}" class="m6-mode-tab ${isRange ? 'is-active' : ''}" data-ow-date-mode="RANGE">
                  📅 ${he ? 'טווח תאריכים' : 'Date Range'}
                </button>
                <button type="button" role="tab" aria-selected="${!isRange ? 'true' : 'false'}" class="m6-mode-tab ${!isRange ? 'is-active' : ''}" data-ow-date-mode="EXACT">
                  🎯 ${he ? 'תאריך מדויק' : 'Exact Date'}
                </button>
              </div>
              ${dateInputsHtml}
            </div>

            <div class="m6-ow-pax-cabin-row">
              <div class="m6-form-field">
                <label class="m6-form-label" for="m6-ow-seats">${he ? 'מושבים:' : 'Seats:'}</label>
                <div class="m6-stepper">
                  <button type="button" class="m6-stepper-btn" id="m6-ow-seats-dec" aria-label="${he ? 'הפחתת מושב' : 'Decrease seats'}" ${seatsNum <= 1 ? 'disabled' : ''}>−</button>
                  <input type="number" id="m6-ow-seats" class="m6-input m6-stepper-input m6-num" dir="ltr" min="1" max="8" value="${seatsNum}" />
                  <button type="button" class="m6-stepper-btn" id="m6-ow-seats-inc" aria-label="${he ? 'הוספת מושב' : 'Increase seats'}" ${seatsNum >= 8 ? 'disabled' : ''}>+</button>
                </div>
              </div>
              <div class="m6-form-field">
                <label class="m6-form-label" for="m6-ow-cabin">${he ? 'מחלקה:' : 'Cabin:'}</label>
                <select id="m6-ow-cabin" class="m6-select">
                  <option value="ECONOMY" ${modalState.cabin === 'ECONOMY' ? 'selected' : ''}>${he ? 'תיירים' : 'Economy'}</option>
                  <option value="PREMIUM" ${modalState.cabin === 'PREMIUM' ? 'selected' : ''}>${he ? 'פרימיום' : 'Premium'}</option>
                  <option value="BUSINESS" ${modalState.cabin === 'BUSINESS' ? 'selected' : ''}>${he ? 'עסקים' : 'Business'}</option>
                </select>
              </div>
            </div>

            ${twoPlusHtml}

            <div class="m6-email-optin-box">
              <label class="m6-checkbox-row" for="m6-ow-notify-email">
                <input type="checkbox" id="m6-ow-notify-email" ${modalState.notifyEmail ? 'checked' : ''} />
                <span>✉️ ${he ? 'שלחו לי גם מייל כשייפתחו מושבים' : 'Also email me when seats open'}${verifiedEmail ? ` (<span class="m6-num" dir="ltr">${esc(verifiedEmail)}</span>)` : ''}</span>
              </label>
              ${emailHintHtml}
            </div>

            <div class="m6-ow-modal-footer">
              <button type="button" class="m6-btn-secondary" data-m6-close="1">${he ? 'ביטול' : 'Cancel'}</button>
              <button type="submit" class="m6-btn-primary" id="m6-ow-alert-submit" ${modalState.submitting ? 'disabled' : ''}>${esc(submitLabel)}</button>
            </div>
          </form>
        </div>
      `;

      const modalEl = root.querySelector('#m6-oneway-alert-modal');
      const formEl = root.querySelector('#m6-ow-alert-form');
      if (!modalEl || !formEl) return;

      const syncDomToModalState = () => {
        const sEl = formEl.querySelector('#m6-ow-date-start');
        const eEl = formEl.querySelector('#m6-ow-date-end');
        const xEl = formEl.querySelector('#m6-ow-date-exact');
        const seatsEl = formEl.querySelector('#m6-ow-seats');
        const cabEl = formEl.querySelector('#m6-ow-cabin');
        const emEl = formEl.querySelector('#m6-ow-notify-email');
        if (sEl) modalState.rangeStart = sEl.value;
        if (eEl) modalState.rangeEnd = eEl.value;
        if (xEl) modalState.exactDate = xEl.value;
        if (seatsEl) modalState.seats = Math.max(1, Math.min(8, Number(seatsEl.value || 2)));
        if (cabEl) modalState.cabin = cabEl.value || 'ECONOMY';
        if (emEl) modalState.notifyEmail = Boolean(emEl.checked);
      };

      // Live DOM -> modalState sync on date & cabin changes (preserves edits on locale toggle)
      ['#m6-ow-date-start', '#m6-ow-date-end', '#m6-ow-date-exact'].forEach((sel) => {
        const el = formEl.querySelector(sel);
        if (el) {
          el.addEventListener('change', syncDomToModalState);
          el.addEventListener('input', syncDomToModalState);
        }
      });
      const cabSelectEl = formEl.querySelector('#m6-ow-cabin');
      if (cabSelectEl) {
        const onCabinInput = () => {
          modalState.cabinEdited = true;
          syncDomToModalState();
        };
        cabSelectEl.addEventListener('change', onCabinInput);
        cabSelectEl.addEventListener('input', onCabinInput);
      }

      // Keyboard focus trap inside modal
      modalEl.addEventListener('keydown', (ev) => {
        if (ev.key !== 'Tab') return;
        const focusables = Array.from(
          modalEl.querySelectorAll('button:not([disabled]), input:not([disabled]), select:not([disabled]), [tabindex]:not([tabindex="-1"])')
        );
        if (!focusables.length) return;
        const first = focusables[0];
        const last = focusables[focusables.length - 1];
        if (ev.shiftKey && document.activeElement === first) {
          ev.preventDefault();
          last.focus();
        } else if (!ev.shiftKey && document.activeElement === last) {
          ev.preventDefault();
          first.focus();
        }
      });

      formEl.querySelectorAll('[data-ow-date-mode]').forEach((tabBtn) => {
        tabBtn.addEventListener('click', () => {
          syncDomToModalState();
          modalState.dateMode = tabBtn.getAttribute('data-ow-date-mode') === 'EXACT' ? 'EXACT' : 'RANGE';
          modalState.errorCode = null;
          modalState.errorFallback = '';
          modalState.errorFallbackHe = '';
          modalState.errorFallbackEn = '';
          modalState.errorMsg = '';
          modalState.errorField = null;
          renderModal(modalState.dateMode === 'EXACT' ? '#m6-ow-date-exact' : '#m6-ow-date-start');
        });
      });

      const decBtn = formEl.querySelector('#m6-ow-seats-dec');
      const incBtn = formEl.querySelector('#m6-ow-seats-inc');
      const seatsInp = formEl.querySelector('#m6-ow-seats');
      if (decBtn) {
        decBtn.addEventListener('click', () => {
          syncDomToModalState();
          modalState.seats = Math.max(1, Number(modalState.seats || 2) - 1);
          renderModal('#m6-ow-seats-dec:not([disabled]), #m6-ow-seats');
        });
      }
      if (incBtn) {
        incBtn.addEventListener('click', () => {
          syncDomToModalState();
          modalState.seats = Math.min(8, Number(modalState.seats || 2) + 1);
          renderModal('#m6-ow-seats-inc:not([disabled]), #m6-ow-seats');
        });
      }
      if (seatsInp) {
        seatsInp.addEventListener('input', syncDomToModalState);
        seatsInp.addEventListener('change', () => {
          syncDomToModalState();
          renderModal('#m6-ow-seats');
        });
      }

      const notifyChk = formEl.querySelector('#m6-ow-notify-email');
      if (notifyChk) {
        notifyChk.addEventListener('change', () => {
          syncDomToModalState();
          renderModal('#m6-ow-notify-email');
        });
      }

      formEl.addEventListener('submit', async (ev) => {
        ev.preventDefault();
        if (modalState.submitting) return;
        syncDomToModalState();

        const today = getTodayIso();
        const isoRe = /^\d{4}-\d{2}-\d{2}$/;
        const setModalError = (errorCode, errorField, fallbackObj) => {
          const fb = fallbackObj && typeof fallbackObj === 'object' ? fallbackObj : {};
          modalState.errorCode = errorCode || null;
          modalState.errorFallback = String(fb.fallback || '');
          modalState.errorFallbackHe = String(fb.he || '');
          modalState.errorFallbackEn = String(fb.en || '');
          modalState.errorMsg = resolveOneWayModalErrorText(modalState, isHe());
          modalState.errorField = errorField || null;
        };
        let winStart = '';
        let winEnd = '';
        if (modalState.dateMode === 'EXACT') {
          const tDate = String(modalState.exactDate || '').trim();
          if (!isoRe.test(tDate)) {
            setModalError('invalid_exact_date', 'dates');
            renderModal('#m6-ow-date-exact');
            return;
          }
          if (tDate < today) {
            setModalError('past_exact_date', 'dates');
            renderModal('#m6-ow-date-exact');
            return;
          }
          winStart = tDate;
          winEnd = tDate;
        } else {
          const sDate = String(modalState.rangeStart || '').trim();
          const eDate = String(modalState.rangeEnd || '').trim();
          if (!isoRe.test(sDate) || !isoRe.test(eDate)) {
            setModalError('invalid_range_dates', 'dates');
            renderModal('#m6-ow-date-start');
            return;
          }
          if (sDate < today || eDate < today) {
            setModalError('past_range_dates', 'dates');
            renderModal('#m6-ow-date-start');
            return;
          }
          if (eDate < sDate) {
            setModalError('end_before_start', 'dates');
            renderModal('#m6-ow-date-end');
            return;
          }
          winStart = sDate;
          winEnd = eDate;
        }

        const dirTextShort = isMissingOutbound
          ? (he ? 'הלוך בלבד' : 'Outbound only')
          : (he ? 'חזור בלבד' : 'Return only');
        const dateTag = winStart === winEnd ? formatShortDate(winStart) : `${formatShortDate(winStart)}–${formatShortDate(winEnd)}`;
        const alertName = `${destInfo.name} · ${dirTextShort} (${dateTag})`.slice(0, 120);
        const seatsVal = Math.max(1, Math.min(8, Number(modalState.seats || 2)));
        const cabinVal = ['ECONOMY', 'PREMIUM', 'BUSINESS'].includes(modalState.cabin) ? modalState.cabin : 'ECONOMY';
        const effectiveCabins =
          isEditMode &&
          !modalState.cabinEdited &&
          Array.isArray(modalState.originalCabins) &&
          modalState.originalCabins.length > 1
            ? modalState.originalCabins.slice()
            : [cabinVal];

        const basePayload = {
          alert_name: alertName,
          origin_iata: ctx.originIata,
          destination_iatas: [ctx.catalogDest],
          date_selection_mode: 'SPECIFIC_DATES',
          window_start_date: winStart,
          window_end_date: winEnd,
          min_trip_nights: 1,
          max_trip_nights: 14,
          required_seats: seatsVal,
          preferred_cabins: effectiveCabins,
          match_direction: ctx.missingDir,
          allow_split_cabin: true,
          include_sundor_flights: true,
          avoid_shabbat_and_yom_kippur: false,
          notify_email: Boolean(modalState.notifyEmail),
          enable_notifications: false,
          created_from_zero_bonus: false
        };

        const guestTitleResolver = buildOneWayGuestTitleResolver(ctx, basePayload);

        if (!authedNow) {
          activeOneWayModalCtx = null;
          openContextualValueSheet('alert', guestTitleResolver, { type: 'CREATE_ALERT', payload: basePayload });
          return;
        }

        const authedPayload = Object.assign({}, basePayload, {
          enable_notifications: Boolean(modalState.notifyEmail && !isNotifEnabled)
        });

        const onCreatedSuccess = (created) => {
          const heNow = isHe();
          const dName = resolveDestDisplay(ctx.catalogDest).name;
          const dirLbl = isMissingOutbound
            ? (heNow ? 'הלוך בלבד' : 'Outbound only')
            : (heNow ? 'חזור בלבד' : 'Return only');
          const matchedN = Number((created && created.live_matches_count) || 0);
          showToast(
            matchedN > 0
              ? formatExistingMatchesAlertToast(matchedN, heNow, Boolean(created && created.notify_email))
              : (heNow ? `🔔 ההתראה נשמרה (${dName} · ${dirLbl}) — נתריע כשייפתחו מושבים.` : `🔔 Alert saved (${dName} · ${dirLbl}) — we will alert you when seats open.`)
          );
        };

        const onUpdatedSuccess = (updated) => {
          const heNow = isHe();
          const matchedN = Number((updated && updated.live_matches_count) || 0);
          if (matchedN > 0) {
            showToast(formatExistingMatchesAlertToast(matchedN, heNow, Boolean(updated && updated.notify_email), true));
          } else {
            showToast(heNow ? '✓ השינוי בהתראה נשמר.' : '✓ Alert changes saved.');
          }
        };

        modalState.submitting = true;
        setModalError(null, null);
        renderModal('#m6-ow-alert-submit');

        try {
          let saved;
          if (isEditMode) {
            const patchPayload = {
              alert_name: alertName,
              date_selection_mode: 'SPECIFIC_DATES',
              window_start_date: winStart,
              window_end_date: winEnd,
              required_seats: seatsVal,
              preferred_cabins: effectiveCabins,
              notify_email: Boolean(modalState.notifyEmail),
              enable_notifications: Boolean(modalState.notifyEmail && !isNotifEnabled)
            };
            saved = await apiReq('PATCH', `/api/v1/alerts/${encodeURIComponent(editAlertId)}`, patchPayload);
            if (patchPayload.enable_notifications) {
              if (stLive) stLive.notificationsOptIn = true;
              m6State.alertsMeta.notificationsEnabled = true;
              const mainOpt = document.getElementById('input-notifications-opt-in');
              if (mainOpt) mainOpt.checked = true;
            }
            closeOverlay();
            await refreshAccountShortlistAndAlerts();
            onUpdatedSuccess(saved);
          } else {
            saved = await apiReq('POST', '/api/v1/alerts', authedPayload);
            if (authedPayload.enable_notifications) {
              if (stLive) stLive.notificationsOptIn = true;
              m6State.alertsMeta.notificationsEnabled = true;
              const mainOpt = document.getElementById('input-notifications-opt-in');
              if (mainOpt) mainOpt.checked = true;
            }
            closeOverlay();
            await refreshAccountShortlistAndAlerts();
            onCreatedSuccess(saved);
          }
        } catch (err) {
          modalState.submitting = false;
          const heNow = isHe();
          const code = (err && err.payload && (err.payload.error_code || err.payload.error)) || '';
          if (err && err.status === 401) {
            activeOneWayModalCtx = null;
            openContextualValueSheet('alert', guestTitleResolver, { type: 'CREATE_ALERT', payload: basePayload });
          } else if (code === 'notifications_opt_in_required') {
            m6State.alertsMeta.notificationsEnabled = false;
            if (stLive) stLive.notificationsOptIn = false;
            const mainOpt = document.getElementById('input-notifications-opt-in');
            if (mainOpt) mainOpt.checked = false;
            if (!isEditMode) {
              activeOneWayModalCtx = null;
              openAlertConsentModal(basePayload, (created) => {
                onCreatedSuccess(created);
              });
            } else {
              setModalError('notifications_opt_in_required', null);
              renderModal('#m6-ow-alert-submit');
            }
          } else if (code === 'duplicate_alert') {
            closeOverlay({ restoreFocus: false });
            openHunterView({ highlightAlertId: err.payload.existing_alert_id });
            showToast(heNow ? 'התראה זהה כבר פעילה אצלך — סימנו אותה ברשימה.' : 'An identical alert is already active.');
          } else if (code === 'alert_limit_reached') {
            setModalError('alert_limit_reached', null);
            renderModal('#m6-ow-alert-submit');
            showToast(resolveOneWayModalErrorText(modalState, heNow), true);
          } else {
            setModalError(code || 'save_failed', code === 'invalid_dates' ? 'dates' : null, {
              fallback: (err && err.message) || '',
              he: (err && err.payload && err.payload.message_he) || '',
              en: (err && err.payload && (err.payload.detail || err.payload.message)) || (err && err.message) || ''
            });
            renderModal(modalState.errorField === 'dates' ? '#m6-ow-date-start, #m6-ow-date-exact' : '#m6-ow-alert-submit');
          }
        }
      });

      const targetFocusEl =
        (focusSelector ? formEl.querySelector(focusSelector) : null) ||
        formEl.querySelector('#m6-ow-date-start') ||
        formEl.querySelector('#m6-ow-date-exact') ||
        modalEl;
      if (targetFocusEl && typeof targetFocusEl.focus === 'function') {
        targetFocusEl.focus();
      }
    };

    renderModal('#m6-ow-date-start, #m6-ow-date-exact');
  }

  async function handleFavoriteButtonClick(proposal, btnEl) {
    if (!proposal) return;
    recordOpenProposalBeacon(proposal, 'favorite');
    if (btnEl) {
      btnEl.classList.add('is-stamping');
      setTimeout(() => btnEl.classList.remove('is-stamping'), 160);
    }
    const b = bridge();
    const st = b && b.getState ? b.getState() : {};
    const it = proposal.itinerary || {};
    const destCodeU = String(it.destination_iata || '').trim().toUpperCase();
    const retOrigCodeU = String(it.return_origin_iata || destCodeU).trim().toUpperCase();
    const depStr = String(it.departure_date || '').slice(0, 10);
    const retStr = String(it.return_date || '').slice(0, 10);
    const covUpper = String(it.bonus_direction_coverage || '').trim().toUpperCase();
    const isOw = Boolean(
      proposal.is_one_way ||
      it.is_one_way ||
      covUpper === 'OUTBOUND_ONLY' ||
      covUpper === 'INBOUND_ONLY' ||
      Boolean(depStr) !== Boolean(retStr)
    );
    const isInboundOw =
      isOw &&
      (covUpper === 'INBOUND_ONLY' ||
        String(proposal.one_way_direction || it.one_way_direction || '').toUpperCase() === 'INBOUND' ||
        (!depStr && Boolean(retStr)));
    const isDegradedOjInbound = Boolean(
      isInboundOw && retOrigCodeU && destCodeU && retOrigCodeU !== destCodeU
    );
    const city = isDegradedOjInbound
      ? resolveDestDisplay(retOrigCodeU).name
      : (isHe()
          ? it.destination_city_he || it.destination_iata
          : it.destination_city_en || it.destination_city || it.destination_iata);

    if (!st.auth || !st.auth.authenticated) {
      const datePart = depStr && retStr ? `${depStr}–${retStr}` : (depStr || retStr || '');
      const favTitleResolver = (useHe) => {
        const cName = isDegradedOjInbound
          ? resolveDestDisplay(retOrigCodeU).name
          : (useHe
              ? it.destination_city_he || it.destination_iata
              : it.destination_city_en || it.destination_city || it.destination_iata);
        const dirPart = isOw
          ? (useHe ? (isInboundOw ? 'חזור בלבד' : 'הלוך בלבד') : (isInboundOw ? 'Return only' : 'Outbound only'))
          : '';
        const detailPart = [dirPart, datePart].filter(Boolean).join(' · ');
        return useHe
          ? (isOw
              ? `שמירת טיסת הבונוס (${cName}${detailPart ? ` · ${detailPart}` : ''}) בחשבון ה-Google שלך`
              : `שמירת החופשה ל${cName}${detailPart ? ` (${detailPart})` : ''} בחשבון ה-Google שלך`)
          : (isOw
              ? `Save your ${cName} bonus flight${detailPart ? ` (${detailPart})` : ''} to your Google account`
              : `Save your ${cName} trip${detailPart ? ` (${detailPart})` : ''} to your Google account`);
      };
      const snapshotForSave = attachFilteredCabinsToSnapshot(proposal);
      openContextualValueSheet('favorite', favTitleResolver, {
        type: 'SAVE_FAVORITE',
        payload: {
          proposal_snapshot: snapshotForSave,
          user_note: '',
          source_proposal_id: proposal.id || null
        }
      });
      return;
    }

    const existing = resolveSavedFavoriteForTrigger(proposal, btnEl);
    const favLockKey =
      existing && existing.id
        ? `fav:${existing.id}`
        : [
            String(proposal.id || ''),
            destCodeU,
            depStr,
            retStr,
            covUpper,
            extractLegFlightNumber(proposal, 'outbound'),
            extractLegFlightNumber(proposal, 'inbound')
          ].join('|');
    if (
      m6State.savingFavoriteKeys.has(favLockKey) ||
      (existing && existing.id && m6State.deletingFavoriteIds.has(existing.id)) ||
      (btnEl && btnEl.dataset && btnEl.dataset.busy === '1')
    ) {
      return;
    }
    m6State.savingFavoriteKeys.add(favLockKey);
    if (existing && existing.id) {
      m6State.deletingFavoriteIds.add(existing.id);
    }
    if (btnEl) {
      if (btnEl.dataset) btnEl.dataset.busy = '1';
      btnEl.disabled = true;
      btnEl.setAttribute('aria-busy', 'true');
    }

    try {
      if (existing) {
        await apiReq('DELETE', `/api/v1/favorites/${encodeURIComponent(existing.id)}`);
        await refreshAccountShortlistAndAlerts();
        showToast(isHe() ? `החופשה ל${city} הוסרה מהמועדפים` : `Removed ${city} from favorites`);
      } else {
        await apiReq('POST', '/api/v1/favorites', {
          proposal_snapshot: attachFilteredCabinsToSnapshot(proposal),
          user_note: '',
          source_proposal_id: proposal.id || null
        });
        await refreshAccountShortlistAndAlerts();
        showToast(isHe() ? `♥ החופשה ל${city} נשמרה למועדפים` : `♥ Saved ${city} to favorites`);
      }
    } catch (err) {
      showToast(err.message || (isHe() ? 'שגיאה בשמירת המועדף' : 'Could not save favorite'), true);
    } finally {
      m6State.savingFavoriteKeys.delete(favLockKey);
      if (existing && existing.id) {
        m6State.deletingFavoriteIds.delete(existing.id);
      }
      if (btnEl) {
        if (btnEl.dataset) delete btnEl.dataset.busy;
        btnEl.disabled = false;
        btnEl.removeAttribute('aria-busy');
      }
    }
  }

  function attachFilteredCabinsToSnapshot(propObj, fallbackCabins) {
    if (!propObj || typeof propObj !== 'object') return propObj;
    const valid = ['ECONOMY', 'PREMIUM', 'BUSINESS'];
    const normalizeCabins = (arr) => {
      if (!Array.isArray(arr) || !arr.length) return [];
      const seen = new Set();
      arr.forEach((raw) => {
        const c = String(raw || '').trim().toUpperCase();
        if (valid.includes(c)) seen.add(c);
      });
      if (seen.size === 0 || seen.size >= valid.length) return [];
      return valid.filter((c) => seen.has(c));
    };
    const b = bridge();
    const st = b && b.getState ? b.getState() : null;
    const lastQ = st && st.lastSearchQuery ? st.lastSearchQuery : null;
    const cabins = normalizeCabins(
      fallbackCabins !== undefined ? fallbackCabins : (lastQ && lastQ.preferred_cabins)
    );
    if (!cabins.length) return propObj;
    return {
      ...propObj,
      preferred_cabins: cabins.slice()
    };
  }

  // ------------------------------------------------------------------------
  // 5. Contextual Search Entry Points (0-Results Radar + Non-Zero Strip)
  // ------------------------------------------------------------------------
  function normalizeAlertMatchDirection(rawDir) {
    const norm = String(rawDir || '').trim().toUpperCase();
    if (norm === 'ROUND_TRIP') return 'BOTH_DIRECTIONS';
    if (
      norm === 'BOTH_DIRECTIONS' ||
      norm === 'ANY_DIRECTION' ||
      norm === 'OUTBOUND_ONLY' ||
      norm === 'INBOUND_ONLY'
    ) {
      return norm;
    }
    return 'BOTH_DIRECTIONS';
  }

  function buildPrefillFromSuggestion(sug, overrideDests) {
    const b = bridge();
    const pax = b && b.getSeatedPassengersSummary ? b.getSeatedPassengersSummary() : { seatedCount: 2 };
    const dests = Array.isArray(overrideDests)
      ? overrideDests.map(normalizeDestCodeForCatalog).filter(Boolean).slice(0, 5)
      : (Array.isArray(sug.destination_iatas) ? sug.destination_iatas : [])
          .map(normalizeDestCodeForCatalog)
          .filter(Boolean)
          .slice(0, 5);
    return {
      destination_iatas: dests,
      date_selection_mode: sug.date_selection_mode === 'SPECIFIC_DATES' ? 'SPECIFIC_DATES' : 'HOLIDAY_DIRECT_INTENT',
      holiday_code: sug.holiday_code || 'PESACH',
      target_year: sug.target_year || 2027,
      window_start_date: sug.window_start_date || addDaysIso(getTodayIso(), 21),
      window_end_date: sug.window_end_date || addDaysIso(getTodayIso(), 35),
      min_trip_nights: Number(sug.min_trip_nights || 4),
      max_trip_nights: Number(sug.max_trip_nights || 10),
      required_seats: Math.max(1, Math.min(8, Number(sug.required_seats || pax.seatedCount || 2))),
      preferred_cabins: Array.isArray(sug.preferred_cabins) && sug.preferred_cabins.length ? sug.preferred_cabins : ['ECONOMY'],
      match_direction: normalizeAlertMatchDirection(sug.match_direction),
      allow_split_cabin: sug.allow_split_cabin !== false,
      include_sundor_flights: sug.include_sundor_flights !== false,
      avoid_shabbat_and_yom_kippur: Boolean(sug.avoid_shabbat_and_yom_kippur),
      notify_email: false,
      created_from_zero_bonus: true
    };
  }

  function buildPrefillFromCurrentSearch() {
    const b = bridge();
    const st = b && b.getState ? b.getState() : {};
    const criteria = b && b.getCurrentSearchCriteria ? b.getCurrentSearchCriteria() : {};
    const pax = b && b.getSeatedPassengersSummary ? b.getSeatedPassengersSummary() : { seatedCount: 2 };
    const dests = (Array.isArray(criteria.destinationIatas) ? criteria.destinationIatas : [])
      .map(normalizeDestCodeForCatalog)
      .filter(Boolean)
      .slice(0, 5);
    const today = getTodayIso();
    const isFlexRange =
      criteria.dateSelectionMode === 'SPECIFIC_DATES' &&
      (st.dateWindowMode === 'FLEXIBLE_RANGE' || criteria.dateWindowMode === 'FLEXIBLE_RANGE') &&
      (st.flexWindowStart || criteria.departureDate) &&
      (st.flexWindowEnd || criteria.returnDate);
    const isWeekendPreset =
      criteria.dateSelectionMode === 'HOLIDAY_DIRECT_INTENT' &&
      (st.smartPreset === 'WEEKEND_GETAWAY' || criteria.holidayCode === 'WEEKEND_GETAWAY');
    const isSpecific =
      isFlexRange ||
      isWeekendPreset ||
      (criteria.dateSelectionMode === 'SPECIFIC_DATES' && criteria.departureDate && criteria.returnDate);
    const sd = String(criteria.searchDirection || '').trim().toUpperCase();
    const matchDir =
      sd === 'OUTBOUND_ONLY' || sd === 'INBOUND_ONLY' ? sd : 'BOTH_DIRECTIONS';
    const winStart = isFlexRange
      ? (st.flexWindowStart || criteria.departureDate)
      : isWeekendPreset
        ? addDaysIso(today, 7)
        : isSpecific
          ? criteria.departureDate
          : addDaysIso(today, 21);
    const winEnd = isFlexRange
      ? (st.flexWindowEnd || criteria.returnDate)
      : isWeekendPreset
        ? addDaysIso(today, 105)
        : isSpecific
          ? criteria.returnDate
          : addDaysIso(today, 35);
    const minN = isFlexRange
      ? Math.max(1, Number(st.flexMinNights || criteria.minNights || 6))
      : isWeekendPreset
        ? 2
        : Math.max(1, Number(criteria.minNights || 4));
    const maxN = isFlexRange
      ? Math.max(minN, Number(st.flexMaxNights || criteria.maxNights || 8))
      : isWeekendPreset
        ? 4
        : Math.max(minN, Number(criteria.maxNights || 7));
    return {
      destination_iatas: dests,
      date_selection_mode: isSpecific ? 'SPECIFIC_DATES' : 'HOLIDAY_DIRECT_INTENT',
      holiday_code:
        criteria.holidayCode &&
        criteria.holidayCode !== 'BEST_YEAR_MAXIMIZER' &&
        criteria.holidayCode !== 'WEEKEND_GETAWAY'
          ? criteria.holidayCode
          : 'PESACH',
      target_year: criteria.targetYear || 2027,
      window_start_date: winStart,
      window_end_date: winEnd,
      min_trip_nights: minN,
      max_trip_nights: maxN,
      required_seats: Math.max(1, Math.min(8, Number(pax.seatedCount || 2))),
      preferred_cabins:
        Array.isArray(criteria.preferredCabins) &&
        criteria.preferredCabins.length > 0 &&
        criteria.preferredCabins.length < 3
          ? criteria.preferredCabins.slice()
          : ['ECONOMY'],
      match_direction: matchDir,
      allow_split_cabin: true,
      include_sundor_flights: true,
      avoid_shabbat_and_yom_kippur: false,
      notify_email: Boolean(m6State.alertsMeta.notificationsEnabled && m6State.alertsMeta.emailConfigured && m6State.alertsMeta.emailVerified),
      created_from_zero_bonus: false
    };
  }

  function injectZeroBonusRadarCard() {
    const b = bridge();
    const st = b && b.getState ? b.getState() : null;
    const sug = st && st.zeroBonusAlertSuggestion;
    const scrim = document.querySelector('.awaiting-flights-scrim');
    if (!scrim || !sug || !sug.should_prompt) return;

    const existing = scrim.querySelector('#m6-zero-bonus-radar-card');
    if (existing) existing.remove();

    const he = isHe();
    const isAuthed = Boolean(st.auth && st.auth.authenticated);
    const requiresPick = Boolean(sug.requires_destination_selection || !Array.isArray(sug.destination_iatas) || sug.destination_iatas.length === 0);

    const div = document.createElement('div');
    div.className = 'm6-radar-ticket';
    div.id = 'm6-zero-bonus-radar-card';

    const renderRadarInner = () => {
      const activeDests = requiresPick
        ? m6State.radarAnywhereSelected
        : (sug.destination_iatas || []).map(normalizeDestCodeForCatalog).filter(Boolean).slice(0, 5);

      const destSummaryChips = !requiresPick
        ? activeDests
            .map((code, i) => {
              const label =
                he && Array.isArray(sug.destination_labels_he) && sug.destination_labels_he[i]
                  ? sug.destination_labels_he[i]
                  : resolveDestDisplay(code).name;
              const icon = resolveDestDisplay(code).icon;
              return `<span class="m6-crit-chip">${esc(icon)} ${esc(label)}</span>`;
            })
            .join('')
        : '';

      const periodHolidayText = resolveHolidayDisplayLabel(sug.holiday_code, sug.holiday_label_he, he);
      const showPeriodYear = Boolean(sug.target_year && String(sug.holiday_code || '').toUpperCase() !== 'BEST_YEAR_MAXIMIZER');
      const isSingleDayWindow =
        Boolean(sug.window_start_date && sug.window_end_date && sug.window_start_date === sug.window_end_date);
      const periodChip =
        sug.date_selection_mode === 'HOLIDAY_DIRECT_INTENT' && periodHolidayText
          ? `<span class="m6-crit-chip">📅 ${esc(periodHolidayText)}${showPeriodYear ? ` <span class="m6-num" dir="ltr">${esc(sug.target_year)}</span>` : ''}</span>`
          : isSingleDayWindow
            ? `<span class="m6-crit-chip">📅 <span class="m6-num" dir="ltr">${esc(formatShortDate(sug.window_start_date))}</span></span>`
            : `<span class="m6-crit-chip">📅 <span class="m6-num" dir="ltr">${esc(formatShortDate(sug.window_start_date))}–${esc(formatShortDate(sug.window_end_date))}</span></span>`;

      const seatsChip = `<span class="m6-crit-chip">💺 ${esc(sug.required_seats || 2)} ${he ? 'מושבים' : 'seats'}</span>`;
      const cabinChip = `<span class="m6-crit-chip">✈️ ${esc((sug.preferred_cabins || ['ECONOMY']).map(formatCabinLabel).join(', '))}</span>`;

      const anywherePickerHtml = requiresPick
        ? `
          <div class="m6-form-field">
            <span class="m6-form-label">${he ? 'בחרו 1–5 יעדים למעקב (חיפשתם "כל היעדים"):' : 'Pick 1–5 destinations to track:'}</span>
            <div class="m6-quick-dest-chips">
              ${QUICK_DEST_CODES.map((code) => {
                const info = resolveDestDisplay(code);
                const selected = m6State.radarAnywhereSelected.includes(code);
                const disabled = !selected && m6State.radarAnywhereSelected.length >= 5;
                return `<button type="button" class="m6-dest-chip ${selected ? 'is-selected' : ''}" data-radar-dest="${esc(code)}" data-iata="${esc(code)}" aria-pressed="${selected ? 'true' : 'false'}" ${disabled ? 'disabled' : ''}>${esc(info.icon)} ${esc(info.name)}</button>`;
              }).join('')}
            </div>
          </div>
        `
        : '';

      const reqSeatsNum = Number(sug.required_seats || 0);
      const twoPlusText = he
        ? sug.two_plus_cap_notice_he
        : `EL AL's calculator displays up to 2+ seats per flight. We'll alert you as soon as 2+ open so you can verify all ${reqSeatsNum} seats on EL AL.`;
      const twoPlusNotice =
        reqSeatsNum >= 3 && (sug.two_plus_cap_notice_he || !he)
          ? `<div class="m6-two-plus-disclosure">ℹ️ ${esc(twoPlusText)}</div>`
          : '';

      div.innerHTML = `
        <h4 class="m6-radar-title">🔔 ${he ? 'אין כרגע מושבי בונוס — הפעילו התראה ונתריע כשייפתחו' : 'No open award seats yet — set up Bonus Seat Alerts'}</h4>
        <div class="m6-radar-summary-chips">
          ${destSummaryChips}
          ${periodChip}
          ${seatsChip}
          ${cabinChip}
        </div>
        ${anywherePickerHtml}
        ${twoPlusNotice}
        <div class="m6-radar-actions">
          <button type="button" class="m6-btn-primary" id="m6-btn-activate-radar" ${activeDests.length === 0 ? 'disabled' : ''}>
            🔔 ${he ? 'הפעל התראת מושבים לחיפוש הזה' : 'Enable Alert for This Search'}
          </button>
          <button type="button" class="m6-btn-secondary" id="m6-btn-customize-radar">
            ⚙️ ${he ? 'התאמת אפשרויות ההתראה' : 'Customize Alert Options'}
          </button>
        </div>
      `;

      div.querySelectorAll('[data-radar-dest]').forEach((chipBtn) => {
        chipBtn.addEventListener('click', () => {
          const code = chipBtn.getAttribute('data-radar-dest');
          if (!code) return;
          if (m6State.radarAnywhereSelected.includes(code)) {
            m6State.radarAnywhereSelected = m6State.radarAnywhereSelected.filter((c) => c !== code);
          } else if (m6State.radarAnywhereSelected.length < 5) {
            m6State.radarAnywhereSelected = m6State.radarAnywhereSelected.concat([code]);
          }
          renderRadarInner();
        });
      });

      const customizeBtn = div.querySelector('#m6-btn-customize-radar');
      if (customizeBtn) {
        customizeBtn.addEventListener('click', () => {
          openHunterView({ prefill: buildPrefillFromSuggestion(sug, activeDests) });
        });
      }

      const activateBtn = div.querySelector('#m6-btn-activate-radar');
      if (activateBtn) {
        activateBtn.addEventListener('click', async () => {
          if (!activeDests.length) {
            showToast(he ? 'נא לבחור לפחות יעד אחד למעקב.' : 'Select at least one destination.', true);
            return;
          }
          const payload = buildPrefillFromSuggestion(sug, activeDests);
          if (!isAuthed) {
            const destCodesSnap = activeDests.slice();
            const radarTitleResolver = (useHe) => {
              const namesNow = destCodesSnap.map((c) => resolveDestDisplay(c).name).join(', ');
              return useHe
                ? `הפעלת התראת מושבי בונוס אל ${namesNow} (${payload.required_seats} מושבים)`
                : `Enable Bonus Seat Alert for ${namesNow} (${payload.required_seats} seats)`;
            };
            openContextualValueSheet('alert', radarTitleResolver, { type: 'CREATE_ALERT', payload });
            return;
          }
          try {
            activateBtn.disabled = true;
            const created = await apiReq('POST', '/api/v1/alerts', payload);
            await refreshAccountShortlistAndAlerts();
            openHunterView({ highlightAlertId: created && created.id });
            const matchedN = Number((created && created.live_matches_count) || 0);
            showToast(
              matchedN > 0
                ? formatExistingMatchesAlertToast(matchedN, he, Boolean(created && created.notify_email))
                : (he ? 'ההתראה הופעלה ונבדקה מול המלאי — נעדכן בסנכרון הבא.' : 'Alert active and checked against live inventory.')
            );
          } catch (err) {
            const code = (err && err.payload && (err.payload.error_code || err.payload.error)) || '';
            if (code === 'duplicate_alert') {
              openHunterView({ highlightAlertId: err.payload.existing_alert_id });
              showToast(he ? 'התראה זהה כבר פעילה אצלך — סימנו אותה ברשימה.' : 'Identical alert is already active.');
            } else if (code === 'notifications_opt_in_required') {
              openAlertConsentModal(payload, (created) => {
                openHunterView({ highlightAlertId: created && created.id });
              });
            } else if (code === 'alert_limit_reached') {
              showToast(he ? 'הגעת למכסה של 15 התראות פעילות. השהו או מחקו התראה כדי להוסיף חדשה.' : 'Maximum 15 active alerts reached. Pause or delete one first.', true);
            } else {
              showToast(err.message || (he ? 'שגיאה בהפעלת ההתראה' : 'Failed to activate alert'), true);
            }
          } finally {
            activateBtn.disabled = false;
          }
        });
      }
    };

    renderRadarInner();
    scrim.appendChild(div);
  }

  function injectSearchHunterStrip() {
    const container = document.getElementById('proposals-container');
    if (!container) return;
    const existing = container.querySelector('#m6-search-hunter-strip');
    if (existing) existing.remove();
    const cards = container.querySelectorAll('.proposal-card');
    if (!cards.length) return;

    const he = isHe();
    const strip = document.createElement('div');
    strip.className = 'm6-search-hunter-strip';
    strip.id = 'm6-search-hunter-strip';
    strip.innerHTML = `
      <span>🔔 ${
        he
          ? 'מחפשים יותר מושבים, כיוון חזור בבונוס או תאריך אחר? הפעילו התראה על מושבי בונוס לחיפוש הזה.'
          : 'Looking for more seats, round-trip bonus availability, or different dates? Track this search automatically.'
      }</span>
      <button type="button" class="m6-btn-secondary" id="m6-btn-create-hunt-from-search">
        🔔 ${he ? 'צור התראה מהחיפוש' : 'Create Alert from Search'}
      </button>
    `;
    container.appendChild(strip);

    const btn = strip.querySelector('#m6-btn-create-hunt-from-search');
    if (btn) {
      btn.addEventListener('click', () => {
        openHunterView({ prefill: buildPrefillFromCurrentSearch() });
      });
    }
  }

  // ------------------------------------------------------------------------
  // 6. Full-Width Workspace Shell (`/?view=favorites` & `/?view=hunter`)
  // ------------------------------------------------------------------------
  function renderWorkspaceTopbarHtml(activeTab) {
    const he = isHe();
    const favCnt = m6State.favorites.length;
    const activeCnt = Number(m6State.alertsMeta.activeCount || 0);
    const unseenCnt = Number(m6State.alertsMeta.totalUnseenMatches || 0);
    const hunterPillText =
      unseenCnt > 0
        ? (he ? `${activeCnt} · ${unseenCnt} חדש` : `${activeCnt} · ${unseenCnt} new`)
        : String(activeCnt);

    const rightActionBtn =
      activeTab === 'favorites'
        ? `<button type="button" class="m6-btn-secondary ${m6State.favoritesLoading ? 'is-spinning' : ''}" id="m6-btn-refresh-favorites" ${m6State.favoritesLoading ? 'disabled aria-busy="true"' : ''}>
             <span class="m6-spin-icon" aria-hidden="true">↻</span>
             <span>${m6State.favoritesLoading ? (he ? 'מרענן...' : 'Refreshing...') : (he ? 'רענן זמינות חיה' : 'Refresh Live Availability')}</span>
           </button>`
        : `<button type="button" class="m6-btn-primary" id="m6-btn-toggle-new-hunt">
             ${isHuntFormVisible() && !m6State.editingAlertId ? (he ? '✕ סגירת טופס' : '✕ Close Form') : (he ? '+ התראה חדשה' : '+ New Alert')}
           </button>`;

    return `
      <header class="m6-workspace-topbar">
        <div class="m6-workspace-topbar-start">
          <button type="button" class="m6-btn-back-search" id="m6-btn-back-to-search">
            <span class="m6-back-arrow" aria-hidden="true">${he ? '→' : '←'}</span>
            <span class="m6-back-icon" aria-hidden="true">🔍</span>
            <span>${he ? 'חזרה לחיפוש' : 'Back to Search'}</span>
          </button>
          <div class="m6-seg-tabs" role="tablist" aria-label="${he ? 'בחירת תצוגה' : 'Workspace view'}">
            <button type="button" role="tab" aria-selected="${activeTab === 'favorites' ? 'true' : 'false'}" class="m6-seg-tab ${activeTab === 'favorites' ? 'is-active' : ''}" data-ws-tab="favorites">
              <span>♥ ${he ? 'מועדפים' : 'Favorites'}</span>
              <span class="m6-seg-pill m6-num" dir="ltr">${favCnt}</span>
            </button>
            <button type="button" role="tab" aria-selected="${activeTab === 'hunter' ? 'true' : 'false'}" class="m6-seg-tab ${activeTab === 'hunter' ? 'is-active' : ''}" data-ws-tab="hunter">
              <span>🔔 ${he ? 'התראות על מושבי בונוס' : 'Bonus Seat Alerts'}</span>
              <span class="m6-seg-pill ${unseenCnt > 0 ? 'is-unseen' : ''}">${esc(hunterPillText)}</span>
            </button>
          </div>
        </div>
        <div class="m6-workspace-topbar-end">
          ${rightActionBtn}
        </div>
      </header>
    `;
  }

  // ---- 6A. Live Full-Card Favorites Workspace (`F12`) ----
  function formatFavoriteDeltaSummary(item, he) {
    const changes = (item && item.live_changes) || {};
    const status = String((item && item.live_availability_status) || '').toUpperCase();
    if (!item || !item.is_bookable) {
      if (status === 'DATE_PASSED') {
        return he
          ? 'תאריך הטיסה כבר חלף — ההצעה אינה זמינה עוד להזמנה'
          : 'The flight date has passed. Start a bonus seat alert for an upcoming break.';
      }
      if (status === 'SOLD_OUT') {
        return he
          ? 'מושבי הבונוס אזלו בסנכרון האחרון — ההצעה אינה זמינה עוד להזמנה'
          : 'Award seats for this trip sold out in the latest EL AL sync.';
      }
      return he
        ? 'ההצעה אינה זמינה עוד להזמנה במלאי העדכני'
        : 'This offer is no longer available in the latest EL AL sync.';
    }
    const liveCoverage = String(
      (item.live_proposal &&
        item.live_proposal.itinerary &&
        item.live_proposal.itinerary.bonus_direction_coverage) ||
        item.bonus_direction_coverage ||
        ''
    )
      .trim()
      .toUpperCase();
    const parts = [];
    if (changes.coverage_changed) {
      if (liveCoverage === 'OUTBOUND_ONLY') {
        parts.push(
          he
            ? 'טיסת החזור אזלה — נותר בונוס בהלוך בלבד'
            : 'Return award flight sold out — outbound award only remains'
        );
      } else if (liveCoverage === 'INBOUND_ONLY') {
        parts.push(
          he
            ? 'טיסת ההלוך אזלה — נותר בונוס בחזור בלבד'
            : 'Outbound award flight sold out — return award only remains'
        );
      } else if (liveCoverage === 'BOTH_DIRECTIONS') {
        parts.push(
          he
            ? 'זמינות הבונוס התרחבה לשני הכיוונים'
            : 'Award coverage expanded to both directions'
        );
      } else if (status === 'PARTIAL_AVAILABLE') {
        parts.push(he ? 'נותר כיוון אחד בבונוס' : 'Only one award direction remains');
      }
    }
    if (changes.seats_changed) {
      if (
        changes.saved_outbound_seats != null &&
        changes.live_outbound_seats != null &&
        Number(changes.saved_outbound_seats) !== Number(changes.live_outbound_seats) &&
        !(changes.coverage_changed && Number(changes.live_outbound_seats) === 0)
      ) {
        parts.push(
          he
            ? `מושבי הלוך עודכנו מ-${changes.saved_outbound_seats} ל-${changes.live_outbound_seats}`
            : `Outbound seats updated from ${changes.saved_outbound_seats} to ${changes.live_outbound_seats}`
        );
      }
      if (
        changes.saved_inbound_seats != null &&
        changes.live_inbound_seats != null &&
        Number(changes.saved_inbound_seats) !== Number(changes.live_inbound_seats) &&
        !(changes.coverage_changed && Number(changes.live_inbound_seats) === 0)
      ) {
        parts.push(
          he
            ? `מושבי חזור עודכנו מ-${changes.saved_inbound_seats} ל-${changes.live_inbound_seats}`
            : `Return seats updated from ${changes.saved_inbound_seats} to ${changes.live_inbound_seats}`
        );
      }
    }
    return parts.length ? parts.join(' · ') : '';
  }

  function renderFavoritesSectionHtml(isAuthed) {
    const he = isHe();
    const b = bridge();

    if (!isAuthed) {
      return `
        <section class="m6-empty-card" id="m6-favorites-guest-state">
          <div class="m6-empty-icon" aria-hidden="true">♥</div>
          <h2 class="m6-empty-title">${he ? 'התחברו עם Google לשמירת מועדפים חיים' : 'Sign in with Google for Live Favorites'}</h2>
          <p class="m6-empty-body">${
            he
              ? 'שמרו הצעות חופשה מהחיפוש, צפו בכרטיס המלא עם נתוני מושבים המתעדכנים בכל סנכרון אל על, ושתפו או הזמינו ישירות.'
              : 'Save trips from search, view full boarding-pass cards with live EL AL seat updates, and book or share directly.'
          }</p>
          <div class="m6-empty-actions">
            <button type="button" class="m6-btn-primary" id="m6-fav-signin-btn">${he ? 'התחברות עם Google' : 'Sign in with Google'}</button>
            <button type="button" class="m6-btn-secondary" id="m6-fav-empty-back">${he ? '→ לחיפוש חופשות' : '← Search Trips'}</button>
          </div>
        </section>
      `;
    }

    const syncTxt = m6State.favoritesLastSyncAt
      ? `${he ? 'מעודכן לסנכרון אל על:' : 'Synced with EL AL:'} <strong class="m6-num" dir="ltr">${esc(formatTimestampLocal(m6State.favoritesLastSyncAt))}</strong>`
      : (he ? 'זמינות חיה נבדקת מול מאגר אל על' : 'Live availability checked against EL AL inventory');

    const freshnessStrip = `
      <div class="m6-fav-freshness-strip" id="m6-fav-freshness-strip">
        <div class="m6-fav-freshness-meta">
          <span>● ${syncTxt}</span>
          <span class="m6-fav-count-pill is-bookable">${he ? `זמינות להזמנה: ${m6State.favoritesBookableCount}` : `Bookable: ${m6State.favoritesBookableCount}`}</span>
          ${
            m6State.favoritesUnavailableCount > 0
              ? `<span class="m6-fav-count-pill is-unavail">${he ? `אינן זמינות עוד: ${m6State.favoritesUnavailableCount}` : `Unavailable: ${m6State.favoritesUnavailableCount}`}</span>`
              : ''
          }
        </div>
      </div>
    `;

    if (!m6State.favorites.length) {
      return `
        ${freshnessStrip}
        <section class="m6-empty-card" id="m6-favorites-empty-state">
          <div class="m6-empty-icon" aria-hidden="true">♡</div>
          <h2 class="m6-empty-title">${he ? 'עדיין לא שמרתם הצעות במועדפים' : 'No saved trips yet'}</h2>
          <p class="m6-empty-body">${
            he
              ? 'לחצו על כפתור ♡ שמירה בכל הצעת חופשה בתוצאות החיפוש כדי לשמור את הכרטיס המלא, לעקוב אחרי שינויי מושבים ולהזמין מתי שנוח לכם.'
              : 'Click ♡ Save on any search proposal to keep the full card here, track live seat updates, and book when ready.'
          }</p>
          <div class="m6-empty-actions">
            <button type="button" class="m6-btn-primary" id="m6-fav-empty-back">${he ? '→ לחיפוש חופשות' : '← Search Trips'}</button>
            <button type="button" class="m6-btn-secondary" data-ws-tab="hunter">🔔 ${he ? 'או הפעילו התראות על מושבי בונוס' : 'Or Set Up Bonus Seat Alerts'}</button>
          </div>
        </section>
      `;
    }

    if (b && typeof b.clearProposalRegistryPrefix === 'function') {
      b.clearProposalRegistryPrefix('fav:');
    }

    const bookableItems = m6State.favorites.filter((item) => item && item.is_bookable === true && item.live_proposal);
    const unavailableItems = m6State.favorites.filter((item) => !item || item.is_bookable !== true || !item.live_proposal);

    const bookableHtml = bookableItems.length
      ? `
        <h2 class="m6-section-heading" id="m6-fav-bookable-heading">
          <span>✈️ ${he ? `הצעות זמינות להזמנה (${bookableItems.length})` : `Available to Book (${bookableItems.length})`}</span>
        </h2>
        <div class="m6-fav-list" id="m6-fav-bookable-list">
          ${bookableItems
            .map((item, idx) => {
              const propKey = `fav:${item.id}`;
              const deltaSummary = formatFavoriteDeltaSummary(item, he);
              const showDelta = Boolean(deltaSummary);
              const partialTag =
                item.live_availability_status === 'PARTIAL_AVAILABLE'
                  ? `<span class="m6-fav-partial-tag">${he ? 'נותר כיוון אחד בבונוס' : 'One award direction left'}</span>`
                  : '';
              const deltaBannerHtml =
                showDelta || partialTag
                  ? `<div class="m6-fav-delta-chip" data-fav-delta="true">
                       ${deltaSummary ? `<span>⚡ ${esc(deltaSummary)}</span>` : ''}
                       ${partialTag}
                     </div>`
                  : '';
              const noteInputId = `m6-fav-note-${idx}`;
              const metaBarHtml = `
                <div class="m6-fav-meta-bar">
                  <div class="m6-fav-note-group">
                    <label class="m6-fav-note-label" for="${esc(noteInputId)}">🏷️ ${he ? 'הערה אישית:' : 'Personal note:'}</label>
                    <input type="text" id="${esc(noteInputId)}" class="m6-note-input" data-fav-id="${esc(item.id)}" maxlength="300" value="${esc(item.user_note || '')}" placeholder="${he ? 'הוסיפו הערה קצרה לתכנון...' : 'Add a short trip note...'}" />
                  </div>
                  <button type="button" class="m6-btn-secondary m6-btn-danger m6-del-fav" data-fav-id="${esc(item.id)}">
                    🗑 ${he ? 'הסרה מהמועדפים' : 'Remove'}
                  </button>
                </div>
              `;

              if (item.live_proposal && typeof item.live_proposal === 'object') {
                item.live_proposal._fvpAnalyticsSource = 'favorites';
              }
              const cardHtml =
                b && typeof b.renderProposalCardHtml === 'function'
                  ? b.renderProposalCardHtml(item.live_proposal, {
                      idx,
                      proposalKey: propKey,
                      idPrefix: 'fav',
                      isBookable: true,
                      isSaved: true,
                      topBannerHtml: deltaBannerHtml,
                      footerExtraHtml: metaBarHtml
                    })
                  : '';

              return `<div class="m6-fav-card-wrap" data-fav-id="${esc(item.id)}">${cardHtml}</div>`;
            })
            .join('')}
        </div>
      `
      : '';

    const unavailableHtml = unavailableItems.length
      ? `
        <h2 class="m6-section-heading is-muted" id="m6-fav-unavail-heading">
          <span>⚠️ ${he ? `הצעות שאינן זמינות עוד (${unavailableItems.length})` : `No Longer Available (${unavailableItems.length})`}</span>
        </h2>
        <div class="m6-fav-list" id="m6-fav-unavail-list">
          ${unavailableItems
            .map((item) => {
              const status = String(item.live_availability_status || 'UNAVAILABLE').toUpperCase();
              const statusLabel =
                status === 'SOLD_OUT'
                  ? (he ? 'אזלו מושבי הבונוס' : 'Award seats sold out')
                  : status === 'DATE_PASSED'
                    ? (he ? 'תאריך הטיסה חלף' : 'Flight date passed')
                    : (he ? 'אינה זמינה עוד' : 'No longer available');
              const statusCls =
                status === 'DATE_PASSED'
                  ? 'is-date-passed'
                  : status === 'UNAVAILABLE'
                    ? 'is-unavailable'
                    : 'is-sold-out';
              const city = he
                ? item.destination_city_he || resolveDestDisplay(item.destination_iata).name
                : item.destination_city_en || resolveDestDisplay(item.destination_iata).name;
              const icon = resolveDestDisplay(item.destination_iata).icon;
              const orig = String(item.origin_iata || 'TLV').toUpperCase();
              const dest = String(item.destination_iata || '').toUpperCase();
              const retOrig = String(item.return_origin_iata || dest).toUpperCase();
              const depDate = String(item.departure_date || '').slice(0, 10);
              const retDate = String(item.return_date || '').slice(0, 10);
              const covU = String(item.bonus_direction_coverage || '').trim().toUpperCase();
              const isOwItem = Boolean(item.is_one_way || Boolean(depDate) !== Boolean(retDate));
              const isInboundOwItem =
                isOwItem &&
                (String(item.one_way_direction || '').trim().toUpperCase() === 'INBOUND' ||
                  covU === 'INBOUND_ONLY' ||
                  (!depDate && Boolean(retDate)));
              const routeStr = isOwItem
                ? (isInboundOwItem ? `${retOrig} → ${orig}` : `${orig} → ${dest}`)
                : retOrig && retOrig !== dest
                  ? `${orig} → ${dest} · ${retOrig} → ${orig}`
                  : `${orig} ⇄ ${dest}`;
              const dateDisplayHtml =
                depDate && retDate
                  ? `<span>📅 <span class="m6-num" dir="ltr">${esc(depDate)} → ${esc(retDate)}</span></span>`
                  : depDate || retDate
                    ? `<span>📅 <span class="m6-num" dir="ltr">${esc(depDate || retDate)}</span> · ${esc(he ? (isInboundOwItem ? 'כיוון אחד · חזור' : 'כיוון אחד · הלוך') : (isInboundOwItem ? 'One-way · Return' : 'One-way · Outbound'))}</span>`
                    : '';
              const nightsDisplayHtml =
                !isOwItem && Number(item.trip_nights || 0) > 0
                  ? `<span>· ${Number(item.trip_nights) === 1 ? (he ? 'לילה אחד' : '1 night') : `${esc(item.trip_nights)} ${he ? 'לילות' : 'nights'}`}</span>`
                  : isOwItem
                    ? `<span>· ${esc(he ? 'אורך חופשה גמיש' : 'Flexible trip length')}</span>`
                    : '';
              const reasonText =
                formatFavoriteDeltaSummary(item, he) ||
                (status === 'DATE_PASSED'
                  ? (he ? 'תאריך הטיסה של הצעה זו כבר עבר. ניתן להפעיל התראת מושבי בונוס ליעד זה בחג קרוב.' : 'The flight date has passed. Set up a bonus seat alert for an upcoming break.')
                  : (he ? 'מושבי הבונוס להצעה זו אזלו בסנכרון האחרון של אל על.' : 'Award seats for this trip sold out in the latest EL AL sync.'));
              return `
                <article class="m6-fav-unavail-card ${statusCls}" data-fav-unavail-id="${esc(item.id)}" data-live-status="${esc(status)}">
                  <div class="m6-fav-unavail-top">
                    <div class="m6-fav-unavail-title">
                      <span aria-hidden="true">${esc(icon)}</span>
                      <span>${esc(city)}</span>
                      <span class="m6-num" dir="ltr">(${esc(routeStr)})</span>
                    </div>
                    <span class="m6-unavail-status-badge">${esc(statusLabel)}</span>
                  </div>
                  <div class="m6-fav-unavail-details">
                    ${dateDisplayHtml}
                    ${nightsDisplayHtml}
                    ${item.primary_cabin ? `<span>· ${esc(formatCabinLabel(item.primary_cabin))}</span>` : ''}
                  </div>
                  <p class="m6-fav-unavail-reason">${esc(reasonText)}</p>
                  ${item.user_note ? `<div class="m6-fav-unavail-note">🏷️ ${esc(item.user_note)}</div>` : ''}
                  <div class="m6-fav-unavail-actions">
                    <button type="button" class="m6-btn-primary m6-fav-to-hunter-btn" data-fav-id="${esc(item.id)}">
                      🔔 ${he ? 'הפעל התראת מושבים ליעד זה' : 'Track This Destination with Alerts'}
                    </button>
                    <button type="button" class="m6-btn-secondary m6-btn-danger m6-del-fav" data-fav-id="${esc(item.id)}">
                      🗑 ${he ? 'הסרה' : 'Remove'}
                    </button>
                  </div>
                </article>
              `;
            })
            .join('')}
        </div>
      `
      : '';

    return `${freshnessStrip}${bookableHtml}${unavailableHtml}`;
  }

  // ---- 6B. Redesigned Bonus Seat Alerts UI (`F13`) ----
  function buildDefaultHuntDraft(prefill) {
    const b = bridge();
    const pax = b && b.getSeatedPassengersSummary ? b.getSeatedPassengersSummary() : { seatedCount: 2 };
    const holidays = getHolidayCatalog();
    const defaultHol = holidays[0] || { holiday_code: 'PESACH', target_year: 2027 };
    const today = getTodayIso();
    const defaultNotify = Boolean(
      m6State.alertsMeta.notificationsEnabled &&
        m6State.alertsMeta.emailConfigured &&
        m6State.alertsMeta.emailVerified
    );

    const base = {
      alert_name: '',
      destination_iatas: [],
      date_selection_mode: 'HOLIDAY_DIRECT_INTENT',
      holiday_code: defaultHol.holiday_code || 'PESACH',
      target_year: Number(defaultHol.target_year || 2027),
      window_start_date: addDaysIso(today, 21),
      window_end_date: addDaysIso(today, 35),
      min_trip_nights: 4,
      max_trip_nights: 10,
      required_seats: Math.max(1, Math.min(8, Number(pax.seatedCount || 2))),
      preferred_cabins: ['ECONOMY'],
      match_direction: 'BOTH_DIRECTIONS',
      notify_email: defaultNotify,
      allow_split_cabin: true,
      avoid_shabbat_and_yom_kippur: false,
      include_sundor_flights: true,
      max_points_per_ticket: ''
    };
    if (!prefill || typeof prefill !== 'object') return base;
    const dests = Array.isArray(prefill.destination_iatas)
      ? prefill.destination_iatas.map(normalizeDestCodeForCatalog).filter(Boolean).slice(0, 5)
      : base.destination_iatas;
    const cabins = Array.isArray(prefill.preferred_cabins) && prefill.preferred_cabins.length
      ? prefill.preferred_cabins.slice()
      : base.preferred_cabins;
    return Object.assign({}, base, prefill, {
      destination_iatas: dests,
      preferred_cabins: cabins,
      match_direction: normalizeAlertMatchDirection(prefill.match_direction),
      max_points_per_ticket:
        prefill.max_points_per_ticket != null && prefill.max_points_per_ticket !== ''
          ? String(prefill.max_points_per_ticket)
          : ''
    });
  }

  function renderSyncPulseStripHtml() {
    const he = isHe();
    const meta = m6State.alertsMeta;
    const health = meta.syncHealthStatus || 'empty';
    const syncTime = meta.lastBonusSyncAt ? formatTimestampLocal(meta.lastBonusSyncAt) : '';
    const ageDays = meta.lastSyncAgeHours != null ? Math.max(1, Math.round(meta.lastSyncAgeHours / 24)) : 3;
    const activeCount = Math.max(0, Number(meta.activeCount || 0));
    const maxActive = Math.max(1, Number(meta.maxActive || 15));
    const matchedCount = Math.max(0, Number(meta.matchedCount || 0));
    const quotaPct = Math.min(100, Math.max(0, Math.round((activeCount / maxActive) * 100)));
    const isQuotaFull = activeCount >= maxActive;
    const isQuotaNear = !isQuotaFull && activeCount >= Math.ceil(maxActive * 0.8);

    const checkedSummaryHtml = he
      ? activeCount === 0
        ? 'אין התראות פעילות לבדיקה'
        : activeCount === 1
          ? 'התראה פעילה אחת נבדקה'
          : `נבדקו <span class="m6-num" dir="ltr">${activeCount}</span> התראות פעילות`
      : activeCount === 0
        ? 'No active alerts to check'
        : activeCount === 1
          ? '1 active alert checked'
          : `<span class="m6-num" dir="ltr">${activeCount}</span> active alerts checked`;

    let pulseCopy = '';
    if (health === 'fresh') {
      pulseCopy = he
        ? `מאגר אל על עודכן: <span class="m6-num" dir="ltr">${esc(syncTime)}</span> · ${checkedSummaryHtml}`
        : `EL AL inventory synced: <span class="m6-num" dir="ltr">${esc(syncTime)}</span> · ${checkedSummaryHtml}`;
    } else if (health === 'partial') {
      pulseCopy = he
        ? `מאגר אל על עודכן חלקית ב-<span class="m6-num" dir="ltr">${esc(syncTime)}</span> · חלק מהתקופות ממתינות לסנכרון`
        : `EL AL inventory partially synced at <span class="m6-num" dir="ltr">${esc(syncTime)}</span>`;
    } else if (health === 'delayed') {
      pulseCopy = he
        ? `מאגר אל על לא סונכרן כבר ${ageDays} ימים (עדכון אחרון: <span class="m6-num" dir="ltr">${esc(syncTime)}</span>) · הבדיקה מתבצעת מול הנתונים האחרונים`
        : `EL AL sync delayed (${ageDays}d since <span class="m6-num" dir="ltr">${esc(syncTime)}</span>)`;
    } else if (health === 'stale') {
      pulseCopy = he
        ? 'מאגר אל על ישן (מעל שבוע) · ייתכן שמושבים השתנו — מומלץ להמתין לסנכרון חדש'
        : 'EL AL data is over a week old — live seat counts may have changed';
    } else {
      pulseCopy = he
        ? 'טרם נטענו נתוני בונוס חיים למאגר · ההתראות יופעלו אוטומטית מיד עם הסנכרון הראשון'
        : 'No live award inventory synced yet — alerts will trigger automatically on the first sync';
    }

    const quotaTooltip = he
      ? isQuotaFull
        ? `הגעת למכסה של ${maxActive} התראות פעילות בחשבון. השהו או מחקו התראה כדי להוסיף חדשה.`
        : `${activeCount} מתוך ${maxActive} התראות פעילות מותרות בחשבון`
      : isQuotaFull
        ? `Account limit of ${maxActive} active alerts reached. Pause or delete an alert to add a new one.`
        : `${activeCount} of ${maxActive} active alerts allowed in your account`;

    const matchesPillHtml = `
      <span class="m6-telemetry-pill m6-matches-pill ${matchedCount > 0 ? 'has-matches' : ''}" id="m6-live-matches-pill">
        <span aria-hidden="true">🎯</span>
        <span>${he ? 'התאמות חיות:' : 'Live matches:'}</span>
        <span class="m6-num" dir="ltr">${matchedCount}</span>
      </span>
    `;

    const quotaPillHtml = `
      <span
        class="m6-telemetry-pill m6-quota-pill ${isQuotaFull ? 'is-full' : isQuotaNear ? 'is-near-limit' : ''}"
        id="m6-alert-quota-pill"
        title="${esc(quotaTooltip)}"
        aria-label="${esc(quotaTooltip)}"
      >
        <span>${isQuotaFull ? (he ? 'מכסה מלאה:' : 'Quota full:') : (he ? 'מכסת התראות:' : 'Alert quota:')}</span>
        <span class="m6-num" dir="ltr">${activeCount}/${maxActive}</span>
        <span class="m6-quota-meter" aria-hidden="true">
          <span class="m6-quota-meter-fill" style="width: ${quotaPct}%"></span>
        </span>
      </span>
    `;

    let emailChannelHtml = '';
    if (!meta.emailConfigured) {
      emailChannelHtml = `<span class="m6-telemetry-pill m6-email-channel-pill">📱 ${he ? 'מעקב באתר פעיל · שליחת מייל תפעל עם חיבור שרת דוא״ל' : 'In-app tracking active · email requires SMTP setup'}</span>`;
    } else if (meta.notificationsEnabled) {
      emailChannelHtml = `
        <span class="m6-telemetry-pill m6-email-channel-pill is-enabled">
          <span class="m6-email-channel-meta">
            <span>✉️ ${he ? 'מייל פעיל' : 'Email active'}</span>
            <span class="m6-pill-sep" aria-hidden="true">·</span>
            <span class="m6-email-addr m6-num" dir="ltr">${esc(meta.notificationEmail)}</span>
          </span>
          <span class="m6-pill-sep m6-pill-sep-action" aria-hidden="true">·</span>
          <button type="button" class="m6-inline-link-btn" id="m6-toggle-email-channel" ${m6State.togglingEmailChannel ? 'disabled aria-busy="true"' : ''}>${he ? 'כיבוי' : 'Disable'}</button>
        </span>
      `;
    } else {
      emailChannelHtml = `
        <span class="m6-telemetry-pill m6-email-channel-pill">
          <span class="m6-email-channel-meta">📱 ${he ? 'מעקב באתר בלבד · מייל כבוי' : 'In-app only · email off'}</span>
          <button type="button" class="m6-inline-link-btn" id="m6-toggle-email-channel" ${m6State.togglingEmailChannel ? 'disabled aria-busy="true"' : ''}>${he ? 'הפעלת מייל' : 'Enable email'}</button>
        </span>
      `;
    }

    return `
      <section class="m6-sync-pulse-strip health-${esc(health)}" id="m6-sync-pulse-strip" aria-live="polite">
        <div class="m6-sync-pulse-info">
          <div class="m6-sync-pulse-primary">
            <span class="m6-pulse-dot" aria-hidden="true"></span>
            <span>${pulseCopy}</span>
          </div>
          <div class="m6-sync-pulse-secondary">
            ${matchesPillHtml}
            ${quotaPillHtml}
            ${emailChannelHtml}
          </div>
        </div>
        <div class="m6-sync-pulse-actions">
          <button type="button" class="m6-btn-secondary ${m6State.checkingAllAlerts ? 'is-spinning' : ''}" id="m6-btn-check-all-alerts" ${m6State.checkingAllAlerts ? 'disabled' : ''}>
            <span class="m6-spin-icon" aria-hidden="true">↻</span>
            <span>${m6State.checkingAllAlerts ? (he ? 'בודק...' : 'Checking...') : (he ? 'בדוק עכשיו' : 'Check Now')}</span>
          </button>
        </div>
      </section>
    `;
  }

  function renderQuickTemplatesHtml() {
    const he = isHe();
    const holidays = getHolidayCatalog();
    const findHol = (code) => holidays.find((h) => h.holiday_code === code) || holidays[0] || { holiday_code: code, target_year: 2027 };
    const pesach = findHol('PESACH');
    const summer = findHol('SUMMER_JULY');
    const sukkot = findHol('SUKKOT');

    const templates = [
      {
        key: 'pesach_med',
        label: he ? 'פסח הקרוב · רומא ואתונה' : 'Upcoming Passover · Rome & Athens',
        prefill: {
          destination_iatas: ['ROM', 'ATH'],
          date_selection_mode: 'HOLIDAY_DIRECT_INTENT',
          holiday_code: pesach.holiday_code,
          target_year: Number(pesach.target_year || 2027)
        }
      },
      {
        key: 'summer_eu',
        label: he ? 'חופש גדול · לונדון ופריז' : 'Summer · London & Paris',
        prefill: {
          destination_iatas: ['LON', 'PAR'],
          date_selection_mode: 'HOLIDAY_DIRECT_INTENT',
          holiday_code: summer.holiday_code,
          target_year: Number(summer.target_year || 2027)
        }
      },
      {
        key: 'sukkot_bkk',
        label: he ? 'סוכות · בנגקוק' : 'Sukkot · Bangkok',
        prefill: {
          destination_iatas: ['BKK'],
          date_selection_mode: 'HOLIDAY_DIRECT_INTENT',
          holiday_code: sukkot.holiday_code,
          target_year: Number(sukkot.target_year || 2027)
        }
      }
    ];

    return `
      <div class="m6-templates-bar" id="m6-quick-templates">
        <span class="m6-templates-label">✨ ${he ? 'תבניות מהירות:' : 'Quick starts:'}</span>
        ${templates
          .map(
            (t) =>
              `<button type="button" class="m6-template-chip" data-hunt-template="${esc(t.key)}" data-template-json="${esc(JSON.stringify(t.prefill))}">${esc(t.label)}</button>`
          )
          .join('')}
      </div>
    `;
  }

  function renderHuntFormHtml() {
    const he = isHe();
    const draft = m6State.huntFormDraft || buildDefaultHuntDraft();
    const isEdit = Boolean(m6State.editingAlertId);
    const catalog = getDestCatalog();
    const holidays = getHolidayCatalog();
    const selectedDests = Array.isArray(draft.destination_iatas) ? draft.destination_iatas : [];
    const maxReached = selectedDests.length >= 5;
    const filterQ = String(m6State.huntDestFilter || '').trim().toLowerCase();
    const filteredCatalog = filterQ
      ? catalog.filter(
          (c) =>
            c.code.toLowerCase().includes(filterQ) ||
            c.labelHe.toLowerCase().includes(filterQ) ||
            c.labelEn.toLowerCase().includes(filterQ)
        )
      : catalog;

    const selectedChipsHtml = selectedDests.length
      ? selectedDests
          .map((code) => {
            const info = resolveDestDisplay(code);
            return `<button type="button" class="m6-dest-chip is-selected" data-hunt-remove-dest="${esc(code)}" data-iata="${esc(code)}" aria-label="${esc(he ? `הסרת ${info.name}` : `Remove ${info.name}`)}">
              <span>${esc(info.icon)} ${esc(info.name)}</span>
              <span class="m6-dest-chip-remove" aria-hidden="true">×</span>
            </button>`;
          })
          .join('')
      : `<span class="m6-form-hint">${he ? 'בחרו 1 עד 5 יעדים מהצ׳יפים או מרשימת 58 היעדים' : 'Choose 1 to 5 destinations from the chips or list below'}</span>`;

    const quickChipsHtml = QUICK_DEST_CODES.map((code) => {
      const info = resolveDestDisplay(code);
      const isSel = selectedDests.includes(code);
      return `<button type="button" class="m6-dest-chip ${isSel ? 'is-selected' : ''}" data-hunt-toggle-dest="${esc(code)}" data-iata="${esc(code)}" aria-pressed="${isSel ? 'true' : 'false'}" ${!isSel && maxReached ? 'disabled' : ''}>
        ${esc(info.icon)} ${esc(info.name)}
      </button>`;
    }).join('');

    const dropdownHtml = m6State.huntDestDropdownOpen
      ? `
        <div class="m6-dest-dropdown" id="m6-hunt-dest-dropdown" role="listbox" aria-multiselectable="true">
          <div class="m6-dest-dropdown-list">
            ${
              filteredCatalog.length
                ? filteredCatalog
                    .map((c) => {
                      const isSel = selectedDests.includes(c.code);
                      return `<button type="button" class="m6-dest-opt-btn ${isSel ? 'is-selected' : ''}" data-hunt-toggle-dest="${esc(c.code)}" data-iata="${esc(c.code)}" aria-selected="${isSel ? 'true' : 'false'}" ${!isSel && maxReached ? 'disabled' : ''}>
                        <span>${esc(c.icon)} ${esc(he ? c.labelHe : c.labelEn)}</span>
                        <span>${isSel ? '✓' : '+'}</span>
                      </button>`;
                    })
                    .join('')
                : `<div class="m6-form-hint" style="padding:0.5rem;">${he ? 'לא נמצאו יעדים תואמים לסינון.' : 'No matching destinations.'}</div>`
            }
          </div>
          <div class="m6-dest-dropdown-footer">
            <span>${maxReached ? (he ? 'מקסימום 5 יעדים' : 'Max 5 destinations') : (he ? `נבחרו ${selectedDests.length} מתוך 5` : `${selectedDests.length}/5 selected`)}</span>
            <button type="button" class="m6-btn-secondary m6-btn-compact" id="m6-hunt-dest-done">✓ ${he ? 'סיום בחירה' : 'Done'}</button>
          </div>
        </div>
      `
      : '';

    const isHolidayMode = draft.date_selection_mode !== 'SPECIFIC_DATES';
    const holidaySelectHtml = `
      <div class="m6-form-field">
        <label class="m6-form-label" for="m6-hunt-holiday">${he ? 'בחירת חג / חופשה:' : 'Select Holiday / Break:'}</label>
        <select id="m6-hunt-holiday" class="m6-select ${m6State.huntFormErrorField === 'dates' ? 'is-invalid' : ''}">
          ${holidays
            .map((h) => {
              const code = h.holiday_code || h.code;
              const yr = Number(h.target_year || h.year || 2027);
              const bRef = bridge();
              const formatted =
                bRef && typeof bRef.formatHolidayOptionLabel === 'function'
                  ? bRef.formatHolidayOptionLabel(h, he)
                  : (he ? (h.label_he || h.name_he || code) : (h.label_en || h.name_en || code));
              const lbl = formatted || (he ? (h.label_he || h.name_he || code) : (h.label_en || h.name_en || code));
              const sel = code === draft.holiday_code && (!draft.target_year || yr === Number(draft.target_year)) ? 'selected' : '';
              const displayLbl = String(lbl).includes(String(yr)) ? lbl : `${lbl} (${yr})`;
              return `<option value="${esc(code)}" data-year="${esc(yr)}" ${sel}>${esc(displayLbl)}</option>`;
            })
            .join('')}
        </select>
      </div>
    `;

    const todayIso = getTodayIso();
    const specificDatesHtml = `
      <div class="m6-form-grid-2">
        <div class="m6-form-field">
          <label class="m6-form-label" for="m6-hunt-start">${he ? 'מתאריך:' : 'From date:'}</label>
          <input type="date" id="m6-hunt-start" class="m6-input ${m6State.huntFormErrorField === 'dates' ? 'is-invalid' : ''}" dir="ltr" min="${esc(todayIso)}" value="${esc(draft.window_start_date || addDaysIso(todayIso, 21))}" />
        </div>
        <div class="m6-form-field">
          <label class="m6-form-label" for="m6-hunt-end">${he ? 'עד תאריך:' : 'Until date:'}</label>
          <input type="date" id="m6-hunt-end" class="m6-input ${m6State.huntFormErrorField === 'dates' ? 'is-invalid' : ''}" dir="ltr" min="${esc(todayIso)}" value="${esc(draft.window_end_date || addDaysIso(todayIso, 35))}" />
        </div>
      </div>
    `;

    const seatsNum = Math.max(1, Math.min(8, Number(draft.required_seats || 2)));
    const twoPlusHtml =
      seatsNum >= 3
        ? `<div class="m6-two-plus-disclosure">
             ℹ️ ${
               he
                 ? `שימו לב: מחשבון אל על מציג עד <span class="m6-num" dir="ltr">2+</span> מושבים. כשייפתחו <span class="m6-num" dir="ltr">2+</span> מושבים נתריע מיד כדי שתוכלו לוודא באתר אל על שיש מקום לכל ${seatsNum} הנוסעים.`
                 : `Note: EL AL's calculator shows up to <span class="m6-num" dir="ltr">2+</span> seats. We'll alert you as soon as <span class="m6-num" dir="ltr">2+</span> open so you can verify all ${seatsNum} seats on EL AL.`
             }
           </div>`
        : '';

    const cabins = Array.isArray(draft.preferred_cabins) ? draft.preferred_cabins : ['ECONOMY'];
    const cabinOptions = [
      ['ECONOMY', he ? 'תיירים' : 'Economy'],
      ['PREMIUM', he ? 'פרימיום' : 'Premium'],
      ['BUSINESS', he ? 'עסקים' : 'Business']
    ];
    const dirOptions = [
      ['BOTH_DIRECTIONS', he ? '⇄ הלוך ושוב בבונוס (מומלץ)' : '⇄ Round-trip bonus (recommended)'],
      ['ANY_DIRECTION', he ? '→/← גם כיוון אחד מתאים' : '→/← Either direction'],
      ['OUTBOUND_ONLY', he ? '→ הלוך בלבד בבונוס' : '→ Outbound only'],
      ['INBOUND_ONLY', he ? '← חזור בלבד בבונוס' : '← Return only']
    ];

    const emailAddr = m6State.alertsMeta.notificationEmail || '';
    const emailOptInNote =
      draft.notify_email && !m6State.alertsMeta.notificationsEnabled
        ? `<p class="m6-form-hint">${he ? 'סימון זה יפעיל התראות מייל עבור חשבונך — ניתן לכבות בכל רגע.' : 'Checking this enables email notifications for your account (can be disabled anytime).'}</p>`
        : !m6State.alertsMeta.emailConfigured
          ? `<p class="m6-form-hint">${he ? 'המעקב באתר פעיל מיד; שליחת מייל תפעל עם חיבור שרת הדוא״ל.' : 'In-app tracking works immediately; email delivery activates once SMTP is configured.'}</p>`
          : '';

    return `
      <form class="m6-hunt-form-card" id="m6-hunt-form" novalidate>
        <div class="m6-hunt-form-header">
          <h3 class="m6-hunt-form-title">
            ${isEdit ? (he ? '✏️ עריכת התראת מושבי בונוס' : '✏️ Edit Bonus-Seat Alert') : (he ? '🎯 הגדרת התראת מושבי בונוס חדשה' : '🎯 Create New Bonus-Seat Alert')}
          </h3>
          ${
            m6State.alerts.length > 0 || isEdit
              ? `<button type="button" class="m6-btn-secondary m6-btn-compact" id="m6-hunt-form-cancel">${he ? 'ביטול' : 'Cancel'}</button>`
              : ''
          }
        </div>

        ${m6State.huntFormError ? `<p class="m6-form-error" role="alert">⚠️ ${esc(m6State.huntFormError)}</p>` : ''}

        <div class="m6-form-field">
          <label class="m6-form-label" for="m6-hunt-dest-filter">${he ? '1. לאן תרצו לטוס? (עד 5 יעדים)' : '1. Where do you want to fly? (up to 5 destinations)'}</label>
          <div class="m6-dest-picker-box ${m6State.huntFormErrorField === 'destinations' ? 'is-invalid' : ''}">
            <div class="m6-selected-dest-chips" id="m6-hunt-selected-chips">${selectedChipsHtml}</div>
            <div class="m6-quick-dest-chips">${quickChipsHtml}</div>
            <div class="m6-dest-filter-wrap">
              <input type="text" id="m6-hunt-dest-filter" class="m6-input" value="${esc(m6State.huntDestFilter)}" placeholder="${he ? 'חפשו עיר או מדינה מתוך 58 יעדי אל על (למשל רומא, יוון, שווייץ)...' : 'Filter all 58 EL AL cities or countries...'}" autocomplete="off" />
              ${dropdownHtml}
            </div>
          </div>
        </div>

        <div class="m6-form-field">
          <span class="m6-form-label">${he ? '2. מתי תרצו לטוס?' : '2. When do you want to fly?'}</span>
          <div class="m6-mode-tabs" role="tablist">
            <button type="button" role="tab" aria-selected="${isHolidayMode ? 'true' : 'false'}" class="m6-mode-tab ${isHolidayMode ? 'is-active' : ''}" data-date-mode="HOLIDAY_DIRECT_INTENT">
              ✨ ${he ? 'לפי חג וחופשה' : 'By Holiday'}
            </button>
            <button type="button" role="tab" aria-selected="${!isHolidayMode ? 'true' : 'false'}" class="m6-mode-tab ${!isHolidayMode ? 'is-active' : ''}" data-date-mode="SPECIFIC_DATES">
              📅 ${he ? 'טווח תאריכים' : 'Specific Dates'}
            </button>
          </div>
          ${isHolidayMode ? holidaySelectHtml : specificDatesHtml}
        </div>

        <div class="m6-form-grid-2">
          <div class="m6-form-field">
            <label class="m6-form-label" for="m6-hunt-seats">${he ? '3. כמה מושבי בונוס נדרשים?' : '3. How many award seats?'}</label>
            <div class="m6-stepper">
              <button type="button" class="m6-stepper-btn" id="m6-seats-dec" aria-label="${he ? 'הפחתת מושב' : 'Decrease seats'}" ${seatsNum <= 1 ? 'disabled' : ''}>−</button>
              <input type="number" id="m6-hunt-seats" class="m6-input m6-stepper-input m6-num" dir="ltr" min="1" max="8" value="${seatsNum}" />
              <button type="button" class="m6-stepper-btn" id="m6-seats-inc" aria-label="${he ? 'הוספת מושב' : 'Increase seats'}" ${seatsNum >= 8 ? 'disabled' : ''}>+</button>
            </div>
            ${twoPlusHtml}
          </div>

          <div class="m6-form-field">
            <span class="m6-form-label">${he ? '4. באיזו מחלקה לחפש?' : '4. Preferred cabin(s):'}</span>
            <div class="m6-pill-group">
              ${cabinOptions
                .map(([code, lbl]) => {
                  const checked = cabins.includes(code);
                  return `<button type="button" role="checkbox" aria-checked="${checked ? 'true' : 'false'}" class="m6-choice-pill ${checked ? 'is-checked' : ''}" data-hunt-cabin="${code}">
                    ${checked ? '✓ ' : ''}${esc(lbl)}
                  </button>`;
                })
                .join('')}
            </div>
          </div>
        </div>

        <div class="m6-form-field">
          <span class="m6-form-label">${he ? '5. העדפת כיווני בונוס:' : '5. Award direction preference:'}</span>
          <div class="m6-pill-group" role="radiogroup">
            ${dirOptions
              .map(([code, lbl]) => {
                const checked = (draft.match_direction || 'BOTH_DIRECTIONS') === code;
                return `<button type="button" role="radio" aria-checked="${checked ? 'true' : 'false'}" class="m6-choice-pill ${checked ? 'is-checked' : ''}" data-hunt-dir="${code}">
                  ${esc(lbl)}
                </button>`;
              })
              .join('')}
          </div>
        </div>

        <div class="m6-email-optin-box">
          <label class="m6-checkbox-row" for="m6-hunt-notify-email">
            <input type="checkbox" id="m6-hunt-notify-email" ${draft.notify_email ? 'checked' : ''} />
            <span>✉️ ${he ? 'שלחו לי גם מייל כשנמצאת התאמה' : 'Also email me when seats open'}${emailAddr ? ` (<span class="m6-num" dir="ltr">${esc(emailAddr)}</span>)` : ''}</span>
          </label>
          ${emailOptInNote}
        </div>

        <div class="m6-form-field">
          <label class="m6-form-label" for="m6-hunt-name">${he ? 'שם להתראה (אופציונלי):' : 'Alert name (optional):'}</label>
          <input type="text" id="m6-hunt-name" class="m6-input" maxlength="120" value="${esc(draft.alert_name || '')}" placeholder="${he ? 'ייווצר אוטומטית אם יישאר ריק (למשל: פסח 2027 · רומא, אתונה)' : 'Auto-generated if left blank'}" />
        </div>

        <details class="m6-advanced-disclosure">
          <summary>⚙️ ${he ? 'אפשרויות מתקדמות (לילות, שבת, סאן דור)' : 'Advanced options (nights, Shabbat, Sun d\'Or)'}</summary>
          <div class="m6-advanced-body">
            <div class="m6-form-grid-2">
              <div class="m6-form-field">
                <label class="m6-form-label" for="m6-hunt-min-nights">${he ? 'מינימום לילות:' : 'Min nights:'}</label>
                <input type="number" id="m6-hunt-min-nights" class="m6-input m6-num" dir="ltr" min="1" max="30" value="${esc(draft.min_trip_nights || 4)}" />
              </div>
              <div class="m6-form-field">
                <label class="m6-form-label" for="m6-hunt-max-nights">${he ? 'מקסימום לילות:' : 'Max nights:'}</label>
                <input type="number" id="m6-hunt-max-nights" class="m6-input m6-num" dir="ltr" min="1" max="45" value="${esc(draft.max_trip_nights || 10)}" />
              </div>
            </div>
            <label class="m6-checkbox-row" for="m6-hunt-split-cabin">
              <input type="checkbox" id="m6-hunt-split-cabin" ${draft.allow_split_cabin !== false ? 'checked' : ''} />
              <span>${he ? 'אפשר שילוב מחלקות בין הלוך לחזור' : 'Allow split cabins between outbound & return'}</span>
            </label>
            <label class="m6-checkbox-row" for="m6-hunt-shabbat">
              <input type="checkbox" id="m6-hunt-shabbat" ${draft.avoid_shabbat_and_yom_kippur ? 'checked' : ''} />
              <span>${he ? 'הימנע מהמראות ונחיתות בשבת (טיסות ביום כיפור מנתב״ג מסוננות אוטומטית תמיד)' : 'Avoid Shabbat departures/arrivals (Yom Kippur TLV flights are always filtered)'}</span>
            </label>
            <label class="m6-checkbox-row" for="m6-hunt-sundor">
              <input type="checkbox" id="m6-hunt-sundor" ${draft.include_sundor_flights !== false ? 'checked' : ''} />
              <span>${he ? 'כלול טיסות סאן דור (LY)' : 'Include Sun d\'Or flights'}</span>
            </label>
          </div>
        </details>

        <div class="m6-form-footer">
          <button type="submit" class="m6-btn-primary" id="m6-hunt-submit-btn">
            ${isEdit ? (he ? '✓ שמירת שינויים' : '✓ Save Changes') : (he ? '🔔 הפעל התראה על מושבי בונוס' : '🔔 Enable Bonus Seat Alert')}
          </button>
        </div>
      </form>
    `;
  }

  function buildNormalizedMatchProposal(match, alertId) {
    if (!match || !match.proposal || typeof match.proposal !== 'object') return null;
    const raw = match.proposal;
    const rawIt = raw.itinerary || {};
    const normIt = Object.assign({}, rawIt, {
      is_elal_flight: true,
      destination_city: rawIt.destination_city || match.destination_city_en || rawIt.destination_city_en || match.destination_iata,
      destination_city_en: rawIt.destination_city_en || match.destination_city_en || match.destination_iata,
      destination_city_he: rawIt.destination_city_he || match.destination_city_he || match.destination_iata,
      elal_google_flights_url: rawIt.elal_google_flights_url || match.google_flights_url || null,
      booking_deep_link_url: rawIt.booking_deep_link_url || match.booking_url || null
    });
    return Object.assign({}, raw, {
      itinerary: normIt,
      _fvpAnalyticsSource: 'hunter_alert',
      _fvpAlertId: alertId || null
    });
  }

  function renderMatchInboxHtml(al) {
    const he = isHe();
    const b = bridge();
    const matches = Array.isArray(al.live_matches) ? al.live_matches.slice(0, 6) : [];
    if (!matches.length) return '';

    const rowsHtml = matches
      .map((m, idx) => {
        const city = he
          ? m.destination_city_he || resolveDestDisplay(m.destination_iata).name
          : m.destination_city_en || resolveDestDisplay(m.destination_iata).name;
        const icon = resolveDestDisplay(m.destination_iata).icon;
        const orig = String(al.origin_iata || 'TLV').toUpperCase();
        const dest = String(m.destination_iata || '').toUpperCase();
        const retOrig = String(m.return_origin_iata || dest).toUpperCase();
        const ob = m.outbound_flight;
        const ib = m.inbound_flight;
        const isOneWay =
          m.match_type === 'ONE_WAY' ||
          Boolean(m.departure_date) !== Boolean(m.return_date);
        const isInboundOnlyMatch =
          isOneWay && (Boolean(ib && !ob) || (!m.departure_date && Boolean(m.return_date)));
        const routeStr = isOneWay
          ? (isInboundOnlyMatch ? `${retOrig} → ${orig}` : `${orig} → ${dest}`)
          : m.is_cross_airport_metro && retOrig !== dest
            ? `${orig} → ${dest} · ${retOrig} → ${orig}`
            : `${orig} ⇄ ${dest}`;
        const metroNote =
          m.is_cross_airport_metro && !isOneWay
            ? `<span class="m6-match-metro-note">${he ? `חזרה משדה סמוך (${esc(retOrig)})` : `Return from nearby (${esc(retOrig)})`}</span>`
            : '';

        const flightParts = [];
        if (ob && ob.flight_number) {
          flightParts.push(`${ob.flight_number}${ob.departure_time_local ? ` ${ob.departure_time_local}` : ''}${ob.arrival_time_local ? `–${ob.arrival_time_local}` : ''}`);
        }
        if (ib && ib.flight_number) {
          flightParts.push(`${ib.flight_number}${ib.departure_time_local ? ` ${ib.departure_time_local}` : ''}${ib.arrival_time_local ? `–${ib.arrival_time_local}` : ''}`);
        }
        const dateRange =
          m.departure_date && m.return_date
            ? `${formatShortDate(m.departure_date)}–${formatShortDate(m.return_date)}`
            : formatShortDate(m.departure_date || m.return_date || '');
        const nightsTxt = m.trip_nights
          ? `(${Number(m.trip_nights) === 1 ? (he ? 'לילה אחד' : '1 night') : `${m.trip_nights} ${he ? 'לילות' : 'nights'}`})`
          : '';
        const seatTier = m.seat_tier === '2+' ? '2+' : '1';
        const twoPlusSpan = '<span class="m6-num" dir="ltr">2+</span>';
        const seatLabelHtml = m.requires_two_plus_verification
          ? (he ? `${twoPlusSpan} מושבים (לאימות בצ׳ק-אאוט)` : `${twoPlusSpan} seats (verify at checkout)`)
          : seatTier === '2+'
            ? (he ? `${twoPlusSpan} מושבים` : `${twoPlusSpan} seats`)
            : (he ? 'מושב 1' : '1 seat');
        const cabinTxt =
          m.match_strategy === 'SPLIT_CABIN_BONUS'
            ? (he ? 'שילוב מחלקות' : 'Split cabin')
            : formatCabinLabel(m.cabin);

        const matchKey = `hunt:${al.id}:${idx}`;
        const normProposal = buildNormalizedMatchProposal(m, al.id);
        if (normProposal && b && typeof b.registerProposal === 'function') {
          b.registerProposal(matchKey, normProposal);
        }
        const rawDirectUrl = String(m.google_flights_url || m.booking_url || '').trim();
        const directUrl = /^https?:\/\//i.test(rawDirectUrl) ? rawDirectUrl : '';
        const directTarget = directUrl.toLowerCase().includes('google.com/travel/flights')
          ? 'GOOGLE_FLIGHTS'
          : 'ELAL_BOOKING';
        const directFlightDate = m.departure_date || m.return_date || '';
        const bookBtnHtml = normProposal
          ? `<button type="button" class="m6-btn-primary m6-btn-pine m6-btn-compact m6-match-book-btn" data-match-key="${esc(matchKey)}">✈️ ${he ? 'המשך להזמנה' : 'Continue to Booking'}</button>`
          : directUrl
            ? `<a class="m6-btn-primary m6-btn-pine m6-btn-compact m6-match-direct-book-link" href="${esc(directUrl)}" target="_blank" rel="noopener noreferrer" data-alert-id="${esc(al.id)}" data-dest="${esc(dest)}" data-flight-date="${esc(directFlightDate)}" data-target="${esc(directTarget)}">✈️ ${he ? 'המשך להזמנה ↗' : 'Continue to Booking ↗'}</a>`
            : '';
        const saveFavBtnHtml = m.proposal
          ? `<button type="button" class="m6-btn-secondary m6-btn-compact m6-match-save-fav" data-alert-id="${esc(al.id)}" data-match-idx="${idx}">♥ ${he ? 'שמירה למועדפים' : 'Save to Favorites'}</button>`
          : '';

        return `
          <div class="m6-match-row" data-match-dest="${esc(dest)}">
            <div class="m6-match-row-top">
              <div class="m6-match-route-head">
                <span aria-hidden="true">${esc(icon)}</span>
                <span>${esc(city)}</span>
                <span class="m6-num" dir="ltr">${esc(routeStr)}</span>
                ${metroNote}
              </div>
              <div style="display:flex;flex-wrap:wrap;gap:0.35rem;align-items:center;">
                <span class="m6-match-seat-pill ${m.requires_two_plus_verification ? 'is-verify' : ''}">💺 ${seatLabelHtml}</span>
              </div>
            </div>
            <div class="m6-match-telemetry">
              <span>📅 <span class="m6-num" dir="ltr">${esc(dateRange)}</span> ${esc(nightsTxt)}</span>
              <span>✈️ ${esc(cabinTxt)}</span>
              ${flightParts.length ? `<span class="m6-num" dir="ltr">${flightParts.map((p) => `<span style="white-space:nowrap">${esc(p)}</span>`).join(' / ')}</span>` : ''}
            </div>
            <div class="m6-match-actions">
              ${bookBtnHtml}
              <button type="button" class="m6-btn-secondary m6-btn-compact m6-match-view-search" data-alert-id="${esc(al.id)}" data-match-idx="${idx}">
                🔍 ${he ? 'צפייה בחיפוש' : 'View in Search'}
              </button>
              ${saveFavBtnHtml}
            </div>
          </div>
        `;
      })
      .join('');

    return `
      <div class="m6-match-inbox" data-match-inbox="${esc(al.id)}">
        <div class="m6-match-inbox-head">
          <span>🎉 ${he ? `התאמות חיות במלאי אל על (${al.live_matches_count || matches.length})` : `Live EL AL Matches (${al.live_matches_count || matches.length})`}</span>
        </div>
        ${rowsHtml}
      </div>
    `;
  }

  function renderHuntCardHtml(al) {
    const he = isHe();
    const status = String(al.status || 'ACTIVE').toUpperCase();
    const matchCount = Number(al.live_matches_count || (Array.isArray(al.live_matches) ? al.live_matches.length : 0));
    const isHighlighted = m6State.highlightAlertId && m6State.highlightAlertId === al.id;
    const isChecking = m6State.checkingAlertIds.has(al.id);
    const isMarkingSeen = m6State.markingSeenAlertIds.has(al.id);
    const isTogglingStatus = m6State.togglingAlertIds.has(al.id);
    const isConfirmingDel = m6State.confirmDeleteAlertId === al.id;

    const statusBadgeText =
      status === 'TRIGGERED'
        ? (he ? `🎉 נמצאו ${matchCount} אפשרויות` : `🎉 ${matchCount} Matches Found`)
        : status === 'ACTIVE'
          ? (he ? '● עוקב' : '● Tracking')
          : status === 'PAUSED'
            ? (he ? '⏸ מושהה' : '⏸ Paused')
            : (he ? '⌛ החלון חלף' : '⌛ Window Expired');

    const destNames = (Array.isArray(al.destination_iatas) ? al.destination_iatas : [])
      .map((c) => resolveDestDisplay(c).name)
      .join(', ');
    const alHolidayText = resolveHolidayDisplayLabel(al.holiday_code, al.holiday_label_he, he);
    const alShowYear = Boolean(al.target_year && String(al.holiday_code || '').toUpperCase() !== 'BEST_YEAR_MAXIMIZER');
    const isSingleDayWindow = Boolean(
      al.window_start_date &&
      al.window_end_date &&
      String(al.window_start_date).slice(0, 10) === String(al.window_end_date).slice(0, 10)
    );
    const windowDateHtml = isSingleDayWindow
      ? `<span class="m6-num" dir="ltr">${esc(formatShortDate(al.window_start_date))}</span>`
      : `<span class="m6-num" dir="ltr">${esc(formatShortDate(al.window_start_date))}–${esc(formatShortDate(al.window_end_date))}</span>`;
    const windowChip =
      al.date_selection_mode === 'HOLIDAY_DIRECT_INTENT' && alHolidayText
        ? `${esc(alHolidayText)}${alShowYear ? ` ${esc(al.target_year)}` : ''} · ${windowDateHtml}`
        : windowDateHtml;
    const matchDirU = String(al.match_direction || 'BOTH_DIRECTIONS').trim().toUpperCase();
    const isDirectionalOneWay = matchDirU === 'OUTBOUND_ONLY' || matchDirU === 'INBOUND_ONLY';
    const minN = Number(al.min_trip_nights || 4);
    const maxN = Number(al.max_trip_nights || 10);
    const nightsTxt =
      minN === 1 && maxN === 1
        ? (he ? 'לילה אחד' : '1 night')
        : minN === maxN
          ? `${minN} ${he ? 'לילות' : 'nights'}`
          : `${minN}–${maxN} ${he ? 'לילות' : 'nights'}`;
    const cabinsTxt = (Array.isArray(al.preferred_cabins) ? al.preferred_cabins : ['ECONOMY']).map(formatCabinLabel).join(', ');
    const channelTxt = al.notify_email ? (he ? '✉️ מייל + אתר' : '✉️ Email + In-App') : (he ? '📱 באתר בלבד' : '📱 In-App only');
    const checkedLabelHtml = al.last_checked_at
      ? (he
          ? `נבדק לאחרונה: <span class="m6-num" dir="ltr">${esc(formatTimestampLocal(al.last_checked_at))}</span>`
          : `Last checked: <span class="m6-num" dir="ltr">${esc(formatTimestampLocal(al.last_checked_at))}</span>`)
      : (he ? 'טרם נבדק' : 'Not checked yet');

    const title = al.alert_name || destNames || (he ? 'התראת מושבי בונוס' : 'Bonus-Seat Alert');

    let bodyHtml = '';
    if (status === 'TRIGGERED' && Array.isArray(al.live_matches) && al.live_matches.length > 0) {
      bodyHtml = renderMatchInboxHtml(al);
    } else if (status === 'ACTIVE') {
      bodyHtml = `
        <div class="m6-hunt-quiet-status">
          <span>${
            he
              ? `נבדק מול המלאי החי (${al.last_checked_at ? esc(formatTimestampLocal(al.last_checked_at)) : 'עכשיו'}) — טרם נפתחו מושבים תואמים. נבדוק שוב אוטומטית בסנכרון הבא.`
              : `Checked against live inventory (${al.last_checked_at ? esc(formatTimestampLocal(al.last_checked_at)) : 'just now'}) — no matching seats yet. We will check automatically on the next sync.`
          }</span>
          <button type="button" class="m6-inline-link-btn m6-edit-alert" data-alert-id="${esc(al.id)}">✏️ ${he ? 'הרחבת קריטריונים' : 'Broaden criteria'}</button>
        </div>
      `;
    } else if (status === 'EXPIRED') {
      bodyHtml = `
        <div class="m6-hunt-quiet-status">
          <span>${he ? 'חלון התאריכים של התראה זו חלף. עדכנו לתאריכים עתידיים או מחקו.' : 'This alert window has passed. Update dates or delete.'}</span>
        </div>
      `;
    }

    const confirmBarHtml = isConfirmingDel
      ? `
        <div class="m6-inline-confirm-bar" role="alertdialog" aria-label="${he ? 'אישור מחיקת התראה' : 'Confirm alert deletion'}">
          <span>${he ? `למחוק לצמיתות את ההתראה "${esc(title)}"?` : `Permanently delete alert "${esc(title)}"?`}</span>
          <div class="m6-inline-confirm-btns">
            <button type="button" class="m6-btn-danger-solid m6-confirm-del-alert" data-alert-id="${esc(al.id)}">${he ? 'כן, מחק' : 'Yes, delete'}</button>
            <button type="button" class="m6-btn-secondary m6-cancel-del-alert" data-alert-id="${esc(al.id)}">${he ? 'ביטול' : 'Cancel'}</button>
          </div>
        </div>
      `
      : '';

    const canCheck = status === 'ACTIVE' || status === 'TRIGGERED';
    const canTogglePause = status === 'ACTIVE' || status === 'TRIGGERED' || status === 'PAUSED';
    const nextStatus = status === 'PAUSED' ? 'ACTIVE' : 'PAUSED';
    const pauseBtnLabel = status === 'PAUSED' ? (he ? '▶ הפעלה מחדש' : '▶ Resume') : (he ? '⏸ השהיה' : '⏸ Pause');
    const editBtnLabel = status === 'EXPIRED' ? (he ? '✏️ עדכון תאריכים' : '✏️ Update Dates') : (he ? '✏️ עריכה' : '✏️ Edit');

    return `
      <article class="m6-hunt-card status-${esc(status)} ${isHighlighted ? 'is-highlighted' : ''}" data-alert-id="${esc(al.id)}" data-alert-status="${esc(status)}">
        <div class="m6-hunt-header">
          <h3 class="m6-hunt-title">${esc(title)}</h3>
          <div class="m6-hunt-badges">
            ${al.has_unseen_matches ? `<span class="m6-badge-new">${he ? 'חדש' : 'New'}</span>` : ''}
            <span class="m6-status-pill status-${esc(status)}">${esc(statusBadgeText)}</span>
          </div>
        </div>

        <div class="m6-hunt-criteria">
          <span class="m6-crit-chip">📍 ${esc(destNames)}</span>
          <span class="m6-crit-chip">📅 ${windowChip}${isDirectionalOneWay ? '' : ` (${esc(nightsTxt)})`}</span>
          <span class="m6-crit-chip">💺 ${esc(al.required_seats || 2)} ${he ? 'מושבים' : 'seats'}</span>
          <span class="m6-crit-chip">✈️ ${esc(cabinsTxt)}</span>
          <span class="m6-crit-chip">${esc(formatDirectionLabel(al.match_direction))}</span>
          <span class="m6-crit-chip">${esc(channelTxt)}</span>
        </div>

        ${bodyHtml}

        <div class="m6-hunt-footer">
          <div class="m6-hunt-footer-actions">
            ${
              al.has_unseen_matches
                ? `<button type="button" class="m6-btn-secondary m6-mark-seen-alert" data-alert-id="${esc(al.id)}" ${isMarkingSeen ? 'disabled aria-busy="true"' : ''}>✓ ${he ? 'סמן כנקרא' : 'Mark as seen'}</button>`
                : ''
            }
            ${
              canCheck
                ? `<button type="button" class="m6-btn-secondary m6-check-single-alert ${isChecking ? 'is-spinning' : ''}" data-alert-id="${esc(al.id)}" ${isChecking ? 'disabled' : ''}>
                     <span class="m6-spin-icon" aria-hidden="true">↻</span>
                     <span>${isChecking ? (he ? 'בודק...' : 'Checking...') : (he ? 'בדוק עכשיו' : 'Check Now')}</span>
                   </button>`
                : ''
            }
            <button type="button" class="m6-btn-secondary m6-edit-alert" data-alert-id="${esc(al.id)}">${esc(editBtnLabel)}</button>
            ${
              canTogglePause
                ? `<button type="button" class="m6-btn-secondary m6-toggle-alert-status" data-alert-id="${esc(al.id)}" data-next-status="${nextStatus}" ${isTogglingStatus ? 'disabled aria-busy="true"' : ''}>${esc(pauseBtnLabel)}</button>`
                : ''
            }
            <button type="button" class="m6-btn-secondary m6-btn-danger m6-request-del-alert" data-alert-id="${esc(al.id)}">🗑 ${he ? 'מחיקה' : 'Delete'}</button>
          </div>
          <span class="m6-hunt-checked-meta">${checkedLabelHtml}</span>
        </div>

        ${confirmBarHtml}
      </article>
    `;
  }

  function isHuntFormVisible() {
    return Boolean(
      m6State.huntFormOpen || (m6State.alerts.length === 0 && !m6State.huntFormDismissed)
    );
  }

  function renderHunterSectionHtml(isAuthed) {
    const he = isHe();
    const onboardingLead = he
      ? 'בחרו יעדים וחופשה — נבדוק בכל סנכרון של אל על ונתריע כאן (ובמייל) כשייפתחו מושבי בונוס.'
      : 'Pick destinations and dates — we check every EL AL sync and alert you here (and optionally by email) when award seats open.';

    if (!isAuthed) {
      return `
        <p class="m6-workspace-lead">${esc(onboardingLead)}</p>
        <section class="m6-empty-card" id="m6-hunter-guest-state">
          <div class="m6-empty-icon" aria-hidden="true">🎯</div>
          <h2 class="m6-empty-title">${he ? 'הפעילו מעקב אוטומטי על מושבי בונוס עם חשבון ה-Google שלכם' : 'Track EL AL award seats with your Google account'}</h2>
          <p class="m6-empty-body">${
            he
              ? 'מערכת ההתראות על מושבי בונוס שומרת את רשימת המעקב האישית שלך, סורקת אוטומטית כל סנכרון של אל על ומציגה התאמות חיות כאן באתר (ובמייל אם תרצו).'
              : 'Bonus Seat Alerts saves your personal watchlists, scans every EL AL sync automatically, and surfaces live matches right here (and optionally by email).'
          }</p>
          <div class="m6-empty-actions">
            <button type="button" class="m6-btn-primary" id="m6-hunter-signin-btn">${he ? 'התחברות עם Google להפעלת התראות על מושבי בונוס' : 'Sign in with Google for Bonus Seat Alerts'}</button>
          </div>
        </section>
      `;
    }

    const b = bridge();
    if (b && typeof b.clearProposalRegistryPrefix === 'function') {
      b.clearProposalRegistryPrefix('hunt:');
    }

    const showForm = isHuntFormVisible();
    const templatesHtml = m6State.alerts.length === 0 ? renderQuickTemplatesHtml() : '';
    const formHtml = showForm ? renderHuntFormHtml() : '';
    const listHtml = m6State.alerts.length
      ? `<div class="m6-hunt-list" id="m6-hunt-list">${m6State.alerts.map(renderHuntCardHtml).join('')}</div>`
      : (!showForm
          ? `<div class="m6-empty-card" id="m6-hunt-empty-collapsed">
               <p class="m6-empty-body">${he ? 'אין עדיין התראות פעילות. לחצו על "+ התראה חדשה" או בחרו תבנית מהירה למעלה.' : 'No active alerts yet. Click "+ New Alert" or pick a quick template above.'}</p>
             </div>`
          : '');

    return `
      <p class="m6-workspace-lead">${esc(onboardingLead)}</p>
      ${renderSyncPulseStripHtml()}
      ${templatesHtml}
      ${formHtml}
      ${listHtml}
    `;
  }

  function renderWorkspaceView() {
    const viewEl = document.getElementById('m6-dedicated-view');
    if (!viewEl) return;
    const activeTab = m6State.dedicatedView === 'hunter' ? 'hunter' : 'favorites';
    const b = bridge();
    const st = b && b.getState ? b.getState() : {};
    const isAuthed = Boolean(st.auth && st.auth.authenticated);

    document.body.classList.add('m6-dedicated-active');
    viewEl.removeAttribute('hidden');
    syncNavActiveStates();

    const bodyHtml =
      activeTab === 'favorites'
        ? renderFavoritesSectionHtml(isAuthed)
        : renderHunterSectionHtml(isAuthed);

    viewEl.innerHTML = `
      <div class="m6-workspace-shell" id="m6-workspace-shell" data-workspace-tab="${activeTab}">
        ${renderWorkspaceTopbarHtml(activeTab)}
        ${bodyHtml}
      </div>
    `;

    bindWorkspaceEvents(viewEl);

    if (activeTab === 'hunter' && m6State.highlightAlertId && !m6State.huntFormOpen) {
      const targetCard = viewEl.querySelector(`.m6-hunt-card[data-alert-id="${CSS.escape(m6State.highlightAlertId)}"]`);
      if (targetCard && typeof targetCard.scrollIntoView === 'function') {
        setTimeout(() => {
          if (!m6State.huntFormOpen && targetCard.isConnected) {
            targetCard.scrollIntoView({ behavior: 'smooth', block: 'center' });
          }
        }, 60);
      }
    }
  }

  function collectFormDraftFromDom(viewEl) {
    const draft = Object.assign({}, m6State.huntFormDraft || buildDefaultHuntDraft());
    const holSel = viewEl.querySelector('#m6-hunt-holiday');
    if (holSel) {
      draft.holiday_code = holSel.value;
      const opt = holSel.selectedOptions && holSel.selectedOptions[0];
      if (opt && opt.dataset && opt.dataset.year) {
        draft.target_year = Number(opt.dataset.year);
      }
    }
    const startEl = viewEl.querySelector('#m6-hunt-start');
    if (startEl) draft.window_start_date = startEl.value;
    const endEl = viewEl.querySelector('#m6-hunt-end');
    if (endEl) draft.window_end_date = endEl.value;
    const seatsEl = viewEl.querySelector('#m6-hunt-seats');
    if (seatsEl) draft.required_seats = Math.max(1, Math.min(8, Number(seatsEl.value || 2)));
    const notifyEl = viewEl.querySelector('#m6-hunt-notify-email');
    if (notifyEl) draft.notify_email = Boolean(notifyEl.checked);
    const nameEl = viewEl.querySelector('#m6-hunt-name');
    if (nameEl) draft.alert_name = nameEl.value;
    const minNEl = viewEl.querySelector('#m6-hunt-min-nights');
    if (minNEl) draft.min_trip_nights = Math.max(1, Number(minNEl.value || 4));
    const maxNEl = viewEl.querySelector('#m6-hunt-max-nights');
    if (maxNEl) draft.max_trip_nights = Math.max(1, Number(maxNEl.value || 10));
    const maxPtsEl = viewEl.querySelector('#m6-hunt-max-points');
    if (maxPtsEl) draft.max_points_per_ticket = maxPtsEl.value;
    const splitEl = viewEl.querySelector('#m6-hunt-split-cabin');
    if (splitEl) draft.allow_split_cabin = Boolean(splitEl.checked);
    const shabEl = viewEl.querySelector('#m6-hunt-shabbat');
    if (shabEl) draft.avoid_shabbat_and_yom_kippur = Boolean(shabEl.checked);
    const sunEl = viewEl.querySelector('#m6-hunt-sundor');
    if (sunEl) draft.include_sundor_flights = Boolean(sunEl.checked);
    m6State.huntFormDraft = draft;
    return draft;
  }

  function bindWorkspaceEvents(viewEl) {
    const he = isHe();
    const b = bridge();

    const backBtn = viewEl.querySelector('#m6-btn-back-to-search');
    if (backBtn) backBtn.addEventListener('click', () => closeDedicatedWorkspace());
    const favEmptyBack = viewEl.querySelector('#m6-fav-empty-back');
    if (favEmptyBack) favEmptyBack.addEventListener('click', () => closeDedicatedWorkspace());

    viewEl.querySelectorAll('[data-ws-tab]').forEach((tabBtn) => {
      tabBtn.addEventListener('click', () => {
        const nextTab = tabBtn.getAttribute('data-ws-tab');
        if (nextTab === 'favorites') openFavoritesView();
        else if (nextTab === 'hunter') openHunterView();
      });
    });

    const favSignIn = viewEl.querySelector('#m6-fav-signin-btn');
    if (favSignIn) {
      favSignIn.addEventListener('click', () => startOAuthWithIntent({ type: 'OPEN_FAVORITES', payload: {} }));
    }
    const huntSignIn = viewEl.querySelector('#m6-hunter-signin-btn');
    if (huntSignIn) {
      huntSignIn.addEventListener('click', () => startOAuthWithIntent({ type: 'OPEN_HUNTER', payload: {} }));
    }

    // Favorites actions
    const refreshFavBtn = viewEl.querySelector('#m6-btn-refresh-favorites');
    if (refreshFavBtn) {
      refreshFavBtn.addEventListener('click', async () => {
        if (
          m6State.favoritesLoading ||
          (refreshFavBtn.dataset && refreshFavBtn.dataset.busy === '1')
        ) {
          return;
        }
        if (refreshFavBtn.dataset) refreshFavBtn.dataset.busy = '1';
        refreshFavBtn.disabled = true;
        refreshFavBtn.setAttribute('aria-busy', 'true');
        try {
          const refreshed = await refreshFavoritesOnly();
          if (refreshed) {
            showToast(he ? 'זמינות המועדפים עודכנה מול המלאי החי.' : 'Favorites refreshed against live inventory.');
          }
        } finally {
          if (refreshFavBtn.dataset) delete refreshFavBtn.dataset.busy;
          refreshFavBtn.disabled = false;
          refreshFavBtn.removeAttribute('aria-busy');
        }
      });
    }

    viewEl.querySelectorAll('.m6-note-input').forEach((inp) => {
      inp.addEventListener('change', async () => {
        const id = inp.getAttribute('data-fav-id');
        try {
          const updated = await apiReq('PATCH', `/api/v1/favorites/${encodeURIComponent(id)}`, { user_note: inp.value });
          const idx = m6State.favorites.findIndex((f) => f.id === id);
          if (idx >= 0 && updated && updated.id) {
            m6State.favorites[idx] = updated;
          }
          showToast(he ? 'ההערה האישית נשמרה.' : 'Personal note saved.');
        } catch (err) {
          showToast(err.message || (he ? 'שמירת ההערה נכשלה' : 'Could not save note'), true);
        }
      });
    });

    viewEl.querySelectorAll('.m6-del-fav').forEach((btn) => {
      btn.addEventListener('click', async () => {
        const id = btn.getAttribute('data-fav-id');
        if (
          !id ||
          m6State.deletingFavoriteIds.has(id) ||
          (btn.dataset && btn.dataset.busy === '1')
        ) {
          return;
        }
        m6State.deletingFavoriteIds.add(id);
        if (btn.dataset) btn.dataset.busy = '1';
        btn.disabled = true;
        btn.setAttribute('aria-busy', 'true');
        try {
          await apiReq('DELETE', `/api/v1/favorites/${encodeURIComponent(id)}`);
          await refreshAccountShortlistAndAlerts();
          showToast(he ? 'ההצעה הוסרה מהמועדפים.' : 'Removed from favorites.');
        } catch (err) {
          showToast(err.message || (he ? 'שגיאה בהסרת המועדף' : 'Could not remove favorite'), true);
        } finally {
          m6State.deletingFavoriteIds.delete(id);
          if (btn.dataset) delete btn.dataset.busy;
          btn.disabled = false;
          btn.removeAttribute('aria-busy');
        }
      });
    });

    viewEl.querySelectorAll('.m6-fav-to-hunter-btn').forEach((btn) => {
      btn.addEventListener('click', () => {
        const id = btn.getAttribute('data-fav-id');
        const item = m6State.favorites.find((f) => f.id === id);
        if (!item) return;
        const status = String(item.live_availability_status || '').toUpperCase();
        const destCode = normalizeDestCodeForCatalog(item.destination_iata);
        const cabins = item.primary_cabin ? [String(item.primary_cabin).toUpperCase()] : ['ECONOMY'];
        const seats = Math.max(1, Math.min(8, Number(item.seated_passengers_count || 2)));
        let prefill;
        if (status === 'DATE_PASSED') {
          // Edge Case #9: NEVER pass past dates! Open future holiday selector instead.
          prefill = {
            destination_iatas: destCode ? [destCode] : [],
            date_selection_mode: 'HOLIDAY_DIRECT_INTENT',
            required_seats: seats,
            preferred_cabins: cabins
          };
        } else {
          const today = getTodayIso();
          const depDate = String(item.departure_date || '').slice(0, 10);
          const retDate = String(item.return_date || '').slice(0, 10);
          const covU = String(item.bonus_direction_coverage || '').trim().toUpperCase();
          const isOwItem = Boolean(item.is_one_way || Boolean(depDate) !== Boolean(retDate));
          const isInboundOwItem =
            isOwItem &&
            (String(item.one_way_direction || '').trim().toUpperCase() === 'INBOUND' ||
              covU === 'INBOUND_ONLY' ||
              (!depDate && Boolean(retDate)));
          if (isOwItem) {
            const anchor = depDate || retDate || addDaysIso(today, 21);
            const winStart = maxIsoDate(today, addDaysIso(anchor, -3));
            const winEnd = maxIsoDate(winStart, addDaysIso(anchor, 3));
            prefill = {
              destination_iatas: destCode ? [destCode] : [],
              date_selection_mode: 'SPECIFIC_DATES',
              window_start_date: winStart,
              window_end_date: winEnd,
              min_trip_nights: 1,
              max_trip_nights: 14,
              match_direction: isInboundOwItem ? 'INBOUND_ONLY' : 'OUTBOUND_ONLY',
              required_seats: seats,
              preferred_cabins: cabins
            };
          } else {
            const depMinus = addDaysIso(item.departure_date, -3);
            const winStart = depMinus >= today ? depMinus : today;
            const retPlus = addDaysIso(item.return_date, 3);
            const winEnd = retPlus >= winStart ? retPlus : addDaysIso(winStart, 7);
            const nights = Math.max(1, Number(item.trip_nights || 5));
            prefill = {
              destination_iatas: destCode ? [destCode] : [],
              date_selection_mode: 'SPECIFIC_DATES',
              window_start_date: winStart,
              window_end_date: winEnd,
              min_trip_nights: Math.max(1, nights - 1),
              max_trip_nights: Math.min(45, nights + 1),
              required_seats: seats,
              preferred_cabins: cabins
            };
          }
        }
        openHunterView({ prefill });
      });
    });

    // Hunter Topbar & Sync Pulse Strip
    const toggleNewBtn = viewEl.querySelector('#m6-btn-toggle-new-hunt');
    if (toggleNewBtn) {
      toggleNewBtn.addEventListener('click', () => {
        if (isHuntFormVisible() && !m6State.editingAlertId) {
          m6State.huntFormOpen = false;
          m6State.huntFormDismissed = true;
        } else {
          m6State.editingAlertId = null;
          m6State.highlightAlertId = null;
          m6State.huntFormError = null;
          m6State.huntFormErrorField = null;
          m6State.huntFormDraft = buildDefaultHuntDraft();
          m6State.huntFormOpen = true;
          m6State.huntFormDismissed = false;
        }
        renderWorkspaceView();
      });
    }

    const checkAllBtn = viewEl.querySelector('#m6-btn-check-all-alerts');
    if (checkAllBtn) {
      checkAllBtn.addEventListener('click', async () => {
        if (m6State.checkingAllAlerts) return;
        m6State.checkingAllAlerts = true;
        renderWorkspaceView();
        try {
          const res = await apiReq('POST', '/api/v1/alerts/check', {});
          applyAlertsPayload(res);
          updateNavBadges();
          showToast(he ? 'הבדיקה הושלמה מול סנכרון אל על האחרון.' : 'Checked all active alerts against latest EL AL sync.');
        } catch (err) {
          showToast(err.message || (he ? 'הבדיקה נכשלה' : 'Check failed'), true);
        } finally {
          m6State.checkingAllAlerts = false;
          renderWorkspaceView();
        }
      });
    }

    const toggleEmailChan = viewEl.querySelector('#m6-toggle-email-channel');
    if (toggleEmailChan) {
      toggleEmailChan.addEventListener('click', async () => {
        if (
          m6State.togglingEmailChannel ||
          (toggleEmailChan.dataset && toggleEmailChan.dataset.busy === '1')
        ) {
          return;
        }
        m6State.togglingEmailChannel = true;
        if (toggleEmailChan.dataset) toggleEmailChan.dataset.busy = '1';
        toggleEmailChan.disabled = true;
        toggleEmailChan.setAttribute('aria-busy', 'true');
        const nextVal = !m6State.alertsMeta.notificationsEnabled;
        try {
          await apiReq('PUT', '/api/v1/auth/notifications', {
            notifications_enabled: nextVal,
            notification_preferences: {
              award_seat_alerts: nextVal,
              holiday_reminders: nextVal,
              preferred_locale: he ? 'he' : 'en'
            }
          });
          m6State.alertsMeta.notificationsEnabled = nextVal;
          const st = b && b.getState ? b.getState() : null;
          if (st) st.notificationsOptIn = nextVal;
          const mainOpt = document.getElementById('input-notifications-opt-in');
          if (mainOpt) mainOpt.checked = nextVal;
          showToast(
            nextVal
              ? (he ? 'התראות המייל על מושבי בונוס הופעלו.' : 'Email alerts enabled.')
              : (he ? 'התראות המייל כובו (המעקב בתוך האתר ממשיך לפעול).' : 'Email alerts disabled (in-app tracking stays active).')
          );
        } catch (err) {
          showToast(err.message || (he ? 'עדכון המייל נכשל' : 'Failed to update email preference'), true);
        } finally {
          m6State.togglingEmailChannel = false;
          if (toggleEmailChan.dataset) delete toggleEmailChan.dataset.busy;
          toggleEmailChan.disabled = false;
          toggleEmailChan.removeAttribute('aria-busy');
          if (m6State.dedicatedView === 'hunter') renderWorkspaceView();
        }
      });
    }

    // Quick Templates
    viewEl.querySelectorAll('[data-hunt-template]').forEach((tplBtn) => {
      tplBtn.addEventListener('click', () => {
        try {
          const prefill = JSON.parse(tplBtn.getAttribute('data-template-json') || '{}');
          m6State.editingAlertId = null;
          m6State.huntFormDraft = buildDefaultHuntDraft(prefill);
          m6State.huntFormOpen = true;
          m6State.huntFormDismissed = false;
          m6State.huntFormError = null;
          m6State.huntFormErrorField = null;
          renderWorkspaceView();
        } catch (_e) {
          // ignore
        }
      });
    });

    // Hunt Create / Edit Form Bindings
    const formEl = viewEl.querySelector('#m6-hunt-form');
    if (formEl) {
      const cancelBtn = formEl.querySelector('#m6-hunt-form-cancel');
      if (cancelBtn) {
        cancelBtn.addEventListener('click', () => {
          m6State.huntFormOpen = false;
          m6State.huntFormDismissed = true;
          m6State.editingAlertId = null;
          m6State.huntFormError = null;
          m6State.huntFormErrorField = null;
          m6State.huntDestDropdownOpen = false;
          renderWorkspaceView();
        });
      }

      const destFilter = formEl.querySelector('#m6-hunt-dest-filter');
      if (destFilter) {
        destFilter.addEventListener('focus', () => {
          if (!m6State.huntDestDropdownOpen) {
            collectFormDraftFromDom(viewEl);
            m6State.huntDestDropdownOpen = true;
            renderWorkspaceView();
            const inp = document.getElementById('m6-hunt-dest-filter');
            if (inp) {
              inp.focus();
              inp.setSelectionRange(inp.value.length, inp.value.length);
            }
          }
        });
        destFilter.addEventListener('input', () => {
          collectFormDraftFromDom(viewEl);
          m6State.huntDestFilter = destFilter.value;
          m6State.huntDestDropdownOpen = true;
          renderWorkspaceView();
          const inp = document.getElementById('m6-hunt-dest-filter');
          if (inp) {
            inp.focus();
            inp.setSelectionRange(inp.value.length, inp.value.length);
          }
        });
      }

      const destDone = formEl.querySelector('#m6-hunt-dest-done');
      if (destDone) {
        destDone.addEventListener('click', () => {
          collectFormDraftFromDom(viewEl);
          m6State.huntDestDropdownOpen = false;
          m6State.huntDestFilter = '';
          renderWorkspaceView();
        });
      }

      formEl.querySelectorAll('[data-hunt-toggle-dest]').forEach((btn) => {
        btn.addEventListener('click', () => {
          const draft = collectFormDraftFromDom(viewEl);
          const code = btn.getAttribute('data-hunt-toggle-dest');
          if (!code) return;
          if (draft.destination_iatas.includes(code)) {
            draft.destination_iatas = draft.destination_iatas.filter((c) => c !== code);
          } else if (draft.destination_iatas.length < 5) {
            draft.destination_iatas = draft.destination_iatas.concat([code]);
          }
          m6State.huntFormError = null;
          m6State.huntFormErrorField = null;
          renderWorkspaceView();
        });
      });

      formEl.querySelectorAll('[data-hunt-remove-dest]').forEach((btn) => {
        btn.addEventListener('click', () => {
          const draft = collectFormDraftFromDom(viewEl);
          const code = btn.getAttribute('data-hunt-remove-dest');
          draft.destination_iatas = draft.destination_iatas.filter((c) => c !== code);
          renderWorkspaceView();
        });
      });

      formEl.querySelectorAll('[data-date-mode]').forEach((btn) => {
        btn.addEventListener('click', () => {
          const draft = collectFormDraftFromDom(viewEl);
          draft.date_selection_mode = btn.getAttribute('data-date-mode');
          m6State.huntFormError = null;
          m6State.huntFormErrorField = null;
          renderWorkspaceView();
        });
      });

      const decBtn = formEl.querySelector('#m6-seats-dec');
      const incBtn = formEl.querySelector('#m6-seats-inc');
      const seatsInp = formEl.querySelector('#m6-hunt-seats');
      if (decBtn) {
        decBtn.addEventListener('click', () => {
          const draft = collectFormDraftFromDom(viewEl);
          draft.required_seats = Math.max(1, Number(draft.required_seats || 2) - 1);
          renderWorkspaceView();
        });
      }
      if (incBtn) {
        incBtn.addEventListener('click', () => {
          const draft = collectFormDraftFromDom(viewEl);
          draft.required_seats = Math.min(8, Number(draft.required_seats || 2) + 1);
          renderWorkspaceView();
        });
      }
      if (seatsInp) {
        seatsInp.addEventListener('change', () => {
          const draft = collectFormDraftFromDom(viewEl);
          draft.required_seats = Math.max(1, Math.min(8, Number(seatsInp.value || 2)));
          renderWorkspaceView();
        });
      }

      formEl.querySelectorAll('[data-hunt-cabin]').forEach((btn) => {
        btn.addEventListener('click', () => {
          const draft = collectFormDraftFromDom(viewEl);
          const code = btn.getAttribute('data-hunt-cabin');
          const cur = Array.isArray(draft.preferred_cabins) ? draft.preferred_cabins.slice() : ['ECONOMY'];
          if (cur.includes(code)) {
            if (cur.length <= 1) return; // Must keep at least 1 cabin
            draft.preferred_cabins = cur.filter((c) => c !== code);
          } else {
            draft.preferred_cabins = cur.concat([code]);
          }
          renderWorkspaceView();
        });
      });

      formEl.querySelectorAll('[data-hunt-dir]').forEach((btn) => {
        btn.addEventListener('click', () => {
          const draft = collectFormDraftFromDom(viewEl);
          draft.match_direction = btn.getAttribute('data-hunt-dir') || 'BOTH_DIRECTIONS';
          renderWorkspaceView();
        });
      });

      const notifyChk = formEl.querySelector('#m6-hunt-notify-email');
      if (notifyChk) {
        notifyChk.addEventListener('change', () => {
          const draft = collectFormDraftFromDom(viewEl);
          draft.notify_email = Boolean(notifyChk.checked);
          renderWorkspaceView();
        });
      }

      formEl.addEventListener('submit', async (ev) => {
        ev.preventDefault();
        const draft = collectFormDraftFromDom(viewEl);
        if (!draft.destination_iatas.length) {
          m6State.huntFormError = he ? 'נא לבחור לפחות יעד אחד למעקב.' : 'Please choose at least one destination.';
          m6State.huntFormErrorField = 'destinations';
          renderWorkspaceView();
          return;
        }
        if (draft.date_selection_mode === 'SPECIFIC_DATES') {
          const today = getTodayIso();
          if (!draft.window_start_date || !draft.window_end_date || draft.window_end_date < draft.window_start_date || draft.window_end_date < today) {
            m6State.huntFormError = he ? 'טווח התאריכים אינו תקין — תאריך הסיום חייב להיות עתידי ואחרי תאריך ההתחלה.' : 'Invalid date range — end date must be in the future and on/after start date.';
            m6State.huntFormErrorField = 'dates';
            renderWorkspaceView();
            return;
          }
        }

        const payload = {
          alert_name: String(draft.alert_name || '').trim(),
          origin_iata: 'TLV',
          destination_iatas: draft.destination_iatas,
          date_selection_mode: draft.date_selection_mode,
          min_trip_nights: Number(draft.min_trip_nights || 4),
          max_trip_nights: Math.max(Number(draft.min_trip_nights || 4), Number(draft.max_trip_nights || 10)),
          required_seats: Math.max(1, Math.min(8, Number(draft.required_seats || 2))),
          preferred_cabins: draft.preferred_cabins.length ? draft.preferred_cabins : ['ECONOMY'],
          match_direction: draft.match_direction || 'BOTH_DIRECTIONS',
          allow_split_cabin: Boolean(draft.allow_split_cabin),
          include_sundor_flights: Boolean(draft.include_sundor_flights),
          avoid_shabbat_and_yom_kippur: Boolean(draft.avoid_shabbat_and_yom_kippur),
          notify_email: Boolean(draft.notify_email),
          enable_notifications: Boolean(draft.notify_email && !m6State.alertsMeta.notificationsEnabled)
        };
        if (draft.date_selection_mode === 'HOLIDAY_DIRECT_INTENT') {
          payload.holiday_code = draft.holiday_code;
          payload.target_year = Number(draft.target_year || 2027);
        } else {
          payload.window_start_date = draft.window_start_date;
          payload.window_end_date = draft.window_end_date;
        }
        if (draft.max_points_per_ticket !== '' && draft.max_points_per_ticket != null) {
          const ptsVal = Number(draft.max_points_per_ticket);
          if (Number.isFinite(ptsVal) && ptsVal > 0) payload.max_points_per_ticket = Math.round(ptsVal);
        } else if (m6State.editingAlertId) {
          payload.max_points_per_ticket = null;
        }

        const submitBtn = formEl.querySelector('#m6-hunt-submit-btn');
        if (submitBtn) submitBtn.disabled = true;

        try {
          const isEditing = Boolean(m6State.editingAlertId);
          if (isEditing) {
            const editedAlert = m6State.alerts.find((a) => a && a.id === m6State.editingAlertId);
            if (editedAlert && String(editedAlert.status || '').toUpperCase() === 'EXPIRED') {
              payload.status = 'ACTIVE';
            }
          }
          const savedAlert = isEditing
            ? await apiReq('PATCH', `/api/v1/alerts/${encodeURIComponent(m6State.editingAlertId)}`, payload)
            : await apiReq('POST', '/api/v1/alerts', payload);

          if (payload.enable_notifications) {
            const st = b && b.getState ? b.getState() : null;
            if (st) st.notificationsOptIn = true;
            const mainOpt = document.getElementById('input-notifications-opt-in');
            if (mainOpt) mainOpt.checked = true;
          }

          m6State.huntFormOpen = false;
          m6State.editingAlertId = null;
          m6State.huntFormDraft = null;
          m6State.huntFormError = null;
          m6State.huntFormErrorField = null;
          m6State.huntDestDropdownOpen = false;
          m6State.highlightAlertId = savedAlert && savedAlert.id ? savedAlert.id : null;
          await refreshAccountShortlistAndAlerts();

          const matchedN = Number((savedAlert && savedAlert.live_matches_count) || 0);
          if (isEditing) {
            showToast(he ? 'השינויים נשמרו וההתראה נבדקה מחדש מול המלאי.' : 'Changes saved and alert re-checked.');
          } else if (matchedN > 0) {
            showToast(formatExistingMatchesAlertToast(matchedN, he, Boolean(savedAlert && savedAlert.notify_email)));
          } else {
            showToast(he ? 'ההתראה הופעלה ונבדקה מול המלאי — נעדכן בסנכרון הבא.' : 'Alert active and checked — we will alert you on the next sync.');
          }
          setTimeout(() => {
            m6State.highlightAlertId = null;
          }, 2600);
        } catch (err) {
          if (submitBtn) submitBtn.disabled = false;
          const code = (err && err.payload && (err.payload.error_code || err.payload.error)) || '';
          if (code === 'duplicate_alert') {
            m6State.huntFormOpen = false;
            m6State.editingAlertId = null;
            m6State.huntFormError = null;
            m6State.huntFormErrorField = null;
            m6State.highlightAlertId = err.payload.existing_alert_id || null;
            renderWorkspaceView();
            showToast(he ? 'התראה זהה כבר פעילה אצלך — סימנו אותה ברשימה.' : 'An identical alert is already active.');
            setTimeout(() => {
              m6State.highlightAlertId = null;
              document.querySelectorAll('.m6-hunt-card.is-highlighted').forEach((el) => el.classList.remove('is-highlighted'));
            }, 2600);
          } else if (code === 'notifications_opt_in_required') {
            openAlertConsentModal(payload, (savedAlert) => {
              m6State.huntFormOpen = false;
              m6State.editingAlertId = null;
              m6State.huntFormError = null;
              m6State.huntFormErrorField = null;
              m6State.highlightAlertId = savedAlert && savedAlert.id;
              renderWorkspaceView();
            });
          } else if (code === 'alert_limit_reached') {
            showToast(he ? 'הגעת למכסה של 15 התראות פעילות. השהו או מחקו התראה כדי להוסיף חדשה.' : 'Maximum 15 active alerts reached. Pause or delete one first.', true);
          } else if (code === 'email_not_verified') {
            m6State.huntFormError = err.message;
            m6State.huntFormErrorField = 'email';
            renderWorkspaceView();
          } else {
            m6State.huntFormError = err.message || (he ? 'שמירת ההתראה נכשלה' : 'Could not save alert');
            m6State.huntFormErrorField =
              code === 'invalid_destinations' ? 'destinations' : code === 'invalid_dates' ? 'dates' : null;
            renderWorkspaceView();
          }
        }
      });
    }

    // Hunt Card Actions (Check, Mark Seen, Edit, Pause/Resume, Inline Delete Confirm)
    viewEl.querySelectorAll('.m6-mark-seen-alert').forEach((btn) => {
      btn.addEventListener('click', async () => {
        const aid = btn.getAttribute('data-alert-id');
        if (
          !aid ||
          m6State.markingSeenAlertIds.has(aid) ||
          (btn.dataset && btn.dataset.busy === '1')
        ) {
          return;
        }
        m6State.markingSeenAlertIds.add(aid);
        if (btn.dataset) btn.dataset.busy = '1';
        btn.disabled = true;
        btn.setAttribute('aria-busy', 'true');
        try {
          const res = await apiReq('POST', `/api/v1/alerts/${encodeURIComponent(aid)}/mark-seen`, {});
          const target = m6State.alerts.find((a) => a.id === aid);
          if (target) target.has_unseen_matches = false;
          if (res && res.total_unseen_matches != null) {
            m6State.alertsMeta.totalUnseenMatches = Number(res.total_unseen_matches);
          }
          updateNavBadges();
          showToast(he ? 'סומן כנקרא — נמשיך לעדכן אם ייפתחו מושבים חדשים.' : 'Marked as seen.');
        } catch (err) {
          showToast(err.message || (he ? 'שגיאה בסימון כנקרא' : 'Error marking seen'), true);
        } finally {
          m6State.markingSeenAlertIds.delete(aid);
          if (btn.dataset) delete btn.dataset.busy;
          btn.disabled = false;
          btn.removeAttribute('aria-busy');
          if (m6State.dedicatedView === 'hunter') renderWorkspaceView();
        }
      });
    });

    viewEl.querySelectorAll('.m6-check-single-alert').forEach((btn) => {
      btn.addEventListener('click', async () => {
        const aid = btn.getAttribute('data-alert-id');
        if (!aid || m6State.checkingAlertIds.has(aid)) return;
        m6State.checkingAlertIds.add(aid);
        renderWorkspaceView();
        try {
          const res = await apiReq('POST', `/api/v1/alerts/${encodeURIComponent(aid)}/check`, {});
          if (res && res.alert) {
            const idx = m6State.alerts.findIndex((a) => a.id === aid);
            if (idx >= 0) m6State.alerts[idx] = res.alert;
          }
          await refreshAlertsOnly();
          showToast(he ? 'הבדיקה הושלמה מול סנכרון אל על האחרון.' : 'Alert checked against latest EL AL sync.');
        } catch (err) {
          showToast(err.message || (he ? 'הבדיקה נכשלה' : 'Check failed'), true);
        } finally {
          m6State.checkingAlertIds.delete(aid);
          if (m6State.dedicatedView === 'hunter') renderWorkspaceView();
        }
      });
    });

    viewEl.querySelectorAll('.m6-edit-alert').forEach((btn) => {
      btn.addEventListener('click', () => {
        const aid = btn.getAttribute('data-alert-id');
        const al = m6State.alerts.find((a) => a.id === aid);
        if (!al) return;
        m6State.editingAlertId = al.id;
        m6State.huntFormOpen = true;
        m6State.huntFormError = null;
        m6State.huntFormErrorField = null;
        m6State.huntFormDraft = buildDefaultHuntDraft({
          alert_name: al.alert_name || '',
          destination_iatas: Array.isArray(al.destination_iatas) ? al.destination_iatas : [],
          date_selection_mode: al.date_selection_mode || 'SPECIFIC_DATES',
          holiday_code: al.holiday_code || 'PESACH',
          target_year: al.target_year || 2027,
          window_start_date: al.window_start_date,
          window_end_date: al.window_end_date,
          min_trip_nights: al.min_trip_nights || 4,
          max_trip_nights: al.max_trip_nights || 10,
          required_seats: al.required_seats || 2,
          preferred_cabins: Array.isArray(al.preferred_cabins) ? al.preferred_cabins : ['ECONOMY'],
          match_direction: al.match_direction || 'BOTH_DIRECTIONS',
          notify_email: Boolean(al.notify_email),
          allow_split_cabin: al.allow_split_cabin !== false,
          avoid_shabbat_and_yom_kippur: Boolean(al.avoid_shabbat_and_yom_kippur),
          include_sundor_flights: al.include_sundor_flights !== false,
          max_points_per_ticket: ''
        });
        renderWorkspaceView();
        const formTop = document.getElementById('m6-hunt-form');
        if (formTop && typeof formTop.scrollIntoView === 'function') {
          formTop.scrollIntoView({ behavior: 'smooth', block: 'start' });
        }
      });
    });

    viewEl.querySelectorAll('.m6-toggle-alert-status').forEach((btn) => {
      btn.addEventListener('click', async () => {
        const aid = btn.getAttribute('data-alert-id');
        const nextStatus = btn.getAttribute('data-next-status');
        if (
          !aid ||
          m6State.togglingAlertIds.has(aid) ||
          (btn.dataset && btn.dataset.busy === '1')
        ) {
          return;
        }
        m6State.togglingAlertIds.add(aid);
        if (btn.dataset) btn.dataset.busy = '1';
        btn.disabled = true;
        btn.setAttribute('aria-busy', 'true');
        try {
          await apiReq('PATCH', `/api/v1/alerts/${encodeURIComponent(aid)}`, { status: nextStatus });
          await refreshAccountShortlistAndAlerts();
          showToast(
            nextStatus === 'PAUSED'
              ? (he ? 'ההתראה הושהתה — ניתן להפעיל מחדש בכל עת.' : 'Alert paused.')
              : (he ? 'ההתראה הופעלה מחדש ונבדקה מול המלאי החי.' : 'Alert resumed and re-checked.')
          );
        } catch (err) {
          showToast(err.message || (he ? 'עדכון הסטטוס נכשל' : 'Failed to update status'), true);
        } finally {
          m6State.togglingAlertIds.delete(aid);
          if (btn.dataset) delete btn.dataset.busy;
          btn.disabled = false;
          btn.removeAttribute('aria-busy');
          if (m6State.dedicatedView === 'hunter') renderWorkspaceView();
        }
      });
    });

    // Inline delete confirmation (NEVER instant delete, NEVER browser native confirm dialogs)
    viewEl.querySelectorAll('.m6-request-del-alert').forEach((btn) => {
      btn.addEventListener('click', () => {
        const aid = btn.getAttribute('data-alert-id');
        m6State.confirmDeleteAlertId = m6State.confirmDeleteAlertId === aid ? null : aid;
        renderWorkspaceView();
      });
    });

    viewEl.querySelectorAll('.m6-cancel-del-alert').forEach((btn) => {
      btn.addEventListener('click', () => {
        m6State.confirmDeleteAlertId = null;
        renderWorkspaceView();
      });
    });

    viewEl.querySelectorAll('.m6-confirm-del-alert').forEach((btn) => {
      btn.addEventListener('click', async () => {
        const aid = btn.getAttribute('data-alert-id');
        if (
          !aid ||
          m6State.deletingAlertIds.has(aid) ||
          (btn.dataset && btn.dataset.busy === '1')
        ) {
          return;
        }
        m6State.deletingAlertIds.add(aid);
        if (btn.dataset) btn.dataset.busy = '1';
        btn.disabled = true;
        btn.setAttribute('aria-busy', 'true');
        try {
          await apiReq('DELETE', `/api/v1/alerts/${encodeURIComponent(aid)}`);
          m6State.confirmDeleteAlertId = null;
          if (m6State.editingAlertId === aid) {
            m6State.editingAlertId = null;
            m6State.huntFormOpen = false;
          }
          await refreshAccountShortlistAndAlerts();
          showToast(he ? 'ההתראה נמחקה.' : 'Alert deleted.');
        } catch (err) {
          showToast(err.message || (he ? 'מחיקת ההתראה נכשלה' : 'Could not delete alert'), true);
        } finally {
          m6State.deletingAlertIds.delete(aid);
          if (btn.dataset) delete btn.dataset.busy;
          btn.disabled = false;
          btn.removeAttribute('aria-busy');
        }
      });
    });

    // Live Match Inbox Actions
    viewEl.querySelectorAll('.m6-match-book-btn').forEach((btn) => {
      btn.addEventListener('click', () => {
        const key = btn.getAttribute('data-match-key');
        if (key && b && typeof b.openBookingGuide === 'function') {
          closeOverlay();
          b.openBookingGuide(key, { opener: btn });
        }
      });
    });

    viewEl.querySelectorAll('.m6-match-direct-book-link').forEach((linkEl) => {
      const fireDirectBeacon = () => {
        const aid = linkEl.getAttribute('data-alert-id') || '';
        const dest = linkEl.getAttribute('data-dest') || '';
        const fDate = linkEl.getAttribute('data-flight-date') || '';
        const tgt = linkEl.getAttribute('data-target') || 'ELAL_BOOKING';
        recordOutboundBookingBeacon(
          {
            id: aid ? `hunter-${aid}` : 'hunter-direct',
            flight_date: fDate || undefined,
            itinerary: {
              destination_iata: dest || undefined,
              departure_date: fDate || undefined,
              bonus_direction_coverage: 'ONE_WAY'
            },
            _fvpAnalyticsSource: 'hunter_alert',
            _fvpAlertId: aid || null
          },
          tgt,
          'hunter_direct_oneway',
          {
            source: 'hunter_alert',
            alert_id: aid || null
          }
        );
      };
      linkEl.addEventListener('click', fireDirectBeacon);
      linkEl.addEventListener('auxclick', (ev) => {
        if (ev && ev.button === 1) {
          fireDirectBeacon();
        }
      });
    });

    viewEl.querySelectorAll('.m6-match-view-search').forEach((btn) => {
      btn.addEventListener('click', () => {
        const aid = btn.getAttribute('data-alert-id');
        const mIdx = Number(btn.getAttribute('data-match-idx'));
        const al = m6State.alerts.find((a) => a.id === aid);
        const match = al && Array.isArray(al.live_matches) ? al.live_matches[mIdx] : null;
        if (!match || !b || typeof b.applySearchFromHuntOrMatch !== 'function') return;
        const destCode = normalizeDestCodeForCatalog(match.destination_iata);
        saveHunterSearchHandoff(aid, destCode || match.destination_iata || '', getActiveAlertEntrySource(aid));
        const mDep = String(match.departure_date || '').slice(0, 10);
        const mRet = String(match.return_date || '').slice(0, 10);
        const dirU = String(al.match_direction || '').trim().toUpperCase();
        const isOwMatch =
          dirU === 'OUTBOUND_ONLY' ||
          dirU === 'INBOUND_ONLY' ||
          (Boolean(mDep) !== Boolean(mRet));
        if (isOwMatch) {
          const owDir =
            dirU === 'OUTBOUND_ONLY' || dirU === 'INBOUND_ONLY'
              ? dirU
              : (mDep ? 'OUTBOUND_ONLY' : 'INBOUND_ONLY');
          const exactDate =
            owDir === 'INBOUND_ONLY'
              ? (mRet || mDep || String(al.window_end_date || al.window_start_date || '').slice(0, 10))
              : (mDep || mRet || String(al.window_start_date || al.window_end_date || '').slice(0, 10));
          b.applySearchFromHuntOrMatch({
            destination_iatas: destCode ? [destCode] : al.destination_iatas,
            date_selection_mode: 'SPECIFIC_DATES',
            match_direction: owDir,
            departure_date: exactDate,
            return_date: exactDate,
            from_hunter_alert_id: aid,
            preferred_cabins:
              Array.isArray(al.preferred_cabins) && al.preferred_cabins.length
                ? al.preferred_cabins.slice()
                : null
          });
          return;
        }
        const today = getTodayIso();
        let searchDep = mDep || String(al.window_start_date || '').slice(0, 10);
        let searchRet = mRet || String(al.window_end_date || '').slice(0, 10);
        if (!mDep && mRet) {
          searchDep = clampInboundSearchStart(mRet, today);
          searchRet = mRet;
        } else if (mDep && !mRet) {
          searchDep = mDep;
          searchRet = addDaysIso(mDep, 5);
        } else if (searchDep && searchRet && searchRet <= searchDep) {
          if (dirU === 'INBOUND_ONLY') {
            searchDep = clampInboundSearchStart(searchRet, today);
          } else {
            searchRet = addDaysIso(searchDep, 5);
          }
        }
        if (searchDep && searchRet && searchRet <= searchDep) {
          searchRet = addDaysIso(searchDep, 1);
        }
        b.applySearchFromHuntOrMatch({
          destination_iatas: destCode ? [destCode] : al.destination_iatas,
          date_selection_mode: 'SPECIFIC_DATES',
          departure_date: searchDep,
          return_date: searchRet,
          min_trip_nights: match.trip_nights || al.min_trip_nights,
          max_trip_nights: match.trip_nights || al.max_trip_nights,
          flex_days: 2,
          from_hunter_alert_id: aid,
          preferred_cabins:
            Array.isArray(al.preferred_cabins) && al.preferred_cabins.length
              ? al.preferred_cabins.slice()
              : null
        });
      });
    });

    viewEl.querySelectorAll('.m6-match-save-fav').forEach((btn) => {
      btn.addEventListener('click', async () => {
        const aid = btn.getAttribute('data-alert-id');
        const mIdx = Number(btn.getAttribute('data-match-idx'));
        const al = m6State.alerts.find((a) => a.id === aid);
        const match = al && Array.isArray(al.live_matches) ? al.live_matches[mIdx] : null;
        if (!match || !match.proposal) return;
        try {
          btn.disabled = true;
          await apiReq('POST', '/api/v1/favorites', {
            proposal_snapshot: attachFilteredCabinsToSnapshot(match.proposal, al && al.preferred_cabins),
            user_note: '',
            source_proposal_id: match.proposal.id || null
          });
          await refreshAccountShortlistAndAlerts();
          showToast(he ? '♥ ההתאמה נשמרה למועדפים!' : '♥ Match saved to favorites!');
        } catch (err) {
          btn.disabled = false;
          showToast(err.message || (he ? 'השמירה למועדפים נכשלה' : 'Could not save to favorites'), true);
        }
      });
    });
  }

  // ------------------------------------------------------------------------
  // 7. Surface 1: Private Admin Analytics Console (`/admin/analytics`)
  //    PRESERVED INTACT INCLUDING M1 ERROR CARD
  // ------------------------------------------------------------------------
  function getDefaultLocalDateTimeInput() {
    const now = new Date();
    const pad = (n) => String(n).padStart(2, '0');
    return `${now.getFullYear()}-${pad(now.getMonth() + 1)}-${pad(now.getDate())}T${pad(now.getHours())}:${pad(now.getMinutes())}`;
  }

  function convertLocalDateTimeToUtcIso(localStr) {
    const raw = String(localStr || '').trim();
    if (!raw) return null;
    const dt = new Date(raw);
    if (Number.isNaN(dt.getTime())) return null;
    return dt.toISOString().replace(/\.\d{3}Z$/, 'Z');
  }

  async function ensureCsrfTokenForAdmin() {
    const b = bridge();
    const st = b && b.getState ? b.getState() : null;
    if (st && st.auth && st.auth.csrfToken) {
      return st.auth.csrfToken;
    }
    try {
      const sess = await apiReq('GET', '/api/v1/auth/session');
      if (sess && sess.csrf_token && st && st.auth) {
        st.auth.csrfToken = sess.csrf_token;
        return sess.csrf_token;
      }
    } catch (_e) {
      // Let server enforce CSRF rejection if unavailable
    }
    return null;
  }

  function bucketDailySearchesByWeek(rawDays) {
    const map = new Map();
    (rawDays || []).forEach((d) => {
      const iso = String(d && d.event_date ? d.event_date : '').slice(0, 10);
      const dt = new Date(`${iso}T00:00:00Z`);
      if (Number.isNaN(dt.getTime())) return;
      // Group into Sunday-start Israeli weeks (UTC day 0 = Sunday)
      const dow = dt.getUTCDay();
      dt.setUTCDate(dt.getUTCDate() - dow);
      const weekKey = dt.toISOString().slice(0, 10);
      const cur = map.get(weekKey) || {
        event_date: weekKey,
        total_searches: 0,
        guest_searches: 0,
        signed_in_searches: 0,
        unique_searchers: 0,
        zero_result_searches: 0,
        zero_bonus_searches: 0
      };
      cur.total_searches += Number(d.total_searches || 0);
      cur.guest_searches += Number(d.guest_searches || 0);
      cur.signed_in_searches += Number(d.signed_in_searches || 0);
      cur.unique_searchers += Number(d.unique_searchers || 0);
      cur.zero_result_searches += Number(d.zero_result_searches || 0);
      cur.zero_bonus_searches += Number(d.zero_bonus_searches || 0);
      map.set(weekKey, cur);
    });
    return Array.from(map.values()).sort((a, b) => String(a.event_date).localeCompare(String(b.event_date)));
  }

  // ========================================================================
  // ATC Night-Deck Desktop Metric Glossary (44 keys, HE + EN) & Floating Tooltip
  // ========================================================================
  const ATC_FUNNEL_STEP_TIP_KEYS = {
    page_visit: 'funnel_step_visit',
    search_executed: 'funnel_step_search',
    open_proposal: 'funnel_step_open',
    gmail_signin: 'funnel_step_signin',
    outbound_booking_click: 'funnel_step_outbound'
  };

  const ATC_METRIC_GLOSSARY = {
    // --- Tab 1: Overview (21 keys) ---
    kpi_organic_visits: {
      he: {
        title: 'ביקורים אורגניים',
        what: 'כניסות אנושיות מאומתות לאתר בטווח הנבחר, בלי בוטים ובלי טעינות רקע.',
        how: 'מזהה מבקר מקומי (ללא עוגיות) עם דה-דופליקציה של 30 דקות וסינון prefetch ובוטים.',
        good: 'עלייה עקבית בביקורים ובמבקרים ייחודיים מעידה על חשיפה אורגנית בריאה.'
      },
      en: {
        title: 'Organic visits',
        what: 'Verified human visits in the selected range, excluding bots and prefetch traffic.',
        how: 'Cookie-free visitor key with 30-minute deduplication and bot/prefetch filtering.',
        good: 'Steady growth in both visits and unique organic visitors signals healthy discovery.'
      }
    },
    kpi_engaged_users: {
      he: {
        title: 'משתמשים מעורבים',
        what: 'מבקרים ייחודיים שעשו לפחות פעולה ממשית אחת באתר ולא רק צפו בדף.',
        how: 'ספירת מבקרים שביצעו חיפוש יזום, פתיחת הצעה, שמירה למועדפים או יצירת התראה, חלקי מבקרים אורגניים.',
        good: 'שיעור מעורבות של 55% ומעלה נחשב חזק במיוחד.'
      },
      en: {
        title: 'Engaged users',
        what: 'Unique visitors who took at least one active step instead of bouncing immediately.',
        how: 'Visitors who ran a manual search, opened a proposal, saved a favorite, or created an alert divided by organic visitors.',
        good: 'An engagement rate of 55% or higher indicates strong product fit.'
      }
    },
    kpi_total_searches: {
      he: {
        title: 'סה״כ חיפושים',
        what: 'מספר החיפושים היזומים שהמשתמשים הריצו בפועל, כולל פיצול בין אורחים למחוברי Google.',
        how: 'סופר רק אירועי search_executed יזומים ומוציא טעינות אוטומטיות (autoload) בעליית הדף.',
        good: 'מעקב אחר ממוצע חיפושים למחפש ויחס אורחים עוזר להבין עומק מחקר ופוטנציאל הרשמה.'
      },
      en: {
        title: 'Total searches',
        what: 'User-initiated searches executed in the selected range, split between guests and signed-in users.',
        how: 'Counts explicit search_executed events only, excluding automatic initial page autoloads.',
        good: 'Watch searches per searcher and guest share to spot engagement depth and sign-up upside.'
      }
    },
    kpi_elal_clicks: {
      he: {
        title: 'מעברים לאל על',
        what: 'לחיצות יציאה להזמנת טיסות בונוס של אל על — המדד הקרוב ביותר להזמנה בפועל.',
        how: 'כולל את כל יציאות ההזמנה לאל על (גם דרך גשר Google Flights וגם ישירות לאתר אל על ו-RBD), ומציג כמה מהן הגיעו מצייד הבונוסים.',
        good: 'כל מעבר להזמנה מייצג כוונת הזמנה גבוהה — צייד הבונוסים אמור להגדיל נתח זה לאורך זמן.'
      },
      en: {
        title: 'EL AL booking clicks',
        what: 'Outbound clicks to book EL AL bonus flights — the closest proxy to completed bookings.',
        how: 'Counts all EL AL booking handoffs (including the Google Flights bridge, direct EL AL booking, and RBD verify), plus the Bonus Hunter share.',
        good: 'Higher volume and a growing Bonus Hunter share indicate strong booking intent.'
      }
    },
    kpi_alerts_sent: {
      he: {
        title: 'התראות מייל שנשלחו',
        what: 'מיילים שנמסרו בפועל ב-SMTP למשתמשים בעקבות התאמת מושבי בונוס.',
        how: 'סופר רשומות alert_deliveries בסטטוס SENT בטווח הנבחר, לצד הספירה המצטברת מכל הזמנים.',
        good: 'השוו בין כמות המיילים שנשלחו לבין כניסות ממייל ומעברים לאל על בלשונית הצייד.'
      },
      en: {
        title: 'Alert emails sent',
        what: 'Bonus Hunter alert emails actually delivered over SMTP after a live seat match.',
        how: 'Counts alert_deliveries rows with status SENT in the selected range alongside the all-time total.',
        good: 'Compare sent volume against email opens and EL AL clicks in the Bonus Hunter tab.'
      }
    },
    kpi_zero_bonus: {
      he: {
        title: 'שיעור אפס מושבי בונוס',
        what: 'אחוז החיפושים היזומים שבהם לא נמצא אף מושב בונוס זמין.',
        how: 'מספר חיפושי האפס-בונוס חלקי סך החיפושים היזומים בטווח.',
        good: 'מתחת ל-35% נחשב בריא; מעל 45% כדאי לתעדף סנכרון מלאי ולהבליט את פתיחת צייד הבונוסים.'
      },
      en: {
        title: 'Zero-bonus rate',
        what: 'Share of manual searches that returned zero available EL AL bonus seats.',
        how: 'Zero-bonus searches divided by total user-initiated searches in the range.',
        good: 'Below 35% is healthy; at 45% or above, prioritize inventory sync and Bonus Hunter follow-ups.'
      }
    },
    funnel_cohort_vs_raw: {
      he: {
        title: 'קוהורט יומי מדורג מול סה״כ גולמי',
        what: '״קוהורט יומי מדורג״ סופר רק מבקרים שהתקדמו שלב אחר שלב בסדר הכרונולוגי באותו יום לאורך 4 תחנות מסלול ההזמנה הראשי; ״גולמי״ סופר כל מבקר שביצע את הפעולה גם אם דילג על שלב קודם.',
        how: 'המסלול הראשי מודד ביקור → חיפוש → פעולה על הצעה → מעבר לאל על (כולל מרווח חסד של 5 שניות ל-direct_book), בעוד איכות תוצאות החיפוש, פילוח הכוונות וענף השימור האופציונלי (כניסת Gmail ויציאות ישירות) מוצגים בנפרד ברצועת האבחון מטה.',
        good: 'השתמשו בקוהורט כדי לזהות נשירה אמיתית במסע ההזמנה, וברצועת האבחון מטה כדי להפריד בין מחסור במושבי בונוס, נשירת מודאל ושימור חוזר.'
      },
      en: {
        title: 'Ordered daily cohort vs. raw totals',
        what: 'Ordered cohort counts only visitors who progressed chronologically step by step on the same day across the 4 primary booking steps; raw counts every visitor who performed the action regardless of prior steps.',
        how: 'The primary path tracks Visit → Search → Proposal Action → EL AL Click (with a 5-second grace window for parallel direct_book beacons), while search quality, action breakdown, and optional retention (Gmail sign-in and direct clicks) sit cleanly in the diagnostic strip below.',
        good: 'Use ordered cohort numbers to locate real drop-offs and the diagnostic strip below to separate bonus scarcity, modal friction, and optional retention.'
      }
    },
    funnel_step_visit: {
      he: {
        title: 'תחנה 1 · ביקור',
        what: 'נקודת הכניסה והבסיס (100%) של משפך ההמרה.',
        how: 'ימי-מבקר ייחודיים שנרשם להם אירוע page_visit אורגני בטווח.',
        good: 'משמש כבסיס לכל אחוזי ההמשך במשפך.'
      },
      en: {
        title: 'Step 1 · Visit',
        what: 'Entry point and 100% baseline of the conversion funnel.',
        how: 'Unique visitor-days that recorded an organic page_visit event in the selected range.',
        good: 'Sets the denominator for all downstream funnel percentages.'
      }
    },
    funnel_step_search: {
      he: {
        title: 'תחנה 2 · חיפוש',
        what: 'מבקרים שלאחר הכניסה לאתר ביצעו לפחות חיפוש יזום אחד.',
        how: 'ימי-מבקר עם page_visit ואחריו search_executed באותו יום.',
        good: 'מעבר של 35% ומעלה מביקור לחיפוש מעיד שטופס החיפוש ברור ומזמין.'
      },
      en: {
        title: 'Step 2 · Search',
        what: 'Visitors who ran at least one manual search after landing on the site.',
        how: 'Visitor-days with page_visit followed by search_executed on the same day.',
        good: 'At least 35% visit-to-search conversion indicates clear initial search affordance.'
      }
    },
    funnel_step_open: {
      he: {
        title: 'תחנה 3 · פעולה על הצעה',
        what: 'מחפשים שביצעו פעולת כוונה מתקדמת על הצעת טיסה — כרטיסי התוצאות מוצגים פתוחים במלואם מראש (תאריכים, שעות, נקודות, מיסים ומושבי בונוס), ולכן אין שלב ״פתיחת כרטיס״.',
        how: 'ימי-מבקר שהתקדמו מחיפוש יזום לאירוע open_proposal באותו יום (מודאל/מדריך הזמנה, הזמנה ישירה, שמירה למועדפים, שיתוף או פתיחת התראה מכרטיס).',
        good: 'שיעור של 12% ומעלה מתוך מחפשים שראו מושבי בונוס נחשב בריא; את פילוח סוגי הפעולות רואים ברצועת האבחון מטה.'
      },
      en: {
        title: 'Step 3 · Proposal Action',
        what: 'Searchers who took an explicit advanced intent action on a flight proposal — result cards render fully open upfront (dates, times, points, taxes, and bonus seats), so there is no expand-card step.',
        how: 'Visitor-days progressing from manual search_executed to open_proposal on the same day (booking modal/guide, direct book, favorite save, share, or one-way alert).',
        good: '12% or higher among searchers who saw bonus seats is healthy; inspect the exact action mix in the diagnostic strip below.'
      }
    },
    funnel_step_signin: {
      he: {
        title: 'כניסת Gmail (אופציונלי)',
        what: 'ענף שימור אופציונלי — התחברות לחשבון Google לשמירת מועדפים או הפעלת צייד הבונוסים.',
        how: 'מחושב כענף ישיר מתוך תחנה 1 (ביקור): ימי-מבקר שהתחברו ב-Gmail באותו יום לאחר הכניסה לאתר. אינו חובה כדי לעבור להזמנה באל על.',
        good: 'אחוז צנוע כאן תקין לחלוטין — אורחים יכולים להזמין באל על גם בלי להתחבר.'
      },
      en: {
        title: 'Gmail Sign-In (Optional)',
        what: 'Optional retention branch — signing in with Google to save favorites or activate Bonus Hunter alerts.',
        how: 'Measured directly from Step 1 (Visit): visitor-days completing gmail_signin on the same day after landing; not required to click through to EL AL.',
        good: 'A modest rate here is completely normal since guests can book on EL AL without signing in.'
      }
    },
    funnel_step_outbound: {
      he: {
        title: 'תחנה 4 · מעבר לאל על',
        what: 'מבקרים שלחצו להמשך הזמנת טיסת בונוס באל על (כולל דרך גשר Google Flights להזמנה באל על, הזמנה ישירה באתר אל על ואימות מושבים RBD).',
        how: 'מחושב מתוך תחנה 3 (פעולה על הצעה) עם מרווח חסד של 5 שניות עבור direct_book במקביל — כולל את כל יעדי יציאת ההזמנה ללא החרגת גשר Google Flights. למעקב ממוקד אחר נשירה במודאל ההזמנה ראו את רצועת האבחון מטה.',
        good: 'השוו לצד שיעור ההמרה ממודאל ההזמנה לאל על (35%+ נחשב חזק), ושימו לב שיציאות ישירות מצייד/מועדפים ללא חיפוש מוצגות בענף השימור.'
      },
      en: {
        title: 'Step 4 · EL AL Click',
        what: 'Visitors who clicked through to book an EL AL bonus flight (including the Google Flights → EL AL Booking Bridge, direct EL AL booking, and RBD seat verification).',
        how: 'Measured from Step 3 (Proposal Action) with a 5-second grace window for parallel direct_book beacons — counts all outbound booking targets including the Google Flights bridge. Track modal-specific drop-off in the diagnostic strip below.',
        good: 'Review alongside booking-modal handoff conversion (35%+ is strong), noting that direct Bonus Hunter or Favorites clicks without manual search appear in the retention branch.'
      }
    },
    funnel_search_quality: {
      he: {
        title: 'איכות תוצאות חיפוש',
        what: 'מפצל את מחפשי הקוהורט (תחנה 2) בין מי שראו לפחות תוצאת בונוס אחת לבין מי שראו 0 מושבי בונוס בלבד, ומודד כמה מהם הוצלו לצייד הבונוסים.',
        how: 'משווה searchers_with_bonus_results מול searchers_only_zero_bonus, ובודק כמה ממחפשי ה-0 בונוס יצרו alert_created באותו יום (zero_bonus_rescue_pct).',
        good: 'אחוז גבוה של רואי בונוס מראה מלאי טרי ורלוונטי; עבור מחפשי 0-בונוס, הצלה של 10%+ לצייד הבונוסים היא המרה מצוינת.'
      },
      en: {
        title: 'Search result quality',
        what: 'Splits cohort searchers (Step 2) between those who saw at least one bonus-seat result vs. zero-bonus-only searchers, and tracks how many were rescued to Bonus Hunter.',
        how: 'Compares searchers_with_bonus_results vs. searchers_only_zero_bonus, and counts zero-bonus searchers who created an alert_created event the same day (zero_bonus_rescue_pct).',
        good: 'A high bonus-result share reflects fresh inventory coverage; for zero-bonus searchers, a 10%+ Bonus Hunter rescue rate is a strong conversion.'
      }
    },
    funnel_intent_handoff: {
      he: {
        title: 'פעולות על הצעה ונשירת מודאל',
        what: 'מפרט אילו פעולות כוונה בוצעו על הצעות (התחלת הזמנה, מועדפים, שיתופים, צייד) ומבודד את שיעור ההשלמה מתוך מודאל ההזמנה לאל על.',
        how: 'מחשב booking_handoff_to_elal_pct רק מתוך מבקרים שפתחו מודאל/מדריך הזמנה או לחצו direct_book (עם מרווח 5 שניות), כדי ששמירות ושיתופים לא יעוותו את מדידת המודאל.',
        good: '35% ומעלה ממודאל ההזמנה לאל על נחשב בריא; מתחת ל-20% (כשיש נפח מספק) כדאי לקצר חיכוך במודאל המעבר.'
      },
      en: {
        title: 'Proposal actions & modal handoff',
        what: 'Breaks down proposal intent actions (booking handoff, favorites, shares, alerts) and isolates click-through completion from the booking modal to EL AL.',
        how: 'Computes booking_handoff_to_elal_pct strictly among visitors who opened the booking modal/guide or clicked direct_book (with a 5-second grace window), preventing saves and shares from skewing modal drop-off.',
        good: '35%+ from booking modal to EL AL is healthy; below 20% (with sufficient volume), simplify friction inside the handoff modal.'
      }
    },
    funnel_retention_branch: {
      he: {
        title: 'ענף שימור ויציאות ישירות',
        what: 'עוקב אחר פעולות שימור אופציונליות (כניסת Gmail, צייד בונוסים, מועדפים) ואחר גולשים שלחצו לאל על ישירות בלי חיפוש יזום.',
        how: 'מציג את קוהורט כניסת Gmail (ענף מתחנה 1) ואת direct_elal_without_search_visitors — מבקרים עם מעבר לאל על באותו יום ללא search_executed (לרוב ממייל צייד או מועדפים).',
        good: 'עלייה ביציאות ישירות לאל על מעידה שמשתמשים חוזרים ממיילי צייד הבונוסים ומהמועדפים וממירים ישירות להזמנה.'
      },
      en: {
        title: 'Optional retention & direct clicks',
        what: 'Tracks optional retention actions (Gmail sign-in, Bonus Hunter, Favorites) alongside visitors clicking through to EL AL directly without a manual search.',
        how: 'Displays the Gmail sign-in cohort (branched from Step 1) and direct_elal_without_search_visitors — same-day EL AL clicks with zero manual search_executed (typically from alert emails or favorites).',
        good: 'Growing direct EL AL clicks show returning users converting straight from Bonus Hunter emails and saved Favorites.'
      }
    },
    outbound_targets: {
      he: {
        title: 'יעדי מעבר (Outbound targets)',
        what: 'מראה באיזה נתיב הזמנה בחרו המשתמשים במעבר מהצעת הטיסה לאל על.',
        how: 'מפצל את כלל יציאות ההזמנה באל על בין גשר Google Flights להזמנה באל על, הזמנה ישירה באתר אל על ואימות מושבים (RBD).',
        good: 'כל שלושת היעדים מייצגים כוונת הזמנה באל על; הפילוח עוזר להבין באיזה מסלול הזמנה המשתמשים מרגישים הכי בנוח.'
      },
      en: {
        title: 'Outbound targets',
        what: 'Shows which EL AL booking path users clicked from flight proposals.',
        how: 'Splits all outbound booking clicks across the Google Flights → EL AL Booking Bridge, direct EL AL booking, and EL AL seat verification (RBD).',
        good: 'All three targets represent EL AL booking handoffs; the mix shows which booking flow users prefer.'
      }
    },
    outbound_sources: {
      he: {
        title: 'מקורות מעבר (Outbound sources)',
        what: 'מראה מאיזה מסך באתר יצאה לחיצת ההזמנה.',
        how: 'מייחס כל לחיצת יציאה לחיפוש הרגיל, לצייד הבונוסים או למסך המועדפים.',
        good: 'נתח גדל מצייד הבונוסים והמועדפים מוכיח ערך מתמשך מעבר לחיפוש חד-פעמי.'
      },
      en: {
        title: 'Outbound sources',
        what: 'Shows which screen in the app generated each outbound booking click.',
        how: 'Attributes outbound clicks to regular search, Bonus Hunter alerts, or saved favorites.',
        good: 'Growing shares from Bonus Hunter and favorites signal strong repeat value.'
      }
    },
    daily_searches_chart: {
      he: {
        title: 'גרף חיפושים יומיים',
        what: 'עוקב אחר נפח החיפושים לאורך זמן ומפריד בין אורחים (תכלת) למחוברים (זהב).',
        how: 'סוכם חיפושים יזומים לכל יום (או שבוע בטווח ארוך) לפי תאריך UTC.',
        good: 'עוזר לזהות ימי שיא, קפיצות מבצע יום שלישי ומגמות עונתיות.'
      },
      en: {
        title: 'Daily searches chart',
        what: 'Tracks search volume over time, stacked by guests (cyan) and signed-in users (gold).',
        how: 'Aggregates manual searches per day (or week for long ranges) by UTC date.',
        good: 'Highlights traffic spikes, Tuesday promo lifts, and seasonal demand waves.'
      }
    },
    weekly_buckets: {
      he: {
        title: 'קיבוץ שבועי',
        what: 'מאחד ימים בודדים לעמודות שבועיות כשהטווח ארוך מ-90 ימים.',
        how: 'כל עמודה מתחילה ביום ראשון ומסכמת את כל 7 הימים שלאחריו.',
        good: 'שומר על גרף קריא וברור גם בטווח ״כל הזמן״ בלי עומס עמודות.'
      },
      en: {
        title: 'Weekly buckets',
        what: 'Groups daily counts into weekly bars whenever the range spans more than 90 days.',
        how: 'Each bar starts on Sunday and sums all 7 days in that week.',
        good: 'Keeps long-range trends legible without cramped bars.'
      }
    },
    dest_booking_conv: {
      he: {
        title: 'יעדים מבוקשים (% המרה לאל על)',
        what: 'מדרג יעדים לפי נפח חיפושים ומציג בתג הירוק (↗) איזה אחוז מהם המשיך לאל על.',
        how: 'שדות תעופה באותה עיר מאוחדים אוטומטית למטרו (למשל FCO→ROM, LHR/LTN→LON); ההמרה היא מעברים לאל על חלקי חיפושים ליעד.',
        good: 'יעד עם 15%+ המרה עובד מצוין; יעד מבוקש עם המרה נמוכה לרוב סובל ממחסור במושבי בונוס.'
      },
      en: {
        title: 'Popular destinations & booking conversion',
        what: 'Ranks top destinations by search volume and shows the share clicking through to EL AL (↗).',
        how: 'Airports in the same metro roll up together (e.g., FCO→ROM, LHR/LTN→LON); conversion equals outbound clicks divided by destination searches.',
        good: '15%+ conversion is strong; high demand with low conversion usually points to low bonus seat supply.'
      }
    },
    zero_results_table: {
      he: {
        title: 'חיפושים ללא תוצאות / אפס בונוס',
        what: 'רשימת צמדי יעד וחג שהחזירו אפס מושבי בונוס — מסודרת לפי הכאב הגבוה ביותר.',
        how: 'מקבץ חיפושי אפס-בונוס לפי יעד, חג, חודש ולוח חופשות. לחיצה על שורה מדגישה את היעד והחג בגרפים שמעל.',
        good: 'השתמשו בטבלה הזו כדי לבחור אילו קווים לסנכרן קודם ולבדוק אם כדאי להוסיף יעד מבוקש.'
      },
      en: {
        title: 'Zero-result & zero-bonus table',
        what: 'Ranks destination and holiday pairs that returned zero bonus seats by unmet demand.',
        how: 'Groups zero-bonus searches by destination, holiday, month, and calendar mode. Click a row to cross-highlight charts above.',
        good: 'Use top rows to prioritize live inventory syncs and spot high-demand supply gaps.'
      }
    },

    // --- Tab 2: Bonus Hunter & Alerts (13 keys) ---
    hunter_strip_overview: {
      he: {
        title: 'מסלול ייחוס צייד הבונוסים',
        what: 'עוקב אחרי המסע מהתאמת מושב במלאי, דרך שליחת המייל, ועד למעבר להזמנה באל על.',
        how: 'מדידה נקייה ללא פיקסלי מעקב או עוגיות — נספרת רק כניסה אמיתית מהקישור במייל ומעבר להזמנה בסשן.',
        good: 'מראה בפועל עד כמה צייד הבונוסים מייצר הזמנות אמיתיות ולא רק מיילים.'
      },
      en: {
        title: 'Bonus Hunter attribution strip',
        what: 'Tracks the path from a live seat match to email dispatch, landing, and EL AL click-through.',
        how: 'Cookie-free and pixel-free measurement based on verified email link landings and session handoff.',
        good: 'Proves whether alerts turn into real booking clicks rather than passive emails.'
      }
    },
    hunter_stn_triggered: {
      he: {
        title: 'תחנה 01 · צידים שהותאמו',
        what: 'כמה פעמים הסנכרון מצא מושבי בונוס שמתאימים להגדרות של ציד פעיל.',
        how: 'ספירת אירועי alert_triggered בטווח הנבחר.',
        good: 'ערך גבוה מעיד שמנוע הסנכרון מזהה הזדמנויות חדשות עבור צידים קיימים.'
      },
      en: {
        title: 'Station 01 · Alerts triggered',
        what: 'How many times inventory sync detected bonus seats matching an active hunt.',
        how: 'Counts alert_triggered events recorded in the selected date range.',
        good: 'Consistent triggers confirm that sync coverage matches what users are tracking.'
      }
    },
    hunter_stn_sent: {
      he: {
        title: 'תחנה 02 · מיילים שנשלחו',
        what: 'מספר מיילי ההתראה שנמסרו בפועל ב-SMTP בטווח הנבחר.',
        how: 'כולל רשומות SENT בלבד — לא כולל דילוגי צינון, ביטול מייל או תיבת בדיקה.',
        good: 'פער גדול מתחנה 01 נובע לרוב מצידים במצב ״אתר בלבד״ או מחלון צינון.'
      },
      en: {
        title: 'Station 02 · Emails sent',
        what: 'Alert emails actually delivered via SMTP in the selected range.',
        how: 'Counts SENT deliveries only, excluding cooldown skips, opt-outs, and test outbox entries.',
        good: 'A large gap from station 01 usually reflects in-app-only alerts or cooldown protection.'
      }
    },
    hunter_stn_opens: {
      he: {
        title: 'תחנה 03 · כניסות ממייל',
        what: 'כניסות מאומתות של משתמשים שלחצו על הקישור מתוך מייל ההתראה.',
        how: 'אירוע alert_opened עם דה-דופליקציה של 30 דקות לכל ציד ומבקר.',
        good: 'שיעור פתיחה (קליק מהמייל) של 20%+ נחשב מצוין; מתחת ל-15% כדאי לחדד את כותרת המייל.'
      },
      en: {
        title: 'Station 03 · Email opens',
        what: 'Verified landings from users clicking the link inside a Bonus Hunter alert email.',
        how: 'Counts alert_opened events with 30-minute deduplication per alert and visitor.',
        good: '20%+ verified landing rate is strong; below 15%, review email subject clarity and timing.'
      }
    },
    hunter_stn_clicks: {
      he: {
        title: 'תחנה 04 · מעברים לאל על',
        what: 'לחיצות יציאה לאל על שיוחסו לצייד הבונוסים.',
        how: 'מאחד לחיצות שהגיעו ישירות ממייל, מתוך מסך הצייד באתר, ורשומות היסטוריות לפני השדרוג.',
        good: 'כל לחיצה כאן היא המרה ישירה שמייצרת ערך ברור מצייד הבונוסים.'
      },
      en: {
        title: 'Station 04 · EL AL clicks',
        what: 'Outbound EL AL booking clicks attributed to Bonus Hunter alerts.',
        how: 'Combines direct email landings, in-app hunter clicks, and pre-upgrade historical records.',
        good: 'Every click here is direct booking intent rescued by automated monitoring.'
      }
    },
    smtp_success_rate: {
      he: {
        title: 'הצלחת SMTP',
        what: 'אחוז המיילים שנמסרו בהצלחה מתוך כלל ניסיונות השליחה האמיתיים.',
        how: 'SENT חלקי (SENT + FAILED_SMTP). לא מושפע מדילוגי צינון, ביטול מייל או תיבת בדיקה.',
        good: 'יעד בריא הוא 95% ומעלה; מתחת לכך בדקו הגדרות שרת דואר, אימות או מכסות.'
      },
      en: {
        title: 'SMTP success rate',
        what: 'Percentage of actual SMTP dispatch attempts delivered without error.',
        how: 'SENT divided by (SENT + FAILED_SMTP); excludes cooldown skips, opt-outs, and test outbox.',
        good: '95%+ is healthy; lower rates warrant checking SMTP credentials, limits, or provider status.'
      }
    },
    smtp_status_sent: {
      he: {
        title: 'סטטוס SENT',
        what: 'מייל התראה שנמסר בהצלחה לשרת הדואר של הנמען.',
        how: 'מוצג בטווח הנבחר לצד הספירה המצטברת מכל הזמנים.',
        good: 'זהו הסטטוס התקין עבור כל התראה שאושרה לשליחה במייל.'
      },
      en: {
        title: 'SENT status',
        what: 'Alert email successfully handed off to the SMTP mail server.',
        how: 'Shown for the selected date range alongside the all-time cumulative count.',
        good: 'Expected healthy outcome for all email-enabled alert dispatches.'
      }
    },
    smtp_status_failed: {
      he: {
        title: 'סטטוס FAILED_SMTP',
        what: 'ניסיון שליחת מייל שנכשל טכנית מול שרת הדואר.',
        how: 'נרשם בעת שגיאת חיבור, אימות, סירוב שרת או חריגת מכסה.',
        good: 'היעד הוא 0 כשלים — כל כשל דורש בדיקת לוגי השרת והגדרות SMTP.'
      },
      en: {
        title: 'FAILED_SMTP status',
        what: 'Email delivery attempt that failed due to a technical SMTP error.',
        how: 'Logged on connection failure, authentication error, server rejection, or quota limit.',
        good: 'Target is 0 failures; inspect mail server logs and credentials whenever non-zero.'
      }
    },
    smtp_status_cooldown: {
      he: {
        title: 'סטטוס SKIPPED_COOLDOWN',
        what: 'מייל שדולג בכוונה כדי לא להציף את המשתמש באותה התאמה בתוך חלון הצינון.',
        how: 'נחסם אוטומטית עד תום הצינון, למעט שדרוג אמיתי לזמינות 2+ הלוך-חזור.',
        good: 'ערך חיובי כאן מעיד שמנגנון מניעת הספאם עובד כמתוכנן.'
      },
      en: {
        title: 'SKIPPED_COOLDOWN status',
        what: 'Delivery intentionally skipped to avoid repeating the same match during cooldown.',
        how: 'Suppressed automatically until cooldown expires, except on a true upgrade to 2+ round-trip seats.',
        good: 'Non-zero counts here are normal and show anti-spam throttling is working.'
      }
    },
    smtp_status_opt_out: {
      he: {
        title: 'סטטוס SKIPPED_OPT_OUT',
        what: 'מייל שלא נשלח כי המשתמש ביטל אישור התראות מייל או הגדיר התראה באתר בלבד.',
        how: 'בודק את העדפת המשתמש והגדרת הערוץ בציד לפני כל שליחה.',
        good: 'אם המספר גבוה, שקלו להבהיר למשתמשים את היתרון בקבלת התראה מיידית למייל.'
      },
      en: {
        title: 'SKIPPED_OPT_OUT status',
        what: 'Delivery skipped because the user opted out of emails or chose in-app-only alerts.',
        how: 'Checked against account notification consent and per-alert channel settings before dispatch.',
        good: 'High counts suggest an opportunity to explain the value of instant email alerts.'
      }
    },
    smtp_status_test_outbox: {
      he: {
        title: 'סטטוס TEST_OUTBOX',
        what: 'הודעה שנכתבה לתיבת בדיקה מקומית בלבד בלי שליחה אמיתית ב-SMTP.',
        how: 'מופיע רק בסביבות בדיקה/פיתוח ואינו נכלל בחישוב אחוז הצלחת ה-SMTP.',
        good: 'בייצור ערך זה צריך להישאר 0.'
      },
      en: {
        title: 'TEST_OUTBOX status',
        what: 'Message written to a local test outbox without real SMTP transmission.',
        how: 'Appears only in test or local environments and is excluded from SMTP success rate.',
        good: 'In production environments this should remain 0.'
      }
    },
    alerts_inventory_statuses: {
      he: {
        title: 'מצב צידים וערוץ עדכון',
        what: 'תמונת מצב של כל הצידים השמורים: פעילים (ממתינים), עם התאמה (יש כעת מושבים), מושהים ופגי תוקף.',
        how: 'פס הערוץ משווה בין צידים חיים עם מייל+אתר לבין צידים באתר בלבד.',
        good: 'שיעור גבוה של ״מייל + אתר״ מגדיל משמעותית את מהירות התגובה כשמושבים נפתחים.'
      },
      en: {
        title: 'Alerts inventory & channel split',
        what: 'Breakdown of all saved hunts: active (watching), triggered (seats found), paused, and expired.',
        how: 'The channel bar splits live alerts (active + triggered) between email+in-app and in-app-only.',
        good: 'A high email+in-app share helps users act faster when bonus seats appear.'
      }
    },
    zero_bonus_rescue_rate: {
      he: {
        title: 'שיעור הצלת חיפושי אפס-בונוס',
        what: 'אחוז החיפושים ללא מושבי בונוס שמהם המשתמש פתח ציד בונוסים במקום לעזוב את האתר.',
        how: 'צידים שנפתחו מתוך חיפושי אפס-בונוס בטווח חלקי סך חיפושי האפס-בונוס בטווח.',
        good: 'שיעור של 10% ומעלה מראה שכרטיס ההצלה ממיר ביקוש לא ממומש למשתמשים חוזרים.'
      },
      en: {
        title: 'Zero-bonus rescue rate',
        what: 'Share of zero-bonus searches that converted into a new Bonus Hunter alert instead of a bounce.',
        how: 'Alerts created from zero-bonus searches divided by total zero-bonus searches in the range.',
        good: '10% or higher shows the empty-results follow-up card is capturing unmet demand.'
      }
    },

    // --- Tab 3: Audience, Sources & Operations (10 keys) ---
    users_returning: {
      he: {
        title: 'משתמשים פעילים וחוזרים',
        what: 'משתמשים מחוברים שהיו פעילים בטווח, וכמה מתוכם חזרו לאתר יותר מפעם אחת.',
        how: 'משתמש נחשב ״חוזר״ אם התחבר שוב ביום מאוחר מיום ההרשמה או פעל בלפחות 2 ימים שונים.',
        good: 'יחס חוזרים גבוה מעיד שהמתכנן משמש כלי עבודה מתמשך לתכנון החופשה.'
      },
      en: {
        title: 'Active & returning users',
        what: 'Signed-in users active in the range and how many came back across multiple days.',
        how: 'A user counts as returning if they signed in after their signup day or were active on 2+ distinct days.',
        good: 'A rising returning ratio reflects ongoing trip-planning retention.'
      }
    },
    users_email_optin: {
      he: {
        title: 'אישור התראות מייל',
        what: 'אחוז המשתמשים הרשומים שאישרו קבלת מיילים מצייד הבונוסים.',
        how: 'משתמשים עם התראות מייל מאופשרות חלקי כלל הרשומים (ללא מנהלים כשהסינון פעיל).',
        good: '40%+ נחשב חזק; מתחת ל-30% כדאי לשפר את מסך ההסכמה לקבלת התראות.'
      },
      en: {
        title: 'Email alerts opt-in',
        what: 'Share of registered accounts that consented to receive Bonus Hunter email alerts.',
        how: 'Users with email notifications enabled divided by total registered users (excluding admins when filtered).',
        good: '40%+ is strong; below 30%, review the email consent prompt copy and placement.'
      }
    },
    referrer_sources: {
      he: {
        title: 'מקורות הגעה (Referrer host)',
        what: 'הדומיין שממנו הגיע המבקר לאתר.',
        how: 'דומיינים ניידים ומקוצרים (כגון m.facebook.com או t.co) מאוחדים לדומיין הראשי; ״כניסה ישירה״ כוללת סימניות, הקלדה ישירה ואפליקציות שמסתירות מפנה.',
        good: 'מזהה אילו קהילות, קבוצות או ערוצי תוכן מביאים את התנועה האיכותית ביותר.'
      },
      en: {
        title: 'Traffic sources (referrer host)',
        what: 'Normalized referring domain that sent visitors to the site.',
        how: 'Mobile and shortener hosts (like m.facebook.com or t.co) roll up to their main domain; direct includes bookmarks and privacy-stripping apps.',
        good: 'Helps spot which communities or channels drive qualified visitors.'
      }
    },
    utm_campaigns: {
      he: {
        title: 'קמפיינים ומודעות (UTM Attribution)',
        what: 'מדידת משפך מלאה לכל קמפיין ומודעה (Meta Ads, פייסבוק אורגני ועוד) ללא קוקיז וללא חסימות פיקסל.',
        how: 'לוכד utm_source / utm_medium / utm_campaign / utm_content בכניסה ומייחס למודעה האחרונה רק פעולות שבוצעו אחרי הכניסה באותו יום: חיפושים יזומים, התחברויות, יצירת ציידים וקליקים אמיתיים ליציאה לאל על (כולל גשר Google Flights להזמנה באל על, ללא פתיחת חלון ההזמנה בלבד).',
        good: 'מאפשר להצליב ישירות מול Meta Ads Manager ולראות איזו מודעה באמת מייצרת חיפושים, ציידים ומעברים לאל על — גם כשחוסמי פרסומות או iOS מסתירים אירועים.'
      },
      en: {
        title: 'Campaigns & ads (UTM Attribution)',
        what: 'Cookie-free first-party funnel attribution per UTM campaign and ad creative (Meta Ads, organic social, etc.).',
        how: 'Captures utm_source / utm_medium / utm_campaign / utm_content on landing and chronologically attributes only post-landing same-day actions: manual searches, Gmail sign-ins, Bonus Hunter alerts, and outbound EL AL booking clicks (including the Google Flights → EL AL Booking Bridge, excluding modal-only opens).',
        good: 'Cross-checks Meta Ads Manager directly so you can see which ad truly drives searches, alerts, and EL AL clicks even under Safari/iOS or ad-blocker restrictions.'
      }
    },
    calendar_mode_split: {
      he: {
        title: 'לוח חופשות (עבודה מול בתי ספר)',
        what: 'איזה לוח חופשות המשתמשים בחרו בחיפוש — חיסכון בימי עבודה או חופשות מערכת החינוך.',
        how: 'מפצל חיפושים יזומים בין מצב WORKPLACE (ימי עבודה) למצב MOE (משרד החינוך).',
        good: 'עוזר להבין האם הקהל הנוכחי הוא בעיקר משפחות עם ילדים או זוגות/עובדים.'
      },
      en: {
        title: 'Calendar mode split',
        what: 'Compares searches using workplace PTO optimization vs. Israeli school holiday dates.',
        how: 'Splits manual searches between WORKPLACE and MOE (Ministry of Education) modes.',
        good: 'Shows whether demand skews toward school-age families or flexible work-leave travelers.'
      }
    },
    party_size_zb: {
      he: {
        title: 'הרכב נוסעים ושיעור אפס-בונוס',
        what: 'התפלגות גודל המשפחה בחיפושים ותג ״אפס %״ שמראה באיזה שיעור לא נמצאו מושבי בונוס.',
        how: 'אל על מציגה במלאי 2+ מושבים כחסם עליון, ולכן לקבוצות של 3–4+ נוסעים יש לעיתים שיעור אפס גבוה יותר או צורך באימות.',
        good: 'פער של 15%+ לרעת משפחות גדולות מסמן שכדאי להדגיש פתרונות פיצול או צייד בונוסים.'
      },
      en: {
        title: 'Party size & zero-bonus rate',
        what: 'Distribution of traveler counts with the zero-bonus percentage for each group size.',
        how: 'EL AL inventory caps displayed availability at 2+ seats, so parties of 3–4+ often see higher zero-bonus rates.',
        good: 'A 15%+ gap for larger families highlights the need for split-booking tips or alert tracking.'
      }
    },
    pwa_display_mode: {
      he: {
        title: 'אופן פתיחה (PWA מול דפדפן)',
        what: 'מודד כמה ביקורים נפתחו כאפליקציה מותקנת ממסך הבית (standalone PWA) לעומת דפדפן רגיל.',
        how: 'מבוסס על שדה display_mode הנשלח מהדפדפן בעת הכניסה.',
        good: 'נתח של 15% ומעלה ב-PWA הוא סימן חזק במיוחד לחזרתיות ונאמנות.'
      },
      en: {
        title: 'Display mode (PWA vs. browser)',
        what: 'Measures visits opened from an installed home-screen app (standalone PWA) vs. a regular browser tab.',
        how: 'Derived from the browser display_mode telemetry field captured on visit.',
        good: '15%+ standalone PWA share is a strong loyalty and repeat-usage signal.'
      }
    },
    inventory_freshness: {
      he: {
        title: 'בריאות סנכרון מלאי אל על',
        what: 'מציג כמה טיסות בונוס חיות יש במלאי ומתי בוצע הסנכרון האחרון.',
        how: 'סטטוס ״מלאי מיושן״ נדלק כשגיל הסנכרון חורג מחלון הטריות המוגדר במערכת.',
        good: 'שמרו על סטטוס ״מלאי מעודכן״ כדי שחיפושים והתראות יתבססו על זמינות אמיתית.'
      },
      en: {
        title: 'EL AL inventory freshness',
        what: 'Shows total live bonus flights cached and when the last live inventory sync completed.',
        how: 'Switches to stale status once sync age exceeds the configured freshness window.',
        good: 'Keep inventory fresh so searches and Bonus Hunter alerts reflect real seat availability.'
      }
    },
    tuesday_lift_badge: {
      he: {
        title: 'אפקט יום ג׳ (מבצע 50%)',
        what: 'משווה את היקף החיפושים ביום שלישי (יום מבצע 50% נקודות של אל על) לממוצע 6 יתר ימי השבוע.',
        how: 'אחוז השינוי של חיפושי יום שלישי לעומת הממוצע היומי של ימי א׳, ב׳, ד׳, ה׳, ו׳ וש׳ לפי שעון ישראל.',
        good: 'עלייה של 20%+ מוכיחה שהבאנר והמבצע מושכים ביקוש מרוכז ביום ג׳.'
      },
      en: {
        title: 'Tuesday 50% deal lift',
        what: 'Compares Tuesday search volume (EL AL 50% points deal day) against the 6-day average.',
        how: 'Percentage lift of Israel-time Tuesday searches vs. the daily average across the other 6 weekdays.',
        good: 'A +20% or higher lift confirms strong Tuesday promo pull.'
      }
    },
    weekday_clicks_arrow: {
      he: {
        title: 'דופק פעילות שבועי ומספרי ↗',
        what: 'מציג כמה חיפושים בוצעו בכל יום בשבוע, ובשורה התחתונה (↗) כמה מעברים לאל על נרשמו באותו יום.',
        how: 'כל האירועים מומרים לשעון ישראל (Asia/Jerusalem) כדי לשקף את סדר השבוע המקומי (א׳–ש׳).',
        good: 'עוזר לזהות ימים עם הרבה חיפושים ומעט מעברים ולהתאים תזמון סנכרונים ומבצעים.'
      },
      en: {
        title: 'Weekday activity pulse & ↗ clicks',
        what: 'Shows daily search bars across the week plus outbound EL AL clicks (↗) below each weekday.',
        how: 'Events are converted to Israel local time (Asia/Jerusalem) aligned to the Sun–Sat week.',
        good: 'Spot days with high searches and strong booking conversion to plan sync timing.'
      }
    },
    hourly_heat_strip: {
      he: {
        title: 'פס חום שעתי (00–23)',
        what: 'עוצמת החיפושים בכל שעה ביממה לפי שעון ישראל (Asia/Jerusalem).',
        how: 'צובע כל שעה לפי יחס החיפושים לשעת השיא — ככל שהצבע בהיר/מוזהב יותר כך הביקוש גבוה יותר.',
        good: 'מומלץ לתזמן סנכרון מלאי שעה לפני שעת השיא כדי שהגולשים יפגשו נתונים טריים.'
      },
      en: {
        title: '24-hour demand heat strip',
        what: 'Search intensity for every hour of the day in Israel time (Asia/Jerusalem).',
        how: 'Shades each hour relative to the peak hour — brighter cyan and gold indicate peak demand.',
        good: 'Schedule inventory syncs roughly one hour before peak traffic for freshest availability.'
      }
    },
    devices_panel: {
      he: {
        title: 'מכשירים, דפדפן, PWA ושפת ממשק',
        what: 'פילוח המבקרים האורגניים לפי סוג מסך (מובייל/דסקטופ/טאבלט), שפת ממשק, דפדפן מוביל ושימוש ב-PWA.',
        how: 'מחושב מתוך ביקורי page_visit בטווח הנבחר לפי רוחב המסך (viewport), שפת הממשק ו-User-Agent.',
        good: 'רוב מובייל גבוה מדגיש את החשיבות של חוויה מהירה ונוחה ביד אחת.'
      },
      en: {
        title: 'Devices, browser, PWA & language',
        what: 'Breakdown of organic visitors by screen size, interface language, top browser, and installed PWA share.',
        how: 'Computed from page_visit events in the selected range using viewport bucket, locale, and User-Agent.',
        good: 'A strong mobile share emphasizes keeping single-hand mobile search fast and clean.'
      }
    },
    popular_holidays: {
      he: {
        title: 'חגים מבוקשים',
        what: 'החגים או סוגי החיפוש (כגון תאריכים מדויקים או סופ״שים) שקיבלו את מירב החיפושים בטווח.',
        how: 'סופר חיפושים יזומים (ללא autoload) ומקבץ לפי קוד חג או תאריכים מדויקים.',
        good: 'עוזר לזהות איזה חג קרוב צובר ביקוש כדי לוודא שטווח הסנכרון מכסה אותו.'
      },
      en: {
        title: 'Popular holidays',
        what: 'Holidays and search intents (such as specific dates or weekend getaways) with the most searches.',
        how: 'Counts user-initiated searches (excluding autoload) grouped by holiday code or specific dates.',
        good: 'Helps prioritize upcoming holiday windows in your inventory sync schedule.'
      }
    },
    smtp_deliveries_panel: {
      he: {
        title: 'שליחות מייל SMTP',
        what: 'מעקב מלא אחר מסירת מיילי ההתראה של צייד הבונוסים בטווח הנבחר ובמצטבר מאז ומעולם.',
        how: 'נשלף ישירות מיומן alert_deliveries (שאינו נמחק באיפוס אירועי אנליטיקס) ומכבד החרגת מנהלים.',
        good: 'שמרו על אחוז הצלחת SMTP של 95%+ ו-0 כשלים חוזרים.'
      },
      en: {
        title: 'SMTP email deliveries',
        what: 'Delivery audit of Bonus Hunter alert emails in the selected range vs. all-time totals.',
        how: 'Queried directly from alert_deliveries (preserved across analytics event resets) respecting admin exclusion.',
        good: 'Target 95%+ SMTP delivery success with zero recurring failures.'
      }
    },
    top_tracked_dests: {
      he: {
        title: 'יעדים הכי נעקבים בטווח',
        what: 'היעדים שעליהם משתמשים פתחו צידים בצייד הבונוסים בטווח הזמן הנבחר.',
        how: 'מסנן צידים לפי תאריך יצירה (created_at) בטווח; עברו ל-״כל הזמן״ כדי לראות את כל הצידים אי פעם.',
        good: 'יעדים עם הרבה צידים פעילים מייצגים ביקוש אמיתי גבוה במיוחד.'
      },
      en: {
        title: 'Top tracked destinations in range',
        what: 'Destinations for which users created Bonus Hunter alerts within the selected date range.',
        how: 'Filtered by alert creation date (created_at); switch to All Time to view cumulative tracked demand.',
        good: 'Routes with many active alerts signal strong unmet booking intent.'
      }
    },
    top_tracked_holidays: {
      he: {
        title: 'חגים הכי נעקבים בטווח',
        what: 'החגים או התקופות שעליהם נפתחו צידים בצייד הבונוסים בטווח הזמן הנבחר.',
        how: 'מסנן צידים לפי תאריך יצירה (created_at) בטווח; עברו ל-״כל הזמן״ לצפייה מצטברת.',
        good: 'מציף אילו חופשות עתידיות מעניינות משתמשים עד כדי פתיחת מעקב.'
      },
      en: {
        title: 'Top tracked holidays in range',
        what: 'Holidays and periods targeted by Bonus Hunter alerts created in the selected range.',
        how: 'Filtered by alert creation date (created_at); switch to All Time for cumulative demand.',
        good: 'Highlights which upcoming breaks motivate users to set persistent seat alerts.'
      }
    },
    users_total_registered: {
      he: {
        title: 'משתמשים רשומים (תמונת מצב חיה)',
        what: 'סך כל חשבונות ה-Google הרשומים במערכת נכון לרגע זה (ללא מנהלים כשהסינון פעיל).',
        how: 'ספירה חיה מטבלת users — אינה משתנה בין טווחי זמן כי היא משקפת את בסיס המשתמשים הכולל.',
        good: 'השוו לצד ״נרשמים חדשים בטווח״ כדי לעקוב אחרי קצב הצמיחה.'
      },
      en: {
        title: 'Registered users (live snapshot)',
        what: 'Total Google-authenticated accounts in the database right now (excluding admins when filtered).',
        how: 'Live snapshot from the users table — independent of the selected date range.',
        good: 'Track alongside New Users in Range to measure ongoing acquisition.'
      }
    },
    users_new_in_range: {
      he: {
        title: 'נרשמים חדשים בטווח',
        what: 'מספר המשתמשים החדשים שהתחברו לראשונה עם Google בתוך טווח התאריכים שנבחר.',
        how: 'סופר רשומות בטבלת users שתאריך יצירתן (created_at) נמצא בטווח הנבחר.',
        good: 'עלייה עקבית מעידה שהאורחים מוצאים ערך במועדפים ובצייד הבונוסים.'
      },
      en: {
        title: 'New users in range',
        what: 'Count of brand-new Google accounts created within the selected date range.',
        how: 'Counts rows in the users table whose created_at falls inside the active range.',
        good: 'Steady growth confirms guests see value in saving trips and creating alerts.'
      }
    },
    search_profile_panel: {
      he: {
        title: 'פרופיל חיפושים — לוח חופשות ונוסעים',
        what: 'משקף מי הקהל שמחפש באתר: ימי עבודה מול חופשות בתי ספר, וכמה נוסעים בכל חיפוש.',
        how: 'מחושב מכלל החיפושים היזומים (ללא autoload) בטווח הנבחר.',
        good: 'עוזר להתאים ברירות מחדל והסברים בממשק להרכב הנוסעים השכיח ביותר.'
      },
      en: {
        title: 'Search profile — calendar & party size',
        what: 'Shows who is searching: workplace vs. school calendar usage and traveler group sizes.',
        how: 'Aggregated across user-initiated searches (excluding autoload) in the selected range.',
        good: 'Guides UI defaults and 2+ seat messaging for your dominant audience segment.'
      }
    },
    browsers_pwa_panel: {
      he: {
        title: 'דפדפנים ושימוש באפליקציה (PWA)',
        what: 'התפלגות הדפדפנים של הגולשים ואחוז הביקורים שנפתחו מתוך האפליקציה המותקנת (PWA).',
        how: 'מבוסס על סיווג User-Agent ו-display_mode באירועי page_visit בטווח.',
        good: 'מסייע לתעדף בדיקות תאימות (למשל Chrome מול Safari ב-iOS) ולמדוד אימוץ PWA.'
      },
      en: {
        title: 'Browsers & installed PWA usage',
        what: 'Distribution of browser families and share of visits launched from the installed PWA.',
        how: 'Derived from User-Agent family classification and display_mode on page_visit events.',
        good: 'Helps prioritize browser QA (Chrome vs. iOS Safari) and monitor PWA retention.'
      }
    }
  };

  let atcTooltipEl = null;
  let atcTooltipActiveBtn = null;
  let atcTooltipHideTimer = null;
  let atcTooltipGlobalsBound = false;

  function isAtcDesktopHoverEnabled() {
    return Boolean(
      typeof window !== 'undefined' &&
        window.innerWidth > 768 &&
        window.matchMedia &&
        window.matchMedia('(hover: hover) and (pointer: fine)').matches
    );
  }

  function renderAtcTipBtn(tipKey, he) {
    const entry = ATC_METRIC_GLOSSARY[tipKey];
    const loc = entry ? (he ? entry.he : entry.en) : null;
    const label = loc && loc.title
      ? (he ? `הסבר על ${loc.title}` : `About ${loc.title}`)
      : (he ? 'הסבר על המדד' : 'Metric explanation');
    return `<button type="button" class="atc-tip-btn" data-atc-tip="${esc(tipKey)}" aria-label="${esc(label)}">ⓘ</button>`;
  }

  function ensureAtcFloatingTooltip() {
    if (atcTooltipEl && document.body.contains(atcTooltipEl)) {
      return atcTooltipEl;
    }
    let existing = document.getElementById('atc-floating-tooltip');
    if (!existing) {
      existing = document.createElement('div');
      existing.id = 'atc-floating-tooltip';
      existing.className = 'atc-floating-tooltip';
      existing.setAttribute('role', 'tooltip');
      existing.setAttribute('aria-hidden', 'true');
      document.body.appendChild(existing);
    }
    if (!existing._atcBoundSelfHover) {
      existing._atcBoundSelfHover = true;
      existing.addEventListener('mouseenter', () => {
        if (atcTooltipHideTimer) {
          clearTimeout(atcTooltipHideTimer);
          atcTooltipHideTimer = null;
        }
      });
      existing.addEventListener('mouseleave', (ev) => {
        const rel = ev.relatedTarget;
        if (rel && atcTooltipActiveBtn && (rel === atcTooltipActiveBtn || atcTooltipActiveBtn.contains(rel))) {
          return;
        }
        scheduleAtcTooltipHide();
      });
    }
    atcTooltipEl = existing;
    return atcTooltipEl;
  }

  function hideAtcTooltipImmediate() {
    if (atcTooltipHideTimer) {
      clearTimeout(atcTooltipHideTimer);
      atcTooltipHideTimer = null;
    }
    if (atcTooltipActiveBtn) {
      if (atcTooltipActiveBtn.getAttribute('aria-describedby') === 'atc-floating-tooltip') {
        atcTooltipActiveBtn.removeAttribute('aria-describedby');
      }
      atcTooltipActiveBtn = null;
    }
    if (atcTooltipEl) {
      atcTooltipEl.classList.remove('is-open');
      atcTooltipEl.setAttribute('aria-hidden', 'true');
      atcTooltipEl.style.visibility = '';
    }
  }

  function scheduleAtcTooltipHide() {
    if (atcTooltipHideTimer) clearTimeout(atcTooltipHideTimer);
    atcTooltipHideTimer = setTimeout(() => {
      atcTooltipHideTimer = null;
      hideAtcTooltipImmediate();
    }, 130);
  }

  function positionAtcTooltip(triggerBtn, tipEl) {
    if (!triggerBtn || !tipEl) return;
    const rect = triggerBtn.getBoundingClientRect();
    const vw = window.innerWidth || document.documentElement.clientWidth || 1280;
    const vh = window.innerHeight || document.documentElement.clientHeight || 800;
    const margin = 12;
    const gap = 8;

    const tipRect = tipEl.getBoundingClientRect();
    const tipW = Math.min(tipRect.width || 320, Math.max(200, vw - margin * 2));
    const tipH = tipRect.height || 140;

    let top = rect.bottom + gap;
    let placement = 'bottom';
    if (top + tipH > vh - margin && rect.top - gap - tipH >= margin) {
      top = rect.top - gap - tipH;
      placement = 'top';
    } else if (top + tipH > vh - margin) {
      top = Math.max(margin, vh - margin - tipH);
    }

    const rtl = isHe();
    let left = rtl ? rect.right - tipW : rect.left;
    const centeredLeft = rect.left + rect.width / 2 - tipW / 2;
    if (centeredLeft >= margin && centeredLeft + tipW <= vw - margin) {
      left = centeredLeft;
    } else {
      const maxLeft = Math.max(margin, vw - tipW - margin);
      left = Math.min(Math.max(margin, left), maxLeft);
    }

    tipEl.style.top = `${Math.round(top)}px`;
    tipEl.style.left = `${Math.round(left)}px`;
    tipEl.setAttribute('data-placement', placement);
  }

  function showAtcTooltip(triggerBtn) {
    if (!triggerBtn || !isAtcDesktopHoverEnabled()) return;
    const tipKey = triggerBtn.getAttribute('data-atc-tip');
    if (!tipKey) return;
    const entry = ATC_METRIC_GLOSSARY[tipKey];
    if (!entry) return;
    const he = isHe();
    const copy = he ? entry.he : entry.en;
    if (!copy) return;

    if (atcTooltipHideTimer) {
      clearTimeout(atcTooltipHideTimer);
      atcTooltipHideTimer = null;
    }

    const tipEl = ensureAtcFloatingTooltip();
    if (atcTooltipActiveBtn && atcTooltipActiveBtn !== triggerBtn) {
      if (atcTooltipActiveBtn.getAttribute('aria-describedby') === 'atc-floating-tooltip') {
        atcTooltipActiveBtn.removeAttribute('aria-describedby');
      }
    }
    atcTooltipActiveBtn = triggerBtn;
    triggerBtn.setAttribute('aria-describedby', 'atc-floating-tooltip');

    tipEl.setAttribute('dir', he ? 'rtl' : 'ltr');
    tipEl.innerHTML = `
      <div class="atc-tip-title">${esc(copy.title)}</div>
      <div class="atc-tip-section atc-tip-what">
        <span class="atc-tip-label">${he ? 'מה זה אומר' : 'What it means'}</span>
        <p>${esc(copy.what)}</p>
      </div>
      <div class="atc-tip-section atc-tip-how">
        <span class="atc-tip-label">${he ? 'איך מחושב' : 'How it is calculated'}</span>
        <p>${esc(copy.how)}</p>
      </div>
      ${
        copy.good
          ? `<div class="atc-tip-section atc-tip-good"><span class="atc-tip-label">${he ? 'מה תקין / טיפ' : 'Benchmark / tip'}</span><p>${esc(copy.good)}</p></div>`
          : ''
      }
    `;

    tipEl.style.visibility = 'hidden';
    tipEl.classList.add('is-open');
    tipEl.setAttribute('aria-hidden', 'false');
    positionAtcTooltip(triggerBtn, tipEl);
    tipEl.style.visibility = 'visible';
  }

  function bindAtcTooltipGlobalsOnce() {
    if (atcTooltipGlobalsBound) return;
    atcTooltipGlobalsBound = true;

    window.addEventListener('scroll', hideAtcTooltipImmediate, { capture: true, passive: true });
    window.addEventListener('resize', hideAtcTooltipImmediate);

    const viewHost = document.getElementById('m6-dedicated-view') || document;
    viewHost.addEventListener('mouseover', (ev) => {
      if (m6State.dedicatedView !== 'admin_analytics' || !isAtcDesktopHoverEnabled()) return;
      const btn = ev.target && typeof ev.target.closest === 'function' ? ev.target.closest('.atc-tip-btn') : null;
      if (!btn) return;
      if (btn === atcTooltipActiveBtn && atcTooltipEl && atcTooltipEl.classList.contains('is-open')) {
        if (atcTooltipHideTimer) {
          clearTimeout(atcTooltipHideTimer);
          atcTooltipHideTimer = null;
        }
        return;
      }
      showAtcTooltip(btn);
    });

    viewHost.addEventListener('mouseout', (ev) => {
      const btn = ev.target && typeof ev.target.closest === 'function' ? ev.target.closest('.atc-tip-btn') : null;
      if (!btn) return;
      const rel = ev.relatedTarget;
      if (rel && btn.contains(rel)) return;
      if (rel && atcTooltipEl && (rel === atcTooltipEl || atcTooltipEl.contains(rel))) {
        if (atcTooltipHideTimer) {
          clearTimeout(atcTooltipHideTimer);
          atcTooltipHideTimer = null;
        }
        return;
      }
      scheduleAtcTooltipHide();
    });

    viewHost.addEventListener('focusin', (ev) => {
      if (m6State.dedicatedView !== 'admin_analytics' || !isAtcDesktopHoverEnabled()) return;
      const btn = ev.target && typeof ev.target.closest === 'function' ? ev.target.closest('.atc-tip-btn') : null;
      if (!btn) return;
      showAtcTooltip(btn);
    });

    viewHost.addEventListener('focusout', (ev) => {
      const btn = ev.target && typeof ev.target.closest === 'function' ? ev.target.closest('.atc-tip-btn') : null;
      if (!btn) return;
      const rel = ev.relatedTarget;
      if (rel && atcTooltipEl && atcTooltipEl.contains(rel)) return;
      hideAtcTooltipImmediate();
    });

    viewHost.addEventListener('click', (ev) => {
      const btn = ev.target && typeof ev.target.closest === 'function' ? ev.target.closest('.atc-tip-btn') : null;
      if (!btn) return;
      ev.preventDefault();
      ev.stopPropagation();
      if (isAtcDesktopHoverEnabled()) {
        showAtcTooltip(btn);
      }
    });
  }

  function resetAdminAiBriefingState(opts) {
    const clearAutoKeys = Boolean(opts && opts.clearAutoKeys === true);
    stopAdminAiBriefingPoll();
    m6State.adminAiBriefingReqSeq = (m6State.adminAiBriefingReqSeq || 0) + 1;
    m6State.adminAiBriefing = null;
    m6State.adminAiBriefingKey = '';
    m6State.adminAiBriefingLoading = false;
    m6State.adminAiBriefingError = null;
    if (
      clearAutoKeys &&
      m6State.adminAiBriefingAutoTriggeredKeys &&
      typeof m6State.adminAiBriefingAutoTriggeredKeys.clear === 'function'
    ) {
      m6State.adminAiBriefingAutoTriggeredKeys.clear();
    }
  }

  function getActiveBriefingPayload(deterministicBriefingSafe, activeAiKey) {
    const aiResp =
      m6State.adminAiBriefing &&
      typeof m6State.adminAiBriefing === 'object' &&
      (!activeAiKey || m6State.adminAiBriefingKey === activeAiKey)
        ? m6State.adminAiBriefing
        : null;
    if (aiResp && aiResp.briefing && typeof aiResp.briefing === 'object') {
      return aiResp.briefing;
    }
    return deterministicBriefingSafe && typeof deterministicBriefingSafe === 'object'
      ? deterministicBriefingSafe
      : {};
  }

  function computeBriefingCounts(payload) {
    const safe = payload && typeof payload === 'object' ? payload : {};
    const items = Array.isArray(safe.items) ? safe.items : [];
    const raw = safe.counts && typeof safe.counts === 'object' ? safe.counts : null;
    return {
      total: Number(raw && raw.total != null ? raw.total : items.length),
      problem: Number(
        raw && raw.problem != null
          ? raw.problem
          : items.filter((it) => it && it.category === 'problem').length
      ),
      strength: Number(
        raw && raw.strength != null
          ? raw.strength
          : items.filter((it) => it && it.category === 'strength').length
      ),
      opportunity: Number(
        raw && raw.opportunity != null
          ? raw.opportunity
          : items.filter((it) => it && it.category === 'opportunity').length
      ),
      critical: Number(
        raw && raw.critical != null
          ? raw.critical
          : items.filter((it) => it && it.severity === 'critical').length
      )
    };
  }

  function computeBriefingBadgeTone(counts) {
    const c = counts && typeof counts === 'object' ? counts : { total: 0, problem: 0, critical: 0 };
    return c.critical > 0 || c.problem > 0
      ? 'is-alert'
      : c.total > 0
        ? 'is-positive'
        : 'is-muted';
  }

  function updateBriefingTabBadgeDom(viewEl, activePayload) {
    if (!viewEl) return;
    const badgeEl = viewEl.querySelector('#atc-tab-briefing-count');
    if (!badgeEl) return;
    const counts = computeBriefingCounts(activePayload);
    const tone = computeBriefingBadgeTone(counts);
    badgeEl.textContent = counts.total.toLocaleString();
    badgeEl.classList.remove('is-alert', 'is-positive', 'is-muted');
    badgeEl.classList.add(tone);
  }

  function formatAiBriefingTime(isoStr, he) {
    if (!isoStr) return '';
    const dt = new Date(isoStr);
    if (Number.isNaN(dt.getTime())) return '';
    try {
      const locale = he ? 'he-IL' : 'en-GB';
      const nowDay = new Intl.DateTimeFormat('en-CA', {
        timeZone: 'Asia/Jerusalem',
        year: 'numeric',
        month: '2-digit',
        day: '2-digit'
      }).format(new Date());
      const dtDay = new Intl.DateTimeFormat('en-CA', {
        timeZone: 'Asia/Jerusalem',
        year: 'numeric',
        month: '2-digit',
        day: '2-digit'
      }).format(dt);
      const hhmm = new Intl.DateTimeFormat(locale, {
        timeZone: 'Asia/Jerusalem',
        hour: '2-digit',
        minute: '2-digit',
        hour12: false
      }).format(dt);
      if (nowDay === dtDay) return hhmm;
      const ddm = new Intl.DateTimeFormat(locale, {
        timeZone: 'Asia/Jerusalem',
        day: '2-digit',
        month: '2-digit'
      }).format(dt);
      return `${ddm} ${hhmm}`;
    } catch (_e) {
      return dt.toTimeString().slice(0, 5);
    }
  }

  function formatAiFallbackReason(reasonCode, he) {
    const code = String(reasonCode || '').trim().toLowerCase();
    if (code === 'ai_not_configured') {
      return he ? 'ספק ה-AI אינו מוגדר בסביבה זו' : 'AI provider is not configured in this environment';
    }
    if (code === 'timeout') {
      return he ? 'קריאת המודל חרגה מזמן ההמתנה' : 'Model request timed out';
    }
    if (code === 'auth_error') {
      return he ? 'שגיאת הרשאה מול ספק ה-AI' : 'AI provider authentication error';
    }
    if (code === 'provider_http_error') {
      return he ? 'שגיאה זמנית בשירות ה-AI' : 'Temporary AI provider error';
    }
    if (code === 'invalid_response') {
      return he ? 'פלט המודל לא תאם לסכמה הנדרשת' : 'Model response did not match required schema';
    }
    return he ? 'שירות ה-AI אינו זמין זמנית' : 'AI service is temporarily unavailable';
  }

  function pulseAdminTargetElement(targetEl) {
    if (!targetEl) return;
    const reducedMotion = Boolean(
      window.matchMedia && window.matchMedia('(prefers-reduced-motion: reduce)').matches
    );
    if (typeof targetEl.scrollIntoView === 'function') {
      targetEl.scrollIntoView({ behavior: reducedMotion ? 'auto' : 'smooth', block: 'center' });
    }
    if (targetEl._atcPulseTimer) {
      clearTimeout(targetEl._atcPulseTimer);
      targetEl._atcPulseTimer = null;
    }
    targetEl.classList.remove('atc-panel-pulse');
    void targetEl.offsetWidth;
    targetEl.classList.add('atc-panel-pulse');
    targetEl._atcPulseTimer = setTimeout(() => {
      targetEl.classList.remove('atc-panel-pulse');
      targetEl._atcPulseTimer = null;
    }, 1800);
  }

  function renderAdminBriefingCardsHtml(briefingSafe, filterKey, he) {
    const allowedTabs = ['overview', 'alerts', 'audience', 'mailing', 'settings'];
    const allItems = Array.isArray(briefingSafe.items) ? briefingSafe.items : [];
    const totalCount = allItems.length;
    const hasSufficient = briefingSafe.has_sufficient_data !== false;
    const activeFilter = ['all', 'problem', 'strength', 'opportunity'].includes(filterKey) ? filterKey : 'all';
    const filtered = activeFilter === 'all'
      ? allItems
      : allItems.filter((item) => item && item.category === activeFilter);

    if (!filtered.length) {
      let emptyIcon = '✅';
      let emptyTitle = he ? 'הכול תקין בטווח זה!' : 'All clear in this range';
      let emptyDesc = he
        ? 'לא זוהו בעיות או חריגות בטווח הנבחר.'
        : 'No issues or anomalies were detected in the selected range.';
      if (activeFilter === 'problem') {
        emptyIcon = '✅';
        emptyTitle = he ? 'הכול תקין בטווח זה!' : 'No issues detected in this range';
        emptyDesc = he
          ? 'לא זוהו בעיות תפעוליות או דליפות במשפך בטווח הנבחר.'
          : 'No operational failures or funnel leaks were flagged in this period.';
      } else if (activeFilter === 'strength') {
        emptyIcon = '🚀';
        emptyTitle = he ? 'אין כרגע חוזקות בולטות בטווח זה' : 'No standout strengths flagged yet';
        emptyDesc = he
          ? 'כאשר יבלטו יעדים ממירים, קפיצת יום שלישי או מעורבות גבוהה, הם יופיעו כאן.'
          : 'Top-converting routes, Tuesday deal lifts, and loyalty signals will appear here as volume grows.';
      } else if (activeFilter === 'opportunity') {
        emptyIcon = '💡';
        emptyTitle = he ? 'אין הזדמנויות פתוחות כרגע' : 'No open growth opportunities right now';
        emptyDesc = he
          ? 'לא זוהו פערי צמיחה בולטים בטווח הנבחר.'
          : 'No major untapped growth signals were flagged for this range.';
      } else if (!hasSufficient) {
        emptyIcon = '🧭';
        emptyTitle = he ? 'אין התראות תפעוליות קריטיות' : 'No critical operational alerts';
        emptyDesc = he
          ? 'המערכת תקינה וממתינה לנפח ביקורים וחיפושים נוסף לפני הצגת מגמות.'
          : 'Operational health looks good while waiting for more traffic before flagging trends.';
      } else {
        emptyIcon = '🧭';
        emptyTitle = he ? 'המדדים מאוזנים בטווח שנבחר' : 'Metrics look balanced in this range';
        emptyDesc = he
          ? 'לא נרשמו ממצאים חריגים בטווח זה — נסו לבחון טווח רחב יותר לראייה ארוכת טווח.'
          : 'No notable anomalies were flagged — try a wider range for longer-term patterns.';
      }
      const showAllBtn = activeFilter !== 'all' && totalCount > 0
        ? `<button type="button" class="atc-btn atc-btn-sm" data-briefing-filter="all">${he ? 'הצג הכל' : 'Show all'}</button>`
        : '';
      return `
        <div class="atc-briefing-empty" role="status">
          <div class="atc-briefing-empty-icon" aria-hidden="true">${emptyIcon}</div>
          <div class="atc-briefing-empty-copy">
            <strong>${esc(emptyTitle)}</strong>
            <p>${esc(emptyDesc)}</p>
          </div>
          ${showAllBtn}
        </div>
      `;
    }

    const sevMeta = {
      critical: { cls: 'is-critical', he: 'קריטי', en: 'Critical', icon: '🚨' },
      warning: { cls: 'is-warning', he: 'דורש בדיקה', en: 'Needs attention', icon: '⚠️' },
      positive: { cls: 'is-positive', he: 'עובד מצוין', en: 'Working well', icon: '🚀' },
      opportunity: { cls: 'is-opportunity', he: 'הזדמנות', en: 'Opportunity', icon: '💡' }
    };

    return `
      <div class="atc-briefing-list">
        ${filtered
          .map((item) => {
            const sevKey = sevMeta[item.severity] ? item.severity : 'opportunity';
            const meta = sevMeta[sevKey];
            const titleText = he ? item.title_he || item.title_en : item.title_en || item.title_he;
            const bodyText = he ? item.body_he || item.body_en : item.body_en || item.body_he;
            const actionText = he ? item.action_he || item.action_en : item.action_en || item.action_he;
            const badgeText = item.metric_badge ? String(item.metric_badge) : '';
            const targetTab = String(item.target_tab || '').trim();
            const targetEl = String(item.target_element_id || '').trim();
            const canJump = allowedTabs.includes(targetTab);
            const jumpLabel =
              targetTab === 'mailing'
                ? (he ? 'פתח בסטודיו הדיוור ←' : 'Open in Mailing Studio →')
                : (he ? 'הצג נתונים ←' : 'View data →');
            return `
              <article class="atc-briefing-card ${meta.cls}" data-briefing-rule="${esc(item.rule || item.id || '')}">
                <div class="atc-briefing-card-head">
                  <div class="atc-briefing-head-main">
                    <span class="atc-briefing-sev-pill ${meta.cls}">${meta.icon} ${esc(he ? meta.he : meta.en)}</span>
                    <h4 class="atc-briefing-title">${esc(titleText)}</h4>
                  </div>
                  ${badgeText ? `<span class="atc-briefing-badge m6-num" dir="ltr">${esc(badgeText)}</span>` : ''}
                </div>
                <p class="atc-briefing-body">${esc(bodyText)}</p>
                <div class="atc-briefing-footer">
                  <div class="atc-briefing-action">
                    <span class="atc-briefing-action-label">${he ? 'פעולה מומלצת:' : 'Recommended action:'}</span>
                    <span>${esc(actionText)}</span>
                  </div>
                  ${
                    canJump
                      ? `<button type="button" class="atc-btn atc-btn-sm atc-briefing-jump-btn" data-briefing-jump-tab="${esc(targetTab)}" data-briefing-jump-el="${esc(targetEl)}">${esc(jumpLabel)}</button>`
                      : ''
                  }
                </div>
              </article>
            `;
          })
          .join('')}
      </div>
    `;
  }

  function renderAdminBriefingTabHtml(ctx) {
    const {
      deterministicBriefing,
      aiResp,
      aiKey,
      r,
      isAllTimeRange,
      uniqueOrganicVal,
      totalSearchesVal,
      filterKey,
      isLoading,
      errorMsg,
      he
    } = ctx;

    const allowedTabs = ['overview', 'alerts', 'audience', 'mailing', 'settings'];
    const validCampaignTypes = ['tuesday_deal', 'heatmap_hot_drop', 'holiday_radar', 'weekend_escape', 'opt_in_invite'];
    const activeBriefing = getActiveBriefingPayload(deterministicBriefing, aiKey);
    const counts = computeBriefingCounts(activeBriefing);
    const activeFilter = ['all', 'problem', 'strength', 'opportunity'].includes(filterKey) ? filterKey : 'all';

    const hasAiRespObj = Boolean(aiResp && typeof aiResp === 'object');
    const aiConfigured = hasAiRespObj ? aiResp.ai_configured !== false : true;
    const effectiveLoading = Boolean(isLoading || (hasAiRespObj && aiResp.in_progress === true));
    const isAiLive = Boolean(activeBriefing && activeBriefing.source === 'ai' && !activeBriefing.is_fallback);
    const isFallbackPayload = Boolean(activeBriefing && activeBriefing.is_fallback === true);
    const isStale = Boolean(hasAiRespObj && aiResp.is_stale === true);
    const modelName = String(
      (activeBriefing && activeBriefing.model) ||
      (hasAiRespObj && aiResp.model) ||
      'gemini-3.8-flash'
    ).trim();
    const updatedStr = formatAiBriefingTime(activeBriefing && activeBriefing.generated_at, he);

    const headerTitleHtml =
      isAiLive || (aiConfigured && !isFallbackPayload && !errorMsg)
        ? `✨ ${he ? 'תדריך מנהלים · Gemini AI' : 'Executive Brief · Gemini AI'}`
        : `💡 ${he ? 'תובנות והמלצות · אותות תפעוליים' : 'Executive Brief · Operational Signals'}`;

    let metaPillHtml = '';
    if (effectiveLoading && !isAiLive) {
      metaPillHtml = `<span class="atc-ai-meta-pill" id="atc-ai-meta-pill"><span class="m6-num" dir="ltr">${esc(modelName)}</span> · ${he ? 'מנתח לעומק ברקע...' : 'Deep analysis running...'}</span>`;
    } else if (isAiLive) {
      const staleTag = isStale ? (he ? ' · מיושן' : ' · Stale') : '';
      const timePart = updatedStr
        ? (he ? `עודכן ב־${updatedStr}` : `Updated ${updatedStr}`)
        : (he ? 'מוכן' : 'Ready');
      metaPillHtml = `<span class="atc-ai-meta-pill ${isStale ? 'is-stale' : ''}" id="atc-ai-meta-pill"><span class="m6-num" dir="ltr">${esc(modelName)}</span> · ${esc(timePart)}${esc(staleTag)}</span>`;
    } else if (isFallbackPayload || !aiConfigured || errorMsg) {
      metaPillHtml = `<span class="atc-ai-meta-pill is-fallback" id="atc-ai-meta-pill">${he ? 'אותות תפעוליים ישירים' : 'Direct operational signals'}</span>`;
    } else if (aiConfigured) {
      metaPillHtml = `<span class="atc-ai-meta-pill" id="atc-ai-meta-pill"><span class="m6-num" dir="ltr">${esc(modelName)}</span> · ${he ? 'מוכן להפקה' : 'Ready to generate'}</span>`;
    }

    const briefingSummaryLine = he
      ? `${counts.problem} בעיות · ${counts.strength} חוזקות · ${counts.opportunity} הזדמנויות בטווח הנבחר`
      : `${counts.problem} issues · ${counts.strength} strengths · ${counts.opportunity} opportunities in range`;

    const briefingFiltersSpec = [
      ['all', he ? 'הכל' : 'All', counts.total],
      ['problem', he ? '⚠️ בעיות' : '⚠️ Issues', counts.problem],
      ['strength', he ? '🚀 עובד טוב' : '🚀 Working well', counts.strength],
      ['opportunity', he ? '💡 הזדמנויות' : '💡 Opportunities', counts.opportunity]
    ];

    const refreshDisabled = Boolean(effectiveLoading || !aiConfigured);
    const refreshBtnLabel = effectiveLoading
      ? (he ? '⏳ מנתח ברקע...' : '⏳ Analyzing in background...')
      : (he ? '↻ הפק תדריך מחדש' : '↻ Regenerate brief');

    const loadingHtml = effectiveLoading
      ? `
        <section class="atc-panel atc-ai-loading-state" id="atc-ai-loading-state" role="status" aria-live="polite">
          <div class="atc-ai-spinner" aria-hidden="true"></div>
          <div class="atc-ai-loading-copy">
            <strong>${he ? '✨ Gemini 3.8 Flash מנתח לעומק ברקע...' : '✨ Gemini 3.8 Flash is running deep analysis in the background...'}</strong>
            <p>${he ? 'אפשר לעבור חופשי לטאבים אחרים או למתכנן — התדריך יישמר אוטומטית עם הסיום (לרוב 30–90 שניות).' : 'You can freely switch tabs or return to the planner — the brief saves automatically when ready (typically 30–90s).'}</p>
          </div>
        </section>
      `
      : '';

    const showFallbackBanner = !effectiveLoading && (Boolean(errorMsg) || isFallbackPayload || !aiConfigured);
    let fallbackBannerHtml = '';
    if (showFallbackBanner) {
      let fbTitle = he ? 'מוצגים האותות התפעוליים הישירים' : 'Showing direct operational signals';
      let fbDesc = '';
      if (!aiConfigured) {
        fbTitle = he ? 'מצב אותות תפעוליים ישירים' : 'Direct operational signals mode';
        fbDesc = he
          ? 'שירות Gemini AI אינו מוגדר בסביבה זו — מוצגים ממצאי הניטור הדטרמיניסטיים מהנתונים החיים.'
          : 'Gemini AI is not configured in this environment — displaying live deterministic operational signals.';
      } else if (errorMsg) {
        fbTitle = he ? 'תדריך ה-AI לא נטען כרגע' : 'AI briefing unavailable right now';
        fbDesc = he
          ? `מוצגים האותות התפעוליים הישירים מהנתונים החיים (${errorMsg}).`
          : `Displaying live deterministic operational signals (${errorMsg}).`;
      } else {
        const reasonTxt = formatAiFallbackReason(activeBriefing && activeBriefing.fallback_reason, he);
        fbTitle = he ? 'מצב גיבוי תפעולי פעיל' : 'Operational fallback active';
        fbDesc = he
          ? `מוצגים האותות התפעוליים הישירים מהנתונים החיים (${reasonTxt}).`
          : `Displaying live deterministic operational signals (${reasonTxt}).`;
      }
      fallbackBannerHtml = `
        <section class="atc-ai-fallback-banner" id="atc-ai-fallback-banner" role="status">
          <div class="atc-ai-fallback-copy">
            <strong>${esc(fbTitle)}</strong>
            <p>${esc(fbDesc)}</p>
          </div>
          ${
            aiConfigured
              ? `<button type="button" class="atc-btn atc-btn-sm" data-ai-briefing-retry="1">${he ? '↻ נסה שוב' : '↻ Try again'}</button>`
              : ''
          }
        </section>
      `;
    }

    const briefingHasSufficient = activeBriefing.has_sufficient_data !== false;
    const briefingSample =
      activeBriefing.sample_stats && typeof activeBriefing.sample_stats === 'object'
        ? activeBriefing.sample_stats
        : { visitors: uniqueOrganicVal, searches: totalSearchesVal };
    const showSwitch30d = r !== '30d' && r !== '90d' && !isAllTimeRange;
    const showSwitchAll = !isAllTimeRange;
    const briefingLowVolHtml = !briefingHasSufficient
      ? `
        <section class="atc-briefing-lowvol" id="atc-briefing-lowvol-banner" role="status">
          <div class="atc-briefing-lowvol-copy">
            <strong>🧭 ${
              isAllTimeRange
                ? (he ? 'המערכת עדיין אוספת נתונים ראשוניים' : 'Still collecting initial activity data')
                : (he ? 'נפח נתונים נמוך בטווח הנבחר' : 'Low traffic volume in this range')
            }</strong>
            <p>${
              isAllTimeRange
                ? (he
                    ? `נמדדו עד כה <span class="m6-num" dir="ltr">${Number(briefingSample.visitors || 0).toLocaleString()}</span> מבקרים ו-<span class="m6-num" dir="ltr">${Number(briefingSample.searches || 0).toLocaleString()}</span> חיפושים — מגמות סטטיסטיות יוצגו אוטומטית עם הצטברות פעילות. התראות תפעוליות קריטיות (מלאי מיושן, כשלי SMTP ודיווחי באג) ממשיכות להופיע כאן.`
                    : `Recorded <span class="m6-num" dir="ltr">${Number(briefingSample.visitors || 0).toLocaleString()}</span> visitors and <span class="m6-num" dir="ltr">${Number(briefingSample.searches || 0).toLocaleString()}</span> searches so far — trend rules unlock automatically as volume grows. Critical operational alerts still appear here.`)
                : (he
                    ? `בטווח זה נרשמו <span class="m6-num" dir="ltr">${Number(briefingSample.visitors || 0).toLocaleString()}</span> מבקרים ו-<span class="m6-num" dir="ltr">${Number(briefingSample.searches || 0).toLocaleString()}</span> חיפושים — מעט מדי לניתוח מגמות מהימן (התראות תפעוליות קריטיות עדיין מוצגות).`
                    : `Only <span class="m6-num" dir="ltr">${Number(briefingSample.visitors || 0).toLocaleString()}</span> visitors and <span class="m6-num" dir="ltr">${Number(briefingSample.searches || 0).toLocaleString()}</span> searches in this window — too small for reliable trend signals (critical operational alerts remain active).`)
            }</p>
          </div>
          ${
            showSwitch30d || showSwitchAll
              ? `
                <div class="atc-briefing-lowvol-actions">
                  ${showSwitch30d ? `<button type="button" class="atc-btn atc-btn-sm" data-briefing-switch-range="30d">${he ? 'עבור ל-30 ימים' : 'Switch to 30 days'}</button>` : ''}
                  ${showSwitchAll ? `<button type="button" class="atc-btn atc-btn-sm" data-briefing-switch-range="all">${he ? 'עבור לכל הזמן' : 'Switch to all time'}</button>` : ''}
                </div>
              `
              : ''
          }
        </section>
      `
      : '';

    const execHeadline = String(
      he
        ? activeBriefing.executive_headline_he || activeBriefing.executive_headline_en || ''
        : activeBriefing.executive_headline_en || activeBriefing.executive_headline_he || ''
    ).trim();
    const topAction =
      activeBriefing.top_priority_action && typeof activeBriefing.top_priority_action === 'object'
        ? activeBriefing.top_priority_action
        : null;
    const topActionTitle = topAction
      ? String(he ? topAction.title_he || topAction.title_en || '' : topAction.title_en || topAction.title_he || '').trim()
      : '';
    const topActionBody = topAction
      ? String(he ? topAction.action_he || topAction.action_en || '' : topAction.action_en || topAction.action_he || '').trim()
      : '';
    const topActionTab = topAction ? String(topAction.target_tab || '').trim() : '';
    const topActionEl = topAction ? String(topAction.target_element_id || '').trim() : '';
    const topActionCanJump = allowedTabs.includes(topActionTab);
    const topActionJumpLabel =
      topActionTab === 'mailing'
        ? (he ? 'פתח בסטודיו הדיוור ←' : 'Open in Mailing Studio →')
        : (he ? 'הצג נתונים ←' : 'View data →');

    let heroHtml = '';
    if (execHeadline || topActionTitle || topActionBody) {
      heroHtml = `
        <section class="atc-panel atc-ai-hero" id="atc-ai-briefing-hero">
          ${
            execHeadline
              ? `
                <div class="atc-ai-hero-lead">
                  <span class="atc-ai-hero-kicker">${he ? 'שורה תחתונה למנהל' : 'Executive takeaway'}</span>
                  <p class="atc-ai-hero-headline">${esc(execHeadline)}</p>
                </div>
              `
              : ''
          }
          ${
            topActionTitle || topActionBody
              ? `
                <div class="atc-ai-priority-strip" id="atc-ai-priority-strip">
                  <div class="atc-ai-priority-body">
                    <span class="atc-ai-priority-label">${he ? 'פעולה #1 להיום' : 'Top priority today'}</span>
                    ${topActionTitle ? `<strong class="atc-ai-priority-title">${esc(topActionTitle)}</strong>` : ''}
                    ${topActionBody ? `<p class="atc-ai-priority-text">${esc(topActionBody)}</p>` : ''}
                  </div>
                  ${
                    topActionCanJump
                      ? `<button type="button" class="atc-btn atc-btn-sm atc-briefing-jump-btn atc-ai-priority-jump" data-briefing-jump-tab="${esc(topActionTab)}" data-briefing-jump-el="${esc(topActionEl)}">${esc(topActionJumpLabel)}</button>`
                      : ''
                  }
                </div>
              `
              : ''
          }
        </section>
      `;
    }

    const camp =
      activeBriefing.campaign_idea && typeof activeBriefing.campaign_idea === 'object'
        ? activeBriefing.campaign_idea
        : null;
    const campTitle = camp
      ? String(he ? camp.title_he || camp.title_en || '' : camp.title_en || camp.title_he || '').trim()
      : '';
    const campRationale = camp
      ? String(he ? camp.rationale_he || camp.rationale_en || '' : camp.rationale_en || camp.rationale_he || '').trim()
      : '';
    const campHook = camp ? String(camp.suggested_hook_he || '').trim() : '';
    const rawCampType = camp ? String(camp.suggested_campaign_type || '').trim() : '';
    const campType = validCampaignTypes.includes(rawCampType) ? rawCampType : 'heatmap_hot_drop';

    const campaignHtml =
      camp && (campTitle || campRationale)
        ? `
          <section class="atc-panel atc-ai-campaign-card" id="atc-ai-campaign-idea">
            <div class="atc-ai-campaign-copy">
              <span class="atc-ai-campaign-kicker">✉️ ${he ? 'רעיון לקמפיין / ניוזלטר הבא' : 'Next campaign / newsletter idea'}</span>
              ${campTitle ? `<h4 class="atc-ai-campaign-title">${esc(campTitle)}</h4>` : ''}
              ${campRationale ? `<p class="atc-ai-campaign-rationale">${esc(campRationale)}</p>` : ''}
              ${
                campHook
                  ? `<div class="atc-ai-campaign-hook"><span class="atc-ai-campaign-hook-label">${he ? 'הצעת כותרת:' : 'Suggested subject:'}</span> <strong dir="auto">${esc(campHook)}</strong></div>`
                  : ''
              }
            </div>
            <div class="atc-ai-campaign-cta">
              <button
                type="button"
                class="atc-btn atc-btn-primary-gold"
                id="atc-ai-campaign-jump-btn"
                data-ai-campaign-type="${esc(campType)}"
                data-ai-campaign-hook="${esc(campHook)}"
              >${he ? 'פתח בסטודיו הדיוור ←' : 'Open in Mailing Studio →'}</button>
            </div>
          </section>
        `
        : '';

    const suppressCardsWhileInitialLoading = Boolean(effectiveLoading && !isAiLive);

    return `
      <section class="atc-panel atc-briefing-header" id="atc-briefing-header">
        <div class="atc-briefing-header-top">
          <div class="atc-briefing-header-copy">
            <div class="atc-briefing-title-row">
              <h3 class="atc-panel-title" style="margin:0;">${headerTitleHtml}</h3>
              ${metaPillHtml}
            </div>
            <p class="atc-briefing-sub">${esc(briefingSummaryLine)}</p>
          </div>
          <div class="atc-ai-header-actions">
            <button
              type="button"
              class="atc-btn atc-btn-sm atc-ai-refresh-btn"
              id="atc-ai-briefing-refresh"
              ${refreshDisabled ? 'disabled' : ''}
              ${!aiConfigured ? `title="${esc(he ? 'ספק ה-AI אינו מוגדר בסביבה זו' : 'AI provider is not configured in this environment')}"` : ''}
            >${esc(refreshBtnLabel)}</button>
          </div>
        </div>
        <div class="atc-briefing-filters" role="group" aria-label="${he ? 'סינון לפי קטגוריה' : 'Filter by category'}">
          ${briefingFiltersSpec
            .map(([fk, flabel, fcnt]) => {
              const isOn = activeFilter === fk;
              return `<button type="button" class="atc-briefing-filter-btn ${isOn ? 'is-active' : ''}" data-briefing-filter="${fk}" aria-pressed="${isOn ? 'true' : 'false'}">${esc(flabel)} <span class="atc-briefing-filter-cnt m6-num" dir="ltr">(${fcnt})</span></button>`;
            })
            .join('')}
        </div>
      </section>
      ${loadingHtml}
      ${fallbackBannerHtml}
      ${suppressCardsWhileInitialLoading ? '' : heroHtml}
      ${suppressCardsWhileInitialLoading ? '' : briefingLowVolHtml}
      <div id="atc-briefing-list-wrap">
        ${suppressCardsWhileInitialLoading ? '' : renderAdminBriefingCardsHtml(activeBriefing, activeFilter, he)}
      </div>
      ${suppressCardsWhileInitialLoading ? '' : campaignHtml}
    `;
  }

  function stopAdminMailingPoll() {
    if (m6State.adminMailingPollTimer) {
      clearTimeout(m6State.adminMailingPollTimer);
      m6State.adminMailingPollTimer = null;
    }
  }

  function stopAdminAiBriefingPoll() {
    if (m6State.adminAiBriefingPollTimer) {
      clearTimeout(m6State.adminAiBriefingPollTimer);
      m6State.adminAiBriefingPollTimer = null;
    }
  }

  async function renderAdminAnalyticsView(opts) {
    const viewEl = document.getElementById('m6-dedicated-view');
    if (!viewEl) return;
    hideAtcTooltipImmediate();
    const forceFetch = Boolean(opts && opts.forceFetch === true);
    if (forceFetch) {
      m6State.adminBriefingFilter = 'all';
    }
    m6State.adminRenderSeq = (m6State.adminRenderSeq || 0) + 1;
    const mySeq = m6State.adminRenderSeq;
    const he = isHe();
    document.body.classList.add('m6-dedicated-active');
    viewEl.removeAttribute('hidden');
    syncNavActiveStates();

    const r = m6State.adminRange || '1d';
    const urlParams = new URLSearchParams(window.location.search || '');
    const tueAsOf = urlParams.get('tuesday_now') || urlParams.get('as_of') || '';
    const tueQs = tueAsOf ? `?as_of=${encodeURIComponent(tueAsOf)}` : '';

    const alreadyMounted = Boolean(viewEl.querySelector('#admin-analytics-view'));
    const initialSettingsNeeded = !m6State.adminSettingsLoaded;

    try {
      // Zero race condition: hydrate persisted admin settings FIRST before issuing analytics GETs
      let settingsResp = m6State.adminSettingsData;
      if (initialSettingsNeeded || forceFetch) {
        if (!alreadyMounted) {
          viewEl.innerHTML = `<div class="admin-analytics-shell"><div class="atc-container"><div class="atc-panel">${he ? 'טוען טלמטריית ניהול...' : 'Loading admin telemetry...'}</div></div></div>`;
        } else {
          const refBtn = viewEl.querySelector('#atc-refresh-btn');
          if (refBtn) refBtn.disabled = true;
        }
        try {
          const fetchedSettings = await apiReq('GET', '/api/v1/admin/settings');
          if (mySeq !== m6State.adminRenderSeq || m6State.dedicatedView !== 'admin_analytics') return;
          if (fetchedSettings && typeof fetchedSettings === 'object') {
            settingsResp = fetchedSettings;
            m6State.adminSettingsData = fetchedSettings;
            const sObj = fetchedSettings.settings && typeof fetchedSettings.settings === 'object' ? fetchedSettings.settings : null;
            if (sObj && typeof sObj.analytics_default_exclude_admin === 'boolean') {
              m6State.adminExcludeAdmin = Boolean(sObj.analytics_default_exclude_admin);
            } else if (initialSettingsNeeded) {
              m6State.adminExcludeAdmin = true;
            }
            m6State.adminSettingsLoaded = true;
          }
        } catch (sErr) {
          if (sErr && (sErr.status === 401 || sErr.status === 403)) {
            throw sErr;
          }
          if (initialSettingsNeeded) {
            m6State.adminExcludeAdmin = true;
            m6State.adminSettingsLoaded = true;
          }
        }
      }

      const exAdm = m6State.adminExcludeAdmin ? '1' : '0';
      const aiKey = `${r}|${exAdm}`;
      const cacheKey = `${r}|${exAdm}|${tueAsOf}`;
      const canUseCache = !forceFetch && m6State.adminDataCache && m6State.adminDataCache.key === cacheKey;

      if (aiKey !== m6State.adminAiBriefingKey || forceFetch) {
        stopAdminAiBriefingPoll();
        m6State.adminAiBriefingReqSeq = (m6State.adminAiBriefingReqSeq || 0) + 1;
        m6State.adminAiBriefingLoading = false;
        m6State.adminAiBriefingError = null;
      }

      if (!canUseCache) {
        if (!alreadyMounted) {
          viewEl.innerHTML = `<div class="admin-analytics-shell"><div class="atc-container"><div class="atc-panel">${he ? 'טוען טלמטריית ניהול...' : 'Loading admin telemetry...'}</div></div></div>`;
        } else {
          const refBtn = viewEl.querySelector('#atc-refresh-btn');
          if (refBtn) refBtn.disabled = true;
        }
      }

      let summary;
      let funnel;
      let zr;
      let alertsData;
      let audienceData;
      let briefingData;
      let aiBriefingResp;
      let tuesdayFeat;
      let mailOverview;
      let bonusSyncResp;
      let updatedTimeStr;

      if (canUseCache) {
        ({ summary, funnel, zr, alertsData, audienceData, briefingData, aiBriefingResp, tuesdayFeat, mailOverview, bonusSyncResp, updatedTimeStr } = m6State.adminDataCache);
        if (m6State.adminMailingOverview) {
          mailOverview = m6State.adminMailingOverview;
        }
        if (m6State.adminAiBriefingKey === aiKey && m6State.adminAiBriefing) {
          aiBriefingResp = m6State.adminAiBriefing;
        } else {
          m6State.adminAiBriefing = aiBriefingResp && typeof aiBriefingResp === 'object' ? aiBriefingResp : null;
          m6State.adminAiBriefingKey = aiKey;
        }
      } else {
        // Never swallow 401/403 on the 6 core analytics endpoints; auxiliary endpoints fail gracefully
        [summary, funnel, zr, alertsData, audienceData, briefingData, aiBriefingResp, tuesdayFeat, mailOverview, bonusSyncResp] = await Promise.all([
          apiReq('GET', `/api/v1/admin/analytics/summary?range=${encodeURIComponent(r)}&exclude_admin=${exAdm}`),
          apiReq('GET', `/api/v1/admin/analytics/funnel?range=${encodeURIComponent(r)}&exclude_admin=${exAdm}`),
          apiReq('GET', `/api/v1/admin/analytics/zero-results?range=${encodeURIComponent(r)}&exclude_admin=${exAdm}&limit=25`),
          apiReq('GET', `/api/v1/admin/analytics/alerts?range=${encodeURIComponent(r)}&exclude_admin=${exAdm}`),
          apiReq('GET', `/api/v1/admin/analytics/audience?range=${encodeURIComponent(r)}&exclude_admin=${exAdm}`),
          apiReq('GET', `/api/v1/admin/analytics/briefing?range=${encodeURIComponent(r)}&exclude_admin=${exAdm}`),
          apiReq('GET', `/api/v1/admin/analytics/briefing/ai?range=${encodeURIComponent(r)}&exclude_admin=${exAdm}`).catch(() => null),
          apiReq('GET', `/api/v1/admin/tuesday-deal-feature${tueQs}`).catch(() => null),
          apiReq('GET', '/api/v1/admin/mailing/overview').catch(() => null),
          apiReq('GET', `/api/v1/admin/bonus-sync-status${tueQs}`).catch(() => null)
        ]);
        if (mySeq !== m6State.adminRenderSeq || m6State.dedicatedView !== 'admin_analytics') return;
        m6State.adminAiBriefing = aiBriefingResp && typeof aiBriefingResp === 'object' ? aiBriefingResp : null;
        m6State.adminAiBriefingKey = aiKey;
        m6State.adminAiBriefingLoading = Boolean(
          m6State.adminAiBriefing && m6State.adminAiBriefing.in_progress === true
        );
        if (mailOverview && typeof mailOverview === 'object') {
          m6State.adminMailingOverview = mailOverview;
        }
        updatedTimeStr = (() => {
          try {
            return new Intl.DateTimeFormat(he ? 'he-IL' : 'en-GB', {
              timeZone: 'Asia/Jerusalem',
              hour: '2-digit',
              minute: '2-digit',
              hour12: false
            }).format(new Date());
          } catch (_e) {
            return new Date().toTimeString().slice(0, 5);
          }
        })();
        m6State.adminDataCache = {
          key: cacheKey,
          summary,
          funnel,
          zr,
          alertsData,
          audienceData,
          briefingData,
          aiBriefingResp: m6State.adminAiBriefing,
          tuesdayFeat,
          mailOverview,
          bonusSyncResp,
          updatedTimeStr
        };
      }
      if (mySeq !== m6State.adminRenderSeq || m6State.dedicatedView !== 'admin_analytics') return;

      const activeTab = ['overview', 'alerts', 'audience', 'briefing', 'mailing', 'settings'].includes(m6State.adminTab)
        ? m6State.adminTab
        : 'overview';
      m6State.adminTab = activeTab;

      const adminSettingsRaw =
        (settingsResp && settingsResp.settings && typeof settingsResp.settings === 'object' && settingsResp.settings) ||
        (mailOverview && mailOverview.settings && typeof mailOverview.settings === 'object' && mailOverview.settings) ||
        {};
      const effectiveTuesdayFeat =
        tuesdayFeat ||
        (settingsResp && settingsResp.tuesday_deal_feature && typeof settingsResp.tuesday_deal_feature === 'object'
          ? settingsResp.tuesday_deal_feature
          : null);
      const tuesdayFeatureEnabled =
        effectiveTuesdayFeat && typeof effectiveTuesdayFeat.feature_enabled === 'boolean'
          ? effectiveTuesdayFeat.feature_enabled
          : adminSettingsRaw.tuesday_deal_feature_enabled !== false;
      const tuesdayIsTue = Boolean(effectiveTuesdayFeat && effectiveTuesdayFeat.is_tuesday);
      const tuesdaySyncedToday = Boolean(effectiveTuesdayFeat && effectiveTuesdayFeat.has_deal_for_today);
      const adminEnvExcludedCount = Number((settingsResp && settingsResp.admin_env_excluded_count) || 0);
      const extraExcludedEmails = Array.isArray(adminSettingsRaw.analytics_extra_excluded_emails)
        ? adminSettingsRaw.analytics_extra_excluded_emails.map((em) => String(em || '').trim().toLowerCase()).filter(Boolean)
        : [];
      const mailingEnabledSetting = adminSettingsRaw.mailing_enabled !== false;
      const onboardingEnabledSetting =
        mailOverview && mailOverview.onboarding && typeof mailOverview.onboarding.enabled === 'boolean'
          ? mailOverview.onboarding.enabled
          : adminSettingsRaw.mailing_onboarding_enabled !== false;
      const tuesdayAutoSendSetting = Boolean(adminSettingsRaw.mailing_tuesday_auto_send);
      const mailingDailyCap = Number(adminSettingsRaw.mailing_daily_cap != null ? adminSettingsRaw.mailing_daily_cap : 100);
      const mailingAlertsReserve = Number(adminSettingsRaw.mailing_alerts_reserve != null ? adminSettingsRaw.mailing_alerts_reserve : 20);
      const mailingWeeklyCap = Number(adminSettingsRaw.mailing_weekly_user_cap != null ? adminSettingsRaw.mailing_weekly_user_cap : 2);
      const tuesdayStatusSummary = !tuesdayFeatureEnabled
        ? (he ? 'הפיצ׳ר מושבת — באנר מבצע יום שלישי מוסתר מכל המשתמשים.' : 'Feature disabled — the Tuesday deal banner is hidden for all users.')
        : tuesdayIsTue && tuesdaySyncedToday
          ? (he ? 'היום יום שלישי · המבצע סונכרן ומוצג כעת למשתמשים ✓' : "It's Tuesday · Deal synced & visible to users ✓")
          : tuesdayIsTue
            ? (he ? 'היום יום שלישי · טרם סונכרן מבצע להיום (הבאנר מוסתר עד לסנכרון)' : "It's Tuesday · Not synced yet today (banner stays hidden until synced)")
            : (he ? 'הפיצ׳ר פעיל · הבאנר יוצג אוטומטית רק ביום שלישי לאחר סנכרון המבצע.' : 'Feature enabled · Banner appears automatically only on Tuesday once synced.');

      const k = summary.kpis || {};
      const rangeMeta = summary.range || {};
      const isAllTimeRange = r === 'all' || Boolean(rangeMeta.is_all_time);
      const rangeDaysCount = Number(rangeMeta.days || 0);
      const deviceIgnored = isDeviceAnalyticsIgnored();
      if (!m6State.adminResetCutoffLocal) {
        m6State.adminResetCutoffLocal = getDefaultLocalDateTimeInput();
      }

      const formatShortDay = (isoDate) => {
        const parts = String(isoDate || '').split('-');
        return parts.length === 3 ? `${parts[2]}/${parts[1]}` : String(isoDate || '');
      };

      const formatPctOrDash = (val) => {
        if (val == null || Number.isNaN(Number(val))) return '—';
        return `${Number(val)}%`;
      };

      const effectiveRangeHtml = (() => {
        const sd = String(rangeMeta.start_date || '').slice(0, 10);
        const ed = String(rangeMeta.end_date || '').slice(0, 10);
        if (isAllTimeRange) {
          if (!sd || sd === ed || rangeDaysCount <= 1) {
            return he
              ? `היום · <span class="m6-num" dir="ltr">${esc(formatShortDate(ed || getTodayIso()))}</span>`
              : `Today · <span class="m6-num" dir="ltr">${esc(formatShortDate(ed || getTodayIso()))}</span>`;
          }
          return he
            ? `מאז <span class="m6-num" dir="ltr">${esc(formatShortDate(sd))}</span> · <span class="m6-num" dir="ltr">${rangeDaysCount.toLocaleString()}</span> ימים`
            : `Since <span class="m6-num" dir="ltr">${esc(formatShortDate(sd))}</span> · <span class="m6-num" dir="ltr">${rangeDaysCount.toLocaleString()}</span>d`;
        }
        if (sd && ed) {
          if (sd === ed) return `<span class="m6-num" dir="ltr">${esc(formatShortDate(sd))}</span>`;
          return `<span class="m6-num" dir="ltr">${esc(formatShortDay(sd))}–${esc(formatShortDay(ed))}</span>`;
        }
        return '';
      })();

      const formatAdminDestLabel = (code) => {
        const norm = String(code || '').trim().toUpperCase();
        if (!norm || norm === 'ANYWHERE') return he ? 'כל היעדים' : 'Anywhere';
        const dInfo = resolveDestDisplay(norm);
        if (dInfo && dInfo.name && dInfo.name.toUpperCase() !== norm) {
          return `${dInfo.name} (${norm})`;
        }
        return norm;
      };

      const formatAdminHolidayLabel = (code) => {
        const norm = String(code || '').trim().toUpperCase();
        if (!norm || norm === 'SPECIFIC_DATES') return he ? 'תאריכים מדויקים' : 'Specific Dates';
        return resolveHolidayDisplayLabel(norm, null, he);
      };

      const formatAdminCalendarLabel = (mode) => {
        const norm = String(mode || '').trim().toUpperCase();
        if (norm === 'MOE') return he ? 'בתי ספר' : 'School (MoE)';
        if (norm === 'WORKPLACE') return he ? 'ימי עבודה' : 'Workplace';
        return norm || '—';
      };

      const formatAdminMonthLabel = (ym) => {
        const s = String(ym || '').trim();
        if (!s || s === 'UNSPECIFIED') return '';
        const m = s.match(/^(\d{4})-(\d{2})$/);
        if (!m) return s;
        try {
          const dt = new Date(Date.UTC(Number(m[1]), Number(m[2]) - 1, 15));
          return new Intl.DateTimeFormat(he ? 'he-IL' : 'en-US', {
            month: 'short',
            year: 'numeric',
            timeZone: 'UTC'
          }).format(dt);
        } catch (_e) {
          return `${m[2]}/${m[1]}`;
        }
      };

      const formatBrowserLabel = (fam) => {
        const key = String(fam || 'other').trim().toLowerCase();
        const map = {
          chrome: 'Chrome',
          safari: 'Safari',
          firefox: 'Firefox',
          edge: 'Edge',
          mobile_app: he ? 'אפליקציית מובייל' : 'Mobile In-App',
          other: he ? 'דפדפן אחר' : 'Other'
        };
        return map[key] || key;
      };

      const formatOutboundTargetLabel = (tgt) => {
        const key = String(tgt || '').trim().toUpperCase();
        if (key === 'ELAL_BOOKING') return he ? 'אל על — הזמנה' : 'EL AL Booking';
        if (key === 'ELAL_RBD_VERIFY') return he ? 'אל על — אימות מושבים' : 'EL AL Seat Verify';
        if (key === 'GOOGLE_FLIGHTS') {
          return he ? 'גשר Google Flights להזמנה באל על' : 'Google Flights → EL AL Booking Bridge';
        }
        return key || '—';
      };

      const formatOutboundSourceLabel = (src) => {
        const key = String(src || '').trim().toLowerCase();
        if (key === 'search') return he ? 'חיפוש רגיל' : 'Search';
        if (key === 'hunter_alert') return he ? 'צייד הבונוסים' : 'Bonus Hunter';
        if (key === 'favorites') return he ? 'מועדפים' : 'Favorites';
        return he ? 'אחר' : 'Other';
      };

      // --- Tab 1: Overview Data Preparation ---
      const toNonNegInt = (v) => {
        const n = Number(v);
        return Number.isFinite(n) && n > 0 ? Math.round(n) : 0;
      };
      const toSafePct = (v) => {
        const n = Number(v);
        if (!Number.isFinite(n)) return 0;
        return Math.max(0, Math.min(100, Math.round(n * 10) / 10));
      };

      const allFunnelSteps = Array.isArray(funnel.ordered_steps) ? funnel.ordered_steps : [];
      const funnelStepByType = new Map(allFunnelSteps.map((s) => [String((s && s.event_type) || ''), s]));
      const primaryStepOrder = ['page_visit', 'search_executed', 'open_proposal', 'outbound_booking_click'];
      const primarySteps = primaryStepOrder.map((et) => funnelStepByType.get(et)).filter(Boolean);
      const signinStep = funnelStepByType.get('gmail_signin') || null;

      const sq = funnel && funnel.search_quality && typeof funnel.search_quality === 'object' ? funnel.search_quality : {};
      const ib = funnel && funnel.intent_breakdown && typeof funnel.intent_breakdown === 'object' ? funnel.intent_breakdown : {};
      const hc = funnel && funnel.handoff_conversion && typeof funnel.handoff_conversion === 'object' ? funnel.handoff_conversion : {};

      const sqWithBonus = toNonNegInt(sq.searchers_with_bonus_results);
      const sqOnlyZero = toNonNegInt(sq.searchers_only_zero_bonus);
      const sqTotalSearchers = sqWithBonus + sqOnlyZero;
      const sqBonusPct =
        sqTotalSearchers > 0
          ? sq.bonus_result_searcher_pct != null
            ? toSafePct(sq.bonus_result_searcher_pct)
            : toSafePct((100 * sqWithBonus) / sqTotalSearchers)
          : 0;
      const sqZeroPct = sqTotalSearchers > 0 ? Math.max(0, Math.min(100, Math.round((100 - sqBonusPct) * 10) / 10)) : 0;
      const sqRescued = toNonNegInt(sq.zero_bonus_rescued_to_alert);
      const sqRescuePct = sqOnlyZero > 0 ? toSafePct(sq.zero_bonus_rescue_pct) : 0;

      const ibBooking = toNonNegInt(ib.booking_handoff_visitors);
      const ibFavorites = toNonNegInt(ib.favorites_visitors);
      const ibAlerts = toNonNegInt(ib.alerts_visitors);
      const ibShare = toNonNegInt(ib.share_visitors);
      const ibTotal = ibBooking + ibFavorites + ibAlerts + ibShare;

      const hcBonusActionCnt = toNonNegInt(hc.search_with_bonus_action_visitors);
      const hcBonusToActionPct = sqWithBonus > 0 ? toSafePct(hc.search_with_bonus_to_action_pct) : 0;
      const hcBookingElalCnt = toNonNegInt(hc.booking_handoff_elal_visitors);
      const hcBookingToElalPct = ibBooking > 0 ? toSafePct(hc.booking_handoff_to_elal_pct) : 0;
      const hcDirectNoSearch = toNonNegInt(hc.direct_elal_without_search_visitors);

      const funnelHtml = primarySteps
        .map((s, idx) => {
          const displayStep = idx + 1;
          const evType = String(s.event_type || '');
          const stepTipKey = ATC_FUNNEL_STEP_TIP_KEYS[evType];
          const stepConvPct = toSafePct(s.step_conversion_pct);
          const stepDropPct = toSafePct(s.drop_off_pct);
          const pctOfVisits = toSafePct(s.pct_of_visits);
          const stepCount = toNonNegInt(s.count);
          const rawCount = toNonNegInt(s.raw_count);
          let dropSubHtml = '';
          if (evType === 'open_proposal' && sqWithBonus > 0 && sqOnlyZero > 0) {
            dropSubHtml = `<span class="atc-gate-dropoff-sub">${he ? 'מרואי בונוס:' : 'of bonus:'} <span class="m6-num" dir="ltr">${hcBonusToActionPct}%</span></span>`;
          } else if (evType === 'outbound_booking_click' && ibBooking > 0) {
            dropSubHtml = `<span class="atc-gate-dropoff-sub">${he ? 'ממודאל:' : 'modal→EL AL:'} <span class="m6-num" dir="ltr">${hcBookingToElalPct}%</span></span>`;
          }
          const drop =
            idx > 0
              ? `<div class="atc-gate-dropoff"><span class="m6-num" dir="ltr">${stepConvPct}%</span><span class="m6-num" dir="ltr">(-${stepDropPct}%)</span>${dropSubHtml}</div>`
              : '';
          return `
            ${drop}
            <div class="atc-gate-node" data-funnel-step="${esc(evType)}">
              <span class="atc-gate-step"><span><span class="m6-num" dir="ltr">${displayStep}</span>. ${esc(he ? s.label_he : s.label_en)}</span>${stepTipKey ? renderAtcTipBtn(stepTipKey, he) : ''}</span>
              <span class="atc-gate-count"><span class="m6-num" dir="ltr">${stepCount.toLocaleString()}</span></span>
              <span class="atc-gate-meta"><span class="m6-num" dir="ltr">${pctOfVisits}%</span> · ${he ? 'גולמי:' : 'raw:'} <span class="m6-num" dir="ltr">${rawCount.toLocaleString()}</span></span>
            </div>
          `;
        })
        .join('');

      const searchQualityCardBodyHtml =
        sqTotalSearchers > 0
          ? `
            <div class="atc-funnel-qual-bar" aria-label="${he ? 'יחס מחפשים שראו מושבי בונוס מול 0 בונוס' : 'Share of searchers seeing bonus seats vs. zero bonus'}">
              <div class="atc-funnel-qual-seg-bonus" style="width:${sqBonusPct}%"></div>
              <div class="atc-funnel-qual-seg-zero" style="width:${sqZeroPct}%"></div>
            </div>
            <div class="atc-chip-row">
              <span class="atc-telemetry-pill is-signal">${he ? 'ראו בונוס' : 'Saw bonus'} <strong class="m6-num" dir="ltr">${sqWithBonus.toLocaleString()} (${sqBonusPct}%)</strong></span>
              <span class="atc-telemetry-pill${sqOnlyZero > 0 ? ' is-coral' : ''}">${he ? '0 בונוס בלבד' : '0-bonus only'} <strong class="m6-num" dir="ltr">${sqOnlyZero.toLocaleString()} (${sqZeroPct}%)</strong></span>
              <span class="atc-telemetry-pill is-brass">${he ? 'הוצלו לצייד' : 'Rescued to Hunter'} <strong class="m6-num" dir="ltr">${sqRescued.toLocaleString()}${sqOnlyZero > 0 ? ` (${sqRescuePct}%)` : ''}</strong></span>
            </div>
            <div class="atc-funnel-diag-foot">
              <span>${he ? 'המרה מרואי בונוס לפעולה:' : 'Bonus-result → action:'}</span>
              ${
                sqWithBonus > 0
                  ? `<strong class="m6-num" dir="ltr">${hcBonusToActionPct}%</strong> <span class="atc-funnel-retention-sub">(<span class="m6-num" dir="ltr">${hcBonusActionCnt.toLocaleString()}/${sqWithBonus.toLocaleString()}</span>)</span>`
                  : `<strong class="m6-num" dir="ltr">—</strong>`
              }
            </div>
          `
          : `
            <div class="atc-funnel-qual-bar" aria-hidden="true">
              <div class="atc-funnel-qual-seg-bonus" style="width:0%"></div>
              <div class="atc-funnel-qual-seg-zero" style="width:0%"></div>
            </div>
            <div class="atc-panel-empty">${he ? 'אין עדיין מחפשים בקוהורט בטווח זה.' : 'No cohort searchers in range yet.'}</div>
          `;

      const handoffToneClass =
        ibBooking === 0
          ? ''
          : hcBookingToElalPct >= 35
            ? ' is-signal'
            : hcBookingToElalPct >= 20
              ? ' is-brass'
              : ' is-coral';
      const handoffPctDisplay = ibBooking > 0 ? `${hcBookingToElalPct}%` : '—';
      const intentHandoffCardBodyHtml =
        ibTotal > 0
          ? `
            <div class="atc-funnel-handoff-row${handoffToneClass}">
              <span>${he ? 'התחלת הזמנה' : 'Booking start'} (<span class="m6-num" dir="ltr">${ibBooking.toLocaleString()}</span>)</span>
              <span class="atc-funnel-handoff-arrow" aria-hidden="true">${he ? '←' : '→'}</span>
              <span>${he ? 'מעבר לאל על' : 'EL AL click'} (<strong class="m6-num" dir="ltr">${hcBookingElalCnt.toLocaleString()}</strong> · <strong class="m6-num" dir="ltr">${handoffPctDisplay}</strong>)</span>
            </div>
            <div class="atc-chip-row">
              <span class="atc-telemetry-pill">${he ? 'מועדפים' : 'Favorites'} <strong class="m6-num" dir="ltr">${ibFavorites.toLocaleString()}</strong></span>
              <span class="atc-telemetry-pill">${he ? 'שיתופים' : 'Shares'} <strong class="m6-num" dir="ltr">${ibShare.toLocaleString()}</strong></span>
              <span class="atc-telemetry-pill">${he ? 'צייד' : 'Alerts'} <strong class="m6-num" dir="ltr">${ibAlerts.toLocaleString()}</strong></span>
            </div>
          `
          : `<div class="atc-panel-empty">${he ? 'אין עדיין פעולות על הצעות בטווח זה.' : 'No proposal actions recorded in range yet.'}</div>`;

      const signinCnt = toNonNegInt(signinStep && signinStep.count);
      const signinConvPct = toSafePct(signinStep && signinStep.step_conversion_pct);
      const signinRawCnt = toNonNegInt(signinStep && signinStep.raw_count);

      const funnelDiagStripHtml = `
        <div class="atc-funnel-diag-grid">
          <div class="atc-funnel-diag-card" data-funnel-diag="search-quality">
            <div class="atc-split-subhead atc-funnel-diag-head">${he ? 'איכות תוצאות חיפוש' : 'Search Result Quality'}${renderAtcTipBtn('funnel_search_quality', he)}</div>
            ${searchQualityCardBodyHtml}
          </div>
          <div class="atc-funnel-diag-card" data-funnel-diag="intent-handoff">
            <div class="atc-split-subhead atc-funnel-diag-head">${he ? 'פירוט פעולות על הצעה ונשירת מודאל' : 'Proposal Actions & Modal Handoff'}${renderAtcTipBtn('funnel_intent_handoff', he)}</div>
            ${intentHandoffCardBodyHtml}
          </div>
          <div class="atc-funnel-diag-card is-optional" data-funnel-diag="retention-branch">
            <div class="atc-split-subhead atc-funnel-diag-head">${he ? 'ענף שימור אופציונלי' : 'Optional Retention Branch'}${renderAtcTipBtn('funnel_retention_branch', he)}</div>
            <div class="atc-funnel-retention-list">
              <div class="atc-funnel-retention-row">
                <span class="atc-funnel-retention-label">${he ? 'כניסת Gmail' : 'Gmail Sign-In'}${renderAtcTipBtn('funnel_step_signin', he)}</span>
                <span class="atc-funnel-retention-val">
                  <strong class="m6-num" dir="ltr">${signinCnt.toLocaleString()}</strong>
                  <span class="atc-funnel-retention-sub">(<span class="m6-num" dir="ltr">${signinConvPct}%</span> ${he ? 'מביקורים' : 'of visits'} · ${he ? 'גולמי:' : 'raw:'} <span class="m6-num" dir="ltr">${signinRawCnt.toLocaleString()}</span>)</span>
                </span>
              </div>
              <div class="atc-funnel-retention-row">
                <span class="atc-funnel-retention-label">${he ? 'יציאות ישירות לאל על (ללא חיפוש)' : 'Direct EL AL clicks (no search)'}</span>
                <span class="atc-telemetry-pill${hcDirectNoSearch > 0 ? ' is-brass' : ''}"><strong class="m6-num" dir="ltr">${hcDirectNoSearch.toLocaleString()}</strong></span>
              </div>
            </div>
            <div class="atc-chip-row atc-funnel-retention-chips">
              <span class="atc-telemetry-pill${ibAlerts > 0 ? ' is-brass' : ''}">${he ? 'צייד בונוסים' : 'Bonus Hunter'} <strong class="m6-num" dir="ltr">${ibAlerts.toLocaleString()}</strong></span>
              <span class="atc-telemetry-pill">${he ? 'מועדפים' : 'Favorites'} <strong class="m6-num" dir="ltr">${ibFavorites.toLocaleString()}</strong></span>
            </div>
          </div>
        </div>
      `;

      const outboundTargets = Array.isArray(funnel.outbound_targets) ? funnel.outbound_targets : [];
      const outboundSources = Array.isArray(funnel.outbound_by_source) ? funnel.outbound_by_source : [];
      const totalOutboundTargets = outboundTargets.reduce((acc, x) => acc + Number(x.click_count || 0), 0);
      const totalOutboundSources = outboundSources.reduce((acc, x) => acc + Number(x.click_count || 0), 0);

      const outboundMetaStripHtml =
        totalOutboundTargets > 0 || totalOutboundSources > 0
          ? `
            <div class="atc-funnel-meta-grid">
              <div class="atc-funnel-meta-box">
                <div class="atc-split-subhead">${he ? 'יעדי מעבר (Outbound Targets)' : 'Outbound Targets'}${renderAtcTipBtn('outbound_targets', he)}</div>
                <div class="atc-chip-row">
                  ${
                    outboundTargets.length
                      ? outboundTargets
                          .map((t) => {
                            const cnt = toNonNegInt(t.click_count);
                            const pct = totalOutboundTargets > 0 ? Math.round((1000 * cnt) / totalOutboundTargets) / 10 : 0;
                            const targetKey = String(t.outbound_target || '').trim().toUpperCase();
                            const isElalBridge =
                              targetKey === 'ELAL_BOOKING' ||
                              targetKey === 'ELAL_RBD_VERIFY' ||
                              targetKey === 'GOOGLE_FLIGHTS';
                            return `<span class="atc-telemetry-pill ${isElalBridge ? 'is-signal' : ''}">${esc(formatOutboundTargetLabel(t.outbound_target))} <strong class="m6-num" dir="ltr">${cnt.toLocaleString()} (${pct}%)</strong></span>`;
                          })
                          .join('')
                      : `<span class="atc-panel-empty">${he ? 'אין לחיצות יציאה בטווח זה.' : 'No outbound clicks in range.'}</span>`
                  }
                </div>
              </div>
              <div class="atc-funnel-meta-box">
                <div class="atc-split-subhead">${he ? 'מקורות מעבר (Outbound Sources)' : 'Outbound Sources'}${renderAtcTipBtn('outbound_sources', he)}</div>
                <div class="atc-chip-row">
                  ${
                    totalOutboundSources > 0
                      ? outboundSources
                          .filter((s) => toNonNegInt(s.click_count) > 0)
                          .map((s) => {
                            const isHunter = s.source === 'hunter_alert';
                            return `<span class="atc-telemetry-pill ${isHunter ? 'is-brass' : ''}">${esc(formatOutboundSourceLabel(s.source))} <strong class="m6-num" dir="ltr">${toNonNegInt(s.click_count).toLocaleString()} (${toSafePct(s.share_pct)}%)</strong></span>`;
                          })
                          .join('')
                      : `<span class="atc-panel-empty">${he ? 'אין פילוח מקורות בטווח זה.' : 'No source breakdown in range.'}</span>`
                  }
                </div>
              </div>
            </div>
          `
          : '';

      // Smart Daily / Weekly Chart Bucketing for All Time
      const rawDays = summary.daily_searches || [];
      const daysByDate = new Map(rawDays.map((d) => [String(d.event_date || ''), d]));
      let chartDays = rawDays;
      let isWeeklyBucketed = false;
      if (rangeMeta.start_date && rangeMeta.end_date && rangeDaysCount > 0 && rangeDaysCount <= 31 && !isAllTimeRange) {
        const filled = [];
        const startDt = new Date(`${rangeMeta.start_date}T00:00:00Z`);
        const endDt = new Date(`${rangeMeta.end_date}T00:00:00Z`);
        if (!Number.isNaN(startDt.getTime()) && !Number.isNaN(endDt.getTime())) {
          for (let cur = new Date(startDt); cur <= endDt; cur.setUTCDate(cur.getUTCDate() + 1)) {
            const iso = cur.toISOString().slice(0, 10);
            filled.push(
              daysByDate.get(iso) || {
                event_date: iso,
                total_searches: 0,
                guest_searches: 0,
                signed_in_searches: 0,
                unique_searchers: 0,
                zero_result_searches: 0,
                zero_bonus_searches: 0
              }
            );
          }
          chartDays = filled;
        }
      } else if (rawDays.length > 90) {
        chartDays = bucketDailySearchesByWeek(rawDays);
        isWeeklyBucketed = true;
      }

      const totalChartSearches = chartDays.reduce((acc, d) => acc + Number(d.total_searches || 0), 0);
      const maxDay = Math.max(1, ...chartDays.map((d) => Number(d.total_searches || 0)));
      const padStart = 34;
      const padEnd = 14;
      const plotTop = 26;
      const plotBottom = 146;
      const plotH = plotBottom - plotTop;
      const colStep =
        chartDays.length <= 1 ? 80 : chartDays.length <= 7 ? 56 : chartDays.length <= 14 ? 36 : chartDays.length <= 45 ? 24 : 20;
      const barW =
        chartDays.length <= 1 ? 42 : chartDays.length <= 7 ? 28 : chartDays.length <= 14 ? 20 : chartDays.length <= 45 ? 14 : 12;
      const svgW = Math.max(360, padStart + padEnd + chartDays.length * colStep);
      const contentWidth = chartDays.length * colStep;
      const startXOffset =
        chartDays.length <= 3
          ? Math.round((svgW - padStart - padEnd - contentWidth) / 2) + padStart
          : padStart;
      const labelStride =
        chartDays.length <= 8 ? 1 : chartDays.length <= 16 ? 2 : chartDays.length <= 35 ? 5 : chartDays.length <= 70 ? 8 : 12;
      const midVal = Math.round(maxDay / 2);
      const gridSvg = `
        <line x1="${padStart - 4}" y1="${plotTop}" x2="${svgW - padEnd}" y2="${plotTop}" stroke="rgba(148,163,184,0.18)" stroke-dasharray="3 3" />
        <line x1="${padStart - 4}" y1="${Math.round(plotTop + plotH / 2)}" x2="${svgW - padEnd}" y2="${Math.round(plotTop + plotH / 2)}" stroke="rgba(148,163,184,0.14)" stroke-dasharray="3 3" />
        <line x1="${padStart - 4}" y1="${plotBottom}" x2="${svgW - padEnd}" y2="${plotBottom}" stroke="rgba(148,163,184,0.32)" />
        <text x="${padStart - 8}" y="${plotTop + 4}" text-anchor="end" font-size="10" fill="#94A3B8">${maxDay}</text>
        ${midVal > 0 && midVal < maxDay ? `<text x="${padStart - 8}" y="${Math.round(plotTop + plotH / 2) + 4}" text-anchor="end" font-size="10" fill="#64748B">${midVal}</text>` : ''}
        <text x="${padStart - 8}" y="${plotBottom + 4}" text-anchor="end" font-size="10" fill="#64748B">0</text>
      `;
      const barsSvg = chartDays
        .map((d, i) => {
          const tot = Number(d.total_searches || 0);
          const sign = Number(d.signed_in_searches || 0);
          const cx = startXOffset + i * colStep + Math.round(colStep / 2);
          const x = Math.round(cx - barW / 2);
          const totH = tot > 0 ? Math.max(4, Math.round((tot / maxDay) * plotH)) : 0;
          const signH = sign > 0 ? Math.max(3, Math.round((sign / maxDay) * plotH)) : 0;
          const guestH = Math.max(0, totH - signH);
          const ySign = plotBottom - signH;
          const yGuest = ySign - guestH;
          const showDateLabel = i === 0 || i === chartDays.length - 1 || i % labelStride === 0;
          const showValLabel = tot > 0 && (chartDays.length <= 14 || tot === maxDay);
          const periodPrefix = isWeeklyBucketed ? (he ? 'שבוע ' : 'Wk ') : '';
          return `
            <g>
              <title>${esc(periodPrefix + d.event_date)} | ${he ? 'סה״כ' : 'Total'}: ${tot} | ${he ? 'אורחים' : 'Guests'}: ${d.guest_searches} | ${he ? 'מחוברים' : 'Signed-in'}: ${sign} | ${he ? 'אפס בונוס' : '0-bonus'}: ${d.zero_bonus_searches}</title>
              ${guestH > 0 ? `<rect x="${x}" y="${yGuest}" width="${barW}" height="${guestH}" rx="3" fill="#7CE3E6" />` : ''}
              ${signH > 0 ? `<rect x="${x}" y="${ySign}" width="${barW}" height="${signH}" rx="3" fill="#F5B841" />` : ''}
              ${showValLabel ? `<text x="${cx}" y="${Math.max(12, yGuest - 5)}" text-anchor="middle" font-size="10.5" font-weight="700" fill="#E2E8F0">${tot}</text>` : ''}
              ${showDateLabel ? `<text x="${cx}" y="${plotBottom + 16}" text-anchor="middle" font-size="10" fill="#94A3B8">${esc(formatShortDay(d.event_date))}</text>` : ''}
            </g>
          `;
        })
        .join('');
      const svgStyleAttr = svgW > 640 ? ` style="min-width:${svgW}px"` : '';
      const chartHtml =
        totalChartSearches > 0
          ? `<div class="atc-svg-wrap"><svg class="atc-svg-chart"${svgStyleAttr} viewBox="0 0 ${svgW} 174" role="img" aria-label="${he ? 'גרף חיפושים' : 'Searches bar chart'}">${gridSvg}${barsSvg}</svg></div>`
          : `<div class="atc-chart-empty">${he ? 'אין חיפושים יזומים בטווח הזמן שנבחר — נסו לעבור לטווח ״כל הזמן״.' : 'No user-initiated searches in the selected range — try switching to All Time.'}</div>`;

      const modes = (summary.airline_mode_split && summary.airline_mode_split.modes) || [];
      const allMode = modes.find((m) => m.airline_selection_mode === 'ALL_AIRLINES') || { search_count: 0, share_pct: 0 };
      const devList = summary.device_split || [];
      const mobDev = devList.find((d) => d.viewport_bucket === 'mobile') || { unique_visitors: 0, share_pct: 0 };
      const deskDev = devList.find((d) => d.viewport_bucket === 'desktop') || { unique_visitors: 0, share_pct: 0 };
      const tabDev = devList.find((d) => d.viewport_bucket === 'tablet') || { unique_visitors: 0, share_pct: 0 };
      const totalDevVisitors = devList.reduce((acc, d) => acc + Number(d.unique_visitors || 0), 0);
      const locList = summary.locale_split || [];
      const heLoc = locList.find((l) => l.locale === 'he') || { unique_visitors: 0, share_pct: 0 };
      const enLoc = locList.find((l) => l.locale === 'en') || { unique_visitors: 0, share_pct: 0 };
      const totalLocVisitors = locList.reduce((acc, l) => acc + Number(l.unique_visitors || 0), 0);

      // Pull browser & PWA summary from audienceData for the Overview device panel
      const audBrowser = (audienceData && audienceData.browser_split) || { tracked_visits: 0, untracked_historical_visits: 0, items: [] };
      const audPwa = (audienceData && audienceData.pwa_split) || { tracked_visits: 0, untracked_historical_visits: 0, pwa_visits: 0, browser_visits: 0, pwa_visitors: 0, browser_visitors: 0, pwa_share_pct: 0, browser_share_pct: 0 };
      const topBrowser = Array.isArray(audBrowser.items) && audBrowser.items.length ? audBrowser.items[0] : null;

      const maxHol = Math.max(1, ...(summary.popular_holidays || []).map((h) => h.search_count));
      const holHtml = (summary.popular_holidays || [])
        .slice(0, 8)
        .map((h) => {
          const w = Math.round((h.search_count / maxHol) * 100);
          const hi = m6State.adminCrossFilter && m6State.adminCrossFilter.holiday === h.holiday_bucket;
          const holLabel = formatAdminHolidayLabel(h.holiday_bucket);
          return `
            <div class="atc-rank-row ${hi ? 'is-highlighted' : ''}">
              <strong class="atc-rank-label" title="${esc(holLabel)}">${esc(holLabel)}</strong>
              <div class="atc-rank-track"><div class="atc-rank-fill" style="width:${w}%"></div></div>
              <span class="atc-rank-val m6-num" dir="ltr">${h.search_count}</span>
            </div>
          `;
        })
        .join('') || `<div class="atc-panel-empty">${he ? 'אין נתוני חגים בטווח זה.' : 'No holiday data in range.'}</div>`;

      const specificDests = (summary.popular_destinations || []).filter((d) => !d.is_anywhere_bucket);
      const anywhereDest = (summary.popular_destinations || []).find((d) => d.is_anywhere_bucket);
      const maxDest = Math.max(1, ...specificDests.map((d) => d.search_count));
      const topSpecificDests = specificDests.slice(0, 10);
      const hasDestConvPills = topSpecificDests.some((d) => Number(d.outbound_clicks || 0) > 0);
      const destHtml =
        topSpecificDests
          .map((d) => {
            const w = Math.round((d.search_count / maxDest) * 100);
            const hi = m6State.adminCrossFilter && m6State.adminCrossFilter.dest === d.destination_iata;
            const destLabel = formatAdminDestLabel(d.destination_iata);
            const outClicks = Number(d.outbound_clicks || 0);
            const convPct = Number(d.booking_conversion_pct || 0);
            const convBadge =
              outClicks > 0
                ? `<span class="atc-conv-pill" title="${he ? 'מעברים לאל על ואחוז המרה מחיפוש' : 'Booking clicks & conversion'}"><span class="m6-num" dir="ltr">${outClicks}↗ ${convPct}%</span></span>`
                : '';
            const pillCell = hasDestConvPills ? `<span class="atc-rank-pill-slot">${convBadge}</span>` : '';
            return `
              <div class="atc-rank-row ${hi ? 'is-highlighted' : ''}">
                <strong class="atc-rank-label" title="${esc(destLabel)}">${esc(destLabel)}</strong>
                <div class="atc-rank-track"><div class="atc-rank-fill" style="width:${w}%"></div></div>
                <span class="atc-rank-val m6-num" dir="ltr">${d.search_count} (${d.share_of_searches_pct}%)</span>
                ${pillCell}
              </div>
            `;
          })
          .join('') +
        (anywhereDest
          ? `<div class="atc-anywhere-foot">${he ? 'כל היעדים (חיפוש פתוח):' : 'Anywhere (open search):'} <span class="m6-num" dir="ltr">${anywhereDest.share_of_searches_pct}%</span></div>`
          : '');

      const zrRowsHtml = (zr.items || [])
        .map((item) => {
          const destText = formatAdminDestLabel(item.destination_iata);
          const holText = formatAdminHolidayLabel(item.holiday_code);
          const monthText = formatAdminMonthLabel(item.travel_month);
          const periodHtml = monthText
            ? `${esc(holText)} <span class="atc-zero-muted">· ${esc(monthText)}</span>`
            : esc(holText);
          const calText = formatAdminCalendarLabel(item.calendar_mode);
          const paxNum = Number(item.avg_seated_pax || 0);
          const paxStr = Number.isInteger(paxNum) ? String(paxNum) : paxNum.toFixed(1);
          const paxLabel = he
            ? `<span class="m6-num" dir="ltr">${esc(paxStr)}</span> נוסעים`
            : `<span class="m6-num" dir="ltr">${esc(paxStr)}</span> pax`;
          const cntNum = Number(item.zero_searches_count || 0);
          const cntLabel = he
            ? `<span class="m6-num" dir="ltr">${cntNum}</span> ${cntNum === 1 ? 'חיפוש' : 'חיפושים'}`
            : `<span class="m6-num" dir="ltr">${cntNum}</span>`;
          const lastSeenText = formatTimestampLocal(item.last_seen_at) || String(item.last_seen_at || '').slice(0, 16);
          const isSelectedRow = Boolean(
            m6State.adminCrossFilter &&
              m6State.adminCrossFilter.dest === item.destination_iata &&
              m6State.adminCrossFilter.holiday === item.holiday_code
          );
          return `
            <tr class="${isSelectedRow ? 'is-selected' : ''}" data-zr-dest="${esc(item.destination_iata)}" data-zr-hol="${esc(item.holiday_code)}">
              <td class="atc-zero-dest-cell">${esc(destText)}</td>
              <td>${periodHtml}</td>
              <td><span class="atc-cal-pill">${esc(calText)}</span></td>
              <td>${paxLabel}</td>
              <td class="atc-zero-count-cell">${cntLabel}</td>
              <td><span class="m6-num atc-zero-time" dir="ltr">${esc(lastSeenText)}</span></td>
            </tr>
          `;
        })
        .join('') || `<tr><td colspan="6" style="color:#94A3B8;">${he ? 'אין חיפושים ללא תוצאות בטווח שנבחר.' : 'No zero-result searches in selected range.'}</td></tr>`;

      // --- Tab 2: Bonus Hunter & Alerts Data Preparation ---
      const dInRange = (alertsData && alertsData.deliveries_in_range) || {};
      const dAllTime = (alertsData && alertsData.deliveries_all_time) || {};
      const alInv = (alertsData && alertsData.alerts_inventory) || {};
      const attrFunnel = (alertsData && alertsData.attribution_funnel) || {};
      const attrBreak = attrFunnel.elal_clicks_breakdown || {};
      const trackedDests = (alertsData && alertsData.top_tracked_destinations) || [];
      const trackedHols = (alertsData && alertsData.top_tracked_holidays) || [];

      const alertsTriggeredEv = Number(attrFunnel.alerts_triggered_events || 0);
      const emailsSentCnt = Number(attrFunnel.emails_sent || 0);
      const emailOpensCnt = Number(attrFunnel.email_opens || 0);
      const emailOpensUniq = Number(attrFunnel.email_opens_unique_visitors || 0);
      const alertElalTotal = Number(attrFunnel.elal_clicks_from_alerts_total || 0);
      const clickFromEmail = Number(attrBreak.from_email || 0);
      const clickFromApp = Number(attrBreak.from_in_app || 0);
      const clickLegacy = Number(attrBreak.legacy_hunter || 0);

      const emailPctOfClicks = alertElalTotal > 0 ? Math.round((1000 * clickFromEmail) / alertElalTotal) / 10 : 0;
      const appPctOfClicks = alertElalTotal > 0 ? Math.round((1000 * clickFromApp) / alertElalTotal) / 10 : 0;
      const legacyPctOfClicks = alertElalTotal > 0 ? Math.round((1000 * clickLegacy) / alertElalTotal) / 10 : 0;

      const smtpRateVal = dInRange.smtp_success_rate_pct;
      const smtpRateTone =
        smtpRateVal == null ? '' : Number(smtpRateVal) >= 95 ? 'is-signal' : Number(smtpRateVal) >= 80 ? 'is-brass' : 'is-coral';

      const liveChannelTotal = Number(alInv.email_enabled_count || 0) + Number(alInv.in_app_only_count || 0);
      const emailChanPct = liveChannelTotal > 0 ? Math.round((1000 * Number(alInv.email_enabled_count || 0)) / liveChannelTotal) / 10 : 0;
      const inAppChanPct = liveChannelTotal > 0 ? Math.round((1000 * Number(alInv.in_app_only_count || 0)) / liveChannelTotal) / 10 : 0;

      const maxTrackedDest = Math.max(1, ...trackedDests.map((d) => Number(d.alerts_count || 0)));
      const trackedDestsHtml = trackedDests.length
        ? trackedDests
            .map((d) => {
              const cnt = Number(d.alerts_count || 0);
              const w = Math.round((cnt / maxTrackedDest) * 100);
              const destLabel = formatAdminDestLabel(d.destination_iata);
              return `
                <div class="atc-rank-row">
                  <strong class="atc-rank-label" title="${esc(destLabel)}">${esc(destLabel)}</strong>
                  <div class="atc-rank-track"><div class="atc-rank-fill is-brass" style="width:${w}%"></div></div>
                  <span class="atc-rank-val m6-num" dir="ltr">${cnt}</span>
                  <span class="atc-rank-pill-slot"><span class="atc-rank-sub-pill">${he ? 'פעילים' : 'act'} <span class="m6-num" dir="ltr">${Number(d.active_alerts_count || 0)}</span> · ${he ? 'הותאמו' : 'hit'} <span class="m6-num" dir="ltr">${Number(d.triggered_alerts_count || 0)}</span></span></span>
                </div>
              `;
            })
            .join('')
        : `<div class="atc-empty-callout">${he ? 'לא נפתחו צידים חדשים ליעדים בטווח זה — עברו ל-״30 ימים״ או ״כל הזמן״ לצפייה בכל המעקבים.' : 'No new destination alerts created in this range — switch to 30d or All Time to view all tracked routes.'}</div>`;

      const maxTrackedHol = Math.max(1, ...trackedHols.map((h) => Number(h.alerts_count || 0)));
      const trackedHolsHtml = trackedHols.length
        ? trackedHols
            .map((h) => {
              const cnt = Number(h.alerts_count || 0);
              const w = Math.round((cnt / maxTrackedHol) * 100);
              const holLabel = formatAdminHolidayLabel(h.holiday_bucket);
              return `
                <div class="atc-rank-row">
                  <strong class="atc-rank-label" title="${esc(holLabel)}">${esc(holLabel)}</strong>
                  <div class="atc-rank-track"><div class="atc-rank-fill is-brass" style="width:${w}%"></div></div>
                  <span class="atc-rank-val m6-num" dir="ltr">${cnt}</span>
                  <span class="atc-rank-pill-slot"><span class="atc-rank-sub-pill">${he ? 'פעילים' : 'act'} <span class="m6-num" dir="ltr">${Number(h.active_alerts_count || 0)}</span> · ${he ? 'הותאמו' : 'hit'} <span class="m6-num" dir="ltr">${Number(h.triggered_alerts_count || 0)}</span></span></span>
                </div>
              `;
            })
            .join('')
        : `<div class="atc-empty-callout">${he ? 'לא נפתחו צידים חדשים לחגים בטווח זה — עברו ל-״30 ימים״ או ״כל הזמן״.' : 'No new holiday alerts created in this range — switch to 30d or All Time.'}</div>`;

      const alertsTabHtml = `
        <section class="atc-panel atc-flight-strip-panel" id="atc-alerts-attribution-panel">
          <div class="atc-panel-header-row">
            <div>
              <h3 class="atc-panel-title">🎯 ${he ? 'מסלול ייחוס צייד הבונוסים — מהתאמה ועד מעבר לאל על' : 'Bonus Hunter Signal-to-Booking Flight Strip'}${renderAtcTipBtn('hunter_strip_overview', he)}</h3>
              <p class="atc-panel-sub" style="margin-bottom:0;">${he ? 'מדידת אפקטיביות התראות ללא פיקסלי מעקב — מבוססת כניסה מאומתת מהמייל וייחוס צד-לקוח בסשן.' : 'Cookie-free, pixel-free alert attribution — verified email landings and session handoff.'}</p>
            </div>
            <a class="atc-btn atc-btn-sm" id="atc-export-alerts-csv-link" href="/api/v1/admin/analytics/export.csv?range=${encodeURIComponent(r)}&dataset=alerts&exclude_admin=${exAdm}">${he ? 'ייצוא התראות CSV ⬇' : 'Alerts CSV ⬇'}</a>
          </div>

          ${
            alertsTriggeredEv === 0 && emailsSentCnt === 0 && emailOpensCnt === 0 && alertElalTotal === 0
              ? `<div class="atc-empty-callout">${he ? 'טרם נשלחו התראות מייל או נרשמו מעברים מצייד הבונוסים בטווח זה — נסו לעבור לטווח ״כל הזמן״ כדי לצפות בהיסטוריה המלאה.' : 'No alert emails or Hunter clicks in this range yet — switch to All Time to inspect full history.'}</div>`
              : `
                <div class="atc-flight-strip" role="list" aria-label="${he ? 'משפך ייחוס התראות' : 'Alert attribution track'}">
                  <div class="atc-flight-station" role="listitem">
                    <span class="atc-station-tag">${he ? 'תחנה 01 · זיהוי' : 'STN 01 · MATCH'}</span>
                    <span class="atc-station-label">${he ? 'צידים שהותאמו' : 'Alerts Triggered'}${renderAtcTipBtn('hunter_stn_triggered', he)}</span>
                    <span class="atc-station-val"><span class="m6-num" dir="ltr">${alertsTriggeredEv.toLocaleString()}</span></span>
                    <span class="atc-station-meta">${he ? 'אירועי התאמה במלאי' : 'live match triggers'}</span>
                  </div>
                  <div class="atc-flight-connector" aria-hidden="true">
                    <span class="atc-connector-arrow">${he ? '←' : '→'}</span>
                    <span class="atc-connector-label">${he ? 'שליחה' : 'dispatch'}</span>
                  </div>
                  <div class="atc-flight-station" role="listitem">
                    <span class="atc-station-tag">${he ? 'תחנה 02 · דיוור' : 'STN 02 · DISPATCH'}</span>
                    <span class="atc-station-label">${he ? 'מיילים שנשלחו' : 'Emails Sent'}${renderAtcTipBtn('hunter_stn_sent', he)}</span>
                    <span class="atc-station-val"><span class="m6-num" dir="ltr">${emailsSentCnt.toLocaleString()}</span></span>
                    <span class="atc-station-meta">${he ? 'כל הזמן:' : 'All-Time:'} <span class="m6-num" dir="ltr">${Number(dAllTime.sent || 0).toLocaleString()}</span></span>
                  </div>
                  <div class="atc-flight-connector">
                    <span class="atc-connector-pct m6-num" dir="ltr">${esc(formatPctOrDash(attrFunnel.email_open_rate_pct))}</span>
                    <span class="atc-connector-arrow" aria-hidden="true">${he ? '←' : '→'}</span>
                    <span class="atc-connector-label">${he ? 'שיעור פתיחה' : 'open rate'}</span>
                  </div>
                  <div class="atc-flight-station is-cyan" role="listitem">
                    <span class="atc-station-tag">${he ? 'תחנה 03 · נחיתה' : 'STN 03 · LANDING'}</span>
                    <span class="atc-station-label">${he ? 'כניסות ממייל' : 'Email Opens'}${renderAtcTipBtn('hunter_stn_opens', he)}</span>
                    <span class="atc-station-val"><span class="m6-num" dir="ltr">${emailOpensCnt.toLocaleString()}</span></span>
                    <span class="atc-station-meta">${he ? 'מבקרים ייחודיים:' : 'Unique:'} <span class="m6-num" dir="ltr">${emailOpensUniq.toLocaleString()}</span></span>
                  </div>
                  <div class="atc-flight-connector">
                    <span class="atc-connector-pct m6-num" dir="ltr">${esc(formatPctOrDash(attrFunnel.click_through_from_opens_pct))}</span>
                    <span class="atc-connector-arrow" aria-hidden="true">${he ? '←' : '→'}</span>
                    <span class="atc-connector-label">${he ? 'לחיצה מפתיחה' : 'open → click'}</span>
                  </div>
                  <div class="atc-flight-station is-signal" role="listitem">
                    <span class="atc-station-tag">${he ? 'תחנה 04 · המראה' : 'STN 04 · BOOKING'}</span>
                    <span class="atc-station-label">${he ? 'מעברים לאל על' : 'EL AL Clicks'}${renderAtcTipBtn('hunter_stn_clicks', he)}</span>
                    <span class="atc-station-val"><span class="m6-num" dir="ltr">${alertElalTotal.toLocaleString()}</span></span>
                    <span class="atc-station-meta">${he ? 'יחס כולל ממיילים:' : 'Alert→EL AL:'} <span class="m6-num" dir="ltr">${esc(formatPctOrDash(attrFunnel.alert_to_elal_rate_pct))}</span></span>
                  </div>
                </div>

                ${
                  alertElalTotal > 0
                    ? `
                      <div class="atc-attr-breakdown">
                        <div class="atc-attr-bar" aria-label="${he ? 'פיצול מקור מעברים לאל על מתוך התראות' : 'EL AL click source split'}">
                          ${emailPctOfClicks > 0 ? `<div class="atc-attr-seg-email" style="width:${emailPctOfClicks}%"></div>` : ''}
                          ${appPctOfClicks > 0 ? `<div class="atc-attr-seg-app" style="width:${appPctOfClicks}%"></div>` : ''}
                          ${legacyPctOfClicks > 0 ? `<div class="atc-attr-seg-legacy" style="width:${legacyPctOfClicks}%"></div>` : ''}
                        </div>
                        <div class="atc-attr-legend">
                          <span><span class="atc-dot atc-dot-mobile"></span>${he ? 'ישירות ממייל:' : 'From email:'} <strong class="m6-num" dir="ltr">${clickFromEmail} (${emailPctOfClicks}%)</strong></span>
                          <span><span class="atc-dot atc-dot-brass"></span>${he ? 'מתוך האתר (צייד):' : 'In-app hunter:'} <strong class="m6-num" dir="ltr">${clickFromApp} (${appPctOfClicks}%)</strong></span>
                          ${
                            clickLegacy > 0
                              ? `<span><span class="atc-dot atc-dot-tablet"></span>${he ? 'היסטורי (לפני העדכון):' : 'Historical (pre-upgrade):'} <strong class="m6-num" dir="ltr">${clickLegacy} (${legacyPctOfClicks}%)</strong></span>`
                              : ''
                          }
                        </div>
                      </div>
                    `
                    : ''
                }

                ${
                  attrFunnel.has_legacy_unattributed_data
                    ? `<div class="atc-transparency-note">ℹ️ ${he ? 'שקיפות נתונים: הטווח כולל רשומות היסטוריות שקדמו למדידת כניסות ממייל — שיעורי ההמרה מציגים נתונים שנמדדו בפועל ללא עיוות.' : 'Data transparency: This range includes historical records prior to email-open tracking; rates reflect measured events only.'}</div>`
                    : ''
                }
              `
          }
        </section>

        <section class="atc-grid-equal">
          <div class="atc-panel" id="atc-alerts-smtp-panel">
            <div class="atc-panel-header-row">
              <h3 class="atc-panel-title">📨 ${he ? 'שליחות מייל SMTP (בטווח מול כל הזמן)' : 'SMTP Email Deliveries (Range vs. All-Time)'}${renderAtcTipBtn('smtp_deliveries_panel', he)}</h3>
              <span class="atc-telemetry-pill ${smtpRateTone}">${he ? 'הצלחת SMTP:' : 'SMTP:'} <strong class="m6-num" dir="ltr">${esc(formatPctOrDash(smtpRateVal))}</strong>${renderAtcTipBtn('smtp_success_rate', he)}</span>
            </div>
            <div class="atc-mini-metric-grid">
              <div class="atc-mini-metric">
                <span class="atc-mini-label">${he ? 'נשלחו בטווח' : 'Sent in Range'}</span>
                <strong class="atc-mini-val"><span class="m6-num" dir="ltr">${Number(dInRange.sent || 0).toLocaleString()}</span></strong>
              </div>
              <div class="atc-mini-metric is-accent">
                <span class="atc-mini-label">${he ? 'מצטבר כל הזמן' : 'All-Time Sent'}</span>
                <strong class="atc-mini-val"><span class="m6-num" dir="ltr">${Number(dAllTime.sent || 0).toLocaleString()}</span></strong>
              </div>
            </div>
            <div class="atc-split-list" style="margin-top:0.75rem;">
              <div class="atc-split-row"><span>✅ ${he ? 'נשלחו בהצלחה (SENT)' : 'Sent (SENT)'}${renderAtcTipBtn('smtp_status_sent', he)}</span><span class="m6-num" dir="ltr">${Number(dInRange.sent || 0)} · ${he ? 'סה״כ' : 'all'} ${Number(dAllTime.sent || 0)}</span></div>
              <div class="atc-split-row"><span>❌ ${he ? 'כשלי SMTP (FAILED_SMTP)' : 'SMTP Failed'}${renderAtcTipBtn('smtp_status_failed', he)}</span><span class="m6-num ${Number(dInRange.failed_smtp || 0) > 0 ? 'is-coral-text' : ''}" dir="ltr">${Number(dInRange.failed_smtp || 0)} · ${he ? 'סה״כ' : 'all'} ${Number(dAllTime.failed_smtp || 0)}</span></div>
              <div class="atc-split-row"><span>⏳ ${he ? 'דילוג צינון (Cooldown)' : 'Skipped Cooldown'}${renderAtcTipBtn('smtp_status_cooldown', he)}</span><span class="m6-num" dir="ltr">${Number(dInRange.skipped_cooldown || 0)} · ${he ? 'סה״כ' : 'all'} ${Number(dAllTime.skipped_cooldown || 0)}</span></div>
              <div class="atc-split-row"><span>🔕 ${he ? 'דילוג ביטול מייל (Opt-out)' : 'Skipped Opt-Out'}${renderAtcTipBtn('smtp_status_opt_out', he)}</span><span class="m6-num" dir="ltr">${Number(dInRange.skipped_opt_out || 0)} · ${he ? 'סה״כ' : 'all'} ${Number(dAllTime.skipped_opt_out || 0)}</span></div>
              ${
                Number(dInRange.test_outbox || 0) > 0 || Number(dAllTime.test_outbox || 0) > 0
                  ? `<div class="atc-split-row"><span>🧪 ${he ? 'תיבת בדיקה (TEST_OUTBOX)' : 'Test Outbox'}${renderAtcTipBtn('smtp_status_test_outbox', he)}</span><span class="m6-num" dir="ltr">${Number(dInRange.test_outbox || 0)} · ${he ? 'סה״כ' : 'all'} ${Number(dAllTime.test_outbox || 0)}</span></div>`
                  : ''
              }
            </div>
          </div>

          <div class="atc-panel" id="atc-alerts-inventory-panel">
            <div class="atc-panel-header-row">
              <h3 class="atc-panel-title">🛡️ ${he ? 'מצב צידים והצלת אפס-בונוס' : 'Alerts Inventory & Zero-Bonus Rescue'}${renderAtcTipBtn('alerts_inventory_statuses', he)}</h3>
              <span class="atc-telemetry-pill">${he ? 'תמונת מצב חיה · סה״כ:' : 'Live snapshot · Total:'} <strong class="m6-num" dir="ltr">${Number(alInv.total || 0).toLocaleString()}</strong></span>
            </div>
            <div class="atc-chip-row" style="margin-bottom:0.8rem;">
              <span class="atc-telemetry-pill is-signal">${he ? 'פעילים' : 'Active'} <strong class="m6-num" dir="ltr">${Number(alInv.active || 0)}</strong></span>
              <span class="atc-telemetry-pill is-brass">${he ? 'עם התאמה' : 'Triggered'} <strong class="m6-num" dir="ltr">${Number(alInv.triggered || 0)}</strong></span>
              <span class="atc-telemetry-pill">${he ? 'מושהים' : 'Paused'} <strong class="m6-num" dir="ltr">${Number(alInv.paused || 0)}</strong></span>
              <span class="atc-telemetry-pill">${he ? 'פגי תוקף' : 'Expired'} <strong class="m6-num" dir="ltr">${Number(alInv.expired || 0)}</strong></span>
            </div>
            <div class="atc-split-subhead">${he ? 'ערוץ עדכון בצידים חיים (פעילים + התאמה)' : 'Notification channel (live alerts)'}</div>
            ${
              liveChannelTotal > 0
                ? `
                  <div class="atc-device-bar">
                    <div class="atc-device-seg-desktop" style="width:${emailChanPct}%"></div>
                    <div class="atc-device-seg-tablet" style="width:${inAppChanPct}%"></div>
                  </div>
                  <div class="atc-split-list">
                    <div class="atc-split-row"><span><span class="atc-dot atc-dot-desktop"></span>${he ? 'מייל + אתר' : 'Email + In-App'}</span><span class="m6-num" dir="ltr">${Number(alInv.email_enabled_count || 0)} (${emailChanPct}%)</span></div>
                    <div class="atc-split-row"><span><span class="atc-dot atc-dot-tablet"></span>${he ? 'באתר בלבד' : 'In-App Only'}</span><span class="m6-num" dir="ltr">${Number(alInv.in_app_only_count || 0)} (${inAppChanPct}%)</span></div>
                  </div>
                `
                : `<div class="atc-panel-empty">${he ? 'אין כרגע צידים פעילים במעקב.' : 'No live alerts right now.'}</div>`
            }
            <div class="atc-panel-divider"></div>
            <div class="atc-rescue-box">
              <div>
                <div class="atc-split-subhead" style="margin-bottom:0.15rem;">${he ? 'שיעור הצלת חיפושי אפס-בונוס' : 'Zero-Bonus Rescue Rate'}${renderAtcTipBtn('zero_bonus_rescue_rate', he)}</div>
                <div class="atc-kpi-sub" style="margin-top:0;">
                  ${
                    he
                      ? `<span class="m6-num" dir="ltr">${Number(alInv.created_from_zero_bonus_in_range || 0)}</span> צידים נפתחו מתוך <span class="m6-num" dir="ltr">${Number(alInv.zero_bonus_searches_in_range || 0)}</span> חיפושי אפס-בונוס בטווח (סה״כ צידים חדשים: <span class="m6-num" dir="ltr">${Number(alInv.created_in_range || 0)}</span>)`
                      : `<span class="m6-num" dir="ltr">${Number(alInv.created_from_zero_bonus_in_range || 0)}</span> alerts from <span class="m6-num" dir="ltr">${Number(alInv.zero_bonus_searches_in_range || 0)}</span> zero-bonus searches (${Number(alInv.created_in_range || 0)} created in range)`
                  }
                </div>
              </div>
              <span class="atc-rescue-val m6-num" dir="ltr">${Number(alInv.zero_bonus_rescue_rate_pct || 0)}%</span>
            </div>
          </div>
        </section>

        <section class="atc-grid-equal">
          <div class="atc-panel" id="atc-alerts-tracked-dests-panel">
            <h3 class="atc-panel-title">📍 ${he ? 'יעדים הכי נעקבים בצייד הבונוסים' : 'Top Tracked Destinations'}${renderAtcTipBtn('top_tracked_dests', he)}</h3>
            <div class="atc-rank-list${trackedDests.length ? ' has-pill-col' : ''}">${trackedDestsHtml}</div>
          </div>
          <div class="atc-panel" id="atc-alerts-tracked-holidays-panel">
            <h3 class="atc-panel-title">🗓️ ${he ? 'חגים הכי נעקבים בצייד הבונוסים' : 'Top Tracked Holidays'}${renderAtcTipBtn('top_tracked_holidays', he)}</h3>
            <div class="atc-rank-list${trackedHols.length ? ' has-pill-col' : ''}">${trackedHolsHtml}</div>
          </div>
        </section>
      `;

      // --- Tab 3: Audience, Sources & Operations Data Preparation ---
      const audUsers = (audienceData && audienceData.users) || {};
      const audRef = (audienceData && audienceData.referrer_split) || { tracked_visits: 0, untracked_historical_visits: 0, items: [] };
      const audUtm = (audienceData && audienceData.utm_campaigns) || {
        tracked_utm_visits: 0,
        unique_utm_visitors: 0,
        total_page_visits: 0,
        utm_share_pct: 0,
        items: []
      };
      const audSearchProf = (audienceData && audienceData.search_profile) || { total_searches: 0, calendar_mode_split: [], party_size_split: [] };
      const audTime = (audienceData && audienceData.activity_israel_time) || { by_weekday: [], by_hour: [], tuesday_comparison: {} };
      const audHealth = (audienceData && audienceData.system_health) || { feedback: { total_in_range: 0, by_category: {}, failed_deliveries: 0 } };

      const formatUtmSourceMedium = (srcRaw, medRaw) => {
        const src = String(srcRaw || '').trim().toLowerCase();
        const med = String(medRaw || '').trim().toLowerCase();
        const rawCode = [src, med].filter(Boolean).join(' · ') || '—';
        let friendly = '';
        if (src === 'meta' && med === 'paid_social') {
          friendly = he ? '🎯 מודעות Meta (ממומן)' : '🎯 Meta Ads (Paid)';
        } else if (src === 'facebook' && med === 'page') {
          friendly = he ? '📘 עמוד פייסבוק (כפתור)' : '📘 Facebook Page (CTA)';
        } else if (src === 'facebook' && (med === 'organic' || med === 'social')) {
          friendly = he ? '📘 פייסבוק (אורגני)' : '📘 Facebook (Organic)';
        } else if (src === 'facebook' && med === 'paid_social') {
          friendly = he ? '🎯 פייסבוק (ממומן)' : '🎯 Facebook (Paid)';
        } else if (src === 'instagram' && (med === 'organic' || med === 'bio' || med === 'profile')) {
          friendly = he ? '📸 אינסטגרם (אורגני)' : '📸 Instagram (Organic)';
        } else if (src === 'instagram' && med === 'paid_social') {
          friendly = he ? '🎯 אינסטגרם (ממומן)' : '🎯 Instagram (Paid)';
        } else if (src === 'whatsapp') {
          friendly = he ? '💬 וואטסאפ' : '💬 WhatsApp';
        } else if (src === 'google' && (med === 'cpc' || med === 'paid')) {
          friendly = he ? '🔎 Google Ads (ממומן)' : '🔎 Google Ads (Paid)';
        } else if (src === 'email' && med === 'email_tuesday') {
          friendly = he ? '🏷️ מייל מבצע יום שלישי' : '🏷️ Tuesday Deal Email';
        } else if (src === 'email' && med === 'email_heatmap') {
          friendly = he ? '🔥 מייל רדאר מפת החום' : '🔥 Demand Heatmap Email';
        } else if (src === 'email' && med === 'email_holiday') {
          friendly = he ? '📅 מייל רדאר חגים וגשרים' : '📅 Holiday & Bridges Email';
        } else if (src === 'email' && med === 'email_weekend') {
          friendly = he ? '✈️ מייל סופ״ש ספונטני' : '✈️ Weekend Escape Email';
        } else if (src === 'email' && med === 'email_optin') {
          friendly = he ? '✉️ מייל הזמנת הצטרפות (Opt-In)' : '✉️ Opt-In Invite Email';
        } else if (src === 'email' && med === 'email_onboarding') {
          friendly = he ? '👋 מייל קליטה (Onboarding)' : '👋 Onboarding Drip Email';
        } else if (src === 'email') {
          friendly = he ? '✉️ דיוור במייל' : '✉️ Email Campaign';
        }
        if (friendly) {
          return `<div><strong>${esc(friendly)}</strong></div><div class="atc-mini-sub"><span class="m6-num" dir="ltr">${esc(rawCode)}</span></div>`;
        }
        return `<span class="m6-num" dir="ltr">${esc(rawCode)}</span>`;
      };

      const formatUtmCampaign = (campRaw) => {
        const camp = String(campRaw || '').trim().toLowerCase();
        if (!camp) return '—';
        const campMap = {
          elal_bonus_launch_v1: he ? 'קמפיין השקה V1 (אל על)' : 'EL AL Launch Campaign V1',
          cta_button: he ? 'כפתור פעולה בראש העמוד' : 'Page Top CTA Button',
          launch_posts: he ? 'פוסטי השקה אורגניים' : 'Organic Launch Posts'
        };
        if (campMap[camp]) {
          return `<div><strong>${esc(campMap[camp])}</strong></div><div class="atc-mini-sub"><span class="m6-num" dir="ltr">${esc(camp)}</span></div>`;
        }
        return `<span class="m6-num" dir="ltr">${esc(camp)}</span>`;
      };

      const formatUtmContent = (contentRaw) => {
        const content = String(contentRaw || '').trim().toLowerCase();
        if (!content) return '—';
        const contentMap = {
          ad1_launch_pain: he ? 'מודעה #1 · השקה וכאב החיפוש' : 'Ad #1 · Launch & Pain',
          ad2_holidays_bridges: he ? 'מודעה #2 · חגים וגשרים' : 'Ad #2 · Holidays & Bridges',
          ad3_oneway_hunter: he ? 'מודעה #3 · כיוון אחד וצייד' : 'Ad #3 · One-Way & Hunter',
          ad4_flycard_points: he ? 'מודעה #4 · FLY CARD ויתרה' : 'Ad #4 · FLY CARD Points',
          ad5_demo_reel_15s: he ? 'מודעה #5 · Reels הדגמה (15 שנ׳)' : 'Ad #5 · 15s Demo Reel'
        };
        if (contentMap[content]) {
          return `<div><strong>${esc(contentMap[content])}</strong></div><div class="atc-mini-sub"><span class="m6-num" dir="ltr">${esc(content)}</span></div>`;
        }
        const postMatch = content.match(/^post(\d+)$/);
        if (postMatch) {
          const postTitle = he ? `פוסט אורגני #${postMatch[1]}` : `Organic Post #${postMatch[1]}`;
          return `<div><strong>${esc(postTitle)}</strong></div><div class="atc-mini-sub"><span class="m6-num" dir="ltr">${esc(content)}</span></div>`;
        }
        return `<span class="m6-num" dir="ltr">${esc(content)}</span>`;
      };

      const utmItems = Array.isArray(audUtm.items) ? audUtm.items : [];
      const utmRowsHtml = utmItems
        .map((row) => {
          return `
            <tr>
              <td>${formatUtmSourceMedium(row.utm_source, row.utm_medium)}</td>
              <td>${formatUtmCampaign(row.utm_campaign)}</td>
              <td>${formatUtmContent(row.utm_content)}</td>
              <td><strong class="m6-num" dir="ltr">${Number(row.unique_visitors || 0)}</strong> <span class="atc-mini-sub m6-num" dir="ltr">(${Number(row.visits || 0)})</span></td>
              <td><span class="m6-num" dir="ltr">${Number(row.search_visitors || 0)} (${Number(row.search_rate_pct || 0)}%)</span></td>
              <td><span class="m6-num" dir="ltr">${Number(row.signin_visitors || 0)}</span></td>
              <td><strong class="m6-num" dir="ltr">${Number(row.alerts_created || 0)}</strong> <span class="atc-mini-sub m6-num" dir="ltr">(${Number(row.alert_rate_pct || 0)}%)</span></td>
              <td><span class="m6-num" dir="ltr">${Number(row.outbound_clicks || 0)}</span></td>
            </tr>
          `;
        })
        .join('');

      const formatReferrerDisplayLabel = (rawHost) => {
        const host = String(rawHost || '').trim().toLowerCase();
        if (!host || host === 'direct') {
          return `<span>${he ? 'כניסה ישירה / סימנייה' : 'Direct / Bookmark'}</span>`;
        }
        const friendlyMap = {
          'com.google.android.gm': he ? 'Gmail (אפליקציה)' : 'Gmail (App)',
          'com.google.android.googlequicksearchbox': he ? 'Google (אפליקציה)' : 'Google (App)',
          'mail.google.com': 'Gmail (Web)',
          'groups.google.com': 'Google Groups',
          'script.google.com': 'Google Apps Script',
          'com.whatsapp': 'WhatsApp',
          'whatsapp.com': 'WhatsApp',
          'org.telegram.messenger': 'Telegram',
          't.me': 'Telegram',
          'com.facebook.katana': he ? 'Facebook (אפליקציה)' : 'Facebook (App)',
          'com.facebook.orca': 'Messenger',
          'com.instagram.android': he ? 'Instagram (אפליקציה)' : 'Instagram (App)'
        };
        if (friendlyMap[host]) {
          return `<span>${esc(friendlyMap[host])}</span>`;
        }
        if (host === 'script.googleusercontent.com' || host.endsWith('-script.googleusercontent.com')) {
          return '<span>Google Apps Script</span>';
        }
        return `<span class="atc-rank-bidi" dir="ltr">${esc(String(rawHost || '').trim())}</span>`;
      };

      const refItems = Array.isArray(audRef.items) ? audRef.items : [];
      const maxRefVisits = Math.max(1, ...refItems.map((x) => Number(x.visits || 0)));
      const refHtml = refItems.length
        ? refItems
            .map((item) => {
              const v = Number(item.visits || 0);
              const w = Math.round((v / maxRefVisits) * 100);
              const rawRefHost = String(item.referrer_host || '').trim();
              const labelHtml = formatReferrerDisplayLabel(rawRefHost);
              const titleAttr = rawRefHost && rawRefHost.toLowerCase() !== 'direct'
                ? ` title="${esc(rawRefHost)}"`
                : '';
              return `
                <div class="atc-rank-row">
                  <strong class="atc-rank-label"${titleAttr}>${labelHtml}</strong>
                  <div class="atc-rank-track"><div class="atc-rank-fill" style="width:${w}%"></div></div>
                  <span class="atc-rank-val m6-num" dir="ltr">${v} (${item.share_pct || 0}%)</span>
                </div>
              `;
            })
            .join('')
        : `<div class="atc-empty-callout">${he ? 'טרם נמדדו מקורות הגעה בטווח זה — ביקורים חדשים יתועדו אוטומטית לפי דומיין מפנה.' : 'No tracked traffic sources in this range yet — new visits will be classified by referring domain.'}</div>`;

      const calSplit = Array.isArray(audSearchProf.calendar_mode_split) ? audSearchProf.calendar_mode_split : [];
      const wpCal = calSplit.find((c) => c.calendar_mode === 'WORKPLACE') || { search_count: 0, share_pct: 0 };
      const moeCal = calSplit.find((c) => c.calendar_mode === 'MOE') || { search_count: 0, share_pct: 0 };
      const partySplit = Array.isArray(audSearchProf.party_size_split) ? audSearchProf.party_size_split : [];
      const maxPartyCnt = Math.max(1, ...partySplit.map((p) => Number(p.search_count || 0)));
      const hasPartyZbPills = partySplit.some((p) => Number(p.search_count || 0) > 0);

      const browserItems = Array.isArray(audBrowser.items) ? audBrowser.items : [];
      const maxBrowserV = Math.max(1, ...browserItems.map((b) => Number(b.visits || 0)));

      // Israel Time 7-Day + 24-Hour Rhythm
      const byWeekday = Array.isArray(audTime.by_weekday) ? audTime.by_weekday : [];
      const byHour = Array.isArray(audTime.by_hour) ? audTime.by_hour : [];
      const tueComp = audTime.tuesday_comparison || {};
      const maxWeekdaySearches = Math.max(1, ...byWeekday.map((w) => Number(w.searches || 0)));
      const totalWeekdaySearches = byWeekday.reduce((acc, w) => acc + Number(w.searches || 0), 0);
      const totalWeekdayOutbound = byWeekday.reduce((acc, w) => acc + Number(w.outbound_clicks || 0), 0);
      const maxHourSearches = Math.max(1, ...byHour.map((h) => Number(h.searches || 0)));
      const peakHourObj = byHour.reduce(
        (best, cur) => (Number(cur.searches || 0) > Number(best.searches || 0) ? cur : best),
        { hour: 0, searches: 0 }
      );

      const tuesdayLiftBadgeHtml = (() => {
        const tipBtn = renderAtcTipBtn('tuesday_lift_badge', he);
        if (tueComp.tuesday_lift_pct != null) {
          const lift = Number(tueComp.tuesday_lift_pct);
          const sign = lift >= 0 ? '+' : '';
          return `<span class="atc-telemetry-pill ${lift >= 0 ? 'is-brass' : ''}">🏷️ ${he ? 'יום ג׳ (50%):' : 'Tue (50%):'} <strong class="m6-num" dir="ltr">${sign}${lift}%</strong> ${he ? 'מול ממוצע יתר הימים' : 'vs. other days avg'}${tipBtn}</span>`;
        }
        return `<span class="atc-telemetry-pill is-brass">🏷️ ${he ? 'חיפושי יום ג׳:' : 'Tuesday searches:'} <strong class="m6-num" dir="ltr">${Number(tueComp.tuesday_searches || 0)}</strong>${tipBtn}</span>`;
      })();

      const syncIsStale = Boolean(audHealth.is_inventory_stale);
      const syncAgeStr =
        audHealth.last_sync_age_hours != null
          ? he
            ? `לפני <span class="m6-num" dir="ltr">${Number(audHealth.last_sync_age_hours)}</span> שעות`
            : `<span class="m6-num" dir="ltr">${Number(audHealth.last_sync_age_hours)}</span>h ago`
          : (he ? 'טרם סונכרן' : 'Not synced');
      const syncTimeStr = audHealth.inventory_last_synced_at
        ? formatTimestampLocal(audHealth.inventory_last_synced_at)
        : '—';
      const fb = audHealth.feedback || { total_in_range: 0, by_category: {}, failed_deliveries: 0 };
      const fbCats = fb.by_category || {};

      const audienceTabHtml = `
        <section class="atc-kpi-strip atc-kpi-strip-4">
          <div class="atc-kpi-card" id="atc-kpi-users-total">
            <div class="atc-kpi-label">${he ? 'משתמשים רשומים' : 'Registered Users'}${renderAtcTipBtn('users_total_registered', he)}</div>
            <div class="atc-kpi-val"><span class="m6-num" dir="ltr">${Number(audUsers.total_registered || 0).toLocaleString()}</span></div>
            <div class="atc-kpi-sub">${he ? 'תמונת מצב חיה · ללא מנהלים (כשהסינון פעיל)' : 'Live snapshot · excluding admins when filtered'}</div>
          </div>
          <div class="atc-kpi-card" id="atc-kpi-users-new">
            <div class="atc-kpi-label">${he ? 'נרשמים חדשים בטווח' : 'New Users in Range'}${renderAtcTipBtn('users_new_in_range', he)}</div>
            <div class="atc-kpi-val" style="color:var(--m6-guest-cyan);"><span class="m6-num" dir="ltr">${Number(audUsers.new_in_range || 0).toLocaleString()}</span></div>
            <div class="atc-kpi-sub">${he ? 'הצטרפות דרך כניסת Gmail' : 'Joined via Gmail sign-in'}</div>
          </div>
          <div class="atc-kpi-card" id="atc-kpi-users-active">
            <div class="atc-kpi-label">${he ? 'משתמשים פעילים וחוזרים' : 'Active & Returning Users'}${renderAtcTipBtn('users_returning', he)}</div>
            <div class="atc-kpi-val"><span class="m6-num" dir="ltr">${Number(audUsers.active_in_range || 0).toLocaleString()}</span></div>
            <div class="atc-kpi-sub">${he ? 'חוזרים (2+ ימים / התחברות חוזרת):' : 'Returning:'} <span class="m6-num" dir="ltr">${Number(audUsers.returning_in_range || 0).toLocaleString()}</span></div>
          </div>
          <div class="atc-kpi-card is-engaged" id="atc-kpi-users-optin">
            <div class="atc-kpi-label">${he ? 'אישור התראות מייל' : 'Email Alerts Opt-In'}${renderAtcTipBtn('users_email_optin', he)}</div>
            <div class="atc-kpi-val" style="color:var(--m6-atc-signal-green);"><span class="m6-num" dir="ltr">${Number(audUsers.notifications_opt_in_pct || 0)}%</span></div>
            <div class="atc-kpi-sub">${he ? 'תמונת מצב חיה ·' : 'Live snapshot ·'} <span class="m6-num" dir="ltr">${Number(audUsers.notifications_enabled_count || 0).toLocaleString()}</span> ${he ? 'מתוך' : 'of'} <span class="m6-num" dir="ltr">${Number(audUsers.total_registered || 0).toLocaleString()}</span> ${he ? 'משתמשים' : 'users'}</div>
          </div>
        </section>

        <section class="atc-panel" id="atc-utm-campaigns-panel">
          <div class="atc-panel-header-row">
            <h3 class="atc-panel-title">📣 ${he ? 'קמפיינים ומודעות (UTM Attribution)' : 'Campaigns & Ads (UTM Attribution)'}${renderAtcTipBtn('utm_campaigns', he)}</h3>
            <div style="display:flex;align-items:center;gap:0.5rem;flex-wrap:wrap;">
              <span class="atc-telemetry-pill">${he ? 'ביקורי UTM:' : 'UTM visits:'} <strong class="m6-num" dir="ltr">${Number(audUtm.tracked_utm_visits || 0).toLocaleString()} (${Number(audUtm.utm_share_pct || 0)}%)</strong></span>
              <a class="atc-btn atc-btn-sm" id="atc-export-utm-csv-link" href="/api/v1/admin/analytics/export.csv?range=${encodeURIComponent(r)}&dataset=utm&exclude_admin=${exAdm}">${he ? 'ייצוא UTM CSV ⬇' : 'UTM CSV ⬇'}</a>
            </div>
          </div>
          ${
            utmItems.length
              ? `
                <p class="atc-panel-sub">${he ? 'ייחוס צד־ראשון ללא קוקיז: מבקרים ייחודיים ← חיפוש יזום (Search) ← התחברות Gmail ← יצירת צייד (Lead) ← קליק לאל על.' : 'Cookie-free first-party attribution: unique visitors → manual search → Gmail sign-in → Bonus Hunter alert (Lead) → EL AL click.'}</p>
                <div style="overflow-x:auto;">
                  <table class="atc-zero-table" id="atc-utm-table">
                    <thead>
                      <tr>
                        <th>${he ? 'מקור / מדיום' : 'Source / Medium'}</th>
                        <th>${he ? 'קמפיין' : 'Campaign'}</th>
                        <th>${he ? 'מודעה / תוכן' : 'Ad / Content'}</th>
                        <th>${he ? 'מבקרים (ביקורים)' : 'Visitors (Visits)'}</th>
                        <th>${he ? 'חיפשו (Search)' : 'Searched'}</th>
                        <th>${he ? 'התחברו' : 'Sign-ins'}</th>
                        <th>${he ? 'ציידים (Lead)' : 'Alerts (Lead)'}</th>
                        <th>${he ? 'קליקים לאל על' : 'EL AL Clicks'}</th>
                      </tr>
                    </thead>
                    <tbody>${utmRowsHtml}</tbody>
                  </table>
                </div>
              `
              : `<div class="atc-empty-callout">${he ? 'טרם התקבלו ביקורים עם תגיות UTM בטווח זה — ברגע שגולשים ילחצו על מודעות Meta או כפתור העמוד (?utm_source=meta&utm_campaign=...), פילוח ההמרות לכל מודעה יופיע כאן אוטומטית.' : 'No UTM-tagged visits recorded in this range yet — once visitors click Meta Ads or tagged social links (?utm_source=meta&utm_campaign=...), per-ad funnel attribution will appear here automatically.'}</div>`
          }
        </section>

        <section class="atc-grid-equal">
          <div class="atc-panel" id="atc-referrers-panel">
            <div class="atc-panel-header-row">
              <h3 class="atc-panel-title">🌐 ${he ? 'מקורות הגעה (Referrer Host)' : 'Traffic Sources (Referrer Host)'}${renderAtcTipBtn('referrer_sources', he)}</h3>
              <span class="atc-telemetry-pill">${he ? 'ביקורים מדודים:' : 'Tracked:'} <strong class="m6-num" dir="ltr">${Number(audRef.tracked_visits || 0).toLocaleString()}</strong></span>
            </div>
            <div class="atc-rank-list">${refHtml}</div>
            ${
              Number(audRef.untracked_historical_visits || 0) > 0
                ? `<div class="atc-transparency-note">ℹ️ ${he ? `קיימים ${Number(audRef.untracked_historical_visits).toLocaleString()} ביקורים היסטוריים שקדמו למדידת מקורות הגעה — האחוזים מחושבים מתוך ביקורים מדודים בלבד.` : `${Number(audRef.untracked_historical_visits).toLocaleString()} historical visits predate referrer tracking; shares are based on tracked visits only.`}</div>`
                : ''
            }
          </div>

          <div class="atc-panel" id="atc-search-profile-panel">
            <div class="atc-panel-header-row">
              <h3 class="atc-panel-title">🧭 ${he ? 'פרופיל חיפושים — לוח חופשות והרכב נוסעים' : 'Search Profile — Calendar & Party Size'}${renderAtcTipBtn('search_profile_panel', he)}</h3>
              <span class="atc-telemetry-pill">${he ? 'חיפושים:' : 'Searches:'} <strong class="m6-num" dir="ltr">${Number(audSearchProf.total_searches || 0).toLocaleString()}</strong></span>
            </div>
            ${
              Number(audSearchProf.total_searches || 0) > 0
                ? `
                  <div class="atc-split-subhead">${he ? 'לוח חופשות (עבודה מול בתי ספר)' : 'Calendar mode (Workplace vs. School)'}${renderAtcTipBtn('calendar_mode_split', he)}</div>
                  <div class="atc-mode-bar">
                    <div class="atc-mode-seg-elal" style="width:${wpCal.share_pct || 0}%"></div>
                    <div class="atc-mode-seg-all" style="width:${moeCal.share_pct || 0}%"></div>
                  </div>
                  <div class="atc-split-list">
                    <div class="atc-split-row"><span><span class="atc-dot atc-dot-desktop"></span>${he ? 'ימי עבודה (WORKPLACE)' : 'Workplace'}</span><span class="m6-num" dir="ltr">${wpCal.search_count || 0} (${wpCal.share_pct || 0}%)</span></div>
                    <div class="atc-split-row"><span><span class="atc-dot atc-dot-brass"></span>${he ? 'חופשות בתי ספר (MOE)' : 'School (MoE)'}</span><span class="m6-num" dir="ltr">${moeCal.search_count || 0} (${moeCal.share_pct || 0}%)</span></div>
                  </div>
                  <div class="atc-panel-divider"></div>
                  <div class="atc-split-subhead">${he ? 'הרכב נוסעים ושיעור אפס-בונוס' : 'Party size & zero-bonus rate'}${renderAtcTipBtn('party_size_zb', he)}</div>
                  <div class="atc-rank-list${hasPartyZbPills ? ' has-pill-col' : ''}">
                    ${partySplit
                      .map((p) => {
                        const cnt = Number(p.search_count || 0);
                        const w = Math.round((cnt / maxPartyCnt) * 100);
                        const zb = Number(p.zero_bonus_rate_pct || 0);
                        const paxLabel = he ? `${p.bucket} נוסעים` : `${p.bucket} pax`;
                        const zbPillHtml = cnt > 0
                          ? `<span class="atc-zb-mini-pill" title="${he ? 'אחוז חיפושים ללא בונוס להרכב זה' : 'Zero-bonus rate'}"><span class="m6-num" dir="ltr">${zb}%</span> ${he ? 'אפס' : '0-bon'}</span>`
                          : '';
                        const pillCell = hasPartyZbPills ? `<span class="atc-rank-pill-slot">${zbPillHtml}</span>` : '';
                        return `
                          <div class="atc-rank-row">
                            <strong class="atc-rank-label" title="${esc(paxLabel)}">${esc(paxLabel)}</strong>
                            <div class="atc-rank-track"><div class="atc-rank-fill" style="width:${w}%"></div></div>
                            <span class="atc-rank-val m6-num" dir="ltr">${cnt} (${p.share_pct || 0}%)</span>
                            ${pillCell}
                          </div>
                        `;
                      })
                      .join('')}
                  </div>
                `
                : `<div class="atc-empty-callout">${he ? 'אין חיפושים יזומים בטווח זה — נסו להרחיב ל-30 ימים או ״כל הזמן״.' : 'No user searches in this range — try 30d or All Time.'}</div>`
            }
          </div>
        </section>

        <section class="atc-grid-equal">
          <div class="atc-panel" id="atc-browsers-pwa-panel">
            <h3 class="atc-panel-title">💻 ${he ? 'דפדפנים ושימוש באפליקציה (PWA)' : 'Browsers & Installed PWA Usage'}${renderAtcTipBtn('browsers_pwa_panel', he)}</h3>
            <div class="atc-split-subhead">${he ? 'התפלגות דפדפנים' : 'Browser family split'}</div>
            ${
              browserItems.length
                ? `
                  <div class="atc-rank-list">
                    ${browserItems
                      .map((b) => {
                        const v = Number(b.visits || 0);
                        const w = Math.round((v / maxBrowserV) * 100);
                        const browserLabel = formatBrowserLabel(b.ua_family);
                        return `
                          <div class="atc-rank-row">
                            <strong class="atc-rank-label" title="${esc(browserLabel)}">${esc(browserLabel)}</strong>
                            <div class="atc-rank-track"><div class="atc-rank-fill" style="width:${w}%"></div></div>
                            <span class="atc-rank-val m6-num" dir="ltr">${v} (${b.share_pct || 0}%)</span>
                          </div>
                        `;
                      })
                      .join('')}
                  </div>
                `
                : `<div class="atc-panel-empty">${he ? 'טרם נמדדו דפדפנים בטווח זה.' : 'No browser telemetry in this range yet.'}</div>`
            }
            <div class="atc-panel-divider"></div>
            <div class="atc-split-subhead">${he ? 'אופן פתיחה (PWA מותקן מול דפדפן)' : 'Display mode (Installed PWA vs. Browser)'}${renderAtcTipBtn('pwa_display_mode', he)}</div>
            ${
              Number(audPwa.tracked_visits || 0) > 0
                ? `
                  <div class="atc-device-bar">
                    <div class="atc-device-seg-mobile" style="width:${audPwa.pwa_share_pct || 0}%"></div>
                    <div class="atc-device-seg-desktop" style="width:${audPwa.browser_share_pct || 0}%"></div>
                  </div>
                  <div class="atc-split-list">
                    <div class="atc-split-row"><span><span class="atc-dot atc-dot-mobile"></span>${he ? 'אפליקציה מותקנת (PWA)' : 'Installed PWA'}</span><span class="m6-num" dir="ltr">${Number(audPwa.pwa_visits || 0)} (${audPwa.pwa_share_pct || 0}%)</span></div>
                    <div class="atc-split-row"><span><span class="atc-dot atc-dot-desktop"></span>${he ? 'דפדפן רגיל' : 'Standard Browser'}</span><span class="m6-num" dir="ltr">${Number(audPwa.browser_visits || 0)} (${audPwa.browser_share_pct || 0}%)</span></div>
                  </div>
                `
                : `<div class="atc-panel-empty">${he ? 'טרם נמדד פילוח PWA בטווח זה.' : 'No PWA display-mode telemetry in range yet.'}</div>`
            }
            ${
              Number(audBrowser.untracked_historical_visits || 0) > 0 || Number(audPwa.untracked_historical_visits || 0) > 0
                ? `<div class="atc-transparency-note">ℹ️ ${he ? `היסטוריה חלקית: ${Math.max(Number(audBrowser.untracked_historical_visits || 0), Number(audPwa.untracked_historical_visits || 0)).toLocaleString()} ביקורים קדמו למדידת דפדפן/PWA.` : `Partial history: ${Math.max(Number(audBrowser.untracked_historical_visits || 0), Number(audPwa.untracked_historical_visits || 0)).toLocaleString()} visits predate browser/PWA tracking.`}</div>`
                : ''
            }
          </div>

          <div class="atc-panel" id="atc-system-health-panel">
            <div class="atc-panel-header-row">
              <h3 class="atc-panel-title">🩺 ${he ? 'בריאות סנכרון מלאי אל על ופידבקים' : 'EL AL Inventory Sync & Feedback'}${renderAtcTipBtn('inventory_freshness', he)}</h3>
              <span class="atc-telemetry-pill ${syncIsStale ? 'is-coral' : 'is-signal'}">
                <span class="atc-status-dot ${syncIsStale ? 'is-stale' : 'is-fresh'}"></span>
                ${syncIsStale ? (he ? 'מלאי מיושן' : 'Stale Inventory') : (he ? 'מלאי מעודכן' : 'Inventory Fresh')}
              </span>
            </div>
            <div class="atc-mini-metric-grid">
              <div class="atc-mini-metric">
                <span class="atc-mini-label">${he ? 'טיסות בונוס חיות במלאי' : 'Live Bonus Flights'}</span>
                <strong class="atc-mini-val"><span class="m6-num" dir="ltr">${Number(audHealth.live_flights_count || 0).toLocaleString()}</span></strong>
              </div>
              <div class="atc-mini-metric">
                <span class="atc-mini-label">${he ? 'סנכרון אחרון' : 'Last Sync'}</span>
                <strong class="atc-mini-val atc-mini-val-sm"><span class="m6-num" dir="ltr">${esc(syncTimeStr)}</span></strong>
                <span class="atc-mini-sub">${syncAgeStr}</span>
              </div>
            </div>
            <div class="atc-panel-divider"></div>
            <div class="atc-split-subhead">${he ? 'פידבקים שהתקבלו בטווח' : 'Feedback Submissions in Range'}</div>
            ${
              Number(fb.total_in_range || 0) > 0
                ? `
                  <div class="atc-chip-row">
                    <span class="atc-telemetry-pill">${he ? 'סה״כ' : 'Total'} <strong class="m6-num" dir="ltr">${Number(fb.total_in_range || 0)}</strong></span>
                    <span class="atc-telemetry-pill is-coral">🐞 ${he ? 'באגים' : 'Bugs'} <strong class="m6-num" dir="ltr">${Number(fbCats.bug || 0)}</strong></span>
                    <span class="atc-telemetry-pill is-brass">💡 ${he ? 'רעיונות' : 'Ideas'} <strong class="m6-num" dir="ltr">${Number(fbCats.idea || 0)}</strong></span>
                    <span class="atc-telemetry-pill">💬 ${he ? 'כללי' : 'General'} <strong class="m6-num" dir="ltr">${Number(fbCats.general || 0)}</strong></span>
                    ${
                      Number(fb.failed_deliveries || 0) > 0
                        ? `<span class="atc-telemetry-pill is-coral">⚠️ ${he ? 'כשלי מייל:' : 'Mail failures:'} <strong class="m6-num" dir="ltr">${Number(fb.failed_deliveries || 0)}</strong></span>`
                        : ''
                    }
                  </div>
                `
                : `<div class="atc-panel-empty">${he ? 'לא נשלחו פידבקים בטווח שנבחר.' : 'No feedback submissions in the selected range.'}</div>`
            }
          </div>
        </section>

        <section class="atc-panel" id="atc-israel-time-panel">
          <div class="atc-panel-header-row">
            <div>
              <h3 class="atc-panel-title">🇮🇱 ${he ? 'דופק פעילות לפי יום ושעה — שעון ישראל (Asia/Jerusalem)' : 'Israel Time Activity Pulse (Asia/Jerusalem)'}${renderAtcTipBtn('weekday_clicks_arrow', he)}</h3>
              <p class="atc-panel-sub" style="margin-bottom:0;">${he ? 'חיפושים ומעברים לאל על לפי שעון ישראל — לזיהוי עומסי מבצע יום שלישי (50%) ותזמון סנכרון מלאי.' : 'Searches & outbound clicks in Israel local time — track Tuesday 50% lift and peak sync windows.'}</p>
            </div>
            ${tuesdayLiftBadgeHtml}
          </div>
          ${
            totalWeekdaySearches > 0 || totalWeekdayOutbound > 0
              ? `
                <div class="atc-weekday-grid" role="list" aria-label="${he ? 'פעילות לפי יום בשבוע' : 'Activity by weekday'}">
                  ${byWeekday
                    .map((w) => {
                      const sCnt = Number(w.searches || 0);
                      const cCnt = Number(w.outbound_clicks || 0);
                      const hPct = sCnt > 0 ? Math.max(8, Math.round((sCnt / maxWeekdaySearches) * 100)) : 2;
                      const isTue = Boolean(w.is_tuesday);
                      return `
                        <div class="atc-weekday-col ${isTue ? 'is-tuesday' : ''}" role="listitem" title="${esc(he ? w.label_he : w.label_en)} · ${he ? 'חיפושים:' : 'Searches:'} ${sCnt} · ${he ? 'מעברים:' : 'Clicks:'} ${cCnt}">
                          ${isTue ? '<span class="atc-tue-badge">50%</span>' : '<span class="atc-tue-spacer" aria-hidden="true"></span>'}
                          <span class="atc-weekday-val m6-num" dir="ltr">${sCnt}</span>
                          <div class="atc-weekday-bar-track">
                            <div class="atc-weekday-bar-fill ${isTue ? 'is-tuesday' : ''}" style="height:${hPct}%"></div>
                          </div>
                          <span class="atc-weekday-lbl">${esc(he ? w.label_he : w.label_en)}</span>
                          <span class="atc-weekday-clicks m6-num" dir="ltr">${cCnt > 0 ? `${cCnt}↗` : '·'}</span>
                        </div>
                      `;
                    })
                    .join('')}
                </div>
                <div class="atc-panel-divider"></div>
                <div class="atc-hour-strip-head">
                  <span class="atc-split-subhead" style="margin:0;">${he ? 'פס חום שעתי (00–23 שעון ישראל)' : '24-Hour Demand Strip (00–23 Israel Time)'}${renderAtcTipBtn('hourly_heat_strip', he)}</span>
                  <span class="atc-hour-peak">${he ? 'שעת שיא:' : 'Peak hour:'} <strong class="m6-num" dir="ltr">${String(peakHourObj.hour || 0).padStart(2, '0')}:00</strong> (<span class="m6-num" dir="ltr">${Number(peakHourObj.searches || 0)}</span>)</span>
                </div>
                <div class="atc-hour-strip" dir="ltr" role="list" aria-label="${he ? 'חיפושים לפי שעה ביממה' : 'Searches by hour'}">
                  ${byHour
                    .map((h) => {
                      const cnt = Number(h.searches || 0);
                      const ratio = cnt / maxHourSearches;
                      const level = cnt === 0 ? 0 : ratio < 0.25 ? 1 : ratio < 0.55 ? 2 : ratio < 0.8 ? 3 : 4;
                      const hh = String(h.hour).padStart(2, '0');
                      return `
                        <div class="atc-hour-cell is-lvl-${level}" role="listitem" title="${hh}:00 | ${he ? 'חיפושים:' : 'Searches:'} ${cnt} | ${he ? 'מעברים:' : 'Clicks:'} ${Number(h.outbound_clicks || 0)}">
                          <span class="atc-hour-cnt m6-num">${cnt > 0 ? cnt : ''}</span>
                          <span class="atc-hour-lbl m6-num">${hh}</span>
                        </div>
                      `;
                    })
                    .join('')}
                </div>
              `
              : `<div class="atc-empty-callout">${he ? 'אין עדיין מספיק פעילות בטווח זה להצגת התפלגות יומית ושעתית — עברו לטווח ״30 ימים״ או ״כל הזמן״.' : 'Not enough activity in this range for weekday/hourly distribution — switch to 30d or All Time.'}</div>`
          }
        </section>
      `;

      const ranges = [
        ['1d', he ? 'היום' : 'Today'],
        ['7d', he ? '7 ימים' : '7d'],
        ['30d', he ? '30 ימים' : '30d'],
        ['90d', he ? '90 ימים' : '90d'],
        ['all', he ? 'כל הזמן' : 'All Time']
      ];

      const cutoffUtcPreview = convertLocalDateTimeToUtcIso(m6State.adminResetCutoffLocal);
      const cutoffLocalDisplay = cutoffUtcPreview ? formatTimestampLocal(cutoffUtcPreview) : (m6State.adminResetCutoffLocal || '');

      const confirmBarHtml = m6State.adminResetConfirmPending
        ? `
          <div class="atc-reset-confirm-bar" id="atc-reset-confirm-bar" role="alertdialog" aria-live="assertive" aria-labelledby="atc-reset-confirm-title">
            <div class="atc-reset-confirm-copy">
              <strong id="atc-reset-confirm-title">⚠️ ${he ? 'אישור מחיקה קבועה ממסד הנתונים' : 'Confirm Permanent Database Deletion'}</strong>
              <p>
                ${
                  m6State.adminResetMode === 'all'
                    ? (he
                        ? 'פעולה זו תמחק לצמיתות את כלל אירועי האנליטיקס ממסד הנתונים ולא ניתן יהיה לשחזר אותם.'
                        : 'This will permanently delete ALL analytics events from the database and cannot be undone.')
                    : (he
                        ? `פעולה זו תמחק לצמיתות את כל אירועי האנליטיקס שנוצרו לפני <span class="m6-num" dir="ltr">${esc(cutoffLocalDisplay)}</span> (זמן UTC: <span class="m6-num" dir="ltr">${esc(cutoffUtcPreview || '')}</span>). אירועים מאוחרים יותר יישמרו.`
                        : `This will permanently delete all analytics events created before <span class="m6-num" dir="ltr">${esc(cutoffUtcPreview || '')}</span> (UTC). Newer events will be preserved.`)
                }
              </p>
            </div>
            <div class="atc-reset-confirm-actions">
              <button type="button" class="atc-btn atc-btn-danger-solid" id="atc-reset-confirm-btn" ${m6State.adminResetSubmitting ? 'disabled' : ''}>
                ${m6State.adminResetSubmitting ? (he ? 'מוחק...' : 'Deleting...') : (he ? 'כן, מחק לצמיתות' : 'Yes, Delete Permanently')}
              </button>
              <button type="button" class="atc-btn" id="atc-reset-cancel-btn" ${m6State.adminResetSubmitting ? 'disabled' : ''}>
                ${he ? 'ביטול' : 'Cancel'}
              </button>
            </div>
          </div>
        `
        : '';

      const resetPanelHtml = m6State.adminResetPanelOpen
        ? `
          <section class="atc-panel atc-reset-panel" id="atc-reset-panel" aria-label="${he ? 'איפוס ומחיקת נתוני אנליטיקס' : 'Reset and delete analytics data'}">
            <div class="atc-reset-header">
              <div>
                <h3 class="atc-panel-title" style="margin-bottom:0.2rem;">🗑️ ${he ? 'מחיקה קבועה ואיפוס נתוני אנליטיקס' : 'Permanent Analytics Deletion & Reset'}</h3>
                <p class="atc-reset-sub">${he ? 'פעולה זו מוגנת בהרשאות אדמין ובאימות CSRF ומוחקת נתונים לצמיתות ממסד הנתונים.' : 'Protected by admin authorization and CSRF verification; deletes records permanently from SQLite.'}</p>
              </div>
              <button type="button" class="atc-btn" id="atc-reset-close-btn">${he ? 'סגור' : 'Close'}</button>
            </div>
            <div class="atc-reset-modes">
              <label class="atc-reset-radio-card ${m6State.adminResetMode === 'before' ? 'is-selected' : ''}">
                <input type="radio" name="atc-reset-mode" value="before" ${m6State.adminResetMode === 'before' ? 'checked' : ''} />
                <div>
                  <strong>${he ? 'מחיקה לפני תאריך ושעה סף' : 'Delete Before Date & Time Cutoff'}</strong>
                  <div class="atc-reset-radio-desc">${he ? 'מוחק רק אירועים שנוצרו לפני מועד הסף (אירועים מאוחרים יותר נשמרים).' : 'Deletes only events created before the selected cutoff (newer events remain).'}</div>
                </div>
              </label>
              <label class="atc-reset-radio-card ${m6State.adminResetMode === 'all' ? 'is-selected' : ''}">
                <input type="radio" name="atc-reset-mode" value="all" ${m6State.adminResetMode === 'all' ? 'checked' : ''} />
                <div>
                  <strong>${he ? 'איפוס מלא (מחיקת כל הנתונים)' : 'Full Reset (Delete All Events)'}</strong>
                  <div class="atc-reset-radio-desc">${he ? 'מוחק לצמיתות את כלל אירועי האנליטיקס ממסד הנתונים.' : 'Permanently removes every analytics event from the database.'}</div>
                </div>
              </label>
            </div>
            ${
              m6State.adminResetMode === 'before'
                ? `
                  <div class="atc-reset-cutoff-row">
                    <label for="atc-reset-cutoff" class="atc-reset-cutoff-label">${he ? 'מחק אירועים לפני מועד סף (זמן מקומי בדפדפן, מומר אוטומטית ל-UTC):' : 'Delete events before cutoff (browser local time, auto-converted to UTC):'}</label>
                    <input type="datetime-local" id="atc-reset-cutoff" class="atc-datetime-input" dir="ltr" value="${esc(m6State.adminResetCutoffLocal)}" />
                  </div>
                `
                : ''
            }
            <div class="atc-reset-footer">
              <button type="button" class="atc-btn atc-btn-danger-outline" id="atc-reset-request-btn" ${m6State.adminResetSubmitting ? 'disabled' : ''}>
                ${he ? 'המשך לאישור מחיקה' : 'Continue to Confirmation'}
              </button>
            </div>
            ${confirmBarHtml}
          </section>
        `
        : '';

      const organicVisitsVal = k.organic_visits != null ? Number(k.organic_visits) : Number(k.unique_visitor_days || 0);
      const uniqueOrganicVal = k.unique_organic_visitors != null ? Number(k.unique_organic_visitors) : Number(k.unique_visitor_days || 0);
      const engagedUsersVal = Number(k.engaged_users || 0);
      const engagedRateVal = Number(k.engaged_rate_pct || 0);
      const totalSearchesVal = Number(k.total_searches || 0);
      const uniqueSearchersVal = Number(k.unique_searchers || 0);
      const avgSearchesVal = Number(k.avg_searches_per_searcher || 0);
      const zeroBonusCntVal = Number(k.zero_bonus_searches || 0);
      const elalClicksVal = Number(k.elal_clicks_total || 0);
      const elalFromAlertsVal = Number(k.elal_clicks_from_alerts || 0);
      const outboundTotalVal = Number(k.outbound_clicks_total || 0);
      const alertsSentVal = Number(k.alerts_emails_sent || 0);
      const alertsSentAllTimeVal = Number(k.alerts_emails_sent_all_time || 0);
      const proposalsSharedVal = Number(k.proposals_shared || 0);
      const proposalsEmailedVal = Number(k.proposals_emailed || 0);
      const hasCrossFilter = Boolean(m6State.adminCrossFilter && (m6State.adminCrossFilter.dest || m6State.adminCrossFilter.holiday));

      // --- Tab 4: Executive AI Briefing & Operational Signals Data Preparation ---
      const briefingSafe = briefingData && typeof briefingData === 'object' ? briefingData : {};
      const activeBriefingPayload = getActiveBriefingPayload(briefingSafe, aiKey);
      const briefingCounts = computeBriefingCounts(activeBriefingPayload);
      const briefingTotal = briefingCounts.total;
      const briefingBadgeTone = computeBriefingBadgeTone(briefingCounts);
      const activeBriefingFilter = ['all', 'problem', 'strength', 'opportunity'].includes(m6State.adminBriefingFilter)
        ? m6State.adminBriefingFilter
        : 'all';
      m6State.adminBriefingFilter = activeBriefingFilter;

      const briefingTabHtml = renderAdminBriefingTabHtml({
        deterministicBriefing: briefingSafe,
        aiResp: m6State.adminAiBriefingKey === aiKey ? m6State.adminAiBriefing : null,
        aiKey,
        r,
        isAllTimeRange,
        uniqueOrganicVal,
        totalSearchesVal,
        filterKey: activeBriefingFilter,
        isLoading: Boolean(m6State.adminAiBriefingLoading),
        errorMsg: m6State.adminAiBriefingError,
        he
      });

      // --- Tab 5: Mailing (Newsletter Studio, Quota, Onboarding & History) ---
      const mailOverviewSafe = mailOverview && typeof mailOverview === 'object' ? mailOverview : {};
      const mailAudience = mailOverviewSafe.audience || mailOverviewSafe.audience_stats || {};
      const mailQuotaRaw = mailOverviewSafe.quota || {};
      const mailOnboardingObj = mailOverviewSafe.onboarding || {};
      const mailOnboardingStats = mailOnboardingObj.stats || {};
      const mailRecentCampaigns = Array.isArray(mailOverviewSafe.recent_campaigns) ? mailOverviewSafe.recent_campaigns : [];
      const mailEmailConfigured = mailOverviewSafe.email_configured !== false;

      const qDailyCap = Number(mailQuotaRaw.daily_cap != null ? mailQuotaRaw.daily_cap : mailingDailyCap);
      const qAlertsReserve = Number(mailQuotaRaw.alerts_reserve != null ? mailQuotaRaw.alerts_reserve : mailingAlertsReserve);
      const qAlertsSentToday = Number(mailQuotaRaw.alerts_sent_today || 0);
      const qCampaignsSentToday = Number(mailQuotaRaw.campaigns_sent_today || 0);
      const qEffectiveAlertsReserved =
        mailQuotaRaw.effective_alerts_reserved != null
          ? Number(mailQuotaRaw.effective_alerts_reserved)
          : Math.max(qAlertsReserve, qAlertsSentToday);
      const qCampaignBudgetToday =
        mailQuotaRaw.campaign_budget_today != null
          ? Number(mailQuotaRaw.campaign_budget_today)
          : Math.max(0, qDailyCap - qEffectiveAlertsReserved);
      const qAvailableForCampaigns =
        mailQuotaRaw.available_for_campaigns != null
          ? Number(mailQuotaRaw.available_for_campaigns)
          : Math.max(0, qCampaignBudgetToday - qCampaignsSentToday);
      const qUsedPct = qCampaignBudgetToday > 0 ? Math.min(100, Math.round((qCampaignsSentToday / qCampaignBudgetToday) * 100)) : 100;

      const mailOptedInCount = Number(mailAudience.opted_in_count || 0);
      const mailUnsetCount = Number(mailAudience.unset_count || 0);
      const mailOptedOutCount = Number(mailAudience.opted_out_count || 0);
      const mailTotalVerified = Number(mailAudience.total_verified_users || 0);

      const mailingTypeOptions = [
        ['tuesday_deal', he ? '🏷️ מבצע יום שלישי (50% נקודות + דיל חם)' : '🏷️ Tuesday 50% Points Deal + Hot Pick'],
        ['heatmap_hot_drop', he ? '🔥 רדאר מפת החום (יעד מבוקש שהתפנה)' : '🔥 Demand Heatmap Hot Drop'],
        ['holiday_radar', he ? '📅 רדאר חגים וגשרים עונתי' : '📅 Seasonal Holiday & Bridges Radar'],
        ['weekend_escape', he ? '✈️ סופ״ש ספונטני בבונוס (יעדים קרובים)' : '✈️ Spontaneous Bonus Weekend Escape'],
        ['opt_in_invite', he ? '✉️ הזמנת הצטרפות חד-פעמית (Opt-In)' : '✉️ One-Time Opt-In Invite']
      ];
      const mailingTypeLabelMap = {
        tuesday_deal: he ? 'מבצע יום שלישי' : 'Tuesday Deal',
        heatmap_hot_drop: he ? 'רדאר מפת החום' : 'Heatmap Hot Drop',
        holiday_radar: he ? 'רדאר חגים וגשרים' : 'Holiday Radar',
        weekend_escape: he ? 'סופ״ש ספונטני' : 'Weekend Escape',
        opt_in_invite: he ? 'הזמנת Opt-In' : 'Opt-In Invite',
        onboarding_step_1: he ? 'Onboarding יום 0' : 'Onboarding Day 0',
        onboarding_step_2: he ? 'Onboarding יום 3' : 'Onboarding Day 3',
        onboarding_step_3: he ? 'Onboarding יום 7' : 'Onboarding Day 7'
      };
      const campaignStatusLabelMap = {
        DRAFT: { cls: 'is-draft', he: 'טיוטה', en: 'Draft' },
        SENDING: { cls: 'is-sending', he: 'שולח...', en: 'Sending...' },
        SENT: { cls: 'is-sent', he: 'נשלח', en: 'Sent' },
        PARTIAL: { cls: 'is-partial', he: 'חלקי (מכסה/שגיאה)', en: 'Partial' },
        FAILED: { cls: 'is-failed', he: 'נכשל', en: 'Failed' },
        CANCELLED: { cls: 'is-muted', he: 'בוטל', en: 'Cancelled' }
      };

      const selectedMailType = mailingTypeOptions.some(([kType]) => kType === m6State.adminMailingType)
        ? m6State.adminMailingType
        : 'tuesday_deal';
      m6State.adminMailingType = selectedMailType;
      const activeDraft = m6State.adminMailingDraft && typeof m6State.adminMailingDraft === 'object' ? m6State.adminMailingDraft : null;
      const overrideCandidates = Array.isArray(m6State.adminMailingCandidates) ? m6State.adminMailingCandidates : [];
      const supportsOverride = selectedMailType === 'heatmap_hot_drop' || selectedMailType === 'holiday_radar' || selectedMailType === 'tuesday_deal';
      const overrideLabelText =
        selectedMailType === 'holiday_radar'
          ? (he ? 'חג מועדף (אופציונלי)' : 'Target Holiday (optional)')
          : (he ? 'יעד מועדף (אופציונלי)' : 'Target Destination (optional)');

      const overrideOptionsHtml = [
        `<option value="">${he ? 'אוטומטי (המומלץ ביותר מהנתונים החיים)' : 'Automatic (best live match)'}</option>`,
        ...overrideCandidates.map((cand) => {
          const val = String(
            typeof cand === 'string'
              ? cand
              : (cand && (cand.code || cand.destination_iata || cand.holiday_code || cand.value || cand.id)) || ''
          ).trim();
          if (!val) return '';
          const rawLbl =
            typeof cand === 'string'
              ? cand
              : he
                ? (cand.label_he || cand.city_he || cand.name_he || cand.label || val)
                : (cand.label_en || cand.city_en || cand.name_en || cand.label || val);
          const tierSuffix =
            cand && typeof cand === 'object' && (cand.heat_tier || cand.tier)
              ? ` · ${String(cand.heat_tier || cand.tier)}`
              : '';
          const displayLbl = String(rawLbl).includes(val) ? `${rawLbl}${tierSuffix}` : `${rawLbl} (${val})${tierSuffix}`;
          return `<option value="${esc(val)}" ${m6State.adminMailingOverride === val ? 'selected' : ''}>${esc(displayLbl)}</option>`;
        })
      ].join('');

      const draftCanSend = Boolean(
        activeDraft &&
          activeDraft.id &&
          (activeDraft.status === 'DRAFT' || activeDraft.status === 'PARTIAL') &&
          mailingEnabledSetting &&
          !m6State.adminMailingSending
      );
      const draftEstimatedRecipients = activeDraft ? Number(activeDraft.estimated_recipients || 0) : 0;
      const draftStatusInfo = activeDraft ? campaignStatusLabelMap[activeDraft.status] || campaignStatusLabelMap.DRAFT : null;
      const previewLocale = m6State.adminMailingPreviewLocale === 'en' ? 'en' : 'he';
      const previewViewport = m6State.adminMailingPreviewViewport === 'mobile' ? 'mobile' : 'desktop';

      const sendConfirmBarHtml =
        m6State.adminMailingSendConfirmOpen && activeDraft && activeDraft.id
          ? `
            <div class="atc-mailing-confirm-bar" id="atc-mailing-send-confirm-bar" role="alertdialog" aria-live="assertive" aria-labelledby="atc-mailing-confirm-title">
              <div class="atc-mailing-confirm-copy">
                <strong id="atc-mailing-confirm-title">⚠️ ${he ? 'אישור שליחת קמפיין ללקוחות' : 'Confirm Broadcast Email Dispatch'}</strong>
                <p>
                  ${
                    he
                      ? `הקמפיין <strong>${esc(activeDraft.subject_he || activeDraft.subject_en || activeDraft.campaign_type)}</strong> יישלח 1-ל-1 לעד <strong class="m6-num" dir="ltr">${draftEstimatedRecipients.toLocaleString()}</strong> נמענים זכאים. מכסת Resend פנויה לקמפיינים היום: <strong class="m6-num" dir="ltr">${qAvailableForCampaigns.toLocaleString()}</strong> (מתוך <span class="m6-num" dir="ltr">${qCampaignBudgetToday.toLocaleString()}</span> לאחר שמירת רזרבת התראות).`
                      : `Campaign <strong>${esc(activeDraft.subject_en || activeDraft.subject_he || activeDraft.campaign_type)}</strong> will send 1-to-1 to up to <strong class="m6-num" dir="ltr">${draftEstimatedRecipients.toLocaleString()}</strong> eligible recipients. Resend campaign quota left today: <strong class="m6-num" dir="ltr">${qAvailableForCampaigns.toLocaleString()}</strong> (of <span class="m6-num" dir="ltr">${qCampaignBudgetToday.toLocaleString()}</span> after alerts reserve).`
                  }
                </p>
              </div>
              <div class="atc-mailing-confirm-actions">
                <button type="button" class="atc-btn atc-btn-primary-gold" id="atc-btn-confirm-send" ${m6State.adminMailingSending ? 'disabled' : ''}>
                  ${m6State.adminMailingSending ? (he ? 'מתחיל שליחה...' : 'Starting send...') : (he ? 'כן, שלח עכשיו לנמענים' : 'Yes, Send to Recipients Now')}
                </button>
                <button type="button" class="atc-btn" id="atc-btn-cancel-send" ${m6State.adminMailingSending ? 'disabled' : ''}>
                  ${he ? 'ביטול' : 'Cancel'}
                </button>
              </div>
            </div>
          `
          : '';

      const historyFilter = m6State.adminMailingHistoryFilter === 'sent' ? 'sent' : 'all';
      const filteredRecentCampaigns =
        historyFilter === 'sent'
          ? mailRecentCampaigns.filter((camp) => camp && camp.status !== 'DRAFT')
          : mailRecentCampaigns;

      const campaignHistoryRowsHtml = filteredRecentCampaigns.length
        ? filteredRecentCampaigns
            .map((camp) => {
              const stInfo = campaignStatusLabelMap[camp.status] || { cls: 'is-muted', he: camp.status || '—', en: camp.status || '—' };
              const typeLbl = mailingTypeLabelMap[camp.campaign_type] || camp.campaign_type || '—';
              const subj = he ? camp.subject_he || camp.subject_en || '—' : camp.subject_en || camp.subject_he || '—';
              const tsRaw = camp.completed_at || camp.updated_at || camp.created_at;
              const createdDisplay = tsRaw ? formatTimestampLocal(tsRaw) : '—';
              const isSelectedDraft = activeDraft && activeDraft.id === camp.id;
              const isDraftRow = camp.status === 'DRAFT';
              return `
                <tr class="${isSelectedDraft ? 'is-selected-campaign' : ''}">
                  <td><span class="m6-num" dir="ltr">${esc(createdDisplay)}</span></td>
                  <td>
                    <div><strong>${esc(typeLbl)}</strong></div>
                    ${camp.utm_campaign ? `<div class="atc-mini-sub"><span class="m6-num" dir="ltr">${esc(camp.utm_campaign)}</span></div>` : ''}
                  </td>
                  <td>${esc(subj)}</td>
                  <td><span class="atc-mail-status-pill ${stInfo.cls}">${esc(he ? stInfo.he : stInfo.en)}</span></td>
                  <td><span class="m6-num" dir="ltr">${Number(camp.sent_count || 0).toLocaleString()}</span></td>
                  <td><span class="m6-num" dir="ltr">${Number(camp.skipped_count || 0).toLocaleString()}</span></td>
                  <td><span class="m6-num" dir="ltr">${Number(camp.failed_count || 0).toLocaleString()}</span></td>
                  <td>
                    <div style="display:inline-flex;gap:0.35rem;align-items:center;flex-wrap:wrap;">
                      <button type="button" class="atc-btn atc-btn-sm" data-load-campaign-id="${esc(camp.id)}">
                        ${isDraftRow || camp.status === 'PARTIAL' ? (he ? 'פתח בטיוטה' : 'Load') : (he ? 'צפה' : 'View')}
                      </button>
                      ${
                        isDraftRow
                          ? `<button type="button" class="atc-btn atc-btn-sm atc-btn-danger-outline" data-delete-draft-id="${esc(camp.id)}" aria-label="${esc(he ? 'מחק טיוטה' : 'Delete draft')}">🗑️ ${he ? 'מחק' : 'Delete'}</button>`
                          : ''
                      }
                    </div>
                  </td>
                </tr>
              `;
            })
            .join('')
        : `<tr><td colspan="8" class="atc-table-empty">${
            historyFilter === 'sent'
              ? (he ? 'טרם נשלחו קמפיינים ללקוחות.' : 'No sent broadcast campaigns yet.')
              : (he ? 'טרם נוצרו קמפייני דיוור. צרו טיוטה ראשונה בסטודיו למעלה.' : 'No broadcast campaigns yet. Generate your first draft in the studio above.')
          }</td></tr>`;

      const mailingTabHtml = `
        <section class="atc-kpi-strip atc-mailing-kpi-strip" aria-label="${he ? 'מדדי דיוור ותפוצה' : 'Mailing & audience KPIs'}">
          <div class="atc-kpi-card is-signal" id="atc-kpi-mail-optin">
            <div class="atc-kpi-label">${he ? 'מנויי Opt-In פעילים' : 'Active Opt-In Subscribers'}</div>
            <div class="atc-kpi-val" style="color:var(--m6-atc-signal-green);"><span class="m6-num" dir="ltr">${mailOptedInCount.toLocaleString()}</span></div>
            <div class="atc-kpi-sub">${he ? 'מתוך' : 'Of'} <span class="m6-num" dir="ltr">${mailTotalVerified.toLocaleString()}</span> ${he ? 'משתמשים מאומתים' : 'verified users'}</div>
          </div>
          <div class="atc-kpi-card is-brass" id="atc-kpi-mail-unset">
            <div class="atc-kpi-label">${he ? 'ממתינים להחלטה (UNSET)' : 'Pending Decision (UNSET)'}</div>
            <div class="atc-kpi-val" style="color:var(--m6-brass-sun);"><span class="m6-num" dir="ltr">${mailUnsetCount.toLocaleString()}</span></div>
            <div class="atc-kpi-sub">${he ? 'זכאים להזמנת Opt-In חד-פעמית' : 'Eligible for 1-time opt-in invite'}</div>
          </div>
          <div class="atc-kpi-card" id="atc-kpi-mail-optout">
            <div class="atc-kpi-label">${he ? 'הוסרו מדיוור (Opted-Out)' : 'Opted-Out'}</div>
            <div class="atc-kpi-val"><span class="m6-num" dir="ltr">${mailOptedOutCount.toLocaleString()}</span></div>
            <div class="atc-kpi-sub">${he ? 'התראות על מושבי בונוס מופרדות לחלוטין' : 'Bonus Seat Alerts stay isolated'}</div>
          </div>
          <div class="atc-kpi-card is-engaged" id="atc-kpi-mail-quota">
            <div class="atc-kpi-label">${he ? 'מכסת Resend יומית לקמפיינים' : 'Resend Daily Campaign Quota'}</div>
            <div class="atc-kpi-val" style="color:var(--m6-guest-cyan);"><span class="m6-num" dir="ltr">${qCampaignsSentToday.toLocaleString()} / ${qCampaignBudgetToday.toLocaleString()}</span></div>
            <div class="atc-quota-bar" aria-hidden="true"><div class="atc-quota-bar-fill ${qUsedPct >= 90 ? 'is-high' : ''}" style="width:${qUsedPct}%"></div></div>
            <div class="atc-kpi-sub">${
              he
                ? `פנוי היום: <strong class="m6-num" dir="ltr">${qAvailableForCampaigns.toLocaleString()}</strong> · רזרבה להתראות: <span class="m6-num" dir="ltr">${qAlertsReserve.toLocaleString()}</span> (נשלחו <span class="m6-num" dir="ltr">${qAlertsSentToday.toLocaleString()}</span>)`
                : `Left today: <strong class="m6-num" dir="ltr">${qAvailableForCampaigns.toLocaleString()}</strong> · Alerts reserve: <span class="m6-num" dir="ltr">${qAlertsReserve.toLocaleString()}</span> (<span class="m6-num" dir="ltr">${qAlertsSentToday.toLocaleString()}</span> sent)`
            }</div>
          </div>
          <div class="atc-kpi-card" id="atc-kpi-mail-onboarding">
            <div class="atc-kpi-label">${he ? 'סדרת קליטה (Onboarding Drip)' : 'Onboarding Drip'}</div>
            <div class="atc-kpi-val">
              <span class="atc-feature-pill ${onboardingEnabledSetting && mailingEnabledSetting ? 'is-on' : 'is-off'}">
                ${onboardingEnabledSetting && mailingEnabledSetting ? (he ? 'פעיל (ON)' : 'Active (ON)') : (he ? 'כבוי (OFF)' : 'Paused (OFF)')}
              </span>
            </div>
            <div class="atc-kpi-sub">${
              he
                ? `רשומים: <span class="m6-num" dir="ltr">${Number(mailOnboardingStats.enrolled_total || 0).toLocaleString()}</span> · פעילים: <span class="m6-num" dir="ltr">${Number(mailOnboardingStats.active_count || 0).toLocaleString()}</span>`
                : `Enrolled: <span class="m6-num" dir="ltr">${Number(mailOnboardingStats.enrolled_total || 0).toLocaleString()}</span> · Active: <span class="m6-num" dir="ltr">${Number(mailOnboardingStats.active_count || 0).toLocaleString()}</span>`
            }</div>
          </div>
        </section>

        ${
          !mailingEnabledSetting || !mailEmailConfigured
            ? `
              <section class="atc-panel atc-mailing-notice" role="status">
                <strong>${!mailingEnabledSetting ? (he ? '⏸️ הדיוור הכללי כבוי כרגע בהגדרות' : '⏸️ Global mailing is currently disabled in Settings') : (he ? '⚠️ שרת SMTP (Resend) אינו מוגדר בסביבה זו' : '⚠️ SMTP (Resend) is not configured in this environment')}</strong>
                <span>${he ? 'ניתן ליצור טיוטות ולצפות בתצוגה מקדימה; להפעלת שליחה עברו ללשונית ניהול והגדרות.' : 'You can still generate drafts and preview emails; enable sending under Management & Settings.'}</span>
              </section>
            `
            : ''
        }

        <section class="atc-panel atc-mailing-studio" id="atc-mailing-studio">
          <div class="atc-panel-header-row">
            <div>
              <h3 class="atc-panel-title" style="margin-bottom:0.2rem;">✉️ ${he ? 'סטודיו קמפיינים ותצוגה מקדימה חיה' : 'Campaign Studio & Live Preview'}</h3>
              <p class="atc-panel-sub" style="margin:0;">${he ? 'מייצר טיוטה חיה מנתוני מבצע שלישי, מפת החום ומלאי הבונוס עם התאמת אורך חופשה למרחק הטיסה ו-UTM מופרד.' : 'Generates a live draft from Tuesday Deals, Demand Heatmap & live bonus inventory with distance-matched stays and separated UTMs.'}</p>
            </div>
            ${
              activeDraft && draftStatusInfo
                ? `<span class="atc-mail-status-pill ${draftStatusInfo.cls}">${esc(he ? draftStatusInfo.he : draftStatusInfo.en)}</span>`
                : ''
            }
          </div>

          <div class="atc-mailing-studio-grid">
            <div class="atc-mailing-controls-col">
              <div class="atc-form-field">
                <label class="atc-form-label" for="atc-mailing-type">${he ? 'סוג קמפיין' : 'Campaign Type'}</label>
                <select id="atc-mailing-type" class="atc-select-input">
                  ${mailingTypeOptions.map(([val, lbl]) => `<option value="${esc(val)}" ${selectedMailType === val ? 'selected' : ''}>${esc(lbl)}</option>`).join('')}
                </select>
              </div>

              <div class="atc-form-field ${supportsOverride ? '' : 'is-muted-field'}">
                <label class="atc-form-label" for="atc-mailing-override">${esc(overrideLabelText)}</label>
                <select id="atc-mailing-override" class="atc-select-input" ${supportsOverride ? '' : 'disabled'}>
                  ${overrideOptionsHtml}
                </select>
                <span class="atc-field-hint">${
                  supportsOverride
                    ? (he ? 'לאחר יצירת טיוטה ראשונה הרשימה מתמלאת אוטומטית במועמדים החמים מהשרת.' : 'Populates automatically from live server candidates after generating a draft.')
                    : (he ? 'סוג קמפיין זה בוחר אוטומטית את היעדים והקהל המתאים.' : 'This campaign type selects targets automatically.')
                }</span>
              </div>

              <div class="atc-form-field">
                <label class="atc-form-label" for="atc-mailing-subject-he">${he ? 'שורת נושא בעברית (אופציונלי לעריכה)' : 'Hebrew Subject Line (optional override)'}</label>
                <input type="text" id="atc-mailing-subject-he" class="atc-text-input" value="${esc(m6State.adminMailingSubjectHe)}" placeholder="${he ? 'יופק אוטומטית מהנתונים החיים...' : 'Auto-generated from live data...'}" />
              </div>

              <div class="atc-form-field">
                <label class="atc-form-label" for="atc-mailing-intro-he">${he ? 'פתיח אישי בעברית (אופציונלי לעריכה)' : 'Hebrew Intro Copy (optional override)'}</label>
                <textarea id="atc-mailing-intro-he" class="atc-textarea-input" rows="3" placeholder="${he ? 'יופק אוטומטית בטון המותג של bonusflights...' : 'Auto-generated in bonusflights brand voice...'}">${esc(m6State.adminMailingIntroHe)}</textarea>
              </div>

              <div class="atc-studio-generate-row">
                <button type="button" class="atc-btn atc-btn-primary-azure" id="atc-btn-generate-draft" ${m6State.adminMailingDraftLoading ? 'disabled' : ''}>
                  ${m6State.adminMailingDraftLoading ? (he ? '⏳ מייצר טיוטה חיה...' : '⏳ Generating live draft...') : (he ? '✨ צור / רענן טיוטה מהנתונים החיים' : '✨ Generate / Refresh Live Draft')}
                </button>
              </div>

              ${
                activeDraft
                  ? `
                    <div class="atc-draft-meta-card">
                      <div class="atc-draft-meta-row">
                        <span>${he ? 'קהל משוער זכאי:' : 'Estimated eligible recipients:'}</span>
                        <strong class="m6-num" dir="ltr">${draftEstimatedRecipients.toLocaleString()}</strong>
                      </div>
                      <div class="atc-draft-meta-row">
                        <span>${he ? 'תיוג UTM:' : 'UTM tagging:'}</span>
                        <span class="m6-num" dir="ltr">${esc([activeDraft.utm_medium, activeDraft.utm_campaign].filter(Boolean).join(' · ') || '—')}</span>
                      </div>
                    </div>
                  `
                  : ''
              }

              <div class="atc-mailing-action-bar">
                <button type="button" class="atc-btn" id="atc-btn-send-test" ${!activeDraft || !activeDraft.id || m6State.adminMailingTestSending ? 'disabled' : ''}>
                  ${m6State.adminMailingTestSending ? (he ? '⏳ שולח בדיקה...' : '⏳ Sending test...') : (he ? '🧪 שלח מייל בדיקה אליי' : '🧪 Send Test Email to Me')}
                </button>
                <button type="button" class="atc-btn atc-btn-primary-gold" id="atc-btn-open-send-confirm" ${!draftCanSend ? 'disabled' : ''}>
                  🚀 ${he ? `אשר ושלח לנמענים (${draftEstimatedRecipients.toLocaleString()})` : `Approve & Send (${draftEstimatedRecipients.toLocaleString()})`}
                </button>
              </div>
              ${sendConfirmBarHtml}
            </div>

            <div class="atc-mailing-preview-col">
              <div class="atc-preview-toolbar">
                <div class="atc-preview-toggle-group" role="group" aria-label="${he ? 'שפת תצוגה מקדימה' : 'Preview language'}">
                  <button type="button" class="atc-btn atc-btn-sm ${previewLocale === 'he' ? 'is-active' : ''}" id="atc-mailing-preview-he" aria-pressed="${previewLocale === 'he' ? 'true' : 'false'}">עברית (RTL)</button>
                  <button type="button" class="atc-btn atc-btn-sm ${previewLocale === 'en' ? 'is-active' : ''}" id="atc-mailing-preview-en" aria-pressed="${previewLocale === 'en' ? 'true' : 'false'}">English (LTR)</button>
                </div>
                <div class="atc-preview-toggle-group" role="group" aria-label="${he ? 'רוחב תצוגה מקדימה' : 'Preview viewport'}">
                  <button type="button" class="atc-btn atc-btn-sm ${previewViewport === 'desktop' ? 'is-active' : ''}" id="atc-mailing-preview-desktop" aria-pressed="${previewViewport === 'desktop' ? 'true' : 'false'}">🖥️ ${he ? 'דסקטופ 600px' : 'Desktop 600px'}</button>
                  <button type="button" class="atc-btn atc-btn-sm ${previewViewport === 'mobile' ? 'is-active' : ''}" id="atc-mailing-preview-mobile" aria-pressed="${previewViewport === 'mobile' ? 'true' : 'false'}">📱 ${he ? 'מובייל 375px' : 'Mobile 375px'}</button>
                </div>
              </div>
              <div class="atc-preview-stage is-${previewViewport}">
                <iframe
                  id="atc-mailing-preview-frame"
                  class="atc-mailing-preview-frame is-${previewViewport}"
                  sandbox=""
                  title="${he ? 'תצוגה מקדימה של המייל' : 'Email live preview'}"
                ></iframe>
              </div>
            </div>
          </div>
        </section>

        <section class="atc-panel atc-mailing-onboarding-card" id="atc-mailing-onboarding-card">
          <div class="atc-panel-header-row">
            <div>
              <h3 class="atc-panel-title" style="margin-bottom:0.2rem;">👋 ${he ? 'סדרת קליטה אוטומטית לנרשמים חדשים (Onboarding Drip)' : 'Automated New-User Onboarding Drip'}</h3>
              <p class="atc-panel-sub" style="margin:0;">${he ? 'פועלת אוטומטית ברקע בשעות 08:00–20:00 (שעון ישראל), מכבדת מכסת Resend ומוציאה משתמש שהסיר עצמו בלחיצה.' : 'Runs automatically 08:00–20:00 Israel time, respects Resend quota, and exits immediately on opt-out.'}</p>
            </div>
            <label class="atc-switch-label" for="atc-toggle-onboarding-quick">
              <input type="checkbox" id="atc-toggle-onboarding-quick" role="switch" ${onboardingEnabledSetting ? 'checked' : ''} />
              <span>${onboardingEnabledSetting ? (he ? 'פעיל אוטומטית' : 'Auto-running') : (he ? 'מושהה' : 'Paused')}</span>
            </label>
          </div>
          <div class="atc-onboarding-steps-grid">
            <div class="atc-onboarding-step-box">
              <div class="atc-onboarding-step-tag">${he ? 'שלב 1 · יום 0' : 'Step 1 · Day 0'}</div>
              <div class="atc-onboarding-step-title">${he ? 'ברוכים הבאים ומדריך 30 שניות' : 'Welcome & 30-second guide'}</div>
              <div class="atc-onboarding-step-val"><span class="m6-num" dir="ltr">${Number(mailOnboardingStats.step_1_sent || 0).toLocaleString()}</span> ${he ? 'נשלחו' : 'sent'}</div>
            </div>
            <div class="atc-onboarding-step-box">
              <div class="atc-onboarding-step-tag">${he ? 'שלב 2 · יום 3 (מותנה)' : 'Step 2 · Day 3 (conditional)'}</div>
              <div class="atc-onboarding-step-title">${he ? 'היכרות עם התראות על מושבי בונוס (רק אם 0 התראות)' : 'Bonus Seat Alerts intro (only if 0 alerts)'}</div>
              <div class="atc-onboarding-step-val">
                <span class="m6-num" dir="ltr">${Number(mailOnboardingStats.step_2_sent || 0).toLocaleString()}</span> ${he ? 'נשלחו' : 'sent'}
                · <span class="atc-mini-sub"><span class="m6-num" dir="ltr">${Number(mailOnboardingStats.step_2_skipped || 0).toLocaleString()}</span> ${he ? 'דולגו (כבר יצרו התראה)' : 'skipped (already had alert)'}</span>
              </div>
            </div>
            <div class="atc-onboarding-step-box">
              <div class="atc-onboarding-step-tag">${he ? 'שלב 3 · יום 7' : 'Step 3 · Day 7'}</div>
              <div class="atc-onboarding-step-title">${he ? 'טריק הגשרים ומיקסום ימי חופש' : 'Bridges & workday maximizer'}</div>
              <div class="atc-onboarding-step-val">
                <span class="m6-num" dir="ltr">${Number(mailOnboardingStats.step_3_sent || 0).toLocaleString()}</span> ${he ? 'נשלחו' : 'sent'}
                · <span class="atc-mini-sub"><span class="m6-num" dir="ltr">${Number(mailOnboardingStats.exited_count || 0).toLocaleString()}</span> ${he ? 'סיימו/יצאו' : 'completed/exited'}</span>
              </div>
            </div>
          </div>
        </section>

        <section class="atc-panel" id="atc-mailing-history-panel">
          <div class="atc-panel-header-row">
            <div>
              <h3 class="atc-panel-title" style="margin-bottom:0.15rem;">📋 ${he ? 'היסטוריית קמפייני דיוור' : 'Broadcast Campaign History'}</h3>
              <p class="atc-panel-sub" style="margin:0;">${he ? 'טיוטה פעילה אחת לכל סוג קמפיין · טיוטות שלא נשלחו מתנקות אוטומטית אחרי 14 יום.' : 'One active draft per campaign type · unsent drafts auto-clean after 14 days.'}</p>
            </div>
            <div style="display:flex;gap:0.5rem;align-items:center;flex-wrap:wrap;">
              <div class="atc-preview-toggle-group" role="group" aria-label="${he ? 'סינון היסטוריית קמפיינים' : 'Filter campaign history'}">
                <button type="button" class="atc-btn atc-btn-sm ${historyFilter === 'all' ? 'is-active' : ''}" id="atc-mailing-history-filter-all" aria-pressed="${historyFilter === 'all' ? 'true' : 'false'}">${he ? 'הכל' : 'All'}</button>
                <button type="button" class="atc-btn atc-btn-sm ${historyFilter === 'sent' ? 'is-active' : ''}" id="atc-mailing-history-filter-sent" aria-pressed="${historyFilter === 'sent' ? 'true' : 'false'}">${he ? 'נשלחו בלבד' : 'Sent only'}</button>
              </div>
              <button type="button" class="atc-btn atc-btn-sm" id="atc-mailing-refresh-history-btn">↻ ${he ? 'רענן היסטוריה' : 'Refresh History'}</button>
            </div>
          </div>
          <div style="overflow-x:auto;">
            <table class="atc-zero-table atc-mailing-history-table">
              <thead>
                <tr>
                  <th>${he ? 'תאריך' : 'Date'}</th>
                  <th>${he ? 'סוג קמפיין' : 'Campaign Type'}</th>
                  <th>${he ? 'נושא' : 'Subject'}</th>
                  <th>${he ? 'סטטוס' : 'Status'}</th>
                  <th>${he ? 'נשלחו' : 'Sent'}</th>
                  <th>${he ? 'דולגו' : 'Skipped'}</th>
                  <th>${he ? 'נכשלו' : 'Failed'}</th>
                  <th>${he ? 'פעולה' : 'Action'}</th>
                </tr>
              </thead>
              <tbody>${campaignHistoryRowsHtml}</tbody>
            </table>
          </div>
        </section>
      `;

      // --- Tab 6: Management & Settings (4 Organized Cards) ---
      const extraEmailsListHtml = extraExcludedEmails.length
        ? extraExcludedEmails
            .map(
              (email) => `
                <li class="atc-excluded-email-chip">
                  <span class="m6-num" dir="ltr">${esc(email)}</span>
                  <button
                    type="button"
                    class="atc-excluded-remove-btn"
                    data-remove-excluded-email="${esc(email)}"
                    aria-label="${esc(he ? `הסר את ${email} מרשימת ההחרגה` : `Remove ${email} from exclusion list`)}"
                    title="${he ? 'הסר כתובת' : 'Remove email'}"
                  >×</button>
                </li>
              `
            )
            .join('')
        : `<li class="atc-excluded-empty">${he ? 'אין כתובות מייל נוספות מוחרגות מעבר לרשימת המנהלים בשרת.' : 'No extra excluded emails beyond server admin accounts.'}</li>`;

      const settingsTabHtml = `
        <div class="atc-settings-grid">
          <section class="atc-panel atc-settings-card atc-settings-sync-card" id="atc-settings-sync-card" aria-label="${he ? 'סטטוס סנכרון מלאי בונוס וכיסוי שנתי' : 'Award inventory sync status and 12-month coverage'}">
            <div id="atc-admin-bonus-sync-mount" class="atc-admin-bonus-sync-mount"></div>
          </section>

          <section class="atc-panel atc-settings-card" id="atc-settings-features-card" aria-label="${he ? 'פיצ׳רים באתר' : 'Site features'}">
            <h3 class="atc-panel-title">🏷️ ${he ? 'פיצ׳רים באתר' : 'Site Features'}</h3>
            <div class="atc-settings-feature-row" id="atc-tuesday-feature-bar">
              <div class="atc-feature-info">
                <div class="atc-feature-title-row">
                  <span class="atc-feature-title">${he ? 'מבצע יום שלישי של אל על (50% הנחה על נקודות)' : 'EL AL Tuesday 50% Points Deal'}</span>
                  <span class="atc-feature-pill ${tuesdayFeatureEnabled ? 'is-on' : 'is-off'}" id="atc-tuesday-feature-pill">
                    ${tuesdayFeatureEnabled ? (he ? 'פעיל' : 'Enabled') : (he ? 'מושבת' : 'Disabled')}
                  </span>
                </div>
                <p class="atc-feature-sub" id="atc-tuesday-feature-status">${esc(tuesdayStatusSummary)}</p>
              </div>
              <button
                type="button"
                class="atc-btn atc-tuesday-toggle-btn ${tuesdayFeatureEnabled ? 'is-on' : 'is-off'}"
                id="atc-toggle-tuesday-deal"
                role="switch"
                aria-checked="${tuesdayFeatureEnabled ? 'true' : 'false'}"
              >
                ${
                  tuesdayFeatureEnabled
                    ? (he ? '⏸️ כבה פיצ׳ר מבצע שלישי' : '⏸️ Disable Tuesday Deal')
                    : (he ? '▶️ הפעל פיצ׳ר מבצע שלישי' : '▶️ Enable Tuesday Deal')
                }
              </button>
            </div>
          </section>

          <section class="atc-panel atc-settings-card" id="atc-settings-exclusion-card" aria-label="${he ? 'החרגת תנועה ופרטיות אנליטיקס' : 'Traffic exclusion and analytics privacy'}">
            <h3 class="atc-panel-title">🛡️ ${he ? 'החרגת תנועה ופרטיות אנליטיקס' : 'Traffic Exclusion & Analytics Privacy'}</h3>
            <p class="atc-panel-sub">${he ? 'הגדרות החרגת המנהלים והכתובות הנוספות נשמרות בשרת וחלות אוטומטית גם על דוחות האנליטיקס וגם על מפת החום.' : 'Admin & extra excluded emails are persisted server-side and apply automatically to both Analytics and the Demand Heatmap.'}</p>

            <div class="atc-settings-control-block">
              <label class="atc-switch-label" for="atc-toggle-exclude-admins">
                <input type="checkbox" id="atc-toggle-exclude-admins" role="switch" ${m6State.adminExcludeAdmin ? 'checked' : ''} />
                <span>${he ? 'החרגת תנועת בעל האתר ומנהלים (ברירת מחדל קבועה בשרת)' : 'Exclude owner & admin traffic (server-persisted default)'}</span>
              </label>
              <span class="atc-field-hint">${
                he
                  ? `כולל <span class="m6-num" dir="ltr">${adminEnvExcludedCount}</span> כתובות מנהל מוגדרות בסביבת השרת (ADMIN_EMAILS) + <span class="m6-num" dir="ltr">${extraExcludedEmails.length}</span> כתובות נוספות למטה.`
                  : `Includes <span class="m6-num" dir="ltr">${adminEnvExcludedCount}</span> server env admin accounts (ADMIN_EMAILS) + <span class="m6-num" dir="ltr">${extraExcludedEmails.length}</span> extra emails below.`
              }</span>
            </div>

            <div class="atc-settings-divider"></div>

            <div class="atc-settings-control-block">
              <label class="atc-form-label" for="atc-extra-excluded-input">${he ? 'כתובות מייל נוספות להחרגה (אנליטיקס + מפת החום)' : 'Extra Excluded Emails (Analytics + Demand Heatmap)'}</label>
              <div class="atc-inline-input-row">
                <input
                  type="email"
                  id="atc-extra-excluded-input"
                  class="atc-text-input"
                  dir="ltr"
                  placeholder="name@example.com"
                  autocomplete="off"
                />
                <button type="button" class="atc-btn atc-btn-primary-azure" id="atc-btn-add-excluded-email">
                  + ${he ? 'הוסף להחרגה' : 'Add Exclusion'}
                </button>
              </div>
              <ul class="atc-excluded-email-list" id="atc-extra-excluded-list">
                ${extraEmailsListHtml}
              </ul>
            </div>

            <div class="atc-settings-divider"></div>

            <div class="atc-settings-control-block">
              <div class="atc-device-ignore-group">
                <button type="button" class="atc-btn atc-ignore-btn ${deviceIgnored ? 'is-ignored' : ''}" id="atc-toggle-ignore-device" aria-pressed="${deviceIgnored ? 'true' : 'false'}">
                  ${
                    deviceIgnored
                      ? (he ? '🚫 המכשיר שלי מוחרג מאנליטיקס (פעיל)' : '🚫 My Device Ignored (Active)')
                      : (he ? 'התעלם מהמכשיר שלי' : 'Ignore My Device')
                  }
                </button>
                <span class="atc-ignore-status" id="atc-ignore-device-status">
                  ${
                    deviceIgnored
                      ? (he ? 'נשמר מקומית ב-localStorage (ללא עוגיות) — חוסם מעקב גם בגלישה אנונימית.' : 'Saved in localStorage (no cookies) — blocks tracking even while signed out.')
                      : (he ? 'ללא עוגיות · חוסם מעקב מדפדפן זה גם בגלישה אנונימית' : 'No cookies · excludes this browser even while signed out')
                  }
                </span>
              </div>
            </div>
          </section>

          <section class="atc-panel atc-settings-card" id="atc-settings-mailing-card" aria-label="${he ? 'הגדרות דיוור ומכסות Resend' : 'Mailing and Resend quotas'}">
            <h3 class="atc-panel-title">✉️ ${he ? 'הגדרות דיוור ומכסות Resend' : 'Mailing & Resend Quotas'}</h3>
            <p class="atc-panel-sub">${he ? 'שמירת רזרבה יומית להתראות צייד הבונוסים ומגבלת עייפות למניעת עומס מיילים למשתמש.' : 'Protects daily Bonus Hunter alert capacity and prevents subscriber fatigue.'}</p>

            <div class="atc-settings-switches-col">
              <label class="atc-switch-label" for="atc-setting-mailing-enabled">
                <input type="checkbox" id="atc-setting-mailing-enabled" role="switch" ${mailingEnabledSetting ? 'checked' : ''} />
                <span>${he ? 'הפעלת מנוע הדיוור הכללי (מתג ראשי)' : 'Enable global mailing engine (master switch)'}</span>
              </label>
              <label class="atc-switch-label" for="atc-setting-onboarding-enabled">
                <input type="checkbox" id="atc-setting-onboarding-enabled" role="switch" ${onboardingEnabledSetting ? 'checked' : ''} />
                <span>${he ? 'סדרת קליטה אוטומטית לנרשמים חדשים (Onboarding Drip)' : 'Automated new-user Onboarding Drip'}</span>
              </label>
              <label class="atc-switch-label" for="atc-setting-tuesday-auto">
                <input type="checkbox" id="atc-setting-tuesday-auto" role="switch" ${tuesdayAutoSendSetting ? 'checked' : ''} />
                <span>${he ? 'שליחה אוטומטית של מייל מבצע יום שלישי מיד לאחר סנכרון (כבוי = טיוטה בלבד)' : 'Auto-send Tuesday Deal email immediately on sync (OFF = draft only)'}</span>
              </label>
            </div>

            <div class="atc-settings-quotas-grid">
              <div class="atc-form-field">
                <label class="atc-form-label" for="atc-setting-daily-cap">${he ? 'מכסה יומית כוללת (Resend)' : 'Daily Global Cap (Resend)'}</label>
                <input type="number" id="atc-setting-daily-cap" class="atc-text-input m6-num" dir="ltr" min="1" max="10000" value="${esc(mailingDailyCap)}" />
              </div>
              <div class="atc-form-field">
                <label class="atc-form-label" for="atc-setting-alerts-reserve">${he ? 'רזרבה יומית להתראות צייד' : 'Daily Alerts Reserve'}</label>
                <input type="number" id="atc-setting-alerts-reserve" class="atc-text-input m6-num" dir="ltr" min="0" max="5000" value="${esc(mailingAlertsReserve)}" />
              </div>
              <div class="atc-form-field">
                <label class="atc-form-label" for="atc-setting-weekly-cap">${he ? 'מקסימום מיילים שיווקיים בשבוע למשתמש' : 'Weekly Marketing Cap / User'}</label>
                <input type="number" id="atc-setting-weekly-cap" class="atc-text-input m6-num" dir="ltr" min="1" max="14" value="${esc(mailingWeeklyCap)}" />
              </div>
            </div>

            <div class="atc-settings-save-row">
              <button type="button" class="atc-btn atc-btn-primary-gold" id="atc-btn-save-mailing-settings" ${m6State.adminSettingsSaving ? 'disabled' : ''}>
                💾 ${m6State.adminSettingsSaving ? (he ? 'שומר הגדרות...' : 'Saving settings...') : (he ? 'שמור הגדרות דיוור ומכסות' : 'Save Mailing & Quota Settings')}
              </button>
            </div>
          </section>

          <section class="atc-panel atc-settings-card atc-settings-danger-card" id="atc-settings-danger-card" aria-label="${he ? 'אזור מסוכן — איפוס נתוני אנליטיקס' : 'Danger zone — reset analytics data'}">
            <div class="atc-danger-card-head">
              <div>
                <h3 class="atc-panel-title" style="margin-bottom:0.2rem;">⚠️ ${he ? 'אזור מסוכן · איפוס / מחיקת נתוני אנליטיקס' : 'Danger Zone · Reset / Delete Analytics Data'}</h3>
                <p class="atc-panel-sub" style="margin:0;">${he ? 'מחיקה קבועה של אירועי אנליטיקס לפני תאריך סף או איפוס מלא, עם אישור כפול.' : 'Permanently remove analytics events before a cutoff or perform a full reset, with double confirmation.'}</p>
              </div>
              <button type="button" class="atc-btn atc-btn-danger-outline" id="atc-btn-open-reset" aria-expanded="${m6State.adminResetPanelOpen ? 'true' : 'false'}">
                🗑️ ${he ? 'איפוס / מחיקת נתונים' : 'Reset / Delete Data'}
              </button>
            </div>
            ${resetPanelHtml}
          </section>
        </div>
      `;

      // --- Compact Top Status Strip (replaces bulky filter-bar + feature-bar) ---
      const extraExcludedPillSuffix =
        extraExcludedEmails.length > 0
          ? (he ? ` (+${extraExcludedEmails.length})` : ` (+${extraExcludedEmails.length})`)
          : '';
      const statusStripHtml = `
        <section class="atc-status-strip" id="atc-status-strip" aria-label="${he ? 'סיכום מצב והגדרות מהירות' : 'Quick status summary'}">
          <button type="button" class="atc-status-pill ${m6State.adminExcludeAdmin ? 'is-ok' : 'is-warn'}" id="atc-status-pill-admins" data-atc-jump-tab="settings">
            <span aria-hidden="true">${m6State.adminExcludeAdmin ? '🛡️' : '⚠️'}</span>
            <span>${
              m6State.adminExcludeAdmin
                ? (he ? `מנהלים מוחרגים${extraExcludedPillSuffix}` : `Admins excluded${extraExcludedPillSuffix}`)
                : (he ? 'תנועת מנהלים כלולה' : 'Admin traffic included')
            }</span>
          </button>
          <button type="button" class="atc-status-pill ${tuesdayFeatureEnabled ? 'is-ok' : 'is-off'}" id="atc-status-pill-tuesday" data-atc-jump-tab="settings">
            <span aria-hidden="true">🏷️</span>
            <span>${
              tuesdayFeatureEnabled
                ? (he ? 'מבצע שלישי פעיל' : 'Tuesday Deal ON')
                : (he ? 'מבצע שלישי מושבת' : 'Tuesday Deal OFF')
            }</span>
          </button>
          <button type="button" class="atc-status-pill ${qAvailableForCampaigns > 0 && mailingEnabledSetting ? 'is-info' : 'is-warn'}" id="atc-status-pill-quota" data-atc-jump-tab="mailing">
            <span aria-hidden="true">✉️</span>
            <span>${he ? 'מכסת מייל יומית:' : 'Daily email quota:'} <strong class="m6-num" dir="ltr">${qCampaignsSentToday}/${qCampaignBudgetToday}</strong></span>
          </button>
        </section>
      `;

      viewEl.innerHTML = `
        <div class="admin-analytics-shell" id="admin-analytics-view">
          <div class="atc-container">
            <header class="atc-topbar">
              <div class="atc-title-group">
                <div class="atc-title-row">
                  <h2>🛡️ ${he ? 'מרכז בקרה · אנליטיקה פרטית' : 'Control Tower · Private Analytics'}</h2>
                  ${effectiveRangeHtml ? `<span class="atc-effective-range ${isAllTimeRange ? 'is-all-time' : ''}" id="atc-effective-range">${effectiveRangeHtml}</span>` : ''}
                </div>
                <p class="atc-privacy-sub">
                  🔒 ${he ? 'צד-ראשון ב-SQLite · ללא סקריפטים חיצוניים · ללא עוגיות אנליטיקס · ללא שמירת IP' : 'First-party SQLite · Zero external scripts · Zero analytics cookies · No raw IP'}
                  <span class="atc-updated-meta" id="atc-last-updated">· ${he ? 'עודכן ב־' : 'Updated '}<span class="m6-num" dir="ltr">${esc(updatedTimeStr)}</span></span>
                </p>
              </div>
              <div class="atc-controls">
                <button type="button" class="atc-btn" id="m6-back-to-planner">← ${he ? 'חזרה למתכנן' : 'Back to Planner'}</button>
                <div class="atc-range-group" role="group" aria-label="${he ? 'טווח תאריכים' : 'Date range'}">
                  ${ranges.map(([rk, rl]) => `<button type="button" class="atc-btn ${r === rk ? 'is-active' : ''}" data-atc-range="${rk}" aria-pressed="${r === rk ? 'true' : 'false'}">${esc(rl)}</button>`).join('')}
                </div>
                <button type="button" class="atc-btn" id="atc-refresh-btn" title="${he ? 'רענון נתונים' : 'Refresh data'}">↻ ${he ? 'רענן' : 'Refresh'}</button>
                <a class="atc-btn" id="atc-export-csv-link" href="/api/v1/admin/analytics/export.csv?range=${encodeURIComponent(r)}&dataset=daily&exclude_admin=${exAdm}">CSV ⬇</a>
              </div>
            </header>

            ${statusStripHtml}

            <nav class="atc-tab-rail" role="tablist" aria-label="${he ? 'מדורי לוח הבקרה' : 'Control tower sections'}">
              <button
                type="button"
                role="tab"
                class="atc-tab-btn ${activeTab === 'overview' ? 'is-active' : ''}"
                id="atc-tab-overview"
                data-atc-tab="overview"
                aria-selected="${activeTab === 'overview' ? 'true' : 'false'}"
                aria-controls="atc-tabpanel-overview"
                tabindex="${activeTab === 'overview' ? '0' : '-1'}"
              >
                <span>📊 ${he ? 'סקירה כללית' : 'Overview'}</span>
              </button>
              <button
                type="button"
                role="tab"
                class="atc-tab-btn ${activeTab === 'alerts' ? 'is-active' : ''}"
                id="atc-tab-alerts"
                data-atc-tab="alerts"
                aria-selected="${activeTab === 'alerts' ? 'true' : 'false'}"
                aria-controls="atc-tabpanel-alerts"
                tabindex="${activeTab === 'alerts' ? '0' : '-1'}"
              >
                <span>🎯 ${he ? 'צייד בונוסים והתראות' : 'Bonus Hunter & Alerts'}</span>
                <span class="atc-tab-count m6-num" dir="ltr">${alertsSentVal.toLocaleString()}</span>
              </button>
              <button
                type="button"
                role="tab"
                class="atc-tab-btn ${activeTab === 'audience' ? 'is-active' : ''}"
                id="atc-tab-audience"
                data-atc-tab="audience"
                aria-selected="${activeTab === 'audience' ? 'true' : 'false'}"
                aria-controls="atc-tabpanel-audience"
                tabindex="${activeTab === 'audience' ? '0' : '-1'}"
              >
                <span>👥 ${he ? 'קהל, מקורות ותפעול' : 'Audience, Sources & Ops'}</span>
              </button>
              <button
                type="button"
                role="tab"
                class="atc-tab-btn ${activeTab === 'briefing' ? 'is-active' : ''}"
                id="atc-tab-briefing"
                data-atc-tab="briefing"
                aria-selected="${activeTab === 'briefing' ? 'true' : 'false'}"
                aria-controls="atc-tabpanel-briefing"
                tabindex="${activeTab === 'briefing' ? '0' : '-1'}"
              >
                <span>💡 ${he ? 'תובנות והמלצות' : 'Briefing & signals'}</span>
                <span class="atc-tab-count ${briefingBadgeTone} m6-num" dir="ltr" id="atc-tab-briefing-count">${briefingTotal.toLocaleString()}</span>
              </button>
              <button
                type="button"
                role="tab"
                class="atc-tab-btn ${activeTab === 'mailing' ? 'is-active' : ''}"
                id="atc-tab-mailing"
                data-atc-tab="mailing"
                aria-selected="${activeTab === 'mailing' ? 'true' : 'false'}"
                aria-controls="atc-tabpanel-mailing"
                tabindex="${activeTab === 'mailing' ? '0' : '-1'}"
              >
                <span>✉️ ${he ? 'דיוור ללקוחות' : 'Customer Mailing'}</span>
                <span class="atc-tab-count is-positive m6-num" dir="ltr" id="atc-tab-mailing-count">${mailOptedInCount.toLocaleString()}</span>
              </button>
              <button
                type="button"
                role="tab"
                class="atc-tab-btn ${activeTab === 'settings' ? 'is-active' : ''}"
                id="atc-tab-settings"
                data-atc-tab="settings"
                aria-selected="${activeTab === 'settings' ? 'true' : 'false'}"
                aria-controls="atc-tabpanel-settings"
                tabindex="${activeTab === 'settings' ? '0' : '-1'}"
              >
                <span>⚙️ ${he ? 'ניהול והגדרות' : 'Management & Settings'}</span>
              </button>
            </nav>

            <div class="atc-tab-panel" id="atc-tabpanel-overview" role="tabpanel" aria-labelledby="atc-tab-overview" ${activeTab !== 'overview' ? 'hidden' : ''}>
              <section class="atc-kpi-strip atc-kpi-strip-6">
                <div class="atc-kpi-card" id="atc-kpi-organic-visits">
                  <div class="atc-kpi-label">${he ? 'ביקורים אורגניים' : 'Organic Visits'}${renderAtcTipBtn('kpi_organic_visits', he)}</div>
                  <div class="atc-kpi-val"><span class="m6-num" dir="ltr">${organicVisitsVal.toLocaleString()}</span></div>
                  <div class="atc-kpi-sub">${he ? 'מבקרים אורגניים ייחודיים:' : 'Unique organic visitors:'} <span class="m6-num" dir="ltr">${uniqueOrganicVal.toLocaleString()}</span></div>
                </div>
                <div class="atc-kpi-card is-engaged" id="atc-kpi-engaged-users">
                  <div class="atc-kpi-label">${he ? 'משתמשים מעורבים' : 'Engaged Users'}${renderAtcTipBtn('kpi_engaged_users', he)}</div>
                  <div class="atc-kpi-val" style="color:var(--m6-guest-cyan);"><span class="m6-num" dir="ltr">${engagedUsersVal.toLocaleString()}</span></div>
                  <div class="atc-kpi-sub">${he ? 'שיעור מעורבות:' : 'Engagement:'} <span class="m6-num" dir="ltr">${engagedRateVal}%</span> · ${he ? 'מועדפים:' : 'Saved:'} <span class="m6-num" dir="ltr">${k.proposals_saved || 0}</span> · ${he ? 'התראות:' : 'Alerts:'} <span class="m6-num" dir="ltr">${k.alerts_created || 0}</span></div>
                </div>
                <div class="atc-kpi-card" id="atc-kpi-total-searches">
                  <div class="atc-kpi-label">${he ? 'סה״כ חיפושים' : 'Total Searches'}${renderAtcTipBtn('kpi_total_searches', he)}</div>
                  <div class="atc-kpi-val"><span class="m6-num" dir="ltr">${totalSearchesVal.toLocaleString()}</span></div>
                  <div class="atc-kpi-sub">${
                    uniqueSearchersVal > 0
                      ? (he
                          ? `<span class="m6-num" dir="ltr">${uniqueSearchersVal.toLocaleString()}</span> מחפשים ייחודיים · ממוצע <span class="m6-num" dir="ltr">${avgSearchesVal}</span> למחפש`
                          : `<span class="m6-num" dir="ltr">${uniqueSearchersVal.toLocaleString()}</span> searchers · avg <span class="m6-num" dir="ltr">${avgSearchesVal}</span>/searcher`)
                      : (he ? 'אין חיפושים יזומים בטווח זה' : 'No user searches in range')
                  }</div>
                  <div class="atc-kpi-embedded-split" id="atc-kpi-guest-auth-split">
                    <span class="atc-sr-only">${he ? 'חלוקת חיפושים (אורחים מול מחוברים)' : 'Search Split (Guests vs. Signed-In)'}</span>
                    <span class="atc-split-guest">${he ? 'חיפושי אורחים:' : 'Guest searches:'} <strong class="m6-num" dir="ltr">${k.guest_share_pct || 0}%</strong> (<span class="m6-num" dir="ltr">${Number(k.guest_searches || 0).toLocaleString()}</span>)</span>
                    <span class="atc-split-auth">${he ? 'מחוברים:' : 'Signed-in:'} <strong class="m6-num" dir="ltr">${k.signed_in_share_pct || 0}%</strong> (<span class="m6-num" dir="ltr">${Number(k.signed_in_searches || 0).toLocaleString()}</span>)</span>
                  </div>
                </div>
                <div class="atc-kpi-card is-signal" id="atc-kpi-elal-clicks">
                  <div class="atc-kpi-label">${he ? 'מעברים לאל על' : 'EL AL Booking Clicks'}${renderAtcTipBtn('kpi_elal_clicks', he)}</div>
                  <div class="atc-kpi-val" style="color:var(--m6-atc-signal-green);"><span class="m6-num" dir="ltr">${elalClicksVal.toLocaleString()}</span></div>
                  <div class="atc-kpi-sub">${
                    he
                      ? `מתוכם מצייד הבונוסים: <strong class="m6-num" dir="ltr">${elalFromAlertsVal.toLocaleString()}</strong> · סה״כ יציאות: <span class="m6-num" dir="ltr">${outboundTotalVal.toLocaleString()}</span>`
                      : `From Bonus Hunter: <strong class="m6-num" dir="ltr">${elalFromAlertsVal.toLocaleString()}</strong> · All outbound: <span class="m6-num" dir="ltr">${outboundTotalVal.toLocaleString()}</span>`
                  }</div>
                </div>
                <div class="atc-kpi-card is-brass" id="atc-kpi-alerts-sent">
                  <div class="atc-kpi-label">${he ? 'התראות מייל שנשלחו' : 'Alert Emails Sent'}${renderAtcTipBtn('kpi_alerts_sent', he)}</div>
                  <div class="atc-kpi-val" style="color:var(--m6-brass-sun);"><span class="m6-num" dir="ltr">${alertsSentVal.toLocaleString()}</span></div>
                  <div class="atc-kpi-sub">${
                    he
                      ? `מצטבר כל הזמן: <strong class="m6-num" dir="ltr">${alertsSentAllTimeVal.toLocaleString()}</strong>${proposalsSharedVal + proposalsEmailedVal > 0 ? ` · שיתופים: <span class="m6-num" dir="ltr">${(proposalsSharedVal + proposalsEmailedVal).toLocaleString()}</span>` : ''}`
                      : `All-Time total: <strong class="m6-num" dir="ltr">${alertsSentAllTimeVal.toLocaleString()}</strong>${proposalsSharedVal + proposalsEmailedVal > 0 ? ` · Shares: <span class="m6-num" dir="ltr">${(proposalsSharedVal + proposalsEmailedVal).toLocaleString()}</span>` : ''}`
                  }</div>
                </div>
                <div class="atc-kpi-card" id="atc-kpi-zero-bonus">
                  <div class="atc-kpi-label">${he ? 'שיעור אפס מושבי בונוס' : 'Zero-Bonus Rate'}${renderAtcTipBtn('kpi_zero_bonus', he)}</div>
                  <div class="atc-kpi-val" style="color:var(--m6-coral-scarcity);"><span class="m6-num" dir="ltr">${k.zero_bonus_rate_pct || 0}%</span></div>
                  <div class="atc-kpi-sub">${
                    he
                      ? `<span class="m6-num" dir="ltr">${zeroBonusCntVal.toLocaleString()}</span> מתוך <span class="m6-num" dir="ltr">${totalSearchesVal.toLocaleString()}</span> חיפושים ללא מושבי בונוס`
                      : `<span class="m6-num" dir="ltr">${zeroBonusCntVal.toLocaleString()}</span> of <span class="m6-num" dir="ltr">${totalSearchesVal.toLocaleString()}</span> searches had 0 bonus seats`
                  }</div>
                </div>
              </section>

              <section class="atc-panel" id="atc-funnel-panel">
                <h3 class="atc-panel-title">★ ${he ? 'משפך המרה להזמנה — 4 תחנות ראשיות + אבחון ושימור' : '4-Step Booking Funnel + Diagnostics & Retention'}${renderAtcTipBtn('funnel_cohort_vs_raw', he)}</h3>
                <div class="atc-gate-pipeline atc-gate-pipeline-4">${funnelHtml}</div>
                ${funnelDiagStripHtml}
                ${outboundMetaStripHtml}
              </section>

              <section class="atc-grid-2">
                <div class="atc-panel" id="atc-daily-searches-panel">
                  <div class="atc-panel-header-row">
                    <h3 class="atc-panel-title">${he ? 'חיפושים יומיים — אורחים מול משתמשים מחוברים' : 'Daily Searches — Guests vs. Signed-In'}${renderAtcTipBtn('daily_searches_chart', he)}</h3>
                    ${isWeeklyBucketed ? `<span class="atc-telemetry-pill is-brass">${he ? 'קיבוץ שבועי' : 'Weekly buckets'}${renderAtcTipBtn('weekly_buckets', he)}</span>` : ''}
                  </div>
                  ${chartHtml}
                  <div class="atc-chart-legend">
                    <span><span style="color:#7CE3E6;">■</span> ${he ? 'חיפושי אורחים' : 'Guest searches'}</span>
                    <span><span style="color:#F5B841;">■</span> ${he ? 'חיפושי מחוברים' : 'Signed-in searches'}</span>
                  </div>
                </div>
                <div class="atc-panel" id="atc-device-locale-panel">
                  <h3 class="atc-panel-title">${he ? 'מכשירים, דפדפן, PWA ושפת ממשק' : 'Devices, Browser, PWA & Language'}${renderAtcTipBtn('devices_panel', he)}</h3>
                  ${
                    totalDevVisitors > 0
                      ? `
                        <div class="atc-device-bar" aria-label="${he ? 'התפלגות מכשירים' : 'Device distribution'}">
                          <div class="atc-device-seg-mobile" style="width:${mobDev.share_pct}%"></div>
                          <div class="atc-device-seg-desktop" style="width:${deskDev.share_pct}%"></div>
                          <div class="atc-device-seg-tablet" style="width:${tabDev.share_pct}%"></div>
                        </div>
                        <div class="atc-split-list">
                          <div class="atc-split-row"><span><span class="atc-dot atc-dot-mobile"></span>${he ? 'מובייל' : 'Mobile'}</span><span class="m6-num" dir="ltr">${mobDev.unique_visitors} (${mobDev.share_pct}%)</span></div>
                          <div class="atc-split-row"><span><span class="atc-dot atc-dot-desktop"></span>${he ? 'דסקטופ' : 'Desktop'}</span><span class="m6-num" dir="ltr">${deskDev.unique_visitors} (${deskDev.share_pct}%)</span></div>
                          ${tabDev.unique_visitors > 0 ? `<div class="atc-split-row"><span><span class="atc-dot atc-dot-tablet"></span>${he ? 'טאבלט' : 'Tablet'}</span><span class="m6-num" dir="ltr">${tabDev.unique_visitors} (${tabDev.share_pct}%)</span></div>` : ''}
                        </div>
                      `
                      : `<div class="atc-panel-empty">${he ? 'אין עדיין נתוני מכשיר בטווח זה.' : 'No device data in this range yet.'}</div>`
                  }
                  <div class="atc-panel-divider"></div>
                  <div class="atc-split-subhead">${he ? 'שפת ממשק' : 'Interface language'}</div>
                  ${
                    totalLocVisitors > 0
                      ? `
                        <div class="atc-split-list">
                          <div class="atc-split-row"><span>${he ? 'עברית' : 'Hebrew'}</span><span class="m6-num" dir="ltr">${heLoc.unique_visitors} (${heLoc.share_pct}%)</span></div>
                          <div class="atc-split-row"><span>${he ? 'אנגלית' : 'English'}</span><span class="m6-num" dir="ltr">${enLoc.unique_visitors} (${enLoc.share_pct}%)</span></div>
                        </div>
                      `
                      : `<div class="atc-panel-empty">${he ? 'אין נתוני שפה בטווח זה.' : 'No language data in this range.'}</div>`
                  }
                  ${
                    topBrowser || Number(audPwa.tracked_visits || 0) > 0
                      ? `
                        <div class="atc-panel-divider"></div>
                        <div class="atc-split-list">
                          ${topBrowser ? `<div class="atc-split-row"><span>${he ? 'דפדפן מוביל' : 'Top browser'}</span><span class="m6-num" dir="ltr">${esc(formatBrowserLabel(topBrowser.ua_family))} (${topBrowser.share_pct || 0}%)</span></div>` : ''}
                          ${Number(audPwa.tracked_visits || 0) > 0 ? `<div class="atc-split-row"><span>${he ? 'פתיחה כ-PWA' : 'PWA standalone'}</span><span class="m6-num" dir="ltr">${audPwa.pwa_share_pct || 0}%</span></div>` : ''}
                        </div>
                      `
                      : ''
                  }
                  ${
                    Number(allMode.search_count || 0) > 0
                      ? `<div class="atc-panel-divider"></div><div class="atc-split-row" style="font-size:0.78rem;color:#94A3B8;"><span>${he ? 'כל חברות התעופה:' : 'All Airlines:'}</span><span class="m6-num" dir="ltr">${allMode.search_count} (${allMode.share_pct}%)</span></div>`
                      : ''
                  }
                </div>
              </section>

              <section class="atc-grid-equal">
                <div class="atc-panel" id="atc-popular-holidays-panel">
                  <div class="atc-panel-header-row">
                    <h3 class="atc-panel-title">${he ? 'חגים מבוקשים' : 'Popular Holidays'}${renderAtcTipBtn('popular_holidays', he)}</h3>
                    ${hasCrossFilter ? `<button type="button" class="atc-btn atc-btn-sm atc-clear-filter-btn" data-atc-clear-filter="1">${he ? 'נקה הדגשה ×' : 'Clear highlight ×'}</button>` : ''}
                  </div>
                  <div class="atc-rank-list">${holHtml}</div>
                </div>
                <div class="atc-panel" id="atc-popular-destinations-panel">
                  <div class="atc-panel-header-row">
                    <h3 class="atc-panel-title">${he ? 'יעדים מבוקשים (% המרה לאל על)' : 'Popular Destinations (Booking Conv.)'}${renderAtcTipBtn('dest_booking_conv', he)}</h3>
                    ${hasCrossFilter ? `<button type="button" class="atc-btn atc-btn-sm atc-clear-filter-btn" data-atc-clear-filter="1">${he ? 'נקה הדגשה ×' : 'Clear highlight ×'}</button>` : ''}
                  </div>
                  <div class="atc-rank-list${hasDestConvPills ? ' has-pill-col' : ''}">${destHtml || `<div class="atc-panel-empty">${he ? 'אין נתונים בטווח זה.' : 'No data in range.'}</div>`}</div>
                </div>
              </section>

              <section class="atc-panel" id="atc-zero-results-panel">
                <div class="atc-panel-header-row">
                  <h3 class="atc-panel-title">⚠️ ${he ? 'חיפושים ללא תוצאות / אפס מושבי בונוס (לתעדוף סנכרון)' : 'Zero-Result & Zero-Bonus Searches (Sync Priority)'}${renderAtcTipBtn('zero_results_table', he)}</h3>
                  <a class="atc-btn atc-btn-sm" id="atc-export-zr-csv-link" href="/api/v1/admin/analytics/export.csv?range=${encodeURIComponent(r)}&dataset=zero_results&exclude_admin=${exAdm}">CSV ⬇</a>
                </div>
                <p class="atc-panel-sub">${he ? 'יעדים ומועדים שבהם גולשים חיפשו ולא נמצאו מושבי בונוס זמינים (לחיצה על שורה מדגישה את היעד והחג למעלה; לחיצה חוזרת מבטלת).' : 'Destinations and dates where visitors found no available bonus seats (click a row to highlight above; click again to clear).'}</p>
                <div style="overflow-x:auto;">
                  <table class="atc-zero-table">
                    <thead>
                      <tr>
                        <th>${he ? 'יעד' : 'Destination'}</th>
                        <th>${he ? 'חג / תקופה' : 'Holiday / Period'}</th>
                        <th>${he ? 'לוח חופשות' : 'Calendar'}</th>
                        <th>${he ? 'הרכב נוסעים' : 'Avg Pax'}</th>
                        <th>${he ? 'חיפושים ללא תוצאות' : 'Zero Searches'}</th>
                        <th>${he ? 'חיפוש אחרון' : 'Last Seen'}</th>
                      </tr>
                    </thead>
                    <tbody>${zrRowsHtml}</tbody>
                  </table>
                </div>
              </section>
            </div>

            <div class="atc-tab-panel" id="atc-tabpanel-alerts" role="tabpanel" aria-labelledby="atc-tab-alerts" ${activeTab !== 'alerts' ? 'hidden' : ''}>
              ${alertsTabHtml}
            </div>

            <div class="atc-tab-panel" id="atc-tabpanel-audience" role="tabpanel" aria-labelledby="atc-tab-audience" ${activeTab !== 'audience' ? 'hidden' : ''}>
              ${audienceTabHtml}
            </div>

            <div class="atc-tab-panel" id="atc-tabpanel-briefing" role="tabpanel" aria-labelledby="atc-tab-briefing" ${activeTab !== 'briefing' ? 'hidden' : ''}>
              ${briefingTabHtml}
            </div>

            <div class="atc-tab-panel" id="atc-tabpanel-mailing" role="tabpanel" aria-labelledby="atc-tab-mailing" ${activeTab !== 'mailing' ? 'hidden' : ''}>
              ${mailingTabHtml}
            </div>

            <div class="atc-tab-panel" id="atc-tabpanel-settings" role="tabpanel" aria-labelledby="atc-tab-settings" ${activeTab !== 'settings' ? 'hidden' : ''}>
              ${settingsTabHtml}
            </div>
          </div>
        </div>
      `;

      // Mount the 12-period Admin Bonus Sync Horizon Matrix inside Settings tab
      const syncBridge = bridge();
      if (syncBridge) {
        if (bonusSyncResp && bonusSyncResp.admin_bonus_sync && typeof syncBridge.setAdminBonusSync === 'function') {
          syncBridge.setAdminBonusSync(bonusSyncResp.admin_bonus_sync);
        } else if (typeof syncBridge.renderAdminBonusSync === 'function') {
          syncBridge.renderAdminBonusSync();
        }
      }

      // Strictly populate sandboxed iframe preview via DOM property (NEVER via innerHTML attribute interpolation)
      const previewFrame = viewEl.querySelector('#atc-mailing-preview-frame');
      if (previewFrame) {
        const htmlSnapshot = activeDraft
          ? (previewLocale === 'en'
              ? activeDraft.html_snapshot_en || activeDraft.html_snapshot_he || ''
              : activeDraft.html_snapshot_he || activeDraft.html_snapshot_en || '')
          : '';
        if (htmlSnapshot) {
          previewFrame.srcdoc = htmlSnapshot;
        } else {
          const emptyDir = previewLocale === 'en' ? 'ltr' : 'rtl';
          const emptyLang = previewLocale === 'en' ? 'en' : 'he';
          const emptyTitle =
            previewLocale === 'en'
              ? 'Live Email Preview'
              : 'תצוגה מקדימה חיה של המייל';
          const emptyBody =
            previewLocale === 'en'
              ? 'Select a campaign type and click "Generate / Refresh Live Draft" to render the branded Golden Hour & Riviera Blue email here.'
              : 'בחרו סוג קמפיין ולחצו על "צור / רענן טיוטה מהנתונים החיים" כדי לצפות כאן במייל הממותג של bonusflights.';
          previewFrame.srcdoc = `<!DOCTYPE html><html dir="${emptyDir}" lang="${emptyLang}"><head><meta charset="utf-8"><style>body{margin:0;padding:32px 20px;background:#F2F7FC;color:#0F253D;font-family:system-ui,-apple-system,sans-serif;display:flex;align-items:center;justify-content:center;min-height:240px;box-sizing:border-box;}.box{max-width:440px;background:#FFFFFF;border:1px solid #D4E0EC;border-top:3px solid #FFD166;border-radius:12px;padding:24px;text-align:center;}h3{margin:0 0 8px;font-size:17px;color:#092747;}p{margin:0;font-size:14px;line-height:1.55;color:#354E68;}</style></head><body><div class="box"><h3>${esc(emptyTitle)}</h3><p>${esc(emptyBody)}</p></div></body></html>`;
        }
      }

      // Instant client-side tab switching with full RTL keyboard navigation (zero network requests)
      const tabOrder = ['overview', 'alerts', 'audience', 'briefing', 'mailing', 'settings'];
      const tabBtns = Array.from(viewEl.querySelectorAll('[data-atc-tab]'));
      const briefingPanelEl = viewEl.querySelector('#atc-tabpanel-briefing');

      const rerenderBriefingPanelInPlace = () => {
        if (!briefingPanelEl || !briefingPanelEl.isConnected) {
          renderAdminAnalyticsView();
          return;
        }
        const liveHe = isHe();
        const curFilter = ['all', 'problem', 'strength', 'opportunity'].includes(m6State.adminBriefingFilter)
          ? m6State.adminBriefingFilter
          : 'all';
        const curAiResp = m6State.adminAiBriefingKey === aiKey ? m6State.adminAiBriefing : null;
        briefingPanelEl.innerHTML = renderAdminBriefingTabHtml({
          deterministicBriefing: briefingSafe,
          aiResp: curAiResp,
          aiKey,
          r,
          isAllTimeRange,
          uniqueOrganicVal,
          totalSearchesVal,
          filterKey: curFilter,
          isLoading: Boolean(m6State.adminAiBriefingLoading),
          errorMsg: m6State.adminAiBriefingError,
          he: liveHe
        });
        updateBriefingTabBadgeDom(viewEl, getActiveBriefingPayload(briefingSafe, aiKey));
      };

      const startAdminAiBriefingPoll = (myAiSeq, pollOpts) => {
        const announceSuccess = Boolean(pollOpts && pollOpts.announceSuccess === true);
        stopAdminAiBriefingPoll();
        let pollAttempts = 0;
        let consecutiveErrors = 0;
        const MAX_POLL_ATTEMPTS = 50; // 50 * 3s = 150s (> 120s server timeout)

        const pollOnce = async () => {
          m6State.adminAiBriefingPollTimer = null;
          if (
            myAiSeq !== m6State.adminAiBriefingReqSeq ||
            m6State.dedicatedView !== 'admin_analytics' ||
            m6State.adminAiBriefingKey !== aiKey
          ) {
            return;
          }
          pollAttempts += 1;
          try {
            const pollResp = await apiReq(
              'GET',
              `/api/v1/admin/analytics/briefing/ai?range=${encodeURIComponent(r)}&exclude_admin=${exAdm}`
            );
            if (
              myAiSeq !== m6State.adminAiBriefingReqSeq ||
              m6State.dedicatedView !== 'admin_analytics' ||
              m6State.adminAiBriefingKey !== aiKey
            ) {
              return;
            }
            consecutiveErrors = 0;
            m6State.adminAiBriefing = pollResp && typeof pollResp === 'object' ? pollResp : null;
            m6State.adminAiBriefingKey = aiKey;
            if (m6State.adminDataCache && m6State.adminDataCache.key === cacheKey) {
              m6State.adminDataCache.aiBriefingResp = m6State.adminAiBriefing;
            }
            if (pollResp && pollResp.in_progress === true) {
              if (pollAttempts < MAX_POLL_ATTEMPTS) {
                m6State.adminAiBriefingPollTimer = setTimeout(pollOnce, 3000);
                return;
              }
              m6State.adminAiBriefingLoading = false;
              rerenderBriefingPanelInPlace();
              return;
            }
            m6State.adminAiBriefingLoading = false;
            m6State.adminAiBriefingError = null;
            rerenderBriefingPanelInPlace();
            if (
              announceSuccess &&
              pollResp &&
              pollResp.briefing &&
              pollResp.briefing.source === 'ai' &&
              !pollResp.briefing.is_fallback
            ) {
              const liveHe = isHe();
              showToast(
                liveHe
                  ? 'תדריך המנהלים מוכן ועודכן מהנתונים החיים.'
                  : 'Executive brief is ready and updated from live data.',
                false
              );
            }
          } catch (pollErr) {
            if (
              myAiSeq !== m6State.adminAiBriefingReqSeq ||
              m6State.dedicatedView !== 'admin_analytics' ||
              m6State.adminAiBriefingKey !== aiKey
            ) {
              return;
            }
            consecutiveErrors += 1;
            if (consecutiveErrors < 3 && pollAttempts < MAX_POLL_ATTEMPTS) {
              m6State.adminAiBriefingPollTimer = setTimeout(pollOnce, 3500);
              return;
            }
            const liveHe = isHe();
            m6State.adminAiBriefingLoading = false;
            m6State.adminAiBriefingError =
              (pollErr && pollErr.message)
                ? String(pollErr.message)
                : (liveHe ? 'שגיאת תקשורת מול שירות ה-AI' : 'AI service communication error');
            rerenderBriefingPanelInPlace();
          }
        };

        m6State.adminAiBriefingPollTimer = setTimeout(pollOnce, 3000);
      };

      const triggerAdminAiBriefingGenerate = async (genOpts) => {
        const force = Boolean(genOpts && genOpts.force === true);
        if (m6State.adminAiBriefingLoading) return;
        stopAdminAiBriefingPoll();
        m6State.adminAiBriefingReqSeq = (m6State.adminAiBriefingReqSeq || 0) + 1;
        const myAiSeq = m6State.adminAiBriefingReqSeq;
        m6State.adminAiBriefingLoading = true;
        m6State.adminAiBriefingError = null;
        rerenderBriefingPanelInPlace();

        let keepPolling = false;
        try {
          await ensureCsrfTokenForAdmin();
          const resp = await apiReq('POST', '/api/v1/admin/analytics/briefing/ai', {
            range: r,
            exclude_admin: Boolean(m6State.adminExcludeAdmin),
            force,
            background: true
          });
          if (
            myAiSeq !== m6State.adminAiBriefingReqSeq ||
            m6State.dedicatedView !== 'admin_analytics' ||
            m6State.adminAiBriefingKey !== aiKey
          ) {
            return;
          }
          m6State.adminAiBriefing = resp && typeof resp === 'object' ? resp : null;
          m6State.adminAiBriefingKey = aiKey;
          if (m6State.adminDataCache && m6State.adminDataCache.key === cacheKey) {
            m6State.adminDataCache.aiBriefingResp = m6State.adminAiBriefing;
          }
          if (resp && resp.in_progress === true) {
            keepPolling = true;
            m6State.adminAiBriefingLoading = true;
            rerenderBriefingPanelInPlace();
            startAdminAiBriefingPoll(myAiSeq, { announceSuccess: true });
            return;
          }
          const liveHe = isHe();
          if (force && resp && resp.cooldown_active === true) {
            const remSec = Math.max(1, Number(resp.cooldown_remaining_seconds || 1));
            showToast(
              liveHe
                ? `התדריך הופק לפני רגע — ניתן להפיק שוב בעוד ${remSec} שניות.`
                : `Briefing was just generated — you can regenerate in ${remSec}s.`,
              false
            );
          } else if (force && resp && resp.regenerated === true && resp.briefing && !resp.briefing.is_fallback) {
            showToast(
              liveHe ? 'תדריך המנהלים עודכן מהנתונים החיים.' : 'Executive brief updated from live data.',
              false
            );
          }
        } catch (aiErr) {
          if (
            myAiSeq !== m6State.adminAiBriefingReqSeq ||
            m6State.dedicatedView !== 'admin_analytics' ||
            m6State.adminAiBriefingKey !== aiKey
          ) {
            return;
          }
          const liveHe = isHe();
          m6State.adminAiBriefingError =
            (aiErr && aiErr.message)
              ? String(aiErr.message)
              : (liveHe ? 'שגיאת תקשורת מול שירות ה-AI' : 'AI service communication error');
        } finally {
          if (myAiSeq === m6State.adminAiBriefingReqSeq && !keepPolling) {
            m6State.adminAiBriefingLoading = false;
            if (m6State.dedicatedView === 'admin_analytics' && m6State.adminAiBriefingKey === aiKey) {
              rerenderBriefingPanelInPlace();
            }
          }
        }
      };

      const resumeInProgressAiBriefingPollIfNeeded = (forceRebind) => {
        const curAiResp = m6State.adminAiBriefingKey === aiKey ? m6State.adminAiBriefing : null;
        if (!curAiResp || curAiResp.in_progress !== true) return false;
        m6State.adminAiBriefingLoading = true;
        if (forceRebind || !m6State.adminAiBriefingPollTimer) {
          m6State.adminAiBriefingReqSeq = (m6State.adminAiBriefingReqSeq || 0) + 1;
          startAdminAiBriefingPoll(m6State.adminAiBriefingReqSeq, { announceSuccess: true });
        }
        return true;
      };

      const maybeAutoGenerateAiBriefing = () => {
        if (resumeInProgressAiBriefingPollIfNeeded(false)) return;
        const curAiResp = m6State.adminAiBriefingKey === aiKey ? m6State.adminAiBriefing : null;
        if (!curAiResp || curAiResp.ai_configured !== true) return;
        if (curAiResp.cached === true && curAiResp.is_stale !== true && curAiResp.briefing) return;
        if (m6State.adminAiBriefingLoading) return;
        if (m6State.adminAiBriefingAutoTriggeredKeys.has(aiKey)) return;
        m6State.adminAiBriefingAutoTriggeredKeys.add(aiKey);
        triggerAdminAiBriefingGenerate({ force: false });
      };

      // If a deep background AI job is already running on the server (e.g., user navigated back or view remounted), bind polling to this mounted DOM
      resumeInProgressAiBriefingPollIfNeeded(true);

      const switchAdminTab = (nextTab, moveFocus) => {
        if (!tabOrder.includes(nextTab)) return;
        hideAtcTooltipImmediate();
        m6State.adminTab = nextTab;
        tabBtns.forEach((btn) => {
          const isSel = btn.getAttribute('data-atc-tab') === nextTab;
          btn.classList.toggle('is-active', isSel);
          btn.setAttribute('aria-selected', isSel ? 'true' : 'false');
          btn.setAttribute('tabindex', isSel ? '0' : '-1');
          if (isSel && moveFocus) btn.focus();
        });
        tabOrder.forEach((tKey) => {
          const panel = viewEl.querySelector(`#atc-tabpanel-${tKey}`);
          if (panel) {
            if (tKey === nextTab) {
              panel.removeAttribute('hidden');
            } else {
              panel.setAttribute('hidden', '');
            }
          }
        });
        if (nextTab === 'briefing') {
          maybeAutoGenerateAiBriefing();
        }
      };

      viewEl.querySelectorAll('[data-atc-jump-tab]').forEach((pillBtn) => {
        pillBtn.addEventListener('click', () => {
          const destTab = pillBtn.getAttribute('data-atc-jump-tab');
          if (destTab) switchAdminTab(destTab, false);
        });
      });

      const jumpToAdminPanel = (targetTab, targetElId) => {
        if (!tabOrder.includes(targetTab)) return;
        switchAdminTab(targetTab, false);
        const targetEl = targetElId ? document.getElementById(targetElId) : null;
        if (!targetEl) return;
        pulseAdminTargetElement(targetEl);
      };

      if (briefingPanelEl) {
        briefingPanelEl.addEventListener('click', async (ev) => {
          const target = ev.target;
          if (!target || typeof target.closest !== 'function') return;

          const refreshAiBtn = target.closest('#atc-ai-briefing-refresh, [data-ai-briefing-retry]');
          if (refreshAiBtn) {
            if (refreshAiBtn.disabled) return;
            triggerAdminAiBriefingGenerate({ force: true });
            return;
          }

          const filterBtn = target.closest('[data-briefing-filter]');
          if (filterBtn) {
            const nextFilter = filterBtn.getAttribute('data-briefing-filter') || 'all';
            if (!['all', 'problem', 'strength', 'opportunity'].includes(nextFilter)) return;
            m6State.adminBriefingFilter = nextFilter;
            briefingPanelEl.querySelectorAll('.atc-briefing-filter-btn[data-briefing-filter]').forEach((fbEl) => {
              const isOn = fbEl.getAttribute('data-briefing-filter') === nextFilter;
              fbEl.classList.toggle('is-active', isOn);
              fbEl.setAttribute('aria-pressed', isOn ? 'true' : 'false');
            });
            const listWrap = briefingPanelEl.querySelector('#atc-briefing-list-wrap');
            if (listWrap) {
              const liveBriefingPayload = getActiveBriefingPayload(briefingSafe, aiKey);
              const isInitialAiLoading = Boolean(
                m6State.adminAiBriefingLoading &&
                (liveBriefingPayload.source !== 'ai' || liveBriefingPayload.is_fallback === true)
              );
              if (!isInitialAiLoading) {
                listWrap.innerHTML = renderAdminBriefingCardsHtml(liveBriefingPayload, nextFilter, isHe());
              }
            }
            return;
          }

          const switchRangeBtn = target.closest('[data-briefing-switch-range]');
          if (switchRangeBtn) {
            const nextRange = switchRangeBtn.getAttribute('data-briefing-switch-range');
            if (nextRange === '30d' || nextRange === 'all') {
              m6State.adminRange = nextRange;
              m6State.adminTab = 'briefing';
              renderAdminAnalyticsView({ forceFetch: true });
            }
            return;
          }

          const campaignJumpBtn = target.closest('#atc-ai-campaign-jump-btn');
          if (campaignJumpBtn) {
            const rawCampType = String(campaignJumpBtn.getAttribute('data-ai-campaign-type') || '').trim();
            const validCampType = mailingTypeOptions.some(([kType]) => kType === rawCampType)
              ? rawCampType
              : 'heatmap_hot_drop';
            const suggestedHook = String(campaignJumpBtn.getAttribute('data-ai-campaign-hook') || '').trim();
            m6State.adminMailingType = validCampType;
            m6State.adminMailingOverride = '';
            m6State.adminMailingCandidates = [];
            m6State.adminMailingIntroHe = '';
            m6State.adminMailingIntroDirty = false;
            m6State.adminMailingSendConfirmOpen = false;
            m6State.adminMailingSubjectHe = suggestedHook;
            m6State.adminMailingSubjectDirty = Boolean(suggestedHook);
            m6State.adminTab = 'mailing';
            await renderAdminAnalyticsView();
            const freshStudioEl = document.getElementById('atc-mailing-studio');
            if (freshStudioEl) {
              pulseAdminTargetElement(freshStudioEl);
            }
            return;
          }

          const jumpBtn = target.closest('[data-briefing-jump-tab]');
          if (jumpBtn) {
            const jTab = jumpBtn.getAttribute('data-briefing-jump-tab');
            const jEl = jumpBtn.getAttribute('data-briefing-jump-el') || '';
            jumpToAdminPanel(jTab, jEl);
          }
        });
      }

      if (activeTab === 'briefing') {
        maybeAutoGenerateAiBriefing();
      }

      tabBtns.forEach((tabBtn) => {
        tabBtn.addEventListener('click', () => {
          switchAdminTab(tabBtn.getAttribute('data-atc-tab'), false);
        });
        tabBtn.addEventListener('keydown', (ev) => {
          const currIdx = tabOrder.indexOf(tabBtn.getAttribute('data-atc-tab'));
          if (currIdx < 0) return;
          let targetIdx = null;
          if (ev.key === 'ArrowLeft') {
            targetIdx = he ? (currIdx + 1) % tabOrder.length : (currIdx - 1 + tabOrder.length) % tabOrder.length;
          } else if (ev.key === 'ArrowRight') {
            targetIdx = he ? (currIdx - 1 + tabOrder.length) % tabOrder.length : (currIdx + 1) % tabOrder.length;
          } else if (ev.key === 'Home') {
            targetIdx = 0;
          } else if (ev.key === 'End') {
            targetIdx = tabOrder.length - 1;
          }
          if (targetIdx !== null) {
            ev.preventDefault();
            switchAdminTab(tabOrder[targetIdx], true);
          }
        });
      });

      viewEl.querySelector('#m6-back-to-planner').addEventListener('click', () => navigateToUrl('/'));
      const refreshBtnEl = viewEl.querySelector('#atc-refresh-btn');
      if (refreshBtnEl) {
        refreshBtnEl.addEventListener('click', () => {
          refreshBtnEl.disabled = true;
          renderAdminAnalyticsView({ forceFetch: true });
        });
      }
      viewEl.querySelectorAll('[data-atc-range]').forEach((bEl) => {
        bEl.addEventListener('click', () => {
          const nextRange = bEl.getAttribute('data-atc-range');
          if (!nextRange) return;
          m6State.adminRange = nextRange;
          renderAdminAnalyticsView({ forceFetch: true });
        });
      });

      // --- Tab 6 (Settings) Event Handlers ---
      const saveAdminSettingsPatch = async (patchPayload, successMsgHe, successMsgEn, optsSave) => {
        const shouldRefreshAnalytics = Boolean(optsSave && optsSave.refreshAnalytics);
        await ensureCsrfTokenForAdmin();
        const updated = await apiReq('PUT', '/api/v1/admin/settings', patchPayload);
        if (updated && typeof updated === 'object') {
          m6State.adminSettingsData = updated;
          m6State.adminSettingsLoaded = true;
          const sObj = updated.settings && typeof updated.settings === 'object' ? updated.settings : null;
          if (sObj && typeof sObj.analytics_default_exclude_admin === 'boolean') {
            m6State.adminExcludeAdmin = Boolean(sObj.analytics_default_exclude_admin);
          }
        }
        if (patchPayload && Object.prototype.hasOwnProperty.call(patchPayload, 'analytics_extra_excluded_emails')) {
          resetAdminAiBriefingState({ clearAutoKeys: true });
        }
        if (successMsgHe || successMsgEn) {
          showToast(he ? successMsgHe : successMsgEn, false);
        }
        if (shouldRefreshAnalytics) {
          m6State.adminDataCache = null;
          renderAdminAnalyticsView({ forceFetch: true });
        } else {
          renderAdminAnalyticsView({ forceFetch: true });
        }
        return updated;
      };

      const excludeAdminsEl = viewEl.querySelector('#atc-toggle-exclude-admins');
      if (excludeAdminsEl) {
        excludeAdminsEl.addEventListener('change', async () => {
          const nextChecked = Boolean(excludeAdminsEl.checked);
          excludeAdminsEl.disabled = true;
          m6State.adminExcludeAdmin = nextChecked;
          try {
            await saveAdminSettingsPatch(
              { analytics_default_exclude_admin: nextChecked },
              nextChecked
                ? 'החרגת תנועת מנהלים נשמרה כברירת מחדל בשרת.'
                : 'תנועת מנהלים כלולה כעת בברירת המחדל.',
              nextChecked
                ? 'Admin traffic exclusion saved as server default.'
                : 'Admin traffic is now included by default.',
              { refreshAnalytics: true }
            );
          } catch (exErr) {
            excludeAdminsEl.disabled = false;
            m6State.adminExcludeAdmin = !nextChecked;
            excludeAdminsEl.checked = !nextChecked;
            showToast(
              he
                ? `שמירת הגדרת החרגת המנהלים נכשלה: ${exErr.message || 'שגיאת שרת'}`
                : `Failed to save admin exclusion setting: ${exErr.message || 'Server error'}`,
              true
            );
          }
        });
      }

      const extraEmailInputEl = viewEl.querySelector('#atc-extra-excluded-input');
      const addExcludedEmailBtn = viewEl.querySelector('#atc-btn-add-excluded-email');
      const handleAddExcludedEmail = async () => {
        if (!extraEmailInputEl) return;
        const rawEmail = String(extraEmailInputEl.value || '').trim().toLowerCase();
        if (!rawEmail || !/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(rawEmail)) {
          showToast(he ? 'נא להזין כתובת מייל תקינה.' : 'Please enter a valid email address.', true);
          return;
        }
        if (extraExcludedEmails.includes(rawEmail)) {
          showToast(he ? 'כתובת זו כבר מופיעה ברשימת ההחרגה.' : 'This email is already in the exclusion list.', false);
          return;
        }
        const nextList = [...extraExcludedEmails, rawEmail];
        if (addExcludedEmailBtn) addExcludedEmailBtn.disabled = true;
        try {
          await saveAdminSettingsPatch(
            { analytics_extra_excluded_emails: nextList },
            `הכתובת ${rawEmail} נוספה להחרגה (אנליטיקס + מפת החום).`,
            `Added ${rawEmail} to exclusion list (Analytics + Demand Heatmap).`,
            { refreshAnalytics: true }
          );
        } catch (emErr) {
          if (addExcludedEmailBtn) addExcludedEmailBtn.disabled = false;
          showToast(
            he
              ? `הוספת כתובת להחרגה נכשלה: ${emErr.message || 'שגיאת שרת'}`
              : `Failed to add excluded email: ${emErr.message || 'Server error'}`,
            true
          );
        }
      };
      if (addExcludedEmailBtn) {
        addExcludedEmailBtn.addEventListener('click', handleAddExcludedEmail);
      }
      if (extraEmailInputEl) {
        extraEmailInputEl.addEventListener('keydown', (ev) => {
          if (ev.key === 'Enter') {
            ev.preventDefault();
            handleAddExcludedEmail();
          }
        });
      }

      viewEl.querySelectorAll('[data-remove-excluded-email]').forEach((rmBtn) => {
        rmBtn.addEventListener('click', async () => {
          const targetEmail = String(rmBtn.getAttribute('data-remove-excluded-email') || '').trim().toLowerCase();
          if (!targetEmail) return;
          rmBtn.disabled = true;
          const nextList = extraExcludedEmails.filter((em) => em !== targetEmail);
          try {
            await saveAdminSettingsPatch(
              { analytics_extra_excluded_emails: nextList },
              `הכתובת ${targetEmail} הוסרה מרשימת ההחרגה.`,
              `Removed ${targetEmail} from exclusion list.`,
              { refreshAnalytics: true }
            );
          } catch (rmErr) {
            rmBtn.disabled = false;
            showToast(
              he
                ? `הסרת כתובת נכשלה: ${rmErr.message || 'שגיאת שרת'}`
                : `Failed to remove excluded email: ${rmErr.message || 'Server error'}`,
              true
            );
          }
        });
      });

      const ignoreDeviceBtn = viewEl.querySelector('#atc-toggle-ignore-device');
      if (ignoreDeviceBtn) {
        ignoreDeviceBtn.addEventListener('click', () => {
          const nextState = !isDeviceAnalyticsIgnored();
          setDeviceAnalyticsIgnored(nextState);
          showToast(
            nextState
              ? (he ? 'המכשיר שלך הוחרג מאנליטיקס (כולל גלישה אנונימית).' : 'This device is now ignored by analytics (including signed-out browsing).')
              : (he ? 'החרגת המכשיר בוטלה — תנועה מהדפדפן תימדד שוב.' : 'Device exclusion disabled — browser traffic will be counted again.'),
            false
          );
          renderAdminAnalyticsView();
        });
      }

      const tuesdayToggleBtn = viewEl.querySelector('#atc-toggle-tuesday-deal');
      if (tuesdayToggleBtn) {
        tuesdayToggleBtn.addEventListener('click', async () => {
          if (tuesdayToggleBtn.disabled) return;
          const nextEnabled = !tuesdayFeatureEnabled;
          tuesdayToggleBtn.disabled = true;
          try {
            await ensureCsrfTokenForAdmin();
            await apiReq('PUT', '/api/v1/admin/settings', {
              tuesday_deal_feature_enabled: nextEnabled
            });
            showToast(
              nextEnabled
                ? (he ? 'פיצ׳ר מבצע יום שלישי הופעל.' : 'EL AL Tuesday Deal feature enabled.')
                : (he ? 'פיצ׳ר מבצע יום שלישי הושבת — הבאנר מוסתר.' : 'EL AL Tuesday Deal feature disabled — banner hidden.'),
              false
            );
            if (typeof window.__fvpRefreshTuesdayDeal === 'function') {
              window.__fvpRefreshTuesdayDeal();
            }
            renderAdminAnalyticsView({ forceFetch: true });
          } catch (tErr) {
            tuesdayToggleBtn.disabled = false;
            showToast(
              he
                ? `עדכון סטטוס מבצע שלישי נכשל: ${tErr.message || 'שגיאת שרת'}`
                : `Failed to update Tuesday Deal toggle: ${tErr.message || 'Server error'}`,
              true
            );
          }
        });
      }

      const saveMailingSettingsBtn = viewEl.querySelector('#atc-btn-save-mailing-settings');
      if (saveMailingSettingsBtn) {
        saveMailingSettingsBtn.addEventListener('click', async () => {
          if (m6State.adminSettingsSaving) return;
          const mEnabledEl = viewEl.querySelector('#atc-setting-mailing-enabled');
          const mOnboardEl = viewEl.querySelector('#atc-setting-onboarding-enabled');
          const mTueAutoEl = viewEl.querySelector('#atc-setting-tuesday-auto');
          const mDailyCapEl = viewEl.querySelector('#atc-setting-daily-cap');
          const mReserveEl = viewEl.querySelector('#atc-setting-alerts-reserve');
          const mWeeklyCapEl = viewEl.querySelector('#atc-setting-weekly-cap');

          const dailyCapVal = Number.parseInt(mDailyCapEl ? mDailyCapEl.value : '', 10);
          const reserveVal = Number.parseInt(mReserveEl ? mReserveEl.value : '', 10);
          const weeklyCapVal = Number.parseInt(mWeeklyCapEl ? mWeeklyCapEl.value : '', 10);

          if (!Number.isInteger(dailyCapVal) || dailyCapVal < 1 || dailyCapVal > 10000) {
            showToast(he ? 'מכסה יומית חייבת להיות בין 1 ל-10,000.' : 'Daily cap must be between 1 and 10,000.', true);
            return;
          }
          if (!Number.isInteger(reserveVal) || reserveVal < 0 || reserveVal > 5000 || reserveVal > dailyCapVal) {
            showToast(he ? 'רזרבת ההתראות חייבת להיות בין 0 למכסה היומית.' : 'Alerts reserve must be between 0 and the daily cap.', true);
            return;
          }
          if (!Number.isInteger(weeklyCapVal) || weeklyCapVal < 1 || weeklyCapVal > 14) {
            showToast(he ? 'מגבלת מיילים שבועית למשתמש חייבת להיות בין 1 ל-14.' : 'Weekly user cap must be between 1 and 14.', true);
            return;
          }

          m6State.adminSettingsSaving = true;
          saveMailingSettingsBtn.disabled = true;
          try {
            await saveAdminSettingsPatch(
              {
                mailing_enabled: Boolean(mEnabledEl && mEnabledEl.checked),
                mailing_onboarding_enabled: Boolean(mOnboardEl && mOnboardEl.checked),
                mailing_tuesday_auto_send: Boolean(mTueAutoEl && mTueAutoEl.checked),
                mailing_daily_cap: dailyCapVal,
                mailing_alerts_reserve: reserveVal,
                mailing_weekly_user_cap: weeklyCapVal
              },
              'הגדרות הדיוור ומכסות Resend נשמרו.',
              'Mailing & Resend quota settings saved.'
            );
          } catch (msErr) {
            showToast(
              he
                ? `שמירת הגדרות הדיוור נכשלה: ${msErr.message || 'שגיאת שרת'}`
                : `Failed to save mailing settings: ${msErr.message || 'Server error'}`,
              true
            );
          } finally {
            m6State.adminSettingsSaving = false;
            if (saveMailingSettingsBtn) saveMailingSettingsBtn.disabled = false;
          }
        });
      }

      // --- Tab 5 (Mailing) Event Handlers ---
      const mailTypeSel = viewEl.querySelector('#atc-mailing-type');
      if (mailTypeSel) {
        mailTypeSel.addEventListener('change', () => {
          m6State.adminMailingType = mailTypeSel.value || 'tuesday_deal';
          m6State.adminMailingOverride = '';
          m6State.adminMailingCandidates = [];
          m6State.adminMailingSubjectHe = '';
          m6State.adminMailingIntroHe = '';
          m6State.adminMailingSubjectDirty = false;
          m6State.adminMailingIntroDirty = false;
          m6State.adminMailingSendConfirmOpen = false;
          renderAdminAnalyticsView();
        });
      }

      const mailOverrideSel = viewEl.querySelector('#atc-mailing-override');
      if (mailOverrideSel) {
        mailOverrideSel.addEventListener('change', () => {
          m6State.adminMailingOverride = mailOverrideSel.value || '';
          m6State.adminMailingSubjectDirty = false;
          m6State.adminMailingIntroDirty = false;
        });
      }

      const mailSubjInput = viewEl.querySelector('#atc-mailing-subject-he');
      if (mailSubjInput) {
        mailSubjInput.addEventListener('input', () => {
          m6State.adminMailingSubjectHe = mailSubjInput.value;
          m6State.adminMailingSubjectDirty = true;
        });
      }

      const mailIntroInput = viewEl.querySelector('#atc-mailing-intro-he');
      if (mailIntroInput) {
        mailIntroInput.addEventListener('input', () => {
          m6State.adminMailingIntroHe = mailIntroInput.value;
          m6State.adminMailingIntroDirty = true;
        });
      }

      const genDraftBtn = viewEl.querySelector('#atc-btn-generate-draft');
      if (genDraftBtn) {
        genDraftBtn.addEventListener('click', async () => {
          if (m6State.adminMailingDraftLoading) return;
          m6State.adminMailingDraftLoading = true;
          m6State.adminMailingSendConfirmOpen = false;
          genDraftBtn.disabled = true;
          genDraftBtn.textContent = he ? '⏳ מייצר טיוטה חיה...' : '⏳ Generating live draft...';
          try {
            await ensureCsrfTokenForAdmin();
            const draftPayload = {
              campaign_type: m6State.adminMailingType || 'tuesday_deal'
            };
            if (
              activeDraft &&
              activeDraft.id &&
              activeDraft.status === 'DRAFT' &&
              activeDraft.campaign_type === draftPayload.campaign_type
            ) {
              draftPayload.existing_draft_id = activeDraft.id;
            }
            const ovVal = mailOverrideSel ? mailOverrideSel.value : m6State.adminMailingOverride;
            if (ovVal) {
              if (draftPayload.campaign_type === 'holiday_radar') {
                draftPayload.holiday_code = ovVal;
              } else {
                draftPayload.override_dest = ovVal;
              }
            }
            const subjVal = String(mailSubjInput ? mailSubjInput.value : m6State.adminMailingSubjectHe || '').trim();
            const introVal = String(mailIntroInput ? mailIntroInput.value : m6State.adminMailingIntroHe || '').trim();
            if (m6State.adminMailingSubjectDirty && subjVal) draftPayload.subject_he = subjVal;
            if (m6State.adminMailingIntroDirty && introVal) draftPayload.intro_he = introVal;
            if (tueAsOf) draftPayload.as_of = tueAsOf;

            const resp = await apiReq('POST', '/api/v1/admin/mailing/draft', draftPayload);
            if (resp && resp.campaign) {
              m6State.adminMailingDraft = resp.campaign;
              m6State.adminMailingSubjectHe = resp.campaign.subject_he || '';
              m6State.adminMailingIntroHe = resp.campaign.intro_he || '';
              m6State.adminMailingSubjectDirty = false;
              m6State.adminMailingIntroDirty = false;
            }
            if (resp && Array.isArray(resp.candidates)) {
              m6State.adminMailingCandidates = resp.candidates;
            }
            const refreshedOv = await apiReq('GET', '/api/v1/admin/mailing/overview').catch(() => null);
            if (refreshedOv && typeof refreshedOv === 'object') {
              m6State.adminMailingOverview = refreshedOv;
              if (m6State.adminDataCache) m6State.adminDataCache.mailOverview = refreshedOv;
            }
            showToast(he ? 'טיוטה חיה נוצרה ומוצגת בתצוגה המקדימה.' : 'Live draft generated and loaded into preview.', false);
            m6State.adminMailingDraftLoading = false;
            renderAdminAnalyticsView();
          } catch (dErr) {
            m6State.adminMailingDraftLoading = false;
            showToast(
              he
                ? `יצירת הטיוטה נכשלה: ${dErr.message || 'שגיאת שרת'}`
                : `Draft generation failed: ${dErr.message || 'Server error'}`,
              true
            );
            renderAdminAnalyticsView();
          }
        });
      }

      const previewHeBtn = viewEl.querySelector('#atc-mailing-preview-he');
      const previewEnBtn = viewEl.querySelector('#atc-mailing-preview-en');
      if (previewHeBtn) {
        previewHeBtn.addEventListener('click', () => {
          m6State.adminMailingPreviewLocale = 'he';
          renderAdminAnalyticsView();
        });
      }
      if (previewEnBtn) {
        previewEnBtn.addEventListener('click', () => {
          m6State.adminMailingPreviewLocale = 'en';
          renderAdminAnalyticsView();
        });
      }

      const previewDesktopBtn = viewEl.querySelector('#atc-mailing-preview-desktop');
      const previewMobileBtn = viewEl.querySelector('#atc-mailing-preview-mobile');
      if (previewDesktopBtn) {
        previewDesktopBtn.addEventListener('click', () => {
          m6State.adminMailingPreviewViewport = 'desktop';
          renderAdminAnalyticsView();
        });
      }
      if (previewMobileBtn) {
        previewMobileBtn.addEventListener('click', () => {
          m6State.adminMailingPreviewViewport = 'mobile';
          renderAdminAnalyticsView();
        });
      }

      const sendTestBtn = viewEl.querySelector('#atc-btn-send-test');
      if (sendTestBtn) {
        sendTestBtn.addEventListener('click', async () => {
          if (!activeDraft || !activeDraft.id || m6State.adminMailingTestSending) return;
          m6State.adminMailingTestSending = true;
          sendTestBtn.disabled = true;
          sendTestBtn.textContent = he ? '⏳ שולח בדיקה...' : '⏳ Sending test...';
          try {
            await ensureCsrfTokenForAdmin();
            const testRes = await apiReq('POST', `/api/v1/admin/mailing/campaigns/${encodeURIComponent(activeDraft.id)}/test`, {
              locale: m6State.adminMailingPreviewLocale || 'he'
            });
            const rcpt = (testRes && testRes.recipient) || '';
            showToast(
              he
                ? `מייל בדיקה נשלח בהצלחה אל ${rcpt || 'כתובת האדמין'}.`
                : `Test email sent successfully to ${rcpt || 'admin email'}.`,
              false
            );
          } catch (tErr) {
            showToast(
              he
                ? `שליחת מייל הבדיקה נכשלה: ${tErr.message || 'שגיאת שרת'}`
                : `Test email failed: ${tErr.message || 'Server error'}`,
              true
            );
          } finally {
            m6State.adminMailingTestSending = false;
            renderAdminAnalyticsView();
          }
        });
      }

      const openSendConfirmBtn = viewEl.querySelector('#atc-btn-open-send-confirm');
      if (openSendConfirmBtn) {
        openSendConfirmBtn.addEventListener('click', () => {
          if (!activeDraft || !activeDraft.id) return;
          m6State.adminMailingSendConfirmOpen = !m6State.adminMailingSendConfirmOpen;
          renderAdminAnalyticsView();
        });
      }

      const cancelSendBtn = viewEl.querySelector('#atc-btn-cancel-send');
      if (cancelSendBtn) {
        cancelSendBtn.addEventListener('click', () => {
          m6State.adminMailingSendConfirmOpen = false;
          renderAdminAnalyticsView();
        });
      }

      const confirmSendBtn = viewEl.querySelector('#atc-btn-confirm-send');
      if (confirmSendBtn) {
        confirmSendBtn.addEventListener('click', async () => {
          if (!activeDraft || !activeDraft.id || m6State.adminMailingSending) return;
          m6State.adminMailingSending = true;
          confirmSendBtn.disabled = true;
          confirmSendBtn.textContent = he ? 'מתחיל שליחה...' : 'Starting send...';
          try {
            await ensureCsrfTokenForAdmin();
            const sendRes = await apiReq('POST', `/api/v1/admin/mailing/campaigns/${encodeURIComponent(activeDraft.id)}/send`, {
              confirm: true
            });
            if (sendRes && sendRes.campaign) {
              m6State.adminMailingDraft = sendRes.campaign;
            } else if (activeDraft) {
              m6State.adminMailingDraft = Object.assign({}, activeDraft, { status: 'SENDING' });
            }
            m6State.adminMailingSendConfirmOpen = false;
            m6State.adminMailingPollFailures = 0;
            showToast(
              he
                ? 'שליחת הקמפיין יצאה לדרך ברקע — הסטטוס יתעדכן אוטומטית.'
                : 'Campaign dispatch started in background — status will update live.',
              false
            );
            const refreshedOv = await apiReq('GET', '/api/v1/admin/mailing/overview').catch(() => null);
            if (refreshedOv && typeof refreshedOv === 'object') {
              m6State.adminMailingOverview = refreshedOv;
              if (m6State.adminDataCache) m6State.adminDataCache.mailOverview = refreshedOv;
            }
          } catch (sndErr) {
            showToast(
              he
                ? `שליחת הקמפיין נכשלה: ${sndErr.message || 'שגיאת שרת'}`
                : `Campaign send failed: ${sndErr.message || 'Server error'}`,
              true
            );
          } finally {
            m6State.adminMailingSending = false;
            renderAdminAnalyticsView();
          }
        });
      }

      const onboardingQuickToggle = viewEl.querySelector('#atc-toggle-onboarding-quick');
      if (onboardingQuickToggle) {
        onboardingQuickToggle.addEventListener('change', async () => {
          const nextOn = Boolean(onboardingQuickToggle.checked);
          onboardingQuickToggle.disabled = true;
          try {
            await saveAdminSettingsPatch(
              { mailing_onboarding_enabled: nextOn },
              nextOn ? 'סדרת ה-Onboarding הופעלה.' : 'סדרת ה-Onboarding הושהתה.',
              nextOn ? 'Onboarding Drip enabled.' : 'Onboarding Drip paused.'
            );
          } catch (obErr) {
            onboardingQuickToggle.disabled = false;
            onboardingQuickToggle.checked = !nextOn;
            showToast(
              he
                ? `עדכון סטטוס Onboarding נכשל: ${obErr.message || 'שגיאת שרת'}`
                : `Failed to update Onboarding toggle: ${obErr.message || 'Server error'}`,
              true
            );
          }
        });
      }

      const histFilterAllBtn = viewEl.querySelector('#atc-mailing-history-filter-all');
      if (histFilterAllBtn) {
        histFilterAllBtn.addEventListener('click', () => {
          m6State.adminMailingHistoryFilter = 'all';
          renderAdminAnalyticsView();
        });
      }

      const histFilterSentBtn = viewEl.querySelector('#atc-mailing-history-filter-sent');
      if (histFilterSentBtn) {
        histFilterSentBtn.addEventListener('click', () => {
          m6State.adminMailingHistoryFilter = 'sent';
          renderAdminAnalyticsView();
        });
      }

      const refreshHistoryBtn = viewEl.querySelector('#atc-mailing-refresh-history-btn');
      if (refreshHistoryBtn) {
        refreshHistoryBtn.addEventListener('click', async () => {
          refreshHistoryBtn.disabled = true;
          const refreshedOv = await apiReq('GET', '/api/v1/admin/mailing/overview').catch(() => null);
          if (refreshedOv && typeof refreshedOv === 'object') {
            m6State.adminMailingOverview = refreshedOv;
            if (m6State.adminDataCache) m6State.adminDataCache.mailOverview = refreshedOv;
          }
          renderAdminAnalyticsView();
        });
      }

      viewEl.querySelectorAll('[data-delete-draft-id]').forEach((delBtn) => {
        delBtn.addEventListener('click', async () => {
          const cid = delBtn.getAttribute('data-delete-draft-id');
          if (!cid) return;
          delBtn.disabled = true;
          try {
            await ensureCsrfTokenForAdmin();
            await apiReq('DELETE', `/api/v1/admin/mailing/campaigns/${encodeURIComponent(cid)}`);
            if (m6State.adminMailingDraft && m6State.adminMailingDraft.id === cid) {
              m6State.adminMailingDraft = null;
              m6State.adminMailingSendConfirmOpen = false;
            }
            const refreshedOv = await apiReq('GET', '/api/v1/admin/mailing/overview').catch(() => null);
            if (refreshedOv && typeof refreshedOv === 'object') {
              m6State.adminMailingOverview = refreshedOv;
              if (m6State.adminDataCache) m6State.adminDataCache.mailOverview = refreshedOv;
            }
            showToast(he ? 'הטיוטה נמחקה.' : 'Draft deleted.', false);
            renderAdminAnalyticsView();
          } catch (delErr) {
            delBtn.disabled = false;
            showToast(
              he
                ? `מחיקת הטיוטה נכשלה: ${delErr.message || 'שגיאת שרת'}`
                : `Failed to delete draft: ${delErr.message || 'Server error'}`,
              true
            );
          }
        });
      });

      viewEl.querySelectorAll('[data-load-campaign-id]').forEach((loadBtn) => {
        loadBtn.addEventListener('click', async () => {
          const cid = loadBtn.getAttribute('data-load-campaign-id');
          if (!cid) return;
          loadBtn.disabled = true;
          try {
            const detail = await apiReq('GET', `/api/v1/admin/mailing/campaigns/${encodeURIComponent(cid)}`);
            if (detail && detail.campaign) {
              m6State.adminMailingDraft = detail.campaign;
              if (mailingTypeOptions.some(([kType]) => kType === detail.campaign.campaign_type)) {
                m6State.adminMailingType = detail.campaign.campaign_type;
              }
              let meta = detail.campaign.metadata && typeof detail.campaign.metadata === 'object' ? detail.campaign.metadata : null;
              if (!meta && typeof detail.campaign.metadata_json === 'string' && detail.campaign.metadata_json) {
                try {
                  const parsedMeta = JSON.parse(detail.campaign.metadata_json);
                  if (parsedMeta && typeof parsedMeta === 'object') meta = parsedMeta;
                } catch (_mErr) {
                  meta = null;
                }
              }
              meta = meta || {};
              m6State.adminMailingCandidates = Array.isArray(meta.candidates) ? meta.candidates : [];
              m6State.adminMailingOverride = String(meta.override_dest || meta.holiday_code || '').trim();
              m6State.adminMailingSubjectHe = detail.campaign.subject_he || '';
              m6State.adminMailingIntroHe = detail.campaign.intro_he || '';
              m6State.adminMailingSubjectDirty = false;
              m6State.adminMailingIntroDirty = false;
              m6State.adminMailingSendConfirmOpen = false;
              renderAdminAnalyticsView();
            }
          } catch (cErr) {
            loadBtn.disabled = false;
            showToast(
              he
                ? `טעינת הקמפיין נכשלה: ${cErr.message || 'שגיאת שרת'}`
                : `Failed to load campaign: ${cErr.message || 'Server error'}`,
              true
            );
          }
        });
      });

      // Live polling while any broadcast campaign is actively SENDING (tolerates up to 3 transient errors)
      stopAdminMailingPoll();
      const anySending =
        mailRecentCampaigns.some((c) => c && c.status === 'SENDING') ||
        Boolean(activeDraft && activeDraft.status === 'SENDING');
      if (!anySending) {
        m6State.adminMailingPollFailures = 0;
      } else if (m6State.dedicatedView === 'admin_analytics' && (m6State.adminMailingPollFailures || 0) < 3) {
        m6State.adminMailingPollTimer = setTimeout(async () => {
          m6State.adminMailingPollTimer = null;
          if (m6State.dedicatedView !== 'admin_analytics') return;
          const polled = await apiReq('GET', '/api/v1/admin/mailing/overview').catch(() => null);
          if (m6State.dedicatedView !== 'admin_analytics') return;
          if (polled && typeof polled === 'object') {
            m6State.adminMailingPollFailures = 0;
            m6State.adminMailingOverview = polled;
            if (m6State.adminDataCache) m6State.adminDataCache.mailOverview = polled;
            if (m6State.adminMailingDraft && m6State.adminMailingDraft.id && Array.isArray(polled.recent_campaigns)) {
              const updatedDraft = polled.recent_campaigns.find((c) => c && c.id === m6State.adminMailingDraft.id);
              if (updatedDraft) {
                m6State.adminMailingDraft = Object.assign({}, m6State.adminMailingDraft, updatedDraft);
              }
            }
            renderAdminAnalyticsView();
          } else {
            m6State.adminMailingPollFailures = (m6State.adminMailingPollFailures || 0) + 1;
            if (m6State.adminMailingPollFailures < 3) {
              renderAdminAnalyticsView();
            }
          }
        }, 3000);
      }

      const openResetBtn = viewEl.querySelector('#atc-btn-open-reset');
      if (openResetBtn) {
        openResetBtn.addEventListener('click', () => {
          m6State.adminResetPanelOpen = !m6State.adminResetPanelOpen;
          m6State.adminResetConfirmPending = false;
          if (m6State.adminResetPanelOpen && !m6State.adminResetCutoffLocal) {
            m6State.adminResetCutoffLocal = getDefaultLocalDateTimeInput();
          }
          renderAdminAnalyticsView();
        });
      }

      const closeResetBtn = viewEl.querySelector('#atc-reset-close-btn');
      if (closeResetBtn) {
        closeResetBtn.addEventListener('click', () => {
          m6State.adminResetPanelOpen = false;
          m6State.adminResetConfirmPending = false;
          renderAdminAnalyticsView();
        });
      }

      viewEl.querySelectorAll('input[name="atc-reset-mode"]').forEach((radEl) => {
        radEl.addEventListener('change', () => {
          m6State.adminResetMode = radEl.value === 'all' ? 'all' : 'before';
          m6State.adminResetConfirmPending = false;
          renderAdminAnalyticsView();
        });
      });

      const cutoffInputEl = viewEl.querySelector('#atc-reset-cutoff');
      if (cutoffInputEl) {
        cutoffInputEl.addEventListener('input', () => {
          m6State.adminResetCutoffLocal = cutoffInputEl.value;
          if (m6State.adminResetConfirmPending) {
            m6State.adminResetConfirmPending = false;
            renderAdminAnalyticsView();
          }
        });
      }

      const reqResetBtn = viewEl.querySelector('#atc-reset-request-btn');
      if (reqResetBtn) {
        reqResetBtn.addEventListener('click', () => {
          if (m6State.adminResetMode === 'before') {
            const val = cutoffInputEl ? cutoffInputEl.value : m6State.adminResetCutoffLocal;
            m6State.adminResetCutoffLocal = val;
            if (!convertLocalDateTimeToUtcIso(val)) {
              showToast(he ? 'נא לבחור תאריך ושעה תקינים לפני המשך לאישור.' : 'Please select a valid cutoff date and time first.', true);
              return;
            }
          }
          m6State.adminResetConfirmPending = true;
          renderAdminAnalyticsView();
        });
      }

      const cancelResetBtn = viewEl.querySelector('#atc-reset-cancel-btn');
      if (cancelResetBtn) {
        cancelResetBtn.addEventListener('click', () => {
          m6State.adminResetConfirmPending = false;
          renderAdminAnalyticsView();
        });
      }

      const confirmResetBtn = viewEl.querySelector('#atc-reset-confirm-btn');
      if (confirmResetBtn) {
        confirmResetBtn.addEventListener('click', async () => {
          if (m6State.adminResetSubmitting) return;
          const payload = { mode: m6State.adminResetMode };
          if (m6State.adminResetMode === 'before') {
            const beforeIso = convertLocalDateTimeToUtcIso(m6State.adminResetCutoffLocal);
            if (!beforeIso) {
              showToast(he ? 'תאריך הסף אינו תקין.' : 'Invalid cutoff timestamp.', true);
              return;
            }
            payload.before = beforeIso;
          }
          m6State.adminResetSubmitting = true;
          const origConfirmLabel = confirmResetBtn.textContent;
          confirmResetBtn.disabled = true;
          confirmResetBtn.textContent = he ? 'מוחק...' : 'Deleting...';
          if (cancelResetBtn) cancelResetBtn.disabled = true;
          if (reqResetBtn) reqResetBtn.disabled = true;
          try {
            await ensureCsrfTokenForAdmin();
            const res = await apiReq('POST', '/api/v1/admin/analytics/reset', payload);
            const delCnt = Number((res && res.deleted_count) || 0);
            m6State.adminResetSubmitting = false;
            m6State.adminResetConfirmPending = false;
            m6State.adminResetPanelOpen = false;
            m6State.adminDataCache = null;
            resetAdminAiBriefingState({ clearAutoKeys: true });
            showToast(
              he
                ? `נמחקו לצמיתות ${delCnt.toLocaleString()} אירועי אנליטיקס ממסד הנתונים.`
                : `Permanently deleted ${delCnt.toLocaleString()} analytics events.`,
              false
            );
            renderAdminAnalyticsView({ forceFetch: true });
          } catch (resetErr) {
            m6State.adminResetSubmitting = false;
            confirmResetBtn.disabled = false;
            confirmResetBtn.textContent = origConfirmLabel || (he ? 'כן, מחק לצמיתות' : 'Yes, Delete Permanently');
            if (cancelResetBtn) cancelResetBtn.disabled = false;
            if (reqResetBtn) reqResetBtn.disabled = false;
            showToast(
              he
                ? `מחיקת נתוני האנליטיקס נכשלה: ${resetErr.message || 'שגיאת שרת'}`
                : `Analytics reset failed: ${resetErr.message || 'Server error'}`,
              true
            );
          }
        });
      }

      viewEl.querySelectorAll('[data-atc-clear-filter]').forEach((btn) => {
        btn.addEventListener('click', () => {
          m6State.adminCrossFilter = null;
          renderAdminAnalyticsView();
        });
      });

      viewEl.querySelectorAll('tr[data-zr-dest]').forEach((tr) => {
        tr.addEventListener('click', () => {
          const dest = tr.getAttribute('data-zr-dest');
          const holiday = tr.getAttribute('data-zr-hol');
          if (
            m6State.adminCrossFilter &&
            m6State.adminCrossFilter.dest === dest &&
            m6State.adminCrossFilter.holiday === holiday
          ) {
            m6State.adminCrossFilter = null;
          } else {
            m6State.adminCrossFilter = { dest, holiday };
          }
          renderAdminAnalyticsView();
        });
      });
    } catch (err) {
      if (mySeq !== m6State.adminRenderSeq || m6State.dedicatedView !== 'admin_analytics') return;
      stopAdminMailingPoll();
      m6State.adminDataCache = null;
      resetAdminAiBriefingState({ clearAutoKeys: false });
      viewEl.innerHTML = `
        <div class="admin-analytics-shell" id="admin-analytics-error-view">
          <div class="atc-container atc-error-container">
            <section class="atc-panel atc-error-card" role="alert">
              <div class="atc-error-icon" aria-hidden="true">🔒</div>
              <h3 class="atc-error-title">${he ? 'אזור ניהול פרטי' : 'Private Admin Area'}</h3>
              <p class="atc-error-message">${esc(err.status === 403 ? (he ? 'החשבון המחובר אינו מורשה לצפות בנתוני הניהול.' : 'This account is not authorized to view admin analytics.') : (he ? 'טעינת נתוני האנליטיקה נכשלה.' : 'Failed to load analytics.'))}</p>
              <button type="button" class="m6-btn-primary" id="m6-err-back">${he ? 'חזרה למתכנן החופשות' : 'Back to Planner'}</button>
            </section>
          </div>
        </div>
      `;
      const bk = viewEl.querySelector('#m6-err-back');
      if (bk) bk.addEventListener('click', () => navigateToUrl('/'));
    }
  }

  // ------------------------------------------------------------------------
  // 7B. Dedicated Demand Heatmap View (`/?view=demand` & `/?view=heatmap`)
  //     Open to ALL visitors (including guests), zero raw counts, zero PII.
  // ------------------------------------------------------------------------
  const DH_TIER_META = {
    HOT: { slug: 'hot', icon: '🔥', cellGlyph: '🔥', rank: 4, he: 'לוהט', en: 'Hot' },
    HIGH: { slug: 'high', icon: '🟠', cellGlyph: '●', rank: 3, he: 'גבוה', en: 'High' },
    MODERATE: { slug: 'moderate', icon: '🟡', cellGlyph: '●', rank: 2, he: 'בינוני', en: 'Moderate' },
    QUIET: { slug: 'quiet', icon: '🟢', cellGlyph: '●', rank: 1, he: 'רגוע', en: 'Quiet' },
    INSUFFICIENT_DATA: {
      slug: 'insufficient',
      icon: '⚪',
      cellGlyph: '·',
      rank: 0,
      he: 'עדיין אוספים נתונים',
      en: 'Still collecting data'
    }
  };

  const DH_SIGNAL_LABELS = {
    alerts: { he: 'התראות פעילות', en: 'Active alerts' },
    favorites: { he: 'שמירות למועדפים', en: 'Saved trips' },
    booking_clicks: { he: 'מעברים לאל על', en: 'EL AL clicks' },
    searches: { he: 'חיפושים יזומים', en: 'Active searches' }
  };

  function getDhTierMeta(tier) {
    const key = String(tier || 'INSUFFICIENT_DATA').trim().toUpperCase();
    return DH_TIER_META[key] || DH_TIER_META.INSUFFICIENT_DATA;
  }

  function endOfMonthIso(ym) {
    const m = /^(\d{4})-(\d{2})$/.exec(String(ym || '').trim());
    if (!m) return null;
    const y = Number(m[1]);
    const mo = Number(m[2]);
    if (mo < 1 || mo > 12) return null;
    const lastDay = new Date(Date.UTC(y, mo, 0)).getUTCDate();
    return `${m[1]}-${m[2]}-${String(lastDay).padStart(2, '0')}`;
  }

  function resolveHolidayTargetYearForHeatmap(holidayCode, colObj) {
    if (colObj && colObj.target_year && Number.isFinite(Number(colObj.target_year))) {
      return Number(colObj.target_year);
    }
    const norm = String(holidayCode || '').trim().toUpperCase();
    const cat = getHolidayCatalog();
    const hit = cat.find((h) => h && String(h.holiday_code || '').trim().toUpperCase() === norm);
    if (hit && hit.target_year) return Number(hit.target_year);
    const labelStr = String((colObj && (colObj.label_en || colObj.label_he)) || '');
    const ymMatch = /\b(20\d{2})\b/.exec(labelStr);
    if (ymMatch) return Number(ymMatch[1]);
    return Number(getTodayIso().slice(0, 4)) || 2027;
  }

  function normalizeAlertPrefill(raw) {
    const src = raw && typeof raw === 'object' ? raw : {};
    const b = bridge();
    const pax = b && b.getSeatedPassengersSummary ? b.getSeatedPassengersSummary() : { seatedCount: 2 };
    const criteria = b && b.getCurrentSearchCriteria ? b.getCurrentSearchCriteria() : {};

    let rawDests = [];
    if (Array.isArray(src.destination_iatas)) {
      rawDests = src.destination_iatas;
    } else if (src.destination_iata) {
      rawDests = [src.destination_iata];
    }
    const dests = [];
    rawDests.forEach((d) => {
      const norm = normalizeDestCodeForCatalog(d);
      if (norm && !dests.includes(norm)) dests.push(norm);
    });

    const validCabins = ['ECONOMY', 'PREMIUM', 'BUSINESS'];
    let cabins = [];
    if (Array.isArray(src.preferred_cabins) && src.preferred_cabins.length) {
      cabins = src.preferred_cabins
        .map((c) => String(c || '').trim().toUpperCase())
        .filter((c) => validCabins.includes(c));
    } else if (src.cabin_class) {
      const cc = String(src.cabin_class).trim().toUpperCase();
      if (validCabins.includes(cc)) cabins = [cc];
    } else if (
      Array.isArray(criteria.preferredCabins) &&
      criteria.preferredCabins.length > 0 &&
      criteria.preferredCabins.length < 3
    ) {
      cabins = criteria.preferredCabins
        .map((c) => String(c || '').trim().toUpperCase())
        .filter((c) => validCabins.includes(c));
    }
    if (!cabins.length) cabins = ['ECONOMY'];

    const hasWindow = Boolean(src.window_start_date && src.window_end_date);
    const hasHoliday = Boolean(src.holiday_code && String(src.holiday_code).trim());
    const mode =
      src.date_selection_mode === 'SPECIFIC_DATES' || (!src.date_selection_mode && hasWindow && !hasHoliday)
        ? 'SPECIFIC_DATES'
        : 'HOLIDAY_DIRECT_INTENT';

    const out = {
      destination_iatas: dests.slice(0, 5),
      date_selection_mode: mode,
      required_seats: Math.max(1, Math.min(8, Number(src.required_seats || pax.seatedCount || 2))),
      preferred_cabins: cabins,
      match_direction: normalizeAlertMatchDirection(src.match_direction)
    };

    if (mode === 'SPECIFIC_DATES') {
      const today = getTodayIso();
      let ws = String(src.window_start_date || addDaysIso(today, 21)).slice(0, 10);
      let we = String(src.window_end_date || addDaysIso(today, 35)).slice(0, 10);
      if (ws < today) ws = today;
      if (we < ws) we = ws;
      out.window_start_date = ws;
      out.window_end_date = we;
      out.holiday_code = null;
      if (src.min_trip_nights != null) out.min_trip_nights = Math.max(1, Number(src.min_trip_nights));
      if (src.max_trip_nights != null) out.max_trip_nights = Math.max(out.min_trip_nights || 1, Number(src.max_trip_nights));
    } else {
      const holCode = String(src.holiday_code || 'PESACH').trim().toUpperCase();
      out.holiday_code = holCode;
      out.target_year = resolveHolidayTargetYearForHeatmap(holCode, { target_year: src.target_year });
      if (src.min_trip_nights != null) out.min_trip_nights = Math.max(1, Number(src.min_trip_nights));
      if (src.max_trip_nights != null) out.max_trip_nights = Math.max(out.min_trip_nights || 1, Number(src.max_trip_nights));
    }

    if (src.alert_name) out.alert_name = String(src.alert_name);
    if (typeof src.allow_split_cabin === 'boolean') out.allow_split_cabin = src.allow_split_cabin;
    if (typeof src.include_sundor_flights === 'boolean') out.include_sundor_flights = src.include_sundor_flights;
    if (typeof src.avoid_shabbat_and_yom_kippur === 'boolean') {
      out.avoid_shabbat_and_yom_kippur = src.avoid_shabbat_and_yom_kippur;
    }
    return out;
  }

  function openAlertPrefill(rawPrefill) {
    const prefill = normalizeAlertPrefill(rawPrefill);
    const b = bridge();
    const st = b && b.getState ? b.getState() : {};
    const isAuthed = Boolean(st.auth && st.auth.authenticated);
    if (isAuthed) {
      openHunterView({ prefill });
      return;
    }
    lastOverlayOpener = document.activeElement || null;
    const titleResolver = (heNow) => {
      const names = (prefill.destination_iatas || [])
        .map((c) => resolveDestDisplay(c, heNow).name)
        .filter(Boolean);
      if (names.length) {
        const joined = names.join(', ');
        return heNow
          ? `התחברו עם Google כדי להפעיל התראת מושבי בונוס ל${joined}`
          : `Sign in with Google to set a bonus seat alert for ${joined}`;
      }
      return heNow
        ? 'התחברו עם Google כדי להפעיל התראת מושבי בונוס'
        : 'Sign in with Google to set a bonus seat alert';
    };
    openContextualValueSheet('alert', titleResolver, {
      type: 'OPEN_HUNTER_PREFILL',
      payload: { prefill }
    });
  }

  function buildDemandHeatmapUrl(mode, onlyAvailable) {
    const params = new URLSearchParams();
    params.set('view', 'demand');
    if (mode === 'holidays') params.set('mode', 'holidays');
    if (onlyAvailable) params.set('only_available', '1');
    return `/?${params.toString()}`;
  }

  function buildDemandHeatmapApiPath(mode, onlyAvailable) {
    const params = new URLSearchParams();
    params.set('mode', mode === 'holidays' ? 'holidays' : 'months');
    params.set('only_available', onlyAvailable ? '1' : '0');
    if (typeof window !== 'undefined' && window.__FVP_REFERENCE_DATE__) {
      const refCand = String(window.__FVP_REFERENCE_DATE__).trim().slice(0, 10);
      if (/^\d{4}-\d{2}-\d{2}$/.test(refCand)) {
        params.set('as_of', refCand);
      }
    }
    return `/api/v1/demand/heatmap?${params.toString()}`;
  }

  async function fetchDemandHeatmapData() {
    const dh = m6State.demandHeatmap;
    const mySeq = ++dh.fetchSeq;
    dh.loading = true;
    dh.error = null;
    renderDemandHeatmapView();

    try {
      const res = await apiReq('GET', buildDemandHeatmapApiPath(dh.mode, dh.onlyAvailable));
      if (mySeq !== dh.fetchSeq || m6State.dedicatedView !== 'demand_heatmap') return;
      dh.loading = false;
      dh.data = res || { enabled: true, mode: dh.mode, only_available: dh.onlyAvailable, columns: [], rows: [] };
      if (res && res.enabled === false) {
        m6State.demandHeatmapEnabled = false;
        syncDemandHeatmapMenuVisibility();
      }
      const cols = Array.isArray(dh.data.columns) ? dh.data.columns : [];
      const rows = Array.isArray(dh.data.rows) ? dh.data.rows : [];
      const colHasMatchingRow = (colKey) =>
        rows.some((r) => {
          const cell = r && r.cells && r.cells[colKey];
          if (!cell) return false;
          if (dh.onlyAvailable) return Boolean(cell.has_live_seats);
          return Boolean(cell.has_live_seats) || (cell.heat_tier && cell.heat_tier !== 'INSUFFICIENT_DATA');
        });
      const currentColValid = Boolean(
        dh.mobileSelectedCol &&
          cols.some((c) => c && c.key === dh.mobileSelectedCol) &&
          (!dh.onlyAvailable || colHasMatchingRow(dh.mobileSelectedCol))
      );
      if (!currentColValid) {
        const firstActiveCol = cols.find((c) => c && colHasMatchingRow(c.key));
        dh.mobileSelectedCol = (firstActiveCol && firstActiveCol.key) || (cols[0] && cols[0].key) || null;
      }
      if (dh.selectedCell) {
        const validRow = rows.some((r) => r && r.destination_iata === dh.selectedCell.destIata);
        const validCol = cols.some((c) => c && c.key === dh.selectedCell.colKey);
        if (!validRow || !validCol) {
          dh.selectedCell = null;
        }
      }
      renderDemandHeatmapView();
    } catch (err) {
      if (mySeq !== dh.fetchSeq || m6State.dedicatedView !== 'demand_heatmap') return;
      dh.loading = false;
      dh.error = (err && err.message) || (isHe() ? 'טעינת מפת הביקושים נכשלה.' : 'Failed to load demand map.');
      renderDemandHeatmapView();
    }
  }

  function renderDhLegendHtml(he) {
    return `
      <div class="dh-legend" role="note" aria-label="${he ? 'מקרא דרגות ביקוש וזמינות' : 'Demand tiers and availability legend'}">
        <div class="dh-legend-group">
          <span class="dh-legend-chip is-tier-hot"><span aria-hidden="true">🔥</span><span>${he ? 'לוהט' : 'Hot'}</span></span>
          <span class="dh-legend-chip is-tier-high"><span class="dh-dot" aria-hidden="true">🟠</span><span>${he ? 'גבוה' : 'High'}</span></span>
          <span class="dh-legend-chip is-tier-moderate"><span class="dh-dot" aria-hidden="true">🟡</span><span>${he ? 'בינוני' : 'Moderate'}</span></span>
          <span class="dh-legend-chip is-tier-quiet"><span class="dh-dot" aria-hidden="true">🟢</span><span>${he ? 'רגוע' : 'Quiet'}</span></span>
          <span class="dh-legend-chip is-tier-insufficient"><span class="dh-dot" aria-hidden="true">⚪</span><span>${he ? 'עדיין אוספים נתונים' : 'Still collecting data'}</span></span>
        </div>
        <div class="dh-legend-group dh-legend-avail-group">
          <span class="dh-legend-avail is-open"><strong aria-hidden="true">✓</strong><span>${he ? 'יש מושבים' : 'Seats open'}</span></span>
          <span class="dh-legend-avail is-none"><strong aria-hidden="true">—</strong><span>${he ? 'אזל כרגע' : 'Sold out now'}</span></span>
        </div>
      </div>
    `;
  }

  function renderDhActionPanelHtml(data, selectedCell, he) {
    if (!selectedCell || !data) return '';
    const rows = Array.isArray(data.rows) ? data.rows : [];
    const cols = Array.isArray(data.columns) ? data.columns : [];
    const row = rows.find((r) => r && r.destination_iata === selectedCell.destIata);
    const col = cols.find((c) => c && c.key === selectedCell.colKey);
    if (!row || !col) return '';

    const cell = (row.cells && row.cells[col.key]) || {
      heat_tier: 'INSUFFICIENT_DATA',
      heat_score: 0,
      has_live_seats: false,
      available_days_bucket: 'NONE',
      top_signals: []
    };
    const tierMeta = getDhTierMeta(cell.heat_tier);
    const destDisplay = resolveDestDisplay(row.destination_iata, he);
    const cityLabel = he ? (row.city_he || destDisplay.name) : (row.city_en || destDisplay.name);
    const colLabel = he ? (col.label_he || col.key) : (col.label_en || col.key);
    const bucket = String(cell.available_days_bucket || (cell.has_live_seats ? 'FEW' : 'NONE')).toUpperCase();

    let availText = '';
    if (cell.has_live_seats && bucket === 'MANY') {
      availText = he ? '✓ יש מושבי בונוס פנויים (מבחר תאריכים)' : '✓ Bonus seats open (several dates)';
    } else if (cell.has_live_seats) {
      availText = he ? '✓ יש מושבי בונוס פנויים (תאריכים בודדים)' : '✓ Bonus seats open (few dates)';
    } else {
      availText = he ? '— אזל כרגע בסנכרון האחרון' : '— Sold out in latest sync';
    }

    const signals = Array.isArray(cell.top_signals) ? cell.top_signals : [];
    const signalTagsHtml = signals
      .map((sig) => {
        const meta = DH_SIGNAL_LABELS[String(sig || '').trim().toLowerCase()];
        if (!meta) return '';
        return `<span class="dh-signal-tag">${esc(he ? meta.he : meta.en)}</span>`;
      })
      .filter(Boolean)
      .join('');

    let guidanceCopy = '';
    if (cell.heat_tier === 'HOT' || cell.heat_tier === 'HIGH') {
      guidanceCopy = cell.has_live_seats
        ? (he
            ? 'חלון מבוקש במיוחד — מושבים כאן נחטפים מהר בין סנכרונים. כדאי לבדוק מיד או להפעיל התראה.'
            : 'High competition window — seats here go fast between daily syncs. Check right away or set an alert.')
        : (he
            ? 'ביקוש גבוה וכרגע אין מושבים פתוחים — הפעילו התראה כדי לקבל עדכון ברגע שייפתח מושב.'
            : 'High demand with no open seats right now — set an alert to get notified if a seat opens.');
    } else if (cell.has_live_seats) {
      guidanceCopy = he
        ? 'חלון רגוע יחסית עם מושבי בונוס זמינים כרגע — סיכוי טוב יותר למצוא את המושבים פנויים.'
        : 'Calmer window with open bonus seats right now — better odds of finding seats available.';
    } else {
      guidanceCopy = he
        ? 'אין כרגע מושבי בונוס פתוחים לחלון הזה — אפשר לחפש חלונות סמוכים או להפעיל התראה.'
        : 'No bonus seats open for this window right now — search nearby options or set an alert.';
    }

    return `
      <section class="dh-action-panel is-tier-${tierMeta.slug}" id="dh-cell-action-panel" role="region" aria-label="${esc(cityLabel)} · ${esc(colLabel)}">
        <div class="dh-action-panel-head">
          <div class="dh-action-panel-title-wrap">
            <span class="dh-action-dest-icon" aria-hidden="true">${esc(destDisplay.icon)}</span>
            <div class="dh-action-title-text">
              <div class="dh-action-title-line">
                <strong class="dh-action-city">${esc(cityLabel)}</strong>
                <span class="dh-iata-badge m6-num" dir="ltr">${esc(row.destination_iata)}</span>
                <span class="dh-action-sep" aria-hidden="true">·</span>
                <span class="dh-action-period">${esc(colLabel)}</span>
              </div>
              <div class="dh-action-badges">
                <span class="dh-tier-badge is-tier-${tierMeta.slug}">
                  <span aria-hidden="true">${tierMeta.icon}</span>
                  <span>${esc(he ? tierMeta.he : tierMeta.en)}</span>
                </span>
                <span class="dh-avail-pill ${cell.has_live_seats ? 'is-open' : 'is-none'}">${esc(availText)}</span>
                ${signalTagsHtml ? `<span class="dh-signals-inline">${signalTagsHtml}</span>` : ''}
              </div>
            </div>
          </div>
          <button type="button" class="dh-action-close-btn" id="dh-btn-close-panel" aria-label="${he ? 'סגירת פאנל פעולה' : 'Close action panel'}">✕</button>
        </div>
        <p class="dh-action-guidance">${esc(guidanceCopy)}</p>
        <div class="dh-action-buttons">
          <button type="button" class="m6-btn-primary dh-action-btn" id="dh-btn-search-cell" data-dest="${esc(row.destination_iata)}" data-col="${esc(col.key)}">
            ${he ? '✈️ חפש טיסות לחלון זה' : '✈️ Search flights for this window'}
          </button>
          <button type="button" class="m6-btn-secondary dh-action-btn" id="dh-btn-alert-cell" data-dest="${esc(row.destination_iata)}" data-col="${esc(col.key)}">
            ${he ? '🔔 הפעל התראה לחלון זה' : '🔔 Set an alert for this window'}
          </button>
        </div>
      </section>
    `;
  }

  function renderDhDesktopMatrixHtml(data, selectedCell, onlyAvailable, he) {
    const cols = Array.isArray(data.columns) ? data.columns : [];
    const rows = Array.isArray(data.rows) ? data.rows : [];
    if (!rows.length || !cols.length) {
      return `
        <section class="m6-empty-card dh-empty-card">
          <div class="m6-empty-icon" aria-hidden="true">🧭</div>
          <h2 class="m6-empty-title">${
            onlyAvailable
              ? (he ? 'לא נמצאו כרגע יעדים עם מושבי בונוס פנויים' : 'No routes with open bonus seats right now')
              : (he ? 'אין נתונים להצגה כרגע' : 'No data available right now')
          }</h2>
          <p class="m6-empty-body">${
            onlyAvailable
              ? (he ? 'כבו את הסינון כדי לצפות בכל היעדים ולהפעיל התראות על חלונות עתידיים.' : 'Turn off the filter to view all destinations and set alerts for upcoming windows.')
              : (he ? 'חזרו לחיפוש או נסו שוב בעוד רגע.' : 'Return to search or try again shortly.')
          }</p>
          <div class="m6-empty-actions">
            ${
              onlyAvailable
                ? `<button type="button" class="m6-btn-primary" id="dh-btn-clear-avail-filter">${he ? 'הצג את כל היעדים' : 'Show all destinations'}</button>`
                : ''
            }
            <button type="button" class="m6-btn-secondary" id="dh-empty-back-search">${he ? '→ חזרה לחיפוש' : '← Back to search'}</button>
          </div>
        </section>
      `;
    }

    const headCells = cols
      .map((col) => `<th scope="col" class="dh-col-th">${esc(he ? (col.label_he || col.key) : (col.label_en || col.key))}</th>`)
      .join('');

    const bodyRows = rows
      .map((row) => {
        const destDisplay = resolveDestDisplay(row.destination_iata, he);
        const cityLabel = he ? (row.city_he || destDisplay.name) : (row.city_en || destDisplay.name);
        const tds = cols
          .map((col) => {
            const cell = (row.cells && row.cells[col.key]) || {
              heat_tier: 'INSUFFICIENT_DATA',
              heat_score: 0,
              has_live_seats: false,
              available_days_bucket: 'NONE'
            };
            const tierMeta = getDhTierMeta(cell.heat_tier);
            const hasSeats = Boolean(cell.has_live_seats);
            const isSelected = Boolean(
              selectedCell &&
                selectedCell.destIata === row.destination_iata &&
                selectedCell.colKey === col.key
            );
            const isDimmed = onlyAvailable && !hasSeats;
            const colLabel = he ? (col.label_he || col.key) : (col.label_en || col.key);
            const tierText = he ? tierMeta.he : tierMeta.en;
            const availAria = hasSeats
              ? (he ? 'יש מושבים פנויים' : 'Seats open')
              : (he ? 'אזל כרגע' : 'Sold out now');
            const ariaLabel = `${cityLabel} · ${colLabel} · ${tierText} · ${availAria}`;

            return `
              <td class="dh-matrix-td">
                <button
                  type="button"
                  class="dh-cell-btn is-tier-${tierMeta.slug} ${hasSeats ? 'has-seats' : 'no-seats'} ${isSelected ? 'is-selected' : ''} ${isDimmed ? 'is-dimmed' : ''}"
                  data-dest="${esc(row.destination_iata)}"
                  data-col="${esc(col.key)}"
                  aria-pressed="${isSelected ? 'true' : 'false'}"
                  aria-label="${esc(ariaLabel)}"
                  title="${esc(ariaLabel)}"
                >
                  <span class="dh-cell-glyph" aria-hidden="true">${tierMeta.cellGlyph}</span>
                  <span class="dh-cell-avail ${hasSeats ? 'is-open' : 'is-none'}" aria-hidden="true">${hasSeats ? '✓' : '—'}</span>
                </button>
              </td>
            `;
          })
          .join('');

        return `
          <tr class="dh-matrix-row">
            <th scope="row" class="dh-dest-th">
              <div class="dh-dest-cell">
                <span class="dh-dest-icon" aria-hidden="true">${esc(destDisplay.icon)}</span>
                <span class="dh-dest-name">${esc(cityLabel)}</span>
                <span class="dh-dest-iata m6-num" dir="ltr">${esc(row.destination_iata)}</span>
              </div>
            </th>
            ${tds}
          </tr>
        `;
      })
      .join('');

    return `
      <div class="dh-desktop-matrix-wrap">
        <div class="dh-table-scroll">
          <table class="demand-heatmap-table" aria-label="${he ? 'מטריצת מפת ביקושים' : 'Demand heatmap matrix'}">
            <thead>
              <tr>
                <th scope="col" class="dh-corner-th">${he ? 'יעד' : 'Destination'}</th>
                ${headCells}
              </tr>
            </thead>
            <tbody>
              ${bodyRows}
            </tbody>
          </table>
        </div>
      </div>
    `;
  }

  function renderDhMobileViewHtml(data, selectedCell, mobileSelectedCol, onlyAvailable, he) {
    const cols = Array.isArray(data.columns) ? data.columns : [];
    const rows = Array.isArray(data.rows) ? data.rows : [];
    if (!cols.length || !rows.length) {
      return '';
    }

    const activeCol = cols.find((c) => c && c.key === mobileSelectedCol) || cols[0];
    const activeKey = activeCol.key;
    const hasSufficientData = Boolean(data.has_sufficient_data);

    const pillsHtml = cols
      .map((col) => {
        const isActive = col.key === activeKey;
        const colHasSeats = rows.some((r) => Boolean(r && r.cells && r.cells[col.key] && r.cells[col.key].has_live_seats));
        const label = he ? (col.label_he || col.key) : (col.label_en || col.key);
        return `
          <button
            type="button"
            role="tab"
            aria-selected="${isActive ? 'true' : 'false'}"
            class="dh-mobile-col-pill ${isActive ? 'is-active' : ''}"
            data-dh-mobile-col="${esc(col.key)}"
          >
            <span>${esc(label)}</span>
            ${colHasSeats ? '<span class="dh-pill-seat-dot" aria-hidden="true">✓</span>' : ''}
          </button>
        `;
      })
      .join('');

    const mappedRows = rows
      .map((row) => {
        const cell = (row.cells && row.cells[activeKey]) || {
          heat_tier: 'INSUFFICIENT_DATA',
          heat_score: 0,
          has_live_seats: false,
          available_days_bucket: 'NONE',
          top_signals: []
        };
        return { row, cell, tierMeta: getDhTierMeta(cell.heat_tier) };
      })
      .filter((item) => (!onlyAvailable ? true : Boolean(item.cell.has_live_seats)));

    mappedRows.sort((a, b) => {
      if (hasSufficientData) {
        if (b.tierMeta.rank !== a.tierMeta.rank) return b.tierMeta.rank - a.tierMeta.rank;
        const scoreDiff = Number(b.cell.heat_score || 0) - Number(a.cell.heat_score || 0);
        if (scoreDiff !== 0) return scoreDiff;
      }
      if (Boolean(b.cell.has_live_seats) !== Boolean(a.cell.has_live_seats)) {
        return b.cell.has_live_seats ? 1 : -1;
      }
      const aName = he ? (a.row.city_he || a.row.destination_iata) : (a.row.city_en || a.row.destination_iata);
      const bName = he ? (b.row.city_he || b.row.destination_iata) : (b.row.city_en || b.row.destination_iata);
      return String(aName).localeCompare(String(bName), he ? 'he' : 'en');
    });

    const cardsHtml = mappedRows.length
      ? mappedRows
          .map(({ row, cell, tierMeta }) => {
            const destDisplay = resolveDestDisplay(row.destination_iata, he);
            const cityLabel = he ? (row.city_he || destDisplay.name) : (row.city_en || destDisplay.name);
            const hasSeats = Boolean(cell.has_live_seats);
            const isSelected = Boolean(
              selectedCell &&
                selectedCell.destIata === row.destination_iata &&
                selectedCell.colKey === activeKey
            );
            const availLabel = hasSeats
              ? (he ? '✓ יש מושבים' : '✓ Seats open')
              : (he ? '— אזל כרגע' : '— Sold out now');

            return `
              <button
                type="button"
                class="dh-mobile-dest-card dh-cell-btn is-tier-${tierMeta.slug} ${hasSeats ? 'has-seats' : 'no-seats'} ${isSelected ? 'is-selected' : ''}"
                data-dest="${esc(row.destination_iata)}"
                data-col="${esc(activeKey)}"
                aria-pressed="${isSelected ? 'true' : 'false'}"
              >
                <div class="dh-mobile-card-start">
                  <span class="dh-dest-icon" aria-hidden="true">${esc(destDisplay.icon)}</span>
                  <div class="dh-mobile-card-names">
                    <span class="dh-mobile-city">${esc(cityLabel)}</span>
                    <span class="dh-dest-iata m6-num" dir="ltr">${esc(row.destination_iata)}</span>
                  </div>
                </div>
                <div class="dh-mobile-card-end">
                  <span class="dh-tier-badge is-tier-${tierMeta.slug}">
                    <span aria-hidden="true">${tierMeta.icon}</span>
                    <span>${esc(he ? tierMeta.he : tierMeta.en)}</span>
                  </span>
                  <span class="dh-mobile-avail ${hasSeats ? 'is-open' : 'is-none'}">${esc(availLabel)}</span>
                </div>
              </button>
            `;
          })
          .join('')
      : `
        <div class="dh-mobile-empty-col">
          <p>${
            he
              ? 'אין כרגע יעדים עם מושבי בונוס פנויים בתקופה זו.'
              : 'No destinations with open bonus seats for this period right now.'
          }</p>
          ${
            onlyAvailable
              ? `<button type="button" class="m6-btn-secondary" id="dh-mobile-clear-avail-filter">${he ? 'הצג את כל היעדים' : 'Show all destinations'}</button>`
              : ''
          }
        </div>
      `;

    return `
      <div class="dh-mobile-view">
        <div class="dh-mobile-col-strip" role="tablist" aria-label="${he ? 'בחירת תקופה' : 'Choose period'}">
          ${pillsHtml}
        </div>
        <div class="dh-mobile-dest-list">
          ${cardsHtml}
        </div>
      </div>
    `;
  }

  function renderDemandHeatmapView() {
    const viewEl = document.getElementById('m6-dedicated-view');
    if (!viewEl) return;
    const he = isHe();
    const dh = m6State.demandHeatmap;

    document.body.classList.add('m6-dedicated-active');
    viewEl.removeAttribute('hidden');
    syncNavActiveStates();

    let contentHtml = '';
    if (dh.loading && !dh.data) {
      contentHtml = `
        <section class="dh-loading-card" role="status" aria-live="polite">
          <div class="dh-loading-spinner" aria-hidden="true"></div>
          <p>${he ? 'טוען את מפת הביקושים והזמינות...' : 'Loading demand map and live availability...'}</p>
        </section>
      `;
    } else if (dh.error) {
      contentHtml = `
        <section class="m6-empty-card dh-empty-card" role="alert">
          <div class="m6-empty-icon" aria-hidden="true">⚠️</div>
          <h2 class="m6-empty-title">${he ? 'לא הצלחנו לטעון את מפת הביקושים' : 'Could not load demand map'}</h2>
          <p class="m6-empty-body">${esc(dh.error)}</p>
          <div class="m6-empty-actions">
            <button type="button" class="m6-btn-primary" id="dh-btn-retry">${he ? 'נסו שוב' : 'Try again'}</button>
            <button type="button" class="m6-btn-secondary" id="dh-empty-back-search">${he ? '→ חזרה לחיפוש' : '← Back to search'}</button>
          </div>
        </section>
      `;
    } else if (dh.data && dh.data.enabled === false) {
      contentHtml = `
        <section class="m6-empty-card dh-empty-card">
          <div class="m6-empty-icon" aria-hidden="true">🗺️</div>
          <h2 class="m6-empty-title">${he ? 'מפת הביקושים אינה פעילה כרגע' : 'Demand map is currently turned off'}</h2>
          <p class="m6-empty-body">${he ? 'אפשר להמשיך לחפש טיסות בונוס ולהפעיל התראות כרגיל.' : 'You can continue searching bonus flights and setting alerts as usual.'}</p>
          <div class="m6-empty-actions">
            <button type="button" class="m6-btn-primary" id="dh-empty-back-search">${he ? '→ חזרה לחיפוש' : '← Back to search'}</button>
          </div>
        </section>
      `;
    } else if (dh.data) {
      const coldStartBannerHtml =
        dh.data.has_sufficient_data === false
          ? `
            <div class="dh-cold-start-banner" id="dh-cold-start-banner" role="status">
              <span class="dh-cold-start-icon" aria-hidden="true">🌱</span>
              <p class="dh-cold-start-text">${
                he
                  ? 'המפה נבנית עכשיו מנתוני הקהילה — ככל שיותר מטיילים מחפשים ומפעילים התראות, כך דרגות הביקוש מתחדדות. בינתיים סימנו את כל היעדים עם מושבי בונוס פנויים כרגע (✓) — לחצו על כל תא כדי לחפש או להפעיל התראה.'
                  : 'The map is currently being built from community activity — as more travelers search and set alerts, demand tiers fill in. Meanwhile, every route with open bonus seats right now is marked (✓) — click any cell to search or set an alert.'
              }</p>
            </div>
          `
          : '';

      const actionPanelHtml = renderDhActionPanelHtml(dh.data, dh.selectedCell, he);
      const desktopMatrixHtml = renderDhDesktopMatrixHtml(dh.data, dh.selectedCell, dh.onlyAvailable, he);
      const mobileViewHtml = renderDhMobileViewHtml(dh.data, dh.selectedCell, dh.mobileSelectedCol, dh.onlyAvailable, he);

      contentHtml = `
        ${renderDhLegendHtml(he)}
        ${coldStartBannerHtml}
        ${actionPanelHtml}
        <div class="dh-data-stage ${dh.loading ? 'is-refreshing' : ''}">
          ${desktopMatrixHtml}
          ${mobileViewHtml}
        </div>
      `;
    }

    viewEl.innerHTML = `
      <div class="m6-workspace-shell dh-shell" id="demand-heatmap-view" data-dh-mode="${esc(dh.mode)}">
        <header class="m6-workspace-topbar dh-topbar">
          <div class="m6-workspace-topbar-start dh-topbar-start">
            <button type="button" class="m6-btn-back-search" id="m6-btn-back-to-search">
              <span class="m6-back-arrow" aria-hidden="true">${he ? '→' : '←'}</span>
              <span class="m6-back-icon" aria-hidden="true">🔍</span>
              <span>${he ? 'חזרה לחיפוש' : 'Back to search'}</span>
            </button>
            <div class="dh-heading-group">
              <h1 class="dh-page-title">🔥 ${he ? 'מפת ביקושים' : 'Demand map'}</h1>
              <p class="dh-page-subtitle">${
                he
                  ? 'אילו יעדים ותקופות נחטפים מהר בקהילה — ואיפה יש חלונות רגועים עם מושבי בונוס פנויים כרגע'
                  : 'See which routes and periods go fast — and where calmer windows have open bonus seats right now'
              }</p>
            </div>
          </div>
        </header>

        <div class="dh-controls-bar">
          <div class="dh-mode-tabs" id="dh-mode-tabs" role="tablist" aria-label="${he ? 'תצוגת ציר זמן' : 'Timeline mode'}">
            <button
              type="button"
              role="tab"
              aria-selected="${dh.mode === 'months' ? 'true' : 'false'}"
              class="dh-mode-tab ${dh.mode === 'months' ? 'is-active' : ''}"
              data-dh-mode="months"
            >
              <span aria-hidden="true">📅</span>
              <span>${he ? 'לפי חודשים' : 'By month'}</span>
            </button>
            <button
              type="button"
              role="tab"
              aria-selected="${dh.mode === 'holidays' ? 'true' : 'false'}"
              class="dh-mode-tab ${dh.mode === 'holidays' ? 'is-active' : ''}"
              data-dh-mode="holidays"
            >
              <span aria-hidden="true">🎉</span>
              <span>${he ? 'לפי חגים' : 'By holiday'}</span>
            </button>
          </div>
          <label class="dh-only-avail-toggle" for="dh-only-available">
            <input type="checkbox" id="dh-only-available" ${dh.onlyAvailable ? 'checked' : ''} />
            <span>${he ? 'רק עם מושבים פנויים כרגע' : 'Only with open seats now'}</span>
          </label>
        </div>

        ${contentHtml}
      </div>
    `;

    bindDemandHeatmapEvents(viewEl);

    const activeMobilePill = viewEl.querySelector('.dh-mobile-col-strip .dh-mobile-col-pill.is-active');
    if (activeMobilePill && activeMobilePill.offsetParent !== null && typeof activeMobilePill.scrollIntoView === 'function') {
      const scrollPillIntoView = () => {
        if (!activeMobilePill.isConnected || activeMobilePill.offsetParent === null) return;
        try {
          activeMobilePill.scrollIntoView({ inline: 'center', block: 'nearest', behavior: 'instant' });
        } catch (_e) {
          try {
            activeMobilePill.scrollIntoView({ inline: 'center', block: 'nearest' });
          } catch (_e2) {
            // ignore
          }
        }
      };
      if (typeof window.requestAnimationFrame === 'function') {
        window.requestAnimationFrame(scrollPillIntoView);
      } else {
        scrollPillIntoView();
      }
    }
  }

  function bindDemandHeatmapEvents(viewEl) {
    const dh = m6State.demandHeatmap;
    const b = bridge();

    const backBtn = viewEl.querySelector('#m6-btn-back-to-search');
    if (backBtn) backBtn.addEventListener('click', () => closeDedicatedWorkspace());
    const emptyBack = viewEl.querySelector('#dh-empty-back-search');
    if (emptyBack) emptyBack.addEventListener('click', () => closeDedicatedWorkspace());

    const retryBtn = viewEl.querySelector('#dh-btn-retry');
    if (retryBtn) retryBtn.addEventListener('click', () => fetchDemandHeatmapData());

    const clearAvailBtns = viewEl.querySelectorAll('#dh-btn-clear-avail-filter, #dh-mobile-clear-avail-filter');
    clearAvailBtns.forEach((btn) => {
      btn.addEventListener('click', () => {
        dh.onlyAvailable = false;
        dh.selectedCell = null;
        try {
          window.history.replaceState(null, '', buildDemandHeatmapUrl(dh.mode, false));
        } catch (_e) {
          // ignore
        }
        fetchDemandHeatmapData();
      });
    });

    viewEl.querySelectorAll('#dh-mode-tabs [data-dh-mode]').forEach((tabBtn) => {
      tabBtn.addEventListener('click', () => {
        const nextMode = tabBtn.getAttribute('data-dh-mode') === 'holidays' ? 'holidays' : 'months';
        if (nextMode === dh.mode && dh.data) return;
        dh.mode = nextMode;
        dh.selectedCell = null;
        dh.mobileSelectedCol = null;
        try {
          window.history.replaceState(null, '', buildDemandHeatmapUrl(dh.mode, dh.onlyAvailable));
        } catch (_e) {
          // ignore
        }
        fetchDemandHeatmapData();
      });
    });

    const onlyAvailEl = viewEl.querySelector('#dh-only-available');
    if (onlyAvailEl) {
      onlyAvailEl.addEventListener('change', () => {
        dh.onlyAvailable = Boolean(onlyAvailEl.checked);
        dh.selectedCell = null;
        try {
          window.history.replaceState(null, '', buildDemandHeatmapUrl(dh.mode, dh.onlyAvailable));
        } catch (_e) {
          // ignore
        }
        fetchDemandHeatmapData();
      });
    }

    viewEl.querySelectorAll('[data-dh-mobile-col]').forEach((pillBtn) => {
      pillBtn.addEventListener('click', () => {
        const nextCol = pillBtn.getAttribute('data-dh-mobile-col');
        if (!nextCol || nextCol === dh.mobileSelectedCol) return;
        dh.mobileSelectedCol = nextCol;
        dh.selectedCell = null;
        renderDemandHeatmapView();
      });
    });

    viewEl.querySelectorAll('.dh-cell-btn[data-dest][data-col]').forEach((cellBtn) => {
      cellBtn.addEventListener('click', () => {
        const destIata = String(cellBtn.getAttribute('data-dest') || '').trim().toUpperCase();
        const colKey = String(cellBtn.getAttribute('data-col') || '').trim();
        if (!destIata || !colKey) return;
        dh.selectedCell = { destIata, colKey };
        renderDemandHeatmapView();
        const panel = document.getElementById('dh-cell-action-panel');
        if (panel && typeof panel.scrollIntoView === 'function') {
          panel.scrollIntoView({ block: 'nearest', behavior: 'smooth' });
        }
      });
    });

    const closePanelBtn = viewEl.querySelector('#dh-btn-close-panel');
    if (closePanelBtn) {
      closePanelBtn.addEventListener('click', () => {
        dh.selectedCell = null;
        renderDemandHeatmapView();
      });
    }

    const searchCellBtn = viewEl.querySelector('#dh-btn-search-cell');
    if (searchCellBtn) {
      searchCellBtn.addEventListener('click', () => {
        const destIata = String(searchCellBtn.getAttribute('data-dest') || '').trim().toUpperCase();
        const colKey = String(searchCellBtn.getAttribute('data-col') || '').trim();
        if (!destIata || !colKey) return;
        if (dh.mode === 'holidays') {
          if (b && typeof b.runHolidaySearch === 'function') {
            b.runHolidaySearch(destIata, colKey);
          } else if (b && typeof b.applySearchFromHuntOrMatch === 'function') {
            b.applySearchFromHuntOrMatch({
              destination_iatas: [normalizeDestCodeForCatalog(destIata) || destIata],
              date_selection_mode: 'HOLIDAY_DIRECT_INTENT',
              holiday_code: colKey
            });
          } else {
            closeDedicatedWorkspace();
          }
        } else {
          if (b && typeof b.runFlexibleMonthSearch === 'function') {
            b.runFlexibleMonthSearch(destIata, colKey);
          } else if (b && typeof b.applySearchFromHuntOrMatch === 'function') {
            const today = getTodayIso();
            const monthStart = `${colKey}-01`;
            const winStart = monthStart < today ? today : monthStart;
            const winEnd = endOfMonthIso(colKey) || addDaysIso(winStart, 28);
            b.applySearchFromHuntOrMatch({
              destination_iatas: [normalizeDestCodeForCatalog(destIata) || destIata],
              date_selection_mode: 'SPECIFIC_DATES',
              departure_date: winStart,
              return_date: winEnd > winStart ? winEnd : addDaysIso(winStart, 1),
              min_trip_nights: 6,
              max_trip_nights: 8
            });
          } else {
            closeDedicatedWorkspace();
          }
        }
      });
    }

    const alertCellBtn = viewEl.querySelector('#dh-btn-alert-cell');
    if (alertCellBtn) {
      alertCellBtn.addEventListener('click', () => {
        const destIata = String(alertCellBtn.getAttribute('data-dest') || '').trim().toUpperCase();
        const colKey = String(alertCellBtn.getAttribute('data-col') || '').trim();
        if (!destIata || !colKey) return;
        if (dh.mode === 'holidays') {
          const cols = (dh.data && Array.isArray(dh.data.columns)) ? dh.data.columns : [];
          const colObj = cols.find((c) => c && c.key === colKey);
          openAlertPrefill({
            destination_iatas: [destIata],
            date_selection_mode: 'HOLIDAY_DIRECT_INTENT',
            holiday_code: colKey,
            target_year: resolveHolidayTargetYearForHeatmap(colKey, colObj)
          });
        } else {
          const today = getTodayIso();
          const monthStart = `${colKey}-01`;
          const rawEnd = endOfMonthIso(colKey) || addDaysIso(today, 35);
          const winStart = monthStart < today ? today : monthStart;
          const winEnd = rawEnd < winStart ? winStart : rawEnd;
          openAlertPrefill({
            destination_iatas: [destIata],
            date_selection_mode: 'SPECIFIC_DATES',
            window_start_date: winStart,
            window_end_date: winEnd,
            min_trip_nights: 4,
            max_trip_nights: 10
          });
        }
      });
    }
  }

  function openDemandHeatmapView(opts) {
    closeOverlay();
    const options = opts && typeof opts === 'object' ? opts : {};
    const dh = m6State.demandHeatmap;
    const nextMode =
      options.mode === 'holidays'
        ? 'holidays'
        : options.mode === 'months'
          ? 'months'
          : dh.mode || 'months';
    const nextOnlyAvail =
      typeof options.onlyAvailable === 'boolean'
        ? options.onlyAvailable
        : Boolean(dh.onlyAvailable);
    dh.mode = nextMode;
    dh.onlyAvailable = nextOnlyAvail;
    dh.selectedCell = null;
    dh.mobileSelectedCol = null;
    navigateToUrl(buildDemandHeatmapUrl(nextMode, nextOnlyAvail));
  }

  // ------------------------------------------------------------------------
  // 8. SPA Routing (`pathname + search`, `popstate`, Workspace Entry Points)
  // ------------------------------------------------------------------------
  function hideDedicatedView() {
    hideAtcTooltipImmediate();
    document.body.classList.remove('m6-dedicated-active');
    const viewEl = document.getElementById('m6-dedicated-view');
    if (viewEl) {
      viewEl.setAttribute('hidden', '');
      viewEl.innerHTML = '';
    }
    if (m6State.dedicatedView === 'admin_analytics') {
      stopAdminMailingPoll();
      m6State.adminMailingPollFailures = 0;
      m6State.adminDataCache = null;
      resetAdminAiBriefingState({ clearAutoKeys: true });
    }
    m6State.dedicatedView = null;
    m6State.confirmDeleteAlertId = null;
    m6State.huntDestDropdownOpen = false;
    m6State.demandHeatmap.selectedCell = null;
    syncNavActiveStates();
    const b = bridge();
    if (b && typeof b.syncMobileTabUi === 'function') {
      b.syncMobileTabUi();
    }
  }

  function routeFromLocation() {
    const p = (window.location.pathname || '/').replace(/\/+$/, '') || '/';
    if (p === '/admin/analytics') {
      m6State.dedicatedView = 'admin_analytics';
      renderAdminAnalyticsView({ forceFetch: true });
      return true;
    }
    if (m6State.dedicatedView === 'admin_analytics') {
      hideAtcTooltipImmediate();
      stopAdminMailingPoll();
      m6State.adminMailingPollFailures = 0;
      m6State.adminDataCache = null;
      resetAdminAiBriefingState({ clearAutoKeys: true });
    }
    const params = new URLSearchParams(window.location.search || '');
    const view = String(params.get('view') || '').toLowerCase();
    if (view === 'favorites') {
      m6State.dedicatedView = 'favorites';
      m6State.lastWorkspaceTab = 'favorites';
      renderWorkspaceView();
      refreshFavoritesOnly();
      return true;
    }
    if (view === 'hunter') {
      m6State.dedicatedView = 'hunter';
      m6State.lastWorkspaceTab = 'hunter';
      const deepAlertId = params.get('alert_id');
      if (deepAlertId) m6State.highlightAlertId = deepAlertId;
      const srcParam = String(params.get('src') || '').trim().toLowerCase();
      if (srcParam === 'email' || srcParam === 'email_footer') {
        const aidNorm = String(deepAlertId || '').trim();
        saveAlertAttributionContext(aidNorm, srcParam);
        const dedupeKey = aidNorm || '__generic__';
        if (!hasSentAlertOpenedInSession(dedupeKey)) {
          markAlertOpenedInSession(dedupeKey);
          sendBeaconEvent('alert_opened', {
            metadata: {
              alert_id: aidNorm,
              src: srcParam
            }
          });
        }
        try {
          const cleanParams = new URLSearchParams(window.location.search || '');
          cleanParams.delete('src');
          const cleanQs = cleanParams.toString();
          const cleanUrl =
            (window.location.pathname || '/') +
            (cleanQs ? `?${cleanQs}` : '') +
            (window.location.hash || '');
          if (window.history && typeof window.history.replaceState === 'function') {
            window.history.replaceState(null, '', cleanUrl);
          }
        } catch (_replaceErr) {
          // Ignore replaceState restrictions
        }
      }
      renderWorkspaceView();
      refreshAlertsOnly();
      return true;
    }
    if (view === 'demand' || view === 'heatmap') {
      m6State.dedicatedView = 'demand_heatmap';
      const modeParam = String(params.get('mode') || '').trim().toLowerCase();
      m6State.demandHeatmap.mode = modeParam === 'holidays' ? 'holidays' : 'months';
      const availParam = String(params.get('only_available') || '').trim().toLowerCase();
      m6State.demandHeatmap.onlyAvailable = availParam === '1' || availParam === 'true';
      m6State.demandHeatmap.selectedCell = null;
      renderDemandHeatmapView();
      fetchDemandHeatmapData();
      return true;
    }
    hideDedicatedView();
    return false;
  }

  function navigateToUrl(targetUrl) {
    try {
      const currentFull = (window.location.pathname || '/') + (window.location.search || '');
      if (currentFull !== targetUrl) {
        window.history.pushState(null, '', targetUrl);
      }
    } catch (_e) {
      // ignore
    }
    closeOverlay();
    routeFromLocation();
  }

  function openFavoritesView() {
    closeOverlay();
    m6State.lastWorkspaceTab = 'favorites';
    navigateToUrl('/?view=favorites');
  }

  function openHunterView(opts) {
    closeOverlay();
    m6State.lastWorkspaceTab = 'hunter';
    const options = opts && typeof opts === 'object' ? opts : {};
    m6State.huntFormDismissed = false;
    if (options.prefill) {
      m6State.editingAlertId = null;
      m6State.huntFormDraft = buildDefaultHuntDraft(options.prefill);
      m6State.huntFormOpen = true;
      m6State.huntFormError = null;
      m6State.huntFormErrorField = null;
    }
    if (options.highlightAlertId) {
      m6State.highlightAlertId = options.highlightAlertId;
    }
    const target = options.highlightAlertId
      ? `/?view=hunter&alert_id=${encodeURIComponent(options.highlightAlertId)}`
      : '/?view=hunter';
    navigateToUrl(target);
  }

  function closeDedicatedWorkspace() {
    if (!m6State.dedicatedView) return;
    navigateToUrl('/');
  }

  function handleBrandReturnToSearch() {
    closeOverlay();
    const b = bridge();
    if (b && typeof b.closeAllOverlaysForHome === 'function') {
      b.closeAllOverlaysForHome();
    } else {
      const calEl = document.getElementById('zone-calendar');
      const calCloseBtn = document.getElementById('btn-close-calendar');
      if (calEl && calEl.classList.contains('is-calendar-open') && calCloseBtn) {
        calCloseBtn.click();
      }
    }
    if (m6State.dedicatedView) {
      closeDedicatedWorkspace();
    }
    window.scrollTo({ top: 0, behavior: 'smooth' });
  }

  function bindGlobalUi() {
    bindAtcTooltipGlobalsOnce();
    document.addEventListener('click', (ev) => {
      const target = ev.target;
      if (!target || typeof target.closest !== 'function') return;

      if (target.closest('#header-brand')) {
        ev.preventDefault();
        handleBrandReturnToSearch();
        return;
      }

      if (target.closest('[data-m6-close="1"]')) {
        closeOverlay();
        return;
      }

      const favBtn = target.closest('.btn-save-favorite');
      if (favBtn) {
        ev.preventDefault();
        ev.stopPropagation();
        const b = bridge();
        let prop = null;
        if (b && typeof b.resolveProposalFromTrigger === 'function') {
          prop = b.resolveProposalFromTrigger(favBtn);
        } else {
          const st = b && b.getState ? b.getState() : null;
          const idx = Number(favBtn.getAttribute('data-proposal-idx'));
          prop = st && Array.isArray(st.visibleRenderableProposals) ? st.visibleRenderableProposals[idx] : null;
        }
        handleFavoriteButtonClick(prop, favBtn);
        return;
      }

      const owAlertBtn = target.closest('[data-oneway-alert-trigger="true"]');
      if (owAlertBtn) {
        ev.preventDefault();
        ev.stopPropagation();
        const b = bridge();
        let prop = null;
        if (b && typeof b.resolveProposalFromTrigger === 'function') {
          prop = b.resolveProposalFromTrigger(owAlertBtn);
        }
        if (!prop) {
          const favWrap = owAlertBtn.closest('.m6-fav-card-wrap');
          const favId = favWrap ? favWrap.getAttribute('data-fav-id') : null;
          if (favId) {
            const hit = m6State.favorites.find((f) => f && f.id === favId);
            if (hit && hit.live_proposal) prop = hit.live_proposal;
          }
        }
        if (!prop) {
          const st = b && b.getState ? b.getState() : null;
          const cardEl = owAlertBtn.closest('.proposal-card');
          const rawIdx =
            owAlertBtn.getAttribute('data-proposal-idx') ??
            (cardEl ? cardEl.getAttribute('data-proposal-idx') : null);
          const idx = rawIdx !== null && rawIdx !== '' ? Number(rawIdx) : -1;
          if (Number.isInteger(idx) && idx >= 0 && st && Array.isArray(st.visibleRenderableProposals)) {
            prop = st.visibleRenderableProposals[idx] || null;
          }
        }
        if (prop) {
          const missingDirection = owAlertBtn.getAttribute('data-missing-direction') || null;
          const fromFavorite = Boolean(owAlertBtn.closest('.m6-fav-card-wrap')) || m6State.dedicatedView === 'favorites';
          const stNow = b && b.getState ? b.getState() : {};
          const isAuthedNow = Boolean(stNow.auth && stNow.auth.authenticated);
          if (isAuthedNow) {
            createOneWayAlertInOneClick(prop, owAlertBtn, {
              missingDirection,
              fromFavorite
            });
          } else {
            recordOpenProposalBeacon(prop, 'oneway_alert');
            const { ctx, payload } = buildOneWayAlertPayload(prop, {
              missingDirection,
              fromFavorite,
              notifyEmail: true
            });
            lastOverlayOpener = owAlertBtn;
            openContextualValueSheet('alert', buildOneWayGuestTitleResolver(ctx, payload), {
              type: 'CREATE_ALERT',
              payload
            });
          }
        }
        return;
      }

      if (target.closest('#btn-open-favorites')) {
        ev.preventDefault();
        const b = bridge();
        if (b && typeof b.closeAllOverlaysForHome === 'function') {
          b.closeAllOverlaysForHome();
        } else {
          const calEl = document.getElementById('zone-calendar');
          const calCloseBtn = document.getElementById('btn-close-calendar');
          if (calEl && calEl.classList.contains('is-calendar-open') && calCloseBtn) {
            calCloseBtn.click();
          }
          if (b && typeof b.setAuthPopoverOpen === 'function') {
            b.setAuthPopoverOpen(false, { restoreFocus: false });
          }
        }
        openFavoritesView();
        return;
      }

      if (target.closest('#btn-open-hunter') || target.closest('#btn-menu-alerts') || target.closest('#btn-mobile-more-alerts')) {
        ev.preventDefault();
        const b = bridge();
        if (b && typeof b.closeAllOverlaysForHome === 'function') {
          b.closeAllOverlaysForHome();
        } else {
          const calEl = document.getElementById('zone-calendar');
          const calCloseBtn = document.getElementById('btn-close-calendar');
          if (calEl && calEl.classList.contains('is-calendar-open') && calCloseBtn) {
            calCloseBtn.click();
          }
          if (b && typeof b.setAuthPopoverOpen === 'function') {
            b.setAuthPopoverOpen(false, { restoreFocus: false });
          }
          if (b && typeof b.setDesktopMenuOpen === 'function') {
            b.setDesktopMenuOpen(false);
          }
        }
        openHunterView();
        return;
      }

      if (target.closest('#btn-menu-demand-heatmap') || target.closest('#btn-mobile-more-demand-heatmap')) {
        ev.preventDefault();
        const b = bridge();
        if (b && typeof b.closeAllOverlaysForHome === 'function') {
          b.closeAllOverlaysForHome();
        } else {
          if (b && typeof b.setDesktopMenuOpen === 'function') {
            b.setDesktopMenuOpen(false);
          }
          if (b && typeof b.setMobileMoreOpen === 'function') {
            b.setMobileMoreOpen(false);
          }
        }
        openDemandHeatmapView();
        return;
      }

      if (target.closest('#btn-mobile-dock-saved')) {
        ev.preventDefault();
        const b = bridge();
        if (b && typeof b.closeAllOverlaysForHome === 'function') {
          b.closeAllOverlaysForHome();
        }
        openFavoritesView();
        return;
      }

      if (target.closest('#btn-mobile-dock-dossier')) {
        ev.preventDefault();
        const calEl = document.getElementById('zone-calendar');
        const calCloseBtn = document.getElementById('btn-close-calendar');
        if (calEl && calEl.classList.contains('is-calendar-open') && calCloseBtn) {
          calCloseBtn.click();
        }
        if (Number(m6State.alertsMeta.totalUnseenMatches || 0) > 0) {
          openHunterView();
        } else if (m6State.lastWorkspaceTab === 'hunter') {
          openHunterView();
        } else {
          openFavoritesView();
        }
        return;
      }

      if (
        target.closest('#btn-open-admin-analytics') ||
        target.closest('#btn-menu-admin') ||
        target.closest('#btn-mobile-more-admin') ||
        target.closest('#auth-admin-sync-mini')
      ) {
        ev.preventDefault();
        const b = bridge();
        if (b && typeof b.closeAllOverlaysForHome === 'function') {
          b.closeAllOverlaysForHome();
        }
        navigateToUrl('/admin/analytics');
        return;
      }
    });

    document.addEventListener('keydown', (ev) => {
      if (
        (ev.key === 'Enter' || ev.key === ' ' || ev.key === 'Spacebar') &&
        ev.target &&
        typeof ev.target.closest === 'function' &&
        ev.target.closest('#auth-admin-sync-mini')
      ) {
        ev.preventDefault();
        const b = bridge();
        if (b && typeof b.closeAllOverlaysForHome === 'function') {
          b.closeAllOverlaysForHome();
        }
        navigateToUrl('/admin/analytics');
        return;
      }
      if (
        (ev.key === 'Enter' || ev.key === ' ' || ev.key === 'Spacebar') &&
        ev.target &&
        typeof ev.target.closest === 'function' &&
        ev.target.closest('#header-brand')
      ) {
        ev.preventDefault();
        handleBrandReturnToSearch();
        return;
      }
      if (ev.key === 'Escape') {
        if (atcTooltipEl && atcTooltipEl.classList.contains('is-open')) {
          hideAtcTooltipImmediate();
          return;
        }
        const ov = document.getElementById('m6-overlay-root');
        if (ov && ov.innerHTML) {
          closeOverlay();
          return;
        }
        if (m6State.dedicatedView === 'demand_heatmap' && m6State.demandHeatmap.selectedCell) {
          m6State.demandHeatmap.selectedCell = null;
          renderDemandHeatmapView();
          return;
        }
        if (m6State.huntDestDropdownOpen) {
          const viewEl = document.getElementById('m6-dedicated-view');
          if (viewEl && m6State.dedicatedView === 'hunter') {
            collectFormDraftFromDom(viewEl);
          }
          m6State.huntDestDropdownOpen = false;
          if (m6State.dedicatedView === 'hunter') renderWorkspaceView();
        }
      }
    });

    window.addEventListener('popstate', () => {
      routeFromLocation();
    });
  }

  window.FVP_M6 = {
    onAuthLoaded(sessionData) {
      syncDemandHeatmapFeatureFlag(sessionData);
      refreshAccountShortlistAndAlerts();
      resumePendingOAuthIntentIfAny();
    },
    onNotificationsChanged(enabled) {
      m6State.alertsMeta.notificationsEnabled = Boolean(enabled);
      if (m6State.dedicatedView === 'hunter') {
        renderWorkspaceView();
      }
    },
    onProposalsRendered() {
      syncProposalFavoriteButtons();
      injectZeroBonusRadarCard();
      injectSearchHunterStrip();
    },
    onLocaleChanged() {
      updateNavBadges();
      syncProposalFavoriteButtons();
      if (m6State.dedicatedView === 'favorites' || m6State.dedicatedView === 'hunter') {
        renderWorkspaceView();
      } else if (m6State.dedicatedView === 'demand_heatmap') {
        renderDemandHeatmapView();
      } else if (m6State.dedicatedView === 'admin_analytics') {
        renderAdminAnalyticsView();
      }
      if (activeOneWayModalCtx && document.getElementById('m6-oneway-alert-modal')) {
        openOneWayAlertModal(
          activeOneWayModalCtx.proposal,
          Object.assign({}, activeOneWayModalCtx.options, { _draftState: activeOneWayModalCtx.modalState })
        );
      } else if (activeValueSheetCtx && document.getElementById('m6-value-sheet-modal')) {
        openContextualValueSheet(
          activeValueSheetCtx.kind,
          activeValueSheetCtx.titleOrResolver,
          activeValueSheetCtx.pendingAction
        );
      } else if (activeAlertConsentCtx && document.getElementById('m6-alert-consent-modal')) {
        openAlertConsentModal(
          activeAlertConsentCtx.alertPayload,
          activeAlertConsentCtx.onDone
        );
      }
    },
    onOpenProposal: recordOpenProposalBeacon,
    onOutboundBookingClick: recordOutboundBookingBeacon,
    openFavoritesView,
    openHunterView,
    openDemandHeatmapView,
    openAlertPrefill,
    openOneWayAlertModal,
    closeDedicatedWorkspace,
    closeOverlay,
    showToast,
    navigateToPath: navigateToUrl,
    sendBeaconEvent,
    isDeviceAnalyticsIgnored,
    setDeviceAnalyticsIgnored,
    triggerPageVisitCheck,
    getActiveUtmContext,
    clearHunterSearchAttribution
  };

  document.addEventListener('DOMContentLoaded', () => {
    captureUtmFromLocation();
    bindGlobalUi();
    routeFromLocation();
    scheduleOrganicPageVisit();
  });
})();
