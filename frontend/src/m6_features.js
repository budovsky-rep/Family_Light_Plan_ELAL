/* ==========================================================================
   M6 Frontend Features Module (`breezyflights`)
   Covers:
     - First-Party Beacons (`open_proposal`, `outbound_booking_click`, `insights_viewed`, `sw_cache`)
     - Surface 1: Owner-Only Private Admin Analytics Console (`/admin/analytics`)
     - Surface 2: Unified Dossier Drawer (`♥ מועדפים` + Compare Matrix + Partner `/share/<token>`
       + Email Summary + Lossless `fvp_pending_oauth_intent_v2` Continuity + `🎯 צייד בונוס`
       + 0-Bonus-Seat Radar Ticket inside `.awaiting-flights-scrim`)
     - Surface 3: User-Facing Data Insights (`/insights` + Quiet Inline Search Micro-Signal)
   Zero third-party scripts, zero analytics cookies, strict Hebrew RTL & BiDi isolation.
   ========================================================================== */
(function () {
  'use strict';

  const INTENT_KEY = 'fvp_pending_oauth_intent_v2';
  const INTENT_TTL_MS = 10 * 60 * 1000;

  const m6State = {
    favorites: [],
    activeShareLinks: [],
    alerts: [],
    notificationsEnabled: false,
    notificationEmail: '',
    selectedCompareIds: new Set(),
    drawerOpen: false,
    drawerTab: 'favorites', // 'favorites' | 'alerts'
    dedicatedView: null, // null | 'admin_analytics' | 'insights' | 'share'
    adminRange: '30d',
    adminCrossFilter: null,
    insightsRegion: 'ALL',
    insightsSelectedMonth: null,
    sentOpenProposalKeys: new Set(),
    microSignalReqSeq: 0,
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

  function showToast(msg, isError) {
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

  async function apiReq(method, path, body) {
    const b = bridge();
    if (b && b.apiSend && method !== 'GET') {
      return b.apiSend(method, path, body);
    }
    if (b && b.apiGet && method === 'GET') {
      return b.apiGet(path);
    }
    const st = b && b.getState ? b.getState() : null;
    const headers = { Accept: 'application/json' };
    if (method !== 'GET') headers['Content-Type'] = 'application/json';
    if (st && st.auth && st.auth.csrfToken && method !== 'GET') {
      headers['X-CSRF-Token'] = st.auth.csrfToken;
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
      parsed = { detail: text };
    }
    if (!resp.ok) {
      const err = new Error(parsed.message_he || parsed.detail || parsed.error || `HTTP ${resp.status}`);
      err.status = resp.status;
      err.payload = parsed;
      throw err;
    }
    return parsed;
  }

  // ------------------------------------------------------------------------
  // 1. First-Party Beacons (`POST /api/v1/analytics/events`)
  // ------------------------------------------------------------------------
  function sendBeaconEvent(eventType, data) {
    try {
      const payload = Object.assign(
        {
          event_type: eventType,
          locale: isHe() ? 'he' : 'en',
          viewport_bucket: viewportBucket()
        },
        data || {}
      );
      const bodyStr = JSON.stringify(payload);
      if (navigator.sendBeacon) {
        const blob = new Blob([bodyStr], { type: 'application/json' });
        if (navigator.sendBeacon('/api/v1/analytics/events', blob)) return;
      }
      fetch('/api/v1/analytics/events', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: bodyStr,
        keepalive: true,
        credentials: 'same-origin'
      }).catch(() => {});
    } catch (_e) {
      // Telemetry must never disrupt user flows
    }
  }

  function recordOpenProposalBeacon(proposal, trigger) {
    if (!proposal) return;
    const pid = String(proposal.id || '');
    const key = `${pid}:${trigger}`;
    if (m6State.sentOpenProposalKeys.has(key)) return;
    m6State.sentOpenProposalKeys.add(key);
    const it = proposal.itinerary || {};
    sendBeaconEvent('open_proposal', {
      proposal_id: pid || undefined,
      destination_iata: it.destination_iata || undefined,
      travel_month: it.departure_date ? String(it.departure_date).slice(0, 7) : undefined,
      holiday_code: Array.isArray(proposal.associated_holiday_codes) && proposal.associated_holiday_codes[0]
        ? String(proposal.associated_holiday_codes[0])
        : undefined,
      metadata: { trigger: String(trigger || 'expand') }
    });
  }

  function recordOutboundBookingBeacon(proposal, target, variant) {
    const it = (proposal && proposal.itinerary) || {};
    sendBeaconEvent('outbound_booking_click', {
      proposal_id: proposal && proposal.id ? String(proposal.id) : undefined,
      destination_iata: it.destination_iata || undefined,
      travel_month: it.departure_date ? String(it.departure_date).slice(0, 7) : undefined,
      holiday_code:
        proposal && Array.isArray(proposal.associated_holiday_codes) && proposal.associated_holiday_codes[0]
          ? String(proposal.associated_holiday_codes[0])
          : undefined,
      outbound_target: target || 'ELAL_BOOKING',
      metadata: {
        cta_variant: String(variant || 'full_party'),
        bonus_coverage: String(it.bonus_direction_coverage || 'NONE')
      }
    });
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
      directHolidayCode: (holSel && holSel.value) || 'PESACH',
      directTargetYear: holOpt && holOpt.dataset && holOpt.dataset.year ? Number(holOpt.dataset.year) : null,
      depDate: (document.getElementById('input-dep-date') || {}).value || null,
      retDate: (document.getElementById('input-ret-date') || {}).value || null,
      flexDays: Number((document.getElementById('input-flex-days') || {}).value || 2),
      destinations: b && b.getSelectedDestinationCodes ? b.getSelectedDestinationCodes() : ['ANYWHERE'],
      minNights: Number((document.getElementById('input-min-nights') || {}).value || 4),
      maxNights: Number((document.getElementById('input-max-nights') || {}).value || 7),
      bridgeDays: Number((document.getElementById('input-bridge-days') || {}).value || 3)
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
          ? 'התחברות Gmail טרם הוגדרה בשרת זה.'
          : 'Gmail OAuth is not configured on this server yet.',
        true
      );
      return;
    }
    savePendingOAuthIntent(pendingAction);
    const lang = isHe() ? 'he' : 'en';
    const loginUrl = `/api/v1/auth/google/login?lang=${encodeURIComponent(lang)}&return_to=${encodeURIComponent('/?resume_intent=1')}`;
    window.location.assign(loginUrl);
  }

  function restoreSearchStateDom(searchState) {
    if (!searchState || typeof searchState !== 'object') return;
    const b = bridge();
    if (searchState.dateSelectionMode && b && b.setDateMode) {
      b.setDateMode(searchState.dateSelectionMode);
    }
    const setVal = (id, v) => {
      const el = document.getElementById(id);
      if (el && v != null && v !== '') el.value = String(v);
    };
    setVal('input-dep-date', searchState.depDate);
    setVal('input-ret-date', searchState.retDate);
    setVal('input-flex-days', searchState.flexDays);
    setVal('input-min-nights', searchState.minNights);
    setVal('input-max-nights', searchState.maxNights);
    setVal('input-bridge-days', searchState.bridgeDays);
    if (searchState.directHolidayCode) {
      setVal('select-direct-holiday', searchState.directHolidayCode);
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

    // If user cancelled OAuth (returned as guest), restore guest search state & keep draft!
    if (!isAuthed) {
      restoreSearchStateDom(env.search_state);
      return;
    }

    // Authenticated: decoupled restore (search_state + pending_action ALWAYS execute for new & returning users!)
    sessionStorage.removeItem(INTENT_KEY);
    cleanResumeQueryParam();
    restoreSearchStateDom(env.search_state);

    const act = env.pending_action;
    if (!act || !act.type) return;

    try {
      if (act.type === 'SAVE_FAVORITE' && act.payload && act.payload.proposal_snapshot) {
        const saved = await apiReq('POST', '/api/v1/favorites', act.payload);
        await refreshAccountShortlistAndAlerts(false);
        const city = isHe() ? saved.destination_city_he : saved.destination_city_en;
        showToast(
          isHe()
            ? `התחברת בהצלחה — החופשה ל${city} נשמרה למועדפים`
            : `Signed in — ${city} vacation saved to your shortlist`
        );
      } else if (act.type === 'CREATE_ALERT' && act.payload) {
        if (st.notificationsOptIn || act.payload.enable_notifications) {
          await apiReq('POST', '/api/v1/alerts', act.payload);
          await refreshAccountShortlistAndAlerts(false);
          showToast(
            isHe()
              ? `התחברת בהצלחה — התראת בונוס הופעלה לכתובת ${st.auth.user.email}`
              : `Signed in — bonus-seat alert enabled for ${st.auth.user.email}`
          );
        } else {
          openAlertConsentModal(act.payload);
        }
      } else if (act.type === 'OPEN_SHARE' || act.type === 'EMAIL_SUMMARY') {
        openDossierDrawer('favorites');
      }
    } catch (err) {
      if (err && err.payload && err.payload.error_code === 'notifications_opt_in_required') {
        openAlertConsentModal(act.payload);
      } else {
        showToast(err.message || (isHe() ? 'שגיאה בהשלמת הפעולה' : 'Could not complete action'), true);
      }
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

  // ------------------------------------------------------------------------
  // 3. Favorites & Alerts Data Sync + Badges
  // ------------------------------------------------------------------------
  async function refreshAccountShortlistAndAlerts(recheck) {
    const b = bridge();
    const st = b && b.getState ? b.getState() : null;
    if (!st || !st.auth || !st.auth.authenticated) {
      m6State.favorites = [];
      m6State.activeShareLinks = [];
      m6State.alerts = [];
      m6State.loadedForUserId = null;
      updateNavBadges();
      return;
    }
    try {
      const [favData, alData] = await Promise.all([
        apiReq('GET', `/api/v1/favorites?recheck=${recheck ? '1' : '0'}`),
        apiReq('GET', '/api/v1/alerts')
      ]);
      m6State.favorites = favData.items || [];
      m6State.activeShareLinks = favData.active_share_links || [];
      m6State.alerts = alData.alerts || [];
      m6State.notificationsEnabled = Boolean(alData.notifications_enabled);
      m6State.notificationEmail = alData.notification_email || (st.auth.user && st.auth.user.email) || '';
      m6State.loadedForUserId = st.auth.user ? st.auth.user.id : 'authed';
      updateNavBadges();
      syncProposalFavoriteButtons();
      if (m6State.drawerOpen) renderDossierDrawer();
    } catch (_e) {
      // Non-fatal
    }
  }

  function updateNavBadges() {
    const total = m6State.favorites.length + m6State.alerts.filter((a) => a.status === 'ACTIVE').length;
    const badge = document.getElementById('m6-nav-dossier-badge');
    if (badge) {
      badge.textContent = String(total);
      if (total > 0) badge.removeAttribute('hidden');
      else badge.setAttribute('hidden', '');
    }
    const mobBadge = document.getElementById('m6-mobile-dossier-badge');
    if (mobBadge) {
      mobBadge.textContent = String(total);
      if (total > 0) mobBadge.removeAttribute('hidden');
      else mobBadge.setAttribute('hidden', '');
    }
  }

  function isProposalSaved(proposal) {
    if (!proposal || !m6State.favorites.length) return null;
    const it = proposal.itinerary || {};
    const pid = String(proposal.id || '');
    return (
      m6State.favorites.find(
        (f) =>
          (pid && f.source_proposal_id === pid) ||
          (f.destination_iata === it.destination_iata &&
            f.departure_date === it.departure_date &&
            f.return_date === it.return_date)
      ) || null
    );
  }

  function syncProposalFavoriteButtons() {
    const b = bridge();
    const st = b && b.getState ? b.getState() : null;
    if (!st || !Array.isArray(st.visibleRenderableProposals)) return;
    document.querySelectorAll('.btn-save-favorite[data-proposal-idx]').forEach((btn) => {
      const idx = Number(btn.getAttribute('data-proposal-idx'));
      const prop = st.visibleRenderableProposals[idx];
      const saved = isProposalSaved(prop);
      btn.classList.toggle('is-saved', Boolean(saved));
      const iconEl = btn.querySelector('.btn-save-favorite-icon');
      const lblEl = btn.querySelector('.btn-save-favorite-label');
      if (iconEl) iconEl.textContent = saved ? '♥' : '♡';
      if (lblEl) lblEl.textContent = saved ? (isHe() ? 'שמור' : 'Saved') : isHe() ? 'שמירה' : 'Save';
    });
  }

  // ------------------------------------------------------------------------
  // 4. Contextual Value Sheet (Lossless Guest -> Gmail Handoff)
  // ------------------------------------------------------------------------
  function closeOverlay() {
    const root = document.getElementById('m6-overlay-root');
    if (root) root.innerHTML = '';
    m6State.drawerOpen = false;
  }

  function openContextualValueSheet(kind, titleText, pendingAction) {
    const root = document.getElementById('m6-overlay-root');
    if (!root) return;
    const he = isHe();
    const promiseText = he
      ? 'כל נתוני החיפוש, הרכב הנוסעים וההצעה שבחרת יישמרו אוטומטית וימתינו לך מיד עם החזרה.'
      : 'Your search filters, travelers, and chosen trip will be preserved automatically and ready when you return.';
    const ctaText = he ? 'המשך עם Gmail לשמירה' : 'Continue with Gmail to Save';
    const cancelText = he ? 'המשך כאורח' : 'Continue as Guest';

    root.innerHTML = `
      <div class="m6-backdrop" data-m6-close="1"></div>
      <div class="m6-modal" role="dialog" aria-modal="true" aria-label="${esc(titleText)}">
        <div class="m6-drawer-header">
          <strong>${kind === 'alert' ? '🎯' : '♥'} ${esc(titleText)}</strong>
          <button type="button" class="m6-drawer-close" data-m6-close="1" aria-label="${he ? 'סגירה' : 'Close'}">✕</button>
        </div>
        <div style="padding:1.2rem 1.25rem;display:flex;flex-direction:column;gap:0.9rem;">
          <p style="margin:0;font-size:0.95rem;line-height:1.55;">${esc(promiseText)}</p>
          <div style="display:flex;flex-wrap:wrap;gap:0.6rem;justify-content:flex-end;">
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
    const city = isHe() ? it.destination_city_he || it.destination_iata : it.destination_city || it.destination_iata;

    if (!st.auth || !st.auth.authenticated) {
      const title = isHe()
        ? `שמירת החופשה ל${city} (${it.departure_date || ''}–${it.return_date || ''}) בחשבון ה-Gmail שלך`
        : `Save your ${city} trip (${it.departure_date || ''}–${it.return_date || ''}) to Gmail`;
      openContextualValueSheet('favorite', title, {
        type: 'SAVE_FAVORITE',
        payload: {
          proposal_snapshot: proposal,
          user_note: '',
          source_proposal_id: proposal.id || null
        }
      });
      return;
    }

    const existing = isProposalSaved(proposal);
    try {
      if (existing) {
        await apiReq('DELETE', `/api/v1/favorites/${encodeURIComponent(existing.id)}`);
        await refreshAccountShortlistAndAlerts(false);
        showToast(isHe() ? `החופשה ל${city} הוסרה מהמועדפים` : `Removed ${city} from shortlist`);
      } else {
        await apiReq('POST', '/api/v1/favorites', {
          proposal_snapshot: proposal,
          user_note: '',
          source_proposal_id: proposal.id || null
        });
        await refreshAccountShortlistAndAlerts(false);
        showToast(isHe() ? `♥ החופשה ל${city} נשמרה למועדפים` : `♥ Saved ${city} to shortlist`);
      }
    } catch (err) {
      showToast(err.message || (isHe() ? 'שגיאה בשמירת המועדף' : 'Could not save favorite'), true);
    }
  }

  // ------------------------------------------------------------------------
  // 5. 0-Bonus-Seat Radar Ticket (Inside `.awaiting-flights-scrim`)
  // ------------------------------------------------------------------------
  function injectZeroBonusRadarCard() {
    const b = bridge();
    const st = b && b.getState ? b.getState() : null;
    const sug = st && st.zeroBonusAlertSuggestion;
    const scrim = document.querySelector('.awaiting-flights-scrim');
    if (!scrim || !sug || !sug.should_prompt) return;
    if (scrim.querySelector('.m6-radar-ticket')) return;

    const he = isHe();
    const isAuthed = Boolean(st.auth && st.auth.authenticated);
    const userEmail = isAuthed && st.auth.user ? st.auth.user.email : '';
    const destsText = (sug.destination_iatas && sug.destination_iatas.length ? sug.destination_iatas.join(', ') : 'ROM, ATH');
    const div = document.createElement('div');
    div.className = 'm6-radar-ticket';
    div.id = 'm6-zero-bonus-radar-card';
    div.innerHTML = `
      <h4 class="m6-radar-title">🎯 ${he ? 'צייד כרטיסי בונוס — קבלו מייל ברגע שמושבים ייפתחו' : 'Bonus-Seat Hunter — Get Emailed When Seats Open'}</h4>
      <div style="font-size:0.86rem;">
        ${he ? 'מעקב אוטומטי עבור:' : 'Watchlist:'}
        <strong class="m6-num" dir="ltr">${esc(destsText)}</strong> ·
        <span class="m6-num" dir="ltr">${esc(sug.window_start_date)} → ${esc(sug.window_end_date)}</span>
      </div>
      <div class="m6-radar-controls">
        <label style="font-size:0.82rem;">
          ${he ? 'יעד (קוד IATA):' : 'Destination:'}
          <input type="text" id="m6-radar-dests" dir="ltr" value="${esc(sug.destination_iatas && sug.destination_iatas.length ? sug.destination_iatas.join(',') : 'ROM')}" style="width:110px;min-height:34px;padding:0.25rem 0.45rem;border-radius:8px;border:1px solid var(--m6-brass-border);" />
        </label>
        <label style="font-size:0.82rem;">
          ${he ? 'מושבים:' : 'Seats:'}
          <input type="number" id="m6-radar-seats" min="1" max="8" value="${esc(sug.required_seats || 2)}" style="width:62px;" />
        </label>
        <label style="font-size:0.82rem;">
          ${he ? 'מחלקה:' : 'Cabin:'}
          <select id="m6-radar-cabin">
            <option value="ECONOMY">${he ? 'תיירים' : 'Economy'}</option>
            <option value="PREMIUM">${he ? 'פרימיום' : 'Premium'}</option>
            <option value="BUSINESS">${he ? 'עסקים' : 'Business'}</option>
          </select>
        </label>
        <label style="font-size:0.82rem;display:inline-flex;align-items:center;gap:4px;">
          <input type="checkbox" id="m6-radar-split" checked />
          <span>${he ? 'שילוב מחלקות' : 'Split cabin'}</span>
        </label>
      </div>
      ${
        isAuthed
          ? `<label style="display:flex;align-items:center;gap:6px;margin-top:0.65rem;font-size:0.82rem;cursor:pointer;">
               <input type="checkbox" id="m6-radar-optin" ${st.notificationsOptIn ? 'checked' : ''} />
               <span>${he ? 'אישור קבלת התראות למייל המאומת' : 'Allow alert emails to verified Gmail'} <strong class="m6-num" dir="ltr">${esc(userEmail)}</strong></span>
             </label>`
          : ''
      }
      <div style="display:flex;flex-wrap:wrap;align-items:center;justify-content:space-between;gap:0.6rem;margin-top:0.75rem;">
        <span style="font-size:0.78rem;color:#78350F;">ℹ️ ${esc(sug.two_plus_cap_notice_he || '')}</span>
        <button type="button" class="m6-btn-primary" id="m6-btn-activate-radar">🔔 ${he ? 'הפעלת התראה' : 'Enable Alert'}</button>
      </div>
    `;
    scrim.appendChild(div);

    const btn = div.querySelector('#m6-btn-activate-radar');
    if (btn) {
      btn.addEventListener('click', async () => {
        const rawD = String((div.querySelector('#m6-radar-dests') || {}).value || 'ROM')
          .split(',')
          .map((s) => s.trim().toUpperCase())
          .filter(Boolean)
          .slice(0, 5);
        const seatsVal = Math.max(1, Math.min(8, Number((div.querySelector('#m6-radar-seats') || {}).value || 2)));
        const cabVal = (div.querySelector('#m6-radar-cabin') || {}).value || 'ECONOMY';
        const splitVal = Boolean((div.querySelector('#m6-radar-split') || {}).checked);
        const optInEl = div.querySelector('#m6-radar-optin');
        const payload = {
          origin_iata: sug.origin_iata || 'TLV',
          destination_iatas: rawD.length ? rawD : ['ROM'],
          date_selection_mode: sug.date_selection_mode || 'HOLIDAY_DIRECT_INTENT',
          holiday_code: sug.holiday_code,
          target_year: sug.target_year,
          window_start_date: sug.window_start_date,
          window_end_date: sug.window_end_date,
          min_trip_nights: sug.min_trip_nights || 4,
          max_trip_nights: sug.max_trip_nights || 10,
          required_seats: seatsVal,
          preferred_cabins: [cabVal],
          allow_split_cabin: splitVal,
          include_sundor_flights: sug.include_sundor_flights !== false,
          created_from_zero_bonus: true,
          enable_notifications: optInEl ? Boolean(optInEl.checked) : false
        };

        if (!isAuthed) {
          const tHe = `הפעלת צייד כרטיסי בונוס אל ${payload.destination_iatas.join(', ')} (${seatsVal} מושבים)`;
          const tEn = `Enable Bonus-Seat Hunter for ${payload.destination_iatas.join(', ')} (${seatsVal} seats)`;
          openContextualValueSheet('alert', he ? tHe : tEn, { type: 'CREATE_ALERT', payload });
          return;
        }
        try {
          await apiReq('POST', '/api/v1/alerts', payload);
          if (st) st.notificationsOptIn = true;
          const mainOptIn = document.getElementById('input-notifications-opt-in');
          if (mainOptIn) mainOptIn.checked = true;
          await refreshAccountShortlistAndAlerts(false);
          showToast(he ? `🔔 התראת בונוס הופעלה אל ${userEmail}` : `🔔 Alert enabled for ${userEmail}`);
        } catch (err) {
          if (err && err.payload && err.payload.error_code === 'notifications_opt_in_required') {
            if (optInEl) optInEl.focus();
            showToast(err.payload.message_he || err.message, true);
          } else {
            showToast(err.message || (he ? 'שגיאה ביצירת התראה' : 'Failed to create alert'), true);
          }
        }
      });
    }
  }

  function openAlertConsentModal(alertPayload) {
    const root = document.getElementById('m6-overlay-root');
    if (!root) return;
    const he = isHe();
    const b = bridge();
    const st = b && b.getState ? b.getState() : {};
    const email = (st.auth && st.auth.user && st.auth.user.email) || '';
    root.innerHTML = `
      <div class="m6-backdrop" data-m6-close="1"></div>
      <div class="m6-modal" role="dialog" aria-modal="true">
        <div class="m6-drawer-header">
          <strong>🔔 ${he ? 'אישור קבלת התראות מייל' : 'Confirm Email Alert Opt-In'}</strong>
          <button type="button" class="m6-drawer-close" data-m6-close="1">✕</button>
        </div>
        <div style="padding:1.2rem;display:flex;flex-direction:column;gap:0.9rem;">
          <label style="display:flex;align-items:center;gap:8px;font-size:0.92rem;cursor:pointer;">
            <input type="checkbox" id="m6-consent-checkbox" checked />
            <span>${he ? 'אני מאשר/ת לקבל התראות מושבי בונוס למייל המאומת' : 'I opt in to receive bonus-seat alert emails at'} <strong class="m6-num" dir="ltr">${esc(email)}</strong></span>
          </label>
          <div style="display:flex;justify-content:flex-end;gap:0.5rem;">
            <button type="button" class="m6-btn-secondary" data-m6-close="1">${he ? 'ביטול' : 'Cancel'}</button>
            <button type="button" class="m6-btn-primary" id="m6-consent-submit">${he ? 'אישור והפעלת התראה' : 'Confirm & Enable'}</button>
          </div>
        </div>
      </div>
    `;
    const subBtn = document.getElementById('m6-consent-submit');
    if (subBtn) {
      subBtn.addEventListener('click', async () => {
        const checked = Boolean((document.getElementById('m6-consent-checkbox') || {}).checked);
        try {
          await apiReq('POST', '/api/v1/alerts', Object.assign({}, alertPayload, { enable_notifications: checked }));
          if (st) st.notificationsOptIn = true;
          const mainOptIn = document.getElementById('input-notifications-opt-in');
          if (mainOptIn) mainOptIn.checked = true;
          closeOverlay();
          await refreshAccountShortlistAndAlerts(false);
          showToast(he ? '🔔 ההתראה הופעלה בהצלחה!' : '🔔 Alert enabled!');
        } catch (err) {
          showToast(err.message || 'Error', true);
        }
      });
    }
  }

  // ------------------------------------------------------------------------
  // 6. Unified Dossier Drawer (`♥ מועדפים` + `🎯 צייד בונוס`) & Compare Matrix
  // ------------------------------------------------------------------------
  async function openDossierDrawer(tab) {
    m6State.drawerTab = tab || 'favorites';
    m6State.drawerOpen = true;
    renderDossierDrawer();
    const b = bridge();
    const st = b && b.getState ? b.getState() : null;
    if (st && st.auth && st.auth.authenticated) {
      await refreshAccountShortlistAndAlerts(tab !== 'alerts');
    }
  }

  function renderDossierDrawer() {
    const root = document.getElementById('m6-overlay-root');
    if (!root) return;
    const he = isHe();
    const b = bridge();
    const st = b && b.getState ? b.getState() : {};
    const isAuthed = Boolean(st.auth && st.auth.authenticated);
    const activeAlertsCnt = m6State.alerts.filter((a) => a.status === 'ACTIVE').length;

    let bodyHtml = '';
    let toolbarHtml = '';

    if (!isAuthed) {
      bodyHtml = `
        <div class="m6-voucher-card" style="text-align:center;align-items:center;padding:1.6rem 1.1rem;">
          <div style="font-size:2rem;">${m6State.drawerTab === 'alerts' ? '🎯' : '♥'}</div>
          <strong>${he ? 'התחברו עם Gmail לשמירת מועדפים והתראות בונוס' : 'Sign in with Gmail to save favorites & alerts'}</strong>
          <p style="margin:0;font-size:0.86rem;color:#475569;">${he ? 'שמרו חופשות להשוואה, שתפו קישור לבן/בת הזוג וקבלו מייל ברגע שנפתחים מושבי בונוס.' : 'Shortlist trips, share a link with your partner, and get notified when award seats open.'}</p>
          <button type="button" class="m6-btn-primary" id="m6-drawer-signin-btn">${he ? 'התחברות עם Gmail' : 'Sign in with Gmail'}</button>
        </div>
      `;
    } else if (m6State.drawerTab === 'favorites') {
      const selCnt = m6State.selectedCompareIds.size;
      toolbarHtml = `
        <div class="m6-drawer-toolbar">
          <button type="button" class="m6-btn-primary" id="m6-btn-open-compare" ${selCnt < 2 ? 'disabled style="opacity:0.55;"' : ''}>⚖️ ${he ? `השוואה (${selCnt})` : `Compare (${selCnt})`}</button>
          <button type="button" class="m6-btn-secondary" id="m6-btn-share-partner" ${m6State.favorites.length === 0 ? 'disabled' : ''}>🔗 ${he ? 'שיתוף לבן/בת זוג' : 'Share Link'}</button>
          <button type="button" class="m6-btn-secondary" id="m6-btn-email-shortlist" ${m6State.favorites.length === 0 ? 'disabled' : ''}>✉️ ${he ? 'סיכום למייל' : 'Email Summary'}</button>
        </div>
      `;
      if (!m6State.favorites.length) {
        bodyHtml = `
          <div class="m6-voucher-card" style="border-style:dashed;text-align:center;align-items:center;padding:1.5rem 1rem;">
            <strong>${he ? 'עדיין לא שמרת חופשות להשוואה.' : 'No saved vacations yet.'}</strong>
            <p style="margin:0;font-size:0.85rem;color:#475569;">${he ? 'לחצו על ♡ שמירה בכל הצעת חופשה כדי לשמור, להוסיף הערה ולהשוות מול בן/בת הזוג.' : 'Click ♡ Save on any vacation card to bookmark, add a note, and compare.'}</p>
            <button type="button" class="m6-btn-secondary" data-m6-close="1">${he ? 'חזרה לתוצאות החיפוש' : 'Back to Search'}</button>
          </div>
        `;
      } else {
        const availLbl = (code) =>
          he
            ? { AVAILABLE: '● זמין', LOW_SEATS: '⚠️ נותר 1', SOLD_OUT: 'אזל', DATE_PASSED: 'חלף', UNKNOWN: 'לא נבדק' }[code] || code
            : { AVAILABLE: '● Available', LOW_SEATS: '⚠️ Low seats', SOLD_OUT: 'Sold out', DATE_PASSED: 'Passed', UNKNOWN: 'Unknown' }[code] || code;

        bodyHtml = m6State.favorites
          .map((item) => {
            const city = he ? item.destination_city_he : item.destination_city_en;
            const checked = m6State.selectedCompareIds.has(item.id) ? 'checked' : '';
            const ptsTxt = item.min_points_per_ticket > 0
              ? (he ? `החל מ-${Number(item.min_points_per_ticket).toLocaleString()} נק׳` : `From ${Number(item.min_points_per_ticket).toLocaleString()} pts`)
              : '';
            return `
              <article class="m6-voucher-card" data-fav-id="${esc(item.id)}">
                <div class="m6-voucher-top">
                  <label style="display:inline-flex;align-items:center;gap:6px;cursor:pointer;">
                    <input type="checkbox" class="m6-compare-check" data-fav-id="${esc(item.id)}" ${checked} />
                    <span class="m6-voucher-title">${esc(city)} · <span class="m6-num" dir="ltr">${esc(item.origin_iata)} ⇄ ${esc(item.destination_iata)}</span></span>
                  </label>
                  <div style="display:flex;align-items:center;gap:0.4rem;">
                    <span class="m6-avail-pill m6-avail-${esc(item.live_availability_status)}">${esc(availLbl(item.live_availability_status))}</span>
                    <button type="button" class="m6-btn-secondary m6-btn-danger m6-del-fav" data-fav-id="${esc(item.id)}" title="${he ? 'מחיקה' : 'Delete'}" style="min-height:30px;padding:0.2rem 0.45rem;">🗑</button>
                  </div>
                </div>
                <div style="font-size:0.83rem;color:#334155;">
                  <span class="m6-num" dir="ltr">${esc(item.departure_date)} → ${esc(item.return_date)}</span> · ${esc(item.trip_nights)} ${he ? 'לילות' : 'nights'} ${ptsTxt ? `· 🎫 ${esc(ptsTxt)}` : ''}
                </div>
                <div class="m6-luggage-note">
                  <span>🏷️</span>
                  <input type="text" class="m6-note-input" data-fav-id="${esc(item.id)}" maxlength="300" value="${esc(item.user_note || '')}" placeholder="${he ? '+ הוספת הערה קצרה להשוואה...' : '+ Add a short comparison note...'}" />
                </div>
              </article>
            `;
          })
          .join('');
      }
    } else {
      // Alerts Tab
      const notifStatusText = m6State.notificationsEnabled
        ? he
          ? `● התראות מייל פעילות אל`
          : `● Email alerts active for`
        : he
          ? `○ התראות מייל כבויות עבור`
          : `○ Email alerts paused for`;
      toolbarHtml = `
        <div class="m6-drawer-toolbar" style="justify-content:space-between;align-items:center;">
          <span style="font-size:0.82rem;font-weight:700;">${notifStatusText} <span class="m6-num" dir="ltr">${esc(m6State.notificationEmail)}</span></span>
          <button type="button" class="m6-btn-secondary" id="m6-toggle-global-notif">${m6State.notificationsEnabled ? (he ? 'כיבוי' : 'Disable') : he ? 'הפעלה' : 'Enable'}</button>
        </div>
      `;
      const createFormHtml = `
        <div class="m6-voucher-card" style="border-inline-start-color:var(--m6-brass-matmid);">
          <strong>+ ${he ? 'יצירת התראת בונוס חדשה' : 'Create New Bonus-Seat Alert'}</strong>
          <div style="display:grid;grid-template-columns:1fr 1fr;gap:0.5rem;">
            <input type="text" id="m6-new-alert-dests" dir="ltr" placeholder="ROM, ATH" value="ROM, ATH" style="padding:0.4rem 0.55rem;border:1px solid #CBD5E1;border-radius:8px;" />
            <input type="number" id="m6-new-alert-seats" min="1" max="8" value="2" style="padding:0.4rem 0.55rem;border:1px solid #CBD5E1;border-radius:8px;" />
            <input type="date" id="m6-new-alert-start" value="2027-04-12" style="padding:0.4rem 0.55rem;border:1px solid #CBD5E1;border-radius:8px;" />
            <input type="date" id="m6-new-alert-end" value="2027-04-28" style="padding:0.4rem 0.55rem;border:1px solid #CBD5E1;border-radius:8px;" />
          </div>
          <button type="button" class="m6-btn-primary" id="m6-btn-create-alert-submit">🔔 ${he ? 'שמירת התראה' : 'Save Alert'}</button>
        </div>
      `;
      const listHtml = !m6State.alerts.length
        ? `<div class="m6-voucher-card" style="border-style:dashed;text-align:center;">${he ? 'אין כרגע התראות בונוס פעילות. הגדירו יעד ותאריכים ונתריע במייל ברגע שייפתחו מושבי בונוס.' : 'No active bonus-seat alerts yet.'}</div>`
        : m6State.alerts
            .map((al) => {
              const statusBadge =
                al.status === 'ACTIVE'
                  ? he
                    ? '● פעיל'
                    : '● Active'
                  : al.status === 'PAUSED'
                    ? he
                      ? '⏸ מושהה'
                      : '⏸ Paused'
                    : al.status;
              return `
                <article class="m6-voucher-card" style="border-inline-start-color:${al.status === 'ACTIVE' ? 'var(--m6-pine-bridge)' : '#94A3B8'};">
                  <div class="m6-voucher-top">
                    <strong style="font-size:0.9rem;">${esc(al.alert_name || al.destination_iatas.join(', '))}</strong>
                    <span class="m6-avail-pill m6-avail-${al.status === 'ACTIVE' ? 'AVAILABLE' : 'UNKNOWN'}">${esc(statusBadge)}</span>
                  </div>
                  <div style="font-size:0.82rem;color:#334155;">
                    <span class="m6-num" dir="ltr">${esc((al.destination_iatas || []).join(', '))}</span> ·
                    <span class="m6-num" dir="ltr">${esc(al.window_start_date)} → ${esc(al.window_end_date)}</span> ·
                    ${esc(al.required_seats)} ${he ? 'מושבים' : 'seats'}
                  </div>
                  <div style="display:flex;gap:0.45rem;">
                    <button type="button" class="m6-btn-secondary m6-toggle-alert-status" data-alert-id="${esc(al.id)}" data-next-status="${al.status === 'ACTIVE' ? 'PAUSED' : 'ACTIVE'}">${al.status === 'ACTIVE' ? (he ? 'השהה' : 'Pause') : he ? 'הפעל' : 'Resume'}</button>
                    <button type="button" class="m6-btn-secondary m6-btn-danger m6-del-alert" data-alert-id="${esc(al.id)}">${he ? 'מחיקה' : 'Delete'}</button>
                  </div>
                </article>
              `;
            })
            .join('');
      bodyHtml = createFormHtml + listHtml;
    }

    root.innerHTML = `
      <div class="m6-backdrop" data-m6-close="1"></div>
      <aside class="m6-dossier-drawer" id="m6-dossier-drawer" role="dialog" aria-modal="true" aria-label="${he ? 'מועדפים והתראות בונוס' : 'Shortlist & Bonus Alerts'}">
        <header class="m6-drawer-header">
          <div class="m6-drawer-tabs">
            <button type="button" class="m6-tab-btn ${m6State.drawerTab === 'favorites' ? 'is-active' : ''}" data-m6-tab="favorites">♥ ${he ? 'מועדפים' : 'Shortlist'} (${m6State.favorites.length})</button>
            <button type="button" class="m6-tab-btn ${m6State.drawerTab === 'alerts' ? 'is-active' : ''}" data-m6-tab="alerts">🎯 ${he ? 'צייד בונוס' : 'Alerts'} (${activeAlertsCnt})</button>
          </div>
          <button type="button" class="m6-drawer-close" data-m6-close="1" aria-label="${he ? 'סגירה' : 'Close'}">✕</button>
        </header>
        ${toolbarHtml}
        <div class="m6-drawer-body">${bodyHtml}</div>
      </aside>
    `;

    bindDossierDrawerEvents(root);
  }

  function bindDossierDrawerEvents(root) {
    const he = isHe();
    root.querySelectorAll('[data-m6-tab]').forEach((btn) => {
      btn.addEventListener('click', () => {
        m6State.drawerTab = btn.getAttribute('data-m6-tab');
        renderDossierDrawer();
      });
    });
    const signBtn = root.querySelector('#m6-drawer-signin-btn');
    if (signBtn) {
      signBtn.addEventListener('click', () => startOAuthWithIntent({ type: 'OPEN_SHARE', payload: {} }));
    }
    root.querySelectorAll('.m6-compare-check').forEach((chk) => {
      chk.addEventListener('change', () => {
        const id = chk.getAttribute('data-fav-id');
        if (chk.checked) {
          if (m6State.selectedCompareIds.size >= 4) {
            chk.checked = false;
            showToast(he ? 'ניתן להשוות עד 4 חופשות במקביל' : 'Select up to 4 trips to compare', true);
            return;
          }
          m6State.selectedCompareIds.add(id);
        } else {
          m6State.selectedCompareIds.delete(id);
        }
        renderDossierDrawer();
      });
    });
    root.querySelectorAll('.m6-note-input').forEach((inp) => {
      inp.addEventListener('change', async () => {
        const id = inp.getAttribute('data-fav-id');
        try {
          await apiReq('PATCH', `/api/v1/favorites/${encodeURIComponent(id)}`, { user_note: inp.value });
          const target = m6State.favorites.find((f) => f.id === id);
          if (target) target.user_note = inp.value;
          showToast(he ? 'ההערה נשמרה' : 'Note saved');
        } catch (err) {
          showToast(err.message || 'Error', true);
        }
      });
    });
    root.querySelectorAll('.m6-del-fav').forEach((btn) => {
      btn.addEventListener('click', async () => {
        const id = btn.getAttribute('data-fav-id');
        try {
          await apiReq('DELETE', `/api/v1/favorites/${encodeURIComponent(id)}`);
          m6State.selectedCompareIds.delete(id);
          await refreshAccountShortlistAndAlerts(false);
        } catch (err) {
          showToast(err.message || 'Error', true);
        }
      });
    });
    const cmpBtn = root.querySelector('#m6-btn-open-compare');
    if (cmpBtn) {
      cmpBtn.addEventListener('click', () => openCompareMatrixModal());
    }
    const shareBtn = root.querySelector('#m6-btn-share-partner');
    if (shareBtn) {
      shareBtn.addEventListener('click', async () => {
        const ids = Array.from(m6State.selectedCompareIds).length
          ? Array.from(m6State.selectedCompareIds)
          : m6State.favorites.slice(0, 5).map((f) => f.id);
        try {
          const res = await apiReq('POST', '/api/v1/favorites/share-link', {
            saved_proposal_ids: ids,
            title: he ? 'השוואת אופציות חופשה' : 'Vacation Shortlist Comparison',
            locale: he ? 'he' : 'en'
          });
          if (navigator.clipboard && res.share_url) {
            navigator.clipboard.writeText(res.share_url).catch(() => {});
          }
          showToast(he ? `🔗 קישור השיתוף הועתק: ${res.share_url}` : `🔗 Share link copied: ${res.share_url}`);
        } catch (err) {
          showToast(err.message || 'Error', true);
        }
      });
    }
    const emailBtn = root.querySelector('#m6-btn-email-shortlist');
    if (emailBtn) {
      emailBtn.addEventListener('click', async () => {
        const ids = Array.from(m6State.selectedCompareIds).length
          ? Array.from(m6State.selectedCompareIds)
          : m6State.favorites.slice(0, 5).map((f) => f.id);
        try {
          await apiReq('POST', '/api/v1/favorites/email-summary', {
            saved_proposal_ids: ids,
            include_share_link: true,
            locale: he ? 'he' : 'en'
          });
          showToast(he ? '✉️ סיכום המועדפים נשלח למייל שלך' : '✉️ Shortlist summary emailed');
        } catch (err) {
          if (err && err.payload && err.payload.fallback_gmail_compose_url) {
            window.open(err.payload.fallback_gmail_compose_url, '_blank', 'noopener,noreferrer');
          } else {
            showToast(err.message || 'Error', true);
          }
        }
      });
    }
    const toggleNotif = root.querySelector('#m6-toggle-global-notif');
    if (toggleNotif) {
      toggleNotif.addEventListener('click', async () => {
        const nextVal = !m6State.notificationsEnabled;
        try {
          await apiReq('PUT', '/api/v1/auth/notifications', { notifications_enabled: nextVal });
          m6State.notificationsEnabled = nextVal;
          const mainOpt = document.getElementById('input-notifications-opt-in');
          if (mainOpt) mainOpt.checked = nextVal;
          renderDossierDrawer();
          showToast(nextVal ? (he ? 'התראות המייל הופעלו' : 'Email alerts enabled') : he ? 'התראות המייל כובו' : 'Email alerts disabled');
        } catch (err) {
          showToast(err.message || 'Error', true);
        }
      });
    }
    const createAlBtn = root.querySelector('#m6-btn-create-alert-submit');
    if (createAlBtn) {
      createAlBtn.addEventListener('click', async () => {
        const dests = String((root.querySelector('#m6-new-alert-dests') || {}).value || 'ROM')
          .split(',')
          .map((s) => s.trim().toUpperCase())
          .filter(Boolean)
          .slice(0, 5);
        const payload = {
          destination_iatas: dests.length ? dests : ['ROM'],
          date_selection_mode: 'SPECIFIC_DATES',
          window_start_date: (root.querySelector('#m6-new-alert-start') || {}).value || '2027-04-12',
          window_end_date: (root.querySelector('#m6-new-alert-end') || {}).value || '2027-04-28',
          required_seats: Number((root.querySelector('#m6-new-alert-seats') || {}).value || 2),
          preferred_cabins: ['ECONOMY'],
          enable_notifications: true
        };
        try {
          await apiReq('POST', '/api/v1/alerts', payload);
          await refreshAccountShortlistAndAlerts(false);
          showToast(he ? '🔔 ההתראה נשמרה והופעלה!' : '🔔 Alert saved!');
        } catch (err) {
          showToast(err.message || 'Error', true);
        }
      });
    }
    root.querySelectorAll('.m6-toggle-alert-status').forEach((btn) => {
      btn.addEventListener('click', async () => {
        const aid = btn.getAttribute('data-alert-id');
        const nextStatus = btn.getAttribute('data-next-status');
        try {
          await apiReq('PATCH', `/api/v1/alerts/${encodeURIComponent(aid)}`, { status: nextStatus });
          await refreshAccountShortlistAndAlerts(false);
        } catch (err) {
          showToast(err.message || 'Error', true);
        }
      });
    });
    root.querySelectorAll('.m6-del-alert').forEach((btn) => {
      btn.addEventListener('click', async () => {
        const aid = btn.getAttribute('data-alert-id');
        try {
          await apiReq('DELETE', `/api/v1/alerts/${encodeURIComponent(aid)}`);
          await refreshAccountShortlistAndAlerts(false);
        } catch (err) {
          showToast(err.message || 'Error', true);
        }
      });
    });
  }

  function openCompareMatrixModal(itemsOverride) {
    const root = document.getElementById('m6-overlay-root');
    if (!root) return;
    const he = isHe();
    const items = itemsOverride || m6State.favorites.filter((f) => m6State.selectedCompareIds.has(f.id));
    if (items.length < 2) return;

    const minPts = Math.min(...items.filter((i) => i.min_points_per_ticket > 0).map((i) => i.min_points_per_ticket));
    const minWd = Math.min(...items.filter((i) => i.workdays_off_required != null).map((i) => Number(i.workdays_off_required)));

    const headers = items
      .map((i) => `<th>${esc(he ? i.destination_city_he : i.destination_city_en)} (<span class="m6-num" dir="ltr">${esc(i.origin_iata)} ⇄ ${esc(i.destination_iata)}</span>)</th>`)
      .join('');
    const datesRow = items
      .map((i) => `<td><span class="m6-num" dir="ltr">${esc(i.departure_date)} → ${esc(i.return_date)}</span> (${esc(i.trip_nights)} ${he ? 'לילות' : 'nights'})</td>`)
      .join('');
    const covRow = items
      .map((i) => {
        const win = i.bonus_direction_coverage === 'BOTH_DIRECTIONS';
        return `<td class="${win ? 'is-winner' : ''}">${win ? '★ ' : ''}${esc(i.bonus_direction_coverage)}</td>`;
      })
      .join('');
    const ptsRow = items
      .map((i) => {
        const win = i.min_points_per_ticket > 0 && i.min_points_per_ticket === minPts;
        return `<td class="${win ? 'is-winner' : ''}">${win ? '★ ' : ''}<span class="m6-num" dir="ltr">${Number(i.min_points_per_ticket || 0).toLocaleString()}</span></td>`;
      })
      .join('');
    const wdRow = items
      .map((i) => {
        const win = i.workdays_off_required != null && Number(i.workdays_off_required) === minWd;
        return `<td class="${win ? 'is-winner' : ''}">${win ? '★ ' : ''}${i.workdays_off_required != null ? esc(i.workdays_off_required) : '—'}</td>`;
      })
      .join('');
    const noteRow = items.map((i) => `<td>${esc(i.user_note || '—')}</td>`).join('');

    root.innerHTML = `
      <div class="m6-backdrop" data-m6-close="1"></div>
      <div class="m6-modal m6-modal-wide" role="dialog" aria-modal="true">
        <div class="m6-drawer-header">
          <strong>⚖️ ${he ? 'מטריצת השוואת חופשות' : 'Side-by-Side Trip Comparison'}</strong>
          <button type="button" class="m6-drawer-close" data-m6-close="1">✕</button>
        </div>
        <div style="overflow-x:auto;padding:1rem;">
          <table class="m6-compare-table">
            <thead><tr><th>${he ? 'קריטריון השוואה' : 'Criterion'}</th>${headers}</tr></thead>
            <tbody>
              <tr><th>${he ? 'תאריכים ולילות' : 'Dates & Nights'}</th>${datesRow}</tr>
              <tr><th>${he ? 'כיסוי מושבי בונוס' : 'Bonus Coverage'}</th>${covRow}</tr>
              <tr><th>${he ? 'נקודות מינ׳ לכרטיס' : 'Min Points / Ticket'}</th>${ptsRow}</tr>
              <tr><th>${he ? 'ימי חופש מהעבודה' : 'Workdays Off'}</th>${wdRow}</tr>
              <tr><th>${he ? 'הערה אישית' : 'Personal Note'}</th>${noteRow}</tr>
            </tbody>
          </table>
        </div>
      </div>
    `;
  }

  // ------------------------------------------------------------------------
  // 7. Surface 1: Private Admin Analytics Console (`/admin/analytics`)
  // ------------------------------------------------------------------------
  async function renderAdminAnalyticsView() {
    const viewEl = document.getElementById('m6-dedicated-view');
    if (!viewEl) return;
    const he = isHe();
    document.body.classList.add('m6-dedicated-active');
    viewEl.removeAttribute('hidden');
    viewEl.innerHTML = `<div class="admin-analytics-shell"><div class="atc-container"><div class="atc-panel">${he ? 'טוען טלמטריית ניהול...' : 'Loading admin telemetry...'}</div></div></div>`;

    try {
      const r = m6State.adminRange || '30d';
      const [summary, funnel, zr] = await Promise.all([
        apiReq('GET', `/api/v1/admin/analytics/summary?range=${encodeURIComponent(r)}`),
        apiReq('GET', `/api/v1/admin/analytics/funnel?range=${encodeURIComponent(r)}`),
        apiReq('GET', `/api/v1/admin/analytics/zero-results?range=${encodeURIComponent(r)}&limit=25`)
      ]);

      const k = summary.kpis || {};
      const steps = funnel.ordered_steps || [];
      const funnelHtml = steps
        .map((s, idx) => {
          const drop =
            idx > 0
              ? `<div class="atc-gate-dropoff"><span class="m6-num" dir="ltr">${s.step_conversion_pct}%</span><span class="m6-num" dir="ltr">(-${s.drop_off_pct}%)</span></div>`
              : '';
          return `
            ${drop}
            <div class="atc-gate-node">
              <span class="atc-gate-step">${s.step}. ${esc(he ? s.label_he : s.label_en)}</span>
              <span class="atc-gate-count m6-num" dir="ltr">${Number(s.count || 0).toLocaleString()}</span>
              <span class="atc-gate-meta"><span class="m6-num" dir="ltr">${s.pct_of_visits}%</span> · ${he ? 'גולמי:' : 'raw:'} <span class="m6-num" dir="ltr">${s.raw_count}</span></span>
            </div>
          `;
        })
        .join('');

      // Inline SVG daily stacked bar chart
      const days = summary.daily_searches || [];
      const maxDay = Math.max(1, ...days.map((d) => Number(d.total_searches || 0)));
      const svgW = Math.max(360, days.length * 22);
      const barsSvg = days
        .map((d, i) => {
          const x = i * 22 + 4;
          const totH = Math.round((Number(d.total_searches || 0) / maxDay) * 145);
          const signH = Math.round((Number(d.signed_in_searches || 0) / maxDay) * 145);
          const guestH = Math.max(0, totH - signH);
          const ySign = 160 - signH;
          const yGuest = ySign - guestH;
          return `
            <g>
              <title>${esc(d.event_date)} | ${he ? 'אורחים' : 'Guests'}: ${d.guest_searches} | ${he ? 'מחוברים' : 'Signed-in'}: ${d.signed_in_searches} | 0-bonus: ${d.zero_bonus_searches}</title>
              <rect x="${x}" y="${yGuest}" width="14" height="${guestH}" rx="2" fill="#7CE3E6" />
              <rect x="${x}" y="${ySign}" width="14" height="${signH}" rx="2" fill="#F5B841" />
            </g>
          `;
        })
        .join('');

      const modes = (summary.airline_mode_split && summary.airline_mode_split.modes) || [];
      const elalMode = modes.find((m) => m.airline_selection_mode === 'EL_AL_ONLY') || { search_count: 0, share_pct: 100 };
      const allMode = modes.find((m) => m.airline_selection_mode === 'ALL_AIRLINES') || { search_count: 0, share_pct: 0 };

      const maxHol = Math.max(1, ...(summary.popular_holidays || []).map((h) => h.search_count));
      const holHtml = (summary.popular_holidays || [])
        .slice(0, 8)
        .map((h) => {
          const w = Math.round((h.search_count / maxHol) * 100);
          const hi = m6State.adminCrossFilter && m6State.adminCrossFilter.holiday === h.holiday_bucket;
          return `
            <div class="atc-rank-row ${hi ? 'is-highlighted' : ''}">
              <strong class="m6-num" dir="ltr">${esc(h.holiday_bucket)}</strong>
              <div class="atc-rank-track"><div class="atc-rank-fill" style="width:${w}%"></div></div>
              <span class="m6-num" dir="ltr">${h.search_count}</span>
            </div>
          `;
        })
        .join('') || `<div style="color:#94A3B8;font-size:0.84rem;">${he ? 'אין נתונים בטווח זה' : 'No data in range'}</div>`;

      const specificDests = (summary.popular_destinations || []).filter((d) => !d.is_anywhere_bucket);
      const anywhereDest = (summary.popular_destinations || []).find((d) => d.is_anywhere_bucket);
      const maxDest = Math.max(1, ...specificDests.map((d) => d.search_count));
      const destHtml =
        specificDests
          .slice(0, 10)
          .map((d) => {
            const w = Math.round((d.search_count / maxDest) * 100);
            const hi = m6State.adminCrossFilter && m6State.adminCrossFilter.dest === d.destination_iata;
            return `
              <div class="atc-rank-row ${hi ? 'is-highlighted' : ''}">
                <strong class="m6-num" dir="ltr">${esc(d.destination_iata)}</strong>
                <div class="atc-rank-track"><div class="atc-rank-fill" style="width:${w}%"></div></div>
                <span class="m6-num" dir="ltr">${d.search_count} (${d.share_of_searches_pct}%)</span>
              </div>
            `;
          })
          .join('') +
        (anywhereDest
          ? `<div style="margin-top:0.5rem;font-size:0.8rem;color:#94A3B8;">── "${he ? 'כל היעדים (ANYWHERE)' : 'Anywhere'}": <span class="m6-num" dir="ltr">${anywhereDest.share_of_searches_pct}%</span></div>`
          : '');

      const zrRowsHtml = (zr.items || [])
        .map(
          (item) => `
            <tr data-zr-dest="${esc(item.destination_iata)}" data-zr-hol="${esc(item.holiday_code)}">
              <td class="m6-num" dir="ltr">${esc(item.destination_iata)}</td>
              <td class="m6-num" dir="ltr">${esc(item.holiday_code)} (${esc(item.travel_month)})</td>
              <td>${esc(item.calendar_mode)}</td>
              <td class="m6-num" dir="ltr">${esc(item.avg_seated_pax)}</td>
              <td class="m6-num" dir="ltr" style="color:var(--m6-coral-scarcity);font-weight:700;">${esc(item.zero_searches_count)}</td>
              <td class="m6-num" dir="ltr">${esc(String(item.last_seen_at || '').slice(0, 16))}</td>
            </tr>
          `
        )
        .join('') || `<tr><td colspan="6" style="color:#94A3B8;">${he ? 'אין חיפושים ללא תוצאות בטווח שנבחר.' : 'No zero-result searches in selected range.'}</td></tr>`;

      const ranges = [
        ['1d', he ? 'היום' : 'Today'],
        ['7d', he ? '7 ימים' : '7d'],
        ['30d', he ? '30 ימים' : '30d'],
        ['90d', he ? '90 ימים' : '90d']
      ];

      viewEl.innerHTML = `
        <div class="admin-analytics-shell" id="admin-analytics-view">
          <div class="atc-container">
            <header class="atc-topbar">
              <div class="atc-title-group">
                <h2>🛡️ ${he ? 'מרכז בקרה · אנליטיקה פרטית' : 'Control Tower · Private Analytics'}</h2>
                <p class="atc-privacy-sub">🔒 ${he ? 'צד-ראשון ב-SQLite · ללא סקריפטים חיצוניים · ללא עוגיות אנליטיקס · ללא שמירת IP' : 'First-party SQLite · Zero external scripts · Zero analytics cookies · No raw IP'}</p>
              </div>
              <div class="atc-controls">
                <button type="button" class="atc-btn" id="m6-back-to-planner">← ${he ? 'חזרה למתכנן' : 'Back to Planner'}</button>
                ${ranges.map(([rk, rl]) => `<button type="button" class="atc-btn ${r === rk ? 'is-active' : ''}" data-atc-range="${rk}">${esc(rl)}</button>`).join('')}
                <a class="atc-btn" href="/api/v1/admin/analytics/export.csv?range=${encodeURIComponent(r)}&dataset=daily">CSV ⬇</a>
              </div>
            </header>

            <section class="atc-kpi-strip">
              <div class="atc-kpi-card">
                <div class="atc-kpi-label">${he ? 'ביקורים ייחודיים' : 'Unique Visitor-Days'}</div>
                <div class="atc-kpi-val m6-num" dir="ltr">${Number(k.unique_visitor_days || 0).toLocaleString()}</div>
              </div>
              <div class="atc-kpi-card">
                <div class="atc-kpi-label">${he ? 'סה״כ חיפושים' : 'Total Searches'}</div>
                <div class="atc-kpi-val m6-num" dir="ltr">${Number(k.total_searches || 0).toLocaleString()}</div>
              </div>
              <div class="atc-kpi-card">
                <div class="atc-kpi-label">${he ? 'אורחים / מחוברים' : 'Guests / Signed-In'}</div>
                <div class="atc-kpi-val m6-num" dir="ltr">${k.guest_share_pct || 0}% / ${k.signed_in_share_pct || 0}%</div>
                <div class="atc-kpi-sub m6-num" dir="ltr">${k.guest_searches || 0} / ${k.signed_in_searches || 0}</div>
              </div>
              <div class="atc-kpi-card">
                <div class="atc-kpi-label">${he ? 'שיעור אפס מושבי בונוס' : 'Zero-Bonus Rate'}</div>
                <div class="atc-kpi-val m6-num" dir="ltr" style="color:var(--m6-coral-scarcity);">${k.zero_bonus_rate_pct || 0}%</div>
                <div class="atc-kpi-sub">${he ? 'מועדפים:' : 'Saved:'} <span class="m6-num" dir="ltr">${k.proposals_saved || 0}</span> · ${he ? 'התראות:' : 'Alerts:'} <span class="m6-num" dir="ltr">${k.alerts_created || 0}</span></div>
              </div>
            </section>

            <section class="atc-panel">
              <h3 class="atc-panel-title">★ ${he ? 'משפך המרה — 5 תחנות יציאה (קוהורט יומי מדורג + סה״כ גולמי)' : '5-Gate Departure Conversion Funnel'}</h3>
              <div class="atc-gate-pipeline">${funnelHtml}</div>
            </section>

            <section class="atc-grid-2">
              <div class="atc-panel">
                <h3 class="atc-panel-title">${he ? 'חיפושים יומיים — אורחים מול משתמשים מחוברים' : 'Daily Searches — Guests vs. Signed-In'}</h3>
                <div class="atc-svg-wrap">
                  <svg class="atc-svg-chart" viewBox="0 0 ${svgW} 175" role="img" aria-label="${he ? 'גרף חיפושים יומיים' : 'Daily searches bar chart'}">${barsSvg}</svg>
                </div>
                <div style="font-size:0.78rem;color:#CBD5E1;margin-top:0.4rem;">
                  <span style="color:#7CE3E6;">■</span> ${he ? 'אורחים' : 'Guests'} &nbsp;
                  <span style="color:#F5B841;">■</span> ${he ? 'מחוברים' : 'Signed-In'}
                </div>
              </div>
              <div class="atc-panel">
                <h3 class="atc-panel-title">${he ? 'פילוח מצב חברות תעופה' : 'Airline Mode Split'}</h3>
                <div class="atc-mode-bar">
                  <div class="atc-mode-seg-elal" style="width:${elalMode.share_pct}%"></div>
                  <div class="atc-mode-seg-all" style="width:${allMode.share_pct}%"></div>
                </div>
                <div style="font-size:0.84rem;display:flex;flex-direction:column;gap:0.35rem;">
                  <div><span class="m6-num" dir="ltr">EL_AL_ONLY: ${elalMode.search_count} (${elalMode.share_pct}%)</span></div>
                  <div><span class="m6-num" dir="ltr">ALL_AIRLINES: ${allMode.search_count} (${allMode.share_pct}%)</span></div>
                  <div style="font-size:0.78rem;color:#94A3B8;margin-top:0.3rem;">ⓘ ${he ? 'ממשק האתר ממוקד ב-EL AL כברירת מחדל.' : 'Frontend defaults to EL_AL_ONLY.'}</div>
                </div>
              </div>
            </section>

            <section class="atc-grid-equal">
              <div class="atc-panel">
                <h3 class="atc-panel-title">${he ? 'חגים מבוקשים' : 'Popular Holidays'}</h3>
                <div class="atc-rank-list">${holHtml}</div>
              </div>
              <div class="atc-panel">
                <h3 class="atc-panel-title">${he ? 'יעדים מבוקשים' : 'Popular Destinations'}</h3>
                <div class="atc-rank-list">${destHtml || `<div style="color:#94A3B8;">${he ? 'אין נתונים' : 'No data'}</div>`}</div>
              </div>
            </section>

            <section class="atc-panel">
              <h3 class="atc-panel-title">⚠️ ${he ? 'חיפושים ללא תוצאות / אפס מושבי בונוס (לתעדוף סנכרון)' : 'Zero-Result & Zero-Bonus Searches (Sync Priority)'}</h3>
              <div style="overflow-x:auto;">
                <table class="atc-zero-table">
                  <thead>
                    <tr>
                      <th>${he ? 'יעד' : 'Dest'}</th>
                      <th>${he ? 'חג / חודש' : 'Holiday / Month'}</th>
                      <th>${he ? 'לוח' : 'Calendar'}</th>
                      <th>${he ? 'ממוצע נוסעים' : 'Avg Pax'}</th>
                      <th>${he ? 'חיפושים ריקים' : 'Zero Searches'}</th>
                      <th>${he ? 'אחרון' : 'Last Seen'}</th>
                    </tr>
                  </thead>
                  <tbody>${zrRowsHtml}</tbody>
                </table>
              </div>
            </section>
          </div>
        </div>
      `;

      viewEl.querySelector('#m6-back-to-planner').addEventListener('click', () => navigateToPath('/'));
      viewEl.querySelectorAll('[data-atc-range]').forEach((bEl) => {
        bEl.addEventListener('click', () => {
          m6State.adminRange = bEl.getAttribute('data-atc-range');
          renderAdminAnalyticsView();
        });
      });
      viewEl.querySelectorAll('tr[data-zr-dest]').forEach((tr) => {
        tr.addEventListener('click', () => {
          m6State.adminCrossFilter = {
            dest: tr.getAttribute('data-zr-dest'),
            holiday: tr.getAttribute('data-zr-hol')
          };
          renderAdminAnalyticsView();
        });
      });
    } catch (err) {
      viewEl.innerHTML = `
        <div class="insights-shell">
          <div class="insights-container" style="max-width:520px;margin-top:3rem;">
            <div class="insights-card" style="text-align:center;">
              <div style="font-size:2rem;">🔒</div>
              <h3>${he ? 'אזור ניהול פרטי' : 'Private Admin Area'}</h3>
              <p>${esc(err.status === 403 ? (he ? 'החשבון המחובר אינו מורשה לצפות בנתוני הניהול.' : 'This account is not authorized to view admin analytics.') : (he ? 'טעינת נתוני האנליטיקה נכשלה.' : 'Failed to load analytics.'))}</p>
              <button type="button" class="m6-btn-primary" id="m6-err-back">${he ? 'חזרה למתכנן החופשות' : 'Back to Planner'}</button>
            </div>
          </div>
        </div>
      `;
      const bk = viewEl.querySelector('#m6-err-back');
      if (bk) bk.addEventListener('click', () => navigateToPath('/'));
    }
  }

  // ------------------------------------------------------------------------
  // 8. Surface 3: User-Facing Data Insights (`/insights`) & Quiet Micro-Signal
  // ------------------------------------------------------------------------
  async function renderInsightsView(entrySource) {
    const viewEl = document.getElementById('m6-dedicated-view');
    if (!viewEl) return;
    const he = isHe();
    document.body.classList.add('m6-dedicated-active');
    viewEl.removeAttribute('hidden');
    sendBeaconEvent('insights_viewed', { metadata: { entry: entrySource || 'nav' } });

    viewEl.innerHTML = `<div class="insights-shell"><div class="insights-container"><div class="insights-card">${he ? 'טוען תובנות ביקוש וזמינות...' : 'Loading demand & scarcity insights...'}</div></div></div>`;

    try {
      const reg = m6State.insightsRegion || 'ALL';
      const data = await apiReq('GET', `/api/v1/insights/overview?horizon_months=12&region=${encodeURIComponent(reg)}`);

      const monthsHtml = (data.monthly_matrix || [])
        .map((m) => {
          const holLbl = (he ? m.holiday_labels_he : m.holiday_labels_en || [])[0] || '';
          const dH = Math.max(6, Math.round((Number(m.demand_index_0_100 || 0) / 100) * 58));
          const aH = Math.max(4, Math.round((Number(m.availability_index_0_100 || 0) / 100) * 58));
          const isAct = m6State.insightsSelectedMonth === m.travel_month;
          return `
            <button type="button" class="insights-month-cell ${isAct ? 'is-active' : ''}" data-ins-month="${esc(m.travel_month)}">
              <strong style="font-size:0.8rem;">${esc(he ? m.label_he : m.label_en)}</strong>
              <span style="font-size:0.7rem;color:var(--m6-brass-matmid);min-height:1rem;">${holLbl ? `✦ ${esc(holLbl)}` : ''}</span>
              <div class="insights-month-bars" aria-hidden="true">
                <span class="insights-bar-demand" style="height:${dH}px" title="${he ? 'מדד ביקוש' : 'Demand'}: ${m.demand_index_0_100}"></span>
                <span class="insights-bar-avail" style="height:${aH}px" title="${he ? 'זמינות 2+ מושבים' : '2+ Availability'}: ${m.availability_index_0_100}%"></span>
              </div>
              <span class="insights-tier-badge insights-tier-${esc(m.scarcity_tier)}">${esc(he ? m.scarcity_tier_he : m.scarcity_tier_en)}</span>
            </button>
          `;
        })
        .join('');

      const deplHtml = (data.depletion_leaderboard || [])
        .map((d) => {
          const hi = m6State.insightsSelectedMonth && m6State.insightsSelectedMonth === d.travel_month;
          const city = he ? d.city_he : d.city_en;
          const hol = he ? d.holiday_label_he : d.holiday_label_en;
          return `
            <div class="insights-row-card ${hi ? 'is-month-highlighted' : ''}">
              <div>
                <strong>${esc(city)} (<span class="m6-num" dir="ltr">${esc(d.destination_iata)}</span>)</strong>
                <span style="color:#475569;font-size:0.84rem;"> · <span class="m6-num" dir="ltr">${esc(d.travel_month)}</span> ${hol ? `· ${esc(hol)}` : ''}</span>
                <div style="font-size:0.8rem;color:#64748B;margin-top:0.2rem;">
                  ${he ? 'לחץ אוזלות:' : 'Depletion score:'} <strong class="m6-num" dir="ltr" style="color:var(--m6-danger-ink);">${d.depletion_pressure_score}/100</strong> ·
                  ${he ? 'טיסות עם 2+ מושבים:' : '2+ seat flights:'} <span class="m6-num" dir="ltr">${d.two_plus_flights}/${d.live_flights}</span>
                </div>
              </div>
              <div style="display:flex;gap:0.4rem;">
                <button type="button" class="m6-btn-secondary m6-ins-search" data-dest="${esc(d.destination_iata)}">🔍 ${he ? 'חפש עכשיו' : 'Search'}</button>
                <button type="button" class="m6-btn-primary m6-ins-alert" data-dest="${esc(d.destination_iata)}" data-month="${esc(d.travel_month)}">🎯 ${he ? 'התראת בונוס' : 'Alert'}</button>
              </div>
            </div>
          `;
        })
        .join('') || `<p style="color:#64748B;">${he ? 'אין נתוני מלאי זמינים עדיין לאזור שנבחר.' : 'No live inventory data yet for this region.'}</p>`;

      const oppHtml = (data.opportunity_windows || [])
        .map((o) => {
          const hi = m6State.insightsSelectedMonth && m6State.insightsSelectedMonth === o.travel_month;
          const city = he ? o.city_he : o.city_en;
          return `
            <div class="insights-row-card ${hi ? 'is-month-highlighted' : ''}">
              <div>
                <strong>🌿 ${esc(city)} (<span class="m6-num" dir="ltr">${esc(o.destination_iata)}</span>)</strong>
                <span class="m6-num" dir="ltr" style="color:#475569;font-size:0.84rem;"> · ${esc(o.travel_month)}</span>
                <div style="font-size:0.8rem;color:var(--m6-pine-bridge);font-weight:600;margin-top:0.2rem;">
                  ${he ? 'זמינות 2+ מושבים:' : '2+ seat share:'} <span class="m6-num" dir="ltr">${o.two_plus_share_pct}%</span> (${o.two_plus_flights} ${he ? 'טיסות' : 'flights'})
                </div>
              </div>
              <button type="button" class="m6-btn-secondary m6-ins-search" data-dest="${esc(o.destination_iata)}">🔍 ${he ? 'חפש עכשיו' : 'Search'}</button>
            </div>
          `;
        })
        .join('') || `<p style="color:#64748B;">${he ? 'חלונות הזדמנות יופיעו עם צבירת נתוני מלאי חיים.' : 'Opportunity windows appear once live flights are synced.'}</p>`;

      const regButtons = [
        ['ALL', he ? 'כל היעדים' : 'All Regions'],
        ['EUROPE', he ? 'אירופה' : 'Europe'],
        ['LONG_HAUL', he ? 'ארה״ב והמזרח' : 'Long-Haul']
      ];

      viewEl.innerHTML = `
        <div class="insights-shell" id="m6-insights-view">
          <div class="insights-container">
            <header class="insights-hero">
              <div>
                <h2 style="margin:0;font-size:1.3rem;">📊 ${he ? 'תובנות ביקוש וזמינות מושבי בונוס' : 'Bonus-Seat Demand & Scarcity Insights'}</h2>
                <p style="margin:0.3rem 0 0;font-size:0.88rem;color:#475569;">${esc(he ? data.data_basis_notice_he : data.data_basis_notice_en)}</p>
              </div>
              <div style="display:flex;flex-wrap:wrap;gap:0.45rem;">
                <button type="button" class="m6-btn-secondary" id="m6-ins-back">← ${he ? 'חזרה למתכנן' : 'Back to Planner'}</button>
                ${regButtons.map(([rk, rl]) => `<button type="button" class="${reg === rk ? 'm6-btn-primary' : 'm6-btn-secondary'}" data-ins-region="${rk}">${esc(rl)}</button>`).join('')}
              </div>
            </header>

            <section class="insights-card">
              <div style="display:flex;flex-wrap:wrap;justify-content:space-between;align-items:center;gap:0.5rem;">
                <h3 style="margin:0;font-size:1.02rem;">★ ${he ? 'מפת עומס וזמינות שנתית — 12 חודשים קרובים' : '12-Month Demand & Availability Matrix'}</h3>
                <span style="font-size:0.78rem;color:#475569;">
                  <span style="color:var(--m6-azure-elal);">■</span> ${he ? 'ביקוש' : 'Demand'} &nbsp;
                  <span style="color:var(--m6-pine-bridge);">■</span> ${he ? 'זמינות 2+ מושבים' : '2+ Seats'} &nbsp;
                  <span style="color:var(--m6-brass-matmid);">✦</span> ${he ? 'חג' : 'Holiday'}
                </span>
              </div>
              <div class="insights-month-grid">${monthsHtml}</div>
            </section>

            <section class="insights-card">
              <h3 style="margin:0 0 0.75rem;font-size:1.02rem;">🔥 ${he ? 'יעדים וחגים שבהם כרטיסי הבונוס אוזלים הכי מהר' : 'Fastest-Depleting Destinations & Holidays'}</h3>
              <div style="display:flex;flex-direction:column;gap:0.55rem;">${deplHtml}</div>
            </section>

            <section class="insights-card">
              <h3 style="margin:0 0 0.75rem;font-size:1.02rem;">🌿 ${he ? 'חלונות הזדמנות (זמינות 2+ גבוהה ועומס נמוך)' : 'Best Opportunity Windows'}</h3>
              <div style="display:flex;flex-direction:column;gap:0.55rem;">${oppHtml}</div>
            </section>
          </div>
        </div>
      `;

      viewEl.querySelector('#m6-ins-back').addEventListener('click', () => navigateToPath('/'));
      viewEl.querySelectorAll('[data-ins-region]').forEach((bEl) => {
        bEl.addEventListener('click', () => {
          m6State.insightsRegion = bEl.getAttribute('data-ins-region');
          renderInsightsView('region_filter');
        });
      });
      viewEl.querySelectorAll('[data-ins-month]').forEach((cell) => {
        cell.addEventListener('click', () => {
          const ym = cell.getAttribute('data-ins-month');
          m6State.insightsSelectedMonth = m6State.insightsSelectedMonth === ym ? null : ym;
          renderInsightsView('month_highlight');
        });
      });
      viewEl.querySelectorAll('.m6-ins-search').forEach((btn) => {
        btn.addEventListener('click', () => {
          const dest = btn.getAttribute('data-dest');
          navigateToPath('/');
          const b = bridge();
          if (b && b.selectSingleDestinationAndSearch) {
            b.selectSingleDestinationAndSearch(dest);
          }
        });
      });
      viewEl.querySelectorAll('.m6-ins-alert').forEach((btn) => {
        btn.addEventListener('click', () => {
          const dest = btn.getAttribute('data-dest') || 'ROM';
          const ym = btn.getAttribute('data-month') || '2027-04';
          const payload = {
            destination_iatas: [dest],
            date_selection_mode: 'SPECIFIC_DATES',
            window_start_date: `${ym}-01`,
            window_end_date: `${ym}-28`,
            required_seats: 2,
            preferred_cabins: ['ECONOMY'],
            enable_notifications: true
          };
          const b = bridge();
          const st = b && b.getState ? b.getState() : {};
          if (!st.auth || !st.auth.authenticated) {
            openContextualValueSheet('alert', he ? `הפעלת צייד בונוס אל ${dest} (${ym})` : `Enable alert for ${dest} (${ym})`, {
              type: 'CREATE_ALERT',
              payload
            });
          } else {
            openDossierDrawer('alerts');
          }
        });
      });
    } catch (err) {
      viewEl.innerHTML = `<div class="insights-shell"><div class="insights-container"><div class="insights-card">${esc(err.message || 'Error loading insights')}</div></div></div>`;
    }
  }

  async function refreshInlineRouteMicroSignal() {
    const slot = document.getElementById('m6-route-micro-signal');
    if (!slot) return;
    const b = bridge();
    const dests = b && b.getSelectedDestinationCodes ? b.getSelectedDestinationCodes() : [];
    const specificDest = dests.find((d) => d && d !== 'ANYWHERE' && d !== 'ALL');
    if (!specificDest) {
      slot.setAttribute('hidden', '');
      return;
    }
    const depEl = document.getElementById('input-dep-date');
    const holSel = document.getElementById('select-direct-holiday');
    const holOpt = holSel && holSel.selectedOptions && holSel.selectedOptions[0];
    const holCode = (holSel && holSel.value) || '';
    const yr = (holOpt && holOpt.dataset && holOpt.dataset.year) || '2027';
    let monthStr = depEl && depEl.value ? String(depEl.value).slice(0, 7) : `${yr}-04`;
    if (holCode === 'SUKKOT') monthStr = `${yr}-10`;
    else if (holCode === 'HANUKKAH') monthStr = `${yr}-12`;
    else if (holCode === 'SUMMER_JULY') monthStr = `${yr}-07`;
    else if (holCode === 'SUMMER_AUGUST') monthStr = `${yr}-08`;
    else if (holCode === 'PESACH') monthStr = `${yr}-04`;

    const seq = ++m6State.microSignalReqSeq;
    try {
      const qs = new URLSearchParams({ destination: specificDest, month: monthStr });
      if (holCode) qs.set('holiday', holCode);
      const sig = await apiReq('GET', `/api/v1/insights/route-signal?${qs.toString()}`);
      if (seq !== m6State.microSignalReqSeq) return;
      if (!sig || !sig.has_signal) {
        slot.setAttribute('hidden', '');
        return;
      }
      const he = isHe();
      slot.className = `m6-route-micro-signal tier-${sig.signal_tier}`;
      slot.innerHTML = `
        <span>${esc(he ? sig.message_he : sig.message_en)}</span>
        <button type="button" class="m6-btn-secondary" id="m6-micro-open-insights" style="min-height:28px;padding:0.15rem 0.55rem;font-size:0.78rem;">${he ? 'לכל התובנות ◂' : 'All Insights ▸'}</button>
      `;
      slot.removeAttribute('hidden');
      const openBtn = slot.querySelector('#m6-micro-open-insights');
      if (openBtn) openBtn.addEventListener('click', () => navigateToPath('/insights', 'micro_signal'));
    } catch (_e) {
      slot.setAttribute('hidden', '');
    }
  }

  // ------------------------------------------------------------------------
  // 9. Zero-Login Partner Share View (`/share/<token>`)
  // ------------------------------------------------------------------------
  async function renderPartnerShareView(token) {
    const viewEl = document.getElementById('m6-dedicated-view');
    if (!viewEl) return;
    const he = isHe();
    document.body.classList.add('m6-dedicated-active');
    viewEl.removeAttribute('hidden');
    viewEl.innerHTML = `<div class="share-view-shell"><div class="share-view-container"><div class="insights-card">${he ? 'טוען את רשימת החופשות המשותפת...' : 'Loading shared shortlist...'}</div></div></div>`;

    try {
      const data = await apiReq('GET', `/api/v1/share-links/${encodeURIComponent(token)}`);
      const items = data.items || [];
      const cardsHtml = items
        .map((it) => {
          const city = he ? it.destination_city_he : it.destination_city_en;
          return `
            <article class="m6-voucher-card">
              <div class="m6-voucher-top">
                <strong style="font-size:1.04rem;">${esc(city)} · <span class="m6-num" dir="ltr">${esc(it.origin_iata)} ⇄ ${esc(it.destination_iata)}</span></strong>
                <span class="m6-avail-pill m6-avail-${esc(it.live_availability_status || 'UNKNOWN')}">${esc(it.bonus_direction_coverage || '')}</span>
              </div>
              <div style="font-size:0.88rem;color:#334155;">
                <span class="m6-num" dir="ltr">${esc(it.departure_date)} → ${esc(it.return_date)}</span> · ${esc(it.trip_nights)} ${he ? 'לילות' : 'nights'}
                ${it.min_points_per_ticket ? `· 🎫 <span class="m6-num" dir="ltr">${Number(it.min_points_per_ticket).toLocaleString()}</span> ${he ? 'נק׳' : 'pts'}` : ''}
              </div>
              ${it.user_note ? `<div class="m6-luggage-note">🏷️ ${esc(it.user_note)}</div>` : ''}
              ${it.booking_deep_link_url ? `<div><a class="m6-btn-primary" href="${esc(it.booking_deep_link_url)}" target="_blank" rel="noopener noreferrer">✈️ ${he ? 'להזמנה באל על ↗' : 'Book on EL AL ↗'}</a></div>` : ''}
            </article>
          `;
        })
        .join('');

      viewEl.innerHTML = `
        <div class="share-view-shell" id="m6-partner-share-view">
          <div class="share-view-container">
            <header class="insights-hero">
              <div>
                <h2 style="margin:0;">🔗 ${esc(data.title || (he ? 'רשימת חופשות להשוואה' : 'Shared Vacation Shortlist'))}</h2>
                ${data.personal_note ? `<p style="margin:0.4rem 0 0;color:#78350F;">🏷️ ${esc(data.personal_note)}</p>` : ''}
              </div>
              <div style="display:flex;gap:0.45rem;">
                ${items.length >= 2 ? `<button type="button" class="m6-btn-primary" id="m6-share-compare-btn">⚖️ ${he ? 'טבלת השוואה' : 'Compare Table'}</button>` : ''}
                <button type="button" class="m6-btn-secondary" id="m6-share-open-planner">${he ? 'פתיחת מתכנן החופשות' : 'Open Planner'}</button>
              </div>
            </header>
            <div style="display:flex;flex-direction:column;gap:0.8rem;">${cardsHtml}</div>
          </div>
        </div>
      `;
      const cmp = viewEl.querySelector('#m6-share-compare-btn');
      if (cmp) cmp.addEventListener('click', () => openCompareMatrixModal(items));
      viewEl.querySelector('#m6-share-open-planner').addEventListener('click', () => navigateToPath('/'));
    } catch (_err) {
      viewEl.innerHTML = `
        <div class="share-view-shell">
          <div class="share-view-container" style="max-width:520px;margin-top:3rem;">
            <div class="insights-card" style="text-align:center;">
              <h3>${he ? 'קישור השיתוף פג תוקף או בוטל' : 'Share Link Expired or Revoked'}</h3>
              <p style="color:#475569;">${he ? 'הקישור אינו זמין עוד. ניתן לבקש קישור מעודכן או לתכנן חופשה חדשה ישירות באתר.' : 'This link is no longer available. You can plan a fresh trip directly on the site.'}</p>
              <button type="button" class="m6-btn-primary" id="m6-share-err-home">${he ? 'פתיחת מתכנן החופשות' : 'Open Vacation Planner'}</button>
            </div>
          </div>
        </div>
      `;
      const homeBtn = viewEl.querySelector('#m6-share-err-home');
      if (homeBtn) homeBtn.addEventListener('click', () => navigateToPath('/'));
    }
  }

  // ------------------------------------------------------------------------
  // 10. SPA Routing & Global Event Wiring
  // ------------------------------------------------------------------------
  function hideDedicatedView() {
    document.body.classList.remove('m6-dedicated-active');
    const viewEl = document.getElementById('m6-dedicated-view');
    if (viewEl) {
      viewEl.setAttribute('hidden', '');
      viewEl.innerHTML = '';
    }
    m6State.dedicatedView = null;
  }

  function routeFromPathname(entrySource) {
    const p = (window.location.pathname || '/').replace(/\/+$/, '') || '/';
    if (p === '/admin/analytics') {
      m6State.dedicatedView = 'admin_analytics';
      renderAdminAnalyticsView();
      return true;
    }
    if (p === '/insights') {
      m6State.dedicatedView = 'insights';
      renderInsightsView(entrySource || 'nav');
      return true;
    }
    if (p.startsWith('/share/') && p.length > '/share/'.length) {
      const token = decodeURIComponent(p.slice('/share/'.length));
      m6State.dedicatedView = 'share';
      renderPartnerShareView(token);
      return true;
    }
    hideDedicatedView();
    return false;
  }

  function navigateToPath(targetPath, entrySource) {
    try {
      if (window.location.pathname !== targetPath) {
        window.history.pushState(null, '', targetPath);
      }
    } catch (_e) {
      // ignore
    }
    closeOverlay();
    routeFromPathname(entrySource);
  }

  function bindGlobalUi() {
    document.addEventListener('click', (ev) => {
      const target = ev.target;
      if (!target || typeof target.closest !== 'function') return;

      if (target.closest('[data-m6-close="1"]')) {
        closeOverlay();
        return;
      }

      const favBtn = target.closest('.btn-save-favorite[data-proposal-idx]');
      if (favBtn) {
        ev.preventDefault();
        ev.stopPropagation();
        const b = bridge();
        const st = b && b.getState ? b.getState() : null;
        const idx = Number(favBtn.getAttribute('data-proposal-idx'));
        const prop = st && Array.isArray(st.visibleRenderableProposals) ? st.visibleRenderableProposals[idx] : null;
        handleFavoriteButtonClick(prop, favBtn);
        return;
      }

      if (target.closest('#btn-open-dossier') || target.closest('#btn-mobile-dock-dossier')) {
        ev.preventDefault();
        openDossierDrawer('favorites');
        return;
      }

      if (target.closest('#btn-open-insights') || target.closest('#btn-mobile-dock-insights')) {
        ev.preventDefault();
        navigateToPath('/insights', 'nav');
        return;
      }

      if (target.closest('#btn-open-admin-analytics')) {
        ev.preventDefault();
        navigateToPath('/admin/analytics', 'admin_panel');
        return;
      }
    });

    document.addEventListener('keydown', (ev) => {
      if (ev.key === 'Escape' && document.getElementById('m6-overlay-root') && document.getElementById('m6-overlay-root').innerHTML) {
        closeOverlay();
      }
    });

    window.addEventListener('popstate', () => {
      routeFromPathname('popstate');
    });
  }

  window.FVP_M6 = {
    onAuthLoaded() {
      refreshAccountShortlistAndAlerts(false);
      resumePendingOAuthIntentIfAny();
    },
    onProposalsRendered() {
      syncProposalFavoriteButtons();
      injectZeroBonusRadarCard();
      refreshInlineRouteMicroSignal();
    },
    onOpenProposal: recordOpenProposalBeacon,
    onOutboundBookingClick: recordOutboundBookingBeacon,
    openDossierDrawer,
    navigateToPath,
    sendBeaconEvent,
    refreshInlineRouteMicroSignal
  };

  document.addEventListener('DOMContentLoaded', () => {
    bindGlobalUi();
    routeFromPathname('direct');
  });
})();
