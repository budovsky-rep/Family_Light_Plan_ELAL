/**
 * Background Service Worker (`chrome_extension/background.js`)
 * Receives parsed El Al award flight rows from `content.js` on `elal.com/rbddataclients`
 * and POSTs them directly to the production Family Vacation Planner server.
 */

const DEFAULT_SERVER_URL = "https://bonusflights.co.il";
const LEGACY_SERVER_URL_RE = /^https?:\/\/(www\.)?breezyflights\.com$/i;

function resolveServerUrl(rawUrl) {
  const clean = String(rawUrl || "").trim().replace(/\/+$/, "");
  if (!clean || LEGACY_SERVER_URL_RE.test(clean)) {
    return DEFAULT_SERVER_URL;
  }
  return clean;
}

if (chrome.runtime && chrome.runtime.onInstalled) {
  chrome.runtime.onInstalled.addListener(() => {
    try {
      const keys = ["fvp_award_chart_server_url", "fvp_tuesday_server_url"];
      chrome.storage.local.get(keys, (res) => {
        if (!res) return;
        const updates = {};
        for (const k of keys) {
          if (typeof res[k] === "string" && LEGACY_SERVER_URL_RE.test(res[k].trim().replace(/\/+$/, ""))) {
            updates[k] = DEFAULT_SERVER_URL;
          }
        }
        if (Object.keys(updates).length > 0) {
          chrome.storage.local.set(updates);
        }
      });
    } catch (_err) {
      // Ignore storage migration errors
    }
  });
}

chrome.runtime.onMessage.addListener((msg, _sender, sendResponse) => {
  if (!msg || typeof msg.action !== "string") {
    return false;
  }

  if (msg.action === "SYNC_TUESDAY_DEAL") {
    const serverUrl = resolveServerUrl(msg.serverUrl);
    const rawText = typeof msg.rawText === "string" ? msg.rawText.trim() : "";
    const rawHtml = typeof msg.rawHtml === "string" ? msg.rawHtml.trim() : "";
    const sourceUrl =
      typeof msg.sourceUrl === "string" && msg.sourceUrl.trim()
        ? msg.sourceUrl.trim()
        : "https://www.elal.com/heb/frequentflyer/deals/weeklypoints/weekly_points";

    if (!rawText && !rawHtml) {
      sendResponse({ ok: false, error: "לא נמצא תוכן מבצע בעמוד" });
      return false;
    }

    const payloadBody = {
      source_url: sourceUrl,
      ingestion_method: "browser_extension"
    };
    if (rawText) payloadBody.raw_text = rawText;
    if (rawHtml) payloadBody.raw_html = rawHtml;
    if (typeof msg.dealDate === "string" && msg.dealDate.trim()) {
      payloadBody.deal_date = msg.dealDate.trim();
    }

    fetch(`${serverUrl}/api/v1/elal-tuesday-deal/sync`, {
      method: "POST",
      credentials: "omit",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payloadBody)
    })
      .then(async (resp) => {
        const text = await resp.text();
        let parsed = null;
        try {
          parsed = text ? JSON.parse(text) : null;
        } catch (_ignore) {
          parsed = null;
        }
        if (!resp.ok) {
          const errMsg = (parsed && parsed.error) || `HTTP ${resp.status}: ${text}`;
          const errCode = (parsed && parsed.error_code) || "SYNC_FAILED";
          sendResponse({ ok: false, error: errMsg, error_code: errCode });
          return;
        }
        sendResponse({
          ok: true,
          deal: parsed && parsed.deal ? parsed.deal : null,
          periods_count: parsed && parsed.periods_count ? parsed.periods_count : 0,
          economy_destinations_count:
            parsed && parsed.economy_destinations_count ? parsed.economy_destinations_count : 0,
          premium_destinations_count:
            parsed && parsed.premium_destinations_count ? parsed.premium_destinations_count : 0,
          business_destinations_count:
            parsed && parsed.business_destinations_count ? parsed.business_destinations_count : 0,
          total_destinations_count:
            parsed && parsed.total_destinations_count ? parsed.total_destinations_count : 0,
          available_cabins:
            parsed && Array.isArray(parsed.available_cabins) ? parsed.available_cabins : []
        });
      })
      .catch((err) => {
        sendResponse({ ok: false, error: String(err.message || err), error_code: "NETWORK_ERROR" });
      });

    return true;
  }

  if (msg.action === "SYNC_AWARD_CHART") {
    const serverUrl = resolveServerUrl(msg.serverUrl);
    const payload = msg.payload;
    const sourceUrl =
      typeof msg.sourceUrl === "string" && msg.sourceUrl.trim()
        ? msg.sourceUrl.trim()
        : "https://www.elal.com/heb/frequentflyer/awardtickets";

    if (!payload || typeof payload !== "object" || Array.isArray(payload)) {
      sendResponse({
        ok: false,
        error: "נתוני מחירון הנקודות חסרים או לא תקינים",
        error_code: "INVALID_PAYLOAD"
      });
      return false;
    }

    const payloadBody = {
      clubAirRates: payload,
      source_url: sourceUrl,
      ingestion_method: "browser_extension"
    };

    fetch(`${serverUrl}/api/v1/elal-award-chart/sync`, {
      method: "POST",
      credentials: "omit",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payloadBody)
    })
      .then(async (resp) => {
        const text = await resp.text();
        let parsed = null;
        try {
          parsed = text ? JSON.parse(text) : null;
        } catch (_ignore) {
          parsed = null;
        }
        if (!resp.ok) {
          const errMsg = (parsed && parsed.error) || `HTTP ${resp.status}: ${text}`;
          const errCode = (parsed && parsed.error_code) || "SYNC_FAILED";
          sendResponse({ ok: false, error: errMsg, error_code: errCode });
          return;
        }
        sendResponse({
          ok: true,
          chart: parsed && parsed.chart ? parsed.chart : null
        });
      })
      .catch((err) => {
        sendResponse({
          ok: false,
          error: String(err.message || err),
          error_code: "NETWORK_ERROR"
        });
      });

    return true;
  }

  if (msg.action === "SYNC_ELAL_COMPLETE") {
    const serverUrl = resolveServerUrl(msg.serverUrl);
    const bodyObj = {
      sync_mode: String(msg.syncMode || "all"),
      sync_source: String(msg.syncSource || "chrome_extension"),
      windows_total: Number(msg.windowsTotal || 0),
      windows_synced: Number(msg.windowsSynced || 0),
      records_synced: Number(msg.recordsSynced || 0)
    };
    fetch(`${serverUrl}/api/v1/elal-bonus/sync/complete`, {
      method: "POST",
      credentials: "omit",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(bodyObj)
    })
      .then(async (resp) => {
        const text = await resp.text();
        let parsed = null;
        try {
          parsed = text ? JSON.parse(text) : null;
        } catch (_ignore) {
          parsed = null;
        }
        if (!resp.ok) {
          sendResponse({
            ok: false,
            error: (parsed && parsed.error) || `HTTP ${resp.status}: ${text}`
          });
          return;
        }
        sendResponse({
          ok: true,
          completion: (parsed && parsed.completion) || null
        });
      })
      .catch((err) => {
        sendResponse({ ok: false, error: String(err.message || err) });
      });

    return true;
  }

  if (msg.action !== "SYNC_ELAL_ROWS") {
    return false;
  }

  const serverUrl = resolveServerUrl(msg.serverUrl);
  const rows = Array.isArray(msg.rows) ? msg.rows : [];
  const reconcileSlices = Array.isArray(msg.reconcileSlices) ? msg.reconcileSlices : [];

  if (rows.length === 0 && reconcileSlices.length === 0) {
    sendResponse({ ok: false, error: "לא נמצאו שורות טיסה בטבלה שעל המסך" });
    return false;
  }

  const sliceDests = reconcileSlices.flatMap((s) => Array.isArray(s.destinations) ? s.destinations : []);
  const dests = Array.from(
    new Set(
      (rows.length > 0
        ? rows.map((r) => String(r.destination_iata || "FCO").toUpperCase())
        : sliceDests.map((d) => String(d || "FCO").toUpperCase())
      ).filter(Boolean)
    )
  );
  if (dests.length === 0) dests.push("FCO");

  const dates = (
    rows.length > 0
      ? rows.map((r) => String(r.flight_date))
      : reconcileSlices.flatMap((s) => [String(s.start_date || ""), String(s.end_date || "")]).filter(Boolean)
  ).sort();
  const startDate = dates[0] || "2027-04-01";
  const endDate = dates[dates.length - 1] || startDate;

  const payloadBody = {
    origin: "TLV",
    destinations: dests,
    start_date: startDate,
    end_date: endDate,
    force_refresh: true
  };
  if (rows.length > 0) {
    payloadBody.rbd_payload = rows;
  }
  if (reconcileSlices.length > 0) {
    payloadBody.reconcile_slices = reconcileSlices;
  }

  fetch(`${serverUrl}/api/v1/elal-bonus/sync`, {
    method: "POST",
    credentials: "omit",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payloadBody)
  })
    .then(async (resp) => {
      if (!resp.ok) {
        const txt = await resp.text();
        throw new Error(`HTTP ${resp.status}: ${txt}`);
      }
      return resp.json();
    })
    .then((data) => {
      sendResponse({
        ok: true,
        records_synced: data.records_synced || rows.length,
        destinations: dests
      });
    })
    .catch((err) => {
      sendResponse({ ok: false, error: String(err.message || err) });
    });

  return true; // Keep async message channel open
});
