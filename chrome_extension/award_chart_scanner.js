/**
 * El Al Quarterly Award Chart Scanner (`chrome_extension/award_chart_scanner.js`)
 * Runs on `https://www.elal.com/heb/frequentflyer/awardtickets*` and
 * `https://www.elal.com/eng/frequentflyer/awardtickets*`.
 * Fetches the official `/api/bonusCal/getClubAirRates` JSON directly from the
 * user's real Chrome session on `www.elal.com` (passing WAAP naturally), validates
 * the response, and relays it to `background.js` (`SYNC_AWARD_CHART`) for syncing
 * to BonusFlights.
 */
(() => {
  "use strict";

  const DEFAULT_SERVER_URL = "https://bonusflights.co.il";
  const LEGACY_SERVER_URL_RE = /^https?:\/\/(www\.)?breezyflights\.com$/i;
  const STORAGE_KEY_SERVER = "fvp_award_chart_server_url";
  const PILL_ID = "fvp-award-chart-scanner-pill";
  const ELAL_RATES_API_PATH = "/api/bonusCal/getClubAirRates";
  const AWARD_CHART_URL_RE =
    /elal\.com\/(?:heb|eng)\/frequentflyer\/awardtickets/i;

  let syncInFlight = false;
  let userClosedWidget = false;

  function formatIsoDateDmy(isoStr) {
    const raw = String(isoStr || "").trim();
    const m = /^(\d{4})-(\d{2})-(\d{2})/.exec(raw);
    if (!m) return raw;
    return `${m[3]}.${m[2]}.${m[1]}`;
  }

  function validateClubAirRatesPayload(data) {
    if (!data || typeof data !== "object" || Array.isArray(data)) {
      return {
        ok: false,
        error: "תשובת אל על אינה בפורמט JSON תקין. נסו לרענן את העמוד ולנסות שוב."
      };
    }
    if (data.errorCode !== 0) {
      return {
        ok: false,
        error: `שרת אל על החזיר שגיאה (errorCode=${String(data.errorCode)}). נסו לרענן את העמוד.`
      };
    }
    const currentPrices = data.currentPrices;
    if (!Array.isArray(currentPrices) || currentPrices.length === 0) {
      return {
        ok: false,
        error: "לא נמצאו תקופות תוקף (currentPrices) במחירון הנקודות של אל על."
      };
    }
    const primaryGroup = currentPrices[0];
    if (
      !primaryGroup ||
      typeof primaryGroup !== "object" ||
      !Array.isArray(primaryGroup.records) ||
      primaryGroup.records.length === 0
    ) {
      return {
        ok: false,
        error: "רשימת היעדים במחירון הנקודות (currentPrices[0].records) ריקה."
      };
    }
    return {
      ok: true,
      destinationsCount: primaryGroup.records.length,
      saleStartDay: String(primaryGroup.saleStartDay || "").slice(0, 10),
      saleEndDay: String(primaryGroup.saleEndDay || "").slice(0, 10)
    };
  }

  function loadServerUrl(callback) {
    try {
      if (typeof chrome !== "undefined" && chrome.storage && chrome.storage.local) {
        chrome.storage.local.get([STORAGE_KEY_SERVER], (res) => {
          const raw = (res && res[STORAGE_KEY_SERVER]) || DEFAULT_SERVER_URL;
          const clean = String(raw).trim().replace(/\/+$/, "");
          if (!clean || LEGACY_SERVER_URL_RE.test(clean)) {
            saveServerUrl(DEFAULT_SERVER_URL);
            callback(DEFAULT_SERVER_URL);
            return;
          }
          callback(clean);
        });
        return;
      }
    } catch (_err) {
      // Fallback to default URL
    }
    callback(DEFAULT_SERVER_URL);
  }

  function saveServerUrl(url) {
    try {
      if (typeof chrome !== "undefined" && chrome.storage && chrome.storage.local) {
        chrome.storage.local.set({ [STORAGE_KEY_SERVER]: url });
      }
    } catch (_err) {
      // Ignore storage write errors
    }
  }

  function sendAwardChartToBackground(payload, serverUrl) {
    return new Promise((resolve) => {
      if (typeof chrome === "undefined" || !chrome.runtime || !chrome.runtime.sendMessage) {
        resolve({ ok: false, error: "chrome.runtime אינו זמין", error_code: "RUNTIME_UNAVAILABLE" });
        return;
      }
      chrome.runtime.sendMessage(
        {
          action: "SYNC_AWARD_CHART",
          serverUrl: serverUrl || DEFAULT_SERVER_URL,
          sourceUrl:
            (typeof window !== "undefined" && window.location && window.location.href) ||
            "https://www.elal.com/heb/frequentflyer/awardtickets",
          payload
        },
        (resp) => {
          if (chrome.runtime.lastError) {
            resolve({
              ok: false,
              error: chrome.runtime.lastError.message,
              error_code: "RUNTIME_ERROR"
            });
            return;
          }
          resolve(
            resp || {
              ok: false,
              error: "התקבלה תשובה ריקה מתהליך הרקע של התוסף",
              error_code: "EMPTY_RESPONSE"
            }
          );
        }
      );
    });
  }

  function setStatusMessage(text, tone) {
    const statusEl = document.getElementById("fvp-award-chart-status");
    if (!statusEl) return;
    statusEl.textContent = text;
    statusEl.style.color =
      tone === "ok" ? "#0C7A60" : tone === "err" ? "#B42318" : "#334E68";
  }

  function setPreviewMessage(text) {
    const previewEl = document.getElementById("fvp-award-chart-preview");
    if (!previewEl) return;
    previewEl.textContent = text;
  }

  function setSyncButtonBusy(busy) {
    const btn = document.getElementById("fvp-award-chart-sync-btn");
    if (!btn) return;
    btn.disabled = Boolean(busy);
    btn.style.opacity = busy ? "0.7" : "1";
    btn.style.cursor = busy ? "wait" : "pointer";
  }

  async function resolveActiveServerUrl() {
    return new Promise((resolve) => {
      const inputEl = document.getElementById("fvp-award-chart-server-input");
      if (inputEl && inputEl.value && inputEl.value.trim()) {
        const clean = inputEl.value.trim().replace(/\/+$/, "");
        saveServerUrl(clean);
        resolve(clean);
      } else {
        loadServerUrl(resolve);
      }
    });
  }

  async function fetchAndSyncAwardChart() {
    if (syncInFlight) return { ok: false, skipped: true };

    syncInFlight = true;
    setSyncButtonBusy(true);
    setStatusMessage("שואב את מחירון הנקודות הרשמי מאל על...", "info");

    try {
      const response = await fetch(ELAL_RATES_API_PATH, {
        credentials: "include",
        headers: { Accept: "application/json" }
      });

      if (!response.ok) {
        const errMsg = `שגיאה בקריאת מחירון אל על (HTTP ${response.status}). ודאו שהעמוד נטען במלואו ונסו שוב.`;
        setStatusMessage(errMsg, "err");
        return { ok: false, error: errMsg, error_code: "ELAL_HTTP_ERROR" };
      }

      let data = null;
      try {
        data = await response.json();
      } catch (_parseErr) {
        const errMsg = "תשובת אל על לא ניתנת לפענוח כ-JSON (ייתכן שנחסמה ע״י אבטחת האתר). רעננו את העמוד ונסו שוב.";
        setStatusMessage(errMsg, "err");
        return { ok: false, error: errMsg, error_code: "ELAL_JSON_ERROR" };
      }

      const validation = validateClubAirRatesPayload(data);
      if (!validation.ok) {
        setStatusMessage(validation.error, "err");
        return { ok: false, error: validation.error, error_code: "INVALID_ELAL_PAYLOAD" };
      }

      const validUntilPreview = validation.saleEndDay
        ? ` · בתוקף עד ${formatIsoDateDmy(validation.saleEndDay)}`
        : "";
      setPreviewMessage(`נמצאו ${validation.destinationsCount} יעדים במחירון אל על${validUntilPreview}`);
      setStatusMessage("מסנכרן את מחירון הנקודות ל-BonusFlights...", "info");

      const serverUrl = await resolveActiveServerUrl();
      const resp = await sendAwardChartToBackground(data, serverUrl);

      if (resp && resp.ok) {
        const chart = resp.chart && typeof resp.chart === "object" ? resp.chart : null;
        const count =
          (chart && Number(chart.destinations_count)) || validation.destinationsCount;
        const endDayRaw = (chart && chart.sale_end_day) || validation.saleEndDay;
        const endDayText = endDayRaw ? ` (בתוקף עד ${formatIsoDateDmy(endDayRaw)})` : "";
        setStatusMessage(`✓ סונכרנו ${count} יעדים${endDayText}`, "ok");
        return { ok: true, chart: chart || null };
      }

      const syncErr = `שגיאה בסנכרון לשרת: ${(resp && resp.error) || "נסו שוב בעוד רגע"}`;
      setStatusMessage(syncErr, "err");
      return {
        ok: false,
        error: syncErr,
        error_code: (resp && resp.error_code) || "SYNC_FAILED"
      };
    } catch (err) {
      const netErr = `שגיאת רשת בשאיבת המחירון: ${String((err && err.message) || err)}`;
      setStatusMessage(netErr, "err");
      return { ok: false, error: netErr, error_code: "NETWORK_ERROR" };
    } finally {
      syncInFlight = false;
      setSyncButtonBusy(false);
    }
  }

  function mountWidget() {
    if (typeof document === "undefined" || !document.body) return null;
    const existing = document.getElementById(PILL_ID);
    if (existing) return existing;

    const pill = document.createElement("aside");
    pill.id = PILL_ID;
    pill.setAttribute("dir", "rtl");
    pill.style.cssText = [
      "position:fixed",
      "inset-block-end:18px",
      "inset-inline-start:18px",
      "z-index:2147483640",
      "width:340px",
      "max-width:calc(100vw - 24px)",
      "background:#FFFFFF",
      "border:1px solid #D9C49B",
      "border-radius:14px",
      "box-shadow:0 12px 32px rgba(11,31,58,0.22)",
      "font-family:Heebo,Arial,sans-serif",
      "color:#0B1F3A",
      "padding:12px 14px",
      "font-size:13px",
      "line-height:1.45"
    ].join(";");

    pill.innerHTML = [
      '<div style="display:flex;align-items:center;justify-content:space-between;gap:8px;margin-block-end:8px;">',
      '  <div style="display:flex;align-items:center;gap:8px;">',
      '    <span style="display:inline-flex;align-items:center;justify-content:center;padding:2px 8px;border-radius:7px;background:#0B1F3A;color:#F7E3B5;font-weight:800;font-size:12px;">נק׳</span>',
      '    <strong style="font-size:14px;color:#0B1F3A;">BonusFlights · מחירון נקודות</strong>',
      "  </div>",
      '  <button type="button" id="fvp-award-chart-close" aria-label="סגירה" style="border:0;background:transparent;color:#486581;font-size:16px;cursor:pointer;padding:2px 6px;">✕</button>',
      "</div>",
      '<div id="fvp-award-chart-preview" style="font-size:12.5px;color:#243B53;margin-block-end:8px;">מוכן לסנכרון רבעוני של מחירון נקודות אל על הרשמי.</div>',
      '<div style="display:flex;gap:8px;align-items:center;margin-block-end:8px;">',
      '  <button type="button" id="fvp-award-chart-sync-btn" style="flex:1;border:0;border-radius:9px;background:#0B1F3A;color:#FFFFFF;font-weight:700;font-size:13px;padding:9px 12px;cursor:pointer;">🔄 סנכרן מחירון נקודות אל על ל-BonusFlights</button>',
      "</div>",
      '<details style="font-size:11.5px;color:#486581;">',
      '  <summary style="cursor:pointer;">הגדרות שרת יעד</summary>',
      '  <input id="fvp-award-chart-server-input" type="url" dir="ltr" style="width:100%;box-sizing:border-box;margin-block-start:6px;padding:5px 8px;border:1px solid #CBD5E1;border-radius:6px;font-size:12px;" />',
      "</details>",
      '<div id="fvp-award-chart-status" style="margin-block-start:6px;font-size:12px;font-weight:600;color:#334E68;"></div>'
    ].join("");

    document.body.appendChild(pill);

    const serverInput = document.getElementById("fvp-award-chart-server-input");
    loadServerUrl((url) => {
      if (serverInput) serverInput.value = url;
    });

    const closeBtn = document.getElementById("fvp-award-chart-close");
    if (closeBtn) {
      closeBtn.addEventListener("click", () => {
        userClosedWidget = true;
        pill.remove();
      });
    }

    const syncBtn = document.getElementById("fvp-award-chart-sync-btn");
    if (syncBtn) {
      syncBtn.addEventListener("click", () => {
        fetchAndSyncAwardChart();
      });
    }

    return pill;
  }

  if (typeof window !== "undefined") {
    window.__FVP_AWARD_CHART_SCANNER__ = {
      AWARD_CHART_URL_RE,
      ELAL_RATES_API_PATH,
      STORAGE_KEY_SERVER,
      PILL_ID,
      formatIsoDateDmy,
      validateClubAirRatesPayload,
      fetchAndSyncAwardChart,
      mountWidget
    };
  }

  // Only auto-mount when actually running on El Al's award tickets chart URL
  if (
    typeof window !== "undefined" &&
    window.location &&
    AWARD_CHART_URL_RE.test(String(window.location.href || ""))
  ) {
    mountWidget();

    if (typeof MutationObserver !== "undefined" && document.documentElement) {
      const obs = new MutationObserver(() => {
        if (!userClosedWidget && !document.getElementById(PILL_ID)) {
          mountWidget();
        }
      });
      obs.observe(document.documentElement, { childList: true, subtree: true });
    }
  }
})();
