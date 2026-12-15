// ==UserScript==
// @name         El Al Bonus Sync -> BonusFlights (iOS Safari)
// @namespace    https://bonusflights.co.il/
// @version      2.8.0
// @description  Safely scans El Al rbddataclients (Full Year, Holidays, Specific Date), Tuesday 50% Weekly Points deals, and Quarterly Award Chart (awardtickets) from iPhone Safari or Android/Shield TV Firefox (with #autosync= scheduled & chained suite support) and syncs directly to bonusflights.co.il.
// @match        https://www.elal.com/rbddataclients*
// @match        https://www.elal.com/heb/frequentflyer/deals/weeklypoints*
// @match        https://www.elal.com/heb/frequentflyer/point_party*
// @match        https://www.elal.com/heb/frequentflyer/awardtickets*
// @match        https://www.elal.com/eng/frequentflyer/awardtickets*
// @run-at       document-idle
// @grant        GM_xmlhttpRequest
// @grant        GM.xmlHttpRequest
// @grant        unsafeWindow
// @connect      bonusflights.co.il
// ==/UserScript==

(function () {
  "use strict";

  if (window.__fvpIosUserscriptLoaded) return;
  window.__fvpIosUserscriptLoaded = true;

  const SERVER_URL = "https://bonusflights.co.il";
  const SCRIPT_VERSION =
    (typeof GM_info !== "undefined" && GM_info && GM_info.script && GM_info.script.version) ||
    "2.8.0";
  const ELAL_RBD_API_URL =
    "https://www.elal.com/generalproxy/proxy/dpel/449/GeneralRestServices-GetRbdAvailability";

  const PAGE_WIN =
    typeof unsafeWindow !== "undefined" && unsafeWindow ? unsafeWindow : window;

  const MONTHS_MAP = {
    jan: "01", feb: "02", mar: "03", apr: "04", may: "05", jun: "06",
    jul: "07", aug: "08", sep: "09", oct: "10", nov: "11", dec: "12"
  };

  // All 70 supported destinations in DESTINATION_CATALOG
  const PRIORITY_IATAS = [
    "ATH", "LCA", "RHO", "PFO", "TBS",
    "FCO", "MXP", "VIE", "BUD", "PRG", "BER", "MUC",
    "LHR", "LTN", "CDG", "MAD", "BCN", "AMS",
    "BKK", "HKT", "NRT",
    "JFK", "EWR", "MIA", "FLL",
    "HER", "SKG", "CFU", "EFL", "JTR", "BUS", "TIV", "BEG",
    "OTP", "SOF", "WAW", "KRK",
    "VCE", "GVA", "FRA", "LIS", "NCE",
    "DXB", "LAX", "BOS",
    "SZG", "TIA", "ZRH", "BSL", "NAP", "VRN", "LYS", "OPO",
    "JMK", "PVK", "DBV", "ZAG", "LJU", "RMO", "SEZ",
    "EZE", "CAG", "CPH", "LAS", "RAK", "MRS", "DME", "SFO", "ICN", "VAR"
  ];
  const ALLOWED_IATA_SET = new Set(PRIORITY_IATAS);

  const TARGET_CABINS = [
    { name: "Economy", rbd: "E", reconcileCabin: "E" },
    { name: "Premium", rbd: "A", reconcileCabin: "A" },
    { name: "Business", rbd: "X", reconcileCabin: "I" }
  ];

  // 16×14-day Israeli Holiday & MoE School Vacation windows (UTC start/end dates before T21:00:00.000Z)
  const HOLIDAY_14D_WINDOWS = [
    ["חנוכה 2026 א'", "2026-12-01", "2026-12-15"],
    ["חנוכה 2026 ב'", "2026-12-06", "2026-12-20"],
    ["פורים 2027", "2027-03-16", "2027-03-30"],
    ["פסח 2027 א'", "2027-04-07", "2027-04-21"],
    ["פסח 2027 ב'", "2027-04-19", "2027-05-03"],
    ["יום העצמאות 2027", "2027-05-05", "2027-05-19"],
    ["שבועות 2027", "2027-06-04", "2027-06-18"],
    ["סוף יוני 2027", "2027-06-18", "2027-07-02"],
    ["יולי 2027 א'", "2027-07-02", "2027-07-16"],
    ["יולי 2027 ב'", "2027-07-16", "2027-07-30"],
    ["אוגוסט 2027 א'", "2027-07-30", "2027-08-13"],
    ["אוגוסט 2027 ב'", "2027-08-13", "2027-08-27"],
    ["סוף אוגוסט 2027", "2027-08-20", "2027-09-03"],
    ["ראש השנה וכיפור 2027", "2027-09-26", "2027-10-10"],
    ["סוכות 2027 א'", "2027-10-08", "2027-10-22"],
    ["סוכות 2027 ב'", "2027-10-15", "2027-10-29"]
  ];

  const DAY_MS = 86400000;
  const fmtDay = (ms) => new Date(ms).toISOString().slice(0, 10);
  const parseUtcIso = (iso) => Date.parse(`${String(iso).slice(0, 10)}T00:00:00Z`);

  let autoPilotRunning = false;
  let totalSyncedCount = 0;
  let lastSyncedSignature = "";
  let savedResumeState = null; // { modeChoice, customDateIso, startWindowIdx, totalWindows }
  let widgetCollapsed = false;
  let wakeLockSentinel = null;

  function sleep(ms) {
    return new Promise((resolve) => setTimeout(resolve, ms));
  }

  function randBetween(minMs, maxMs) {
    return minMs + Math.floor(Math.random() * (maxMs - minMs + 1));
  }

  async function acquireScreenWakeLock() {
    try {
      if (navigator.wakeLock && typeof navigator.wakeLock.request === "function") {
        wakeLockSentinel = await navigator.wakeLock.request("screen");
        wakeLockSentinel.addEventListener("release", () => {
          wakeLockSentinel = null;
        });
      }
    } catch (_err) {
      wakeLockSentinel = null;
    }
  }

  async function releaseScreenWakeLock() {
    try {
      if (wakeLockSentinel) {
        await wakeLockSentinel.release();
        wakeLockSentinel = null;
      }
    } catch (_err) {
      wakeLockSentinel = null;
    }
  }

  document.addEventListener("visibilitychange", () => {
    if (document.visibilityState === "visible" && autoPilotRunning && !wakeLockSentinel) {
      acquireScreenWakeLock();
    }
  });

  function buildFullYearRollingWindows(daysAhead) {
    const horizon = Math.max(14, Math.min(364, Number(daysAhead) || 350));
    const numWindows = Math.floor((horizon + 13) / 14);
    const now = new Date();
    const todayUtcDays = Math.floor(
      Date.UTC(now.getFullYear(), now.getMonth(), now.getDate()) / DAY_MS
    );
    const baseStartUtcMs = (todayUtcDays - 1) * DAY_MS;
    const out = [];
    for (let idx = 0; idx < numWindows; idx++) {
      const startUtcMs = baseStartUtcMs + 14 * idx * DAY_MS;
      const endUtcMs = startUtcMs + 14 * DAY_MS;
      const localStart = fmtDay(startUtcMs + DAY_MS);
      const localEnd = fmtDay(endUtcMs + DAY_MS);
      out.push({
        label: `חלון ${idx + 1}/${numWindows} (${localStart}..${localEnd})`,
        startIso: `${fmtDay(startUtcMs)}T21:00:00.000Z`,
        endIso: `${fmtDay(endUtcMs)}T21:00:00.000Z`,
        localStart: localStart,
        localEnd: localEnd
      });
    }
    return out;
  }

  function buildPlanForMode(modeChoice, customDateIso) {
    if (modeChoice === "date") {
      const cleanDate = /^\d{4}-\d{2}-\d{2}$/.test(String(customDateIso || "").trim())
        ? String(customDateIso).trim()
        : fmtDay(Date.now() + 14 * DAY_MS);
      const tMs = parseUtcIso(cleanDate);
      const sMs = tMs - DAY_MS;
      const eMs = sMs + 14 * DAY_MS;
      const locStart = fmtDay(sMs + DAY_MS);
      const locEnd = fmtDay(eMs + DAY_MS);
      return {
        modeTitle: `תאריך ממוקד (${locStart}..${locEnd})`,
        windows: [
          {
            label: `תאריך ממוקד (${locStart}..${locEnd})`,
            startIso: `${fmtDay(sMs)}T21:00:00.000Z`,
            endIso: `${fmtDay(eMs)}T21:00:00.000Z`,
            localStart: locStart,
            localEnd: locEnd
          }
        ],
        minDelayMs: 2600,
        maxDelayMs: 4000,
        cooldownEveryWindows: 0,
        cooldownMs: 0
      };
    }

    if (modeChoice === "holidays") {
      const nowMs = Date.now();
      const wins = HOLIDAY_14D_WINDOWS
        .filter(([, , eUtc]) => parseUtcIso(eUtc) > nowMs)
        .map(([lbl, sUtc, eUtc]) => ({
          label: lbl,
          startIso: `${sUtc}T21:00:00.000Z`,
          endIso: `${eUtc}T21:00:00.000Z`,
          localStart: fmtDay(parseUtcIso(sUtc) + DAY_MS),
          localEnd: fmtDay(parseUtcIso(eUtc) + DAY_MS)
        }));
      return {
        modeTitle: `כל חגי השנה (${wins.length} חלונות)`,
        windows: wins,
        minDelayMs: 2800,
        maxDelayMs: 4600,
        cooldownEveryWindows: 4,
        cooldownMs: 35000
      };
    }

    const windows = buildFullYearRollingWindows(350);
    return {
      modeTitle: `שנה מלאה (${windows.length} חלונות)`,
      windows: windows,
      minDelayMs: 3000,
      maxDelayMs: 5000,
      cooldownEveryWindows: 5,
      cooldownMs: 45000
    };
  }

  function parseElAlTableDate(rawDateStr) {
    if (!rawDateStr) return null;
    const s = String(rawDateStr).trim();
    const isoMatch = s.match(/(\d{4})-(\d{2})-(\d{2})/);
    if (isoMatch) return `${isoMatch[1]}-${isoMatch[2]}-${isoMatch[3]}`;

    const dmyMatch = s.match(/(\d{1,2})[\s\-]+([A-Za-z]{3,9})[\s\-]+(\d{4})/);
    if (dmyMatch) {
      const day = String(dmyMatch[1]).padStart(2, "0");
      const monPrefix = dmyMatch[2].slice(0, 3).toLowerCase();
      const mon = MONTHS_MAP[monPrefix];
      const year = dmyMatch[3];
      if (mon) return `${year}-${mon}-${day}`;
    }
    return null;
  }

  function extractHhMm(rawTime) {
    if (!rawTime) return null;
    let s = String(rawTime).trim();
    if (s.includes("T")) {
      s = s.split("T")[1].trim();
    }
    if (s.length >= 5 && s[2] === ":") {
      return s.slice(0, 5);
    }
    return null;
  }

  function parseJsonIfNeeded(rawJsonOrObj) {
    if (!rawJsonOrObj) return null;
    if (typeof rawJsonOrObj === "string") {
      try {
        return JSON.parse(rawJsonOrObj);
      } catch (_e) {
        return null;
      }
    }
    return typeof rawJsonOrObj === "object" ? rawJsonOrObj : null;
  }

  function extractRowsFromAccumulatedOutput(rawJsonOrObj) {
    const extractedRows = [];
    try {
      const data = parseJsonIfNeeded(rawJsonOrObj);
      if (!data || !data.AccumulatedOutput) return extractedRows;
      const rawRs = data.AccumulatedOutput.resultSet;
      const rsList = Array.isArray(rawRs)
        ? rawRs
        : rawRs && typeof rawRs === "object"
          ? [rawRs]
          : [];

      for (const rs of rsList) {
        if (!rs || typeof rs !== "object") continue;
        const rawRec = rs.Record;
        const records = Array.isArray(rawRec)
          ? rawRec
          : rawRec && typeof rawRec === "object"
            ? [rawRec]
            : [];

        for (const rec of records) {
          if (!rec || typeof rec !== "object") continue;
          const availRaw = String(rec.NewAvailability || "0").trim();
          const availClean = availRaw.endsWith("+") ? availRaw.slice(0, -1).trim() : availRaw;
          const avail = parseInt(availClean, 10);
          if (isNaN(avail) || avail <= 0) continue;

          const route = String(rec.SegmentRoute || "").trim().toUpperCase();
          if (route.length !== 6) continue;
          const orig = route.slice(0, 3);
          const dest = route.slice(3, 6);
          const routeDest = orig === "TLV" ? dest : orig;
          if (!ALLOWED_IATA_SET.has(routeDest)) continue;

          const fDate = String(rec.SegmentDepDate || "").slice(0, 10);
          if (!/^\d{4}-\d{2}-\d{2}$/.test(fDate)) continue;
          const carrier = String(rec.FlightCarrier || "LY").trim().toUpperCase();
          const numPart = String(rec.FlightNumber || "").trim();
          const rbdCode = String(rec.RBD || "E").trim().toUpperCase();
          const isEconRbd = rbdCode === "E" || rbdCode === "U";
          const isPremRbd = rbdCode === "A" || rbdCode === "P" || rbdCode === "R";
          const isBizRbd = rbdCode === "X" || rbdCode === "I" || rbdCode === "W" || rbdCode === "BUSINESS";
          if (!isEconRbd && !isPremRbd && !isBizRbd) continue;

          const depHhMm = extractHhMm(rec.SegmentDepTime);
          const arrHhMm = extractHhMm(rec.SegmentArrTime);

          extractedRows.push({
            destination_iata: routeDest,
            direction: dest === "TLV" ? "INBOUND" : "OUTBOUND",
            flight_number: `${carrier}${numPart}`,
            flight_date: fDate,
            economy_seats: isEconRbd ? availRaw : 0,
            premium_seats: isPremRbd ? availRaw : 0,
            business_seats: isBizRbd ? availRaw : 0,
            departure_time_local: depHhMm,
            arrival_time_local: arrHhMm,
            SegmentRoute: route,
            SegmentDepDate: rec.SegmentDepDate,
            SegmentDepTime: rec.SegmentDepTime || (depHhMm ? `${fDate}T${depHhMm}:00` : null),
            SegmentArrTime: rec.SegmentArrTime || (arrHhMm ? `${fDate}T${arrHhMm}:00` : null),
            FlightCarrier: carrier,
            FlightNumber: numPart,
            RBD: rbdCode,
            NewAvailability: rec.NewAvailability
          });
        }
      }
    } catch (_err) {}
    return extractedRows;
  }

  function isTransientGatewayFailure(batchRes) {
    if (!batchRes) return false;
    const st = Number(batchRes.status || 0);
    const reason = String(batchRes.reason || "").toUpperCase();
    if (st === 502 || st === 503 || st === 504) return true;
    if (st === 0 && (reason.includes("TIMEOUT") || reason === "AJAX_ERROR" || reason === "ABORTED")) {
      return true;
    }
    return false;
  }

  function buildAllDirectionalSegments(destinations) {
    const segs = [];
    for (const d of destinations) {
      if (!ALLOWED_IATA_SET.has(d)) continue;
      segs.push({ org: "TLV", dest: d });
      segs.push({ org: d, dest: "TLV" });
    }
    return segs;
  }

  function fetchElAlBatch(startIso, endIso, rbdCode, segments) {
    const reqPayload = JSON.stringify({
      input: {
        startDate: startIso,
        endDate: endIso,
        rbd: rbdCode,
        seg: segments
      }
    });

    // Prefer page's jQuery $.ajax when accessible (identical headers/session to manual search)
    if (PAGE_WIN.$ && typeof PAGE_WIN.$.ajax === "function") {
      return new Promise((resolve) => {
        let settled = false;
        const done = (val) => {
          if (settled) return;
          settled = true;
          resolve(val);
        };

        const timer = setTimeout(() => {
          done({ okOut: false, status: 0, reason: "TIMEOUT", rows: [] });
        }, 29000);

        PAGE_WIN.$.ajax({
          url: ELAL_RBD_API_URL,
          type: "POST",
          contentType: "application/json",
          data: reqPayload,
          timeout: 26000,
          success: function (res) {
            clearTimeout(timer);
            const parsed = parseJsonIfNeeded(res);
            if (!parsed || !("AccumulatedOutput" in parsed)) {
              done({ okOut: false, status: 200, reason: "REBLAZE_OR_INVALID_BODY", rows: [] });
              return;
            }
            done({
              okOut: true,
              status: 200,
              rows: extractRowsFromAccumulatedOutput(parsed)
            });
          },
          error: function (xhr, status, err) {
            clearTimeout(timer);
            done({
              okOut: false,
              status: xhr ? xhr.status : 0,
              reason: String(err || status || "AJAX_ERROR"),
              rows: []
            });
          }
        });
      });
    }

    // Fallback: native same-origin fetch on elal.com
    const controller = typeof AbortController !== "undefined" ? new AbortController() : null;
    const timer = setTimeout(() => {
      if (controller) controller.abort();
    }, 26000);

    return fetch(ELAL_RBD_API_URL, {
      method: "POST",
      credentials: "same-origin",
      headers: {
        "Content-Type": "application/json",
        "X-Requested-With": "XMLHttpRequest"
      },
      body: reqPayload,
      signal: controller ? controller.signal : undefined
    })
      .then(async (resp) => {
        clearTimeout(timer);
        if (!resp.ok) {
          return {
            okOut: false,
            status: resp.status,
            reason: `HTTP_${resp.status}`,
            rows: []
          };
        }
        const txt = await resp.text();
        const parsed = parseJsonIfNeeded(txt);
        if (!parsed || !("AccumulatedOutput" in parsed)) {
          return { okOut: false, status: 200, reason: "REBLAZE_OR_INVALID_BODY", rows: [] };
        }
        return {
          okOut: true,
          status: 200,
          rows: extractRowsFromAccumulatedOutput(parsed)
        };
      })
      .catch((err) => {
        clearTimeout(timer);
        const msg = String((err && err.name === "AbortError" ? "TIMEOUT" : err && err.message) || err);
        return { okOut: false, status: 0, reason: msg, rows: [] };
      });
  }

  function postJsonWithGmXhr(url, payloadStr) {
    const gmXhr =
      typeof GM !== "undefined" && typeof GM.xmlHttpRequest === "function"
        ? GM.xmlHttpRequest
        : typeof GM_xmlhttpRequest === "function"
          ? GM_xmlhttpRequest
          : null;

    if (!gmXhr) return Promise.resolve(null);

    return new Promise((resolve) => {
      let settled = false;
      const done = (val) => {
        if (settled) return;
        settled = true;
        resolve(val);
      };

      try {
        const ret = gmXhr({
          method: "POST",
          url: url,
          headers: { "Content-Type": "application/json" },
          data: payloadStr,
          anonymous: true,
          timeout: 30000,
          onload: (res) => {
            const st = Number(res && res.status ? res.status : 0);
            const bodyTxt = String((res && res.responseText) || "");
            if (st >= 200 && st < 300) {
              done({ ok: true, data: parseJsonIfNeeded(bodyTxt) || {} });
            } else {
              done({ ok: false, error: `HTTP ${st}: ${bodyTxt.slice(0, 200)}` });
            }
          },
          onerror: (err) => {
            done({
              ok: false,
              fallbackAllowed: true,
              error: String((err && (err.error || err.statusText || err.message)) || "GM_XHR_ERROR")
            });
          },
          ontimeout: () => {
            done({ ok: false, error: "Server upload timeout (30s)" });
          }
        });
        // Some Userscript engines also return a Promise from GM.xmlHttpRequest
        if (ret && typeof ret.then === "function") {
          ret
            .then((res) => {
              if (!res || settled) return;
              const st = Number(res.status || 0);
              const bodyTxt = String(res.responseText || "");
              if (st >= 200 && st < 300) {
                done({ ok: true, data: parseJsonIfNeeded(bodyTxt) || {} });
              } else if (st > 0) {
                done({ ok: false, error: `HTTP ${st}: ${bodyTxt.slice(0, 200)}` });
              }
            })
            .catch((err) => {
              done({
                ok: false,
                fallbackAllowed: true,
                error: String((err && err.message) || err || "GM_XHR_REJECTED")
              });
            });
        }
      } catch (err) {
        done({
          ok: false,
          fallbackAllowed: true,
          error: String((err && err.message) || err)
        });
      }
    });
  }

  async function sendRowsToServerPromise(rows, reconcileSlices) {
    const hasRows = Array.isArray(rows) && rows.length > 0;
    const hasSlices = Array.isArray(reconcileSlices) && reconcileSlices.length > 0;
    if (!hasRows && !hasSlices) {
      return { ok: true, records_synced: 0, destinations: [] };
    }

    const sliceDests = hasSlices
      ? reconcileSlices.flatMap((s) => (Array.isArray(s.destinations) ? s.destinations : []))
      : [];
    const dests = Array.from(
      new Set(
        (hasRows
          ? rows.map((r) => String(r.destination_iata || "FCO").toUpperCase())
          : sliceDests.map((d) => String(d || "FCO").toUpperCase())
        ).filter(Boolean)
      )
    );
    if (dests.length === 0) dests.push("FCO");

    const dates = (
      hasRows
        ? rows.map((r) => String(r.flight_date))
        : reconcileSlices
            .flatMap((s) => [String(s.start_date || ""), String(s.end_date || "")])
            .filter(Boolean)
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
    if (hasRows) {
      payloadBody.rbd_payload = rows;
    }
    if (hasSlices) {
      payloadBody.reconcile_slices = reconcileSlices;
    }

    const endpointUrl = `${SERVER_URL}/api/v1/elal-bonus/sync`;
    const payloadStr = JSON.stringify(payloadBody);

    // 1. Prefer GM.xmlHttpRequest (bypasses any El Al CSP connect-src / CORS restrictions)
    const gmRes = await postJsonWithGmXhr(endpointUrl, payloadStr);
    if (gmRes && gmRes.ok) {
      return {
        ok: true,
        records_synced: (gmRes.data && gmRes.data.records_synced) || rows.length,
        destinations: dests
      };
    }
    if (gmRes && !gmRes.fallbackAllowed) {
      return { ok: false, error: gmRes.error };
    }

    // 2. Fallback to CORS fetch (bonusflights.co.il allows Access-Control-Allow-Origin: * with credentials: "omit")
    try {
      const resp = await fetch(endpointUrl, {
        method: "POST",
        credentials: "omit",
        headers: { "Content-Type": "application/json" },
        body: payloadStr
      });
      if (!resp.ok) {
        const txt = await resp.text();
        return { ok: false, error: `HTTP ${resp.status}: ${txt.slice(0, 200)}` };
      }
      const data = await resp.json();
      return {
        ok: true,
        records_synced: data.records_synced || rows.length,
        destinations: dests
      };
    } catch (err) {
      return { ok: false, error: String((err && err.message) || err) };
    }
  }

  async function sendSyncCompletionToServer(opts) {
    const endpointUrl = `${SERVER_URL}/api/v1/elal-bonus/sync/complete`;
    const payloadStr = JSON.stringify({
      sync_mode: (opts && opts.syncMode) || "all",
      sync_source: (opts && opts.syncSource) || "ios_userscript",
      windows_total: Number((opts && opts.windowsTotal) || 0),
      windows_synced: Number((opts && opts.windowsSynced) || 0),
      records_synced: Number((opts && opts.recordsSynced) || 0)
    });

    const gmRes = await postJsonWithGmXhr(endpointUrl, payloadStr);
    if (gmRes && gmRes.ok) {
      return { ok: true, completion: (gmRes.data && gmRes.data.completion) || null };
    }
    if (gmRes && !gmRes.fallbackAllowed) {
      return { ok: false, error: gmRes.error };
    }

    try {
      const resp = await fetch(endpointUrl, {
        method: "POST",
        credentials: "omit",
        headers: { "Content-Type": "application/json" },
        body: payloadStr
      });
      const txt = await resp.text();
      const parsed = parseJsonIfNeeded(txt) || {};
      if (!resp.ok) {
        return { ok: false, error: parsed.error || `HTTP ${resp.status}: ${txt.slice(0, 200)}` };
      }
      return { ok: true, completion: parsed.completion || null };
    } catch (err) {
      return { ok: false, error: String((err && err.message) || err) };
    }
  }

  function detectSelectedCabinOnPage() {
    const selects = Array.from(document.querySelectorAll("select"));
    for (const sel of selects) {
      const val = (sel.value || "").toLowerCase();
      const txt = (
        sel.options && sel.selectedIndex >= 0 ? sel.options[sel.selectedIndex].text : ""
      ).toLowerCase();
      const combined = `${val} ${txt}`;
      if (combined.includes("business") || combined.includes("עסקים")) return "BUSINESS";
      if (combined.includes("premium") || combined.includes("פרימיום")) return "PREMIUM";
      if (combined.includes("economy") || combined.includes("תיירים")) return "ECONOMY";
    }
    return "ECONOMY";
  }

  function extractVisibleTableRows(explicitCabinUpper) {
    const cabin = explicitCabinUpper || detectSelectedCabinOnPage();
    const extracted = [];
    const trList = Array.from(document.querySelectorAll("table tr, .table tr, [role='row']"));

    for (const tr of trList) {
      const cells = Array.from(tr.querySelectorAll("td, [role='cell']")).map((c) =>
        (c.innerText || c.textContent || "").trim()
      );
      if (cells.length >= 7) {
        const rowDate = parseElAlTableDate(cells[3]);
        if (!rowDate) continue;

        const outFlight = cells[0].replace(/\s+/g, "");
        const outRoute = cells[1].replace(/\s+/g, "").toUpperCase();
        const outAvailRaw = cells[2].trim();
        const outAvail = parseInt(outAvailRaw, 10);
        if (outFlight && outRoute.includes("-") && !isNaN(outAvail) && outAvail > 0) {
          const [orig, dest] = outRoute.split("-");
          const routeDest = orig === "TLV" ? dest : orig;
          if (ALLOWED_IATA_SET.has(routeDest)) {
            extracted.push({
              destination_iata: routeDest,
              direction: dest === "TLV" ? "INBOUND" : "OUTBOUND",
              flight_number: outFlight,
              flight_date: rowDate,
              economy_seats: cabin === "ECONOMY" ? outAvailRaw : 0,
              premium_seats: cabin === "PREMIUM" ? outAvailRaw : 0,
              business_seats: cabin === "BUSINESS" ? outAvailRaw : 0
            });
          }
        }

        const inFlight = cells[4].replace(/\s+/g, "");
        const inRoute = cells[5].replace(/\s+/g, "").toUpperCase();
        const inAvailRaw = cells[6].trim();
        const inAvail = parseInt(inAvailRaw, 10);
        if (inFlight && inRoute.includes("-") && !isNaN(inAvail) && inAvail > 0) {
          const [orig, dest] = inRoute.split("-");
          const routeDest = orig === "TLV" ? dest : orig;
          if (ALLOWED_IATA_SET.has(routeDest)) {
            extracted.push({
              destination_iata: routeDest,
              direction: dest === "TLV" ? "INBOUND" : "OUTBOUND",
              flight_number: inFlight,
              flight_date: rowDate,
              economy_seats: cabin === "ECONOMY" ? inAvailRaw : 0,
              premium_seats: cabin === "PREMIUM" ? inAvailRaw : 0,
              business_seats: cabin === "BUSINESS" ? inAvailRaw : 0
            });
          }
        }
      }
    }
    return extracted;
  }

  function installPassiveXhrHook() {
    try {
      const XhrCtor = PAGE_WIN.XMLHttpRequest;
      if (!XhrCtor || !XhrCtor.prototype || PAGE_WIN.__fvpIosXhrHooked) return;
      PAGE_WIN.__fvpIosXhrHooked = true;

      const origOpen = XhrCtor.prototype.open;
      const origSend = XhrCtor.prototype.send;

      XhrCtor.prototype.open = function (_method, url) {
        this.__fvpUrl = String(url || "");
        return origOpen.apply(this, arguments);
      };

      XhrCtor.prototype.send = function () {
        const urlStr = String(this.__fvpUrl || "");
        if (urlStr.includes("GetRbdAvailability")) {
          this.addEventListener("load", function () {
            try {
              if (!autoPilotRunning && this.responseText) {
                const rows = extractRowsFromAccumulatedOutput(this.responseText);
                if (rows.length > 0) {
                  sendRowsToServerPromise(rows).then((resp) => {
                    if (resp && resp.ok) {
                      totalSyncedCount += Number(resp.records_synced || rows.length);
                    }
                  });
                }
              }
            } catch (_e) {}
          });
        }
        return origSend.apply(this, arguments);
      };
    } catch (_err) {}
  }

  function syncVisibleRowsPassive() {
    if (autoPilotRunning) return;
    const rows = extractVisibleTableRows();
    if (rows.length === 0) return;
    const sig = JSON.stringify(rows);
    if (sig === lastSyncedSignature) return;
    lastSyncedSignature = sig;

    const statusEl = document.getElementById("fvp-sync-status");
    sendRowsToServerPromise(rows).then((resp) => {
      if (resp && resp.ok) {
        totalSyncedCount += Number(resp.records_synced || rows.length);
        if (statusEl) {
          statusEl.textContent = `✅ סונכרנו אוטומטית ${resp.records_synced} טיסות (${(resp.destinations || []).join(", ")}) לשרת!`;
        }
      }
    });
  }

  function updateButtonLabelForSelection() {
    if (autoPilotRunning) return;
    const btnEl = document.getElementById("fvp-sync-btn");
    const badgePillEl = document.getElementById("fvp-mode-pill");
    const modeSelectEl = document.getElementById("fvp-mode-select");
    const dateRowEl = document.getElementById("fvp-date-row");
    const resumeBtnEl = document.getElementById("fvp-resume-btn");
    if (!btnEl || !modeSelectEl) return;

    const val = modeSelectEl.value;
    if (dateRowEl) {
      dateRowEl.style.display = val === "date" ? "flex" : "none";
    }

    if (val === "date") {
      btnEl.textContent = "🎯 סנכרן תאריך נבחר לכל היעדים (~50 שנ')";
      if (badgePillEl) badgePillEl.textContent = "9 בקשות";
    } else if (val === "holidays") {
      btnEl.textContent = "🏖️ סנכרן את כל חגי וחופשות השנה (~17 דק')";
      if (badgePillEl) badgePillEl.textContent = "16 חלונות";
    } else {
      btnEl.textContent = "🌍 סנכרן שנה מלאה בקצב בטוח (~28 דק')";
      if (badgePillEl) badgePillEl.textContent = "25 חלונות";
    }
    btnEl.style.background = "#10b981";

    if (resumeBtnEl) {
      if (savedResumeState && savedResumeState.startWindowIdx < savedResumeState.totalWindows) {
        resumeBtnEl.style.display = "block";
        resumeBtnEl.textContent = `▶️ המשך מאיפה שעצר (חלון ${savedResumeState.startWindowIdx + 1}/${savedResumeState.totalWindows})`;
      } else {
        resumeBtnEl.style.display = "none";
      }
    }
  }

  async function queryDestinationsWith502SplitFallback(
    batchDests,
    win,
    cabinObj,
    minDelayMs,
    maxDelayMs,
    statusEl
  ) {
    const segments = buildAllDirectionalSegments(batchDests);
    const firstRes = await fetchElAlBatch(win.startIso, win.endIso, cabinObj.rbd, segments);
    if (firstRes && firstRes.okOut) {
      return {
        ok: true,
        rows: Array.isArray(firstRes.rows) ? firstRes.rows : [],
        slices: [
          {
            destinations: batchDests,
            start_date: win.localStart,
            end_date: win.localEnd,
            cabins: [cabinObj.reconcileCabin || cabinObj.rbd]
          }
        ]
      };
    }

    if (!isTransientGatewayFailure(firstRes) || batchDests.length <= 4 || !autoPilotRunning) {
      return {
        ok: false,
        status: firstRes ? firstRes.status : 0,
        reason: firstRes ? firstRes.reason : "UNKNOWN"
      };
    }

    if (statusEl) {
      statusEl.textContent = `⏳ שגיאת שער זמנית באל על (${firstRes.status || firstRes.reason}) — ממתין 10 שנ' ומפצל את המקבץ לחצי...`;
    }
    await sleep(10000);
    if (!autoPilotRunning) {
      return { ok: false, status: 0, reason: "STOPPED" };
    }

    const mid = Math.ceil(batchDests.length / 2);
    const subBatches = [batchDests.slice(0, mid), batchDests.slice(mid)];
    const combinedRows = [];
    const combinedSlices = [];

    for (let sIdx = 0; sIdx < subBatches.length; sIdx++) {
      if (!autoPilotRunning) return { ok: false, status: 0, reason: "STOPPED" };
      const subDests = subBatches[sIdx];
      const subSegs = buildAllDirectionalSegments(subDests);
      const subRes = await fetchElAlBatch(win.startIso, win.endIso, cabinObj.rbd, subSegs);
      if (!subRes || !subRes.okOut) {
        return {
          ok: false,
          status: subRes ? subRes.status : 0,
          reason: subRes ? subRes.reason : "RETRY_FAILED"
        };
      }
      if (Array.isArray(subRes.rows) && subRes.rows.length > 0) {
        combinedRows.push(...subRes.rows);
      }
      combinedSlices.push({
        destinations: subDests,
        start_date: win.localStart,
        end_date: win.localEnd,
        cabins: [cabinObj.reconcileCabin || cabinObj.rbd]
      });
      if (sIdx + 1 < subBatches.length) {
        await sleep(randBetween(minDelayMs, maxDelayMs));
      }
    }

    return { ok: true, rows: combinedRows, slices: combinedSlices };
  }

  async function runAutoPilot(useSavedResume = false) {
    const statusEl = document.getElementById("fvp-sync-status");
    const btnEl = document.getElementById("fvp-sync-btn");
    const modeSelectEl = document.getElementById("fvp-mode-select");
    const dateInputEl = document.getElementById("fvp-target-date");
    const resumeBtnEl = document.getElementById("fvp-resume-btn");

    if (autoPilotRunning) {
      autoPilotRunning = false;
      await releaseScreenWakeLock();
      updateButtonLabelForSelection();
      if (statusEl) {
        statusEl.textContent = `⏸️ הסריקה נעצרה לבקשתך. סה"כ סונכרנו ${totalSyncedCount} טיסות לשרת (ניתן להמשיך מאותה נקודה).`;
      }
      return;
    }

    try {
      autoPilotRunning = true;
      await acquireScreenWakeLock();
      if (resumeBtnEl) resumeBtnEl.style.display = "none";
      if (btnEl) {
        btnEl.textContent = "⏹️ עצור סנכרון בטוח";
        btnEl.style.background = "#ef4444";
      }

      const rawChoice =
        useSavedResume && savedResumeState
          ? savedResumeState.modeChoice
          : modeSelectEl
            ? modeSelectEl.value
            : "all";
      const modeChoice =
        rawChoice === "date" || rawChoice === "holidays" ? rawChoice : "all";
      const customDateIso =
        useSavedResume && savedResumeState
          ? savedResumeState.customDateIso
          : dateInputEl
            ? dateInputEl.value
            : "";

      const plan = buildPlanForMode(modeChoice, customDateIso);
      const activeWindows = plan.windows;
      const startWindowIdx =
        useSavedResume && savedResumeState ? Math.max(0, savedResumeState.startWindowIdx) : 0;

      const pageOptionCodes = new Set();
      document.querySelectorAll("select option").forEach((opt) => {
        const raw = `${opt.value || ""} ${opt.textContent || ""}`.toUpperCase();
        (raw.match(/\b[A-Z]{3}\b/g) || []).forEach((c) => pageOptionCodes.add(c));
      });
      const activeIatas =
        pageOptionCodes.size >= 15
          ? PRIORITY_IATAS.filter((c) => pageOptionCodes.has(c))
          : PRIORITY_IATAS.slice();
      const targetIatas = activeIatas.length > 0 ? activeIatas : PRIORITY_IATAS.slice();

      const batchSize = modeChoice === "date" ? 25 : 20;
      const destBatches = [];
      for (let i = 0; i < targetIatas.length; i += batchSize) {
        destBatches.push(targetIatas.slice(i, i + batchSize));
      }

      let abortedOnError = false;

      for (
        let wIdx = startWindowIdx;
        wIdx < activeWindows.length && autoPilotRunning && !abortedOnError;
        wIdx++
      ) {
        if (
          plan.cooldownEveryWindows > 0 &&
          wIdx > startWindowIdx &&
          (wIdx - startWindowIdx) % plan.cooldownEveryWindows === 0
        ) {
          const totalSec = Math.round(plan.cooldownMs / 1000);
          for (let rem = totalSec; rem > 0 && autoPilotRunning; rem--) {
            if (statusEl) {
              statusEl.textContent = `☕ הפסקת התרעננות אוטומטית למניעת חסימה (${rem} שנ')... עד כה סונכרנו ${totalSyncedCount} טיסות.`;
            }
            await sleep(1000);
          }
          if (!autoPilotRunning) {
            savedResumeState = {
              modeChoice,
              customDateIso,
              startWindowIdx: wIdx,
              totalWindows: activeWindows.length
            };
            break;
          }
        }

        const win = activeWindows[wIdx];
        const windowRows = [];
        const windowSlices = [];

        for (const cabinObj of TARGET_CABINS) {
          if (!autoPilotRunning || abortedOnError) break;

          if (statusEl) {
            statusEl.textContent = `🛡️ ${plan.modeTitle} · חלון [${wIdx + 1}/${activeWindows.length}] (${win.localStart}..${win.localEnd}) | ${cabinObj.name} (${cabinObj.rbd})...`;
          }

          for (const batchDests of destBatches) {
            if (!autoPilotRunning) break;
            const batchOutcome = await queryDestinationsWith502SplitFallback(
              batchDests,
              win,
              cabinObj,
              plan.minDelayMs,
              plan.maxDelayMs,
              statusEl
            );

            if (!batchOutcome.ok) {
              savedResumeState = {
                modeChoice,
                customDateIso,
                startWindowIdx: wIdx,
                totalWindows: activeWindows.length
              };
              if (batchOutcome.reason !== "STOPPED") {
                abortedOnError = true;
                if (statusEl) {
                  const errDetail = batchOutcome.status
                    ? `${batchOutcome.status}${batchOutcome.reason ? ` · ${batchOutcome.reason}` : ""}`
                    : String(batchOutcome.reason || "UNKNOWN");
                  statusEl.textContent = `⚠️ עצירה בטוחה בחלון ${wIdx + 1}/${activeWindows.length} · ${cabinObj.name} (${cabinObj.rbd}) (סטטוס ${errDetail}). כל מה שנסרק נשמר — אפשר להמשיך בלחיצה!`;
                }
              }
              break;
            }

            windowSlices.push(...batchOutcome.slices);
            if (batchOutcome.rows.length > 0) {
              windowRows.push(...batchOutcome.rows);
            }

            await sleep(randBetween(plan.minDelayMs, plan.maxDelayMs));
          }
        }

        if (!abortedOnError && (windowRows.length > 0 || windowSlices.length > 0)) {
          const syncResp = await sendRowsToServerPromise(windowRows, windowSlices);
          if (syncResp && syncResp.ok) {
            totalSyncedCount += Number(syncResp.records_synced || windowRows.length);
          } else {
            savedResumeState = {
              modeChoice,
              customDateIso,
              startWindowIdx: wIdx,
              totalWindows: activeWindows.length
            };
            abortedOnError = true;
            if (statusEl) {
              statusEl.textContent = `⚠️ שגיאת שמירה לשרת בחלון ${wIdx + 1}/${activeWindows.length}: ${(syncResp && syncResp.error) || "שגיאה לא ידועה"}. כל מה שנסרק קודם נשמר — אפשר להמשיך בלחיצה!`;
            }
            break;
          }
        }

        if (!autoPilotRunning && !abortedOnError && wIdx + 1 < activeWindows.length) {
          savedResumeState = {
            modeChoice,
            customDateIso,
            startWindowIdx: wIdx,
            totalWindows: activeWindows.length
          };
        }
      }

      if (autoPilotRunning && !abortedOnError) {
        savedResumeState = null;
        if (modeChoice === "all" || modeChoice === "holidays") {
          const isAutoSyncRun = Boolean(getAutoSyncParams().mode);
          await sendSyncCompletionToServer({
            syncMode: modeChoice,
            syncSource: isAutoSyncRun ? "shield_tv_autosync" : "ios_userscript",
            windowsTotal: activeWindows.length,
            windowsSynced: activeWindows.length,
            recordsSynced: totalSyncedCount
          });
        }
      }

      autoPilotRunning = false;
      await releaseScreenWakeLock();
      updateButtonLabelForSelection();
      if (statusEl && !abortedOnError && !savedResumeState) {
        statusEl.textContent = `🎉 ${plan.modeTitle} הושלם בבטחה! סה"כ סונכרנו ${totalSyncedCount} טיסות (כולל ניקוי כרטיסים שאזלו) לשרת.`;
      }
    } catch (err) {
      autoPilotRunning = false;
      await releaseScreenWakeLock();
      updateButtonLabelForSelection();
      if (statusEl) {
        statusEl.textContent = `❌ שגיאה בסריקה: ${String(err && err.message ? err.message : err)}`;
      }
    }
  }

  // =========================================================================
  // EL AL Tuesday 50% Weekly Points Deal Scanner (iOS Safari)
  // Supports:
  //   1. Direct auto-scan on https://www.elal.com/heb/frequentflyer/deals/weeklypoints*
  //   2. One-tap Tuesday sync button inside the rbddataclients widget (same-origin fetch
  //      with seamless fallback to opening the deal page in Safari).
  // =========================================================================
  const ELAL_TUESDAY_DEAL_URL =
    "https://www.elal.com/heb/frequentflyer/deals/weeklypoints/weekly_points";
  const TUESDAY_URL_RE = /elal\.com\/heb\/frequentflyer\/(?:deals\/weeklypoints|point_party)/i;
  const TUESDAY_PILL_ID = "fvp-ios-tuesday-pill";
  const TUESDAY_CANONICAL_CABINS = ["ECONOMY", "PREMIUM", "BUSINESS"];
  const TUESDAY_CABIN_LABELS_HE = {
    ECONOMY: "תיירים",
    PREMIUM: "פרימיום",
    BUSINESS: "עסקים"
  };
  const TUESDAY_PERIOD_RE =
    /(?<!\d)(\d{1,2})\.(\d{1,2})\.(\d{2,4})\s*[-–—]\s*(\d{1,2})\.(\d{1,2})\.(\d{2,4})(?!\d)/;
  const TUESDAY_CABIN_MARKER_RE =
    /(?<PREMIUM>(?:מחלקת\s+)?(?:תיירים\s+)?פרימיום\s*[:：]|\bPremium(?:\s+Economy)?(?:\s+Class)?\s*[:：])|(?<ECONOMY>(?:מחלקת\s+)?תיירים\s*[:：]|\bEconomy(?:\s+Class)?\s*[:：])|(?<BUSINESS>(?:מחלקת\s+)?עסקים\s*[:：]|\bBusiness(?:\s+Class)?\s*[:：])|(?<UNSUPPORTED_STOP>(?:מחלקת\s+)?ראשונה\s*[:：]|\bFirst(?:\s+Class)?\s*[:：])/gi;
  const TUESDAY_DISCLAIMER_RE =
    /(?:בכפוף\s+לתנאי|ט\.ל\.ח|תנאי\s+המבצע|לתקנון|תקנון\s+המבצע|תקנון|להזמנת\s+כרטיס|הזמינו\s+עכשיו|לתשומת\s+לב|כל\s+הזכויות|^\s*\*|\*\s*המבצע|\*\s*תקף|הצג\s+הכ[ו]?ל|הצג\s+עוד|\bshow\s+all\b|\bview\s+all\b|מיון\s+לפי|מיין\s+לפי|סנן\s+לפי|סינון\s+לפי|\bsort\s+by\b|\bfilter\s+by\b|פופולא?ריות|\bpopularity\b|(?:מחלקת\s+)?(?:(?:תיירים\s+)?פרימיום|תיירים|עסקים)\s*[-–—]\s*(?:ינואר|פברואר|מרץ|מרס|אפריל|מאי|יוני|יולי|אוגוסט|ספטמבר|אוקטובר|נובמבר|דצמבר|20\d{2})|\b(?:Premium(?:\s+Economy)?|Economy|Business)(?:\s+Class)?\s*[-–—]\s*(?:January|February|March|April|May|June|July|August|September|October|November|December|20\d{2})\b)/i;
  const TUESDAY_NON_DEST_UI_TOKEN_RE =
    /^(?:(?:מחלקת\s+)?(?:(?:תיירים\s+)?פרימיום|תיירים|עסקים|ראשונה)|(?:Premium(?:\s+Economy)?|Economy|Business|First)(?:\s+Class)?|הצג\s+הכ[ו]?ל|הצג\s+עוד|הכ[ו]?ל|כל\s+היעדים|show\s+all|view\s+all|all\s+destinations|מיון\s+לפי|מיין\s+לפי|סנן\s+לפי|סינון(?:\s+לפי)?|sort\s+by|filter\s+by|פופולא?ריות|popularity|מחיר(?:\s+(?:מהנמוך|מהגבוה))?|לפרטים\s+נוספים|קרא\s+עוד|להזמנה)$/i;
  const TUESDAY_YEAR_IN_TOKEN_RE = /(?<!\d)20\d{2}(?!\d)/;

  function isTuesdayNonDestinationUiToken(text) {
    const cleaned = String(text || "")
      .replace(/^[\s\-–—•·*]+|[\s\-–—•·*.:;]+$/g, "")
      .trim();
    if (!cleaned) return true;
    return (
      TUESDAY_NON_DEST_UI_TOKEN_RE.test(cleaned) ||
      TUESDAY_YEAR_IN_TOKEN_RE.test(cleaned) ||
      TUESDAY_DISCLAIMER_RE.test(cleaned)
    );
  }

  function formatTuesdayCabinsHe(cabins) {
    const list = Array.isArray(cabins)
      ? TUESDAY_CANONICAL_CABINS.filter((c) => cabins.includes(c))
      : [];
    if (list.length === 0) return "כל המחלקות";
    return list.map((c) => TUESDAY_CABIN_LABELS_HE[c] || c).join(", ");
  }

  let tuesdayLastAutoSyncedFingerprint = "";
  let tuesdaySyncInFlight = false;
  let tuesdayWidgetCollapsed = false;
  let tuesdayWidgetClosedByUser = false;

  function isIsraelTuesdayNow(nowDate) {
    try {
      const dt = nowDate instanceof Date ? nowDate : new Date();
      const wd = new Intl.DateTimeFormat("en-US", {
        timeZone: "Asia/Jerusalem",
        weekday: "short"
      }).format(dt);
      return wd === "Tue";
    } catch (_err) {
      return new Date().getDay() === 2;
    }
  }

  function cleanTuesdayLines(rawText) {
    return String(rawText || "")
      .replace(/[\u200b-\u200f\u202a-\u202e\u2066-\u2069\ufeff]/g, "")
      .replace(/\u00a0/g, " ")
      .replace(/\r\n/g, "\n")
      .replace(/\r/g, "\n")
      .split("\n")
      .map((l) => l.replace(/[ \t]+/g, " ").trim())
      .filter(Boolean);
  }

  function parseTuesdayDmyUtcMs(dayStr, monthStr, yearStr) {
    const day = Number(dayStr);
    const month = Number(monthStr);
    let year = Number(yearStr);
    if (String(yearStr).length === 2) year += 2000;
    if (!Number.isInteger(day) || !Number.isInteger(month) || !Number.isInteger(year)) {
      return null;
    }
    if (year < 2020 || year > 2040 || month < 1 || month > 12 || day < 1 || day > 31) {
      return null;
    }
    const dt = new Date(Date.UTC(year, month - 1, day));
    if (
      dt.getUTCFullYear() !== year ||
      dt.getUTCMonth() !== month - 1 ||
      dt.getUTCDate() !== day
    ) {
      return null;
    }
    return dt.getTime();
  }

  function extractTuesdayPreviewFromText(rawText) {
    const lines = cleanTuesdayLines(rawText);
    const fullText = lines.join("\n");
    const periodReG = new RegExp(TUESDAY_PERIOD_RE.source, "g");
    const anchors = [];
    let m;
    while ((m = periodReG.exec(fullText)) !== null) {
      const startMs = parseTuesdayDmyUtcMs(m[1], m[2], m[3]);
      const endMs = parseTuesdayDmyUtcMs(m[4], m[5], m[6]);
      const isValid = startMs !== null && endMs !== null && endMs >= startMs;
      const label = `${m[1].padStart(2, "0")}.${m[2].padStart(2, "0")}.${m[3]}-${m[4].padStart(2, "0")}.${m[5].padStart(2, "0")}.${m[6]}`;
      anchors.push({
        start: m.index,
        end: m.index + m[0].length,
        label,
        isValid
      });
    }

    const periods = [];
    const uniqueByCabin = {
      ECONOMY: new Set(),
      PREMIUM: new Set(),
      BUSINESS: new Set()
    };
    const uniqueTotal = new Set();

    for (let a = 0; a < anchors.length; a += 1) {
      if (!anchors[a].isValid) continue;
      const sliceStart = anchors[a].end;
      const sliceEnd = a + 1 < anchors.length ? anchors[a + 1].start : fullText.length;
      const slice = fullText
        .slice(sliceStart, sliceEnd)
        .split("\n")
        .map((l) => l.trim())
        .filter(Boolean);

      const rawChunks = {
        ECONOMY: [],
        PREMIUM: [],
        BUSINESS: []
      };
      let activeCabin = null;

      for (const line of slice) {
        const discM = TUESDAY_DISCLAIMER_RE.exec(line);
        const hitDisclaimer = Boolean(discM);
        const effectiveLine = discM ? line.slice(0, discM.index) : line;

        const markers = [];
        const markerRe = new RegExp(TUESDAY_CABIN_MARKER_RE.source, "gi");
        let mm;
        while ((mm = markerRe.exec(effectiveLine)) !== null) {
          const g = mm.groups || {};
          const group = g.PREMIUM
            ? "PREMIUM"
            : g.ECONOMY
              ? "ECONOMY"
              : g.BUSINESS
                ? "BUSINESS"
                : "UNSUPPORTED_STOP";
          markers.push({
            start: mm.index,
            end: mm.index + mm[0].length,
            group
          });
        }

        if (markers.length === 0) {
          if (activeCabin !== null) {
            const trimmedEff = effectiveLine.trim();
            if (
              /https?:\/\//i.test(effectiveLine) ||
              effectiveLine.length > 140 ||
              (trimmedEff && isTuesdayNonDestinationUiToken(trimmedEff))
            ) {
              activeCabin = null;
            } else if (trimmedEff) {
              rawChunks[activeCabin].push(trimmedEff);
            }
          }
        } else {
          const prefix = effectiveLine.slice(0, markers[0].start).trim();
          if (activeCabin !== null && prefix) {
            if (!/https?:\/\//i.test(prefix) && prefix.length <= 140) {
              rawChunks[activeCabin].push(prefix);
            }
          }

          for (let idx = 0; idx < markers.length; idx += 1) {
            const mk = markers[idx];
            const segEnd =
              idx + 1 < markers.length ? markers[idx + 1].start : effectiveLine.length;
            const segment = effectiveLine.slice(mk.end, segEnd).trim();
            if (mk.group === "UNSUPPORTED_STOP") {
              activeCabin = null;
            } else if (/https?:\/\//i.test(segment)) {
              activeCabin = null;
            } else {
              activeCabin = mk.group;
              if (segment) {
                rawChunks[mk.group].push(segment);
              }
            }
          }
        }

        if (hitDisclaimer) {
          activeCabin = null;
        }
      }

      const seenByCabin = {
        ECONOMY: new Set(),
        PREMIUM: new Set(),
        BUSINESS: new Set()
      };
      const citiesByCabin = {
        ECONOMY: [],
        PREMIUM: [],
        BUSINESS: []
      };

      for (const cabin of TUESDAY_CANONICAL_CABINS) {
        for (const ch of rawChunks[cabin]) {
          for (const rawTok of ch.split(/[,،•|;]+/)) {
            const tok = rawTok.replace(/^[\s\-–—•·*]+|[\s\-–—•·*.:;]+$/g, "").trim();
            if (!tok || tok.length < 2 || /^[\d.\-/]+$/.test(tok)) continue;
            if (isTuesdayNonDestinationUiToken(tok)) continue;
            const key = tok.toLowerCase();
            if (!seenByCabin[cabin].has(key)) {
              seenByCabin[cabin].add(key);
              citiesByCabin[cabin].push(tok);
              uniqueByCabin[cabin].add(key);
              uniqueTotal.add(key);
            }
          }
        }
      }

      if (
        citiesByCabin.ECONOMY.length +
          citiesByCabin.PREMIUM.length +
          citiesByCabin.BUSINESS.length >
        0
      ) {
        periods.push({
          label: anchors[a].label,
          economyCities: citiesByCabin.ECONOMY,
          premiumCities: citiesByCabin.PREMIUM,
          businessCities: citiesByCabin.BUSINESS
        });
      }
    }

    const availableCabins = TUESDAY_CANONICAL_CABINS.filter((c) => uniqueByCabin[c].size > 0);

    return {
      periods,
      periodsCount: periods.length,
      uniqueEconomyCitiesCount: uniqueByCabin.ECONOMY.size,
      uniquePremiumCitiesCount: uniqueByCabin.PREMIUM.size,
      uniqueBusinessCitiesCount: uniqueByCabin.BUSINESS.size,
      uniqueTotalCitiesCount: uniqueTotal.size,
      availableCabins
    };
  }

  function readTuesdayRenderedPageText() {
    if (typeof document === "undefined" || !document.body) return "";
    const pill = document.getElementById(TUESDAY_PILL_ID);
    const pillText = pill ? String(pill.innerText || pill.textContent || "") : "";
    const mainEl = document.querySelector("main") || document.body;
    let raw = String(mainEl.innerText || mainEl.textContent || "");
    if (pillText && raw.includes(pillText)) {
      raw = raw.replace(pillText, "");
    }
    return raw.trim();
  }

  function extractTextFromHtmlDocument(rawHtml) {
    try {
      if (typeof DOMParser !== "undefined") {
        const doc = new DOMParser().parseFromString(String(rawHtml || ""), "text/html");
        doc.querySelectorAll("script, style, noscript").forEach((el) => el.remove());
        const target = doc.querySelector("main") || doc.body;
        return String((target && (target.innerText || target.textContent)) || "").trim();
      }
    } catch (_err) {}
    return String(rawHtml || "")
      .replace(/<script[\s\S]*?<\/script>/gi, " ")
      .replace(/<style[\s\S]*?<\/style>/gi, " ")
      .replace(/<(?:br|\/p|\/div|\/li|\/h[1-6]|\/tr)\s*\/?>/gi, "\n")
      .replace(/<[^>]+>/g, " ")
      .trim();
  }

  async function sendTuesdayDealToServer(opts) {
    const options = opts || {};
    const rawText = typeof options.rawText === "string" ? options.rawText.trim() : "";
    const rawHtml = typeof options.rawHtml === "string" ? options.rawHtml.trim() : "";
    const sourceUrl =
      typeof options.sourceUrl === "string" && options.sourceUrl.trim()
        ? options.sourceUrl.trim()
        : (typeof window !== "undefined" && window.location && window.location.href) ||
          ELAL_TUESDAY_DEAL_URL;

    if (!rawText && !rawHtml) {
      return { ok: false, error: "לא נמצא תוכן מבצע בעמוד" };
    }

    const payloadBody = {
      source_url: sourceUrl,
      ingestion_method: "browser_extension"
    };
    if (rawText) payloadBody.raw_text = rawText;
    if (rawHtml) payloadBody.raw_html = rawHtml;

    const endpointUrl = `${SERVER_URL}/api/v1/elal-tuesday-deal/sync`;
    const payloadStr = JSON.stringify(payloadBody);

    // 1. Prefer GM.xmlHttpRequest (bypasses any El Al CSP connect-src / CORS restrictions on iOS Safari)
    const gmRes = await postJsonWithGmXhr(endpointUrl, payloadStr);
    if (gmRes && gmRes.ok) {
      const data = gmRes.data || {};
      return {
        ok: true,
        deal: data.deal || null,
        periods_count: data.periods_count || 0,
        economy_destinations_count: data.economy_destinations_count || 0,
        premium_destinations_count: data.premium_destinations_count || 0,
        business_destinations_count: data.business_destinations_count || 0,
        total_destinations_count: data.total_destinations_count || 0,
        available_cabins: Array.isArray(data.available_cabins) ? data.available_cabins : []
      };
    }
    if (gmRes && !gmRes.fallbackAllowed) {
      return { ok: false, error: gmRes.error };
    }

    // 2. Fallback to CORS fetch (bonusflights.co.il allows Access-Control-Allow-Origin: * with credentials: "omit")
    try {
      const resp = await fetch(endpointUrl, {
        method: "POST",
        credentials: "omit",
        headers: { "Content-Type": "application/json" },
        body: payloadStr
      });
      const txt = await resp.text();
      const parsed = parseJsonIfNeeded(txt) || {};
      if (!resp.ok) {
        return {
          ok: false,
          error: parsed.error || `HTTP ${resp.status}: ${txt.slice(0, 200)}`,
          error_code: parsed.error_code || "SYNC_FAILED"
        };
      }
      return {
        ok: true,
        deal: parsed.deal || null,
        periods_count: parsed.periods_count || 0,
        economy_destinations_count: parsed.economy_destinations_count || 0,
        premium_destinations_count: parsed.premium_destinations_count || 0,
        business_destinations_count: parsed.business_destinations_count || 0,
        total_destinations_count: parsed.total_destinations_count || 0,
        available_cabins: Array.isArray(parsed.available_cabins) ? parsed.available_cabins : []
      };
    } catch (err) {
      return { ok: false, error: String((err && err.message) || err) };
    }
  }

  function setTuesdayPillStatus(text, tone) {
    const statusEl = document.getElementById("fvp-ios-tuesday-status");
    if (!statusEl) return;
    statusEl.textContent = text;
    statusEl.style.color =
      tone === "ok" ? "#34d399" : tone === "err" ? "#fca5a5" : "#cbd5e1";
  }

  async function scanAndSyncTuesdayDeal(opts) {
    const options = opts || {};
    if (tuesdaySyncInFlight) return { ok: false, skipped: true };

    const rawText =
      typeof options.rawText === "string" ? options.rawText : readTuesdayRenderedPageText();
    const preview = extractTuesdayPreviewFromText(rawText);
    const previewEl = document.getElementById("fvp-ios-tuesday-preview");
    if (previewEl) {
      previewEl.textContent =
        preview.periodsCount > 0
          ? `זוהו ${preview.periodsCount} תקופות המראה · ${preview.uniqueTotalCitiesCount} יעדים (${formatTuesdayCabinsHe(preview.availableCabins)})`
          : "טרם זוהו תקופות מבצע פעילות בעמוד";
    }

    if (preview.periodsCount === 0) {
      if (!options.silentIfEmpty) {
        setTuesdayPillStatus(
          "לא זוהו יעדי מבצע בעמוד (ייתכן שהמבצע טרם פורסם היום).",
          "err"
        );
      }
      return { ok: false, preview, error: "NO_DEAL_FOUND" };
    }

    const fingerprint = [
      preview.periodsCount,
      preview.uniqueEconomyCitiesCount,
      preview.uniquePremiumCitiesCount,
      preview.uniqueBusinessCitiesCount,
      preview.periods
        .map(
          (p) =>
            `${p.label}[E${p.economyCities.length}/P${p.premiumCities.length}/B${p.businessCities.length}]`
        )
        .join(",")
    ].join(":");
    if (options.auto && fingerprint === tuesdayLastAutoSyncedFingerprint) {
      return { ok: true, skipped: true, preview };
    }

    tuesdaySyncInFlight = true;
    setTuesdayPillStatus("שולח נתוני מבצע אל BonusFlights...", "info");

    const resp = await sendTuesdayDealToServer({
      rawText,
      sourceUrl:
        (typeof window !== "undefined" && window.location && window.location.href) ||
        ELAL_TUESDAY_DEAL_URL
    });
    tuesdaySyncInFlight = false;

    if (resp && resp.ok) {
      tuesdayLastAutoSyncedFingerprint = fingerprint;
      const periodsCount = resp.periods_count || preview.periodsCount;
      const totalCount =
        resp.total_destinations_count ||
        resp.economy_destinations_count ||
        preview.uniqueTotalCitiesCount;
      const syncedCabins =
        Array.isArray(resp.available_cabins) && resp.available_cabins.length > 0
          ? resp.available_cabins
          : preview.availableCabins;
      const cabinsSuffix =
        syncedCabins && syncedCabins.length > 0 ? ` · ${formatTuesdayCabinsHe(syncedCabins)}` : "";
      setTuesdayPillStatus(
        `✅ סונכרן בהצלחה (${periodsCount} תקופות · ${totalCount} יעדים${cabinsSuffix})!`,
        "ok"
      );
    } else {
      setTuesdayPillStatus(
        `⚠️ שגיאה בסנכרון: ${(resp && resp.error) || "נסו שוב בעוד רגע"}`,
        "err"
      );
    }
    return { ...resp, preview };
  }

  function applyTuesdayCollapseState() {
    const bodyEl = document.getElementById("fvp-ios-tuesday-body");
    const toggleBtn = document.getElementById("fvp-ios-tuesday-collapse");
    if (bodyEl) {
      bodyEl.style.display = tuesdayWidgetCollapsed ? "none" : "flex";
    }
    if (toggleBtn) {
      toggleBtn.textContent = tuesdayWidgetCollapsed ? "פתח ▾" : "מזער ▴";
    }
  }

  function mountTuesdayDealWidget() {
    if (typeof document === "undefined" || !document.body) return null;
    const existing = document.getElementById(TUESDAY_PILL_ID);
    if (existing) return existing;

    const box = document.createElement("aside");
    box.id = TUESDAY_PILL_ID;
    box.dir = "rtl";
    box.style.cssText = [
      "position: fixed",
      "bottom: calc(12px + env(safe-area-inset-bottom, 0px))",
      "left: 10px",
      "right: 10px",
      "margin: 0 auto",
      "max-width: 410px",
      "box-sizing: border-box",
      "z-index: 999999",
      "background: #0f172a",
      "color: #ffffff",
      "padding: 12px 14px",
      "border-radius: 14px",
      "box-shadow: 0 12px 28px rgba(15,23,42,0.48)",
      "font-family: -apple-system, BlinkMacSystemFont, sans-serif",
      "font-size: 13px",
      "display: flex",
      "flex-direction: column",
      "gap: 8px",
      "border: 1px solid rgba(245,158,11,0.55)"
    ].join(";");

    box.innerHTML = `
      <div style="display:flex;align-items:center;justify-content:space-between;gap:8px;">
        <div style="display:flex;align-items:center;gap:8px;">
          <span style="display:inline-flex;align-items:center;justify-content:center;padding:2px 8px;border-radius:7px;background:#d97706;color:#fff;font-weight:800;font-size:12px;">50%</span>
          <strong style="font-size:13.5px;">BonusFlights · מבצע שלישי</strong>
          <span dir="ltr" style="font-size:10.5px;font-weight:700;color:#94a3b8;background:#1e293b;border:1px solid #334155;padding:1px 6px;border-radius:999px;white-space:nowrap;">v${SCRIPT_VERSION}</span>
        </div>
        <div style="display:flex;align-items:center;gap:6px;">
          <button id="fvp-ios-tuesday-collapse" type="button" style="background:#1e293b;color:#e2e8f0;border:1px solid #334155;border-radius:8px;padding:3px 8px;font-size:11.5px;cursor:pointer;">מזער ▴</button>
          <button id="fvp-ios-tuesday-close" type="button" aria-label="סגירה" style="background:transparent;color:#94a3b8;border:0;font-size:16px;cursor:pointer;padding:2px 6px;">✕</button>
        </div>
      </div>
      <div id="fvp-ios-tuesday-body" style="display:flex;flex-direction:column;gap:8px;">
        <div id="fvp-ios-tuesday-preview" style="font-size:12.5px;color:#fde68a;line-height:1.4;">סורק את עמוד המבצע...</div>
        <button id="fvp-ios-tuesday-sync-btn" type="button" style="background:#d97706;color:#fff;border:none;border-radius:10px;padding:11px 12px;font-weight:700;cursor:pointer;font-size:14px;width:100%;">
          🏷️ שלח מבצע ל-BonusFlights
        </button>
        <div id="fvp-ios-tuesday-status" style="font-size:12px;font-weight:600;color:#cbd5e1;line-height:1.45;"></div>
      </div>
    `;
    document.body.appendChild(box);

    const collapseBtn = document.getElementById("fvp-ios-tuesday-collapse");
    if (collapseBtn) {
      collapseBtn.addEventListener("click", () => {
        tuesdayWidgetCollapsed = !tuesdayWidgetCollapsed;
        applyTuesdayCollapseState();
      });
    }
    const closeBtn = document.getElementById("fvp-ios-tuesday-close");
    if (closeBtn) {
      closeBtn.addEventListener("click", () => {
        tuesdayWidgetClosedByUser = true;
        box.remove();
      });
    }
    const syncBtn = document.getElementById("fvp-ios-tuesday-sync-btn");
    if (syncBtn) {
      syncBtn.addEventListener("click", () => {
        scanAndSyncTuesdayDeal({ auto: false, silentIfEmpty: false });
      });
    }
    applyTuesdayCollapseState();
    return box;
  }

  function runTuesdayDealPageMode() {
    mountTuesdayDealWidget();
    setTimeout(() => {
      scanAndSyncTuesdayDeal({ auto: true, silentIfEmpty: true });
    }, 900);

    if (typeof MutationObserver !== "undefined" && document.documentElement) {
      let debounceTimer = null;
      const obs = new MutationObserver(() => {
        if (!tuesdayWidgetClosedByUser && !document.getElementById(TUESDAY_PILL_ID)) {
          mountTuesdayDealWidget();
        }
        if (tuesdayLastAutoSyncedFingerprint) {
          return;
        }
        clearTimeout(debounceTimer);
        debounceTimer = setTimeout(() => {
          scanAndSyncTuesdayDeal({ auto: true, silentIfEmpty: true });
        }, 700);
      });
      obs.observe(document.documentElement, { childList: true, subtree: true });
    }

    maybeRunTuesdayAutoSync();
  }

  async function trySyncTuesdayDealFromRbdPage() {
    const statusEl = document.getElementById("fvp-sync-status");
    const tuesdayBtn = document.getElementById("fvp-tuesday-deal-btn");
    if (tuesdaySyncInFlight) return;
    tuesdaySyncInFlight = true;
    if (tuesdayBtn) tuesdayBtn.disabled = true;
    if (statusEl) {
      statusEl.textContent = "🏷️ בודק את עמוד מבצע יום שלישי של אל על מתוך הסשן הפעיל...";
    }

    try {
      const resp = await fetch(ELAL_TUESDAY_DEAL_URL, {
        method: "GET",
        credentials: "same-origin"
      });
      if (resp.ok) {
        const html = await resp.text();
        const extractedText = extractTextFromHtmlDocument(html);
        const preview = extractTuesdayPreviewFromText(extractedText);
        if (preview.periodsCount > 0) {
          const syncRes = await sendTuesdayDealToServer({
            rawText: extractedText,
            rawHtml: html,
            sourceUrl: ELAL_TUESDAY_DEAL_URL
          });
          tuesdaySyncInFlight = false;
          if (tuesdayBtn) tuesdayBtn.disabled = false;
          if (syncRes && syncRes.ok) {
            if (statusEl) {
              const periodsCount = syncRes.periods_count || preview.periodsCount;
              const totalCount =
                syncRes.total_destinations_count ||
                syncRes.economy_destinations_count ||
                preview.uniqueTotalCitiesCount;
              const syncedCabins =
                Array.isArray(syncRes.available_cabins) && syncRes.available_cabins.length > 0
                  ? syncRes.available_cabins
                  : preview.availableCabins;
              const cabinsSuffix =
                syncedCabins && syncedCabins.length > 0
                  ? ` · ${formatTuesdayCabinsHe(syncedCabins)}`
                  : "";
              statusEl.textContent = `✅ מבצע יום שלישי סונכרן בהצלחה (${periodsCount} תקופות · ${totalCount} יעדים${cabinsSuffix})!`;
            }
            return;
          }
          if (statusEl) {
            statusEl.textContent = `⚠️ שגיאה בסנכרון מבצע יום שלישי: ${(syncRes && syncRes.error) || "שגיאה לא ידועה"}`;
          }
          return;
        }
      }
    } catch (_err) {
      // Fall through to opening the page directly in Safari
    }

    tuesdaySyncInFlight = false;
    if (tuesdayBtn) tuesdayBtn.disabled = false;
    if (statusEl) {
      statusEl.textContent =
        "🌐 פותח את עמוד מבצע יום שלישי ב-Safari לסריקה אוטומטית מהעמוד...";
    }
    window.location.href = ELAL_TUESDAY_DEAL_URL;
  }

  function applyCollapseState() {
    const bodyEl = document.getElementById("fvp-sync-body");
    const toggleBtn = document.getElementById("fvp-collapse-btn");
    if (bodyEl) {
      bodyEl.style.display = widgetCollapsed ? "none" : "flex";
    }
    if (toggleBtn) {
      toggleBtn.textContent = widgetCollapsed ? "פתח ▾" : "מזער ▴";
    }
  }

  function createFloatingBadge() {
    if (!document.body || document.getElementById("fvp-sync-widget")) return;
    const defaultDate = fmtDay(Date.now() + 30 * DAY_MS);

    const box = document.createElement("div");
    box.id = "fvp-sync-widget";
    box.dir = "rtl";
    box.style.cssText = [
      "position: fixed",
      "bottom: calc(12px + env(safe-area-inset-bottom, 0px))",
      "left: 10px",
      "right: 10px",
      "margin: 0 auto",
      "max-width: 410px",
      "box-sizing: border-box",
      "z-index: 999999",
      "background: #0f172a",
      "color: #ffffff",
      "padding: 12px 14px",
      "border-radius: 14px",
      "box-shadow: 0 10px 25px rgba(15,23,42,0.45)",
      "font-family: -apple-system, BlinkMacSystemFont, sans-serif",
      "font-size: 13px",
      "display: flex",
      "flex-direction: column",
      "gap: 8px",
      "border: 1px solid rgba(56,189,248,0.45)"
    ].join(";");

    box.innerHTML = `
      <div style="display:flex;align-items:center;justify-content:space-between;gap:6px;">
        <div style="display:flex;align-items:center;gap:6px;min-width:0;">
          <strong style="font-size:13.5px;">🛡️ סנכרון אל על (אייפון)</strong>
          <span dir="ltr" style="font-size:10.5px;font-weight:700;color:#94a3b8;background:#1e293b;border:1px solid #334155;padding:1px 6px;border-radius:999px;white-space:nowrap;">v${SCRIPT_VERSION}</span>
        </div>
        <div style="display:flex;align-items:center;gap:6px;">
          <span id="fvp-mode-pill" style="font-size:11px;background:#0284c7;padding:2px 8px;border-radius:999px;white-space:nowrap;">25 חלונות</span>
          <button id="fvp-collapse-btn" type="button" style="background:#1e293b;color:#e2e8f0;border:1px solid #334155;border-radius:8px;padding:3px 8px;font-size:11.5px;cursor:pointer;">מזער ▴</button>
        </div>
      </div>
      <div id="fvp-sync-body" style="display:flex;flex-direction:column;gap:8px;">
        <div id="fvp-sync-status" style="font-size:12.5px;color:#cbd5e1;line-height:1.45;">
          השאר את Safari פתוח בחזית בזמן הסנכרון (המסך יישאר ער אוטומטית).
        </div>
        <select id="fvp-mode-select" style="background:#1e293b;color:#f8fafc;border:1px solid #334155;border-radius:8px;padding:8px;font-size:16px;width:100%;box-sizing:border-box;">
          <option value="all" selected>🌍 כל השנה המלאה (350 יום · 3 מחלקות · ~28 דק')</option>
          <option value="holidays">🏖️ כל חגי וחופשות השנה (~17 דק')</option>
          <option value="date">🎯 תאריך ספציפי (14 יום · ~50 שנ')</option>
        </select>
        <div id="fvp-date-row" style="display:none;align-items:center;justify-content:space-between;gap:8px;background:#1e293b;padding:8px;border-radius:8px;border:1px solid #334155;">
          <label for="fvp-target-date" style="font-size:13px;color:#e2e8f0;white-space:nowrap;">תאריך התחלה:</label>
          <input id="fvp-target-date" type="date" value="${defaultDate}" style="background:#0f172a;color:#f8fafc;border:1px solid #475569;border-radius:6px;padding:4px 8px;font-size:16px;direction:ltr;" />
        </div>
        <button id="fvp-sync-btn" type="button" style="background:#10b981;color:#fff;border:none;border-radius:10px;padding:11px 12px;font-weight:700;cursor:pointer;font-size:14px;width:100%;">
          🌍 סנכרן שנה מלאה בקצב בטוח (~28 דק')
        </button>
        <button id="fvp-resume-btn" type="button" style="display:none;background:#0284c7;color:#fff;border:none;border-radius:10px;padding:10px 12px;font-weight:700;cursor:pointer;font-size:13.5px;width:100%;">
          ▶️ המשך מאיפה שעצר
        </button>
        <button id="fvp-tuesday-deal-btn" type="button" style="display:${isIsraelTuesdayNow() ? "block" : "none"};background:#d97706;color:#fff;border:none;border-radius:10px;padding:10px 12px;font-weight:700;cursor:pointer;font-size:13.5px;width:100%;">
          🏷️ סנכרן מבצע יום שלישי (50%)
        </button>
      </div>
    `;
    document.body.appendChild(box);

    const collapseBtn = document.getElementById("fvp-collapse-btn");
    if (collapseBtn) {
      collapseBtn.addEventListener("click", () => {
        widgetCollapsed = !widgetCollapsed;
        applyCollapseState();
      });
    }
    const modeSelect = document.getElementById("fvp-mode-select");
    if (modeSelect) {
      modeSelect.addEventListener("change", () => updateButtonLabelForSelection());
    }
    const btn = document.getElementById("fvp-sync-btn");
    if (btn) {
      btn.addEventListener("click", () => runAutoPilot(false));
    }
    const resumeBtn = document.getElementById("fvp-resume-btn");
    if (resumeBtn) {
      resumeBtn.addEventListener("click", () => runAutoPilot(true));
    }
    const tuesdayDealBtn = document.getElementById("fvp-tuesday-deal-btn");
    if (tuesdayDealBtn) {
      tuesdayDealBtn.addEventListener("click", () => trySyncTuesdayDealFromRbdPage());
    }
    updateButtonLabelForSelection();
    applyCollapseState();
  }

  // ============================================================================
  // EL AL QUARTERLY AWARD CHART SCANNER (awardtickets -> getClubAirRates)
  // ============================================================================
  const AWARD_CHART_URL_RE =
    /elal\.com\/(?:heb|eng)\/frequentflyer\/awardtickets/i;
  const ELAL_AWARD_CHART_API_PATH = "/api/bonusCal/getClubAirRates";
  const AWARD_CHART_PILL_ID = "fvp-ios-award-chart-pill";

  let awardChartSyncInFlight = false;
  let awardChartWidgetCollapsed = false;
  let awardChartWidgetClosedByUser = false;

  function formatAwardIsoDateDmy(isoStr) {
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

  async function sendAwardChartToServer(payload) {
    const sourceUrl =
      (typeof window !== "undefined" && window.location && window.location.href) ||
      "https://www.elal.com/heb/frequentflyer/awardtickets";
    const endpointUrl = `${SERVER_URL}/api/v1/elal-award-chart/sync`;
    const payloadStr = JSON.stringify({
      source_url: sourceUrl,
      ingestion_method: "browser_extension",
      payload
    });

    const gmRes = await postJsonWithGmXhr(endpointUrl, payloadStr);
    if (gmRes && gmRes.ok) {
      const data = gmRes.data || {};
      return { ok: true, chart: data.chart || null };
    }
    if (gmRes && !gmRes.fallbackAllowed) {
      return { ok: false, error: gmRes.error };
    }

    try {
      const resp = await fetch(endpointUrl, {
        method: "POST",
        credentials: "omit",
        headers: { "Content-Type": "application/json" },
        body: payloadStr
      });
      const txt = await resp.text();
      const parsed = parseJsonIfNeeded(txt) || {};
      if (!resp.ok) {
        return {
          ok: false,
          error: parsed.error || `HTTP ${resp.status}: ${txt.slice(0, 200)}`,
          error_code: parsed.error_code || "SYNC_FAILED"
        };
      }
      return { ok: true, chart: parsed.chart || null };
    } catch (err) {
      return { ok: false, error: String((err && err.message) || err) };
    }
  }

  function setAwardChartPillStatus(text, tone) {
    const statusEl = document.getElementById("fvp-ios-award-chart-status");
    if (!statusEl) return;
    statusEl.textContent = text;
    statusEl.style.color =
      tone === "ok" ? "#34d399" : tone === "err" ? "#fca5a5" : "#cbd5e1";
  }

  function setAwardChartButtonBusy(busy) {
    const btn = document.getElementById("fvp-ios-award-chart-sync-btn");
    if (!btn) return;
    btn.disabled = Boolean(busy);
    btn.style.opacity = busy ? "0.7" : "1";
  }

  async function fetchAndSyncAwardChart() {
    if (awardChartSyncInFlight) return { ok: false, skipped: true };

    awardChartSyncInFlight = true;
    setAwardChartButtonBusy(true);
    setAwardChartPillStatus("שואב את מחירון הנקודות הרשמי מאל על...", "info");

    try {
      const response = await fetch(ELAL_AWARD_CHART_API_PATH, {
        credentials: "include",
        headers: { Accept: "application/json" }
      });

      if (!response.ok) {
        const errMsg = `שגיאה בקריאת מחירון אל על (HTTP ${response.status}). ודאו שהעמוד נטען במלואו ונסו שוב.`;
        setAwardChartPillStatus(errMsg, "err");
        return { ok: false, error: errMsg, error_code: "ELAL_HTTP_ERROR" };
      }

      let data = null;
      try {
        data = await response.json();
      } catch (_parseErr) {
        const errMsg = "תשובת אל על לא ניתנת לפענוח כ-JSON. רעננו את העמוד ונסו שוב.";
        setAwardChartPillStatus(errMsg, "err");
        return { ok: false, error: errMsg, error_code: "ELAL_JSON_ERROR" };
      }

      const validation = validateClubAirRatesPayload(data);
      if (!validation.ok) {
        setAwardChartPillStatus(validation.error, "err");
        return { ok: false, error: validation.error, error_code: "INVALID_ELAL_PAYLOAD" };
      }

      const previewEl = document.getElementById("fvp-ios-award-chart-preview");
      if (previewEl) {
        const validUntilPreview = validation.saleEndDay
          ? ` · בתוקף עד ${formatAwardIsoDateDmy(validation.saleEndDay)}`
          : "";
        previewEl.textContent = `נמצאו ${validation.destinationsCount} יעדים במחירון אל על${validUntilPreview}`;
      }
      setAwardChartPillStatus("מסנכרן את מחירון הנקודות ל-BonusFlights...", "info");

      const resp = await sendAwardChartToServer(data);
      if (resp && resp.ok) {
        const chart = resp.chart && typeof resp.chart === "object" ? resp.chart : null;
        const count =
          (chart && Number(chart.destinations_count)) || validation.destinationsCount;
        const endDayRaw = (chart && chart.sale_end_day) || validation.saleEndDay;
        const endDayText = endDayRaw ? ` (בתוקף עד ${formatAwardIsoDateDmy(endDayRaw)})` : "";
        setAwardChartPillStatus(`✅ סונכרנו ${count} יעדים${endDayText}`, "ok");
        return { ok: true, chart };
      }

      const syncErr = `⚠️ שגיאה בסנכרון לשרת: ${(resp && resp.error) || "נסו שוב בעוד רגע"}`;
      setAwardChartPillStatus(syncErr, "err");
      return { ok: false, error: syncErr, error_code: (resp && resp.error_code) || "SYNC_FAILED" };
    } catch (err) {
      const netErr = `⚠️ שגיאת רשת בשאיבת המחירון: ${String((err && err.message) || err)}`;
      setAwardChartPillStatus(netErr, "err");
      return { ok: false, error: netErr, error_code: "NETWORK_ERROR" };
    } finally {
      awardChartSyncInFlight = false;
      setAwardChartButtonBusy(false);
    }
  }

  function applyAwardChartCollapseState() {
    const bodyEl = document.getElementById("fvp-ios-award-chart-body");
    const toggleBtn = document.getElementById("fvp-ios-award-chart-collapse");
    if (bodyEl) {
      bodyEl.style.display = awardChartWidgetCollapsed ? "none" : "flex";
    }
    if (toggleBtn) {
      toggleBtn.textContent = awardChartWidgetCollapsed ? "פתח ▾" : "מזער ▴";
    }
  }

  function mountAwardChartWidget() {
    if (!document.body || document.getElementById(AWARD_CHART_PILL_ID)) {
      return document.getElementById(AWARD_CHART_PILL_ID);
    }

    const box = document.createElement("aside");
    box.id = AWARD_CHART_PILL_ID;
    box.dir = "rtl";
    box.style.cssText = [
      "position: fixed",
      "bottom: calc(12px + env(safe-area-inset-bottom, 0px))",
      "left: 10px",
      "right: 10px",
      "margin: 0 auto",
      "max-width: 410px",
      "box-sizing: border-box",
      "z-index: 999999",
      "background: #0f172a",
      "color: #ffffff",
      "padding: 12px 14px",
      "border-radius: 14px",
      "box-shadow: 0 10px 25px rgba(15,23,42,0.45)",
      "font-family: -apple-system, BlinkMacSystemFont, sans-serif",
      "font-size: 13px",
      "display: flex",
      "flex-direction: column",
      "gap: 8px",
      "border: 1px solid rgba(56,189,248,0.45)"
    ].join(";");

    box.innerHTML = `
      <div style="display:flex;align-items:center;justify-content:space-between;gap:6px;">
        <div style="display:flex;align-items:center;gap:6px;">
          <span style="display:inline-flex;align-items:center;justify-content:center;padding:2px 7px;border-radius:7px;background:#0284c7;color:#fff;font-weight:800;font-size:11.5px;">נק׳</span>
          <strong style="font-size:13.5px;">BonusFlights · מחירון נקודות</strong>
          <span dir="ltr" style="font-size:10.5px;font-weight:700;color:#94a3b8;background:#1e293b;border:1px solid #334155;padding:1px 6px;border-radius:999px;white-space:nowrap;">v${SCRIPT_VERSION}</span>
        </div>
        <div style="display:flex;align-items:center;gap:6px;">
          <button id="fvp-ios-award-chart-collapse" type="button" style="background:#1e293b;color:#e2e8f0;border:1px solid #334155;border-radius:8px;padding:3px 8px;font-size:11.5px;cursor:pointer;">מזער ▴</button>
          <button id="fvp-ios-award-chart-close" type="button" aria-label="סגירה" style="background:transparent;color:#94a3b8;border:0;font-size:16px;cursor:pointer;padding:2px 6px;">✕</button>
        </div>
      </div>
      <div id="fvp-ios-award-chart-body" style="display:flex;flex-direction:column;gap:8px;">
        <div id="fvp-ios-award-chart-preview" style="font-size:12.5px;color:#bae6fd;line-height:1.4;">מוכן לסנכרון רבעוני של מחירון נקודות אל על הרשמי.</div>
        <button id="fvp-ios-award-chart-sync-btn" type="button" style="background:#0284c7;color:#fff;border:none;border-radius:10px;padding:11px 12px;font-weight:700;cursor:pointer;font-size:14px;width:100%;">
          🔄 סנכרן מחירון נקודות אל על ל-BonusFlights
        </button>
        <div id="fvp-ios-award-chart-status" style="font-size:12px;font-weight:600;color:#cbd5e1;line-height:1.45;"></div>
      </div>
    `;
    document.body.appendChild(box);

    const collapseBtn = document.getElementById("fvp-ios-award-chart-collapse");
    if (collapseBtn) {
      collapseBtn.addEventListener("click", () => {
        awardChartWidgetCollapsed = !awardChartWidgetCollapsed;
        applyAwardChartCollapseState();
      });
    }
    const closeBtn = document.getElementById("fvp-ios-award-chart-close");
    if (closeBtn) {
      closeBtn.addEventListener("click", () => {
        awardChartWidgetClosedByUser = true;
        box.remove();
      });
    }
    const syncBtn = document.getElementById("fvp-ios-award-chart-sync-btn");
    if (syncBtn) {
      syncBtn.addEventListener("click", () => {
        fetchAndSyncAwardChart();
      });
    }
    applyAwardChartCollapseState();
    return box;
  }

  function runAwardChartPageMode() {
    mountAwardChartWidget();
    if (typeof MutationObserver !== "undefined" && document.documentElement) {
      const obs = new MutationObserver(() => {
        if (!awardChartWidgetClosedByUser && !document.getElementById(AWARD_CHART_PILL_ID)) {
          mountAwardChartWidget();
        }
      });
      obs.observe(document.documentElement, { childList: true, subtree: true });
    }
    maybeRunAwardChartAutoSync();
  }

  // ============================================================================
  // SCHEDULED & CHAINED AUTO-SYNC (#autosync=...) FOR SHIELD TV / AUTOMATION
  // Uses URL hash fragments (#autosync=...) rather than query strings (?...)
  // because El Al's server/WAF rejects unknown query parameters with "Request Not Allowed".
  // Hash fragments are never transmitted in the HTTP request.
  //
  // Supports:
  //   1. Standalone triggers:
  //      - /heb/frequentflyer/awardtickets#autosync=1
  //      - /heb/frequentflyer/deals/weeklypoints/weekly_points#autosync=1
  //      - /rbddataclients/#autosync=all   (or holidays / date&date=YYYY-MM-DD)
  //   2. Full 3-in-1 chained suite (start on awardtickets):
  //      - /heb/frequentflyer/awardtickets#autosync=suite
  //        (or #autosync=suite_holidays for holidays instead of full-year RBD)
  //        Step 1: Award Chart -> Step 2: Tuesday Deal -> Step 3: RBD Availability
  // ============================================================================
  const ELAL_RBD_PAGE_URL = "https://www.elal.com/rbddataclients/";
  let autoSyncTriggered = false;

  function getAutoSyncParams(hrefOverride) {
    try {
      const rawHref =
        typeof hrefOverride === "string"
          ? hrefOverride
          : (window.location && window.location.href) || "";
      const urlObj = new URL(rawHref);
      const rawHash = String(urlObj.hash || "").replace(/^#/, "").trim();
      const hashQuery = rawHash.includes("?")
        ? rawHash.slice(rawHash.indexOf("?") + 1)
        : rawHash;
      const hashParams = new URLSearchParams(hashQuery);
      const searchParams = urlObj.searchParams;
      const mode = String(
        hashParams.get("autosync") || searchParams.get("autosync") || ""
      )
        .trim()
        .toLowerCase();
      const dateIso = String(
        hashParams.get("date") || searchParams.get("date") || ""
      ).trim();
      return { mode, dateIso };
    } catch (_err) {
      return { mode: "", dateIso: "" };
    }
  }

  function resolveAutoSyncNextUrl(stage, mode) {
    const cleanMode = String(mode || "").trim().toLowerCase();
    if (cleanMode !== "suite" && cleanMode !== "suite_holidays") {
      return "";
    }
    if (stage === "award_chart") {
      return `${ELAL_TUESDAY_DEAL_URL}#autosync=${cleanMode}`;
    }
    if (stage === "tuesday") {
      const rbdMode = cleanMode === "suite_holidays" ? "holidays" : "all";
      return `${ELAL_RBD_PAGE_URL}#autosync=${rbdMode}`;
    }
    return "";
  }

  async function maybeRunAwardChartAutoSync() {
    const { mode } = getAutoSyncParams();
    if (
      !mode ||
      autoSyncTriggered ||
      !["1", "true", "chart", "suite", "suite_holidays"].includes(mode)
    ) {
      return;
    }
    autoSyncTriggered = true;
    await acquireScreenWakeLock();
    setAwardChartPillStatus("🤖 הפעלה אוטומטית: ממתין לטעינת העמוד (3 שנ')...", "info");
    await sleep(3000);

    await fetchAndSyncAwardChart();

    const nextUrl = resolveAutoSyncNextUrl("award_chart", mode);
    if (nextUrl) {
      setAwardChartPillStatus(
        "🤖 שלב 1/3 (מחירון נקודות) הסתיים. ממשיך אוטומטית למבצע יום שלישי בעוד 3 שנ'...",
        "info"
      );
      await sleep(3000);
      window.location.href = nextUrl;
    } else {
      await releaseScreenWakeLock();
    }
  }

  async function maybeRunTuesdayAutoSync() {
    const { mode } = getAutoSyncParams();
    if (
      !mode ||
      autoSyncTriggered ||
      !["1", "true", "tuesday", "suite", "suite_holidays"].includes(mode)
    ) {
      return;
    }
    autoSyncTriggered = true;
    await acquireScreenWakeLock();
    await sleep(2500);

    // Wait up to 15s if the initial 900ms auto-scan is currently uploading to the server
    let waitedMs = 0;
    while (tuesdaySyncInFlight && waitedMs < 15000) {
      await sleep(500);
      waitedMs += 500;
    }

    if (!tuesdayLastAutoSyncedFingerprint) {
      await scanAndSyncTuesdayDeal({
        auto: true,
        silentIfEmpty: mode === "suite" || mode === "suite_holidays"
      });
    }

    const nextUrl = resolveAutoSyncNextUrl("tuesday", mode);
    if (nextUrl) {
      setTuesdayPillStatus(
        "🤖 שלב 2/3 (מבצע יום שלישי) נבדק. ממשיך אוטומטית לזמינות כרטיסי הבונוס בעוד 3 שנ'...",
        "info"
      );
      await sleep(3000);
      window.location.href = nextUrl;
    } else {
      await releaseScreenWakeLock();
    }
  }

  async function maybeRunRbdAutoSync() {
    const { mode, dateIso } = getAutoSyncParams();
    if (
      !mode ||
      autoSyncTriggered ||
      !["1", "true", "all", "holidays", "date"].includes(mode)
    ) {
      return;
    }
    autoSyncTriggered = true;

    const targetMode =
      mode === "holidays" ? "holidays" : mode === "date" ? "date" : "all";
    const modeSelectEl = document.getElementById("fvp-mode-select");
    const dateInputEl = document.getElementById("fvp-target-date");
    const statusEl = document.getElementById("fvp-sync-status");

    if (modeSelectEl) {
      modeSelectEl.value = targetMode;
    }
    if (targetMode === "date" && dateInputEl && /^\d{4}-\d{2}-\d{2}$/.test(dateIso)) {
      dateInputEl.value = dateIso;
    }
    updateButtonLabelForSelection();

    const modeLabel =
      targetMode === "holidays"
        ? "חגי וחופשות השנה"
        : targetMode === "date"
          ? "תאריך ספציפי"
          : "כל השנה המלאה";
    if (statusEl) {
      statusEl.textContent = `🤖 הפעלה אוטומטית: מתחיל סנכרון ${modeLabel} בעוד 4 שנ'...`;
    }

    await sleep(4000);
    if (!autoPilotRunning) {
      runAutoPilot(false);
    }
  }

  window.__FVP_IOS_AUTOSYNC__ = {
    getAutoSyncParams,
    resolveAutoSyncNextUrl
  };

  window.__FVP_IOS_TUESDAY_SCANNER__ = {
    isIsraelTuesdayNow,
    extractTuesdayPreviewFromText,
    extractTextFromHtmlDocument,
    readTuesdayRenderedPageText,
    sendTuesdayDealToServer,
    scanAndSyncTuesdayDeal,
    mountTuesdayDealWidget,
    trySyncTuesdayDealFromRbdPage
  };

  window.__FVP_IOS_AWARD_CHART_SCANNER__ = {
    AWARD_CHART_URL_RE,
    ELAL_AWARD_CHART_API_PATH,
    AWARD_CHART_PILL_ID,
    formatAwardIsoDateDmy,
    validateClubAirRatesPayload,
    sendAwardChartToServer,
    fetchAndSyncAwardChart,
    mountAwardChartWidget
  };

  const currentPageHref = String((window.location && window.location.href) || "");
  if (TUESDAY_URL_RE.test(currentPageHref)) {
    runTuesdayDealPageMode();
  } else if (AWARD_CHART_URL_RE.test(currentPageHref)) {
    runAwardChartPageMode();
  } else {
    installPassiveXhrHook();
    createFloatingBadge();
    maybeRunRbdAutoSync();

    const observer = new MutationObserver(() => {
      createFloatingBadge();
      syncVisibleRowsPassive();
    });
    observer.observe(document.documentElement, { childList: true, subtree: true });
  }
})();
