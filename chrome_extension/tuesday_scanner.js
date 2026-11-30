/**
 * El Al Tuesday 50% Points Deal Scanner (`chrome_extension/tuesday_scanner.js`)
 * Runs on `https://www.elal.com/heb/frequentflyer/deals/weeklypoints*`.
 * Scans the live rendered DOM in the user's real Chrome browser (passing WAAP naturally),
 * previews parsed Economy-only departure periods & cities (never mixing Business/Premium),
 * auto-syncs once on valid deal detection, and provides a one-click floating RTL status pill.
 */
(() => {
  "use strict";

  const DEFAULT_SERVER_URL = "https://breezyflights.com";
  const STORAGE_KEY_SERVER = "fvp_tuesday_server_url";
  const PILL_ID = "fvp-tuesday-scanner-pill";

  const PERIOD_RE = /(\d{1,2})\.(\d{1,2})\.(\d{2,4})\s*[-–—]\s*(\d{1,2})\.(\d{1,2})\.(\d{2,4})/;
  const ECONOMY_RE = /(?:מחלקת\s+)?תיירים\s*[:：]|Economy(?:\s+Class)?\s*[:：]/i;
  const NON_ECONOMY_RE =
    /(?:מחלקת\s+)?(?:עסקים|פרימיום|ראשונה)\s*[:：]|(?:Business|Premium|First)(?:\s+Class)?\s*[:：]/i;
  const DISCLAIMER_RE =
    /(?:בכפוף\s+לתנאי|ט\.ל\.ח|תנאי\s+המבצע|תקנון|הזמינו\s+עכשיו|כל\s+הזכויות|^\s*\*)/i;

  function cleanLines(rawText) {
    return String(rawText || "")
      .replace(/[\u200b-\u200f\u202a-\u202e\u2066-\u2069\ufeff]/g, "")
      .replace(/\u00a0/g, " ")
      .replace(/\r\n/g, "\n")
      .replace(/\r/g, "\n")
      .split("\n")
      .map((l) => l.replace(/[ \t]+/g, " ").trim())
      .filter(Boolean);
  }

  function parseDmyDateUtcMs(dayStr, monthStr, yearStr) {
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

  /**
   * Client-side preview extractor: strictly isolates Economy destinations per period
   * without ever mixing Business or Premium destinations.
   */
  function extractPreviewFromText(rawText) {
    const lines = cleanLines(rawText);
    const fullText = lines.join("\n");
    const periodReG = new RegExp(PERIOD_RE.source, "g");
    const anchors = [];
    let m;
    while ((m = periodReG.exec(fullText)) !== null) {
      const startMs = parseDmyDateUtcMs(m[1], m[2], m[3]);
      const endMs = parseDmyDateUtcMs(m[4], m[5], m[6]);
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
    const uniqueCities = new Set();

    for (let a = 0; a < anchors.length; a += 1) {
      if (!anchors[a].isValid) continue;
      const sliceStart = anchors[a].end;
      const sliceEnd = a + 1 < anchors.length ? anchors[a + 1].start : fullText.length;
      const slice = fullText
        .slice(sliceStart, sliceEnd)
        .split("\n")
        .map((l) => l.trim())
        .filter(Boolean);

      const chunks = [];
      let inEconomy = false;
      for (const line of slice) {
        const econM = ECONOMY_RE.exec(line);
        if (econM) {
          let after = line.slice(econM.index + econM[0].length).trim();
          const nonEconInline = NON_ECONOMY_RE.exec(after);
          if (nonEconInline) {
            after = after.slice(0, nonEconInline.index).trim();
            inEconomy = false;
          } else {
            const discInline = DISCLAIMER_RE.exec(after);
            if (discInline) {
              after = after.slice(0, discInline.index).trim();
              inEconomy = false;
            } else {
              inEconomy = true;
            }
          }
          if (after) chunks.push(after);
          continue;
        }

        if (!inEconomy) continue;

        const nonEcon = NON_ECONOMY_RE.exec(line);
        if (nonEcon) {
          const prefix = line.slice(0, nonEcon.index).trim();
          if (prefix) chunks.push(prefix);
          inEconomy = false;
          continue;
        }
        const disc = DISCLAIMER_RE.exec(line);
        if (disc) {
          const prefix = line.slice(0, disc.index).trim();
          if (prefix) chunks.push(prefix);
          inEconomy = false;
          continue;
        }
        if (/https?:\/\//i.test(line) || line.length > 140) {
          inEconomy = false;
          continue;
        }
        chunks.push(line);
      }

      const periodCities = [];
      const seenInPeriod = new Set();
      for (const ch of chunks) {
        for (const rawTok of ch.split(/[,،•|;]+/)) {
          const tok = rawTok.replace(/^[\s\-–—•·*]+|[\s\-–—•·*.:;]+$/g, "").trim();
          if (!tok || tok.length < 2 || /^[\d.\-/]+$/.test(tok)) continue;
          const key = tok.toLowerCase();
          if (!seenInPeriod.has(key)) {
            seenInPeriod.add(key);
            periodCities.push(tok);
            uniqueCities.add(key);
          }
        }
      }

      if (periodCities.length > 0) {
        periods.push({
          label: anchors[a].label,
          economyCities: periodCities
        });
      }
    }

    return {
      periods,
      periodsCount: periods.length,
      uniqueEconomyCitiesCount: uniqueCities.size
    };
  }

  function readRenderedPageText() {
    if (typeof document === "undefined" || !document.body) return "";
    // Exclude our own injected pill text when reading page text
    const pill = document.getElementById(PILL_ID);
    const pillText = pill ? String(pill.innerText || pill.textContent || "") : "";
    const mainEl = document.querySelector("main") || document.body;
    let raw = String(mainEl.innerText || mainEl.textContent || "");
    if (pillText && raw.includes(pillText)) {
      raw = raw.replace(pillText, "");
    }
    return raw.trim();
  }

  let lastAutoSyncedFingerprint = "";
  let syncInFlight = false;

  function loadServerUrl(callback) {
    try {
      if (typeof chrome !== "undefined" && chrome.storage && chrome.storage.local) {
        chrome.storage.local.get([STORAGE_KEY_SERVER], (res) => {
          const url = (res && res[STORAGE_KEY_SERVER]) || DEFAULT_SERVER_URL;
          callback(String(url).replace(/\/+$/, ""));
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

  function sendDealToBackground(rawText, serverUrl) {
    return new Promise((resolve) => {
      if (typeof chrome === "undefined" || !chrome.runtime || !chrome.runtime.sendMessage) {
        resolve({ ok: false, error: "chrome.runtime unavailable" });
        return;
      }
      chrome.runtime.sendMessage(
        {
          action: "SYNC_TUESDAY_DEAL",
          rawText,
          sourceUrl: (typeof window !== "undefined" && window.location && window.location.href) || "",
          serverUrl: serverUrl || DEFAULT_SERVER_URL
        },
        (resp) => {
          if (chrome.runtime.lastError) {
            resolve({ ok: false, error: chrome.runtime.lastError.message });
            return;
          }
          resolve(resp || { ok: false, error: "Empty response from background worker" });
        }
      );
    });
  }

  function setStatusMessage(text, tone) {
    const statusEl = document.getElementById("fvp-tuesday-status");
    if (!statusEl) return;
    statusEl.textContent = text;
    statusEl.style.color =
      tone === "ok" ? "#0C7A60" : tone === "err" ? "#B42318" : "#334E68";
  }

  async function scanAndSync(opts) {
    const options = opts || {};
    if (syncInFlight) return { ok: false, skipped: true };

    const rawText =
      typeof options.rawText === "string" ? options.rawText : readRenderedPageText();
    const preview = extractPreviewFromText(rawText);
    const previewEl = document.getElementById("fvp-tuesday-preview");
    if (previewEl) {
      previewEl.textContent =
        preview.periodsCount > 0
          ? `זוהו ${preview.periodsCount} תקופות המראה · ${preview.uniqueEconomyCitiesCount} יעדי תיירים`
          : "טרם זוהו תקופות מבצע פעילות בעמוד";
    }

    if (preview.periodsCount === 0) {
      if (!options.silentIfEmpty) {
        setStatusMessage("לא זוהו יעדי תיירים בעמוד (ייתכן שהמבצע טרם פורסם היום).", "err");
      }
      return { ok: false, preview, error: "NO_DEAL_FOUND" };
    }

    const fingerprint = `${preview.periodsCount}:${preview.uniqueEconomyCitiesCount}:${preview.periods.map((p) => p.label).join(",")}`;
    if (options.auto && fingerprint === lastAutoSyncedFingerprint) {
      return { ok: true, skipped: true, preview };
    }

    syncInFlight = true;
    setStatusMessage("שולח נתוני מבצע אל BreezyFlights...", "info");

    const serverUrl = await new Promise((resolve) => {
      const inputEl = document.getElementById("fvp-tuesday-server-input");
      if (inputEl && inputEl.value && inputEl.value.trim()) {
        const clean = inputEl.value.trim().replace(/\/+$/, "");
        saveServerUrl(clean);
        resolve(clean);
      } else {
        loadServerUrl(resolve);
      }
    });

    const resp = await sendDealToBackground(rawText, serverUrl);
    syncInFlight = false;

    if (resp && resp.ok) {
      lastAutoSyncedFingerprint = fingerprint;
      setStatusMessage(
        `✓ סונכרן בהצלחה (${resp.periods_count || preview.periodsCount} תקופות · ${resp.economy_destinations_count || preview.uniqueEconomyCitiesCount} יעדי תיירים)`,
        "ok"
      );
    } else {
      setStatusMessage(
        `שגיאה בסנכרון: ${(resp && resp.error) || "נסו שוב בעוד רגע"}`,
        "err"
      );
    }
    return { ...resp, preview };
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
      "width:320px",
      "max-width:calc(100vw - 24px)",
      "background:#FFFFFF",
      "border:1px solid #F3CE8E",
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
      '    <span style="display:inline-flex;align-items:center;justify-content:center;padding:2px 8px;border-radius:7px;background:#C67A12;color:#FFFFFF;font-weight:800;font-size:12px;">50%</span>',
      '    <strong style="font-size:14px;color:#0B1F3A;">BreezyFlights · מבצע שלישי</strong>',
      "  </div>",
      '  <button type="button" id="fvp-tuesday-close" aria-label="סגירה" style="border:0;background:transparent;color:#486581;font-size:16px;cursor:pointer;padding:2px 6px;">✕</button>',
      "</div>",
      '<div id="fvp-tuesday-preview" style="font-size:12.5px;color:#243B53;margin-block-end:8px;">סורק את עמוד המבצע...</div>',
      '<div style="display:flex;gap:8px;align-items:center;margin-block-end:8px;">',
      '  <button type="button" id="fvp-tuesday-sync-btn" style="flex:1;border:0;border-radius:9px;background:#0B1F3A;color:#FFFFFF;font-weight:700;font-size:13px;padding:8px 12px;cursor:pointer;">שלח מבצע ל-BreezyFlights</button>',
      "</div>",
      '<details style="font-size:11.5px;color:#486581;">',
      '  <summary style="cursor:pointer;">הגדרות שרת יעד</summary>',
      '  <input id="fvp-tuesday-server-input" type="url" dir="ltr" style="width:100%;box-sizing:border-box;margin-block-start:6px;padding:5px 8px;border:1px solid #CBD5E1;border-radius:6px;font-size:12px;" />',
      "</details>",
      '<div id="fvp-tuesday-status" style="margin-block-start:6px;font-size:12px;font-weight:600;color:#334E68;"></div>'
    ].join("");

    document.body.appendChild(pill);

    const serverInput = document.getElementById("fvp-tuesday-server-input");
    loadServerUrl((url) => {
      if (serverInput) serverInput.value = url;
    });

    const closeBtn = document.getElementById("fvp-tuesday-close");
    if (closeBtn) {
      closeBtn.addEventListener("click", () => pill.remove());
    }

    const syncBtn = document.getElementById("fvp-tuesday-sync-btn");
    if (syncBtn) {
      syncBtn.addEventListener("click", () => {
        scanAndSync({ auto: false, silentIfEmpty: false });
      });
    }

    return pill;
  }

  if (typeof window !== "undefined") {
    window.__FVP_TUESDAY_SCANNER__ = {
      extractPreviewFromText,
      readRenderedPageText,
      scanAndSync,
      mountWidget
    };
  }

  // Only auto-mount & auto-scan when actually running on El Al's weeklypoints URL
  if (
    typeof window !== "undefined" &&
    window.location &&
    /elal\.com\/heb\/frequentflyer\/deals\/weeklypoints/i.test(String(window.location.href || ""))
  ) {
    mountWidget();
    setTimeout(() => {
      scanAndSync({ auto: true, silentIfEmpty: true });
    }, 900);

    if (typeof MutationObserver !== "undefined" && document.body) {
      let debounceTimer = null;
      const obs = new MutationObserver(() => {
        if (lastAutoSyncedFingerprint) {
          obs.disconnect();
          return;
        }
        clearTimeout(debounceTimer);
        debounceTimer = setTimeout(() => {
          scanAndSync({ auto: true, silentIfEmpty: true });
        }, 700);
      });
      obs.observe(document.body, { childList: true, subtree: true });
    }
  }
})();
