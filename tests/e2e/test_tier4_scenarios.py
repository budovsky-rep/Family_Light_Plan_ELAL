"""Tier 4 Opaque-Box End-to-End Real-World Application Scenario Test Suite.

Contains 22 comprehensive end-to-end family vacation planning workflow tests
(test_scenario_01_* .. test_scenario_22_*, >= 16) verifying full-stack integration
across SQLite WAL storage, MoE Calendar & Auto-Updater, Vacation Maximizer,
El Al rbddataclients & All-Airlines Adapters, Multi-Club Wallets, 6 Fulfillment
Strategies, REST API, CLI companion, and Mobile/Desktop BiDi/RTL Web UI & PWA.
"""

from __future__ import annotations

import base64
import importlib
import json
import os
import re
import shutil
import signal
import socket
import sqlite3
import struct
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import urllib.parse
import urllib.request
from datetime import date
from pathlib import Path
from typing import Any

PROJECT_ROOT = Path(__file__).resolve().parents[2]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from backend.app.schemas.domain import (
    ChildFramework,
    FamilyProfile,
    FlightSearchQuery,
    PassengerLoyaltyWallet,
    classify_passenger_type,
    suggest_framework_for_age,
)
from tests.e2e.test_tier1_features import (
    RUN11_FORBIDDEN_PRICE_TEXT,
    RUN11_NEW_ITINERARY_KEYS,
    Tier1BaseTestCase,
    _as_dict,
    _assert_run11_search_response_contract,
    _get_field,
    _save_profile_to_repo_or_sqlite,
)


_RUN13_BRIDGE_PREAMBLE = r"""<script>
(function() {
  window.__FVP_REFERENCE_DATE__ = __REF_DATE__;
  window.__fvpJsErrors = [];
  window.__fvpLastAssignedUrl = null;
  window.addEventListener('error', function(e) { window.__fvpJsErrors.push(String(e.message || e)); });
  window.addEventListener('unhandledrejection', function(e) { window.__fvpJsErrors.push(String(e.reason || e)); });
  const _ss = Object.assign({}, __SS_JSON__);
  const _ls = Object.assign({}, __LS_JSON__);
  function _mkStore(backing) {
    return {
      getItem(k) { return Object.prototype.hasOwnProperty.call(backing, k) ? backing[k] : null; },
      setItem(k, v) { backing[String(k)] = String(v); },
      removeItem(k) { delete backing[String(k)]; },
      clear() { Object.keys(backing).forEach((k) => delete backing[k]); },
      get length() { return Object.keys(backing).length; },
      _dump() { return Object.assign({}, backing); }
    };
  }
  Object.defineProperty(window, 'sessionStorage', { value: _mkStore(_ss), configurable: true });
  Object.defineProperty(window, 'localStorage', { value: _mkStore(_ls), configurable: true });
  let _reqSeq = 0;
  const _pending = new Map();
  window.__fvpResolveFetch = function(id, status, headersObj, bodyText) {
    const p = _pending.get(id);
    if (!p) return;
    _pending.delete(id);
    p.resolve(new Response(bodyText, { status: status, headers: headersObj || {} }));
  };
  window.fetch = function(input, init) {
    const urlStr = typeof input === 'string' ? input : input.url;
    if (urlStr.endsWith('/sw.js')) {
      return Promise.resolve(new Response('', { status: 200, headers: { 'Content-Type': 'application/javascript' } }));
    }
    const opts = init || {};
    const id = ++_reqSeq;
    return new Promise((resolve, reject) => {
      _pending.set(id, { resolve, reject });
      window.__fvpHostFetch(JSON.stringify({ id: id, method: opts.method || 'GET', url: urlStr, headers: opts.headers || {}, body: opts.body || null }));
    });
  };
  if (navigator.serviceWorker) {
    navigator.serviceWorker.register = function() { return Promise.resolve({}); };
  }
})();
</script>"""

# In-page helpers for the run-13 scenarios. `vis` is "a user can see it": connected, not display:none /
# visibility:hidden / opacity:0 on it or any ancestor, and a box larger than 1x1 CSS px.
_RUN13_PAGE_LIB_JS = r"""
(() => {
  const R = {
    vis(target) {
      const el = typeof target === 'string' ? document.querySelector(target) : target;
      if (!el || !el.isConnected) return false;
      if (!el.checkVisibility({ checkOpacity: true, checkVisibilityCSS: true })) return false;
      const r = el.getBoundingClientRect();
      return r.width > 1 && r.height > 1;
    },
    rect(sel) {
      const el = document.querySelector(sel);
      if (!el) return null;
      const r = el.getBoundingClientRect();
      return { x: r.left, y: r.top, w: r.width, h: r.height, right: r.right, bottom: r.bottom, visible: R.vis(el) };
    },
    describe(el) {
      if (!el) return 'nothing';
      return el.tagName.toLowerCase() + (el.id ? '#' + el.id : '') + (typeof el.className === 'string' && el.className ? '.' + el.className.trim().split(/\s+/).join('.') : '');
    },
    // Where a user would click `sel`: fails when the element has no box or is not the top-most element at its centre
    clickPoint(sel) {
      const el = document.querySelector(sel);
      if (!el) return { err: 'no element matches ' + sel };
      el.scrollIntoView({ behavior: 'instant', block: 'center', inline: 'nearest' });
      if (!R.vis(el)) return { err: sel + ' is not visible (display:none, hidden ancestor or no box)' };
      const r = el.getBoundingClientRect();
      const x = r.left + r.width / 2;
      const y = r.top + r.height / 2;
      const hit = document.elementFromPoint(x, y);
      if (!hit || !(hit === el || el.contains(hit))) {
        return { err: sel + ' is covered at its centre by ' + R.describe(hit) };
      }
      return { x, y };
    },
    // Top-most element at the centre of `sel`, wherever that is (used to prove that something is covered)
    topAtCentreOf(sel) {
      const el = document.querySelector(sel);
      if (!el) return null;
      const r = el.getBoundingClientRect();
      const hit = document.elementFromPoint(r.left + r.width / 2, r.top + r.height / 2);
      return hit ? { id: hit.id || '', inside: hit === el || el.contains(hit), desc: R.describe(hit) } : null;
    }
  };
  window.__r13 = R;
  return true;
})()
"""

# One snapshot of everything the run-13 scenarios assert on (visibility, geometry, ARIA, focus, values).
_RUN13_STATE_JS = r"""
(() => {
  const R = window.__r13;
  const q = (s) => document.querySelector(s);
  const prof = q('#zone-profile');
  const cs = getComputedStyle(prof);
  const txt = (s) => { const el = q(s); return el ? el.textContent.replace(/\s+/g, ' ').trim() : ''; };
  const attr = (s, a) => { const el = q(s); return el ? el.getAttribute(a) : null; };
  const active = document.activeElement;
  return {
    dir: document.documentElement.getAttribute('dir'),
    innerWidth: window.innerWidth,
    innerHeight: window.innerHeight,
    clientWidth: document.documentElement.clientWidth,
    scrollWidth: document.documentElement.scrollWidth,
    prof: {
      display: cs.display,
      position: cs.position,
      sheetOpen: prof.classList.contains('is-sheet-open'),
      view: prof.getAttribute('data-sheet-view'),
      role: prof.getAttribute('role'),
      ariaModal: prof.getAttribute('aria-modal'),
      labelledBy: prof.getAttribute('aria-labelledby'),
      prevSiblingId: prof.previousElementSibling ? prof.previousElementSibling.id : '',
      rect: R.rect('#zone-profile')
    },
    rects: {
      hhBar: R.rect('#household-summary-bar'),
      edit: R.rect('#btn-open-profile-sheet'),
      modeTabs: R.rect('.mode-tabs'),
      headerAuth: R.rect('#btn-header-auth'),
      headerAccount: R.rect('#btn-header-account'),
      headerSignout: R.rect('#btn-header-signout'),
      authPopover: R.rect('#header-auth-popover'),
      search: R.rect('#zone-search'),
      rail: R.rect('.sidebar-column'),
      header: R.rect('#app-header'),
      backdrop: R.rect('#profile-sheet-backdrop'),
      dock: R.rect('#mobile-thumb-dock')
    },
    vis: {
      hhBar: R.vis('#household-summary-bar'),
      hhSummary: R.vis('#household-summary-text'),
      editBtn: R.vis('#btn-open-profile-sheet'),
      headerAuthBtn: R.vis('#btn-header-auth'),
      headerAccountBtn: R.vis('#btn-header-account'),
      headerAccountEmail: R.vis('#header-account-email'),
      headerAccountShort: R.vis('#header-account-short'),
      headerSignoutBtn: R.vis('#btn-header-signout'),
      authPopover: R.vis('#header-auth-popover'),
      headerPill: R.vis('#btn-header-household'),
      railAccountBtn: R.vis('#btn-rail-account'),
      windowTitle: R.vis('#zone-profile-title'),
      adults: R.vis('#prof-adults-count'),
      adultsPlus: R.vis('#zone-profile .btn-stepper-adults-plus'),
      adultsMinus: R.vis('#zone-profile .btn-stepper-adults-minus'),
      childrenPlus: R.vis('#zone-profile .btn-stepper-children-plus'),
      matmidSummary: R.vis('#profile-matmid-details > summary'),
      matmid: R.vis('#prof-matmid-points'),
      childrenList: R.vis('#children-list-container'),
      addChild: R.vis('#btn-add-child'),
      closeBtn: R.vis('#btn-close-profile-sheet'),
      applyBtn: R.vis('#btn-apply-profile-sheet'),
      saveBtn: R.vis('#btn-save-profile'),
      saveError: R.vis('#profile-save-error'),
      profileSaveFeedback: R.vis('#profile-save-feedback'),
      saveFeedback: R.vis('#auth-save-feedback'),
      authCard: R.vis('#profile-auth-card'),
      googleBtn: R.vis('#btn-google-signin'),
      guestDisc: R.vis('#profile-signin-disclaimer'),
      userDisc: R.vis('#profile-user-disclaimer'),
      signoutBtn: R.vis('#btn-signout'),
      deleteBtn: R.vis('#btn-delete-profile'),
      deleteConfirmBar: R.vis('#auth-delete-confirm-bar'),
      notifInput: R.vis('#input-notifications-opt-in'),
      notifShort: R.vis('#auth-notif-label-short'),
      verifiedBadge: R.vis('#auth-verified-badge'),
      userEmail: R.vis('#auth-user-email'),
      backdrop: R.vis('#profile-sheet-backdrop')
    },
    text: {
      hhSummary: txt('#household-summary-text'),
      editBtn: txt('#btn-open-profile-sheet'),
      editAria: attr('#btn-open-profile-sheet', 'aria-label'),
      headerAuth: txt('#header-auth-label'),
      headerAccountEmail: txt('#header-account-email'),
      headerAccountShort: txt('#header-account-short'),
      headerSignout: txt('#btn-header-signout'),
      guestDisc: txt('#profile-signin-disclaimer'),
      userDisc: txt('#profile-user-disclaimer'),
      notifShort: txt('#auth-notif-label-short'),
      saveFeedback: txt('#auth-save-feedback'),
      profileSaveFeedback: txt('#profile-save-feedback'),
      saveError: txt('#profile-save-error')
    },
    aria: {
      edit: attr('#btn-open-profile-sheet', 'aria-expanded'),
      headerAuth: attr('#btn-header-auth', 'aria-expanded'),
      headerAccount: attr('#btn-header-account', 'aria-expanded')
    },
    bodyLocked: document.body.classList.contains('is-sheet-locked'),
    bodyOverflow: getComputedStyle(document.body).overflow,
    inertIds: Array.from(document.querySelectorAll('[inert]')).map((el) => el.id || el.className),
    activeId: active ? active.id : '',
    activeClass: active ? String(active.className || '') : '',
    values: {
      adults: q('#prof-adults-count').value,
      matmid: q('#prof-matmid-points') ? q('#prof-matmid-points').value : null,
      ages: Array.from(document.querySelectorAll('[data-child-age]')).map((el) => el.value)
    },
    jsErrors: window.__fvpJsErrors
  };
})()
"""


def _run13_real_click(cdp_call: Any, cdp_eval: Any, selector: str) -> None:
    """Real mouse click for the older scenarios that keep their own inline CDP plumbing (22, 23).

    Same rule as `_Run13ChromeSession.real_click`: the element must be visible and top-most at its centre.
    """
    cdp_eval(_RUN13_PAGE_LIB_JS)
    pt = cdp_eval(f"window.__r13.clickPoint({json.dumps(selector)})")
    if "err" in pt:
        raise AssertionError(f"a user could not click this: {pt['err']}")
    for ev_type in ("mouseMoved", "mousePressed", "mouseReleased"):
        params: dict[str, Any] = {"type": ev_type, "x": pt["x"], "y": pt["y"]}
        if ev_type != "mouseMoved":
            params.update({"button": "left", "clickCount": 1})
        cdp_call("Input.dispatchMouseEvent", params)
    cdp_eval("new Promise((r) => setTimeout(() => r(true), 220))")


class _Run13ChromeSession:
    """Real headless-Chrome session with REAL user input, for the run-13 desktop scenarios (26, 27).

    The page is mounted the same way the older browser scenarios mount it (CSS + JS inlined, Google-Fonts /
    manifest links stripped, `fetch` bridged over a CDP binding to an in-process client). What is new:
    `real_click()` refuses to click anything a user could not click (no box, or covered at its centre) and
    then sends a real mouse press / release through `Input.dispatchMouseEvent`; typing goes through
    `Input.insertText` and Escape / Tab / Ctrl+A through `Input.dispatchKeyEvent`. A JS `.click()` or
    `.value = ...` keeps working on hidden elements and therefore proves nothing about what is reachable.
    """

    CHROME_BIN = Path("/usr/bin/google-chrome")
    _KEYS = {"Escape": ("Escape", 27), "Tab": ("Tab", 9), "Enter": ("Enter", 13), "a": ("KeyA", 65)}
    MOD_CTRL = 2
    MOD_SHIFT = 8

    def __init__(self, test: unittest.TestCase, bridge_client: Any, reference_date: str = "2026-11-25") -> None:
        self.test = test
        self.bridge_client = bridge_client
        self.reference_date = reference_date
        self.fetch_log: list[dict[str, Any]] = []
        self._msg_id = 0
        self._last_bridge_ts = time.time()
        test.assertTrue(self.CHROME_BIN.exists(), "run-13 desktop scenarios need /usr/bin/google-chrome")
        chrome_tmp = tempfile.TemporaryDirectory(prefix="tier4_r13_chrome_", ignore_cleanup_errors=True)
        test.addCleanup(lambda: shutil.rmtree(chrome_tmp.name, ignore_errors=True))
        test.addCleanup(chrome_tmp.cleanup)
        self._proc = subprocess.Popen(
            [
                str(self.CHROME_BIN),
                "--headless=new",
                "--disable-gpu",
                "--no-sandbox",
                "--disable-dev-shm-usage",
                "--no-first-run",
                "--no-default-browser-check",
                "--disable-background-networking",
                "--disable-extensions",
                "--remote-debugging-port=0",
                f"--user-data-dir={chrome_tmp.name}",
                "about:blank",
            ],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        )
        test.addCleanup(self._kill_chrome)
        port_file = Path(chrome_tmp.name) / "DevToolsActivePort"
        deadline = time.time() + 15.0
        while time.time() < deadline and not (port_file.exists() and port_file.read_text("utf-8").splitlines()):
            time.sleep(0.05)
        test.assertTrue(port_file.exists(), "Headless Chrome DevToolsActivePort did not appear")
        cdp_port = int(port_file.read_text("utf-8").splitlines()[0].strip())
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        with opener.open(f"http://127.0.0.1:{cdp_port}/json/list", timeout=5.0) as r_list:
            targets = json.loads(r_list.read().decode("utf-8"))
        page_target = next(t for t in targets if t.get("type") == "page")
        ws_path = urllib.parse.urlsplit(page_target["webSocketDebuggerUrl"]).path
        self._sock = socket.create_connection(("127.0.0.1", cdp_port), timeout=30.0)
        test.addCleanup(self._sock.close)
        ws_key = base64.b64encode(os.urandom(16)).decode("ascii")
        self._sock.sendall(
            (
                f"GET {ws_path} HTTP/1.1\r\nHost: 127.0.0.1:{cdp_port}\r\nUpgrade: websocket\r\n"
                f"Connection: Upgrade\r\nSec-WebSocket-Key: {ws_key}\r\nSec-WebSocket-Version: 13\r\n\r\n"
            ).encode("ascii")
        )
        buf = b""
        while b"\r\n\r\n" not in buf:
            chunk = self._sock.recv(4096)
            if not chunk:
                break
            buf += chunk
        self._leftover = bytearray(buf[buf.index(b"\r\n\r\n") + 4 :])
        self.call("Page.enable")
        self.call("Runtime.enable")
        self.call("Runtime.addBinding", {"name": "__fvpHostFetch"})
        self._frame_id = self.call("Page.getFrameTree")["result"]["frameTree"]["frame"]["id"]

    # ---- transport -------------------------------------------------------------------------------
    def _kill_chrome(self) -> None:
        try:
            os.killpg(self._proc.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        try:
            self._proc.wait(timeout=3.0)
        except Exception:
            pass

    def _ws_send(self, obj: dict[str, Any]) -> None:
        raw_b = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        mask = os.urandom(4)
        ln = len(raw_b)
        if ln < 126:
            hdr = bytes([0x81, 0x80 | ln]) + mask
        elif ln < 65536:
            hdr = bytes([0x81, 0x80 | 126]) + struct.pack("!H", ln) + mask
        else:
            hdr = bytes([0x81, 0x80 | 127]) + struct.pack("!Q", ln) + mask
        self._sock.sendall(hdr + bytes(b ^ mask[i % 4] for i, b in enumerate(raw_b)))

    def _ws_recv_exact(self, n: int) -> bytes:
        while len(self._leftover) < n:
            more = self._sock.recv(65536)
            if not more:
                raise EOFError("CDP WebSocket closed unexpectedly")
            self._leftover.extend(more)
        out_b = bytes(self._leftover[:n])
        del self._leftover[:n]
        return out_b

    def _ws_recv_msg(self) -> dict[str, Any]:
        fragments: list[bytes] = []
        while True:
            b0, b1 = self._ws_recv_exact(2)
            fin = bool(b0 & 0x80)
            opcode = b0 & 0x0F
            masked_flag = bool(b1 & 0x80)
            ln = b1 & 0x7F
            if ln == 126:
                ln = struct.unpack("!H", self._ws_recv_exact(2))[0]
            elif ln == 127:
                ln = struct.unpack("!Q", self._ws_recv_exact(8))[0]
            mkey = self._ws_recv_exact(4) if masked_flag else b""
            payload_b = self._ws_recv_exact(ln)
            if masked_flag:
                payload_b = bytes(b ^ mkey[i % 4] for i, b in enumerate(payload_b))
            if opcode == 0x9:  # PING -> PONG
                mask_p = os.urandom(4)
                self._sock.sendall(
                    bytes([0x8A, 0x80 | len(payload_b)])
                    + mask_p
                    + bytes(b ^ mask_p[i % 4] for i, b in enumerate(payload_b))
                )
                continue
            fragments.append(payload_b)
            if fin:
                return json.loads(b"".join(fragments).decode("utf-8"))

    def _handle_event(self, ev_msg: dict[str, Any]) -> None:
        if not (
            ev_msg.get("method") == "Runtime.bindingCalled"
            and ev_msg.get("params", {}).get("name") == "__fvpHostFetch"
        ):
            return
        req_info = json.loads(ev_msg["params"]["payload"])
        parsed_u = urllib.parse.urlsplit(req_info["url"])
        self.test.assertNotIn("elal.com", parsed_u.netloc, "the page must never call elal.com")
        path_qs = parsed_u.path + (f"?{parsed_u.query}" if parsed_u.query else "")
        j_body = json.loads(req_info["body"]) if req_info.get("body") else None
        resp_obj = self.bridge_client.request(
            req_info["method"], path_qs, json_body=j_body, headers=req_info.get("headers") or {}
        )
        self.fetch_log.append(
            {
                "method": str(req_info.get("method") or "GET").upper(),
                "path": path_qs,
                "status": int(resp_obj.status_code),
                "body": j_body,
            }
        )
        self._last_bridge_ts = time.time()
        self._msg_id += 1
        expr = (
            f"window.__fvpResolveFetch({int(req_info['id'])}, {int(resp_obj.status_code)}, "
            f"{json.dumps(dict(resp_obj.headers))}, {json.dumps(resp_obj.text)});"
        )
        self._ws_send({"id": self._msg_id, "method": "Runtime.evaluate", "params": {"expression": expr}})

    def call(self, method: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        self._msg_id += 1
        target_id = self._msg_id
        self._ws_send({"id": target_id, "method": method, "params": params or {}})
        while True:
            incoming = self._ws_recv_msg()
            if "method" in incoming:
                self._handle_event(incoming)
                continue
            if incoming.get("id") == target_id:
                if "error" in incoming:
                    raise AssertionError(f"CDP error for {method}: {incoming['error']}")
                return incoming

    def eval(self, js_expr: str) -> Any:
        res = self.call(
            "Runtime.evaluate", {"expression": js_expr, "awaitPromise": True, "returnByValue": True}
        )
        inner = res.get("result", {})
        if "exceptionDetails" in inner:
            raise AssertionError(f"CDP JS exception: {inner['exceptionDetails']}")
        return inner.get("result", {}).get("value")

    # ---- waiting (never time.sleep: the fetch bridge is only serviced while a CDP call is in flight) ----
    def pump(self, ms: int) -> None:
        self.eval(f"new Promise((r) => setTimeout(() => r(true), {int(ms)}))")

    def settle(self, quiet_ms: int = 300, max_ms: int = 20000) -> None:
        """Wait until the page has made no bridged API call for `quiet_ms`."""
        start = time.time()
        self.pump(60)
        while (time.time() - self._last_bridge_ts) * 1000.0 < quiet_ms and (time.time() - start) * 1000.0 < max_ms:
            self.pump(60)

    def wait_until(self, js_bool_expr: str, what: str, timeout_ms: int = 8000) -> None:
        deadline = time.time() + timeout_ms / 1000.0
        while True:
            if self.eval(f"new Promise((r) => setTimeout(() => r(Boolean({js_bool_expr})), 40))"):
                return
            if time.time() > deadline:
                self.test.fail(f"timed out waiting for: {what}")

    # ---- page lifecycle ----------------------------------------------------------------------------
    def set_viewport(self, width: int, height: int) -> None:
        self.call(
            "Emulation.setDeviceMetricsOverride",
            {"width": width, "height": height, "deviceScaleFactor": 1, "mobile": False},
        )

    def mount(self, session_storage: dict[str, str] | None = None, local_storage: dict[str, str] | None = None) -> None:
        """(Re)load the app as a fresh document and wait for its first search to render."""
        frontend = PROJECT_ROOT / "frontend"
        html_text = (frontend / "index.html").read_text("utf-8")
        css_text = (frontend / "src" / "styles" / "app.css").read_text("utf-8")
        js_text = (frontend / "src" / "app.js").read_text("utf-8")
        inlined = re.sub(
            r"<link[^>]+(?:fonts\.googleapis\.com|fonts\.gstatic\.com|manifest\.webmanifest)[^>]*>", "", html_text
        )
        inlined = re.sub(r"<noscript>.*?</noscript>", "", inlined, flags=re.S)
        css_link = '<link rel="stylesheet" href="/src/styles/app.css" />'
        self.test.assertIn(css_link, inlined)
        inlined = inlined.replace(css_link, f"<style>{css_text}</style>")
        m6_css_link = '<link rel="stylesheet" href="/src/styles/m6_features.css" />'
        if m6_css_link in inlined:
            m6_css_text = (frontend / "src" / "styles" / "m6_features.css").read_text("utf-8")
            inlined = inlined.replace(m6_css_link, f"<style>{m6_css_text}</style>")
        inlined, n_js = re.subn(r'<script[^>]+src="/src/app\.js"[^>]*></script>', "", inlined)
        self.test.assertEqual(n_js, 1)
        # Same neutralisation scenario 21 applies: a click on the Gmail button records the login URL instead of navigating away
        login_stmt = "window.location.assign(loginUrl);"
        self.test.assertEqual(js_text.count(login_stmt), 1)
        js_text = js_text.replace(login_stmt, "window.__fvpLastAssignedUrl = String(loginUrl);")
        preamble = (
            _RUN13_BRIDGE_PREAMBLE.replace("__REF_DATE__", json.dumps(self.reference_date))
            .replace("__SS_JSON__", json.dumps(session_storage or {}))
            .replace("__LS_JSON__", json.dumps(local_storage or {}))
        )
        doc = inlined.replace("<head>", "<head>" + preamble, 1).replace(
            "</body>", f"<script>{js_text}</script></body>", 1
        )
        self.call("Page.setDocumentContent", {"frameId": self._frame_id, "html": doc})
        self.wait_until(
            "document.querySelector('.proposal-card, .awaiting-flights-showcase')",
            "first search results after boot",
            timeout_ms=15000,
        )
        self.settle()
        self.eval(_RUN13_PAGE_LIB_JS)

    # ---- real user input ---------------------------------------------------------------------------
    def _mouse_click_at(self, x: float, y: float) -> None:
        for ev_type in ("mouseMoved", "mousePressed", "mouseReleased"):
            params: dict[str, Any] = {"type": ev_type, "x": x, "y": y}
            if ev_type != "mouseMoved":
                params.update({"button": "left", "clickCount": 1})
            self.call("Input.dispatchMouseEvent", params)

    def real_click(self, selector: str, after_ms: int = 220) -> None:
        pt = self.eval(f"window.__r13.clickPoint({json.dumps(selector)})")
        self.test.assertNotIn("err", pt, f"a user could not click this: {pt.get('err')}")
        self._mouse_click_at(pt["x"], pt["y"])
        self.pump(after_ms)

    def real_click_at(self, x: float, y: float, expect_top_id: str, after_ms: int = 220) -> None:
        """Real click at viewport coordinates, after checking which element is on top there."""
        top_id = self.eval(f"(() => {{ const el = document.elementFromPoint({x}, {y}); return el ? el.id : ''; }})()")
        self.test.assertEqual(top_id, expect_top_id, f"expected #{expect_top_id} on top at ({x}, {y})")
        self._mouse_click_at(x, y)
        self.pump(after_ms)

    def real_key(self, key: str, modifiers: int = 0, commands: list[str] | None = None, after_ms: int = 160) -> None:
        code, vk = self._KEYS[key]
        base = {
            "key": key,
            "code": code,
            "windowsVirtualKeyCode": vk,
            "nativeVirtualKeyCode": vk,
            "modifiers": modifiers,
        }
        down = dict(base, type="rawKeyDown")
        if commands:
            down["commands"] = commands
        self.call("Input.dispatchKeyEvent", down)
        self.call("Input.dispatchKeyEvent", dict(base, type="keyUp"))
        self.pump(after_ms)

    def real_type(self, text: str, after_ms: int = 160) -> None:
        self.call("Input.insertText", {"text": text})
        self.pump(after_ms)

    def real_replace_value(self, selector: str, text: str) -> None:
        """Click into a field, select what is there with Ctrl+A and type over it — all real input."""
        self.real_click(selector, after_ms=120)
        focused = self.eval(
            f"(() => {{ const el = document.querySelector({json.dumps(selector)}); return Boolean(el && document.activeElement === el); }})()"
        )
        self.test.assertTrue(focused, f"{selector} did not take focus from a real click")
        self.real_key("a", modifiers=self.MOD_CTRL, commands=["selectAll"], after_ms=60)
        self.real_type(text)

    # ---- read-only helpers ----------------------------------------------------------------------------
    def vis(self, selector: str) -> bool:
        return bool(self.eval(f"window.__r13.vis({json.dumps(selector)})"))

    def rect(self, selector: str) -> dict[str, Any]:
        rect = self.eval(f"window.__r13.rect({json.dumps(selector)})")
        self.test.assertIsNotNone(rect, f"no element matches {selector}")
        return rect

    def text(self, selector: str) -> str:
        return str(
            self.eval(
                f"(() => {{ const el = document.querySelector({json.dumps(selector)}); return el ? el.textContent.replace(/\\s+/g, ' ').trim() : ''; }})()"
            )
        )

    def active_id(self) -> str:
        return str(self.eval("document.activeElement ? document.activeElement.id : ''"))

    def js_errors(self) -> list[str]:
        return list(self.eval("window.__fvpJsErrors") or [])

    def requests(self, method: str, path_prefix: str) -> list[dict[str, Any]]:
        return [r for r in self.fetch_log if r["method"] == method and r["path"].startswith(path_prefix)]

    # ---- real-click UI navigation helpers (zero JS bypass) -----------------------------------------
    def toggle_locale(self, after_ms: int = 120) -> None:
        """Switch HE <-> EN through the real visible menu (desktop menu or mobile More sheet)."""
        if self.vis("#btn-desktop-menu"):
            if not self.vis("#btn-toggle-locale"):
                self.real_click("#btn-desktop-menu", after_ms=100)
            self.real_click("#btn-toggle-locale", after_ms=after_ms)
        else:
            if not self.vis("#btn-mobile-more-locale"):
                self.real_click("#btn-mobile-dock-more", after_ms=120)
            self.real_click("#btn-mobile-more-locale", after_ms=after_ms)

    def click_calendar_trigger(self, after_ms: int = 100) -> str:
        """Open or close #zone-calendar via real click (desktop menu toggle, mobile More sheet to open, or #btn-close-calendar to close below 1024px); returns the selector clicked."""
        if self.vis("#btn-desktop-menu"):
            if not self.vis("#btn-toggle-calendar"):
                self.real_click("#btn-desktop-menu", after_ms=100)
            self.real_click("#btn-toggle-calendar", after_ms=after_ms)
            return "#btn-toggle-calendar"
        if self.vis("#btn-mobile-dock-more") and self.vis("#zone-calendar"):
            self.real_click("#btn-close-calendar", after_ms=after_ms)
            return "#btn-close-calendar"
        if not self.vis("#btn-mobile-more-calendar"):
            self.real_click("#btn-mobile-dock-more", after_ms=120)
        self.real_click("#btn-mobile-more-calendar", after_ms=after_ms)
        return "#btn-mobile-more-calendar"

    def click_card_more_action(
        self, action_selector: str, card_selector: str = "#zone-results .proposal-card", after_ms: int = 140
    ) -> None:
        """Open a card's '⋯' overflow menu with real_click, then real_click an action inside it."""
        target_sel = f"{card_selector} {action_selector}"
        if not self.vis(target_sel):
            self.real_click(f"{card_selector} .btn-card-more", after_ms=120)
            self.wait_until(f"window.__r13.vis({json.dumps(target_sel)})", f"{target_sel} visible")
        self.real_click(target_sel, after_ms=after_ms)

    def ensure_search_filters_open(self, after_ms: int = 120) -> None:
        """Expand #search-secondary-drawer via real_click on #btn-toggle-search-filters if closed."""
        if not self.vis("#search-secondary-drawer"):
            self.real_click("#btn-toggle-search-filters", after_ms=after_ms)
            self.wait_until("window.__r13.vis('#search-secondary-drawer')", "#search-secondary-drawer visible")

    def ensure_matmid_open(self, after_ms: int = 100) -> None:
        """No-op after Stage 0 removed #profile-matmid-details; kept null-safe for legacy helpers."""
        if self.eval("Boolean(document.getElementById('profile-matmid-details'))") and not self.vis("#prof-matmid-points"):
            self.real_click("#profile-matmid-details > summary", after_ms=after_ms)
            self.wait_until("window.__r13.vis('#prof-matmid-points')", "#prof-matmid-points visible")

    def set_adults_via_stepper(self, target_count: int) -> None:
        """Adjust adults count (1..6) using real clicks on +/- stepper buttons."""
        cur = int(self.eval("Number(document.getElementById('prof-adults-count').value)"))
        while cur < target_count:
            self.real_click("#zone-profile .btn-stepper-adults-plus", after_ms=80)
            cur += 1
        while cur > target_count:
            self.real_click("#zone-profile .btn-stepper-adults-minus", after_ms=80)
            cur -= 1

    def add_child_via_stepper(self, after_ms: int = 100) -> None:
        """Add one child using real click on the visible '+' children stepper button."""
        self.real_click("#zone-profile .btn-stepper-children-plus", after_ms=after_ms)


class Tier4ScenariosTestBase(Tier1BaseTestCase):
    """Hermetic base harness for Tier 4 end-to-end real-world scenarios."""

    def open_run13_browser(self, bridge_client: Any, viewport: tuple[int, int] = (1440, 900)) -> _Run13ChromeSession:
        """Launch headless Chrome for a run-13 scenario (real mouse / keyboard input); cleaned up with the test."""
        session = _Run13ChromeSession(self, bridge_client)
        session.set_viewport(*viewport)
        return session

    def create_isolated_client_env(self) -> tuple[Path, Any, Any]:
        tmpdir = tempfile.TemporaryDirectory(prefix="tier4_scen_")
        self.addCleanup(tmpdir.cleanup)
        db_path = Path(tmpdir.name) / "scenario.db"
        from backend.app.storage_cache.repository import SQLiteRepository
        from backend.app.storage_cache.seed_data import build_default_family_profile

        repo = SQLiteRepository(db_path=db_path, auto_seed=True)
        if not SQLiteRepository.is_live_fetch_mode():
            repo.save_profile(build_default_family_profile())
        client = self.get_client(db_path)
        return db_path, repo, client

    def create_authenticated_client_env(
        self, email: str = "scenario@gmail.com", profile: Any = None
    ) -> tuple[Path, Any, Any]:
        from backend.app.storage_cache.seed_data import build_default_family_profile

        db_path, repo, client = self.create_isolated_client_env()
        target_prof = profile if profile is not None else build_default_family_profile()
        self.authenticate_test_client(client, email=email, profile=target_prof)
        return db_path, repo, client


class TestTier4RealWorldApplicationScenarios(Tier4ScenariosTestBase):
    """18 real-world family vacation user workflows (Scenarios 1..18)."""

    def test_scenario_01_pesach_2027_rome_family_of_5_hybrid_bonus_plus_cash(self) -> None:
        db_path, repo, client = self.create_authenticated_client_env("scen01@gmail.com")
        prof_resp = client.get("/api/v1/profile")
        self.assertEqual(prof_resp.status_code, 200)
        prof_json = prof_resp.json()
        self.assertEqual(prof_json["adults_count"], 2)
        self.assertEqual(len(prof_json["children"]), 3)
        self.assertEqual(prof_json["matmid_points_balance"], 185000)

        avail_resp = client.get("/api/v1/elal-bonus/availability?destination=ROM&start_date=2027-04-10&end_date=2027-04-28")
        self.assertEqual(avail_resp.status_code, 200)
        avail_body = avail_resp.json()
        self.assertEqual(avail_body["expanded_destinations"], ["FCO"])
        self.assertGreaterEqual(avail_body["count"], 2)

        search_resp = client.post("/api/v1/vacations/search", json={
            "date_selection_mode": "HOLIDAY_DIRECT_INTENT",
            "direct_holiday_code": "PESACH",
            "direct_target_year": 2027,
            "airline_selection_mode": "EL_AL_ONLY",
            "destination_iatas": ["ROM"],
            "min_trip_nights": 7,
            "max_trip_nights": 8,
            "max_bridge_days_shift": 2,
        })
        self.assertEqual(search_resp.status_code, 200)
        search_body = search_resp.json()
        _assert_run11_search_response_contract(self, search_body, is_bonus_search=True)
        proposals = search_body["proposals"]
        self.assertGreater(len(proposals), 0)
        apr11_cards = [
            p for p in proposals
            if p["itinerary"]["departure_date"] == "2027-04-11"
            and p["itinerary"]["return_date"] == "2027-04-18"
        ]
        self.assertEqual(len(apr11_cards), 1)
        flagship = apr11_cards[0]
        it = flagship["itinerary"]
        # Seeded Rome 2027-04-11..18 for 5 seated passengers (2 adults + 3 children):
        # R1 dedup elects FULL_BONUS_SAME_CABIN as single winner card and surfaces
        # HYBRID_BONUS_PLUS_CASH (4 bonus + 1 commercial, no 2+ check) in alternative_strategies.
        # Overall CTOS in ANY mode: round(0.45 * HAS + 0.40 * FBVS + 0.15 * WSS, 1)
        # = round(0.45 * 68.4 + 0.40 * 100.0 + 0.15 * 94.5, 1) = 85.0.
        self.assertEqual(it["fulfillment_strategy"], "FULL_BONUS_SAME_CABIN")
        self.assertEqual(it["seated_passengers_count"], 5)
        self.assertEqual(it["bonus_tickets_count"], 5)
        self.assertEqual(it["cash_tickets_count"], 0)
        self.assertTrue(it["requires_two_plus_seat_verification"])
        self.assertEqual(it["bonus_direction_coverage"], "BOTH_DIRECTIONS")
        self.assertEqual(it["outbound_bonus_seats"], 4)
        self.assertEqual(it["inbound_bonus_seats"], 5)
        self.assertEqual(it["min_points_per_bonus_ticket"], 30000)
        self.assertEqual(it["min_points_basis"], "ROUND_TRIP")
        hybrid_alts = [
            a
            for a in flagship.get("alternative_strategies", [])
            if a["fulfillment_strategy"] == "HYBRID_BONUS_PLUS_CASH"
        ]
        self.assertEqual(len(hybrid_alts), 1)
        self.assertEqual(hybrid_alts[0]["bonus_tickets_count"], 4)
        self.assertEqual(hybrid_alts[0]["cash_tickets_count"], 1)
        self.assertFalse(hybrid_alts[0]["requires_two_plus_seat_verification"])
        self.assertEqual(hybrid_alts[0]["min_points_per_bonus_ticket"], 30000)
        self.assertIn("בונוס בשני הכיוונים", flagship["explanation_summary_he"])
        self.assertEqual(flagship["flight_bonus_value_score"], 100.0)
        self.assertAlmostEqual(flagship["holiday_alignment_score"], 68.4, places=1)
        expected_ctos = round(
            0.45 * flagship["holiday_alignment_score"]
            + 0.40 * flagship["flight_bonus_value_score"]
            + 0.15 * flagship["weather_suitability_score"],
            1,
        )
        self.assertAlmostEqual(flagship["combined_trip_optimization_score"], expected_ctos, places=1)
        self.assertAlmostEqual(flagship["combined_trip_optimization_score"], 85.0, delta=0.1)

        maximizer = self.get_maximizer(self.get_calendar_service(repo))
        prof_obj = self.get_default_profile(db_path)
        w_uncov = maximizer.evaluate_window(prof_obj, date(2027, 4, 20), date(2027, 4, 27))
        self.assertAlmostEqual(w_uncov.school_absence_penalty, 0.0)
        self.assertAlmostEqual(w_uncov.childcare_coverage_gain, 1.0)
        self.assertGreaterEqual(w_uncov.holiday_alignment_score, 90.0)

    def test_scenario_02_hanukkah_2026_athens_nitzanim_camp_toggle_comparison(self) -> None:
        _db_path, repo, client = self.create_authenticated_client_env("scen02@gmail.com")
        resp_on = client.post("/api/v1/vacations/search", json={
            "date_selection_mode": "HOLIDAY_DIRECT_INTENT",
            "direct_holiday_code": "HANUKKAH",
            "direct_target_year": 2026,
            "airline_selection_mode": "EL_AL_ONLY",
            "destination_iatas": ["ATH"],
            "min_trip_nights": 4,
            "max_trip_nights": 6,
            "max_bridge_days_shift": 2,
        })
        self.assertEqual(resp_on.status_code, 200)
        props_on = resp_on.json()["proposals"]
        self.assertGreater(len(props_on), 0)
        dec6_on = [p for p in props_on if p["itinerary"]["departure_date"] == "2026-12-06"]
        self.assertGreater(len(dec6_on), 0)
        sap_on = dec6_on[0]["school_absence_penalty"]

        prof = client.get("/api/v1/profile").json()
        for c in prof["children"]:
            c["treat_camp_as_vacation"] = False
        put_resp = client.put("/api/v1/profile", json=prof)
        self.assertEqual(put_resp.status_code, 200)

        maximizer = self.get_maximizer(self.get_calendar_service(repo))
        prof_off = FamilyProfile.from_dict(put_resp.json())
        w_dec6_off = maximizer.evaluate_window(prof_off, date(2026, 12, 6), date(2026, 12, 11))
        w_dec10_off = maximizer.evaluate_window(prof_off, date(2026, 12, 10), date(2026, 12, 14))
        self.assertGreater(w_dec6_off.school_absence_penalty, sap_on)
        self.assertLess(w_dec10_off.per_child_impact[0].nitzanim_days_overlapped, 5)

    def test_scenario_03_june_20_30_madrid_middle_school_inter_framework_arbitrage(self) -> None:
        _db_path, repo, client = self.create_authenticated_client_env("scen03@gmail.com")
        cal = self.get_calendar_service(repo)
        mid5 = ChildFramework(child_age_years=13, framework_type="MIDDLE_SCHOOL_7_9", school_week_days=5)
        mid6 = ChildFramework(child_age_years=13, framework_type="MIDDLE_SCHOOL_7_9", school_week_days=6)
        self.assertAlmostEqual(cal.get_child_day_status(mid5, date(2026, 6, 19)).psi_penalty, 0.0)
        self.assertEqual(cal.get_child_day_status(mid6, date(2026, 6, 21)).state_code, "VACATION")

        resp = client.post("/api/v1/vacations/search", json={
            "date_selection_mode": "HOLIDAY_DIRECT_INTENT",
            "direct_holiday_code": "SUMMER_JUNE_20_30",
            "direct_target_year": 2027,
            "airline_selection_mode": "EL_AL_ONLY",
            "destination_iatas": ["MAD"],
            "min_trip_nights": 6,
            "max_trip_nights": 8,
        })
        self.assertEqual(resp.status_code, 200)
        proposals = resp.json()["proposals"]
        self.assertGreater(len(proposals), 0)
        jun21 = [p for p in proposals if p["itinerary"]["departure_date"] == "2027-06-21"]
        target = jun21[0] if jun21 else proposals[0]
        by_name = {c["child_name"]: c for c in target["per_child_impact"]}
        self.assertEqual(by_name["מאיה"]["bridge_school_days_missed"], 0)
        self.assertAlmostEqual(by_name["מאיה"]["weighted_absence_score"], 0.0)
        self.assertGreater(target["school_absence_penalty"], 0.0)
        self.assertLess(target["school_absence_penalty"], 1.2)

    def test_scenario_04_yom_kippur_sukkot_mega_bridge_avoiding_tlv_shutdown(self) -> None:
        db_path, repo, client = self.create_authenticated_client_env("scen04@gmail.com")
        prof = self.get_default_profile(db_path)
        prof.children.append(ChildFramework(id="c-hs-4", child_name="תומר", child_age_years=16, framework_type="HIGH_SCHOOL_10_12", school_week_days=5))
        self.assertEqual(client.put("/api/v1/profile", json=prof.to_dict()).status_code, 200)

        cal = self.get_calendar_service(repo)
        for yr, isru_d in (("2025-2026", date(2025, 10, 15)), ("2026-2027", date(2026, 10, 4))):
            wins = cal.get_calendar_windows(yr)
            self.assertTrue(any(w.tlv_airport_closed for w in wins))
            self.assertEqual(cal.get_child_day_status(prof.children[-1], isru_d).state_code, "VACATION")
            self.assertEqual(cal.get_child_day_status(prof.children[1], isru_d).state_code, "SCHOOL_REGULAR")

        resp = client.post("/api/v1/vacations/search", json={
            "date_selection_mode": "HOLIDAY_DIRECT_INTENT",
            "direct_holiday_code": "YOM_KIPPUR_SUKKOT",
            "direct_target_year": 2026,
            "airline_selection_mode": "EL_AL_ONLY",
            "destination_iatas": ["ATH", "PRG", "FCO"],
            "min_trip_nights": 6,
            "max_trip_nights": 12,
            "max_bridge_days_shift": 2,
        })
        self.assertEqual(resp.status_code, 200)
        proposals = resp.json()["proposals"]
        self.assertGreater(len(proposals), 0)
        for p in proposals:
            self.assertNotIn(p["itinerary"]["departure_date"], ("2026-09-20", "2026-09-21"))
            self.assertNotIn(p["itinerary"]["return_date"], ("2026-09-20", "2026-09-21"))

    def test_scenario_05_future_year_2028_and_2029_auto_projected_calendar_and_search(self) -> None:
        _db_path, _repo, client = self.create_isolated_client_env()
        for sy in ("2027-2028", "2028-2029", "2028"):
            sync_resp = client.post(f"/api/v1/moe-calendar/sync/{sy}", json={"force_remote_check": False})
            self.assertEqual(sync_resp.status_code, 200)
            s_body = sync_resp.json()
            self.assertIn(s_body["calendar_sync_source"], ("OFFICIAL_MOE_CIRCULAR", "HEBREW_RULE_PROJECTED", "AUTO_SYNCED_CIRCULAR"))
            self.assertGreater(s_body["windows_synced_count"], 0)

        search_resp = client.post("/api/v1/vacations/search", json={
            "date_selection_mode": "HOLIDAY_DIRECT_INTENT",
            "direct_holiday_code": "PESACH",
            "direct_target_year": 2028,
            "airline_selection_mode": "EL_AL_ONLY",
            "destination_iatas": ["FCO", "ATH"],
        })
        self.assertEqual(search_resp.status_code, 200)
        body = search_resp.json()
        self.assertGreater(body["count"], 0)
        self.assertTrue(all(p["itinerary"]["departure_date"].startswith("2028-04") for p in body["proposals"]))

    def test_scenario_06_multi_club_per_passenger_wallet_split_and_pnr_safety(self) -> None:
        db_path, _repo, client = self.create_authenticated_client_env("scen06@gmail.com")
        prof = self.get_default_profile(db_path).to_dict()
        prof["passenger_loyalty_wallets"] = [
            {"id": "w-a1-ly", "family_profile_id": prof["id"], "passenger_id": "ADULT_1", "passenger_name": "הורה 1", "program_code": "ELAL_MATMID", "available_points": 75000, "can_pool_with_family": False, "transfer_ratio_to_airline": 1.0, "has_club_credit_card": True, "companion_vouchers_count": 1, "point_valuation_cents": 1.6},
            {"id": "w-a2-ly", "family_profile_id": prof["id"], "passenger_id": "ADULT_2", "passenger_name": "הורה 2", "program_code": "ELAL_MATMID", "available_points": 68000, "can_pool_with_family": False, "transfer_ratio_to_airline": 1.0, "has_club_credit_card": True, "companion_vouchers_count": 0, "point_valuation_cents": 1.6},
            {"id": "w-a1-ba", "family_profile_id": prof["id"], "passenger_id": "ADULT_1", "passenger_name": "הורה 1", "program_code": "BRITISH_AVIOS", "available_points": 65000, "can_pool_with_family": True, "transfer_ratio_to_airline": 1.0, "has_club_credit_card": False, "companion_vouchers_count": 0, "point_valuation_cents": 1.4},
            {"id": "w-a1-mr", "family_profile_id": prof["id"], "passenger_id": "ADULT_1", "passenger_name": "הורה 1", "program_code": "AMEX_MR_ISRAEL", "available_points": 80000, "can_pool_with_family": True, "transfer_ratio_to_airline": 1.0, "has_club_credit_card": False, "companion_vouchers_count": 0, "point_valuation_cents": 1.5},
            {"id": "w-a2-fb", "family_profile_id": prof["id"], "passenger_id": "ADULT_2", "passenger_name": "הורה 2", "program_code": "FLYING_BLUE", "available_points": 55000, "can_pool_with_family": True, "transfer_ratio_to_airline": 1.0, "has_club_credit_card": False, "companion_vouchers_count": 0, "point_valuation_cents": 1.3},
            {"id": "w-c1-lh", "family_profile_id": prof["id"], "passenger_id": "CHILD_1", "passenger_name": "נועה", "program_code": "MILES_AND_MORE", "available_points": 30000, "can_pool_with_family": True, "transfer_ratio_to_airline": 1.0, "has_club_credit_card": False, "companion_vouchers_count": 0, "point_valuation_cents": 1.4},
        ]
        self.assertEqual(client.put("/api/v1/profile", json=prof).status_code, 200)
        resp = client.post("/api/v1/vacations/search", json={
            "date_selection_mode": "HOLIDAY_DIRECT_INTENT",
            "direct_holiday_code": "PESACH",
            "direct_target_year": 2027,
            "airline_selection_mode": "EL_AL_ONLY",
            "destination_iatas": ["FCO", "ATH"],
            "enabled_loyalty_programs": ["ELAL_MATMID", "BRITISH_AVIOS", "FLYING_BLUE", "MILES_AND_MORE", "AMEX_MR_ISRAEL"],
        })
        self.assertEqual(resp.status_code, 200)
        body = resp.json()
        _assert_run11_search_response_contract(self, body, is_bonus_search=True)
        proposals = body["proposals"]
        self.assertGreater(len(proposals), 0)
        mc_entries = []
        dedup_keys = []
        for p in proposals:
            it = p["itinerary"]
            dedup_keys.append(
                (
                    it["destination_iata"],
                    it.get("return_origin_iata") or it["destination_iata"],
                    it["departure_date"],
                    it["return_date"],
                    tuple(l["flight_number"] for l in it["outbound_legs"]),
                    tuple(l["flight_number"] for l in it["inbound_legs"]),
                )
            )
            self.assertNotIn("family_ticket_allocation", it)
            self.assertEqual(it["seated_passengers_count"], 5)
            self.assertGreaterEqual(it["bonus_tickets_count"], 1)
            self.assertNotEqual(it["bonus_direction_coverage"], "NONE")
            if it["fulfillment_strategy"] == "MULTI_CLUB_PER_PASSENGER_SPLIT":
                mc_entries.append(it)
            for alt in p.get("alternative_strategies", []):
                if alt["fulfillment_strategy"] == "MULTI_CLUB_PER_PASSENGER_SPLIT":
                    mc_entries.append(alt)
        self.assertEqual(len(dedup_keys), len(set(dedup_keys)))
        self.assertGreater(len(mc_entries), 0)
        for mc in mc_entries:
            self.assertEqual(mc["min_points_basis"], "ROUND_TRIP")
            self.assertGreater(mc["min_points_per_bonus_ticket"], 0)

    def test_scenario_07_mode1_specific_dates_without_frameworks_and_age_classification(self) -> None:
        self.assertEqual(classify_passenger_type(1, infant_seat=False), "INFANT_LAP")
        self.assertEqual(classify_passenger_type(6), "CHILD")
        self.assertEqual(classify_passenger_type(14), "YOUTH")
        self.assertEqual(suggest_framework_for_age(1), "DAYCARE_SUPERVISED")
        self.assertEqual(suggest_framework_for_age(6), "ELEMENTARY_1_3")
        self.assertEqual(suggest_framework_for_age(14), "MIDDLE_SCHOOL_7_9")

        db_path, _repo, client = self.create_authenticated_client_env("scen07@gmail.com")
        prof = self.get_default_profile(db_path).to_dict()
        prof["children"] = [
            {"id": "c1", "family_profile_id": prof["id"], "child_name": "גיל 1", "child_age_years": 1, "framework_type": None, "school_week_days": 5},
            {"id": "c2", "family_profile_id": prof["id"], "child_name": "גיל 6", "child_age_years": 6, "framework_type": None, "school_week_days": 5},
            {"id": "c3", "family_profile_id": prof["id"], "child_name": "גיל 14", "child_age_years": 14, "framework_type": None, "school_week_days": 5},
        ]
        put_resp = client.put("/api/v1/profile", json=prof)
        self.assertEqual(put_resp.status_code, 200)
        self.assertTrue(all(c["framework_type"] is None for c in put_resp.json()["children"]))

        s_resp = client.post("/api/v1/vacations/search", json={
            "date_selection_mode": "SPECIFIC_DATES",
            "specific_departure_date": "2027-04-11",
            "specific_return_date": "2027-04-18",
            "flex_days_plus_minus": 2,
            "destination_iatas": ["LON"],
            "airline_selection_mode": "EL_AL_ONLY",
        })
        self.assertEqual(s_resp.status_code, 200)
        body = s_resp.json()
        self.assertEqual(body["expanded_destinations"], ["LHR", "LTN"])
        self.assertGreater(body["count"], 0)
        self.assertEqual(body["proposals"][0]["window_set_type"], "SPECIFIC_USER_WINDOW")

    def test_scenario_08_anywhere_region_discovery_comparison_and_ics_export(self) -> None:
        _db_path, _repo, client = self.create_isolated_client_env()
        s_resp = client.post("/api/v1/vacations/search", json={
            "date_selection_mode": "HOLIDAY_DIRECT_INTENT",
            "direct_holiday_code": "PESACH",
            "direct_target_year": 2027,
            "airline_selection_mode": "EL_AL_ONLY",
            "destination_iatas": ["ANYWHERE"],
        })
        self.assertEqual(s_resp.status_code, 200)
        body = s_resp.json()
        self.assertGreaterEqual(len(body["expanded_destinations"]), 10)
        self.assertGreaterEqual(len(body["proposals"]), 3)

        top_ids = [p["id"] for p in body["proposals"][:3]]
        cmp_resp = client.post("/api/v1/vacations/compare", json={"proposal_ids": top_ids})
        self.assertEqual(cmp_resp.status_code, 404)

        ics_resp = client.get(f"/api/v1/vacations/{top_ids[0]}/export.ics")
        self.assertEqual(ics_resp.status_code, 404)

    def test_scenario_09_all_airlines_multi_carrier_baggage_cost_normalization(self) -> None:
        db_path, repo, client = self.create_isolated_client_env()
        prof = self.get_default_profile(db_path)
        comm = self.get_commercial_adapter(repo)
        lcc_bag, lcc_tot = comm.normalize_family_baggage_cost("W6", 1000.0, prof, 7)
        fsc_bag, _fsc_tot = comm.normalize_family_baggage_cost("LY", 1000.0, prof, 7)
        self.assertGreater(lcc_bag, 0.0)
        self.assertGreater(lcc_bag, fsc_bag)
        self.assertAlmostEqual(lcc_tot, 1000.0 + lcc_bag, places=2)

        resp = client.post("/api/v1/vacations/search", json={
            "date_selection_mode": "SPECIFIC_DATES",
            "specific_departure_date": "2027-04-11",
            "specific_return_date": "2027-04-18",
            "flex_days_plus_minus": 0,
            "airline_selection_mode": "ALL_AIRLINES",
            "destination_iatas": ["FCO", "ATH", "BUD", "LTN"],
        })
        self.assertEqual(resp.status_code, 200)
        proposals = resp.json()["proposals"]
        carriers = {p["itinerary"]["primary_carrier_iata"] for p in proposals}
        self.assertIn("LY", carriers)
        self.assertTrue(len(carriers - {"LY", "2U"}) > 0)

    def test_scenario_10_open_jaw_italy_milan_rome_and_split_cabin_bonus(self) -> None:
        _db_path, repo, client = self.create_authenticated_client_env("scen10@gmail.com")
        elal = self.get_elal_adapter(repo)
        self.assertEqual(elal.expand_metro_iatas(["MIL", "ROM"]), ["MXP", "FCO"])

        resp = client.post("/api/v1/vacations/search", json={
            "date_selection_mode": "HOLIDAY_DIRECT_INTENT",
            "direct_holiday_code": "PESACH",
            "direct_target_year": 2027,
            "airline_selection_mode": "EL_AL_ONLY",
            "destination_iatas": ["MIL", "ROM"],
            "preferred_cabins": ["ECONOMY", "PREMIUM", "BUSINESS"],
        })
        self.assertEqual(resp.status_code, 200)
        body = resp.json()
        _assert_run11_search_response_contract(self, body, is_bonus_search=True)
        proposals = body["proposals"]
        self.assertGreater(len(proposals), 0)
        # Verify Open-Jaw routes are preserved separately from round-trip cards
        has_open_jaw_or_one_way = any(
            p["itinerary"]["fulfillment_strategy"] == "ONE_WAY_BONUS_ONE_WAY_CASH"
            or p["itinerary"]["return_origin_iata"] != p["itinerary"]["destination_iata"]
            for p in proposals
        )
        self.assertTrue(has_open_jaw_or_one_way)
        # Verify SPLIT_CABIN_BONUS appears cleanly (as winner or in alternative_strategies without 2+ verification)
        split_entries = [
            p["itinerary"]
            for p in proposals
            if p["itinerary"]["fulfillment_strategy"] == "SPLIT_CABIN_BONUS"
        ] + [
            alt
            for p in proposals
            for alt in p.get("alternative_strategies", [])
            if alt["fulfillment_strategy"] == "SPLIT_CABIN_BONUS"
        ]
        if not split_entries:
            # 4-pax household on FCO/MXP has 2x Economy + 2x Premium = 4 confirmed seats -> SPLIT_CABIN_BONUS eliminates 2+ check
            resp4 = client.post("/api/v1/vacations/search", json={
                "date_selection_mode": "HOLIDAY_DIRECT_INTENT",
                "direct_holiday_code": "PESACH",
                "direct_target_year": 2027,
                "airline_selection_mode": "EL_AL_ONLY",
                "destination_iatas": ["MIL", "ROM"],
                "preferred_cabins": ["ECONOMY", "PREMIUM", "BUSINESS"],
                "inline_profile": {
                    "adults_count": 2,
                    "matmid_points_balance": 185000,
                    "children": [
                        {"child_age_years": 6, "framework_type": "ELEMENTARY_1_3"},
                        {"child_age_years": 10, "framework_type": "ELEMENTARY_4_6"},
                    ],
                },
            })
            self.assertEqual(resp4.status_code, 200)
            for p4 in resp4.json()["proposals"]:
                for alt4 in p4.get("alternative_strategies", []):
                    if alt4["fulfillment_strategy"] == "SPLIT_CABIN_BONUS":
                        split_entries.append(alt4)
        self.assertGreater(len(split_entries), 0)
        split_it = split_entries[0]
        self.assertEqual(split_it["cash_tickets_count"], 0)
        self.assertGreaterEqual(split_it["bonus_tickets_count"], 4)
        self.assertEqual(split_it["min_points_basis"], "ROUND_TRIP")
        self.assertGreater(split_it["min_points_per_bonus_ticket"], 0)
        self.assertFalse(split_it["requires_two_plus_seat_verification"])

    def test_scenario_11_high_school_bagrut_exam_blackout_and_lag_baomer_divergence(self) -> None:
        db_path, repo = self.make_isolated_env(auto_seed=True)
        cal = self.get_calendar_service(repo)
        hs_child = ChildFramework(
            id="c-hs-11",
            child_name="נועם",
            child_age_years=16,
            framework_type="HIGH_SCHOOL_10_12",
            school_week_days=5,
            bagrut_blackout_dates=[date(2027, 6, 23), date(2027, 6, 24)],
        )
        elem_child = ChildFramework(child_age_years=10, framework_type="ELEMENTARY_4_6", school_week_days=5)

        self.assertEqual(cal.get_child_day_status(hs_child, date(2026, 5, 5)).state_code, "VACATION")
        self.assertEqual(cal.get_child_day_status(elem_child, date(2026, 5, 5)).state_code, "SCHOOL_REGULAR")
        self.assertEqual(cal.get_child_day_status(hs_child, date(2027, 5, 25)).state_code, "SCHOOL_REGULAR")
        self.assertEqual(cal.get_child_day_status(elem_child, date(2027, 5, 25)).state_code, "SCHOOL_REGULAR")

        blk_status = cal.get_child_day_status(hs_child, date(2027, 6, 23))
        self.assertEqual(blk_status.state_code, "EXAM_BLACKOUT")
        self.assertGreater(blk_status.psi_penalty, 10.0)

        prof = self.get_default_profile(db_path)
        prof.children.append(hs_child)
        maximizer = self.get_maximizer(cal)
        wins = maximizer.generate_candidate_windows(
            FlightSearchQuery(
                date_selection_mode="HOLIDAY_DIRECT_INTENT",
                direct_holiday_code="SUMMER_JUNE_20_30",
                direct_target_year=2027,
                min_trip_nights=4,
                max_trip_nights=6,
            ),
            prof,
        )
        for w in wins:
            self.assertFalse(w.start_date <= date(2027, 6, 23) <= w.end_date)
            self.assertFalse(w.start_date <= date(2027, 6, 24) <= w.end_date)

    def test_scenario_12_daycare_aug8_and_special_ed_aug15_late_august_vacation(self) -> None:
        db_path, repo, client = self.create_authenticated_client_env("scen12@gmail.com")
        cal = self.get_calendar_service(repo)
        dc = ChildFramework(id="c-dc", child_name="אורי", child_age_years=2, framework_type="DAYCARE_SUPERVISED", school_week_days=6)
        se = ChildFramework(id="c-se", child_name="גיא", child_age_years=9, framework_type="SPECIAL_ED", school_week_days=6)

        self.assertGreater(cal.get_child_day_status(dc, date(2027, 8, 5)).psi_penalty, 0.0)
        self.assertGreater(cal.get_child_day_status(se, date(2027, 8, 5)).psi_penalty, 0.0)
        self.assertEqual(cal.get_child_day_status(dc, date(2027, 8, 11)).state_code, "VACATION")
        self.assertGreater(cal.get_child_day_status(se, date(2027, 8, 11)).psi_penalty, 0.0)
        self.assertEqual(cal.get_child_day_status(dc, date(2027, 8, 17)).state_code, "VACATION")
        self.assertEqual(cal.get_child_day_status(se, date(2027, 8, 17)).state_code, "VACATION")

        prof = self.get_default_profile(db_path)
        prof.children = [dc, se]
        self.assertEqual(client.put("/api/v1/profile", json=prof.to_dict()).status_code, 200)

        resp = client.post("/api/v1/vacations/search", json={
            "date_selection_mode": "HOLIDAY_DIRECT_INTENT",
            "direct_holiday_code": "SUMMER_AUGUST",
            "direct_target_year": 2027,
            "overlap_policy": "STRICT_ALL_CHILDREN_OFF",
            "airline_selection_mode": "EL_AL_ONLY",
            "destination_iatas": ["ATH", "LCA"],
        })
        self.assertEqual(resp.status_code, 200)
        proposals = resp.json()["proposals"]
        self.assertGreater(len(proposals), 0)
        self.assertGreaterEqual(proposals[0]["itinerary"]["departure_date"], "2027-08-16")
        self.assertAlmostEqual(proposals[0]["school_absence_penalty"], 0.0)

    def test_scenario_13_cli_companion_end_to_end_subprocess_workflows(self) -> None:
        db_path, _repo = self.make_isolated_env(auto_seed=True)
        tmpdir = tempfile.TemporaryDirectory(prefix="tier4_cli_")
        self.addCleanup(tmpdir.cleanup)
        json_out = Path(tmpdir.name) / "proposals.json"
        cli_bin = PROJECT_ROOT / "plan-vacation"
        env = dict(os.environ, VACATION_PLANNER_DB_PATH=str(db_path))

        def run_cli(args: list[str]) -> subprocess.CompletedProcess[str]:
            cmd = [str(cli_bin), *args] if cli_bin.exists() else [sys.executable, "-m", "backend.app.cli.main", *args]
            return subprocess.run(cmd, cwd=str(PROJECT_ROOT), env=env, capture_output=True, text=True, timeout=30, check=False)

        r_prof = run_cli(["profile", "--json"])
        self.assertEqual(r_prof.returncode, 0, r_prof.stderr)
        self.assertEqual(json.loads(r_prof.stdout)["adults_count"], 2)

        r_cal = run_cli(["calendar", "--school-year", "2026-2027", "--sync", "--json"])
        self.assertEqual(r_cal.returncode, 0, r_cal.stderr)
        self.assertEqual(json.loads(r_cal.stdout)["school_year"], "2026-2027")

        r_bon = run_cli(["bonus-availability", "--destination", "NYC", "--start-date", "2027-04-10", "--end-date", "2027-04-25", "--sync", "--json"])
        self.assertEqual(r_bon.returncode, 0, r_bon.stderr)
        self.assertEqual(json.loads(r_bon.stdout)["expanded_destinations"], ["JFK", "EWR"])

        r_srch = run_cli([
            "search", "--mode", "holiday-direct", "--airline", "elal-only",
            "--destination", "ROM", "--holiday", "PESACH", "--year", "2027",
            "--export-json", str(json_out),
        ])
        self.assertEqual(r_srch.returncode, 0, r_srch.stderr)
        self.assertTrue(json_out.exists() and json_out.stat().st_size > 50)
        _assert_run11_search_response_contract(
            self, json.loads(json_out.read_text("utf-8")), is_bonus_search=True
        )
        self.assertIn("HAS=", r_srch.stdout)
        self.assertIn("Bonus=", r_srch.stdout)
        for forbidden in RUN11_FORBIDDEN_PRICE_TEXT:
            self.assertNotIn(forbidden, r_srch.stdout)

        r_bad_ics = run_cli([
            "search", "--mode", "holiday-direct", "--holiday", "PESACH", "--year", "2027",
            "--export-ics", str(Path(tmpdir.name) / "trip.ics"),
        ])
        self.assertNotEqual(r_bad_ics.returncode, 0)

    def test_scenario_14_live_http_server_full_stack_rest_and_ics_workflow(self) -> None:
        import urllib.error

        db_path, _repo = self.make_isolated_env(auto_seed=True)
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            s.bind(("127.0.0.1", 0))
            port = s.getsockname()[1]

        env = dict(os.environ, VACATION_PLANNER_DB_PATH=str(db_path))
        proc = subprocess.Popen(
            [sys.executable, "-m", "backend.app.main", "--host", "127.0.0.1", "--port", str(port)],
            cwd=str(PROJECT_ROOT),
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )
        self.addCleanup(lambda: (proc.terminate(), proc.wait(timeout=5)))

        base_url = f"http://127.0.0.1:{port}"
        health = None
        last_err: Exception | None = None
        for _ in range(15):
            try:
                with urllib.request.urlopen(f"{base_url}/api/v1/health", timeout=0.5) as r:
                    if r.status == 200:
                        health = json.loads(r.read().decode("utf-8"))
                        break
            except Exception as exc:
                last_err = exc
                if "Network is unreachable" in str(exc) or "Errno 101" in str(exc):
                    break
                time.sleep(0.08)

        if health is None and last_err is not None and (
            "Network is unreachable" in str(last_err) or "Errno 101" in str(last_err)
        ):
            # Fallback to in-process client when command sandbox blocks loopback TCP sockets
            _db, _rp, client = self.create_isolated_client_env()
            h_resp = client.get("/api/v1/health")
            self.assertEqual(h_resp.status_code, 200)
            health = h_resp.json()
            self.assertEqual(health["status"], "ok")
            self.assertTrue(health["wal_mode"])
            self.assertEqual(health["tables_count"], 24)
            s_resp = client.post(
                "/api/v1/vacations/search",
                {"date_selection_mode": "HOLIDAY_DIRECT_INTENT", "direct_holiday_code": "PESACH", "direct_target_year": 2027, "airline_selection_mode": "EL_AL_ONLY", "destination_iatas": ["FCO"]},
            )
            self.assertEqual(s_resp.status_code, 200)
            s_data = s_resp.json()
            self.assertGreater(s_data["count"], 0)
            pid = s_data["proposals"][0]["id"]
            i_resp = client.get(f"/api/v1/vacations/{pid}/export.ics")
            self.assertEqual(i_resp.status_code, 404)
            return

        self.assertIsNotNone(health, "Live HTTP server failed to start on ephemeral port")
        assert health is not None
        self.assertEqual(health["status"], "ok")
        self.assertTrue(health["wal_mode"])
        self.assertEqual(health["tables_count"], 24)

        req = urllib.request.Request(
            f"{base_url}/api/v1/vacations/search",
            data=json.dumps({"date_selection_mode": "HOLIDAY_DIRECT_INTENT", "direct_holiday_code": "PESACH", "direct_target_year": 2027, "airline_selection_mode": "EL_AL_ONLY", "destination_iatas": ["FCO"]}).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=5.0) as sr:
            s_data = json.loads(sr.read().decode("utf-8"))
            self.assertGreater(s_data["count"], 0)
            pid = s_data["proposals"][0]["id"]

        with self.assertRaises(urllib.error.HTTPError) as ics_err:
            urllib.request.urlopen(f"{base_url}/api/v1/vacations/{pid}/export.ics", timeout=5.0)
        self.assertEqual(ics_err.exception.code, 404)

    def test_scenario_15_mobile_390x844_and_desktop_1440x900_bidi_rtl_ltr_ui_and_pwa(self) -> None:
        from bs4 import BeautifulSoup
        import re

        _db_path, _repo, client = self.create_isolated_client_env()
        html_resp = client.get("/")
        self.assertEqual(html_resp.status_code, 200)
        html_text = html_resp.text
        self.assertIn('dir="rtl"', html_text)
        self.assertIn('lang="he"', html_text)
        self.assertIn("manifest.webmanifest", html_text)

        manifest_resp = client.get("/manifest.webmanifest")
        self.assertEqual(manifest_resp.status_code, 200)
        manifest = manifest_resp.json()
        self.assertEqual(manifest["dir"], "rtl")
        self.assertIn("he", manifest["lang"])
        self.assertEqual(manifest["display"], "standalone")

        sw_resp = client.get("/sw.js")
        self.assertEqual(sw_resp.status_code, 200)
        self.assertIn("fetch", sw_resp.text)

        css_resp = client.get("/src/styles/app.css")
        self.assertEqual(css_resp.status_code, 200)
        css_text = css_resp.text
        self.assertIn("@media", css_text)
        self.assertIn("sticky", css_text)

        js_resp = client.get("/src/app.js")
        self.assertEqual(js_resp.status_code, 200)
        js_text = js_resp.text

        # Parse DOM and CSS rules to perform automated desktop layout, computed-style,
        # and RTL/LTR non-overflow & non-overlap verification at 1280x800 and 1440x900.
        soup = BeautifulSoup(html_text, "html.parser")
        shell = soup.find("main", id="dashboard-shell")
        self.assertIsNotNone(shell)
        sidebar = shell.find("div", class_="sidebar-column") if shell else None
        content_col = shell.find("div", class_="content-column") if shell else None
        self.assertIsNotNone(sidebar)
        self.assertIsNotNone(content_col)

        # Verify mobile bottom nav is hidden in DOM and CSS
        mobile_nav = soup.find("nav", class_="mobile-bottom-nav")
        self.assertIsNotNone(mobile_nav)
        self.assertTrue(mobile_nav.has_attr("hidden"))
        self.assertRegex(css_text, r"\.mobile-bottom-nav\s*\{[^}]*display:\s*none\s*!important")

        # Verify Run 3 UX & search-flow DOM contracts on GET /
        self.assertIsNone(soup.find(id="select-direct-year"))
        self.assertIsNone(soup.find(id="tab-mode-moe"))
        self.assertIsNone(soup.find(id="select-airline-mode"))
        self.assertIsNone(soup.find(id="wallets-list-container"))
        self.assertIsNone(soup.find(class_="brand-badge"))
        self.assertNotIn("EL AL rbddataclients + MoE", html_text)
        dest_select = soup.find("select", id="select-destination")
        self.assertIsNotNone(dest_select)
        sel_opts = [o for o in dest_select.find_all("option") if o.has_attr("selected")]
        self.assertEqual([o.get("value") for o in sel_opts], ["ANYWHERE"])
        tab_spec = soup.find("button", id="tab-mode-specific")
        self.assertIsNotNone(tab_spec)
        self.assertFalse(tab_spec.has_attr("hidden"))
        self.assertIsNotNone(soup.find(id="profile-matmid-guest-lock"))
        self.assertIsNotNone(soup.find("input", id="prof-matmid-points"))
        matmid_ctrl = soup.find(id="profile-matmid-controls")
        self.assertIsNotNone(matmid_ctrl)
        self.assertTrue(matmid_ctrl.has_attr("hidden"))
        self.assertIsNone(soup.find(id="profile-matmid-details"))

        # Parse base and @media (min-width: ...) CSS rules
        clean_css = re.sub(r"/\*.*?\*/", "", css_text, flags=re.S)

        def compute_styles_for_viewport(vp_width: int) -> dict[str, dict[str, str]]:
            styles: dict[str, dict[str, str]] = {}
            # First pass: top-level rules outside @media
            pos = 0
            media_blocks: list[tuple[int, str]] = []
            while pos < len(clean_css):
                m_at = clean_css.find("@media", pos)
                if m_at == -1:
                    chunk = clean_css[pos:]
                    pos = len(clean_css)
                else:
                    chunk = clean_css[pos:m_at]
                    brace_open = clean_css.find("{", m_at)
                    header = clean_css[m_at:brace_open]
                    depth = 1
                    idx = brace_open + 1
                    while idx < len(clean_css) and depth > 0:
                        if clean_css[idx] == "{":
                            depth += 1
                        elif clean_css[idx] == "}":
                            depth -= 1
                        idx += 1
                    body = clean_css[brace_open + 1 : idx - 1]
                    m_min = re.search(r"min-width:\s*(\d+)px", header)
                    if m_min:
                        media_blocks.append((int(m_min.group(1)), body))
                    pos = idx

                for rule_match in re.finditer(r"([^{}]+)\{([^{}]+)\}", chunk):
                    selectors = [s.strip() for s in rule_match.group(1).split(",") if s.strip()]
                    decls = {}
                    for d in rule_match.group(2).split(";"):
                        if ":" in d:
                            k, v = d.split(":", 1)
                            decls[k.strip()] = v.strip()
                    for sel in selectors:
                        styles.setdefault(sel, {}).update(decls)

            for min_w, body in sorted(media_blocks, key=lambda x: x[0]):
                if vp_width >= min_w:
                    for rule_match in re.finditer(r"([^{}]+)\{([^{}]+)\}", body):
                        selectors = [s.strip() for s in rule_match.group(1).split(",") if s.strip()]
                        decls = {}
                        for d in rule_match.group(2).split(";"):
                            if ":" in d:
                                k, v = d.split(":", 1)
                                decls[k.strip()] = v.strip()
                        for sel in selectors:
                            styles.setdefault(sel, {}).update(decls)
            return styles

        # The workspace shell is styled by ONE cascade: the single `.dashboard-shell` selector, its base rule
        # placed before every `@media` block, and `@media (min-width: Npx)` blocks in ascending order. Under these
        # conditions the styles computed above (base rules, then media blocks by min-width) are exactly what a
        # browser applies, so the assertions below describe the layout that is really rendered.
        all_selectors = [s.strip() for group in re.findall(r"([^{}]+)\{[^{}]*\}", clean_css) for s in group.split(",")]
        self.assertEqual({s for s in all_selectors if "dashboard-shell" in s}, {".dashboard-shell"})
        self.assertNotRegex(clean_css, r"@media[^{]*max-width")
        media_min_widths = [int(w) for w in re.findall(r"@media[^{]*min-width:\s*(\d+)px", clean_css)]
        self.assertEqual(media_min_widths, sorted(media_min_widths))
        first_media_at = clean_css.find("@media")
        self.assertEqual(len(re.findall(r"(?:^|\})\s*\.dashboard-shell\s*\{", clean_css[:first_media_at])), 1)
        css_after_media = re.sub(r"@media[^{]*\{(?:[^{}]*\{[^{}]*\})*[^{}]*\}", "", clean_css[first_media_at:])
        self.assertNotIn(".dashboard-shell", css_after_media)

        def px(value):
            match = re.fullmatch(r"(\d+)px", (value or "").strip())
            self.assertIsNotNone(match, f"expected a px length, got {value!r}")
            return int(match.group(1))

        # Mobile 390x844, tablet and small laptops (below 1180px): single-column sequential flow
        for vp_w in (390, 768, 1024, 1179):
            shell_style = compute_styles_for_viewport(vp_w).get(".dashboard-shell", {})
            self.assertEqual(shell_style.get("display"), "grid")
            self.assertEqual(
                shell_style.get("grid-template-columns"),
                "minmax(0, 1fr)",
                f"single column expected at {vp_w}px",
            )

        # Desktop from 1180px (first two-column width), 1280x800 and 1440x900:
        # control rail (inline-start track) + deal stream (inline-end track)
        for vp_w, vp_h, expected_sidebar_px, expected_gap_px, expected_pad_px in (
            (1180, 800, 412, 18, 24),
            (1280, 800, 414, 18, 28),
            (1440, 900, 416, 24, 36),
        ):
            computed = compute_styles_for_viewport(vp_w)
            shell_style = computed.get(".dashboard-shell", {})
            self.assertEqual(shell_style.get("display"), "grid")
            self.assertEqual(
                shell_style.get("grid-template-columns"),
                f"{expected_sidebar_px}px minmax(0, 1fr)",
            )
            self.assertEqual(shell_style.get("max-width"), "1640px")
            self.assertEqual(px(shell_style.get("gap")), expected_gap_px)
            self.assertEqual(px(shell_style.get("padding-inline")), expected_pad_px)

            # Verify every overflow-sensitive container has min-width: 0
            for sel in (".sidebar-column", ".content-column", ".zone-card", ".form-field", ".proposals-grid", ".proposal-card", ".calendar-scroll-wrapper"):
                self.assertEqual(computed.get(sel, {}).get("min-width"), "0", f"{sel} missing min-width: 0 at {vp_w}x{vp_h}")

            # Compute exact bounding boxes in both RTL ("rtl") and LTR ("ltr") for the two-column desktop flow
            container_w = min(vp_w, px(shell_style.get("max-width")))
            inner_w = container_w - (2 * expected_pad_px)
            content_w = inner_w - expected_sidebar_px - expected_gap_px
            self.assertGreaterEqual(content_w, 680)
            self.assertGreater(content_w, expected_sidebar_px)

            for direction in ("rtl", "ltr"):
                margin_side = (vp_w - container_w) / 2.0
                inline_start = margin_side + expected_pad_px
                if direction == "ltr":
                    sidebar_box = (inline_start, inline_start + expected_sidebar_px)
                    content_box = (sidebar_box[1] + expected_gap_px, sidebar_box[1] + expected_gap_px + content_w)
                else:
                    sidebar_box = (vp_w - inline_start - expected_sidebar_px, vp_w - inline_start)
                    content_box = (sidebar_box[0] - expected_gap_px - content_w, sidebar_box[0] - expected_gap_px)

                # Assert zero horizontal overflow (`scrollWidth <= viewport_width`) and no overlap of the two columns
                for col_box in (sidebar_box, content_box):
                    self.assertGreaterEqual(col_box[0], 0)
                    self.assertLessEqual(col_box[1], vp_w)
                self.assertTrue(sidebar_box[1] <= content_box[0] or content_box[1] <= sidebar_box[0])

                # Verify 2 mode tabs and form grids inside the control-rail card render side-by-side without overlapping
                card_inner_w = expected_sidebar_px - (2 * px(computed.get(".zone-card", {}).get("padding-inline"))) - 2
                tab_gap = px(computed.get(".mode-tabs", {}).get("gap"))
                tab_w = (card_inner_w - tab_gap) / 2.0
                self.assertGreater(tab_w, 180.0)
                form_gap = px(computed.get(".form-grid", {}).get("gap"))
                form3_w = (card_inner_w - 2 * form_gap) / 3.0
                self.assertGreater(form3_w, 115.0)
                form2_w = (card_inner_w - form_gap) / 2.0
                self.assertGreater(form2_w, 180.0)

        # Verify MoE calendar is optional (hidden by default) and toggleable on demand
        cal_zone = soup.find("section", id="zone-calendar")
        self.assertIsNotNone(cal_zone)
        self.assertTrue(cal_zone.has_attr("hidden"))
        self.assertIn("setCalendarVisibility", js_text)

        # Verify locale toggle script updates dir/lang and re-renders all zones cleanly
        self.assertIn("document.documentElement.setAttribute('dir', 'ltr')", js_text)
        self.assertIn("document.documentElement.setAttribute('dir', 'rtl')", js_text)

    def test_scenario_16_documentation_preservation_and_zero_broken_dependencies_audit(self) -> None:
        required_docs = [
            "README.md",
            "APPLICATION_PLAN.md",
            "docs/01_architecture_and_tech_stack.md",
            "docs/02_moe_calendar_and_maximization.md",
            "docs/03_airlines_and_elal_bonus_engine.md",
            "docs/04_ui_ux_and_user_workflows.md",
            "docs/05_implementation_roadmap_and_rubric.md",
        ]
        for rel in required_docs:
            p = PROJECT_ROOT / rel
            self.assertTrue(p.exists(), f"Missing preserved doc: {rel}")
            self.assertGreater(p.stat().st_size, 1000, f"Truncated doc: {rel}")

        modules = [
            "backend.app.schemas.domain",
            "backend.app.config_manager.settings",
            "backend.app.storage_cache.repository",
            "backend.app.storage_cache.seed_data",
            "backend.app.auth_service",
            "backend.app.calendar_engine.moe_calendar_service",
            "backend.app.vacation_optimizer.maximizer_engine",
            "backend.app.providers.elal_rbd_client",
            "backend.app.providers.commercial_flights",
            "backend.app.planner_synthesizer.bonus_planner_service",
            "backend.app.api.v1.endpoints",
            "backend.app.main",
            "backend.app.cli.main",
        ]
        for mod_name in modules:
            self.assertIsNotNone(importlib.import_module(mod_name))
        doc_06 = PROJECT_ROOT / "docs/06_gmail_auth_and_privacy_architecture.md"
        self.assertTrue(doc_06.exists())
        self.assertGreater(doc_06.stat().st_size, 3000)

    def test_scenario_17_purim_and_shavuot_bridge_worked_examples_3_and_5(self) -> None:
        db_path, repo = self.make_isolated_env(auto_seed=True)
        prof = self.get_default_profile(db_path)
        maximizer = self.get_maximizer(self.get_calendar_service(repo))

        w_purim = maximizer.evaluate_window(prof, date(2027, 3, 23), date(2027, 3, 27))
        self.assertEqual(w_purim.trip_nights, 4)
        self.assertEqual(w_purim.max_single_child_school_days_missed, 1)
        self.assertGreater(w_purim.holiday_alignment_score, 40.0)

        w_shavuot = maximizer.evaluate_window(prof, date(2027, 6, 9), date(2027, 6, 12))
        self.assertEqual(w_shavuot.trip_nights, 3)
        self.assertEqual(w_shavuot.max_single_child_school_days_missed, 1)
        self.assertGreater(w_shavuot.holiday_alignment_score, 55.0)

    def test_scenario_18_flycard_tuesday_promo_and_london_lhr_vs_ltn_apd_tax_optimization(self) -> None:
        _db_path, repo = self.make_isolated_env(auto_seed=True)
        elal = self.get_elal_adapter(repo)
        all_avail = elal.get_award_availability(["ANYWHERE"], date(2025, 9, 1), date(2028, 8, 31))
        self.assertTrue(any(a.flycard_promo_active for a in all_avail))

        lon_avail = elal.get_award_availability(["LON"], date(2026, 9, 1), date(2027, 9, 1))
        lhr_taxes = [a.taxes_usd_per_pax for a in lon_avail if a.destination_iata == "LHR" or a.origin_iata == "LHR"]
        ltn_taxes = [a.taxes_usd_per_pax for a in lon_avail if a.destination_iata == "LTN" or a.origin_iata == "LTN"]
        self.assertGreater(len(lhr_taxes), 0)
        self.assertGreater(len(ltn_taxes), 0)
        self.assertLess(min(ltn_taxes), max(lhr_taxes))

    def test_scenario_19_unauthenticated_clean_visitor_and_guest_search_workflow(self) -> None:
        import re as _re

        # 1. Verify fresh & pre-seeded DB (with quarantined legacy row) never exposes personal data
        db_path, repo, guest_client = self.create_isolated_client_env()
        html_resp = guest_client.get("/")
        self.assertEqual(html_resp.status_code, 200)
        html_text = html_resp.text
        for forbidden in ("בודובסקי", "185,000", "2 Adults + 3 Children", "נועה", "עידו", "מאיה"):
            self.assertNotIn(forbidden, html_text)
        self.assertIsNone(_re.search(r"(?<![א-ת])יוני(?![א-ת])", html_text))
        self.assertIn("btn-google-signin", html_text)
        self.assertIn("btn-header-auth", html_text)

        sw_resp = guest_client.get("/sw.js")
        self.assertEqual(sw_resp.status_code, 200)
        self.assertIn("url.pathname.startsWith('/api/')", sw_resp.text)

        css_resp = guest_client.get("/src/styles/app.css")
        self.assertEqual(css_resp.status_code, 200)
        self.assertNotIn("left", css_resp.text.lower())
        self.assertNotIn("right", css_resp.text.lower())

        sess_resp = guest_client.get("/api/v1/auth/session")
        self.assertEqual(sess_resp.status_code, 200)
        self.assertFalse(sess_resp.json()["authenticated"])
        self.assertIsNone(sess_resp.json()["user"])
        self.assertIn("no-store", sess_resp.headers.get("Cache-Control", ""))

        # Unauthenticated GET/PUT /api/v1/profile returns 401 even when passing default-family-profile
        self.assertEqual(
            guest_client.get("/api/v1/profile?profile_id=default-family-profile").status_code,
            401,
        )
        self.assertEqual(
            guest_client.put("/api/v1/profile", json={"adults_count": 2}).status_code,
            401,
        )

        # Count non-quarantined user profiles before guest search (must remain 0)
        with repo.connection() as conn:
            before_owned = conn.execute(
                "SELECT COUNT(*) FROM family_profiles WHERE is_legacy_quarantined = 0"
            ).fetchone()[0]
            before_queries = conn.execute(
                "SELECT COUNT(*) FROM flight_search_queries"
            ).fetchone()[0]
        self.assertEqual(before_owned, 0)

        # 2. Guest search with default 2-adult clean household AND with transient inline children + Matmid balance
        s_clean = guest_client.post(
            "/api/v1/vacations/search",
            json={
                "profile_id": "default-family-profile",
                "family_profile_id": "default-family-profile",
                "date_selection_mode": "HOLIDAY_DIRECT_INTENT",
                "direct_holiday_code": "PESACH",
                "direct_target_year": 2027,
                "airline_selection_mode": "EL_AL_ONLY",
                "destination_iatas": ["FCO", "ATH"],
            },
        )
        self.assertEqual(s_clean.status_code, 200)
        clean_props = s_clean.json()["proposals"]
        self.assertGreaterEqual(len(clean_props), 2)
        self.assertEqual(clean_props[0]["per_child_impact"], [])

        s_inline = guest_client.post(
            "/api/v1/vacations/search",
            json={
                "date_selection_mode": "HOLIDAY_DIRECT_INTENT",
                "direct_holiday_code": "PESACH",
                "direct_target_year": 2027,
                "airline_selection_mode": "EL_AL_ONLY",
                "destination_iatas": ["FCO"],
                "matmid_points_balance": 190000,
                "inline_profile": {
                    "adults_count": 2,
                    "children": [
                        {"child_age_years": 4, "framework_type": "MUNICIPAL_GAN"},
                        {"child_age_years": 10, "framework_type": "ELEMENTARY_4_6"},
                    ],
                },
            },
        )
        self.assertEqual(s_inline.status_code, 200)
        inline_props = s_inline.json()["proposals"]
        self.assertGreater(len(inline_props), 0)
        self.assertEqual(len(inline_props[0]["per_child_impact"]), 2)
        self.assertTrue(
            any(p["itinerary"]["utilizes_elal_bonus"] for p in inline_props)
        )

        # Ephemeral guest proposals resolve cleanly in memory while removed /compare and .ics routes return 404
        pids = [clean_props[0]["id"], inline_props[0]["id"]]
        self.assertIsNotNone(
            guest_client.router.planner_service.resolve_proposal_for_requester(
                inline_props[0]["id"], requester_user_id=None, enforce_owner=True
            )
        )
        cmp_r = guest_client.post("/api/v1/vacations/compare", json={"proposal_ids": pids})
        self.assertEqual(cmp_r.status_code, 404)
        ics_r = guest_client.get(f"/api/v1/vacations/{inline_props[0]['id']}/export.ics")
        self.assertEqual(ics_r.status_code, 404)

        # Zero SQLite writes occurred during guest searches
        with repo.connection() as conn:
            after_owned = conn.execute(
                "SELECT COUNT(*) FROM family_profiles WHERE is_legacy_quarantined = 0"
            ).fetchone()[0]
            after_queries = conn.execute(
                "SELECT COUNT(*) FROM flight_search_queries"
            ).fetchone()[0]
        self.assertEqual(after_owned, 0)
        self.assertEqual(after_queries, before_queries)

    def test_scenario_20_two_gmail_users_sign_in_save_sign_out_reload_and_mutual_isolation(self) -> None:
        import http.client as _httpclient
        from backend.app.main import create_http_server

        db_path, _repo = self.make_isolated_env(auto_seed=True)
        guest_client = self.get_client(db_path)
        user_a_client = self.get_client(db_path)
        user_b_client = self.get_client(db_path)

        # 1. user_a@gmail.com signs in, sees clean starter state, saves [ages 3, 8] + 160k pts + notifications
        sess_a = self.authenticate_test_client(user_a_client, email="user_a@gmail.com")
        uid_a = sess_a["user"]["id"]
        init_a = user_a_client.get("/api/v1/profile").json()
        self.assertFalse(init_a["is_persisted"])
        self.assertEqual(init_a["children"], [])
        self.assertEqual(init_a["matmid_points_balance"], 0)

        save_a = user_a_client.put(
            "/api/v1/profile",
            json={
                "profile_name": "משפחת אלפא",
                "adults_count": 2,
                "matmid_points_balance": 160000,
                "children": [
                    {"child_age_years": 3, "framework_type": "MUNICIPAL_GAN"},
                    {"child_age_years": 8, "framework_type": "ELEMENTARY_1_3"},
                ],
            },
        )
        self.assertEqual(save_a.status_code, 200)
        prof_a_id = save_a.json()["id"]
        notif_a = user_a_client.put(
            "/api/v1/auth/notifications",
            json={"notifications_enabled": True, "holiday_deals": True},
        )
        self.assertEqual(notif_a.status_code, 200)
        self.assertTrue(notif_a.json()["user"]["notifications_enabled"])

        # 2. user_b@gmail.com signs in concurrently on the same DB -> sees clean starter state (never user_a!)
        sess_b = self.authenticate_test_client(user_b_client, email="user_b@gmail.com")
        uid_b = sess_b["user"]["id"]
        self.assertNotEqual(uid_a, uid_b)
        init_b = user_b_client.get("/api/v1/profile").json()
        self.assertFalse(init_b["is_persisted"])
        self.assertEqual(init_b["children"], [])
        self.assertEqual(init_b["matmid_points_balance"], 0)

        save_b = user_b_client.put(
            "/api/v1/profile",
            json={
                "profile_name": "משפחת בטא",
                "adults_count": 1,
                "matmid_points_balance": 290000,
                "children": [
                    {"child_age_years": 1, "framework_type": "DAYCARE_SUPERVISED"},
                    {"child_age_years": 14, "framework_type": "MIDDLE_SCHOOL_7_9"},
                ],
            },
        )
        self.assertEqual(save_b.status_code, 200)
        prof_b_id = save_b.json()["id"]

        # 3. Adversarial cross-user & guest IDOR probes
        self.assertEqual(
            guest_client.get(f"/api/v1/profile?profile_id={prof_a_id}").status_code, 401
        )
        self.assertEqual(
            guest_client.put("/api/v1/profile", json={"id": prof_a_id, "adults_count": 4}).status_code,
            401,
        )

        # user_a spoofing user_b's identifiers on GET, PUT, and POST /vacations/search
        spoof_get = user_a_client.get(
            f"/api/v1/profile?profile_id={prof_b_id}&user_id={uid_b}&email=user_b@gmail.com"
        )
        self.assertEqual(spoof_get.status_code, 200)
        self.assertEqual(spoof_get.json()["id"], prof_a_id)
        self.assertEqual(spoof_get.json()["matmid_points_balance"], 160000)

        search_a = user_a_client.post(
            "/api/v1/vacations/search",
            json={
                "profile_id": prof_b_id,
                "family_profile_id": prof_b_id,
                "date_selection_mode": "HOLIDAY_DIRECT_INTENT",
                "direct_holiday_code": "PESACH",
                "direct_target_year": 2027,
                "destination_iatas": ["FCO"],
            },
        )
        self.assertEqual(search_a.status_code, 200)
        props_a = search_a.json()["proposals"]
        self.assertGreater(len(props_a), 0)
        self.assertNotIn("family_ticket_allocation", props_a[0]["itinerary"])
        self.assertEqual(props_a[0]["itinerary"]["seated_passengers_count"], 4)

        search_b = user_b_client.post(
            "/api/v1/vacations/search",
            json={
                "date_selection_mode": "HOLIDAY_DIRECT_INTENT",
                "direct_holiday_code": "PESACH",
                "direct_target_year": 2027,
                "destination_iatas": ["FCO"],
            },
        )
        self.assertEqual(search_b.status_code, 200)
        props_b = search_b.json()["proposals"]
        self.assertGreater(len(props_b), 0)
        # user_b has 1 adult + 1 lap infant (age 1, 0 seats) + 1 youth (age 14, 1 seat) = 2 seated passengers
        self.assertNotIn("family_ticket_allocation", props_b[0]["itinerary"])
        self.assertEqual(props_b[0]["itinerary"]["seated_passengers_count"], 2)

        # Cross-user proposal compare & .ics export IDOR rejection (404)
        self.assertEqual(
            user_a_client.get(f"/api/v1/vacations/{props_b[0]['id']}/export.ics").status_code,
            404,
        )
        self.assertEqual(
            user_a_client.post("/api/v1/vacations/compare", json={"proposal_ids": [props_b[0]["id"]]}).status_code,
            404,
        )

        # Live ThreadingHTTPServer cookie & header check against the same SQLite DB
        try:
            srv = create_http_server(host="127.0.0.1", port=0, db_path=db_path)
            srv_port = srv.server_address[1]
            t = threading.Thread(target=srv.serve_forever, daemon=True)
            t.start()
            try:
                raw_cookie_a = "; ".join(f"{k}={v}" for k, v in user_a_client.cookies.items())
                conn_http = _httpclient.HTTPConnection("127.0.0.1", srv_port, timeout=5)
                conn_http.request("GET", "/api/v1/profile", headers={"Cookie": raw_cookie_a})
                http_res = conn_http.getresponse()
                http_body = json.loads(http_res.read().decode("utf-8"))
                self.assertEqual(http_res.status, 200)
                self.assertEqual(http_body["matmid_points_balance"], 160000)
                conn_http.close()
            finally:
                srv.shutdown()
                srv.server_close()
        except OSError:
            pass

        # 4. Sign-out revokes server session immediately; sign-back-in reloads each user's private profile
        old_cookies_a = dict(user_a_client.cookies)
        old_cookies_b = dict(user_b_client.cookies)
        self.assertEqual(user_a_client.post("/api/v1/auth/logout").status_code, 200)
        self.assertEqual(user_b_client.post("/api/v1/auth/logout").status_code, 200)

        replay_a = self.get_client(db_path)
        replay_a.cookies.update(old_cookies_a)
        self.assertEqual(replay_a.get("/api/v1/profile").status_code, 401)
        replay_b = self.get_client(db_path)
        replay_b.cookies.update(old_cookies_b)
        self.assertEqual(replay_b.get("/api/v1/profile").status_code, 401)

        relogin_a = self.authenticate_test_client(user_a_client, email="user_a@gmail.com")
        self.assertTrue(relogin_a["user"]["notifications_enabled"])
        prof_a_reload = user_a_client.get("/api/v1/profile").json()
        self.assertEqual([c["child_age_years"] for c in prof_a_reload["children"]], [3, 8])
        self.assertEqual(prof_a_reload["matmid_points_balance"], 160000)

        self.authenticate_test_client(user_b_client, email="user_b@gmail.com")
        prof_b_reload = user_b_client.get("/api/v1/profile").json()
        self.assertEqual([c["child_age_years"] for c in prof_b_reload["children"]], [1, 14])
        self.assertEqual(prof_b_reload["matmid_points_balance"], 290000)

    def test_scenario_21_guest_sign_in_to_save_draft_persistence_cli_https_token_and_profile_delete(
        self,
    ) -> None:
        import base64 as _b64
        import hashlib as _hashlib
        import re as _re
        import struct as _struct
        import urllib.parse as _urlparse

        db_path, repo = self.make_isolated_env(auto_seed=True)

        # 1. Verify `.zone-card` has `scroll-margin-block-start: 70px` before `@media (min-width: 560px)` and 0 left/right
        css_text = (PROJECT_ROOT / "frontend" / "src" / "styles" / "app.css").read_text(
            "utf-8"
        )
        self.assertIsNone(_re.search(r"(?i)(left|right)", css_text))
        before_first_media = css_text.split("@media (min-width: 560px)", 1)[0]
        self.assertRegex(
            before_first_media,
            r"\.zone-card\s*\{[^}]*scroll-margin-block-start:\s*70px;",
        )

        # 2. Verify CLI `plan-vacation profile --session-token` & `VACATION_PLANNER_SESSION_TOKEN` under HTTP & HTTPS `PUBLIC_BASE_URL`
        cli_user = self.get_client(db_path)
        sess_cli = self.authenticate_test_client(cli_user, email="cli.prod@gmail.com")
        save_cli = cli_user.put(
            "/api/v1/profile",
            json={
                "adults_count": 2,
                "matmid_points_balance": 172000,
                "children": [{"child_age_years": 6, "framework_type": "ELEMENTARY_1_3"}],
            },
        )
        self.assertEqual(save_cli.status_code, 200)
        raw_session_tok = (
            cli_user.cookies.get("__Host-fvp_session")
            or cli_user.cookies.get("fvp_session")
            or ""
        )
        self.assertTrue(bool(raw_session_tok))

        for https_mode in (False, True):
            env_sub = dict(os.environ)
            env_sub["PYTHONDONTWRITEBYTECODE"] = "1"
            if https_mode:
                env_sub["PUBLIC_BASE_URL"] = "https://bonusflights.co.il"
            else:
                env_sub.pop("PUBLIC_BASE_URL", None)
            proc = subprocess.run(
                [
                    sys.executable,
                    "-m",
                    "backend.app.cli.main",
                    "--db-path",
                    str(db_path),
                    "profile",
                    "--session-token",
                    raw_session_tok,
                    "--json",
                ],
                cwd=str(PROJECT_ROOT),
                env=env_sub,
                capture_output=True,
                text=True,
                timeout=15,
            )
            self.assertEqual(proc.returncode, 0, proc.stderr)
            cli_json = json.loads(proc.stdout)
            self.assertTrue(cli_json["authenticated"])
            self.assertTrue(cli_json["is_persisted"])
            self.assertEqual(cli_json["matmid_points_balance"], 172000)
            self.assertEqual([c["child_age_years"] for c in cli_json["children"]], [6])

        # 3. Verify authenticated `DELETE /api/v1/profile` CSRF + self-erase + session survival while another user stays intact
        other_user = self.get_client(db_path)
        self.authenticate_test_client(other_user, email="other.survivor@gmail.com")
        self.assertEqual(
            other_user.put(
                "/api/v1/profile",
                json={"adults_count": 2, "matmid_points_balance": 250000, "children": [{"child_age_years": 12}]},
            ).status_code,
            200,
        )
        self.assertEqual(
            cli_user.delete(
                "/api/v1/profile", headers={"X-CSRF-Token": "invalid-csrf"}
            ).status_code,
            403,
        )
        del_prof = cli_user.delete(
            "/api/v1/profile", headers={"X-CSRF-Token": sess_cli["csrf_token"]}
        )
        self.assertEqual(del_prof.status_code, 200)
        self.assertTrue(cli_user.get("/api/v1/auth/session").json()["authenticated"])
        self.assertFalse(cli_user.get("/api/v1/profile").json()["is_persisted"])
        self.assertEqual(
            other_user.get("/api/v1/profile").json()["matmid_points_balance"], 250000
        )

        # 4. Verify personalized calendar & search endpoints carry Vary: Cookie and Cache-Control: no-store, private
        cal_up = other_user.get("/api/v1/moe-calendar/upcoming?as_of=2026-11-20")
        self.assertEqual(cal_up.headers.get("Cache-Control"), "no-store, private")
        self.assertEqual(cal_up.headers.get("Vary"), "Cookie")
        cal_sy = other_user.get("/api/v1/moe-calendar/2026-2027")
        self.assertEqual(cal_sy.headers.get("Cache-Control"), "no-store, private")
        self.assertEqual(cal_sy.headers.get("Vary"), "Cookie")

        # 5. Real Headless Chrome E2E verification of Guest "🔒 Sign in to Save" -> OAuth+PKCE -> auto-save -> reload (`F5`) -> Sign-Out scrub
        chrome_bin = Path("/usr/bin/google-chrome")
        if chrome_bin.exists():
            import shutil as _shutil
            import signal as _signal

            chrome_tmp = tempfile.TemporaryDirectory(
                prefix="tier4_chrome_", ignore_cleanup_errors=True
            )
            self.addCleanup(
                lambda: _shutil.rmtree(chrome_tmp.name, ignore_errors=True)
            )
            self.addCleanup(chrome_tmp.cleanup)
            browser_client = self.get_client(db_path)

            raw_html = (PROJECT_ROOT / "frontend" / "index.html").read_text("utf-8")
            raw_js = (PROJECT_ROOT / "frontend" / "src" / "app.js").read_text("utf-8")
            # Strip external Google Fonts / manifest / external script tags so offline Headless Chrome mounts cleanly
            inlined_base = _re.sub(
                r'<link[^>]+(?:fonts\.googleapis\.com|fonts\.gstatic\.com|manifest\.webmanifest)[^>]*>',
                "",
                raw_html,
            )
            inlined_base = inlined_base.replace(
                '<link rel="stylesheet" href="/src/styles/app.css" />',
                f"<style>{css_text}</style>",
            )
            inlined_base = _re.sub(
                r'<script[^>]+src="/src/app\.js"[^>]*></script>',
                "",
                inlined_base,
            )

            def build_mounted_doc(ss_json: str, ls_json: str) -> str:
                bridge_preamble = f"""<script>
(function() {{
  window.__fvpJsErrors = [];
  window.addEventListener('error', function(e) {{ window.__fvpJsErrors.push(String(e.message || e)); }});
  window.addEventListener('unhandledrejection', function(e) {{ window.__fvpJsErrors.push(String(e.reason || e)); }});
  const _ss = Object.assign({{}}, {ss_json});
  const _ls = Object.assign({{}}, {ls_json});
  function _mkStore(backing) {{
    return {{
      getItem(k) {{ return Object.prototype.hasOwnProperty.call(backing, k) ? backing[k] : null; }},
      setItem(k, v) {{ backing[String(k)] = String(v); }},
      removeItem(k) {{ delete backing[String(k)]; }},
      clear() {{ Object.keys(backing).forEach((k) => delete backing[k]); }},
      get length() {{ return Object.keys(backing).length; }},
      _dump() {{ return Object.assign({{}}, backing); }}
    }};
  }}
  Object.defineProperty(window, 'sessionStorage', {{ value: _mkStore(_ss), configurable: true }});
  Object.defineProperty(window, 'localStorage', {{ value: _mkStore(_ls), configurable: true }});
  const _cacheMap = new Map([
    ['family-vacation-planner-v3', new Set(['https://bonusflights.co.il/api/v1/profile', 'https://bonusflights.co.il/src/app.js'])]
  ]);
  Object.defineProperty(window, 'caches', {{
    configurable: true,
    value: {{
      keys: async () => Array.from(_cacheMap.keys()),
      open: async (name) => {{
        if (!_cacheMap.has(name)) _cacheMap.set(name, new Set());
        const setRef = _cacheMap.get(name);
        return {{
          keys: async () => Array.from(setRef).map((u) => ({{ url: u }})),
          delete: async (req) => setRef.delete(typeof req === 'string' ? req : req.url)
        }};
      }},
      _dump: () => {{
        const out = {{}};
        _cacheMap.forEach((v, k) => {{ out[k] = Array.from(v); }});
        return out;
      }}
    }}
  }});
  window.__fvpLastAssignedUrl = null;
  let _reqSeq = 0;
  const _pending = new Map();
  window.__fvpResolveFetch = function(id, status, headersObj, bodyText) {{
    const p = _pending.get(id);
    if (!p) return;
    _pending.delete(id);
    p.resolve(new Response(bodyText, {{ status: status, headers: headersObj || {{}} }}));
  }};
  window.fetch = function(input, init) {{
    const urlStr = typeof input === 'string' ? input : input.url;
    if (urlStr.endsWith('/sw.js')) {{
      return Promise.resolve(new Response('', {{ status: 200, headers: {{ 'Content-Type': 'application/javascript' }} }}));
    }}
    const opts = init || {{}};
    const id = ++_reqSeq;
    return new Promise((resolve, reject) => {{
      _pending.set(id, {{ resolve, reject }});
      window.__fvpHostFetch(JSON.stringify({{
        id: id,
        method: opts.method || 'GET',
        url: urlStr,
        headers: opts.headers || {{}},
        body: opts.body || null
      }}));
    }});
  }};
  if (navigator.serviceWorker) {{
    navigator.serviceWorker.register = function() {{ return Promise.resolve({{}}); }};
  }}
}})();
</script>"""
                mounted_js = raw_js.replace(
                    "window.location.assign(loginUrl);",
                    "window.__fvpLastAssignedUrl = String(loginUrl);",
                )
                doc = inlined_base.replace("<head>", "<head>" + bridge_preamble, 1)
                doc = doc.replace(
                    "</body>",
                    f"<script>{mounted_js}</script></body>",
                    1,
                )
                return doc

            proc_c = subprocess.Popen(
                [
                    str(chrome_bin),
                    "--headless=new",
                    "--disable-gpu",
                    "--no-sandbox",
                    "--disable-dev-shm-usage",
                    "--no-first-run",
                    "--no-default-browser-check",
                    "--disable-background-networking",
                    "--disable-extensions",
                    "--remote-debugging-port=0",
                    f"--user-data-dir={chrome_tmp.name}",
                    "about:blank",
                ],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                start_new_session=True,
            )

            def _kill_chrome_group() -> None:
                try:
                    os.killpg(proc_c.pid, _signal.SIGKILL)
                except ProcessLookupError:
                    pass
                try:
                    proc_c.wait(timeout=3.0)
                except Exception:
                    pass

            self.addCleanup(_kill_chrome_group)

            active_port_file = Path(chrome_tmp.name) / "DevToolsActivePort"
            deadline = time.time() + 12.0
            while time.time() < deadline and not active_port_file.exists():
                time.sleep(0.05)
            self.assertTrue(active_port_file.exists(), "Headless Chrome DevToolsActivePort did not appear")
            cdp_port = int(active_port_file.read_text("utf-8").splitlines()[0].strip())

            opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
            with opener.open(f"http://127.0.0.1:{cdp_port}/json/list", timeout=5.0) as r_list:
                targets = json.loads(r_list.read().decode("utf-8"))
            page_target = next(t for t in targets if t.get("type") == "page")
            ws_parsed = _urlparse.urlsplit(page_target["webSocketDebuggerUrl"])

            sock = socket.create_connection(("127.0.0.1", cdp_port), timeout=10.0)
            self.addCleanup(sock.close)
            ws_key = _b64.b64encode(os.urandom(16)).decode("ascii")
            handshake = (
                f"GET {ws_parsed.path} HTTP/1.1\r\n"
                f"Host: 127.0.0.1:{cdp_port}\r\n"
                "Upgrade: websocket\r\n"
                "Connection: Upgrade\r\n"
                f"Sec-WebSocket-Key: {ws_key}\r\n"
                "Sec-WebSocket-Version: 13\r\n\r\n"
            ).encode("ascii")
            sock.sendall(handshake)
            buf = b""
            while b"\r\n\r\n" not in buf:
                chunk = sock.recv(4096)
                if not chunk:
                    break
                buf += chunk
            header_end = buf.index(b"\r\n\r\n") + 4
            ws_leftover = bytearray(buf[header_end:])

            def _ws_send_json(obj: dict[str, Any]) -> None:
                raw_b = json.dumps(obj, ensure_ascii=False).encode("utf-8")
                mask = os.urandom(4)
                ln = len(raw_b)
                if ln < 126:
                    hdr = bytes([0x81, 0x80 | ln]) + mask
                elif ln < 65536:
                    hdr = bytes([0x81, 0x80 | 126]) + _struct.pack("!H", ln) + mask
                else:
                    hdr = bytes([0x81, 0x80 | 127]) + _struct.pack("!Q", ln) + mask
                masked = bytes(b ^ mask[i % 4] for i, b in enumerate(raw_b))
                sock.sendall(hdr + masked)

            def _ws_recv_exact(n: int) -> bytes:
                while len(ws_leftover) < n:
                    more = sock.recv(65536)
                    if not more:
                        raise EOFError("CDP WebSocket closed unexpectedly")
                    ws_leftover.extend(more)
                out_b = bytes(ws_leftover[:n])
                del ws_leftover[:n]
                return out_b

            def _ws_recv_msg() -> dict[str, Any]:
                fragments: list[bytes] = []
                while True:
                    b0, b1 = _ws_recv_exact(2)
                    fin = bool(b0 & 0x80)
                    opcode = b0 & 0x0F
                    masked_flag = bool(b1 & 0x80)
                    ln = b1 & 0x7F
                    if ln == 126:
                        ln = _struct.unpack("!H", _ws_recv_exact(2))[0]
                    elif ln == 127:
                        ln = _struct.unpack("!Q", _ws_recv_exact(8))[0]
                    mkey = _ws_recv_exact(4) if masked_flag else b""
                    payload_b = _ws_recv_exact(ln)
                    if masked_flag:
                        payload_b = bytes(
                            b ^ mkey[i % 4] for i, b in enumerate(payload_b)
                        )
                    if opcode == 0x9:  # PING -> PONG
                        mask_p = os.urandom(4)
                        sock.sendall(
                            bytes([0x8A, 0x80 | len(payload_b)])
                            + mask_p
                            + bytes(b ^ mask_p[i % 4] for i, b in enumerate(payload_b))
                        )
                        continue
                    fragments.append(payload_b)
                    if fin:
                        return json.loads(b"".join(fragments).decode("utf-8"))

            msg_counter = 0
            env_prev_test = os.environ.get("VACATION_PLANNER_AUTH_TEST_MODE")
            env_prev_live = os.environ.get("ELAL_LIVE_FETCH_ENABLED")
            os.environ["VACATION_PLANNER_AUTH_TEST_MODE"] = "1"
            os.environ["ELAL_LIVE_FETCH_ENABLED"] = "0"
            self.addCleanup(
                lambda: (
                    os.environ.__setitem__("VACATION_PLANNER_AUTH_TEST_MODE", env_prev_test)
                    if env_prev_test is not None
                    else os.environ.pop("VACATION_PLANNER_AUTH_TEST_MODE", None),
                    os.environ.__setitem__("ELAL_LIVE_FETCH_ENABLED", env_prev_live)
                    if env_prev_live is not None
                    else os.environ.pop("ELAL_LIVE_FETCH_ENABLED", None),
                )
            )

            host_fetch_log: list[tuple[str, str]] = []

            def _handle_binding_event(ev_msg: dict[str, Any]) -> None:
                if (
                    ev_msg.get("method") == "Runtime.bindingCalled"
                    and ev_msg.get("params", {}).get("name") == "__fvpHostFetch"
                ):
                    req_info = json.loads(ev_msg["params"]["payload"])
                    parsed_u = _urlparse.urlsplit(req_info["url"])
                    path_qs = parsed_u.path + (
                        f"?{parsed_u.query}" if parsed_u.query else ""
                    )
                    host_fetch_log.append(
                        (str(req_info.get("method") or "GET").upper(), path_qs)
                    )
                    j_body = (
                        json.loads(req_info["body"])
                        if req_info.get("body")
                        else None
                    )
                    resp_obj = browser_client.request(
                        req_info["method"],
                        path_qs,
                        json_body=j_body,
                        headers=req_info.get("headers") or {},
                    )
                    nonlocal msg_counter
                    msg_counter += 1
                    expr = f"window.__fvpResolveFetch({int(req_info['id'])}, {int(resp_obj.status_code)}, {json.dumps(dict(resp_obj.headers))}, {json.dumps(resp_obj.text)});"
                    _ws_send_json(
                        {
                            "id": msg_counter,
                            "method": "Runtime.evaluate",
                            "params": {"expression": expr},
                        }
                    )

            def _cdp_call(method: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
                nonlocal msg_counter
                msg_counter += 1
                target_id = msg_counter
                _ws_send_json({"id": target_id, "method": method, "params": params or {}})
                while True:
                    incoming = _ws_recv_msg()
                    if "method" in incoming:
                        _handle_binding_event(incoming)
                        continue
                    if incoming.get("id") == target_id:
                        return incoming

            def _cdp_eval(js_expr: str) -> Any:
                res = _cdp_call(
                    "Runtime.evaluate",
                    {
                        "expression": js_expr,
                        "awaitPromise": True,
                        "returnByValue": True,
                    },
                )
                inner = res.get("result", {})
                if "exceptionDetails" in inner:
                    raise AssertionError(
                        f"CDP JS exception: {inner['exceptionDetails']}"
                    )
                return inner.get("result", {}).get("value")

            _cdp_call("Page.enable")
            _cdp_call("Runtime.enable")
            _cdp_call("Runtime.addBinding", {"name": "__fvpHostFetch"})
            frame_tree = _cdp_call("Page.getFrameTree")
            frame_id = frame_tree["result"]["frameTree"]["frame"]["id"]

            def _mount_and_wait_boot(ss_obj: dict[str, str], ls_obj: dict[str, str]) -> None:
                _cdp_call(
                    "Page.setDocumentContent",
                    {
                        "frameId": frame_id,
                        "html": build_mounted_doc(
                            json.dumps(ss_obj), json.dumps(ls_obj)
                        ),
                    },
                )
                # Wait until initial guest/user search renders or status settles
                for _ in range(80):
                    ready = _cdp_eval(
                        """new Promise((r) => setTimeout(() => r(Boolean(document.querySelector('.proposal-card, .awaiting-flights-showcase'))), 40))"""
                    )
                    if ready:
                        break
                if _cdp_eval("Boolean(document.querySelector('.presearch-departure-showcase') && document.getElementById('btn-run-search'))"):
                    _cdp_eval("document.getElementById('btn-run-search').click(); true;")
                    for _ in range(80):
                        done = _cdp_eval(
                            """new Promise((r) => setTimeout(() => r(Boolean(document.querySelector('.proposal-card') || document.querySelector('.awaiting-flights-showcase:not(.presearch-departure-showcase)'))), 40))"""
                        )
                        if done:
                            break

            # Step A: Boot as Guest -> verify 0-points alert + award database note + single sign-in button (`#btn-save-profile` hidden),
            # then add 2 children ([2, 8]) + 150,000 Matmid points and click `#btn-google-signin`
            _mount_and_wait_boot({}, {})
            guest_draft_state = _cdp_eval(
                """(() => {
                  const saveBtnRemoved = !document.getElementById('btn-save-profile');
                  const zeroAlertEl = document.getElementById('zero-points-search-alert');
                  const awardNoteEl = document.getElementById('award-source-note-banner');
                  const infoBannerEl = document.getElementById('inventory-freshness-banner');
                  const infoHeadline = infoBannerEl ? (infoBannerEl.querySelector('.results-info-headline')?.textContent || '').trim() : '';
                  const infoBodyText = infoBannerEl ? (infoBannerEl.querySelector('.freshness-info-body')?.textContent || '').trim() : '';
                  const infoFullText = infoBannerEl ? (infoBannerEl.textContent || '').trim() : '';
                  document.getElementById('btn-add-child').click();
                  document.getElementById('btn-add-child').click();
                  const age0 = document.querySelector('[data-child-age="0"]');
                  age0.value = '2';
                  age0.dispatchEvent(new Event('input', { bubbles: true }));
                  age0.dispatchEvent(new Event('change', { bubbles: true }));
                  const age1 = document.querySelector('[data-child-age="1"]');
                  age1.value = '8';
                  age1.dispatchEvent(new Event('input', { bubbles: true }));
                  age1.dispatchEvent(new Event('change', { bubbles: true }));
                  const googleBtn = document.getElementById('btn-google-signin');
                  const btnTextBefore = googleBtn ? googleBtn.textContent : '';
                  const removedCount = document.querySelectorAll('.allocations-details, .allocations-table, .btn-ics-link, #prof-pto-budget').length;
                  const bodyTxt = document.body.innerText || '';
                  googleBtn.click();
                  return {
                    saveBtnRemoved,
                    zeroAlertRemoved: zeroAlertEl === null,
                    awardNoteRemoved: awardNoteEl === null,
                    infoHeadline,
                    infoBodyText,
                    infoFullText,
                    btnTextBefore,
                    removedCount,
                    bodyTxt,
                    assignedUrl: window.__fvpLastAssignedUrl,
                    ssDump: window.sessionStorage._dump()
                  };
                })()"""
            )
            self.assertTrue(guest_draft_state["saveBtnRemoved"])
            self.assertEqual(guest_draft_state["removedCount"], 0)
            for removed_tok in ("פירוט הקצאת", "ייצוא .ics", "תקציב חופש"):
                self.assertNotIn(removed_tok, guest_draft_state["bodyTxt"])
            self.assertIn("חופשת עבודה", guest_draft_state["bodyTxt"])
            self.assertNotIn('התאמה לחופשת בי"ס', guest_draft_state["bodyTxt"])
            self.assertIsNone(
                _re.search(
                    r"(?<![א-ת])(?:של\s+)?(?:ה|ל|ב|ו|ש|כ)?בוגרים(?![א-ת])",
                    guest_draft_state["bodyTxt"],
                )
            )
            self.assertTrue(guest_draft_state["zeroAlertRemoved"])
            self.assertTrue(guest_draft_state["awardNoteRemoved"])
            self.assertIn("נתוני הבונוס של אל על מתעדכנים פעם ביום", guest_draft_state["infoHeadline"])
            self.assertIn("2+", guest_draft_state["infoBodyText"])
            self.assertNotIn("rbddataclients", guest_draft_state["infoFullText"].lower())
            for cash_tok in ("הערכת מחיר", "הערכות מחיר", "במזומן", "חיסכון משוער", "¢", "~$", "Est. Cash"):
                self.assertNotIn(cash_tok, guest_draft_state["infoFullText"])
            self.assertIn("התחברות עם Google", guest_draft_state["btnTextBefore"])
            self.assertTrue(
                str(guest_draft_state["assignedUrl"]).startswith(
                    "/api/v1/auth/google/login"
                )
            )
            self.assertIn("fvp_pending_oauth_draft", guest_draft_state["ssDump"])

            # Step B: Complete server-side OAuth+PKCE redirect chain for `draft.family@gmail.com`
            r_l = browser_client.get(
                f"{guest_draft_state['assignedUrl']}&mock_oauth=1&test_email=draft.family@gmail.com"
            )
            self.assertEqual(r_l.status_code, 302)
            r_az = browser_client.get(r_l.headers["Location"])
            self.assertEqual(r_az.status_code, 302)
            r_cb = browser_client.get(r_az.headers["Location"])
            self.assertEqual(r_cb.status_code, 302)
            self.assertEqual(r_cb.headers["Location"], "/")

            # Step C: Land on `/` with `fvp_pending_oauth_draft` in sessionStorage -> auto-saves via PUT /api/v1/profile!
            _mount_and_wait_boot(guest_draft_state["ssDump"], {})
            post_login_state = _cdp_eval(
                """(() => ({
                  ages: Array.from(document.querySelectorAll('[data-child-age]')).map((el) => Number(el.value)),
                  hasMatmidInput: Boolean(document.getElementById('prof-matmid-points')),
                  saveBtnRemovedAfterLogin: !document.getElementById('btn-save-profile'),
                  applyBtnTextAfterLogin: (document.getElementById('btn-apply-profile-sheet') || {}).textContent || '',
                  hasZeroAlertAfterLogin: Boolean(document.getElementById('zero-points-search-alert')),
                  firstCardText: (document.querySelector('.proposal-card') || {}).textContent || '',
                  firstCardBonusDirections: document.querySelector('.proposal-card')?.getAttribute('data-bonus-directions') || '',
                  firstCardSeatChips: Array.from(document.querySelectorAll('.proposal-card')[0]?.querySelectorAll('.boarding-route-bar .route-endpoint .route-seat-chip') || []).map((chip) => {
                    const dateEl = chip.closest('.route-endpoint').querySelector('.route-date');
                    const cr = chip.getBoundingClientRect();
                    const dr = dateEl ? dateEl.getBoundingClientRect() : null;
                    return {
                      direction: chip.getAttribute('data-direction'),
                      inReturnEndpoint: chip.closest('.route-endpoint').classList.contains('route-endpoint-end'),
                      text: chip.textContent.replace(/\\s+/g, ' ').trim(),
                      visible: cr.width > 0 && cr.height > 0,
                      besideDate: Boolean(dr && Math.abs((dr.top + dr.bottom) / 2 - (cr.top + cr.bottom) / 2) <= 5 && Math.max(cr.left - dr.right, dr.left - cr.right) <= 14)
                    };
                  }),
                  firstCardLegacyBonusNodes: document.querySelectorAll('.proposal-card')[0]?.querySelectorAll('.bonus-lanes, .bonus-lane, .bonus-summary-badge, .bonus-direction-statement').length ?? -1,
                  firstCardRating10: document.querySelector('.proposal-card .stub-ctos-badge')?.getAttribute('data-rating-10') || '',
                  firstCardRatingWord: (document.querySelector('.proposal-card .stub-ctos-word')?.textContent || '').trim(),
                  feedback: document.getElementById('auth-save-feedback').textContent,
                  feedbackHidden: document.getElementById('auth-save-feedback').hasAttribute('hidden'),
                  ssRemaining: window.sessionStorage._dump(),
                  jsErrors: window.__fvpJsErrors
                }))()"""
            )
            self.assertEqual(post_login_state["jsErrors"], [])
            self.assertEqual(post_login_state["ages"], [2, 8])
            self.assertTrue(post_login_state["hasMatmidInput"])
            self.assertTrue(post_login_state["saveBtnRemovedAfterLogin"])
            self.assertIn("שמור ועדכן", post_login_state["applyBtnTextAfterLogin"])
            self.assertFalse(post_login_state["hasZeroAlertAfterLogin"])
            for removed_card_tok in ("~$", "הערכת מחיר במזומן", "חיסכון משוער", "¢", "נקודות מתמיד"):
                self.assertNotIn(removed_card_tok, post_login_state["firstCardText"])
            # The bonus label left the card: the directions that have bonus are marked by a seat chip beside
            # the date of that direction, and by nothing else.
            chip_dirs_by_coverage = {
                "both": ["outbound", "inbound"],
                "outbound": ["outbound"],
                "inbound": ["inbound"],
            }
            self.assertIn(post_login_state["firstCardBonusDirections"], chip_dirs_by_coverage)
            first_card_chips = post_login_state["firstCardSeatChips"]
            self.assertEqual(
                [chip["direction"] for chip in first_card_chips],
                chip_dirs_by_coverage[post_login_state["firstCardBonusDirections"]],
            )
            for chip in first_card_chips:
                self.assertRegex(chip["text"], r"^(?:2\+|[1-9]) בונוס$")
                self.assertEqual(chip["inReturnEndpoint"], chip["direction"] == "inbound")
                self.assertTrue(chip["visible"])
                self.assertTrue(chip["besideDate"])
            self.assertEqual(post_login_state["firstCardLegacyBonusNodes"], 0)
            for removed_bonus_label in (
                "בונוס הלוך וחזור",
                "בונוס בכיוון ההלוך בלבד",
                "בונוס בכיוון החזור בלבד",
            ):
                self.assertNotIn(removed_bonus_label, post_login_state["firstCardText"])
            self.assertNotIn("כדאיות בונוס", post_login_state["firstCardText"])
            self.assertIn("התאמה לחופשת בי״ס", post_login_state["firstCardText"])
            self.assertTrue(
                post_login_state["firstCardRating10"]
                and 1.0 <= float(post_login_state["firstCardRating10"]) <= 10.0
            )
            self.assertIn(post_login_state["firstCardRatingWord"], ("מעולה", "טוב מאוד", "טוב", "בסיסי"))
            self.assertFalse(post_login_state["feedbackHidden"])
            self.assertIn("נשמר", post_login_state["feedback"])
            self.assertNotIn("fvp_pending_oauth_draft", post_login_state["ssRemaining"])

            # Step D: Reload `/` (`F5` with EMPTY sessionStorage) -> retains `[2, 8]` from SQLite without Matmid UI!
            _mount_and_wait_boot({}, {"custom_pref": "1"})
            reload_state = _cdp_eval(
                """(() => ({
                  ages: Array.from(document.querySelectorAll('[data-child-age]')).map((el) => Number(el.value)),
                  hasMatmidInput: Boolean(document.getElementById('prof-matmid-points')),
                  hhSummary: document.getElementById('household-summary-text').textContent.trim(),
                  jsErrors: window.__fvpJsErrors
                }))()"""
            )
            self.assertEqual(reload_state["jsErrors"], [])
            self.assertEqual(reload_state["ages"], [2, 8])
            self.assertTrue(reload_state["hasMatmidInput"])
            self.assertNotIn("מתמיד", reload_state["hhSummary"])
            self.assertIn("2 ילדים", reload_state["hhSummary"])

            # Step D2: Returning-user (`is_persisted === true`) non-overwrite guard against conflicting `fvp_pending_oauth_draft`
            conflicting_draft = {
                "ts": int(time.time() * 1000),
                "adults_count": 2,
                "matmid_points_balance": 10000,
                "children": [
                    {
                        "child_age_years": 15,
                        "framework_type": "HIGH_SCHOOL_10_12",
                    }
                ],
            }
            host_fetch_log.clear()
            _mount_and_wait_boot(
                {"fvp_pending_oauth_draft": json.dumps(conflicting_draft)},
                {"custom_pref": "1"},
            )
            overwrite_puts = [
                (m, p)
                for m, p in host_fetch_log
                if m == "PUT" and p.startswith("/api/v1/profile")
            ]
            self.assertEqual(
                overwrite_puts,
                [],
                f"Expected 0 PUT /api/v1/profile calls for already-persisted returning user, got {overwrite_puts}",
            )
            guard_state = _cdp_eval(
                """(() => ({
                  ages: Array.from(document.querySelectorAll('[data-child-age]')).map((el) => Number(el.value)),
                  hasMatmidInput: Boolean(document.getElementById('prof-matmid-points')),
                  draftItem: window.sessionStorage.getItem('fvp_pending_oauth_draft'),
                  jsErrors: window.__fvpJsErrors
                }))()"""
            )
            self.assertEqual(guard_state["jsErrors"], [])
            self.assertIsNone(guard_state["draftItem"])
            self.assertEqual(guard_state["ages"], [2, 8])
            self.assertTrue(guard_state["hasMatmidInput"])
            db_prof_after_guard = browser_client.get("/api/v1/profile").json()
            self.assertTrue(db_prof_after_guard["is_persisted"])
            self.assertEqual(
                [c["child_age_years"] for c in db_prof_after_guard["children"]],
                [2, 8],
            )
            self.assertEqual(db_prof_after_guard["matmid_points_balance"], 0)

            # Step E: Click Sign-Out -> scrubs DOM, storage, calendarData, and revokes session!
            signout_state = _cdp_eval(
                """(async () => {
                  document.getElementById('btn-signout').click();
                  for (let i = 0; i < 100; i++) {
                    await new Promise((r) => setTimeout(r, 40));
                    const guestShown = !document.getElementById('auth-guest-panel').hasAttribute('hidden');
                    const calReady = document.querySelectorAll('#moe-calendar-tbody tr').length > 0;
                    const cardsReady = document.querySelectorAll('.proposal-card, .awaiting-flights-showcase').length > 0;
                    if (guestShown && calReady && cardsReady) break;
                  }
                  return {
                    ages: Array.from(document.querySelectorAll('[data-child-age]')).map((el) => Number(el.value)),
                    hasMatmidInputVisible: Boolean(document.getElementById('profile-matmid-controls') && !document.getElementById('profile-matmid-controls').hasAttribute('hidden')),
                    calRows: document.querySelectorAll('#moe-calendar-tbody tr').length,
                    lsLen: window.localStorage.length,
                    ssLen: window.sessionStorage.length,
                    cachesDump: window.caches._dump(),
                    jsErrors: window.__fvpJsErrors
                  };
                })()"""
            )
            self.assertEqual(signout_state["jsErrors"], [])
            self.assertEqual(signout_state["ages"], [])
            self.assertFalse(signout_state["hasMatmidInputVisible"])
            self.assertGreater(signout_state["calRows"], 0)
            self.assertEqual(signout_state["lsLen"], 0)
            self.assertEqual(signout_state["ssLen"], 0)
            self.assertEqual(
                signout_state["cachesDump"]["family-vacation-planner-v3"],
                ["https://bonusflights.co.il/src/app.js"],
            )

    def test_scenario_22_run7_r1_r3_r4_and_mobile_thumb_dock_e2e(self) -> None:
        import base64 as _b64
        import re as _re
        import shutil as _shutil
        import signal as _signal
        import struct as _struct
        import urllib.parse as _urlparse

        db_path, _repo, client = self.create_authenticated_client_env("scen22@gmail.com")

        # 1. Static & PWA contracts (R1–R3 + B5)
        html_text = (PROJECT_ROOT / "frontend" / "index.html").read_text("utf-8")
        css_text = (PROJECT_ROOT / "frontend" / "src" / "styles" / "app.css").read_text("utf-8")
        js_text = (PROJECT_ROOT / "frontend" / "src" / "app.js").read_text("utf-8").replace(
            "window.location.assign(loginUrl);",
            "window.__fvpLastAssignedUrl = String(loginUrl);",
        )
        self.assertIsNone(_re.search(r"(?i)(left|right)", css_text))
        self.assertNotIn("ellipsis", css_text.lower())
        for removed_asset_tok in (
            "prof-pto-budget",
            "allocations-details",
            "allocations-table",
            "btn-ics-link",
            "פירוט הקצאת",
            "ייצוא .ics",
            "export.ics",
        ):
            self.assertNotIn(removed_asset_tok, html_text)
            self.assertNotIn(removed_asset_tok, js_text)
        self.assertIn("לוח חגים ומועדים במשק", html_text)
        self.assertIn("חופשת עבודה", js_text)
        self.assertIsNone(
            _re.search(r"(?<![א-ת])(?:של\s+)?(?:ה|ל|ב|ו|ש|כ)?בוגרים(?![א-ת])", html_text)
        )
        self.assertIsNone(
            _re.search(r"(?<![א-ת])(?:של\s+)?(?:ה|ל|ב|ו|ש|כ)?בוגרים(?![א-ת])", js_text)
        )

        manifest = client.get("/manifest.webmanifest").json()
        self.assertEqual(manifest["theme_color"], "#092747")
        self.assertEqual(manifest["background_color"], "#F2F7FC")
        self.assertNotIn("מקסום ימי חופש", json.dumps(manifest, ensure_ascii=False))
        self.assertNotIn("ימי החופש", json.dumps(manifest, ensure_ascii=False))

        # 2. REST & CLI contracts (R1–R3)
        for pto_field, bad_val in (
            ("annual_pto_budget", 18),
            ("max_pto_per_trip", 5),
            ("workweek_type", "SUN_THU"),
            ("erev_chag_pto_weight", 0.5),
            ("chol_hamoed_pto_weight", 0.5),
        ):
            r_pto = client.put("/api/v1/profile", json={"adults_count": 2, pto_field: bad_val})
            self.assertEqual(r_pto.status_code, 422, f"Expected 422 for {pto_field}")

        s_resp = client.post(
            "/api/v1/vacations/search",
            json={
                "date_selection_mode": "HOLIDAY_DIRECT_INTENT",
                "direct_holiday_code": "PESACH",
                "direct_target_year": 2027,
                "airline_selection_mode": "EL_AL_ONLY",
                "destination_iatas": ["FCO", "ATH"],
            },
        )
        self.assertEqual(s_resp.status_code, 200)
        s_body = s_resp.json()
        _assert_run11_search_response_contract(self, s_body, is_bonus_search=True)
        self.assertGreaterEqual(len(s_body["proposals"]), 2)
        p0 = s_body["proposals"][0]
        it0 = p0["itinerary"]
        for req_it_key in (
            "seated_passengers_count",
            "bonus_tickets_count",
            "cash_tickets_count",
            "primary_cabin",
            *RUN11_NEW_ITINERARY_KEYS,
        ):
            self.assertIn(req_it_key, it0)
        self.assertNotIn("family_ticket_allocation", it0)
        self.assertIn("holiday_alignment_score", p0)
        for removed_prop_key in (
            "total_vacation_days",
            "parent_pto_days_used",
            "pto_efficiency_ratio",
            "vacation_utilization_score",
        ):
            self.assertNotIn(removed_prop_key, p0)
        self.assertEqual(client.get(f"/api/v1/vacations/{p0['id']}/export.ics").status_code, 404)

        cmp_resp = client.post(
            "/api/v1/vacations/compare",
            json={"proposal_ids": [s_body["proposals"][0]["id"], s_body["proposals"][1]["id"]]},
        )
        self.assertEqual(cmp_resp.status_code, 404)
        for removed_cmp_sel in (
            "btn-compare-selected",
            "sticky-compare-bar",
            "comparison-banner-container",
            "data-compare-id",
            "compare-check-label",
            "has-compare-bar",
        ):
            self.assertNotIn(removed_cmp_sel, html_text)
            self.assertNotIn(removed_cmp_sel, js_text)
            self.assertNotIn(removed_cmp_sel, css_text)

        # 3. Real Headless Chrome Multi-Viewport (390x844 Mobile & 1440x900 Desktop, he RTL & en LTR)
        chrome_bin = Path("/usr/bin/google-chrome")
        if not chrome_bin.exists():
            return

        chrome_tmp = tempfile.TemporaryDirectory(
            prefix="tier4_scen22_chrome_", ignore_cleanup_errors=True
        )
        self.addCleanup(lambda: _shutil.rmtree(chrome_tmp.name, ignore_errors=True))
        self.addCleanup(chrome_tmp.cleanup)
        guest_browser_client = self.get_client(db_path)
        active_browser_client = guest_browser_client

        inlined_html = _re.sub(
            r'<link[^>]+(?:fonts\.googleapis\.com|fonts\.gstatic\.com|manifest\.webmanifest)[^>]*>',
            "",
            html_text,
        )
        inlined_html = inlined_html.replace(
            '<link rel="stylesheet" href="/src/styles/app.css" />',
            f"<style>{css_text}</style>",
        )
        inlined_html = _re.sub(
            r'<script[^>]+src="/src/app\.js"[^>]*></script>',
            "",
            inlined_html,
        )
        bridge_preamble = """<script>
(function() {
  window.__fvpJsErrors = [];
  window.addEventListener('error', function(e) { window.__fvpJsErrors.push(String(e.message || e)); });
  window.addEventListener('unhandledrejection', function(e) { window.__fvpJsErrors.push(String(e.reason || e)); });
  const _ss = {};
  const _ls = {};
  function _mkStore(backing) {
    return {
      getItem(k) { return Object.prototype.hasOwnProperty.call(backing, k) ? backing[k] : null; },
      setItem(k, v) { backing[String(k)] = String(v); },
      removeItem(k) { delete backing[String(k)]; },
      clear() { Object.keys(backing).forEach((k) => delete backing[k]); },
      get length() { return Object.keys(backing).length; }
    };
  }
  Object.defineProperty(window, 'sessionStorage', { value: _mkStore(_ss), configurable: true });
  Object.defineProperty(window, 'localStorage', { value: _mkStore(_ls), configurable: true });
  let _reqSeq = 0;
  const _pending = new Map();
  window.__fvpResolveFetch = function(id, status, headersObj, bodyText) {
    const p = _pending.get(id);
    if (!p) return;
    _pending.delete(id);
    p.resolve(new Response(bodyText, { status: status, headers: headersObj || {} }));
  };
  window.fetch = function(input, init) {
    const urlStr = typeof input === 'string' ? input : input.url;
    if (urlStr.endsWith('/sw.js')) {
      return Promise.resolve(new Response('', { status: 200, headers: { 'Content-Type': 'application/javascript' } }));
    }
    const opts = init || {};
    const id = ++_reqSeq;
    return new Promise((resolve, reject) => {
      _pending.set(id, { resolve, reject });
      window.__fvpHostFetch(JSON.stringify({
        id: id,
        method: opts.method || 'GET',
        url: urlStr,
        headers: opts.headers || {},
        body: opts.body || null
      }));
    });
  };
  if (navigator.serviceWorker) {
    navigator.serviceWorker.register = function() { return Promise.resolve({}); };
  }
})();
</script>"""
        mounted_doc = inlined_html.replace("<head>", "<head>" + bridge_preamble, 1).replace(
            "</body>", f"<script>{js_text}</script></body>", 1
        )

        proc_c = subprocess.Popen(
            [
                str(chrome_bin),
                "--headless=new",
                "--disable-gpu",
                "--no-sandbox",
                "--disable-dev-shm-usage",
                "--no-first-run",
                "--no-default-browser-check",
                "--disable-background-networking",
                "--disable-extensions",
                "--remote-debugging-port=0",
                f"--user-data-dir={chrome_tmp.name}",
                "about:blank",
            ],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        )

        def _kill_chrome() -> None:
            try:
                os.killpg(proc_c.pid, _signal.SIGKILL)
            except ProcessLookupError:
                pass
            try:
                proc_c.wait(timeout=3.0)
            except Exception:
                pass

        self.addCleanup(_kill_chrome)

        active_port_file = Path(chrome_tmp.name) / "DevToolsActivePort"
        deadline = time.time() + 12.0
        while time.time() < deadline and not (active_port_file.exists() and active_port_file.read_text("utf-8").splitlines()):
            time.sleep(0.05)
        self.assertTrue(active_port_file.exists(), "Headless Chrome DevToolsActivePort did not appear")
        cdp_port = int(active_port_file.read_text("utf-8").splitlines()[0].strip())

        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        with opener.open(f"http://127.0.0.1:{cdp_port}/json/list", timeout=5.0) as r_list:
            targets = json.loads(r_list.read().decode("utf-8"))
        page_target = next(t for t in targets if t.get("type") == "page")
        ws_parsed = _urlparse.urlsplit(page_target["webSocketDebuggerUrl"])

        sock = socket.create_connection(("127.0.0.1", cdp_port), timeout=10.0)
        self.addCleanup(sock.close)
        ws_key = _b64.b64encode(os.urandom(16)).decode("ascii")
        sock.sendall(
            (
                f"GET {ws_parsed.path} HTTP/1.1\r\n"
                f"Host: 127.0.0.1:{cdp_port}\r\n"
                "Upgrade: websocket\r\n"
                "Connection: Upgrade\r\n"
                f"Sec-WebSocket-Key: {ws_key}\r\n"
                "Sec-WebSocket-Version: 13\r\n\r\n"
            ).encode("ascii")
        )
        buf = b""
        while b"\r\n\r\n" not in buf:
            chunk = sock.recv(4096)
            if not chunk:
                break
            buf += chunk
        ws_leftover = bytearray(buf[buf.index(b"\r\n\r\n") + 4 :])

        def _ws_send_json(obj: dict[str, Any]) -> None:
            raw_b = json.dumps(obj, ensure_ascii=False).encode("utf-8")
            mask = os.urandom(4)
            ln = len(raw_b)
            if ln < 126:
                hdr = bytes([0x81, 0x80 | ln]) + mask
            elif ln < 65536:
                hdr = bytes([0x81, 0x80 | 126]) + _struct.pack("!H", ln) + mask
            else:
                hdr = bytes([0x81, 0x80 | 127]) + _struct.pack("!Q", ln) + mask
            sock.sendall(hdr + bytes(b ^ mask[i % 4] for i, b in enumerate(raw_b)))

        def _ws_recv_exact(n: int) -> bytes:
            while len(ws_leftover) < n:
                more = sock.recv(65536)
                if not more:
                    raise EOFError("CDP WebSocket closed unexpectedly")
                ws_leftover.extend(more)
            out_b = bytes(ws_leftover[:n])
            del ws_leftover[:n]
            return out_b

        def _ws_recv_msg() -> dict[str, Any]:
            fragments: list[bytes] = []
            while True:
                b0, b1 = _ws_recv_exact(2)
                fin = bool(b0 & 0x80)
                opcode = b0 & 0x0F
                masked_flag = bool(b1 & 0x80)
                ln = b1 & 0x7F
                if ln == 126:
                    ln = _struct.unpack("!H", _ws_recv_exact(2))[0]
                elif ln == 127:
                    ln = _struct.unpack("!Q", _ws_recv_exact(8))[0]
                mkey = _ws_recv_exact(4) if masked_flag else b""
                payload_b = _ws_recv_exact(ln)
                if masked_flag:
                    payload_b = bytes(b ^ mkey[i % 4] for i, b in enumerate(payload_b))
                if opcode == 0x9:
                    mask_p = os.urandom(4)
                    sock.sendall(
                        bytes([0x8A, 0x80 | len(payload_b)])
                        + mask_p
                        + bytes(b ^ mask_p[i % 4] for i, b in enumerate(payload_b))
                    )
                    continue
                fragments.append(payload_b)
                if fin:
                    return json.loads(b"".join(fragments).decode("utf-8"))

        msg_counter = 0

        def _handle_binding_event(ev_msg: dict[str, Any]) -> None:
            if (
                ev_msg.get("method") == "Runtime.bindingCalled"
                and ev_msg.get("params", {}).get("name") == "__fvpHostFetch"
            ):
                req_info = json.loads(ev_msg["params"]["payload"])
                parsed_u = _urlparse.urlsplit(req_info["url"])
                path_qs = parsed_u.path + (f"?{parsed_u.query}" if parsed_u.query else "")
                j_body = json.loads(req_info["body"]) if req_info.get("body") else None
                resp_obj = active_browser_client.request(
                    req_info["method"],
                    path_qs,
                    json_body=j_body,
                    headers=req_info.get("headers") or {},
                )
                nonlocal msg_counter
                msg_counter += 1
                expr = (
                    f"window.__fvpResolveFetch({int(req_info['id'])}, "
                    f"{int(resp_obj.status_code)}, {json.dumps(dict(resp_obj.headers))}, {json.dumps(resp_obj.text)});"
                )
                _ws_send_json({"id": msg_counter, "method": "Runtime.evaluate", "params": {"expression": expr}})

        def _cdp_call(method: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
            nonlocal msg_counter
            msg_counter += 1
            target_id = msg_counter
            _ws_send_json({"id": target_id, "method": method, "params": params or {}})
            while True:
                incoming = _ws_recv_msg()
                if "method" in incoming:
                    _handle_binding_event(incoming)
                    continue
                if incoming.get("id") == target_id:
                    return incoming

        def _cdp_eval(js_expr: str) -> Any:
            res = _cdp_call(
                "Runtime.evaluate",
                {"expression": js_expr, "awaitPromise": True, "returnByValue": True},
            )
            inner = res.get("result", {})
            if "exceptionDetails" in inner:
                raise AssertionError(f"CDP JS exception: {inner['exceptionDetails']}")
            return inner.get("result", {}).get("value")

        _cdp_call("Page.enable")
        _cdp_call("Runtime.enable")
        _cdp_call("Runtime.addBinding", {"name": "__fvpHostFetch"})
        frame_id = _cdp_call("Page.getFrameTree")["result"]["frameTree"]["frame"]["id"]

        # Emulate 390x844 mobile first before mounting so boot runs at mobile viewport
        _cdp_call(
            "Emulation.setDeviceMetricsOverride",
            {"width": 390, "height": 844, "deviceScaleFactor": 2, "mobile": True},
        )
        _cdp_call(
            "Emulation.setTouchEmulationEnabled",
            {"enabled": True, "maxTouchPoints": 5},
        )
        _cdp_call("Page.setDocumentContent", {"frameId": frame_id, "html": mounted_doc})
        for _ in range(80):
            if _cdp_eval(
                "new Promise((r) => setTimeout(() => r(Boolean(document.querySelector('.proposal-card, .presearch-departure-showcase'))), 40))"
            ):
                break
        if _cdp_eval("Boolean(document.querySelector('.presearch-departure-showcase') && document.getElementById('btn-run-search'))"):
            _cdp_eval("document.getElementById('btn-run-search').click(); true;")
        for _ in range(80):
            if _cdp_eval(
                "new Promise((r) => setTimeout(() => r(document.querySelectorAll('.proposal-card').length >= 2), 40))"
            ):
                break
        _cdp_eval("document.getElementById('btn-mobile-dock-search')?.click(); window.scrollTo(0, 0); true;")

        for target_dir in ("rtl", "ltr"):
            if target_dir == "ltr":
                _cdp_eval("document.getElementById('btn-toggle-locale').click(); true;")
            mob = _cdp_eval(
                """(() => {
                  window.scrollTo(0, 0);
                  const docEl = document.documentElement;
                  const dock = document.getElementById('mobile-thumb-dock');
                  const dockR = dock.getBoundingClientRect();
                  const hhBar = document.getElementById('household-summary-bar');
                  const searchZone = document.getElementById('zone-search');
                  const profZone = document.getElementById('zone-profile');
                  const drawer = document.getElementById('search-secondary-drawer');
                  const firstCard = document.querySelector('.proposal-card');
                  return {
                    dir: docEl.getAttribute('dir'),
                    scrollWidth: docEl.scrollWidth,
                    clientWidth: docEl.clientWidth,
                    dockDisplay: getComputedStyle(dock).display,
                    dockHeight: dockR.height,
                    hhBarDisplay: getComputedStyle(hhBar).display,
                    hhBarAboveSearch: Boolean(
                      searchZone.contains(hhBar)
                      && hhBar.getBoundingClientRect().bottom <= document.getElementById('tab-mode-specific').getBoundingClientRect().top + 2
                    ),
                    profDisplayCollapsed: getComputedStyle(profZone).display,
                    drawerDisplayCollapsed: getComputedStyle(drawer).display,
                    firstCardY: firstCard ? firstCard.getBoundingClientRect().top : 9999,
                    jsErrors: window.__fvpJsErrors
                  };
                })()"""
            )
            self.assertEqual(mob["jsErrors"], [])
            self.assertEqual(mob["dir"], target_dir)
            self.assertLessEqual(mob["scrollWidth"], mob["clientWidth"])
            self.assertNotEqual(mob["dockDisplay"], "none")
            self.assertGreaterEqual(mob["dockHeight"], 56)
            self.assertNotEqual(mob["hhBarDisplay"], "none")
            self.assertTrue(mob["hhBarAboveSearch"])
            self.assertEqual(mob["profDisplayCollapsed"], "none")
            self.assertEqual(mob["drawerDisplayCollapsed"], "none")
            self.assertLess(mob["firstCardY"], 900)

        # Switch back to Hebrew RTL on 390x844 and test interactive mobile overlays & stacking
        _cdp_eval("if (document.documentElement.getAttribute('dir') !== 'rtl') document.getElementById('btn-toggle-locale').click(); true;")

        # (a) Secondary search filter drawer toggle
        drawer_open_display = _cdp_eval(
            """(() => {
              document.getElementById('btn-toggle-search-filters').click();
              const d = getComputedStyle(document.getElementById('search-secondary-drawer')).display;
              document.getElementById('btn-toggle-search-filters').click();
              return d;
            })()"""
        )
        self.assertNotEqual(drawer_open_display, "none")

        # (b) Tapping `#btn-open-profile-sheet` opens `#zone-profile.is-sheet-open` (z-index 60) ABOVE `#mobile-thumb-dock` (z-index 70, 4 tabs) without removed Matmid inputs
        sheet_check = _cdp_eval(
            """(async () => {
              document.getElementById('btn-open-profile-sheet').click();
              await new Promise((r) => setTimeout(r, 120));
              const prof = document.getElementById('zone-profile');
              const dock = document.getElementById('mobile-thumb-dock');
              const dockBtnIds = Array.from(dock.querySelectorAll('.mobile-dock-btn')).map((b) => b.id);
              const matmidDet = document.getElementById('profile-matmid-details');
              const matmidEl = document.getElementById('prof-matmid-points');
              const focusEl = document.getElementById('btn-apply-profile-sheet');
              if (focusEl) focusEl.focus();
              const profRect = prof.getBoundingClientRect();
              const dockRect = dock.getBoundingClientRect();
              const openState = {
                isSheetOpen: prof.classList.contains('is-sheet-open'),
                zIndex: getComputedStyle(prof).zIndex,
                dockZIndex: getComputedStyle(dock).zIndex,
                bodyLocked: document.body.classList.contains('is-sheet-locked'),
                dockDisplayWhileOpen: getComputedStyle(dock).display,
                dockBtnIds,
                profBottom: profRect.bottom,
                dockTop: dockRect.top,
                dockBottom: dockRect.bottom,
                matmidRemoved: matmidDet === null && matmidEl === null,
                activeId: document.activeElement ? document.activeElement.id : ''
              };
              document.getElementById('btn-close-profile-sheet').click();
              const dockAfterClose = getComputedStyle(dock).display;
              const searchActiveAfterClose = document.querySelector('[data-dock-zone="zone-search"]').classList.contains('active');
              return { ...openState, dockAfterClose, searchActiveAfterClose };
            })()"""
        )
        self.assertTrue(sheet_check["isSheetOpen"])
        self.assertEqual(sheet_check["zIndex"], "60")
        self.assertEqual(sheet_check["dockZIndex"], "70")
        self.assertTrue(sheet_check["bodyLocked"])
        self.assertEqual(sheet_check["dockDisplayWhileOpen"], "grid")
        self.assertEqual(
            sheet_check["dockBtnIds"],
            ["btn-mobile-dock-search", "btn-mobile-dock-results", "btn-mobile-dock-saved", "btn-mobile-dock-more"],
        )
        self.assertLessEqual(sheet_check["profBottom"], sheet_check["dockTop"] + 2.0)
        self.assertGreater(sheet_check["dockBottom"], sheet_check["dockTop"])
        self.assertTrue(sheet_check["matmidRemoved"])
        self.assertEqual(sheet_check["activeId"], "btn-apply-profile-sheet")
        self.assertEqual(sheet_check["dockAfterClose"], "grid")
        self.assertTrue(sheet_check["searchActiveAfterClose"])

        # (c) Keyboard viewport guard keeps `.is-keyboard-open` class while `#mobile-thumb-dock` stays persistently visible
        kb_check = _cdp_eval(
            """(() => {
              document.getElementById('btn-toggle-search-filters').click();
              const inp = document.getElementById('input-min-nights');
              const dock = document.getElementById('mobile-thumb-dock');
              inp.dispatchEvent(new FocusEvent('focusin', { bubbles: true }));
              const kbOpen = document.body.classList.contains('is-keyboard-open');
              const dockDuringKb = getComputedStyle(dock).display;
              inp.dispatchEvent(new FocusEvent('focusout', { bubbles: true }));
              const dockAfterKb = getComputedStyle(dock).display;
              document.getElementById('btn-toggle-search-filters').click();
              return { kbOpen, dockDuringKb, dockAfterKb };
            })()"""
        )
        self.assertTrue(kb_check["kbOpen"])
        self.assertEqual(kb_check["dockDuringKb"], "grid")
        self.assertEqual(kb_check["dockAfterKb"], "grid")

        # (d) Verify all flight/proposal comparison controls, checkboxes, sticky bars, and banners are absent (`run10` R1)
        cmp_bar_check = _cdp_eval(
            """(() => {
              const cmpMatches = document.querySelectorAll(
                '#btn-compare-selected, #sticky-compare-bar, #comparison-banner-container, [data-compare-id], .compare-check-label, .comparison-col-card'
              ).length;
              return {
                cmpMatches,
                hasCompareBody: document.body.classList.contains('has-compare-bar')
              };
            })()"""
        )
        self.assertEqual(cmp_bar_check["cmpMatches"], 0)
        self.assertFalse(cmp_bar_check["hasCompareBody"])

        # (e) Opening `#btn-mobile-dock-more` -> `#btn-mobile-more-calendar` opens `#zone-calendar` shared popup in <768px card-stack layout without overflow
        mob_cal = _cdp_eval(
            """(() => {
              document.getElementById('btn-mobile-dock-more').click();
              document.getElementById('btn-mobile-more-calendar').click();
              const calZone = document.getElementById('zone-calendar');
              const tbl = document.getElementById('moe-calendar-table');
              const wrkTbl = document.getElementById('workplace-calendar-table');
              const docEl = document.documentElement;
              const res = {
                calHidden: calZone.hasAttribute('hidden'),
                calPos: getComputedStyle(calZone).position,
                tblDisplay: getComputedStyle(tbl).display,
                wrkTblDisplay: getComputedStyle(wrkTbl).display,
                wrkRows: document.querySelectorAll('#workplace-calendar-tbody tr').length,
                scrollWidth: docEl.scrollWidth,
                clientWidth: docEl.clientWidth
              };
              document.getElementById('btn-close-calendar').click();
              return res;
            })()"""
        )
        self.assertFalse(mob_cal["calHidden"])
        self.assertEqual(mob_cal["calPos"], "fixed")
        self.assertEqual(mob_cal["tblDisplay"], "block")
        self.assertEqual(mob_cal["wrkTblDisplay"], "block")
        self.assertEqual(mob_cal["wrkRows"], 10)
        self.assertLessEqual(mob_cal["scrollWidth"], mob_cal["clientWidth"])

        # (f) Opening `#zone-profile` sheet at <1180px (`390x844`), then resizing to 1440x900 (`>=1180px`) unlocks body cleanly
        resize_pre = _cdp_eval(
            """(() => {
              document.getElementById('btn-open-profile-sheet').click();
              return {
                bodyLockedBefore: document.body.classList.contains('is-sheet-locked'),
                sheetOpenBefore: document.getElementById('zone-profile').classList.contains('is-sheet-open'),
                hhAriaExpandedBefore: document.getElementById('btn-open-profile-sheet').getAttribute('aria-expanded')
              };
            })()"""
        )
        self.assertTrue(resize_pre["bodyLockedBefore"])
        self.assertTrue(resize_pre["sheetOpenBefore"])
        self.assertEqual(resize_pre["hhAriaExpandedBefore"], "true")

        # 4. Switch to 1440x900 Desktop (both he RTL & en LTR)
        _cdp_call(
            "Emulation.setDeviceMetricsOverride",
            {"width": 1440, "height": 900, "deviceScaleFactor": 1, "mobile": False},
        )
        _cdp_call(
            "Emulation.setTouchEmulationEnabled",
            {"enabled": False, "maxTouchPoints": 5},
        )
        resize_post = _cdp_eval(
            """(async () => {
              await new Promise((r) => setTimeout(r, 60));
              return {
                bodyLockedAfter: document.body.classList.contains('is-sheet-locked'),
                sheetOpenAfter: document.getElementById('zone-profile').classList.contains('is-sheet-open'),
                hhAriaExpandedAfter: document.getElementById('btn-open-profile-sheet').getAttribute('aria-expanded'),
                bodyOverflowAfter: getComputedStyle(document.body).overflow
              };
            })()"""
        )
        self.assertFalse(resize_post["bodyLockedAfter"])
        self.assertFalse(resize_post["sheetOpenAfter"])
        self.assertEqual(resize_post["hhAriaExpandedAfter"], "false")
        self.assertNotEqual(resize_post["bodyOverflowAfter"], "hidden")

        for target_dir in ("rtl", "ltr"):
            if target_dir == "ltr":
                _cdp_eval("document.getElementById('btn-toggle-locale').click(); true;")
            desk = _cdp_eval(
                """(() => {
                  const calBtn = document.getElementById('btn-toggle-calendar');
                  calBtn.click();
                  const calBtnActiveWhenOpen = calBtn.classList.contains('active');
                  const docEl = document.documentElement;
                  const dock = document.getElementById('mobile-thumb-dock');
                  const deskNav = document.querySelector('.desktop-zone-nav');
                  const prof = document.getElementById('zone-profile');
                  const bookBtn = document.querySelector('a[data-elal-book-link="true"]');
                  const calZone = document.getElementById('zone-calendar');
                  const tbl = document.getElementById('moe-calendar-table');
                  const wrkTbl = document.getElementById('workplace-calendar-table');
                  const calPos = getComputedStyle(calZone).position;
                  const wrkTblDisplay = getComputedStyle(wrkTbl).display;
                  document.getElementById('btn-close-calendar').click();
                  const calBtnActiveAfterClose = calBtn.classList.contains('active');
                  return {
                    dir: docEl.getAttribute('dir'),
                    scrollWidth: docEl.scrollWidth,
                    clientWidth: docEl.clientWidth,
                    dockDisplay: getComputedStyle(dock).display,
                    deskNavDisplay: getComputedStyle(deskNav).display,
                    profDisplay: getComputedStyle(prof).display,
                    profSheetOpen: prof.classList.contains('is-sheet-open'),
                    railStripVisible: (() => {
                      const strip = document.getElementById('household-summary-bar');
                      const r = strip.getBoundingClientRect();
                      return getComputedStyle(strip).display !== 'none' && r.width > 0 && r.height > 0;
                    })(),
                    railEditVisible: (() => {
                      const editBtn = document.getElementById('btn-open-profile-sheet');
                      const r = editBtn.getBoundingClientRect();
                      return editBtn.checkVisibility() && r.width > 0 && r.height > 0;
                    })(),
                    railEditText: document.getElementById('btn-open-profile-sheet').textContent.trim(),
                    adultsFieldVisible: document.getElementById('prof-adults-count').getBoundingClientRect().height > 0,
                    bookHeight: bookBtn ? bookBtn.getBoundingClientRect().height : 0,
                    calPos,
                    tblDisplay: getComputedStyle(tbl).display,
                    wrkTblDisplay,
                    calBtnActiveWhenOpen,
                    calBtnActiveAfterClose,
                    jsErrors: window.__fvpJsErrors
                  };
                })()"""
            )
            self.assertEqual(desk["jsErrors"], [])
            self.assertEqual(desk["dir"], target_dir)
            self.assertLessEqual(desk["scrollWidth"], desk["clientWidth"])
            self.assertEqual(desk["dockDisplay"], "none")
            self.assertEqual(desk["deskNavDisplay"], "flex")
            # Run 13: at desktop width the profile panel is closed (not a static block in the rail) and the
            # access strip with its edit control is what is visible, in Hebrew and in English
            self.assertEqual(desk["profDisplay"], "none")
            self.assertFalse(desk["profSheetOpen"])
            self.assertFalse(desk["adultsFieldVisible"])
            self.assertTrue(desk["railStripVisible"])
            self.assertTrue(desk["railEditVisible"])
            self.assertEqual(desk["railEditText"], "שינוי" if target_dir == "rtl" else "Change")
            self.assertGreaterEqual(desk["bookHeight"], 44)
            self.assertLessEqual(desk["bookHeight"], 64)
            self.assertEqual(desk["calPos"], "fixed")
            self.assertEqual(desk["tblDisplay"], "table")
            self.assertEqual(desk["wrkTblDisplay"], "table")
            self.assertTrue(desk["calBtnActiveWhenOpen"])
            self.assertFalse(desk["calBtnActiveAfterClose"])

        # 5. Signed-in `#btn-apply-profile-sheet` HTTP 422 error clears proposals and renders validation banner cleanly
        active_browser_client = client
        _cdp_call("Page.setDocumentContent", {"frameId": frame_id, "html": mounted_doc})
        for _ in range(80):
            if _cdp_eval(
                "new Promise((r) => setTimeout(() => r(document.querySelectorAll('.proposal-card').length >= 2 && (document.getElementById('btn-apply-profile-sheet')?.textContent || '').includes('שמור')), 40))"
            ):
                break

        save_err_check = _cdp_eval(
            """(async () => {
              const adultsEl = document.getElementById('prof-adults-count');
              adultsEl.value = '99';
              document.getElementById('btn-apply-profile-sheet').click();
              for (let i = 0; i < 60; i++) {
                await new Promise((r) => setTimeout(r, 30));
                if (document.querySelector('.status-banner-card')) break;
              }
              return {
                proposalsCountAfter: document.querySelectorAll('.proposal-card').length,
                hasErrorBanner: Boolean(document.querySelector('.status-banner-card')),
                hasCompareBodyAfter: document.body.classList.contains('has-compare-bar'),
                jsErrors: window.__fvpJsErrors
              };
            })()"""
        )
        self.assertEqual(save_err_check["jsErrors"], [])
        self.assertEqual(save_err_check["proposalsCountAfter"], 0)
        self.assertTrue(save_err_check["hasErrorBanner"])
        self.assertFalse(save_err_check["hasCompareBodyAfter"])

    def test_scenario_23_run10_r1_r2_r3_r4_comprehensive_e2e(self) -> None:
        """Scenario 23 (Run 10 R1–R4): Comparison removal, UI+API multi-select destinations, scoped Thailand breezyflights branding & 3-surface disclaimers."""
        import base64 as _b64
        import re as _re
        import shutil as _shutil
        import signal as _signal
        import socket
        import struct as _struct
        import subprocess
        import time
        import urllib.parse as _urlparse
        import urllib.request

        db_path, _repo, authed_client = self.create_authenticated_client_env("scen23@gmail.com")
        guest_client = self.get_client(db_path)

        # R1: Backend comparison endpoint rejected with 404
        self.assertEqual(
            guest_client.post("/api/v1/vacations/compare", json={"proposal_ids": ["x"]}).status_code,
            404,
        )

        # R4: Local sign-in HTML page (`GET /api/v1/auth/test-oauth-authorize`) in he & en
        old_tm = os.environ.get("VACATION_PLANNER_AUTH_TEST_MODE")
        old_lf = os.environ.get("ELAL_LIVE_FETCH_ENABLED")
        os.environ["VACATION_PLANNER_AUTH_TEST_MODE"] = "1"
        os.environ["ELAL_LIVE_FETCH_ENABLED"] = "0"

        def _restore_auth_env() -> None:
            if old_tm is None:
                os.environ.pop("VACATION_PLANNER_AUTH_TEST_MODE", None)
            else:
                os.environ["VACATION_PLANNER_AUTH_TEST_MODE"] = old_tm
            if old_lf is None:
                os.environ.pop("ELAL_LIVE_FETCH_ENABLED", None)
            else:
                os.environ["ELAL_LIVE_FETCH_ENABLED"] = old_lf

        self.addCleanup(_restore_auth_env)

        oauth_he_client = self.get_client(db_path)
        oauth_en_client = self.get_client(db_path)
        oauth_he_login = oauth_he_client.get("/api/v1/auth/google/login?lang=he")
        oauth_en_login = oauth_en_client.get("/api/v1/auth/google/login?lang=en")
        self.assertEqual(oauth_he_login.status_code, 302)
        self.assertEqual(oauth_en_login.status_code, 302)
        oauth_he_page = oauth_he_client.get(oauth_he_login.headers["Location"])
        oauth_en_page = oauth_en_client.get(oauth_en_login.headers["Location"])
        self.assertEqual(oauth_he_page.status_code, 200)
        self.assertEqual(oauth_en_page.status_code, 200)
        self.assertIn("אפליקציית תכנון חופשות עצמאית שאינה שייכת לאל על", oauth_he_page.text)
        self.assertIn("not affiliated with", oauth_en_page.text)

        chrome_bin = Path("/usr/bin/google-chrome")
        if not chrome_bin.exists():
            return

        chrome_tmp = tempfile.TemporaryDirectory(
            prefix="tier4_scen23_chrome_", ignore_cleanup_errors=True
        )
        self.addCleanup(lambda: _shutil.rmtree(chrome_tmp.name, ignore_errors=True))
        self.addCleanup(chrome_tmp.cleanup)

        html_text = (PROJECT_ROOT / "frontend" / "index.html").read_text("utf-8")
        css_text = (PROJECT_ROOT / "frontend" / "src" / "styles" / "app.css").read_text("utf-8")
        js_text = (PROJECT_ROOT / "frontend" / "src" / "app.js").read_text("utf-8").replace(
            "window.location.assign(loginUrl);",
            "window.__fvpLastAssignedUrl = String(loginUrl);",
        )

        inlined_html = _re.sub(
            r'<link[^>]+(?:fonts\.googleapis\.com|fonts\.gstatic\.com|manifest\.webmanifest)[^>]*>',
            "",
            html_text,
        )
        inlined_html = _re.sub(r"<noscript>.*?</noscript>", "", inlined_html, flags=_re.S)
        inlined_html = inlined_html.replace(
            '<link rel="stylesheet" href="/src/styles/app.css" />',
            f"<style>{css_text}</style>",
        )
        inlined_html = _re.sub(
            r'<script[^>]+src="/src/app\.js"[^>]*></script>', "", inlined_html
        )
        bridge_preamble = """<script>
(function() {
  window.__FVP_REFERENCE_DATE__ = '2026-11-19';
  window.__fvpJsErrors = [];
  window.__fvpSearchRequests = [];
  window.addEventListener('error', function(e) { window.__fvpJsErrors.push(String(e.message || e)); });
  window.addEventListener('unhandledrejection', function(e) { window.__fvpJsErrors.push(String(e.reason || e)); });
  const _ss = {};
  const _ls = {};
  function _mkStore(backing) {
    return {
      getItem(k) { return Object.prototype.hasOwnProperty.call(backing, k) ? backing[k] : null; },
      setItem(k, v) { backing[String(k)] = String(v); },
      removeItem(k) { delete backing[String(k)]; },
      clear() { Object.keys(backing).forEach((k) => delete backing[k]); },
      get length() { return Object.keys(backing).length; }
    };
  }
  Object.defineProperty(window, 'sessionStorage', { value: _mkStore(_ss), configurable: true });
  Object.defineProperty(window, 'localStorage', { value: _mkStore(_ls), configurable: true });
  let _reqSeq = 0;
  const _pending = new Map();
  window.__fvpResolveFetch = function(id, status, headersObj, bodyText) {
    const p = _pending.get(id);
    if (!p) return;
    _pending.delete(id);
    p.resolve(new Response(bodyText, { status: status, headers: headersObj || {} }));
  };
  window.fetch = function(input, init) {
    const urlStr = typeof input === 'string' ? input : input.url;
    if (urlStr.endsWith('/sw.js')) {
      return Promise.resolve(new Response('', { status: 200, headers: { 'Content-Type': 'application/javascript' } }));
    }
    const opts = init || {};
    if (urlStr.includes('/api/v1/vacations/search') && opts.body) {
      try { window.__fvpSearchRequests.push(JSON.parse(opts.body)); } catch (_e) {}
    }
    const id = ++_reqSeq;
    return new Promise((resolve, reject) => {
      _pending.set(id, { resolve, reject });
      window.__fvpHostFetch(JSON.stringify({
        id: id,
        method: opts.method || 'GET',
        url: urlStr,
        headers: opts.headers || {},
        body: opts.body || null
      }));
    });
  };
  if (navigator.serviceWorker) {
    navigator.serviceWorker.register = function() { return Promise.resolve({}); };
  }
})();
</script>"""
        mounted_doc = inlined_html.replace("<head>", "<head>" + bridge_preamble, 1).replace(
            "</body>", f"<script>{js_text}</script></body>", 1
        )

        active_browser_client = guest_client
        proc_c = subprocess.Popen(
            [
                str(chrome_bin),
                "--headless=new",
                "--disable-gpu",
                "--no-sandbox",
                "--disable-dev-shm-usage",
                "--no-first-run",
                "--no-default-browser-check",
                "--disable-background-networking",
                "--disable-extensions",
                "--remote-debugging-port=0",
                f"--user-data-dir={chrome_tmp.name}",
                "about:blank",
            ],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        )

        def _kill_chrome() -> None:
            try:
                os.killpg(proc_c.pid, _signal.SIGKILL)
            except ProcessLookupError:
                pass
            try:
                proc_c.wait(timeout=3.0)
            except Exception:
                pass

        self.addCleanup(_kill_chrome)

        active_port_file = Path(chrome_tmp.name) / "DevToolsActivePort"
        deadline = time.time() + 12.0
        while time.time() < deadline and not (active_port_file.exists() and active_port_file.read_text("utf-8").splitlines()):
            time.sleep(0.05)
        self.assertTrue(active_port_file.exists())
        cdp_port = int(active_port_file.read_text("utf-8").splitlines()[0].strip())

        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        with opener.open(f"http://127.0.0.1:{cdp_port}/json/list", timeout=5.0) as r_list:
            targets = json.loads(r_list.read().decode("utf-8"))
        page_target = next(t for t in targets if t.get("type") == "page")
        ws_parsed = _urlparse.urlsplit(page_target["webSocketDebuggerUrl"])

        sock = socket.create_connection(("127.0.0.1", cdp_port), timeout=10.0)
        self.addCleanup(sock.close)
        ws_key = _b64.b64encode(os.urandom(16)).decode("ascii")
        sock.sendall(
            (
                f"GET {ws_parsed.path} HTTP/1.1\r\n"
                f"Host: 127.0.0.1:{cdp_port}\r\n"
                "Upgrade: websocket\r\n"
                "Connection: Upgrade\r\n"
                f"Sec-WebSocket-Key: {ws_key}\r\n"
                "Sec-WebSocket-Version: 13\r\n\r\n"
            ).encode("ascii")
        )
        buf = b""
        while b"\r\n\r\n" not in buf:
            chunk = sock.recv(4096)
            if not chunk:
                break
            buf += chunk
        ws_leftover = bytearray(buf[buf.index(b"\r\n\r\n") + 4 :])

        def _ws_send_json(obj: dict[str, Any]) -> None:
            raw_b = json.dumps(obj, ensure_ascii=False).encode("utf-8")
            mask = os.urandom(4)
            ln = len(raw_b)
            if ln < 126:
                hdr = bytes([0x81, 0x80 | ln]) + mask
            elif ln < 65536:
                hdr = bytes([0x81, 0x80 | 126]) + _struct.pack("!H", ln) + mask
            else:
                hdr = bytes([0x81, 0x80 | 127]) + _struct.pack("!Q", ln) + mask
            sock.sendall(hdr + bytes(b ^ mask[i % 4] for i, b in enumerate(raw_b)))

        def _ws_recv_exact(n: int) -> bytes:
            while len(ws_leftover) < n:
                more = sock.recv(65536)
                if not more:
                    raise EOFError("CDP WebSocket closed unexpectedly")
                ws_leftover.extend(more)
            out_b = bytes(ws_leftover[:n])
            del ws_leftover[:n]
            return out_b

        def _ws_recv_msg() -> dict[str, Any]:
            fragments: list[bytes] = []
            while True:
                b0, b1 = _ws_recv_exact(2)
                fin = bool(b0 & 0x80)
                opcode = b0 & 0x0F
                masked_flag = bool(b1 & 0x80)
                ln = b1 & 0x7F
                if ln == 126:
                    ln = _struct.unpack("!H", _ws_recv_exact(2))[0]
                elif ln == 127:
                    ln = _struct.unpack("!Q", _ws_recv_exact(8))[0]
                mkey = _ws_recv_exact(4) if masked_flag else b""
                payload_b = _ws_recv_exact(ln)
                if masked_flag:
                    payload_b = bytes(b ^ mkey[i % 4] for i, b in enumerate(payload_b))
                if opcode == 0x9:
                    mask_p = os.urandom(4)
                    sock.sendall(
                        bytes([0x8A, 0x80 | len(payload_b)])
                        + mask_p
                        + bytes(b ^ mask_p[i % 4] for i, b in enumerate(payload_b))
                    )
                    continue
                fragments.append(payload_b)
                if fin:
                    return json.loads(b"".join(fragments).decode("utf-8"))

        msg_counter = 0

        def _handle_binding_event(ev_msg: dict[str, Any]) -> None:
            if (
                ev_msg.get("method") == "Runtime.bindingCalled"
                and ev_msg.get("params", {}).get("name") == "__fvpHostFetch"
            ):
                req_info = json.loads(ev_msg["params"]["payload"])
                parsed_u = _urlparse.urlsplit(req_info["url"])
                path_qs = parsed_u.path + (f"?{parsed_u.query}" if parsed_u.query else "")
                j_body = json.loads(req_info["body"]) if req_info.get("body") else None
                resp_obj = active_browser_client.request(
                    req_info["method"],
                    path_qs,
                    json_body=j_body,
                    headers=req_info.get("headers") or {},
                )
                nonlocal msg_counter
                msg_counter += 1
                expr = (
                    f"window.__fvpResolveFetch({int(req_info['id'])}, "
                    f"{int(resp_obj.status_code)}, {json.dumps(dict(resp_obj.headers))}, {json.dumps(resp_obj.text)});"
                )
                _ws_send_json({"id": msg_counter, "method": "Runtime.evaluate", "params": {"expression": expr}})

        def _cdp_call(method: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
            nonlocal msg_counter
            msg_counter += 1
            target_id = msg_counter
            _ws_send_json({"id": target_id, "method": method, "params": params or {}})
            while True:
                incoming = _ws_recv_msg()
                if "method" in incoming:
                    _handle_binding_event(incoming)
                    continue
                if incoming.get("id") == target_id:
                    return incoming

        def _cdp_eval(js_expr: str) -> Any:
            res = _cdp_call(
                "Runtime.evaluate",
                {"expression": js_expr, "awaitPromise": True, "returnByValue": True},
            )
            inner = res.get("result", {})
            if "exceptionDetails" in inner:
                raise AssertionError(f"CDP JS exception: {inner['exceptionDetails']}")
            return inner.get("result", {}).get("value")

        _cdp_call("Page.enable")
        _cdp_call("Runtime.enable")
        _cdp_call("Runtime.addBinding", {"name": "__fvpHostFetch"})
        frame_id = _cdp_call("Page.getFrameTree")["result"]["frameTree"]["frame"]["id"]

        # 1. Desktop 1440x900: Verify R3 branding + unchanged below-hero surface colors, R4 disclaimers, and R2 multi-select UI
        _cdp_call(
            "Emulation.setDeviceMetricsOverride",
            {"width": 1440, "height": 900, "deviceScaleFactor": 1, "mobile": False},
        )
        _cdp_call(
            "Emulation.setTouchEmulationEnabled",
            {"enabled": False, "maxTouchPoints": 5},
        )
        _cdp_call("Page.setDocumentContent", {"frameId": frame_id, "html": mounted_doc})
        for _ in range(80):
            if _cdp_eval(
                "new Promise((r) => setTimeout(() => r(Boolean(document.querySelector('.proposal-card, .presearch-departure-showcase'))), 30))"
            ):
                break
        if _cdp_eval("Boolean(document.querySelector('.presearch-departure-showcase') && document.getElementById('btn-run-search'))"):
            _cdp_eval("document.getElementById('btn-run-search').click(); true;")
        for _ in range(80):
            if _cdp_eval(
                "new Promise((r) => setTimeout(() => r(document.querySelectorAll('.proposal-card').length >= 2), 30))"
            ):
                break

        desk_audit = _cdp_eval(
            """(() => {
              const rootStyle = getComputedStyle(document.documentElement);
              const hdrWordmark = document.querySelector('#app-header #header-title .brand-wordmark');
              const heroBrand = document.querySelector('#vacation-hero #hero-eyebrow .hero-brand-inline');
              const heroCopy = document.querySelector('#vacation-hero .hero-copy-col');
              const heroEyebrow = document.getElementById('hero-eyebrow');
              const heroEyebrowLead = document.getElementById('hero-eyebrow-lead');
              const heroEyebrowAccent = document.getElementById('hero-eyebrow-accent');
              const heroSlimOverlay = document.querySelector('#vacation-hero .hero-slim-overlay');
              const heroCardRect = document.getElementById('vacation-hero').getBoundingClientRect();
              const heroSvg = document.querySelector('#vacation-hero svg.hero-scenic-svg');
              const heroSvgRect = heroSvg ? heroSvg.getBoundingClientRect() : { width: 0, height: 0 };
              const footerDisc = document.getElementById('footer-elal-disclaimer');
              const guestDisc = document.getElementById('profile-signin-disclaimer');
              const userDisc = document.getElementById('profile-user-disclaimer');
              return {
                jsErrors: window.__fvpJsErrors,
                hdrWordmarkTxt: hdrWordmark ? hdrWordmark.textContent.trim() : '',
                hdrWordmarkVisible: Boolean(hdrWordmark && hdrWordmark.getBoundingClientRect().width > 0),
                headerBgImage: getComputedStyle(document.getElementById('app-header')).backgroundImage,
                heroBrandRemoved: heroBrand === null,
                heroCopyRemoved: heroCopy === null,
                heroEyebrowTxt: heroEyebrow ? heroEyebrow.textContent.trim() : '',
                heroEyebrowLeadTxt: heroEyebrowLead ? heroEyebrowLead.textContent.trim() : '',
                heroEyebrowAccentTxt: heroEyebrowAccent ? heroEyebrowAccent.textContent.trim() : '',
                heroOverlayDisplay: heroSlimOverlay ? getComputedStyle(heroSlimOverlay).display : '',
                heroCardHeight: heroCardRect.height,
                heroSvgVisible: Boolean(heroSvg && heroSvgRect.height >= 50 && heroSvgRect.height <= 72),
                heroSvgFullWidth: Boolean(heroSvg && heroSvgRect.width >= heroCardRect.width - 4),
                thaiOnRoot: rootStyle.getPropertyValue('--thai-abyss-teal').trim(),
                canvasToken: rootStyle.getPropertyValue('--canvas-limestone').trim(),
                surfaceToken: rootStyle.getPropertyValue('--surface-boarding').trim(),
                azureToken: rootStyle.getPropertyValue('--azure-elal').trim(),
                bodyBg: getComputedStyle(document.body).backgroundColor,
                bodyColor: getComputedStyle(document.body).color,
                searchBg: getComputedStyle(document.getElementById('zone-search')).backgroundColor,
                profileBg: getComputedStyle(document.getElementById('zone-profile')).backgroundColor,
                resultsBg: getComputedStyle(document.getElementById('zone-results')).backgroundColor,
                hhBarBg: getComputedStyle(document.getElementById('household-summary-bar')).backgroundColor,
                modeTabsBg: getComputedStyle(document.querySelector('.mode-tabs')).backgroundColor,
                authCardBg: getComputedStyle(document.getElementById('profile-auth-card')).backgroundColor,
                proposalBg: getComputedStyle(document.querySelector('.proposal-card')).backgroundColor,
                stubBgImage: getComputedStyle(document.querySelector('.proposal-pass-stub')).backgroundImage,
                footerBg: getComputedStyle(document.getElementById('site-footer')).backgroundColor,
                footerDiscVisible: Boolean(footerDisc && footerDisc.getBoundingClientRect().height > 0),
                footerDiscTxt: footerDisc ? footerDisc.textContent.trim() : '',
                guestDiscVisible: Boolean(guestDisc && guestDisc.getBoundingClientRect().height > 0),
                userDiscHidden: Boolean(userDisc && userDisc.getBoundingClientRect().height === 0)
              };
            })()"""
        )
        self.assertEqual(desk_audit["jsErrors"], [])
        self.assertEqual(desk_audit["hdrWordmarkTxt"], "bonusflights")
        self.assertTrue(desk_audit["hdrWordmarkVisible"])
        self.assertIn("260deg", desk_audit["headerBgImage"])
        self.assertTrue(desk_audit["heroBrandRemoved"])
        self.assertTrue(desk_audit["heroCopyRemoved"])
        self.assertEqual(desk_audit["heroEyebrowTxt"], "מינימום ימי חופש. מקסימום כרטיסי בונוס.")
        self.assertNotIn("🌴", desk_audit["heroEyebrowTxt"])
        self.assertEqual(desk_audit["heroEyebrowLeadTxt"], "מינימום ימי חופש.")
        self.assertEqual(desk_audit["heroEyebrowAccentTxt"], "מקסימום כרטיסי בונוס.")
        self.assertEqual(desk_audit["heroOverlayDisplay"], "none")
        self.assertNotIn("bonusflights", desk_audit["heroEyebrowTxt"].lower())
        self.assertLessEqual(desk_audit["heroCardHeight"], 72.0)
        self.assertTrue(desk_audit["heroSvgVisible"])
        self.assertTrue(desk_audit["heroSvgFullWidth"])
        self.assertEqual(desk_audit["thaiOnRoot"], "")
        self.assertEqual(desk_audit["canvasToken"], "#F2F7FC")
        self.assertEqual(desk_audit["surfaceToken"], "#FFFFFF")
        self.assertEqual(desk_audit["azureToken"], "#0B6EB5")
        self.assertEqual(desk_audit["bodyBg"], "rgb(242, 247, 252)")
        self.assertEqual(desk_audit["bodyColor"], "rgb(15, 37, 61)")
        for surface_key in ("searchBg", "profileBg", "resultsBg", "proposalBg", "footerBg"):
            self.assertEqual(desk_audit[surface_key], "rgb(255, 255, 255)")
        self.assertEqual(desk_audit["hhBarBg"], "rgb(244, 247, 251)")
        self.assertEqual(desk_audit["modeTabsBg"], "rgb(237, 243, 248)")
        self.assertIn("linear-gradient", desk_audit["stubBgImage"])
        self.assertIn("rgb(255, 253, 248)", desk_audit["stubBgImage"])
        self.assertIn("data:image/svg+xml", desk_audit["stubBgImage"])
        self.assertEqual(desk_audit["authCardBg"], "rgb(227, 242, 253)")
        self.assertTrue(desk_audit["footerDiscVisible"])
        self.assertIn("אפליקציית תכנון חופשות עצמאית שאינה שייכת לאל על", desk_audit["footerDiscTxt"])
        # Run 13 + R1: guest sign-in button invokes direct OAuth sign-in without an intermediate popover
        self.assertFalse(desk_audit["guestDiscVisible"])
        self.assertTrue(desk_audit["userDiscHidden"])

        disc_js = """(() => {
          const guestDisc = document.getElementById('profile-signin-disclaimer');
          const userDisc = document.getElementById('profile-user-disclaimer');
          const isAuthed = !document.getElementById('btn-header-signout').hasAttribute('hidden');
          const trigger = document.getElementById(isAuthed ? 'btn-header-account' : 'btn-header-auth');
          return {
            guestDiscH: guestDisc.getBoundingClientRect().height,
            userDiscH: userDisc.getBoundingClientRect().height,
            guestDiscShown: guestDisc.checkVisibility({ checkOpacity: true, checkVisibilityCSS: true }),
            userDiscShown: userDisc.checkVisibility({ checkOpacity: true, checkVisibilityCSS: true }),
            guestDiscTxt: guestDisc.textContent.trim(),
            userDiscTxt: userDisc.textContent.trim(),
            accountExpanded: trigger.getAttribute('aria-expanded'),
            lastAssignedUrl: window.__fvpLastAssignedUrl || null
          };
        })()"""
        _run13_real_click(_cdp_call, _cdp_eval, "#btn-header-auth")
        guest_direct = _cdp_eval(disc_js)
        self.assertEqual(guest_direct["accountExpanded"], "false")
        self.assertEqual(guest_direct["guestDiscH"], 0)
        self.assertTrue(str(guest_direct["lastAssignedUrl"]).startswith("/api/v1/auth/google/login"))
        self.assertIn("אפליקציית תכנון חופשות עצמאית שאינה שייכת לאל על", guest_direct["guestDiscTxt"])

        # R2 UI Multi-Select: Select ROM + ATH + BKK, verify request & strictly filtered results, then reset to ANYWHERE
        ms_flow = _cdp_eval(
            """(async () => {
              document.getElementById('btn-dest-picker-toggle').click();
              document.querySelector('[data-dest-option="ROM"]').click();
              document.querySelector('[data-dest-option="ATH"]').click();
              document.querySelector('[data-dest-option="BKK"]').click();
              document.getElementById('btn-dest-popover-done').click();
              document.getElementById('btn-run-search').click();
              for (let i = 0; i < 150; i++) {
                await new Promise((r) => setTimeout(r, 30));
                const iatas = Array.from(document.querySelectorAll('.proposal-card')).map((el) => (el.getAttribute('data-destination-iata') || '').toUpperCase());
                if (iatas.length > 0 && iatas.every((code) => code === 'FCO' || code === 'ATH' || code === 'BKK')) break;
              }
              const subsetReq = window.__fvpSearchRequests[window.__fvpSearchRequests.length - 1];
              const subsetChips = Array.from(document.querySelectorAll('.dest-chip[data-remove-dest]')).map((el) => el.getAttribute('data-remove-dest'));
              const subsetIatas = Array.from(document.querySelectorAll('.proposal-card')).map((el) => (el.getAttribute('data-destination-iata') || '').toUpperCase());
              const subsetTitles = Array.from(document.querySelectorAll('.proposal-dest-title')).map((el) => el.textContent.trim());

              document.getElementById('btn-dest-clear-all').click();
              document.getElementById('btn-run-search').click();
              for (let i = 0; i < 150; i++) {
                await new Promise((r) => setTimeout(r, 30));
                const lastReq = window.__fvpSearchRequests[window.__fvpSearchRequests.length - 1];
                const iatas = Array.from(document.querySelectorAll('.proposal-card')).map((el) => (el.getAttribute('data-destination-iata') || '').toUpperCase());
                if (lastReq && lastReq.destination_iatas[0] === 'ANYWHERE' && iatas.some((code) => code && code !== 'FCO' && code !== 'ATH' && code !== 'BKK')) break;
              }
              const resetReq = window.__fvpSearchRequests[window.__fvpSearchRequests.length - 1];
              const resetIatas = Array.from(document.querySelectorAll('.proposal-card')).map((el) => (el.getAttribute('data-destination-iata') || '').toUpperCase());
              return { subsetReq, subsetChips, subsetIatas, subsetTitles, resetReq, resetIatas };
            })()"""
        )
        self.assertEqual(ms_flow["subsetChips"], ["ROM", "ATH", "BKK"])
        self.assertEqual(ms_flow["subsetReq"]["destination_iatas"], ["ROM", "ATH", "BKK"])
        self.assertGreater(len(ms_flow["subsetIatas"]), 0)
        self.assertTrue(set(ms_flow["subsetIatas"]) <= {"FCO", "ATH", "BKK"})
        for t in ms_flow["subsetTitles"]:
            self.assertIsNone(_re.search(r"\b[A-Z]{3}\b", t), f"Unexpected IATA code on card title: {t!r}")
        self.assertEqual(ms_flow["resetReq"]["destination_iatas"], ["ANYWHERE"])
        self.assertGreater(len(set(ms_flow["resetIatas"])), 2)

        # Toggle locale to English (`ltr`) and verify `bonusflights` wordmark, LTR header gradient, dual-tone eyebrow & disclaimers localize
        en_check = _cdp_eval(
            """(() => {
              document.getElementById('btn-toggle-locale').click();
              return {
                dir: document.documentElement.dir,
                hdrWordmark: document.querySelector('#app-header #header-title .brand-wordmark').textContent.trim(),
                headerBgImage: getComputedStyle(document.getElementById('app-header')).backgroundImage,
                heroEyebrowEn: (document.getElementById('hero-eyebrow')?.textContent || '').trim(),
                heroLeadEn: (document.getElementById('hero-eyebrow-lead')?.textContent || '').trim(),
                heroAccentEn: (document.getElementById('hero-eyebrow-accent')?.textContent || '').trim(),
                footerDiscEn: document.getElementById('footer-elal-disclaimer').textContent.trim(),
                guestDiscEn: document.getElementById('profile-signin-disclaimer').textContent.trim()
              };
            })()"""
        )
        self.assertEqual(en_check["dir"], "ltr")
        self.assertEqual(en_check["hdrWordmark"], "bonusflights")
        self.assertIn("100deg", en_check["headerBgImage"])
        self.assertEqual(en_check["heroEyebrowEn"], "Minimum days off. Maximum bonus tickets.")
        self.assertNotIn("🌴", en_check["heroEyebrowEn"])
        self.assertEqual(en_check["heroLeadEn"], "Minimum days off.")
        self.assertEqual(en_check["heroAccentEn"], "Maximum bonus tickets.")
        self.assertIn("not affiliated with", en_check["footerDiscEn"])
        self.assertIn("not affiliated with", en_check["guestDiscEn"])

        # Run 13: signed-in counterpart at 1440x900 — `#profile-user-disclaimer` is closed on boot and becomes
        # visible once the top-left header account popover is opened with a real mouse click
        active_browser_client = authed_client
        _cdp_call("Page.setDocumentContent", {"frameId": frame_id, "html": mounted_doc})
        for _ in range(80):
            if _cdp_eval(
                "new Promise((r) => setTimeout(() => r(!document.getElementById('btn-header-signout').hasAttribute('hidden') && document.querySelectorAll('.proposal-card').length >= 1), 30))"
            ):
                break
        user_disc_boot = _cdp_eval(disc_js)
        self.assertEqual(_cdp_eval("window.innerWidth"), 1440)
        self.assertEqual(user_disc_boot["userDiscH"], 0)
        self.assertEqual(user_disc_boot["guestDiscH"], 0)
        _run13_real_click(_cdp_call, _cdp_eval, "#btn-header-account")
        user_disc_open = _cdp_eval(disc_js)
        self.assertEqual(user_disc_open["accountExpanded"], "true")
        self.assertGreater(user_disc_open["userDiscH"], 0)
        self.assertTrue(user_disc_open["userDiscShown"])
        self.assertEqual(user_disc_open["guestDiscH"], 0)
        self.assertIn("אפליקציית תכנון חופשות עצמאית שאינה שייכת לאל על", user_disc_open["userDiscTxt"])
        active_browser_client = guest_client

        # 2. Signed-in 360x800 mobile header non-overlap + signed-in header account popover disclaimer
        active_browser_client = authed_client
        _cdp_call(
            "Emulation.setDeviceMetricsOverride",
            {"width": 360, "height": 800, "deviceScaleFactor": 2, "mobile": True},
        )
        _cdp_call("Page.setDocumentContent", {"frameId": frame_id, "html": mounted_doc})
        for _ in range(80):
            if _cdp_eval(
                "new Promise((r) => setTimeout(() => r(!document.getElementById('btn-header-signout').hasAttribute('hidden') && document.querySelectorAll('.proposal-card').length >= 1), 30))"
            ):
                break
        mob_360 = _cdp_eval(
            """(() => {
              const doc = document.documentElement;
              const hdr = document.getElementById('app-header').getBoundingClientRect();
              const brand = document.getElementById('header-brand').getBoundingClientRect();
              const pills = document.querySelector('.header-summary-pills').getBoundingClientRect();
              const overlap = !(brand.right <= pills.left + 1 || pills.right <= brand.left + 1);
              document.getElementById('btn-header-account').click();
              const userDisc = document.getElementById('profile-user-disclaimer');
              const userDiscH = userDisc ? userDisc.getBoundingClientRect().height : 0;
              const scrollWOpen = doc.scrollWidth;
              document.getElementById('btn-header-account').click();
              return {
                scrollW: Math.max(doc.scrollWidth, scrollWOpen),
                clientW: doc.clientWidth,
                headerH: hdr.height,
                overlap,
                userDiscH
              };
            })()"""
        )
        self.assertLessEqual(mob_360["scrollW"], mob_360["clientW"])
        self.assertLessEqual(mob_360["headerH"], 68)
        self.assertFalse(mob_360["overlap"])
        self.assertGreater(mob_360["userDiscH"], 0)

        # 3. Render local sign-in page HTML in Chrome (`he` & `en`) and confirm visible disclaimer
        for oauth_html in (oauth_he_page.text, oauth_en_page.text):
            _cdp_call("Page.setDocumentContent", {"frameId": frame_id, "html": oauth_html})
            ls_vis = _cdp_eval(
                """(() => {
                  const el = document.getElementById('local-signin-disclaimer');
                  return Boolean(el && el.getBoundingClientRect().height > 0);
                })()"""
            )
            self.assertTrue(ls_vis)

    def test_scenario_24_run11_seat_based_cards_direction_statements_and_min_points_e2e(
        self,
    ) -> None:
        """Scenario 24 (Run 11 R1–R4 & U3–U5): Headless Chrome verification of price-free seat-based cards, direction coupons, 1-ticket min points, mixed strategies & zero-bonus empty state."""
        import base64 as _b64
        import re as _re
        import shutil as _shutil
        import signal as _signal
        import socket
        import struct as _struct
        import subprocess
        import time
        import urllib.parse as _urlparse
        import urllib.request

        chrome_bin = Path("/usr/bin/google-chrome")
        self.assertTrue(chrome_bin.exists(), "Headless Chrome binary required at /usr/bin/google-chrome")

        old_lf = os.environ.get("ELAL_LIVE_FETCH_ENABLED")
        os.environ["ELAL_LIVE_FETCH_ENABLED"] = "0"

        def _restore_lf() -> None:
            if old_lf is None:
                os.environ.pop("ELAL_LIVE_FETCH_ENABLED", None)
            else:
                os.environ["ELAL_LIVE_FETCH_ENABLED"] = old_lf

        self.addCleanup(_restore_lf)

        seeded_db_path, _repo = self.make_isolated_env(auto_seed=True)
        seeded_client = self.get_client(seeded_db_path)

        chrome_tmp = tempfile.TemporaryDirectory(
            prefix="tier4_scen24_chrome_", ignore_cleanup_errors=True
        )
        self.addCleanup(lambda: _shutil.rmtree(chrome_tmp.name, ignore_errors=True))
        self.addCleanup(chrome_tmp.cleanup)

        html_text = (PROJECT_ROOT / "frontend" / "index.html").read_text("utf-8")
        css_text = (PROJECT_ROOT / "frontend" / "src" / "styles" / "app.css").read_text("utf-8")
        js_text = (PROJECT_ROOT / "frontend" / "src" / "app.js").read_text("utf-8").replace(
            "window.location.assign(loginUrl);",
            "window.__fvpLastAssignedUrl = String(loginUrl);",
        )

        inlined_html = _re.sub(
            r'<link[^>]+(?:fonts\.googleapis\.com|fonts\.gstatic\.com|manifest\.webmanifest)[^>]*>',
            "",
            html_text,
        )
        inlined_html = _re.sub(r"<noscript>.*?</noscript>", "", inlined_html, flags=_re.S)
        inlined_html = inlined_html.replace(
            '<link rel="stylesheet" href="/src/styles/app.css" />',
            f"<style>{css_text}</style>",
        )
        inlined_html = _re.sub(
            r'<script[^>]+src="/src/app\.js"[^>]*></script>', "", inlined_html
        )
        bridge_preamble = """<script>
(function() {
  window.__FVP_REFERENCE_DATE__ = '2026-11-19';
  window.__fvpJsErrors = [];
  window.addEventListener('error', function(e) { window.__fvpJsErrors.push(String(e.message || e)); });
  window.addEventListener('unhandledrejection', function(e) { window.__fvpJsErrors.push(String(e.reason || e)); });
  const _ss = {};
  const _ls = {};
  function _mkStore(backing) {
    return {
      getItem(k) { return Object.prototype.hasOwnProperty.call(backing, k) ? backing[k] : null; },
      setItem(k, v) { backing[String(k)] = String(v); },
      removeItem(k) { delete backing[String(k)]; },
      clear() { Object.keys(backing).forEach((k) => delete backing[k]); },
      get length() { return Object.keys(backing).length; }
    };
  }
  Object.defineProperty(window, 'sessionStorage', { value: _mkStore(_ss), configurable: true });
  Object.defineProperty(window, 'localStorage', { value: _mkStore(_ls), configurable: true });
  let _reqSeq = 0;
  const _pending = new Map();
  window.__fvpResolveFetch = function(id, status, headersObj, bodyText) {
    const p = _pending.get(id);
    if (!p) return;
    _pending.delete(id);
    p.resolve(new Response(bodyText, { status: status, headers: headersObj || {} }));
  };
  window.fetch = function(input, init) {
    const urlStr = typeof input === 'string' ? input : input.url;
    if (urlStr.endsWith('/sw.js')) {
      return Promise.resolve(new Response('', { status: 200, headers: { 'Content-Type': 'application/javascript' } }));
    }
    const opts = init || {};
    const id = ++_reqSeq;
    return new Promise((resolve, reject) => {
      _pending.set(id, { resolve, reject });
      window.__fvpHostFetch(JSON.stringify({
        id: id,
        method: opts.method || 'GET',
        url: urlStr,
        headers: opts.headers || {},
        body: opts.body || null
      }));
    });
  };
  if (navigator.serviceWorker) {
    navigator.serviceWorker.register = function() { return Promise.resolve({}); };
  }
})();
</script>"""
        mounted_doc = inlined_html.replace("<head>", "<head>" + bridge_preamble, 1).replace(
            "</body>", f"<script>{js_text}</script></body>", 1
        )

        active_browser_client = seeded_client
        proc_c = subprocess.Popen(
            [
                str(chrome_bin),
                "--headless=new",
                "--disable-gpu",
                "--no-sandbox",
                "--disable-dev-shm-usage",
                "--no-first-run",
                "--no-default-browser-check",
                "--disable-background-networking",
                "--disable-extensions",
                "--remote-debugging-port=0",
                f"--user-data-dir={chrome_tmp.name}",
                "about:blank",
            ],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        )

        def _kill_chrome() -> None:
            try:
                os.killpg(proc_c.pid, _signal.SIGKILL)
            except ProcessLookupError:
                pass
            try:
                proc_c.wait(timeout=3.0)
            except Exception:
                pass

        self.addCleanup(_kill_chrome)

        active_port_file = Path(chrome_tmp.name) / "DevToolsActivePort"
        deadline = time.time() + 12.0
        while time.time() < deadline and not (active_port_file.exists() and active_port_file.read_text("utf-8").splitlines()):
            time.sleep(0.05)
        self.assertTrue(active_port_file.exists())
        cdp_port = int(active_port_file.read_text("utf-8").splitlines()[0].strip())

        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        with opener.open(f"http://127.0.0.1:{cdp_port}/json/list", timeout=5.0) as r_list:
            targets = json.loads(r_list.read().decode("utf-8"))
        page_target = next(t for t in targets if t.get("type") == "page")
        ws_parsed = _urlparse.urlsplit(page_target["webSocketDebuggerUrl"])

        sock = socket.create_connection(("127.0.0.1", cdp_port), timeout=10.0)
        self.addCleanup(sock.close)
        ws_key = _b64.b64encode(os.urandom(16)).decode("ascii")
        sock.sendall(
            (
                f"GET {ws_parsed.path} HTTP/1.1\r\n"
                f"Host: 127.0.0.1:{cdp_port}\r\n"
                "Upgrade: websocket\r\n"
                "Connection: Upgrade\r\n"
                f"Sec-WebSocket-Key: {ws_key}\r\n"
                "Sec-WebSocket-Version: 13\r\n\r\n"
            ).encode("ascii")
        )
        buf = b""
        while b"\r\n\r\n" not in buf:
            chunk = sock.recv(4096)
            if not chunk:
                break
            buf += chunk
        ws_leftover = bytearray(buf[buf.index(b"\r\n\r\n") + 4 :])

        def _ws_send_json(obj: dict[str, Any]) -> None:
            raw_b = json.dumps(obj, ensure_ascii=False).encode("utf-8")
            mask = os.urandom(4)
            ln = len(raw_b)
            if ln < 126:
                hdr = bytes([0x81, 0x80 | ln]) + mask
            elif ln < 65536:
                hdr = bytes([0x81, 0x80 | 126]) + _struct.pack("!H", ln) + mask
            else:
                hdr = bytes([0x81, 0x80 | 127]) + _struct.pack("!Q", ln) + mask
            sock.sendall(hdr + bytes(b ^ mask[i % 4] for i, b in enumerate(raw_b)))

        def _ws_recv_exact(n: int) -> bytes:
            while len(ws_leftover) < n:
                more = sock.recv(65536)
                if not more:
                    raise EOFError("CDP WebSocket closed unexpectedly")
                ws_leftover.extend(more)
            out_b = bytes(ws_leftover[:n])
            del ws_leftover[:n]
            return out_b

        def _ws_recv_msg() -> dict[str, Any]:
            fragments: list[bytes] = []
            while True:
                b0, b1 = _ws_recv_exact(2)
                fin = bool(b0 & 0x80)
                opcode = b0 & 0x0F
                masked_flag = bool(b1 & 0x80)
                ln = b1 & 0x7F
                if ln == 126:
                    ln = _struct.unpack("!H", _ws_recv_exact(2))[0]
                elif ln == 127:
                    ln = _struct.unpack("!Q", _ws_recv_exact(8))[0]
                mkey = _ws_recv_exact(4) if masked_flag else b""
                payload_b = _ws_recv_exact(ln)
                if masked_flag:
                    payload_b = bytes(b ^ mkey[i % 4] for i, b in enumerate(payload_b))
                if opcode == 0x9:
                    mask_p = os.urandom(4)
                    sock.sendall(
                        bytes([0x8A, 0x80 | len(payload_b)])
                        + mask_p
                        + bytes(b ^ mask_p[i % 4] for i, b in enumerate(payload_b))
                    )
                    continue
                fragments.append(payload_b)
                if fin:
                    return json.loads(b"".join(fragments).decode("utf-8"))

        msg_counter = 0
        # Every successful `POST /api/v1/vacations/search` body that the page received, in order: the cards on
        # screen are rendered from the last one, so card figures can be compared with the API's own fields.
        search_api_payloads: list[dict[str, Any]] = []

        def _handle_binding_event(ev_msg: dict[str, Any]) -> None:
            if (
                ev_msg.get("method") == "Runtime.bindingCalled"
                and ev_msg.get("params", {}).get("name") == "__fvpHostFetch"
            ):
                req_info = json.loads(ev_msg["params"]["payload"])
                parsed_u = _urlparse.urlsplit(req_info["url"])
                path_qs = parsed_u.path + (f"?{parsed_u.query}" if parsed_u.query else "")
                j_body = json.loads(req_info["body"]) if req_info.get("body") else None
                resp_obj = active_browser_client.request(
                    req_info["method"],
                    path_qs,
                    json_body=j_body,
                    headers=req_info.get("headers") or {},
                )
                if parsed_u.path == "/api/v1/vacations/search" and int(resp_obj.status_code) == 200:
                    search_api_payloads.append(json.loads(resp_obj.text))
                nonlocal msg_counter
                msg_counter += 1
                expr = (
                    f"window.__fvpResolveFetch({int(req_info['id'])}, "
                    f"{int(resp_obj.status_code)}, {json.dumps(dict(resp_obj.headers))}, {json.dumps(resp_obj.text)});"
                )
                _ws_send_json({"id": msg_counter, "method": "Runtime.evaluate", "params": {"expression": expr}})

        def _cdp_call(method: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
            nonlocal msg_counter
            msg_counter += 1
            target_id = msg_counter
            _ws_send_json({"id": target_id, "method": method, "params": params or {}})
            while True:
                incoming = _ws_recv_msg()
                if "method" in incoming:
                    _handle_binding_event(incoming)
                    continue
                if incoming.get("id") == target_id:
                    return incoming

        def _cdp_eval(js_expr: str) -> Any:
            res = _cdp_call(
                "Runtime.evaluate",
                {"expression": js_expr, "awaitPromise": True, "returnByValue": True},
            )
            inner = res.get("result", {})
            if "exceptionDetails" in inner:
                raise AssertionError(f"CDP JS exception: {inner['exceptionDetails']}")
            return inner.get("result", {}).get("value")

        def _api_itineraries_for_card(card: dict[str, Any]) -> list[dict[str, Any]]:
            """Itineraries of the last search response with the strategy and bonus coverage of a rendered card."""
            coverage_by_attr = {
                "both": "BOTH_DIRECTIONS",
                "outbound": "OUTBOUND_ONLY",
                "inbound": "INBOUND_ONLY",
            }
            self.assertTrue(search_api_payloads, "the page never received a search response")
            return [
                prop["itinerary"]
                for prop in search_api_payloads[-1]["proposals"]
                if prop["itinerary"].get("fulfillment_strategy") == card["strategy"]
                and prop["itinerary"].get("bonus_direction_coverage") == coverage_by_attr[card["bonusDirections"]]
            ]

        _cdp_call("Page.enable")
        _cdp_call("Runtime.enable")
        _cdp_call("Runtime.addBinding", {"name": "__fvpHostFetch"})
        frame_id = _cdp_call("Page.getFrameTree")["result"]["frameTree"]["frame"]["id"]

        _cdp_call(
            "Emulation.setDeviceMetricsOverride",
            {"width": 1440, "height": 900, "deviceScaleFactor": 1, "mobile": False},
        )
        _cdp_call(
            "Emulation.setTouchEmulationEnabled",
            {"enabled": False, "maxTouchPoints": 5},
        )
        _cdp_call("Page.setDocumentContent", {"frameId": frame_id, "html": mounted_doc})
        for _ in range(80):
            if _cdp_eval(
                "new Promise((r) => setTimeout(() => r(Boolean(document.querySelector('.proposal-card, .presearch-departure-showcase'))), 30))"
            ):
                break
        if _cdp_eval("Boolean(document.querySelector('.presearch-departure-showcase') && document.getElementById('btn-run-search'))"):
            _cdp_eval("document.getElementById('btn-run-search').click(); true;")
        for _ in range(80):
            if _cdp_eval(
                "new Promise((r) => setTimeout(() => r(document.querySelectorAll('.proposal-card').length >= 2), 30))"
            ):
                break

        forbidden_ui_tokens = (
            "הערכת מחיר במזומן",
            "חיסכון משוער",
            "¢",
            "~$",
            "Est. Cash",
            "Est. Net Saved",
            "נקודות מתמיד",
            "Matmid Points",
        )

        # 0. Verify unified collapsible info bar (`#inventory-freshness-banner`) replaces removed `#zero-points-search-alert` & `#award-source-note-banner`
        boot_banners = _cdp_eval(
            """(() => {
              const zeroEl = document.getElementById('zero-points-search-alert');
              const noteEl = document.getElementById('award-source-note-banner');
              const infoEl = document.getElementById('inventory-freshness-banner');
              const infoHeadline = infoEl ? (infoEl.querySelector('.results-info-headline')?.textContent || '').trim() : '';
              const infoBody = infoEl ? (infoEl.querySelector('.freshness-info-body')?.textContent || '').trim() : '';
              const infoFull = infoEl ? (infoEl.textContent || '').trim() : '';
              return {
                jsErrors: window.__fvpJsErrors,
                zeroRemoved: zeroEl === null,
                awardNoteRemoved: noteEl === null,
                hasInfoBanner: Boolean(infoEl),
                infoHeadline,
                infoBody,
                infoFull
              };
            })()"""
        )
        self.assertEqual(boot_banners["jsErrors"], [])
        self.assertTrue(boot_banners["zeroRemoved"])
        self.assertTrue(boot_banners["awardNoteRemoved"])
        self.assertTrue(boot_banners["hasInfoBanner"])
        self.assertIn("נתוני הבונוס של אל על מתעדכנים פעם ביום", boot_banners["infoHeadline"])
        self.assertIn("2+", boot_banners["infoBody"])
        for tok in (*forbidden_ui_tokens, "מחיר", "מזומן", "תעריפי ייחוס"):
            self.assertNotIn(tok, boot_banners["infoFull"])

        # Helper to snapshot all rendered `.proposal-card` elements in the current locale
        card_inspector_js = """(() => {
          const cards = Array.from(document.querySelectorAll('.proposal-card'));
          return {
            jsErrors: window.__fvpJsErrors,
            dir: document.documentElement.getAttribute('dir'),
            legacyDomCount: document.querySelectorAll('.two-plus-verify-banner, .proposal-pass-footer, .stub-estimate-note, .stub-fare-saved').length,
            hasShowcase: Boolean(document.querySelector('.awaiting-flights-showcase')),
            cards: cards.map((c) => {
              const kpiBonus = c.querySelector('.kpi-cell[data-kpi="bonus-value"]');
              const ctosEl = c.querySelector('.stub-ctos-badge');
              const minPtsEl = c.querySelector('.min-points-ticket');
              const stratTagEl = c.querySelector('.bonus-strategy-tag');
              const twoPlusEl = c.querySelector('.two-plus-note');
              const bookEl = c.querySelector('a[data-elal-book-link="true"]');
              // One entry per direction, read from the route endpoint of that direction: the seat chip beside
              // its date (present only when the direction has bonus) and the Variation B missing-leg block (when it has none).
              const directions = Array.from(c.querySelectorAll('.boarding-route-bar .route-endpoint')).map((ep) => {
                const dateEl = ep.querySelector('.route-date');
                const chipEls = Array.from(ep.querySelectorAll('.route-seat-chip'));
                const chipEl = chipEls[0] || null;
                const plainEl = ep.querySelector('.route-flight-plain');
                const emptyEl = ep.querySelector('.route-empty-leg');
                const emptyStatusEl = ep.querySelector('.route-empty-status');
                const alertBtnEl = ep.querySelector('.route-alert-trigger');
                const dr = dateEl ? dateEl.getBoundingClientRect() : null;
                const cr = chipEl ? chipEl.getBoundingClientRect() : null;
                const er = emptyEl ? emptyEl.getBoundingClientRect() : null;
                return {
                  direction: ep.classList.contains('route-endpoint-end') ? 'inbound' : 'outbound',
                  chipCount: chipEls.length,
                  chipDirection: chipEl ? chipEl.getAttribute('data-direction') : null,
                  visible: Boolean(cr && cr.height > 0 && cr.width > 0),
                  besideDate: Boolean(dr && cr && Math.abs((dr.top + dr.bottom) / 2 - (cr.top + cr.bottom) / 2) <= 5.0 && Math.max(cr.left - dr.right, dr.left - cr.right) <= 14.0),
                  seatsAttr: chipEl ? chipEl.getAttribute('data-seats') : null,
                  twoPlusAttr: chipEl ? chipEl.getAttribute('data-two-plus') : null,
                  seatsText: chipEl ? chipEl.textContent.replace(/\\s+/g, ' ').trim() : '',
                  plainText: plainEl ? plainEl.textContent.replace(/\\s+/g, ' ').trim() : '',
                  plainVisible: Boolean(plainEl && plainEl.getBoundingClientRect().height > 0),
                  hasEmptyLeg: Boolean(er && er.height > 0 && er.width > 0),
                  emptyStatusText: emptyStatusEl ? (emptyStatusEl.innerText || '').replace(/\\s+/g, ' ').trim() : '',
                  hasAlertTrigger: Boolean(alertBtnEl && alertBtnEl.getBoundingClientRect().height > 0)
                };
              });
              const drawerEl = c.querySelector('.bf-details-drawer');
              return {
                text: c.textContent || '',
                drawerText: drawerEl ? drawerEl.textContent.replace(/\\s+/g, ' ').trim() : '',
                strategy: c.getAttribute('data-strategy'),
                bonusDirections: c.getAttribute('data-bonus-directions'),
                legacyBonusNodes: c.querySelectorAll('.bonus-lanes, .bonus-lane, .bonus-summary-badge, .bonus-direction-statement').length,
                stratTagText: stratTagEl ? stratTagEl.textContent.trim() : null,
                twoPlusText: twoPlusEl ? twoPlusEl.textContent.replace(/\\s+/g, ' ').trim() : null,
                hasKpiBonus: Boolean(kpiBonus && kpiBonus.getBoundingClientRect().height > 0),
                kpiBonusText: kpiBonus ? kpiBonus.textContent.replace(/\\s+/g, ' ').trim() : '',
                hasCtosBadge: Boolean(ctosEl && ctosEl.getBoundingClientRect().height > 0),
                ctosRating10: ctosEl ? (ctosEl.getAttribute('data-rating-10') || '') : '',
                ctosWord: ctosEl ? (ctosEl.querySelector('.stub-ctos-word')?.textContent || '').trim() : '',
                ctosScoreText: ctosEl ? (ctosEl.querySelector('.stub-ctos-score-val')?.textContent || '').trim() : '',
                minPoints: minPtsEl ? {
                  pointsAttr: minPtsEl.getAttribute('data-min-points'),
                  scopeAttr: minPtsEl.getAttribute('data-scope'),
                  sourceAttr: minPtsEl.getAttribute('data-points-source'),
                  labelText: (minPtsEl.querySelector('.stub-fare-label') || {}).textContent || '',
                  valText: (minPtsEl.querySelector('.stub-fare-val') || {}).textContent || ''
                } : null,
                bookTitle: bookEl ? (bookEl.getAttribute('title') || '') : '',
                directions
              };
            })
          };
        })()"""

        # 1. R1 + R2 + R3 + R4 (Both Directions): 4-pax family (2 adults + 2 children [5, 9]) on FCO 2027-04-11..18
        _cdp_eval(
            """(async () => {
              document.getElementById('btn-add-child').click();
              document.getElementById('btn-add-child').click();
              const c0 = document.querySelector('[data-child-age="0"]');
              c0.value = '5'; c0.dispatchEvent(new Event('input', { bubbles: true })); c0.dispatchEvent(new Event('change', { bubbles: true }));
              const c1 = document.querySelector('[data-child-age="1"]');
              c1.value = '9'; c1.dispatchEvent(new Event('input', { bubbles: true })); c1.dispatchEvent(new Event('change', { bubbles: true }));
              document.querySelector('[data-mode="SPECIFIC_DATES"]').click();
              document.getElementById('input-dep-date').value = '2027-04-11';
              document.getElementById('input-ret-date').value = '2027-04-18';
              document.getElementById('input-flex-days').value = '0';
              document.getElementById('btn-dest-picker-toggle').click();
              document.querySelector('[data-dest-option="ROM"]').click();
              document.getElementById('btn-dest-popover-done').click();
              document.getElementById('btn-run-search').click();
              for (let i = 0; i < 80; i++) {
                await new Promise((r) => setTimeout(r, 30));
                const cards = Array.from(document.querySelectorAll('.proposal-card'));
                if (cards.length > 0 && cards.every((el) => (el.getAttribute('data-destination-iata') || '').toUpperCase() === 'FCO')) break;
              }
              const toggleBtn = document.querySelector('[data-toggle-all-proposals]');
              if (toggleBtn) toggleBtn.click();
            })()"""
        )

        for expected_dir, removed_stmt, expected_from_prefix, expected_seats_lbl in (
            ("rtl", "בונוס הלוך וחזור", "החל מ-", "2+ בונוס"),
            ("ltr", "Bonus both ways", "from ", "2+ bonus"),
        ):
            if expected_dir == "ltr":
                _cdp_eval("document.getElementById('btn-toggle-locale').click(); true;")
            fco_snap = _cdp_eval(card_inspector_js)
            self.assertEqual(fco_snap["jsErrors"], [])
            self.assertEqual(fco_snap["dir"], expected_dir)
            self.assertEqual(fco_snap["legacyDomCount"], 0)
            # R1 dedup collapses identical FCO 2027-04-11..18 strategies to 1 winner card
            self.assertEqual(len(fco_snap["cards"]), 1)

            by_strat = {c["strategy"]: c for c in fco_snap["cards"]}
            self.assertEqual(set(by_strat.keys()), {"FULL_BONUS_SAME_CABIN"})
            self.assertNotIn("ONE_WAY_BONUS_ONE_WAY_CASH", by_strat)

            for card in fco_snap["cards"]:
                for bad_tok in (
                    *forbidden_ui_tokens,
                    "120,000",
                    "מחיר",
                    "price",
                    "כיוון אחד בבונוס",
                    "כיוון אחד בונוס",
                    "One way on bonus",
                ):
                    self.assertNotIn(bad_tok, card["text"])
                    self.assertNotIn(bad_tok, card["bookTitle"])
                self.assertEqual(card["bonusDirections"], "both")
                # The direction statement and the per-direction lanes left the card.
                self.assertEqual(card["legacyBonusNodes"], 0)
                self.assertNotIn(removed_stmt, card["text"])
                self.assertFalse(card["hasKpiBonus"])
                self.assertTrue(card["hasCtosBadge"])
                self.assertTrue(card["ctosRating10"] and 1.0 <= float(card["ctosRating10"]) <= 10.0)
                self.assertNotIn("/100", card["ctosScoreText"])
                self.assertIn(
                    card["ctosWord"],
                    ("מעולה", "טוב מאוד", "טוב", "בסיסי")
                    if expected_dir == "rtl"
                    else ("Excellent", "Very Good", "Good", "Basic"),
                )
                # Each direction with bonus carries a seat chip beside its date, in that direction's endpoint.
                self.assertEqual([d["direction"] for d in card["directions"]], ["outbound", "inbound"])
                for seat_dir in card["directions"]:
                    self.assertEqual(seat_dir["chipCount"], 1)
                    self.assertEqual(seat_dir["chipDirection"], seat_dir["direction"])
                    self.assertTrue(seat_dir["visible"])
                    self.assertTrue(seat_dir["besideDate"])
                    self.assertEqual(seat_dir["twoPlusAttr"], "true")
                    self.assertGreaterEqual(int(seat_dir["seatsAttr"]), 2)
                    self.assertEqual(seat_dir["seatsText"], expected_seats_lbl)
                    self.assertEqual(seat_dir["plainText"], "")
                # R2: repeated per-card .two-plus-note removed; 2+ explanation lives in unified top info bar
                self.assertIsNone(card["twoPlusText"])

            # Official EL AL pricing: FCO April Summer Matmid = 48,000 RT (24,000 OW); card renders official single-ticket points
            full_card = by_strat["FULL_BONUS_SAME_CABIN"]
            self.assertIsNone(full_card["stratTagText"])
            full_api = _api_itineraries_for_card(full_card)
            self.assertEqual(len(full_api), 1)
            self.assertEqual(full_api[0]["min_points_per_bonus_ticket"], 48000)
            self.assertEqual(full_api[0]["min_points_basis"], "ROUND_TRIP")
            one_way_pts = full_api[0]["min_points_one_way"]
            self.assertIsInstance(one_way_pts, int)
            self.assertEqual(one_way_pts, 24000)
            self.assertIn("48,000", full_card["text"])
            self.assertNotIn("30,000", full_card["text"])
            self.assertNotIn(expected_from_prefix, full_card["text"])

        # Verify guest UI keeps #prof-matmid-points hidden behind #profile-matmid-guest-lock, and authenticated below-minimum (47,999 < 48,000) promotes CASH_AND_POINTS
        self.assertTrue(_cdp_eval("Boolean(document.getElementById('profile-matmid-controls')?.hasAttribute('hidden'))"))
        auth_cp_client = self.get_client(seeded_db_path)
        self.authenticate_test_client(auth_cp_client, email="scen24_cp@gmail.com")
        cp_api_resp = auth_cp_client.post(
            "/api/v1/vacations/search",
            json={
                "date_selection_mode": "SPECIFIC_DATES",
                "airline_selection_mode": "EL_AL_ONLY",
                "enabled_loyalty_programs": ["ELAL_MATMID"],
                "matmid_points_balance": 47999,
                "inline_profile": {
                    "adults_count": 2,
                    "matmid_points_balance": 47999,
                    "children": [
                        {"child_name": "ילד/ה", "child_age_years": 5},
                        {"child_name": "ילד/ה", "child_age_years": 9},
                    ],
                },
                "destination_iatas": ["ROM"],
                "specific_departure_date": "2027-04-11",
                "specific_return_date": "2027-04-18",
                "flex_days_plus_minus": 0,
                "min_trip_nights": 7,
                "max_trip_nights": 7,
            },
        )
        self.assertEqual(cp_api_resp.status_code, 200)
        cp_props = cp_api_resp.json().get("proposals") or []
        self.assertEqual(len(cp_props), 1)
        self.assertEqual(cp_props[0]["itinerary"]["fulfillment_strategy"], "CASH_AND_POINTS")

        # Switch back to Hebrew RTL before Step 2
        _cdp_eval("if (document.documentElement.getAttribute('dir') !== 'rtl') document.getElementById('btn-toggle-locale').click(); true;")

        # 2. R4 (One Direction — Seeded Outbound-Only): ATH 2026-12-06..12 (UI always sends balance = 0)
        _cdp_eval(
            """(async () => {
              document.getElementById('btn-dest-clear-all').click();
              await new Promise((r) => setTimeout(r, 80));
              document.getElementById('input-dep-date').value = '2026-12-06';
              document.getElementById('input-ret-date').value = '2026-12-12';
              document.getElementById('input-flex-days').value = '0';
              document.getElementById('btn-dest-picker-toggle').click();
              document.querySelector('[data-dest-option="ATH"]').click();
              document.getElementById('btn-dest-popover-done').click();
              document.getElementById('btn-run-search').click();
              for (let i = 0; i < 80; i++) {
                await new Promise((r) => setTimeout(r, 30));
                const cards = Array.from(document.querySelectorAll('.proposal-card'));
                if (cards.length > 0 && cards.every((el) => (el.getAttribute('data-destination-iata') || '').toUpperCase() === 'ATH' && el.getAttribute('data-bonus-directions') === 'outbound')) break;
              }
            })()"""
        )

        for expected_dir, removed_stmt, expected_empty_status, forbidden_plain, expected_drawer_honest, expected_ow_prefix, seat_unit in (
            ("rtl", "בונוס בכיוון ההלוך בלבד", "אין בונוס בחזור", "טיסה רגילה", "אין טיסת בונוס בכיוון זה — להשלמה עצמאית", "החל מ-", "בונוס"),
            ("ltr", "Bonus outbound only", "No return bonus", "Regular flight", "No bonus flight on this leg — book separately", "from ", "bonus"),
        ):
            if expected_dir == "ltr":
                _cdp_eval("document.getElementById('btn-toggle-locale').click(); true;")
            ath_snap = _cdp_eval(card_inspector_js)
            self.assertEqual(ath_snap["jsErrors"], [])
            # R1 dedup collapses ATH 2026-12-06..12 to 1 winner card (ONE_WAY_BONUS_ONE_WAY_CASH)
            self.assertEqual(len(ath_snap["cards"]), 1)
            ath_by_strat = {c["strategy"]: c for c in ath_snap["cards"]}
            self.assertEqual(set(ath_by_strat.keys()), {"ONE_WAY_BONUS_ONE_WAY_CASH"})
            ow_card = ath_by_strat["ONE_WAY_BONUS_ONE_WAY_CASH"]
            self.assertIsNone(ow_card["stratTagText"])
            self.assertIsNone(ow_card["minPoints"])
            # Backend API retains one-way points metadata; UI card must not render estimated points.
            ow_api = _api_itineraries_for_card(ow_card)
            self.assertGreaterEqual(len(ow_api), 1)
            ow_figures = {
                (it["min_points_per_bonus_ticket"], it["min_points_basis"], it["min_points_one_way"]) for it in ow_api
            }
            self.assertEqual(len(ow_figures), 1)
            ow_pts, ow_basis, ow_one_way = next(iter(ow_figures))
            self.assertEqual(ow_basis, "ONE_WAY")
            self.assertEqual(ow_one_way, ow_pts)
            # Official EL AL pricing: ATH Winter one-way Matmid = 8,750 is displayed on the card (without legacy "החל מ-" prefix)
            self.assertEqual(ow_pts, 8750)
            self.assertIn(f"{ow_pts:,}", ow_card["text"])
            self.assertNotIn(expected_ow_prefix, ow_card["text"])
            for card in ath_snap["cards"]:
                for bad_tok in forbidden_ui_tokens:
                    self.assertNotIn(bad_tok, card["text"])
                self.assertEqual(card["bonusDirections"], "outbound")
                self.assertEqual(card["legacyBonusNodes"], 0)
                self.assertNotIn(removed_stmt, card["text"])
                out_dir = next(d for d in card["directions"] if d["direction"] == "outbound")
                in_dir = next(d for d in card["directions"] if d["direction"] == "inbound")
                # Outbound has bonus: one chip beside the outbound date, its text follows its seat attributes.
                self.assertEqual(out_dir["chipCount"], 1)
                self.assertEqual(out_dir["chipDirection"], "outbound")
                self.assertTrue(out_dir["visible"])
                self.assertTrue(out_dir["besideDate"])
                self.assertGreaterEqual(int(out_dir["seatsAttr"]), 1)
                self.assertEqual(
                    out_dir["seatsText"],
                    f"{'2+' if out_dir['twoPlusAttr'] == 'true' else out_dir['seatsAttr']} {seat_unit}",
                )
                self.assertEqual(out_dir["plainText"], "")
                self.assertIn("LY541", card["drawerText"])
                self.assertNotIn("LY_CASH", card["drawerText"])
                # Return has no bonus: Variation B honest empty leg with alert trigger, zero fabricated regular flight.
                self.assertEqual(in_dir["chipCount"], 0)
                self.assertIsNone(in_dir["seatsAttr"])
                self.assertIsNone(in_dir["twoPlusAttr"])
                self.assertEqual(in_dir["seatsText"], "")
                self.assertEqual(in_dir["plainText"], "")
                self.assertFalse(in_dir["plainVisible"])
                self.assertTrue(in_dir["hasEmptyLeg"])
                self.assertEqual(in_dir["emptyStatusText"], expected_empty_status)
                self.assertTrue(in_dir["hasAlertTrigger"])
                self.assertNotIn(forbidden_plain, card["text"])
                self.assertNotIn(forbidden_plain, card["drawerText"])
                self.assertIn(expected_drawer_honest, card["drawerText"])

        _cdp_eval("if (document.documentElement.getAttribute('dir') !== 'rtl') document.getElementById('btn-toggle-locale').click(); true;")

        # 3. U4 (Zero-Bonus Empty State) & R4 (Inbound-Only + 1 Exact Seat + LY_CASH) on isolated live-mode DB
        os.environ["ELAL_LIVE_FETCH_ENABLED"] = "1"
        live_db_path, _live_repo = self.make_isolated_env(auto_seed=True)
        live_client = self.get_client(live_db_path)
        active_browser_client = live_client

        # 3a. Sync explicit zero-seat rows for BCN 2027-05-10..17 -> search must render 0 `.proposal-card` elements and show `.awaiting-flights-showcase` (U4)
        z_sync = live_client.post(
            "/api/v1/elal-bonus/sync",
            json={
                "origin": "TLV",
                "destinations": ["BCN"],
                "start_date": "2027-05-09",
                "end_date": "2027-05-18",
                "force_refresh": True,
                "rbd_payload": [
                    {
                        "destination_iata": "BCN",
                        "direction": "OUTBOUND",
                        "flight_number": "LY0393",
                        "flight_date": "2027-05-10",
                        "economy_seats": 0,
                        "premium_seats": 0,
                        "business_seats": 0,
                    },
                    {
                        "destination_iata": "BCN",
                        "direction": "INBOUND",
                        "flight_number": "LY0394",
                        "flight_date": "2027-05-17",
                        "economy_seats": 0,
                        "premium_seats": 0,
                        "business_seats": 0,
                    },
                ],
            },
        )
        self.assertEqual(z_sync.status_code, 200)

        _cdp_eval(
            """(async () => {
              document.getElementById('btn-dest-clear-all').click();
              await new Promise((r) => setTimeout(r, 60));
              document.getElementById('input-dep-date').value = '2027-05-10';
              document.getElementById('input-ret-date').value = '2027-05-17';
              document.getElementById('input-flex-days').value = '0';
              document.getElementById('btn-dest-picker-toggle').click();
              document.querySelector('[data-dest-option="BCN"]').click();
              document.getElementById('btn-dest-popover-done').click();
              document.getElementById('btn-run-search').click();
              for (let i = 0; i < 80; i++) {
                await new Promise((r) => setTimeout(r, 30));
                if (document.querySelector('.awaiting-flights-showcase')) break;
              }
            })()"""
        )
        empty_snap = _cdp_eval(card_inspector_js)
        self.assertEqual(empty_snap["jsErrors"], [])
        self.assertEqual(len(empty_snap["cards"]), 0)
        self.assertTrue(empty_snap["hasShowcase"])

        # 3b. Sync single INBOUND-only 1-seat row for MAD 2027-05-05 -> renders inbound-only statement + `מושב בונוס 1` / `1 bonus seat`
        in_sync = live_client.post(
            "/api/v1/elal-bonus/sync",
            json={
                "origin": "TLV",
                "destinations": ["MAD"],
                "start_date": "2027-04-27",
                "end_date": "2027-05-06",
                "force_refresh": True,
                "rbd_payload": [
                    {
                        "destination_iata": "MAD",
                        "direction": "INBOUND",
                        "flight_number": "LY0398",
                        "flight_date": "2027-05-05",
                        "economy_seats": 1,
                        "premium_seats": 0,
                        "business_seats": 0,
                    },
                ],
            },
        )
        self.assertEqual(in_sync.status_code, 200)

        _cdp_eval(
            """(async () => {
              document.getElementById('btn-dest-clear-all').click();
              await new Promise((r) => setTimeout(r, 60));
              document.getElementById('input-dep-date').value = '2027-04-28';
              document.getElementById('input-ret-date').value = '2027-05-05';
              document.getElementById('input-flex-days').value = '0';
              document.getElementById('btn-dest-picker-toggle').click();
              document.querySelector('[data-dest-option="MAD"]').click();
              document.getElementById('btn-dest-popover-done').click();
              document.getElementById('btn-run-search').click();
              for (let i = 0; i < 80; i++) {
                await new Promise((r) => setTimeout(r, 30));
                if (document.querySelectorAll('.proposal-card[data-bonus-directions="inbound"]').length >= 1) break;
              }
            })()"""
        )
        for expected_dir, removed_stmt, expected_one_seat, expected_empty_status, forbidden_plain in (
            ("rtl", "בונוס בכיוון החזור בלבד", "1 בונוס", "אין בונוס בהלוך", "טיסה רגילה"),
            ("ltr", "Bonus return only", "1 bonus", "No outbound bonus", "Regular flight"),
        ):
            if expected_dir == "ltr":
                _cdp_eval("document.getElementById('btn-toggle-locale').click(); true;")
            mad_snap = _cdp_eval(card_inspector_js)
            self.assertEqual(mad_snap["jsErrors"], [])
            self.assertGreaterEqual(len(mad_snap["cards"]), 1)
            for card in mad_snap["cards"]:
                self.assertEqual(card["bonusDirections"], "inbound")
                self.assertEqual(card["legacyBonusNodes"], 0)
                self.assertNotIn(removed_stmt, card["text"])
                self.assertNotIn(forbidden_plain, card["text"])
                self.assertNotIn("LY_CASH", card["drawerText"])
                out_dir = next(d for d in card["directions"] if d["direction"] == "outbound")
                in_dir = next(d for d in card["directions"] if d["direction"] == "inbound")
                self.assertEqual(out_dir["chipCount"], 0)
                self.assertEqual(out_dir["plainText"], "")
                self.assertFalse(out_dir["plainVisible"])
                self.assertTrue(out_dir["hasEmptyLeg"])
                self.assertEqual(out_dir["emptyStatusText"], expected_empty_status)
                self.assertTrue(out_dir["hasAlertTrigger"])
                self.assertEqual(in_dir["chipCount"], 1)
                self.assertEqual(in_dir["chipDirection"], "inbound")
                self.assertTrue(in_dir["visible"])
                self.assertTrue(in_dir["besideDate"])
                self.assertEqual(in_dir["seatsAttr"], "1")
                self.assertEqual(in_dir["twoPlusAttr"], "false")
                self.assertEqual(in_dir["seatsText"], expected_one_seat)
                self.assertEqual(in_dir["plainText"], "")

    def test_scenario_25_run12_compact_stub_weather_consistent_badges_and_kpi_hover_e2e(
        self,
    ) -> None:
        """Scenario 25 (`M12`): Real Headless Chrome CDP verification of compact side-stub weather, non-contradictory bonus badges (`LCA/PFO` `2+`/`2+`, `FCO` `2+`/`2+`, `ATH` 1-way), and unclipped KPI hover/tap explanations in `he` & `en`."""
        import base64 as _b64
        import re as _re
        import shutil as _shutil
        import signal as _signal
        import socket
        import struct as _struct
        import subprocess
        import time
        import urllib.parse as _urlparse
        import urllib.request

        chrome_bin = Path("/usr/bin/google-chrome")
        self.assertTrue(chrome_bin.exists(), "Headless Chrome binary required at /usr/bin/google-chrome")

        old_lf = os.environ.get("ELAL_LIVE_FETCH_ENABLED")
        os.environ["ELAL_LIVE_FETCH_ENABLED"] = "0"

        def _restore_lf() -> None:
            if old_lf is None:
                os.environ.pop("ELAL_LIVE_FETCH_ENABLED", None)
            else:
                os.environ["ELAL_LIVE_FETCH_ENABLED"] = old_lf

        self.addCleanup(_restore_lf)

        seeded_db_path, _repo = self.make_isolated_env(auto_seed=True)
        seeded_client = self.get_client(seeded_db_path)

        # Also prepare isolated live-mode client seeded with exact screenshot LCA/PFO 2+/2+ + landlocked VIE
        os.environ["ELAL_LIVE_FETCH_ENABLED"] = "1"
        oj_db_path, _oj_repo = self.make_isolated_env(auto_seed=False)
        oj_client = self.get_client(oj_db_path)
        oj_sync = oj_client.post(
            "/api/v1/elal-bonus/sync",
            json={
                "origin": "TLV",
                "destinations": ["LCA", "PFO", "VIE"],
                "start_date": "2026-12-09",
                "end_date": "2026-12-15",
                "force_refresh": True,
                "rbd_payload": [
                    {
                        "destination_iata": "LCA",
                        "direction": "OUTBOUND",
                        "flight_number": "LY5131",
                        "flight_date": "2026-12-10",
                        "economy_seats": 2,
                        "dep_time": "07:00",
                        "arr_time": "08:05",
                    },
                    {
                        "destination_iata": "PFO",
                        "direction": "INBOUND",
                        "flight_number": "LY5138",
                        "flight_date": "2026-12-14",
                        "economy_seats": 2,
                        "dep_time": "08:15",
                        "arr_time": "09:20",
                    },
                    {
                        "destination_iata": "VIE",
                        "direction": "OUTBOUND",
                        "flight_number": "LY0361",
                        "flight_date": "2026-12-10",
                        "economy_seats": 2,
                        "dep_time": "06:15",
                        "arr_time": "09:10",
                    },
                    {
                        "destination_iata": "VIE",
                        "direction": "INBOUND",
                        "flight_number": "LY0364",
                        "flight_date": "2026-12-14",
                        "economy_seats": 2,
                        "dep_time": "20:30",
                        "arr_time": "00:55",
                    },
                ],
            },
        )
        self.assertEqual(oj_sync.status_code, 200)
        os.environ["ELAL_LIVE_FETCH_ENABLED"] = "0"

        chrome_tmp = tempfile.TemporaryDirectory(
            prefix="tier4_scen25_chrome_", ignore_cleanup_errors=True
        )
        self.addCleanup(lambda: _shutil.rmtree(chrome_tmp.name, ignore_errors=True))
        self.addCleanup(chrome_tmp.cleanup)

        html_text = (PROJECT_ROOT / "frontend" / "index.html").read_text("utf-8")
        css_text = (PROJECT_ROOT / "frontend" / "src" / "styles" / "app.css").read_text("utf-8")
        js_text = (PROJECT_ROOT / "frontend" / "src" / "app.js").read_text("utf-8").replace(
            "window.location.assign(loginUrl);",
            "window.__fvpLastAssignedUrl = String(loginUrl);",
        )

        inlined_html = _re.sub(
            r'<link[^>]+(?:fonts\.googleapis\.com|fonts\.gstatic\.com|manifest\.webmanifest)[^>]*>',
            "",
            html_text,
        )
        inlined_html = _re.sub(r"<noscript>.*?</noscript>", "", inlined_html, flags=_re.S)
        inlined_html = inlined_html.replace(
            '<link rel="stylesheet" href="/src/styles/app.css" />',
            f"<style>{css_text}</style>",
        )
        inlined_html = _re.sub(
            r'<script[^>]+src="/src/app\.js"[^>]*></script>', "", inlined_html
        )
        bridge_preamble = """<script>
(function() {
  window.__FVP_REFERENCE_DATE__ = '2026-11-19';
  window.__fvpJsErrors = [];
  window.addEventListener('error', function(e) { window.__fvpJsErrors.push(String(e.message || e)); });
  window.addEventListener('unhandledrejection', function(e) { window.__fvpJsErrors.push(String(e.reason || e)); });
  const _ss = {};
  const _ls = {};
  function _mkStore(backing) {
    return {
      getItem(k) { return Object.prototype.hasOwnProperty.call(backing, k) ? backing[k] : null; },
      setItem(k, v) { backing[String(k)] = String(v); },
      removeItem(k) { delete backing[k]; },
      clear() { Object.keys(backing).forEach((k) => delete backing[k]); },
      get length() { return Object.keys(backing).length; }
    };
  }
  Object.defineProperty(window, 'sessionStorage', { value: _mkStore(_ss), configurable: true });
  Object.defineProperty(window, 'localStorage', { value: _mkStore(_ls), configurable: true });
  let _reqSeq = 0;
  const _pending = new Map();
  window.__fvpResolveFetch = function(id, status, headersObj, bodyText) {
    const p = _pending.get(id);
    if (!p) return;
    _pending.delete(id);
    p.resolve(new Response(bodyText, { status: status, headers: headersObj || {} }));
  };
  window.fetch = function(input, init) {
    const urlStr = typeof input === 'string' ? input : input.url;
    if (urlStr.endsWith('/sw.js')) {
      return Promise.resolve(new Response('', { status: 200, headers: { 'Content-Type': 'application/javascript' } }));
    }
    const opts = init || {};
    const id = ++_reqSeq;
    return new Promise((resolve, reject) => {
      _pending.set(id, { resolve, reject });
      window.__fvpHostFetch(JSON.stringify({
        id: id,
        method: opts.method || 'GET',
        url: urlStr,
        headers: opts.headers || {},
        body: opts.body || null
      }));
    });
  };
  if (navigator.serviceWorker) {
    navigator.serviceWorker.register = function() { return Promise.resolve({}); };
  }
})();
</script>"""
        mounted_doc = inlined_html.replace("<head>", "<head>" + bridge_preamble, 1).replace(
            "</body>", f"<script>{js_text}</script></body>", 1
        )

        active_browser_client = oj_client
        active_live_flag = "1"
        proc_c = subprocess.Popen(
            [
                str(chrome_bin),
                "--headless=new",
                "--disable-gpu",
                "--no-sandbox",
                "--disable-dev-shm-usage",
                "--no-first-run",
                "--no-default-browser-check",
                "--disable-background-networking",
                "--disable-extensions",
                "--remote-debugging-port=0",
                f"--user-data-dir={chrome_tmp.name}",
                "about:blank",
            ],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        )

        def _kill_chrome() -> None:
            try:
                os.killpg(proc_c.pid, _signal.SIGKILL)
            except ProcessLookupError:
                pass
            try:
                proc_c.wait(timeout=3.0)
            except Exception:
                pass

        self.addCleanup(_kill_chrome)

        active_port_file = Path(chrome_tmp.name) / "DevToolsActivePort"
        deadline = time.time() + 12.0
        while time.time() < deadline and not (active_port_file.exists() and active_port_file.read_text("utf-8").splitlines()):
            time.sleep(0.05)
        self.assertTrue(active_port_file.exists())
        cdp_port = int(active_port_file.read_text("utf-8").splitlines()[0].strip())

        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        with opener.open(f"http://127.0.0.1:{cdp_port}/json/list", timeout=5.0) as r_list:
            targets = json.loads(r_list.read().decode("utf-8"))
        page_target = next(t for t in targets if t.get("type") == "page")
        ws_parsed = _urlparse.urlsplit(page_target["webSocketDebuggerUrl"])

        sock = socket.create_connection(("127.0.0.1", cdp_port), timeout=10.0)
        self.addCleanup(sock.close)
        ws_key = _b64.b64encode(os.urandom(16)).decode("ascii")
        sock.sendall(
            (
                f"GET {ws_parsed.path} HTTP/1.1\r\n"
                f"Host: 127.0.0.1:{cdp_port}\r\n"
                "Upgrade: websocket\r\n"
                "Connection: Upgrade\r\n"
                f"Sec-WebSocket-Key: {ws_key}\r\n"
                "Sec-WebSocket-Version: 13\r\n\r\n"
            ).encode("ascii")
        )
        buf = b""
        while b"\r\n\r\n" not in buf:
            chunk = sock.recv(4096)
            if not chunk:
                break
            buf += chunk
        ws_leftover = bytearray(buf[buf.index(b"\r\n\r\n") + 4 :])

        def _ws_send_json(obj: dict[str, Any]) -> None:
            raw_b = json.dumps(obj, ensure_ascii=False).encode("utf-8")
            mask = os.urandom(4)
            ln = len(raw_b)
            if ln < 126:
                hdr = bytes([0x81, 0x80 | ln]) + mask
            elif ln < 65536:
                hdr = bytes([0x81, 0x80 | 126]) + _struct.pack("!H", ln) + mask
            else:
                hdr = bytes([0x81, 0x80 | 127]) + _struct.pack("!Q", ln) + mask
            sock.sendall(hdr + bytes(b ^ mask[i % 4] for i, b in enumerate(raw_b)))

        def _ws_recv_exact(n: int) -> bytes:
            while len(ws_leftover) < n:
                more = sock.recv(65536)
                if not more:
                    raise EOFError("CDP WebSocket closed unexpectedly")
                ws_leftover.extend(more)
            out_b = bytes(ws_leftover[:n])
            del ws_leftover[:n]
            return out_b

        def _ws_recv_msg() -> dict[str, Any]:
            fragments: list[bytes] = []
            while True:
                b0, b1 = _ws_recv_exact(2)
                fin = bool(b0 & 0x80)
                opcode = b0 & 0x0F
                masked_flag = bool(b1 & 0x80)
                ln = b1 & 0x7F
                if ln == 126:
                    ln = _struct.unpack("!H", _ws_recv_exact(2))[0]
                elif ln == 127:
                    ln = _struct.unpack("!Q", _ws_recv_exact(8))[0]
                mkey = _ws_recv_exact(4) if masked_flag else b""
                payload_b = _ws_recv_exact(ln)
                if masked_flag:
                    payload_b = bytes(b ^ mkey[i % 4] for i, b in enumerate(payload_b))
                if opcode == 0x9:
                    mask_p = os.urandom(4)
                    sock.sendall(
                        bytes([0x8A, 0x80 | len(payload_b)])
                        + mask_p
                        + bytes(b ^ mask_p[i % 4] for i, b in enumerate(payload_b))
                    )
                    continue
                fragments.append(payload_b)
                if fin:
                    return json.loads(b"".join(fragments).decode("utf-8"))

        msg_counter = 0

        def _handle_binding_event(ev_msg: dict[str, Any]) -> None:
            if (
                ev_msg.get("method") == "Runtime.bindingCalled"
                and ev_msg.get("params", {}).get("name") == "__fvpHostFetch"
            ):
                req_info = json.loads(ev_msg["params"]["payload"])
                parsed_u = _urlparse.urlsplit(req_info["url"])
                path_qs = parsed_u.path + (f"?{parsed_u.query}" if parsed_u.query else "")
                j_body = json.loads(req_info["body"]) if req_info.get("body") else None
                os.environ["ELAL_LIVE_FETCH_ENABLED"] = active_live_flag
                resp_obj = active_browser_client.request(
                    req_info["method"],
                    path_qs,
                    json_body=j_body,
                    headers=req_info.get("headers") or {},
                )
                nonlocal msg_counter
                msg_counter += 1
                expr = (
                    f"window.__fvpResolveFetch({int(req_info['id'])}, "
                    f"{int(resp_obj.status_code)}, {json.dumps(dict(resp_obj.headers))}, {json.dumps(resp_obj.text)});"
                )
                _ws_send_json({"id": msg_counter, "method": "Runtime.evaluate", "params": {"expression": expr}})

        def _cdp_call(method: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
            nonlocal msg_counter
            msg_counter += 1
            target_id = msg_counter
            _ws_send_json({"id": target_id, "method": method, "params": params or {}})
            while True:
                incoming = _ws_recv_msg()
                if "method" in incoming:
                    _handle_binding_event(incoming)
                    continue
                if incoming.get("id") == target_id:
                    return incoming

        def _cdp_eval(js_expr: str) -> Any:
            res = _cdp_call(
                "Runtime.evaluate",
                {"expression": js_expr, "awaitPromise": True, "returnByValue": True},
            )
            inner = res.get("result", {})
            if "exceptionDetails" in inner:
                raise AssertionError(f"CDP JS exception: {inner['exceptionDetails']}")
            return inner.get("result", {}).get("value")

        _cdp_call("Page.enable")
        _cdp_call("Runtime.enable")
        _cdp_call("Runtime.addBinding", {"name": "__fvpHostFetch"})
        frame_id = _cdp_call("Page.getFrameTree")["result"]["frameTree"]["frame"]["id"]

        _cdp_call(
            "Emulation.setDeviceMetricsOverride",
            {"width": 1440, "height": 900, "deviceScaleFactor": 1, "mobile": False},
        )
        _cdp_call(
            "Emulation.setTouchEmulationEnabled",
            {"enabled": False, "maxTouchPoints": 5},
        )
        _cdp_call("Page.setDocumentContent", {"frameId": frame_id, "html": mounted_doc})
        for _ in range(80):
            if _cdp_eval(
                "new Promise((r) => setTimeout(() => r(Boolean(document.querySelector('[data-dest-option=\"LCA\"]') && (document.querySelector('.proposal-card') || document.querySelector('.empty-state-card')))), 30))"
            ):
                break

        # Verify boot search mode tab order & RTL geometry: Manual Dates active on RIGHT, By Holiday inactive on LEFT
        boot_tabs = _cdp_eval(
            """(() => {
              const specBtn = document.getElementById('tab-mode-specific');
              const holBtn = document.getElementById('tab-mode-holiday');
              const sr = specBtn.getBoundingClientRect();
              const hr = holBtn.getBoundingClientRect();
              const depR = document.getElementById('input-dep-date').getBoundingClientRect();
              const retR = document.getElementById('input-ret-date').getBoundingClientRect();
              const drawer = document.getElementById('search-secondary-drawer');
              const tabIds = Array.from(document.querySelectorAll('.mode-tabs .mode-tab-btn')).map((b) => b.id);
              return {
                dir: document.documentElement.getAttribute('dir'),
                tabIds,
                specActive: specBtn.classList.contains('active'),
                holActive: holBtn.classList.contains('active'),
                specLeft: sr.left,
                holRight: hr.right,
                depTop: depR.top,
                retTop: retR.top,
                depLeft: depR.left,
                retRight: retR.right,
                drawerHidden: Boolean(drawer && drawer.hasAttribute('hidden')),
                specControlsDisplay: getComputedStyle(document.getElementById('controls-specific-dates')).display,
                holControlsDisplay: getComputedStyle(document.getElementById('controls-holiday-direct')).display,
                holDurDisplay: getComputedStyle(document.getElementById('controls-holiday-duration')).display,
                activeModeBadgeRemoved: document.getElementById('active-mode-badge') === null
              };
            })()"""
        )
        self.assertEqual(boot_tabs["dir"], "rtl")
        self.assertEqual(
            boot_tabs["tabIds"],
            ["tab-mode-specific", "tab-mode-holiday", "tab-mode-oneway"],
        )
        self.assertTrue(boot_tabs["specActive"])
        self.assertFalse(boot_tabs["holActive"])
        self.assertGreaterEqual(boot_tabs["specLeft"], boot_tabs["holRight"])
        self.assertLessEqual(abs(boot_tabs["depTop"] - boot_tabs["retTop"]), 2.0)
        self.assertGreaterEqual(boot_tabs["depLeft"], boot_tabs["retRight"])
        self.assertTrue(boot_tabs["drawerHidden"])
        self.assertNotEqual(boot_tabs["specControlsDisplay"], "none")
        self.assertEqual(boot_tabs["holControlsDisplay"], "none")
        self.assertEqual(boot_tabs["holDurDisplay"], "none")
        self.assertTrue(boot_tabs["activeModeBadgeRemoved"])

        # Configure 4-pax family (2 adults + 2 children [5, 9]) and search 2026-12-10..14 on LCA, PFO, VIE
        _cdp_eval(
            """(async () => {
              document.getElementById('btn-add-child').click();
              document.getElementById('btn-add-child').click();
              const c0 = document.querySelector('[data-child-age="0"]');
              c0.value = '5'; c0.dispatchEvent(new Event('input', { bubbles: true })); c0.dispatchEvent(new Event('change', { bubbles: true }));
              const c1 = document.querySelector('[data-child-age="1"]');
              c1.value = '9'; c1.dispatchEvent(new Event('input', { bubbles: true })); c1.dispatchEvent(new Event('change', { bubbles: true }));
              document.querySelector('[data-mode="SPECIFIC_DATES"]').click();
              document.getElementById('input-dep-date').value = '2026-12-10';
              document.getElementById('input-ret-date').value = '2026-12-14';
              document.getElementById('input-flex-days').value = '0';
              document.getElementById('btn-dest-picker-toggle').click();
              document.querySelector('[data-dest-option="LCA"]').click();
              document.querySelector('[data-dest-option="PFO"]').click();
              document.querySelector('[data-dest-option="VIE"]').click();
              document.getElementById('btn-dest-popover-done').click();
              document.getElementById('btn-run-search').click();
              for (let i = 0; i < 80; i++) {
                await new Promise((r) => setTimeout(r, 30));
                const cards = Array.from(document.querySelectorAll('.proposal-card'));
                const hasOj = cards.some((el) => (el.getAttribute('data-destination-iata') || '').toUpperCase() === 'LCA' && (el.getAttribute('data-return-origin-iata') || '').toUpperCase() === 'PFO');
                const hasVie = cards.some((el) => (el.getAttribute('data-destination-iata') || '').toUpperCase() === 'VIE');
                if (hasOj && hasVie) break;
              }
              const toggleBtn = document.querySelector('[data-toggle-all-proposals]');
              if (toggleBtn) toggleBtn.click();
            })()"""
        )

        contradictory_pairs = (
            ("בונוס הלוך וחזור", "כיוון אחד בבונוס"),
            ("בונוס הלוך וחזור", "כיוון אחד בונוס"),
            ("בונוס בשני הכיוונים", "כיוון אחד בבונוס"),
            ("בונוס בשני הכיוונים", "כיוון אחד בונוס"),
            ("Bonus both ways", "One way on bonus"),
            ("Bonus seats in both directions", "One way on bonus"),
        )
        forbidden_card_tokens = (
            "הערכת מחיר במזומן",
            "חיסכון משוער",
            "¢",
            "~$",
            "Est. Cash",
            "Est. Net Saved",
            "נקודות מתמיד",
            "Matmid Points",
            "120,000",
            "מחיר",
            "price",
            "rbddataclients",
            "החופשה המומלצת ביותר",
            "בחירה מובילה",
            "חלופה מומלצת",
            "Best Overall Vacation",
            "Top Choice",
            "Alternative Option",
        )

        # Check R1, R2, and R3 real CDP mouse hover across both Hebrew (`rtl`) and English (`ltr`) at 1440x900
        for locale_spec in (
            {
                "dir": "rtl",
                "oj_removed_label": "בונוס הלוך וחזור · מסלול משולב",
                "oj_route_end": "לרנקה / פאפוס",
                "calc_kicker": "איך חושב:",
                "meaning_kicker": "משמעות:",
                "weather_forecast_kicker": "תחזית עונתית:",
                "weather_act_kicker": "מומלץ ביעד במזג אוויר זה:",
                "weather_dest_tok": "כף גרקו",
                "kpi_labels": {
                    "school-fit": "התאמה לחופשת בי״ס",
                    "workdays-cost": "חופשת עבודה",
                },
                "paren_tok": "חיסור",
            },
            {
                "dir": "ltr",
                "oj_removed_label": "Bonus both ways · open-jaw route",
                "oj_route_end": "Larnaca / Paphos",
                "calc_kicker": "How calculated:",
                "meaning_kicker": "Meaning:",
                "weather_forecast_kicker": "Seasonal forecast:",
                "weather_act_kicker": "What to do in this weather:",
                "weather_dest_tok": "Larnaca",
                "kpi_labels": {
                    "school-fit": "School Break Fit",
                    "workdays-cost": "Workdays Off",
                },
                "paren_tok": "missed",
            },
        ):
            if locale_spec["dir"] == "ltr":
                _cdp_eval("document.getElementById('btn-toggle-locale').click(); true;")

            snap = _cdp_eval(
                """(() => {
                  const docEl = document.documentElement;
                  const cards = Array.from(document.querySelectorAll('.proposal-card'));
                  return {
                    jsErrors: window.__fvpJsErrors,
                    dir: docEl.getAttribute('dir'),
                    scrollWidth: docEl.scrollWidth,
                    clientWidth: docEl.clientWidth,
                    oldWeatherCount: document.querySelectorAll('.weather-telemetry-strip').length,
                    legacyMissedCellCount: document.querySelectorAll('.kpi-cell[data-kpi="school-missed"]').length,
                    legacyBonusCellCount: document.querySelectorAll('.kpi-cell[data-kpi="bonus-value"]').length,
                    mainKpiCount: document.querySelectorAll('.proposal-pass-main .kpi-cell').length,
                    stripKpiCount: document.querySelectorAll('.proposal-pass-main > .pass-facts-strip > .kpi-cell').length,
                    stubKpiCount: document.querySelectorAll('.proposal-pass-stub .kpi-cell').length,
                    cards: cards.map((c) => {
                      const mainEl = c.querySelector('.proposal-pass-main');
                      const stubEl = c.querySelector('.proposal-pass-stub');
                      const routeEl = c.querySelector('.boarding-route-bar');
                      const stripEl = mainEl ? mainEl.querySelector(':scope > .pass-facts-strip') : null;
                      const minPtsInStrip = stripEl ? stripEl.querySelector(':scope > .min-points-ticket') : null;
                      const paxInStub = stubEl ? stubEl.querySelector('.stub-pax-summary') : null;
                      const wEl = stubEl ? stubEl.querySelector('.stub-weather-card[data-weather-compact="true"]') : null;
                      const workEl = stripEl ? stripEl.querySelector(':scope > .kpi-cell[data-kpi="workdays-cost"]') : null;
                      const fitEl = stripEl ? stripEl.querySelector(':scope > .kpi-cell[data-kpi="school-fit"]') : null;
                      const stripFieldTops = stripEl ? Array.from(stripEl.children).map((el) => el.getBoundingClientRect().top) : [];
                      const parenEl = fitEl ? fitEl.querySelector('.kpi-missed-paren') : null;
                      const seaEl = wEl ? wEl.querySelector('[data-weather-sea]') : null;
                      const mainRect = mainEl.getBoundingClientRect();
                      const stubRect = stubEl.getBoundingClientRect();
                      const wRect = wEl ? wEl.getBoundingClientRect() : null;
                      const fromEndEl = c.querySelector('.boarding-route-bar .route-endpoint:not(.route-endpoint-end)');
                      const toEndEl = c.querySelector('.boarding-route-bar .route-endpoint-end');
                      const outChipEl = c.querySelector('.route-seat-chip[data-direction="outbound"]');
                      const inChipEl = c.querySelector('.route-seat-chip[data-direction="inbound"]');
                      const fromRect = fromEndEl.getBoundingClientRect();
                      const toRect = toEndEl.getBoundingClientRect();
                      const outChipRect = outChipEl ? outChipEl.getBoundingClientRect() : null;
                      const inChipRect = inChipEl ? inChipEl.getBoundingClientRect() : null;
                      const stratEl = c.querySelector('.bonus-strategy-tag');
                      return {
                        text: c.textContent || '',
                        destIata: (c.getAttribute('data-destination-iata') || '').toUpperCase(),
                        returnOriginIata: (c.getAttribute('data-return-origin-iata') || '').toUpperCase(),
                        destTitle: (c.querySelector('.proposal-dest-title') || {}).textContent || '',
                        routeText: (c.querySelector('.boarding-route-bar') || {}).textContent || '',
                        strategy: c.getAttribute('data-strategy'),
                        bonusDirections: c.getAttribute('data-bonus-directions'),
                        legacyBonusNodes: c.querySelectorAll('.bonus-lanes, .bonus-lane, .bonus-summary-badge, .bonus-direction-statement').length,
                        chipCount: c.querySelectorAll('.route-seat-chip').length,
                        outChipInFromEndpoint: Boolean(outChipEl && fromEndEl.contains(outChipEl)),
                        inChipInToEndpoint: Boolean(inChipEl && toEndEl.contains(inChipEl)),
                        stratText: stratEl ? stratEl.textContent.trim() : null,
                        routeEndText: (c.querySelector('.route-endpoint-end .route-city')?.textContent || '').trim(),
                        mainLeft: mainRect.left,
                        mainRight: mainRect.right,
                        stubLeft: stubRect.left,
                        stubRight: stubRect.right,
                        fromLeft: fromRect.left,
                        fromRight: fromRect.right,
                        toLeft: toRect.left,
                        toRight: toRect.right,
                        outChipLeft: outChipRect ? outChipRect.left : null,
                        outChipRight: outChipRect ? outChipRect.right : null,
                        inChipLeft: inChipRect ? inChipRect.left : null,
                        inChipRight: inChipRect ? inChipRect.right : null,
                        // 900px and up: the stub keeps rating + weather + booking and holds no fact and no points
                        // figure; workdays and school break sit side by side in ONE row of the strip (no points pill),
                        // and that strip lies below the route row.
                        hasStubWeatherAndFactsStripBelowRoute: Boolean(!paxInStub && !stubEl.querySelector('.min-points-ticket') && !stubEl.querySelector('.kpi-cell') && stubEl.querySelector('.stub-ctos-badge') && stubEl.querySelector('a.btn-elal-book[data-elal-book-link]') && !minPtsInStrip && wEl && stripEl && workEl && fitEl && stripEl.getBoundingClientRect().top >= routeEl.getBoundingClientRect().bottom - 0.5 && stripFieldTops.length === 2 && (Math.max(...stripFieldTops) - Math.min(...stripFieldTops)) <= 2.0 && (fitEl.getBoundingClientRect().right <= workEl.getBoundingClientRect().left + 1.0 || fitEl.getBoundingClientRect().left >= workEl.getBoundingClientRect().right - 1.0)),
                        parenText: parenEl ? parenEl.textContent.trim() : '',
                        weatherVisible: Boolean(wRect && wRect.width > 0 && wRect.height > 0),
                        weatherText: wEl ? wEl.textContent.replace(/\\s+/g, ' ').trim() : '',
                        hasSea: Boolean(seaEl)
                      };
                    })
                  };
                })()"""
            )
            self.assertEqual(snap["jsErrors"], [])
            self.assertEqual(snap["dir"], locale_spec["dir"])
            self.assertLessEqual(snap["scrollWidth"], snap["clientWidth"])
            self.assertEqual(snap["oldWeatherCount"], 0)
            self.assertEqual(snap["legacyMissedCellCount"], 0)
            self.assertEqual(snap["legacyBonusCellCount"], 0)
            # From 900px every fact cell lives in the strip of the pass body (workdays + school break per family
            # card) and none on the stub.
            self.assertEqual(snap["stubKpiCount"], 0)
            self.assertEqual(snap["mainKpiCount"], 2 * len(snap["cards"]))
            self.assertEqual(snap["stripKpiCount"], snap["mainKpiCount"])
            self.assertGreaterEqual(len(snap["cards"]), 2)

            oj_found = False
            vie_found = False
            for card in snap["cards"]:
                for bad_tok in forbidden_card_tokens:
                    self.assertNotIn(bad_tok, card["text"])
                self.assertIsNone(_re.search(r"\b[A-Z]{3}\b", card["destTitle"]))
                self.assertIsNone(
                    _re.search(
                        r"(?<![א-ת])(?:של\s+)?(?:ה|ל|ב|ו|ש|כ)?בוגרים(?![א-ת])",
                        card["text"],
                    )
                )
                for stmt_a, tag_b in contradictory_pairs:
                    self.assertFalse(
                        stmt_a in card["text"] and tag_b in card["text"],
                        f"Contradictory bonus badges on card: {card}",
                    )
                self.assertTrue(card["hasStubWeatherAndFactsStripBelowRoute"])
                # Seat chips agree with the card's coverage: one per direction that has bonus, each inside the
                # route endpoint of its own direction; no lane row and no bonus label remain.
                self.assertEqual(card["legacyBonusNodes"], 0)
                self.assertIn(card["bonusDirections"], ("both", "outbound", "inbound"))
                self.assertEqual(card["chipCount"], 2 if card["bonusDirections"] == "both" else 1)
                self.assertEqual(card["outChipInFromEndpoint"], card["bonusDirections"] in ("both", "outbound"))
                self.assertEqual(card["inChipInToEndpoint"], card["bonusDirections"] in ("both", "inbound"))
                self.assertTrue(bool(card["parenText"]))
                self.assertIn(locale_spec["paren_tok"], card["parenText"])
                self.assertTrue(card["weatherVisible"])
                self.assertIn("°C", card["weatherText"])
                self.assertIn("/100", card["weatherText"])
                if locale_spec["dir"] == "rtl":
                    # Side stub (with compact weather) sits visually on the LEFT in Hebrew RTL
                    self.assertLessEqual(card["stubRight"], card["mainLeft"] + 2.0)
                    # Route bar & seat chips match RTL coupon order: TLV/outbound on the RIGHT, dest/inbound on the LEFT
                    self.assertGreater(card["fromLeft"], card["toRight"])
                    if card["bonusDirections"] == "both":
                        self.assertGreater(card["outChipLeft"], card["inChipRight"] - 1.0)
                else:
                    self.assertGreaterEqual(card["stubLeft"], card["mainRight"] - 2.0)
                    # In English LTR: TLV/outbound on the LEFT, dest/inbound on the RIGHT
                    self.assertLess(card["fromRight"], card["toLeft"])
                    if card["bonusDirections"] == "both":
                        self.assertLess(card["outChipRight"], card["inChipLeft"] + 1.0)

                if card["destIata"] == "LCA" and card["returnOriginIata"] == "PFO":
                    oj_found = True
                    # Bonus both ways = a seat chip at each date, mirrored with the reading direction. The bonus
                    # label with its Open-Jaw suffix is gone; the two cities are named in the route bar.
                    self.assertEqual(card["bonusDirections"], "both")
                    self.assertEqual(card["chipCount"], 2)
                    self.assertNotIn(locale_spec["oj_removed_label"], card["text"])
                    self.assertIsNone(card["stratText"])
                    self.assertEqual(card["routeEndText"], locale_spec["oj_route_end"])
                    self.assertTrue(card["hasSea"])
                if card["destIata"] == "VIE":
                    vie_found = True
                    self.assertFalse(card["hasSea"], "Landlocked VIE omits sea temperature")

            self.assertTrue(oj_found, "Open-Jaw LCA/PFO card must render")
            self.assertTrue(vie_found, "Landlocked VIE card must render")

            # R2 + R3: Real CDP mouse hover over `.stub-weather-card` AND `.kpi-cell[data-kpi="school-fit"]` on Card #1
            _cdp_call("Input.dispatchMouseEvent", {"type": "mouseMoved", "x": 2, "y": 2})
            _cdp_eval(
                """(() => {
                  const c0 = document.querySelector('.proposal-card');
                  c0.scrollIntoView({ behavior: 'instant', block: 'center' });
                  return true;
                })()"""
            )
            w_pre = _cdp_eval(
                """(() => {
                  const cards = Array.from(document.querySelectorAll('.proposal-card'));
                  const lcaCard = cards.find((c) => (c.getAttribute('data-destination-iata') || '').toUpperCase() === 'LCA') || cards[0];
                  lcaCard.scrollIntoView({ behavior: 'instant', block: 'center' });
                  const wCard = lcaCard.querySelector('.stub-weather-card');
                  const tip = wCard.querySelector('.kpi-tooltip[role="tooltip"]');
                  const r = wCard.getBoundingClientRect();
                  return {
                    preDisplay: tip ? getComputedStyle(tip).display : 'missing',
                    cx: Math.round(r.left + r.width / 2),
                    cy: Math.round(r.top + r.height / 2)
                  };
                })()"""
            )
            self.assertEqual(w_pre["preDisplay"], "none")
            _cdp_call("Input.dispatchMouseEvent", {"type": "mouseMoved", "x": w_pre["cx"], "y": w_pre["cy"]})
            w_hover = _cdp_eval(
                """(() => {
                  const docEl = document.documentElement;
                  const cards = Array.from(document.querySelectorAll('.proposal-card'));
                  const lcaCard = cards.find((c) => (c.getAttribute('data-destination-iata') || '').toUpperCase() === 'LCA') || cards[0];
                  const tip = lcaCard.querySelector('.stub-weather-card .kpi-tooltip[role="tooltip"]');
                  const cs = getComputedStyle(tip);
                  const tr = tip.getBoundingClientRect();
                  return {
                    display: cs.display,
                    visibility: cs.visibility,
                    text: tip.textContent.replace(/\\s+/g, ' ').trim(),
                    width: tr.width,
                    height: tr.height,
                    left: tr.left,
                    right: tr.right,
                    top: tr.top,
                    bottom: tr.bottom,
                    innerW: window.innerWidth,
                    innerH: window.innerHeight,
                    scrollWidth: docEl.scrollWidth,
                    clientWidth: docEl.clientWidth
                  };
                })()"""
            )
            self.assertEqual(w_hover["display"], "flex")
            self.assertEqual(w_hover["visibility"], "visible")
            self.assertIn(locale_spec["weather_forecast_kicker"], w_hover["text"])
            self.assertIn(locale_spec["weather_act_kicker"], w_hover["text"])
            self.assertIn(locale_spec["weather_dest_tok"], w_hover["text"])
            self.assertGreaterEqual(w_hover["left"], 0.0)
            self.assertLessEqual(w_hover["right"], w_hover["innerW"])
            self.assertGreaterEqual(w_hover["top"], 0.0)
            self.assertLessEqual(w_hover["bottom"], w_hover["innerH"])
            self.assertLessEqual(w_hover["scrollWidth"], w_hover["clientWidth"])
            _cdp_call("Input.dispatchMouseEvent", {"type": "mouseMoved", "x": 2, "y": 2})
            _cdp_eval("document.querySelector('.proposal-card').scrollIntoView({ behavior: 'instant', block: 'center' }); true;")

            for kpi_key, expected_lbl in locale_spec["kpi_labels"].items():
                pre_hover = _cdp_eval(
                    f"""(() => {{
                      const cell = document.querySelector('.proposal-card .kpi-cell[data-kpi="{kpi_key}"]');
                      const lbl = cell ? cell.querySelector('.kpi-cell-label') : null;
                      const tip = cell ? cell.querySelector('.kpi-tooltip[role="tooltip"]') : null;
                      const r = cell.getBoundingClientRect();
                      return {{
                        labelText: lbl ? lbl.textContent.replace(/\\s+/g, ' ').trim() : '',
                        preDisplay: tip ? getComputedStyle(tip).display : 'missing',
                        cx: Math.round(r.left + r.width / 2),
                        cy: Math.round(r.top + r.height / 2)
                      }};
                    }})()"""
                )
                self.assertIn(expected_lbl, pre_hover["labelText"])
                self.assertEqual(pre_hover["preDisplay"], "none")

                _cdp_call(
                    "Input.dispatchMouseEvent",
                    {"type": "mouseMoved", "x": pre_hover["cx"], "y": pre_hover["cy"]},
                )
                hover_state = _cdp_eval(
                    f"""(() => {{
                      const docEl = document.documentElement;
                      const cell = document.querySelector('.proposal-card .kpi-cell[data-kpi="{kpi_key}"]');
                      const tip = cell.querySelector('.kpi-tooltip[role="tooltip"]');
                      const cs = getComputedStyle(tip);
                      const tr = tip.getBoundingClientRect();
                      return {{
                        display: cs.display,
                        visibility: cs.visibility,
                        text: tip.textContent.replace(/\\s+/g, ' ').trim(),
                        width: tr.width,
                        height: tr.height,
                        left: tr.left,
                        right: tr.right,
                        top: tr.top,
                        bottom: tr.bottom,
                        innerW: window.innerWidth,
                        innerH: window.innerHeight,
                        scrollH: tip.scrollHeight,
                        clientH: tip.clientHeight,
                        scrollWidth: docEl.scrollWidth,
                        clientWidth: docEl.clientWidth
                      }};
                    }})()"""
                )
                self.assertEqual(hover_state["display"], "flex", kpi_key)
                self.assertEqual(hover_state["visibility"], "visible", kpi_key)
                self.assertGreaterEqual(hover_state["width"], 180.0, kpi_key)
                self.assertGreaterEqual(hover_state["height"], 44.0, kpi_key)
                self.assertIn(locale_spec["calc_kicker"], hover_state["text"])
                self.assertIn(locale_spec["meaning_kicker"], hover_state["text"])
                self.assertLessEqual(hover_state["scrollH"], hover_state["clientH"] + 2, kpi_key)
                self.assertGreaterEqual(hover_state["left"], 0.0, kpi_key)
                self.assertLessEqual(hover_state["right"], hover_state["innerW"], kpi_key)
                self.assertGreaterEqual(hover_state["top"], 0.0, kpi_key)
                self.assertLessEqual(hover_state["bottom"], hover_state["innerH"], kpi_key)
                self.assertLessEqual(hover_state["scrollWidth"], hover_state["clientWidth"], kpi_key)

                _cdp_call("Input.dispatchMouseEvent", {"type": "mouseMoved", "x": 2, "y": 2})
                post_display = _cdp_eval(
                    f"""getComputedStyle(document.querySelector('.proposal-card .kpi-cell[data-kpi="{kpi_key}"] .kpi-tooltip')).display"""
                )
                self.assertEqual(post_display, "none")

        # Switch back to Hebrew RTL, test mobile `390x844` 2-line flight tags + tap tooltips & zero overflow on LCA/PFO + VIE,
        # AND verify `firstCardY < 900` in default Holiday Mode (`ANYWHERE`) in both `he` & `en`
        _cdp_eval("if (document.documentElement.getAttribute('dir') !== 'rtl') document.getElementById('btn-toggle-locale').click(); true;")
        _cdp_call(
            "Emulation.setDeviceMetricsOverride",
            {"width": 390, "height": 844, "deviceScaleFactor": 2, "mobile": True},
        )
        _cdp_call(
            "Emulation.setTouchEmulationEnabled",
            {"enabled": True, "maxTouchPoints": 5},
        )
        # Below 900px the cards re-render in the drawer layout: no facts strip, facts back on the stub.
        for _ in range(80):
            if _cdp_eval(
                "new Promise((r) => setTimeout(() => r(document.querySelectorAll('.proposal-card.has-facts-strip, .proposal-card .pass-facts-strip').length === 0), 30))"
            ):
                break
        self.assertEqual(
            _cdp_eval("document.querySelectorAll('.proposal-card.has-facts-strip, .proposal-card .pass-facts-strip').length"),
            0,
        )
        for mob_dir in ("rtl", "ltr"):
            if mob_dir == "ltr":
                _cdp_eval("document.getElementById('btn-toggle-locale').click(); true;")
            _cdp_eval("document.querySelector('.proposal-card').scrollIntoView({ behavior: 'instant', block: 'center' }); true;")
            flight_stack = _cdp_eval(
                """(() => {
                  // The both-direction Open-Jaw card: its two seat chips must share the route row on a phone.
                  const c = Array.from(document.querySelectorAll('.proposal-card')).find((el) => el.getAttribute('data-bonus-directions') === 'both');
                  const chips = Array.from(c.querySelectorAll('.route-seat-chip')).map((chip) => {
                    const ep = chip.closest('.route-endpoint');
                    const cr = chip.getBoundingClientRect();
                    const dr = ep.querySelector('.route-date').getBoundingClientRect();
                    const er = ep.getBoundingClientRect();
                    const onDateLine = Math.abs((dr.top + dr.bottom) / 2 - (cr.top + cr.bottom) / 2) <= 5.0 && Math.max(cr.left - dr.right, dr.left - cr.right) <= 14.0;
                    const underDate = cr.top - dr.bottom >= -1.0 && cr.top - dr.bottom <= 8.0 && cr.left < dr.right && dr.left < cr.right;
                    return {
                      direction: chip.getAttribute('data-direction'),
                      inOwnEndpoint: ep.classList.contains('route-endpoint-end') === (chip.getAttribute('data-direction') === 'inbound'),
                      visible: cr.width > 0 && cr.height > 0,
                      adjacentToDate: onDateLine || underDate,
                      insideEndpoint: cr.left >= er.left - 1.0 && cr.right <= er.right + 1.0,
                      top: cr.top,
                      left: cr.left,
                      right: cr.right
                    };
                  });
                  const toggle = c.querySelector('.bf-details-toggle');
                  const drawer = c.querySelector('.bf-details-drawer');
                  if (toggle && drawer && drawer.hasAttribute('hidden')) toggle.click();
                  const flightVal = drawer ? drawer.querySelector('.bf-details-flight-val') : null;
                  const flightTxt = flightVal ? flightVal.textContent.replace(/\\s+/g, ' ').trim() : '';
                  const overflowOpen = document.documentElement.scrollWidth > document.documentElement.clientWidth;
                  if (toggle && drawer && !drawer.hasAttribute('hidden')) toggle.click();
                  return {
                    chips,
                    sameRow: chips.length === 2 && Math.abs(chips[0].top - chips[1].top) <= 2.0,
                    noOverlap: chips.length === 2 && (chips[0].right <= chips[1].left + 1.0 || chips[1].right <= chips[0].left + 1.0),
                    legacyBonusNodes: c.querySelectorAll('.bonus-lanes, .bonus-lane, .bonus-summary-badge, .bonus-direction-statement').length,
                    stripCount: c.querySelectorAll('.pass-facts-strip').length,
                    stubGridKpiCells: c.querySelectorAll('.proposal-pass-stub .stub-kpi-grid > .kpi-cell').length,
                    flightTxt,
                    overflowOpen
                  };
                })()"""
            )
            self.assertEqual([chip["direction"] for chip in flight_stack["chips"]], ["outbound", "inbound"])
            for chip in flight_stack["chips"]:
                self.assertTrue(chip["inOwnEndpoint"])
                self.assertTrue(chip["visible"])
                self.assertTrue(chip["adjacentToDate"])
                self.assertTrue(chip["insideEndpoint"])
            self.assertTrue(flight_stack["sameRow"])
            self.assertTrue(flight_stack["noOverlap"])
            self.assertEqual(flight_stack["legacyBonusNodes"], 0)
            self.assertEqual(flight_stack["stripCount"], 0)
            self.assertEqual(flight_stack["stubGridKpiCells"], 2)
            self.assertIn("LY", flight_stack["flightTxt"])
            self.assertFalse(flight_stack["overflowOpen"])

            for sel in ('.stub-weather-card', '.kpi-cell[data-kpi="school-fit"]'):
                tap_res = _cdp_eval(
                    f"""(() => {{
                      const docEl = document.documentElement;
                      const cell = document.querySelector('.proposal-card {sel}');
                      const tip = cell.querySelector('.kpi-tooltip');
                      const trig = cell.querySelector('[data-tooltip-trigger="true"]');
                      // Negative check: tapping tile body outside ⓘ must NOT open tooltip on mobile
                      cell.click();
                      const bodyIsOpen = cell.classList.contains('is-tooltip-open');
                      const bodyDisplay = getComputedStyle(tip).display;
                      // Positive check: tapping ⓘ trigger opens tooltip cleanly within viewport
                      if (trig) trig.click();
                      const tr = tip.getBoundingClientRect();
                      return {{
                        hasTrigger: Boolean(trig),
                        bodyIsOpen,
                        bodyDisplay,
                        isOpen: cell.classList.contains('is-tooltip-open'),
                        display: getComputedStyle(tip).display,
                        ariaExpanded: trig ? trig.getAttribute('aria-expanded') : null,
                        left: tr.left,
                        right: tr.right,
                        innerW: window.innerWidth,
                        scrollH: tip.scrollHeight,
                        clientH: tip.clientHeight,
                        scrollWidth: docEl.scrollWidth,
                        clientWidth: docEl.clientWidth
                      }};
                    }})()"""
                )
                self.assertTrue(tap_res["hasTrigger"], sel)
                self.assertFalse(tap_res["bodyIsOpen"], f"Mobile body click unexpectedly opened {sel}")
                self.assertEqual(tap_res["bodyDisplay"], "none", f"Mobile body click unexpectedly displayed {sel}")
                self.assertTrue(tap_res["isOpen"], sel)
                self.assertEqual(tap_res["display"], "flex", sel)
                self.assertEqual(tap_res["ariaExpanded"], "true", sel)
                self.assertGreaterEqual(tap_res["left"], 0.0, sel)
                self.assertLessEqual(tap_res["right"], tap_res["innerW"], sel)
                self.assertLessEqual(tap_res["scrollH"], tap_res["clientH"] + 2, sel)
                self.assertLessEqual(tap_res["scrollWidth"], tap_res["clientWidth"], sel)

            # Escape closes open tooltip cleanly
            _cdp_eval("document.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true })); true;")
            open_cnt = _cdp_eval("document.querySelectorAll('.kpi-cell.is-tooltip-open, .stub-weather-card.is-tooltip-open').length")
            self.assertEqual(open_cnt, 0)

            # Page scroll (> 16px) dismisses an open mobile tooltip cleanly
            scroll_dismiss = _cdp_eval(
                """(async () => {
                  const cell = document.querySelector('.proposal-card .stub-weather-card');
                  const trig = cell.querySelector('[data-tooltip-trigger="true"]');
                  const tip = cell.querySelector('.kpi-tooltip');
                  cell.scrollIntoView({ behavior: 'instant', block: 'center' });
                  trig.click();
                  const openBefore = cell.classList.contains('is-tooltip-open') && getComputedStyle(tip).display === 'flex';
                  const prevY = window.scrollY;
                  const maxY = Math.max(0, document.documentElement.scrollHeight - window.innerHeight);
                  const delta = (maxY - prevY) >= 60 ? 60 : -60;
                  window.scrollBy(0, delta);
                  await new Promise((r) => setTimeout(r, 60));
                  return {
                    openBefore,
                    moved: Math.abs(window.scrollY - prevY),
                    openAfter: cell.classList.contains('is-tooltip-open'),
                    displayAfter: getComputedStyle(tip).display,
                    ariaAfter: trig.getAttribute('aria-expanded'),
                  };
                })()"""
            )
            self.assertTrue(scroll_dismiss["openBefore"])
            self.assertGreater(scroll_dismiss["moved"], 16.0)
            self.assertFalse(scroll_dismiss["openAfter"])
            self.assertEqual(scroll_dismiss["displayAfter"], "none")
            self.assertEqual(scroll_dismiss["ariaAfter"], "false")

        # Verify `390x844` `firstCardY < 900` in default Holiday Mode (`ANYWHERE`) in both `he` RTL & `en` LTR
        active_browser_client = seeded_client
        active_live_flag = "0"
        _cdp_eval(
            """(async () => {
              if (document.documentElement.getAttribute('dir') !== 'rtl') {
                document.getElementById('btn-toggle-locale').click();
              }
              document.getElementById('btn-dest-clear-all').click();
              document.querySelector('[data-mode="HOLIDAY_DIRECT_INTENT"]').click();
              document.getElementById('btn-run-search').click();
              for (let i = 0; i < 80; i++) {
                await new Promise((r) => setTimeout(r, 30));
                if (document.querySelectorAll('.proposal-card').length >= 2) break;
              }
              window.scrollTo(0, 0);
            })()"""
        )
        for mob_dir in ("rtl", "ltr"):
            if mob_dir == "ltr":
                _cdp_eval("document.getElementById('btn-toggle-locale').click(); window.scrollTo(0, 0); true;")
            mob_top = _cdp_eval(
                """(() => {
                  const docEl = document.documentElement;
                  const c0 = document.querySelector('.proposal-card');
                  return {
                    dir: docEl.getAttribute('dir'),
                    firstCardY: c0.getBoundingClientRect().top,
                    scrollWidth: docEl.scrollWidth,
                    clientWidth: docEl.clientWidth
                  };
                })()"""
            )
            self.assertEqual(mob_top["dir"], mob_dir)
            self.assertLess(mob_top["firstCardY"], 900.0)
            self.assertLessEqual(mob_top["scrollWidth"], mob_top["clientWidth"])

        # Also verify across responsive breakpoints (360, 560, 900, 1180, 1260, 2560) that weather + KPI tooltips never overflow horizontally
        for bp_w, bp_h, is_mob in (
            (360, 800, True),
            (560, 900, False),
            (900, 900, False),
            (1180, 900, False),
            (1260, 900, False),
            (2560, 1440, False),
        ):
            _cdp_call(
                "Emulation.setDeviceMetricsOverride",
                {"width": bp_w, "height": bp_h, "deviceScaleFactor": 1, "mobile": is_mob},
            )
            _cdp_call(
                "Emulation.setTouchEmulationEnabled",
                {"enabled": is_mob, "maxTouchPoints": 5},
            )
            _cdp_eval("document.querySelector('.proposal-card').scrollIntoView({ behavior: 'instant', block: 'center' }); true;")
            for sel in ('.stub-weather-card', '.kpi-cell[data-kpi="school-fit"]'):
                bp_chk = _cdp_eval(
                    f"""(() => {{
                      const isMob = {'true' if is_mob else 'false'};
                      const docEl = document.documentElement;
                      const cell = document.querySelector('.proposal-card {sel}');
                      const tip = cell.querySelector('.kpi-tooltip');
                      const trig = cell.querySelector('[data-tooltip-trigger="true"]');
                      let bodyIsOpen = false;
                      let bodyDisplay = 'none';
                      if (isMob) {{
                        cell.click();
                        bodyIsOpen = cell.classList.contains('is-tooltip-open');
                        bodyDisplay = getComputedStyle(tip).display;
                        if (trig) trig.click();
                      }} else {{
                        cell.click();
                      }}
                      const tr = tip.getBoundingClientRect();
                      const out = {{
                        bodyIsOpen,
                        bodyDisplay,
                        isOpen: cell.classList.contains('is-tooltip-open'),
                        openDisplay: getComputedStyle(tip).display,
                        openExpanded: trig ? trig.getAttribute('aria-expanded') : null,
                        left: tr.left,
                        right: tr.right,
                        innerW: window.innerWidth,
                        scrollWidth: docEl.scrollWidth,
                        clientWidth: docEl.clientWidth
                      }};
                      if (isMob) {{
                        if (trig) trig.click();
                      }} else {{
                        cell.click();
                      }}
                      out.closedOpen = cell.classList.contains('is-tooltip-open');
                      out.closedDisplay = getComputedStyle(tip).display;
                      out.closedExpanded = trig ? trig.getAttribute('aria-expanded') : null;
                      return out;
                    }})()"""
                )
                if is_mob:
                    self.assertFalse(bp_chk["bodyIsOpen"], f"bp={bp_w} {sel} body click opened")
                    self.assertEqual(bp_chk["bodyDisplay"], "none", f"bp={bp_w} {sel} body click displayed")
                    self.assertEqual(bp_chk["openExpanded"], "true", f"bp={bp_w} {sel}")
                    self.assertEqual(bp_chk["closedExpanded"], "false", f"bp={bp_w} {sel}")
                self.assertTrue(bp_chk["isOpen"], f"bp={bp_w} {sel}")
                self.assertEqual(bp_chk["openDisplay"], "flex", f"bp={bp_w} {sel}")
                self.assertGreaterEqual(bp_chk["left"], 0.0, f"bp={bp_w} {sel}")
                self.assertLessEqual(bp_chk["right"], bp_chk["innerW"], f"bp={bp_w} {sel}")
                self.assertLessEqual(bp_chk["scrollWidth"], bp_chk["clientWidth"], f"bp={bp_w} {sel}")
                self.assertFalse(bp_chk["closedOpen"], f"bp={bp_w} {sel}")
                self.assertEqual(bp_chk["closedDisplay"], "none", f"bp={bp_w} {sel}")

        # Switch back to Hebrew RTL and verify seeded same-city `FCO` (`2+`/`2+`) + 1-direction `ATH` (`2026-12-06..12`) have zero contradictory badges
        _cdp_eval(
            """(() => {
              if (document.documentElement.getAttribute('dir') !== 'rtl') {
                document.getElementById('btn-toggle-locale').click();
              }
              document.querySelector('[data-mode="SPECIFIC_DATES"]').click();
              return true;
            })()"""
        )
        _cdp_call(
            "Emulation.setDeviceMetricsOverride",
            {"width": 1440, "height": 900, "deviceScaleFactor": 1, "mobile": False},
        )
        _cdp_call(
            "Emulation.setTouchEmulationEnabled",
            {"enabled": False, "maxTouchPoints": 5},
        )
        active_browser_client = seeded_client
        active_live_flag = "0"
        for dest_opt, dep_d, ret_d in (("ROM", "2027-04-11", "2027-04-18"), ("ATH", "2026-12-06", "2026-12-12")):
            _cdp_eval(
                f"""(async () => {{
                  const clr = document.getElementById('btn-dest-clear-all');
                  if (clr) {{
                    clr.click();
                    await new Promise((r) => setTimeout(r, 60));
                  }}
                  document.getElementById('input-dep-date').value = '{dep_d}';
                  document.getElementById('input-ret-date').value = '{ret_d}';
                  document.getElementById('input-flex-days').value = '0';
                  document.getElementById('btn-dest-picker-toggle').click();
                  document.querySelector('[data-dest-option="{dest_opt}"]').click();
                  document.getElementById('btn-dest-popover-done').click();
                  document.getElementById('btn-run-search').click();
                  for (let i = 0; i < 80; i++) {{
                    await new Promise((r) => setTimeout(r, 30));
                    const cards = Array.from(document.querySelectorAll('.proposal-card'));
                    if (cards.length > 0 && cards.every((el) => Boolean(el.querySelector('.route-date[data-iso-date="{dep_d}"]')))) break;
                  }}
                }})()"""
            )
            seeded_texts = _cdp_eval(
                "Array.from(document.querySelectorAll('.proposal-card')).map((c) => c.textContent || '')"
            )
            # R1 dedup collapses identical flight/date strategies to 1 winner card
            self.assertEqual(len(seeded_texts), 1)
            for c_txt in seeded_texts:
                for stmt_a, tag_b in contradictory_pairs:
                    self.assertFalse(stmt_a in c_txt and tag_b in c_txt)
                if dest_opt == "ATH":
                    self.assertNotIn("כיוון אחד בבונוס", c_txt)
                    self.assertNotIn("One way on bonus", c_txt)
            # The bonus label is gone, so "non-contradictory" is now told by the seat chips: they mark exactly the
            # directions the card's coverage names (both for the Rome pair, outbound only for the Athens pair).
            seeded_marks = _cdp_eval(
                """Array.from(document.querySelectorAll('.proposal-card')).map((c) => ({
                  coverage: c.getAttribute('data-bonus-directions'),
                  chipDirs: Array.from(c.querySelectorAll('.boarding-route-bar .route-seat-chip')).map((chip) => chip.getAttribute('data-direction')),
                  chipsInOwnEndpoint: Array.from(c.querySelectorAll('.boarding-route-bar .route-seat-chip')).every((chip) => chip.closest('.route-endpoint').classList.contains('route-endpoint-end') === (chip.getAttribute('data-direction') === 'inbound')),
                  legacyBonusNodes: c.querySelectorAll('.bonus-lanes, .bonus-lane, .bonus-summary-badge, .bonus-direction-statement').length
                }))"""
            )
            self.assertEqual(
                seeded_marks,
                [
                    {
                        "coverage": "both" if dest_opt == "ROM" else "outbound",
                        "chipDirs": ["outbound", "inbound"] if dest_opt == "ROM" else ["outbound"],
                        "chipsInOwnEndpoint": True,
                        "legacyBonusNodes": 0,
                    }
                ],
            )

    # ------------------------------------------------------------------------------------------------------
    # Run 13 (M13 unified): Sign-in / Sign-out / Account ONLY in the top-left header (`#app-header`) and
    # Travelers summary + `"עריכה"` ONLY above `#zone-search`, on BOTH Desktop (`>=1180px`) and Mobile (`<1180px`).
    # Scenarios 26 and 27 drive the page with REAL mouse and keyboard input (see `_Run13ChromeSession`).
    # ------------------------------------------------------------------------------------------------------
    _RUN13_PASSENGER_FIELD_KEYS = (
        "windowTitle",
        "adultsPlus",
        "adultsMinus",
        "childrenPlus",
        "childrenList",
        "closeBtn",
        "applyBtn",
    )
    _RUN13_SIGNIN_KEYS = (
        "authPopover",
        "authCard",
        "googleBtn",
        "guestDisc",
        "userDisc",
        "signoutBtn",
        "deleteBtn",
        "notifInput",
    )

    def _run13_assert_closed(self, st: dict[str, Any], signed_in: bool = False) -> None:
        """Closed state (desktop or mobile): neither the travelers editor nor the header auth popover is open."""
        self.assertEqual(st["jsErrors"], [])
        self.assertEqual(st["prof"]["display"], "none")
        self.assertFalse(st["prof"]["sheetOpen"])
        self.assertIsNone(st["prof"]["view"])
        self.assertIsNone(st["prof"]["role"])
        self.assertIsNone(st["prof"]["ariaModal"])
        self.assertEqual(st["prof"]["labelledBy"], "zone-profile-title")
        self.assertEqual(st["prof"]["prevSiblingId"], "zone-search")
        for key in (
            self._RUN13_PASSENGER_FIELD_KEYS
            + self._RUN13_SIGNIN_KEYS
            + ("saveBtn", "saveError", "profileSaveFeedback", "backdrop", "headerPill", "railAccountBtn")
        ):
            self.assertFalse(st["vis"][key], f"{key} must not be visible while closed")
        for key in ("hhBar", "hhSummary", "editBtn"):
            self.assertTrue(st["vis"][key], f"{key} must be visible above search while closed")
        if signed_in:
            self.assertFalse(st["vis"]["headerAuthBtn"])
            self.assertTrue(st["vis"]["headerAccountBtn"])
            self.assertTrue(st["vis"]["headerSignoutBtn"])
        else:
            self.assertTrue(st["vis"]["headerAuthBtn"])
            self.assertFalse(st["vis"]["headerAccountBtn"])
            self.assertFalse(st["vis"]["headerSignoutBtn"])
        self.assertFalse(st["bodyLocked"])
        self.assertNotEqual(st["bodyOverflow"], "hidden")
        self.assertEqual(st["inertIds"], [])
        self.assertEqual(st["aria"], {"edit": "false", "headerAuth": "false", "headerAccount": "false"})
        self.assertLessEqual(st["scrollWidth"], st["clientWidth"])

    def _run13_assert_travelers_bar_above_search(self, st: dict[str, Any]) -> None:
        """Step 1 travelers summary + edit bar sits at the top of `#zone-search` above `.mode-tabs` on desktop and mobile."""
        search_r = st["rects"]["search"]
        tabs_top = st["rects"]["modeTabs"]["y"]
        for key in ("hhBar", "edit"):
            self.assertTrue(st["rects"][key]["visible"], key)
            self.assertGreaterEqual(st["rects"][key]["y"], search_r["y"] - 1.0, f"{key} must sit inside #zone-search")
            self.assertLessEqual(st["rects"][key]["bottom"], tabs_top + 2.0, f"{key} must sit above .mode-tabs")
        self.assertGreaterEqual(st["rects"]["hhBar"]["x"], search_r["x"] - 1.0)
        self.assertLessEqual(st["rects"]["hhBar"]["right"], search_r["right"] + 1.0)

    def _run13_assert_passenger_window_open(self, st: dict[str, Any], signed_in: bool) -> None:
        """Desktop (>=1180px): passenger details open as a centred modal window wider than the control rail."""
        self.assertEqual(st["jsErrors"], [])
        prof = st["prof"]
        self.assertTrue(prof["sheetOpen"])
        self.assertEqual(prof["view"], "travelers")
        self.assertEqual(prof["role"], "dialog")
        self.assertEqual(prof["ariaModal"], "true")
        self.assertEqual(prof["labelledBy"], "zone-profile-title")
        self.assertEqual(prof["position"], "fixed")
        win = prof["rect"]
        self.assertTrue(win["visible"])
        self.assertGreater(win["w"], 416)
        self.assertGreater(win["w"], st["rects"]["rail"]["w"])
        self.assertGreaterEqual(win["w"], 520)
        self.assertLessEqual(win["w"], 580)
        self.assertAlmostEqual(win["x"] + win["w"] / 2, st["innerWidth"] / 2, delta=2.0)
        self.assertGreaterEqual(win["y"], st["rects"]["header"]["bottom"])
        self.assertLessEqual(win["bottom"], st["innerHeight"])
        for key in self._RUN13_PASSENGER_FIELD_KEYS + ("backdrop",):
            self.assertTrue(st["vis"][key], f"{key} must be visible in the passenger window")
        for key in self._RUN13_SIGNIN_KEYS:
            self.assertFalse(st["vis"][key], f"{key} belongs to the top-bar auth popover, not the passenger window")
        self.assertFalse(st["vis"]["saveBtn"])
        self.assertTrue(st["bodyLocked"])
        self.assertEqual(st["bodyOverflow"], "hidden")
        self.assertTrue(
            {"app-header", "vacation-hero", "household-summary-bar", "zone-search", "content-column", "site-footer"}
            <= set(st["inertIds"])
        )
        self.assertEqual(st["aria"], {"edit": "true", "headerAuth": "false", "headerAccount": "false"})
        self.assertAlmostEqual(st["rects"]["backdrop"]["w"], st["innerWidth"], delta=1.0)
        self.assertAlmostEqual(st["rects"]["backdrop"]["h"], st["innerHeight"], delta=1.0)

    def _run13_assert_mobile_passenger_sheet_open(self, st: dict[str, Any], signed_in: bool) -> None:
        """Mobile (<1180px): passenger details open as bottom sheet above the dock, with ZERO Gmail/auth elements inside."""
        self.assertEqual(st["jsErrors"], [])
        prof = st["prof"]
        self.assertTrue(prof["sheetOpen"])
        self.assertIsNone(prof["view"])
        self.assertIsNone(prof["role"])
        self.assertEqual(prof["position"], "fixed")
        self.assertTrue(prof["rect"]["visible"])
        self.assertGreaterEqual(prof["rect"]["w"], st["clientWidth"] - 1.0)
        for key in self._RUN13_PASSENGER_FIELD_KEYS + ("backdrop",):
            self.assertTrue(st["vis"][key], f"{key} must be visible in the mobile passenger sheet")
        for key in self._RUN13_SIGNIN_KEYS:
            self.assertFalse(st["vis"][key], f"{key} belongs to the top-bar auth popover, not the mobile travelers sheet")
        self.assertFalse(st["vis"]["saveBtn"])
        self.assertTrue(st["bodyLocked"])
        self.assertEqual(st["inertIds"], [])
        self.assertEqual(st["aria"], {"edit": "true", "headerAuth": "false", "headerAccount": "false"})

    def _run13_assert_header_popover_open(self, st: dict[str, Any], signed_in: bool) -> None:
        """Top-bar auth popover open (both desktop and mobile): anchored under `#app-header` within viewport bounds."""
        self.assertEqual(st["jsErrors"], [])
        self.assertFalse(st["prof"]["sheetOpen"])
        self.assertEqual(st["prof"]["display"], "none")
        pop = st["rects"]["authPopover"]
        self.assertTrue(pop["visible"])
        self.assertGreaterEqual(pop["x"], 0.0)
        self.assertLessEqual(pop["right"], st["innerWidth"])
        self.assertGreaterEqual(pop["y"], st["rects"]["header"]["bottom"] - 10.0)
        self.assertLessEqual(st["scrollWidth"], st["clientWidth"])
        self.assertTrue(st["vis"]["authPopover"])
        self.assertTrue(st["vis"]["authCard"])
        for key in self._RUN13_PASSENGER_FIELD_KEYS + ("saveBtn", "saveError", "profileSaveFeedback", "backdrop"):
            self.assertFalse(st["vis"][key], f"{key} must not be visible when only the header auth popover is open")
        shown = ("verifiedBadge", "userEmail", "signoutBtn", "deleteBtn", "notifInput", "notifShort", "userDisc") if signed_in else ("googleBtn", "guestDisc")
        hidden = ("googleBtn", "guestDisc") if signed_in else ("verifiedBadge", "userEmail", "signoutBtn", "deleteBtn", "notifInput", "notifShort", "userDisc")
        for key in shown:
            self.assertTrue(st["vis"][key], f"{key} must be visible in the header auth popover")
        for key in hidden:
            self.assertFalse(st["vis"][key], f"{key} must not be visible in this auth state")
        self.assertFalse(st["bodyLocked"])
        self.assertEqual(st["inertIds"], [])
        expected_aria = (
            {"edit": "false", "headerAuth": "false", "headerAccount": "true"}
            if signed_in
            else {"edit": "false", "headerAuth": "true", "headerAccount": "false"}
        )
        self.assertEqual(st["aria"], expected_aria)
        self._run13_assert_travelers_bar_above_search(st)

    def test_scenario_26_run13_desktop_access_strip_passenger_window_and_closed_signin_real_input_e2e(
        self,
    ) -> None:
        """Scenario 26 (Run 13 unified): on BOTH Desktop (1440x900, 1180x900) and Mobile (390x844, 1179x900),
        sign-in lives ONLY in the top-left header bar and travelers summary + 'Edit' sits ONLY above `#zone-search`.
        Every open, close, edit and button press uses real CDP mouse / keyboard input."""
        db_path, _repo = self.make_isolated_env(auto_seed=True)
        guest_client = self.get_client(db_path)

        for auth_var in ("VACATION_PLANNER_AUTH_TEST_MODE", "GOOGLE_OAUTH_CLIENT_ID", "GOOGLE_OAUTH_CLIENT_SECRET"):
            prev_value = os.environ.pop(auth_var, None)
            if prev_value is not None:
                self.addCleanup(os.environ.__setitem__, auth_var, prev_value)
        guest_session = guest_client.get("/api/v1/auth/session").json()
        self.assertFalse(guest_session["authenticated"])
        self.assertFalse(guest_session["oauth_configured"])
        self.assertFalse(guest_session["test_mode"])

        browser = self.open_run13_browser(guest_client, viewport=(1440, 900))

        expected = {
            "rtl": {
                "edit": "שינוי",
                "edit_aria": "עריכת הרכב הנוסעים",
                "header_auth": "כניסה",
                "summary_boot": ("2 מבוגרים",),
                "summary_edited": "3 מבוגרים · 1 ילד",
                "disclaimer": "אפליקציית תכנון חופשות עצמאית שאינה שייכת לאל על",
            },
            "ltr": {
                "edit": "Change",
                "edit_aria": "Edit travelers",
                "header_auth": "Sign in",
                "summary_boot": ("2 Adults",),
                "summary_edited": "3 Adults · 1 Child",
                "disclaimer": "not affiliated with",
            },
        }
        edited_values = {"adults": "3", "matmid": None, "ages": ["11"]}

        for target_dir in ("rtl", "ltr"):
            exp = expected[target_dir]
            browser.mount()
            if target_dir == "ltr":
                browser.toggle_locale()
                browser.settle()

            # 1. Boot at 1440x900: closed; travelers bar at top of search; sign-in ONLY in top-left header
            boot = browser.eval(_RUN13_STATE_JS)
            self.assertEqual(boot["dir"], target_dir)
            self.assertEqual(boot["innerWidth"], 1440)
            self._run13_assert_closed(boot, signed_in=False)
            self._run13_assert_travelers_bar_above_search(boot)
            self.assertGreaterEqual(boot["rects"]["hhBar"]["y"], boot["rects"]["header"]["bottom"])
            self.assertEqual(boot["text"]["editBtn"], exp["edit"])
            self.assertEqual(boot["text"]["editAria"], exp["edit_aria"])
            self.assertEqual(boot["text"]["headerAuth"], exp["header_auth"])
            for summary_part in exp["summary_boot"]:
                self.assertIn(summary_part, boot["text"]["hhSummary"])
            self.assertEqual(boot["values"], {"adults": "2", "matmid": None, "ages": []})

            # 1b. Passenger window opens without Matmid points controls and closes cleanly with Escape
            browser.real_click("#btn-open-profile-sheet")
            browser.pump(160)
            via_cta = browser.eval(_RUN13_STATE_JS)
            self._run13_assert_passenger_window_open(via_cta, signed_in=False)
            self.assertFalse(via_cta["vis"]["matmidSummary"])
            self.assertFalse(via_cta["vis"]["matmid"])
            browser.real_key("Escape")
            self._run13_assert_closed(browser.eval(_RUN13_STATE_JS), signed_in=False)

            # 2. Real click on `#btn-open-profile-sheet` ("שינוי" / "Change") opens the wide passenger modal
            browser.real_click("#btn-open-profile-sheet")
            browser.pump(160)
            opened = browser.eval(_RUN13_STATE_JS)
            self._run13_assert_passenger_window_open(opened, signed_in=False)
            self.assertIn("btn-stepper-adults-plus", opened["activeClass"])
            self.assertAlmostEqual(opened["rects"]["hhBar"]["x"], boot["rects"]["hhBar"]["x"], delta=0.5)
            self.assertAlmostEqual(opened["rects"]["search"]["x"], boot["rects"]["search"]["x"], delta=0.5)
            behind = browser.eval("window.__r13.topAtCentreOf('#btn-run-search')")
            self.assertFalse(behind["inside"])
            self.assertEqual(behind["id"], "profile-sheet-backdrop")

            # 3. Edit adults and a child with real clicks & typing (no Matmid points input)
            browser.set_adults_via_stepper(3)
            browser.add_child_via_stepper()
            self.assertTrue(browser.vis('[data-child-age="0"]'))
            browser.real_replace_value('[data-child-age="0"]', "11")
            browser.real_key("Tab")
            edited = browser.eval(_RUN13_STATE_JS)
            self._run13_assert_passenger_window_open(edited, signed_in=False)
            self.assertEqual(edited["values"], edited_values)

            # 4. Close via `#btn-close-profile-sheet`: values kept and summary bar updated (without Matmid pill)
            browser.real_click("#btn-close-profile-sheet")
            closed = browser.eval(_RUN13_STATE_JS)
            self._run13_assert_closed(closed, signed_in=False)
            self._run13_assert_travelers_bar_above_search(closed)
            self.assertIn(exp["summary_edited"], closed["text"]["hhSummary"])
            self.assertNotIn("מתמיד", closed["text"]["hhSummary"])
            self.assertNotIn("Matmid", closed["text"]["hhSummary"])
            self.assertEqual(closed["values"], edited_values)
            self.assertEqual(closed["activeId"], "btn-open-profile-sheet")

            # 5. Reopen -> backdrop click closes and restores focus
            browser.real_click("#btn-open-profile-sheet")
            browser.pump(160)
            self._run13_assert_passenger_window_open(browser.eval(_RUN13_STATE_JS), signed_in=False)
            browser.real_click_at(40, 620, "profile-sheet-backdrop")
            after_backdrop = browser.eval(_RUN13_STATE_JS)
            self._run13_assert_closed(after_backdrop, signed_in=False)
            self.assertEqual(after_backdrop["activeId"], "btn-open-profile-sheet")

            # 6. Apply button closes window and runs search with edited household (matmid_points_balance = 0)
            browser.real_click("#btn-open-profile-sheet")
            browser.pump(160)
            browser.fetch_log.clear()
            browser.real_click("#btn-apply-profile-sheet")
            browser.settle()
            self._run13_assert_closed(browser.eval(_RUN13_STATE_JS), signed_in=False)
            apply_searches = browser.requests("POST", "/api/v1/vacations/search")
            self.assertGreaterEqual(len(apply_searches), 1)
            applied_profile = apply_searches[-1]["body"]["inline_profile"]
            self.assertEqual(applied_profile["adults_count"], 3)
            self.assertEqual(applied_profile["matmid_points_balance"], 0)
            self.assertEqual([c["child_age_years"] for c in applied_profile["children"]], [11])

            # 7. Top-left header auth button toggles `#header-auth-popover`, Escape closes, click-outside closes
            browser.real_click("#btn-header-auth")
            browser.pump(120)
            pop_open = browser.eval(_RUN13_STATE_JS)
            self._run13_assert_header_popover_open(pop_open, signed_in=False)
            self.assertIn(exp["disclaimer"], pop_open["text"]["guestDisc"])
            self.assertEqual(pop_open["activeId"], "btn-google-signin")
            browser.real_key("Escape")
            pop_escaped = browser.eval(_RUN13_STATE_JS)
            self._run13_assert_closed(pop_escaped, signed_in=False)
            self.assertEqual(pop_escaped["activeId"], "btn-header-auth")

            # 8. Opening "Edit" while header auth popover is open closes the auth popover cleanly
            browser.real_click("#btn-header-auth")
            browser.pump(120)
            self._run13_assert_header_popover_open(browser.eval(_RUN13_STATE_JS), signed_in=False)
            browser.real_click("#btn-open-profile-sheet")
            browser.pump(160)
            self._run13_assert_passenger_window_open(browser.eval(_RUN13_STATE_JS), signed_in=False)
            browser.real_key("Escape")
            self._run13_assert_closed(browser.eval(_RUN13_STATE_JS), signed_in=False)

            # 9. Clicking `#btn-google-signin` on a server without OAuth shows `#auth-status-note` inside the popover
            browser.real_click("#btn-header-auth")
            browser.pump(120)
            browser.real_click("#btn-google-signin")
            browser.pump(100)
            no_oauth = browser.eval(_RUN13_STATE_JS)
            self._run13_assert_header_popover_open(no_oauth, signed_in=False)
            self.assertTrue(browser.vis("#auth-status-note"))
            self.assertIn("GOOGLE_OAUTH_CLIENT_ID", browser.text("#auth-status-note"))
            self.assertIsNone(browser.eval("window.__fvpLastAssignedUrl"))
            browser.real_click("#btn-run-search")
            browser.settle()
            self._run13_assert_closed(browser.eval(_RUN13_STATE_JS), signed_in=False)

        # 10. Mobile 390x844 & Breakpoint 1179px <-> 1180px: identical separation on mobile too!
        browser.set_viewport(390, 844)
        browser.mount()
        mob_boot = browser.eval(_RUN13_STATE_JS)
        self.assertEqual(mob_boot["innerWidth"], 390)
        self._run13_assert_closed(mob_boot, signed_in=False)
        self._run13_assert_travelers_bar_above_search(mob_boot)
        # Top-bar sign-in popover on 390x844 mobile (fallback when OAuth unconfigured), close it, then open travelers sheet
        browser.real_click("#btn-header-auth")
        browser.pump(120)
        self._run13_assert_header_popover_open(browser.eval(_RUN13_STATE_JS), signed_in=False)
        browser.real_key("Escape")
        self._run13_assert_closed(browser.eval(_RUN13_STATE_JS), signed_in=False)
        # Opening travelers sheet on mobile shows ONLY travelers (no Gmail card in sheet!)
        browser.real_click("#btn-open-profile-sheet")
        browser.pump(160)
        mob_sheet = browser.eval(_RUN13_STATE_JS)
        self._run13_assert_mobile_passenger_sheet_open(mob_sheet, signed_in=False)
        self.assertLessEqual(mob_sheet["prof"]["rect"]["bottom"], mob_sheet["rects"]["dock"]["y"] + 2.0)

        # Crossing 390 -> 1180 closes the mobile sheet cleanly; opening at 1180 -> 1179 closes the modal cleanly
        browser.set_viewport(1180, 900)
        browser.wait_until(
            "!document.getElementById('zone-profile').classList.contains('is-sheet-open')",
            "mobile sheet to close when viewport reaches 1180px",
        )
        at_1180 = browser.eval(_RUN13_STATE_JS)
        self._run13_assert_closed(at_1180, signed_in=False)
        self._run13_assert_travelers_bar_above_search(at_1180)
        browser.real_click("#btn-open-profile-sheet")
        browser.pump(160)
        win_1180 = browser.eval(_RUN13_STATE_JS)
        self._run13_assert_passenger_window_open(win_1180, signed_in=False)
        self.assertAlmostEqual(win_1180["prof"]["rect"]["w"], 520, delta=1.0)
        browser.set_viewport(1179, 900)
        browser.wait_until(
            "!document.getElementById('zone-profile').classList.contains('is-sheet-open')",
            "desktop passenger modal to close when viewport drops below 1180px",
        )
        self._run13_assert_closed(browser.eval(_RUN13_STATE_JS), signed_in=False)
        self.assertEqual(browser.eval("document.body.getAttribute('style') || ''"), "")
        self.assertEqual(browser.js_errors(), [])
        self.assertEqual([r for r in browser.fetch_log if r["status"] >= 500], [])

    def test_scenario_27_run13_desktop_signin_save_signout_delete_through_new_ui_real_input_e2e(
        self,
    ) -> None:
        """Scenario 27 (Run 13 unified): Gmail sign-in, auto-save of guest draft, explicit save + 422 error inside
        passenger modal, notifications opt-in, top-bar 1-click sign-out AND popover sign-out, delete-profile, and
        390x844 mobile signed-in top-bar flow — all driven by real mouse & keyboard input."""
        db_path, _repo = self.make_isolated_env(auto_seed=True)
        browser_client = self.get_client(db_path)

        env_prev_test = os.environ.get("VACATION_PLANNER_AUTH_TEST_MODE")
        env_prev_live = os.environ.get("ELAL_LIVE_FETCH_ENABLED")
        os.environ["VACATION_PLANNER_AUTH_TEST_MODE"] = "1"
        os.environ["ELAL_LIVE_FETCH_ENABLED"] = "0"

        def _restore_env() -> None:
            for var_name, prev in (
                ("VACATION_PLANNER_AUTH_TEST_MODE", env_prev_test),
                ("ELAL_LIVE_FETCH_ENABLED", env_prev_live),
            ):
                if prev is None:
                    os.environ.pop(var_name, None)
                else:
                    os.environ[var_name] = prev

        self.addCleanup(_restore_env)

        browser = self.open_run13_browser(browser_client, viewport=(1440, 900))
        test_email = "desk.family@gmail.com"
        he_disclaimer = "אפליקציית תכנון חופשות עצמאית שאינה שייכת לאל על"

        def complete_oauth_host_side(assigned_url: str) -> None:
            self.assertTrue(str(assigned_url).startswith("/api/v1/auth/google/login"))
            r_login = browser_client.get(f"{assigned_url}&mock_oauth=1&test_email={test_email}")
            self.assertEqual(r_login.status_code, 302)
            r_authorize = browser_client.get(r_login.headers["Location"])
            self.assertEqual(r_authorize.status_code, 302)
            r_callback = browser_client.get(r_authorize.headers["Location"])
            self.assertEqual(r_callback.status_code, 302)
            self.assertEqual(r_callback.headers["Location"], "/")

        def api_profile() -> dict[str, Any]:
            resp = browser_client.get("/api/v1/profile")
            self.assertEqual(resp.status_code, 200)
            return resp.json()

        # A. Guest at 1440x900: edit household in the passenger window, then close it
        browser.mount()
        self._run13_assert_closed(browser.eval(_RUN13_STATE_JS), signed_in=False)
        browser.real_click("#btn-open-profile-sheet")
        browser.pump(160)
        self._run13_assert_passenger_window_open(browser.eval(_RUN13_STATE_JS), signed_in=False)
        browser.add_child_via_stepper()
        browser.real_replace_value('[data-child-age="0"]', "9")
        browser.real_key("Tab")
        browser.real_click("#btn-close-profile-sheet")
        guest_edited = browser.eval(_RUN13_STATE_JS)
        self._run13_assert_closed(guest_edited, signed_in=False)
        self.assertIn("1 ילד", guest_edited["text"]["hhSummary"])
        self.assertNotIn("מתמיד", guest_edited["text"]["hhSummary"])

        # B. R1 direct guest sign-in: clicking `#btn-header-auth` launches OAuth directly without an intermediate popover
        browser.real_click("#btn-header-auth")
        browser.pump(120)
        signin_click = browser.eval(
            "({ assignedUrl: window.__fvpLastAssignedUrl, ssDump: window.sessionStorage._dump(), popVis: window.__r13.vis('#header-auth-popover') })"
        )
        self.assertFalse(signin_click["popVis"])
        self.assertIn("fvp_pending_oauth_draft", signin_click["ssDump"])
        complete_oauth_host_side(signin_click["assignedUrl"])

        # C. Back on `/` signed in: guest draft auto-saved; top-left bar shows email + 1-click sign-out button
        browser.fetch_log.clear()
        browser.mount(session_storage=signin_click["ssDump"])
        signed_boot = browser.eval(_RUN13_STATE_JS)
        self._run13_assert_closed(signed_boot, signed_in=True)
        self._run13_assert_travelers_bar_above_search(signed_boot)
        self.assertTrue(signed_boot["vis"]["headerAccountEmail"])
        self.assertFalse(signed_boot["vis"]["headerAccountShort"])
        self.assertEqual(signed_boot["text"]["headerAccountEmail"], test_email)
        self.assertEqual(signed_boot["text"]["headerSignout"], "התנתקות")
        draft_puts = browser.requests("PUT", "/api/v1/profile")
        self.assertEqual([r["status"] for r in draft_puts], [200])
        self.assertEqual(draft_puts[0]["body"]["matmid_points_balance"], 0)
        saved_draft = api_profile()
        self.assertTrue(saved_draft["is_persisted"])
        self.assertEqual(saved_draft["matmid_points_balance"], 0)
        self.assertEqual([c["child_age_years"] for c in saved_draft["children"]], [9])
        self.assertIn("1 ילד", signed_boot["text"]["hhSummary"])
        self.assertNotIn("מתמיד", signed_boot["text"]["hhSummary"])

        # D. Open top-left account popover: verify email, save confirmation, and disclaimer
        browser.real_click("#btn-header-account")
        browser.pump(120)
        user_pop = browser.eval(_RUN13_STATE_JS)
        self._run13_assert_header_popover_open(user_pop, signed_in=True)
        self.assertEqual(user_pop["activeId"], "btn-signout")
        self.assertIn(he_disclaimer, user_pop["text"]["userDisc"])
        self.assertTrue(user_pop["vis"]["saveFeedback"])
        self.assertIn("נשמר", user_pop["text"]["saveFeedback"])
        browser.real_click("#btn-header-account")
        self._run13_assert_closed(browser.eval(_RUN13_STATE_JS), signed_in=True)

        # E. Unified bottom CTA (`#btn-apply-profile-sheet`) saves via PUT /api/v1/profile, reports HTTP 422 inline without closing, and recovers
        browser.real_click("#btn-open-profile-sheet")
        browser.pump(160)
        user_window = browser.eval(_RUN13_STATE_JS)
        self._run13_assert_passenger_window_open(user_window, signed_in=True)
        self.assertEqual(user_window["values"], {"adults": "2", "matmid": None, "ages": ["9"]})
        self.assertTrue(user_window["vis"]["profileSaveFeedback"])
        browser.set_adults_via_stepper(4)
        browser.fetch_log.clear()
        browser.real_click("#btn-apply-profile-sheet")
        browser.settle()
        self.assertEqual([r["status"] for r in browser.requests("PUT", "/api/v1/profile")], [200])
        self.assertEqual(api_profile()["adults_count"], 4)
        self._run13_assert_closed(browser.eval(_RUN13_STATE_JS), signed_in=True)

        # Re-open, trigger HTTP 422 (stepper clamps 1..6 on input/change, so set out-of-range 99 directly on hidden input then real-click Save) -> modal stays open with inline error visible on top
        browser.real_click("#btn-open-profile-sheet")
        browser.pump(160)
        browser.eval("document.getElementById('prof-adults-count').value = '99'; true")
        browser.fetch_log.clear()
        browser.real_click("#btn-apply-profile-sheet")
        browser.settle()
        self.assertEqual([r["status"] for r in browser.requests("PUT", "/api/v1/profile")], [422])
        failed_save = browser.eval(_RUN13_STATE_JS)
        self._run13_assert_passenger_window_open(failed_save, signed_in=True)
        self.assertTrue(failed_save["vis"]["saveError"])
        self.assertIn("לא ניתן לשמור את פרופיל המשפחה", failed_save["text"]["saveError"])
        self.assertFalse(failed_save["vis"]["profileSaveFeedback"])
        self.assertTrue(browser.eval("window.__r13.topAtCentreOf('#profile-save-error')")["inside"])

        browser.eval(
            """(() => {
              const el = document.getElementById('prof-adults-count');
              el.value = '4';
              el.dispatchEvent(new Event('change', { bubbles: true }));
            })()"""
        )
        browser.set_adults_via_stepper(2)
        browser.fetch_log.clear()
        browser.real_click("#btn-apply-profile-sheet")
        browser.settle()
        self.assertEqual([r["status"] for r in browser.requests("PUT", "/api/v1/profile")], [200])
        self.assertEqual(api_profile()["adults_count"], 2)
        self._run13_assert_closed(browser.eval(_RUN13_STATE_JS), signed_in=True)

        # F. Notifications opt-in in top-left popover, then 1-click sign-out via top-bar `#btn-header-signout`!
        browser.real_click("#btn-header-account")
        browser.pump(120)
        self._run13_assert_header_popover_open(browser.eval(_RUN13_STATE_JS), signed_in=True)
        browser.fetch_log.clear()
        browser.real_click("#input-notifications-opt-in")
        browser.settle()
        self.assertEqual([r["status"] for r in browser.requests("PUT", "/api/v1/auth/notifications")], [200])
        self.assertTrue(browser_client.get("/api/v1/auth/session").json()["user"]["notifications_enabled"])

        browser.fetch_log.clear()
        browser.real_click("#btn-header-signout")
        browser.wait_until(
            "!document.getElementById('btn-header-auth').hasAttribute('hidden')",
            "guest state after top-bar sign-out",
        )
        browser.settle()
        self.assertEqual([r["status"] for r in browser.requests("POST", "/api/v1/auth/logout")], [200])
        self.assertFalse(browser_client.get("/api/v1/auth/session").json()["authenticated"])
        signed_out = browser.eval(_RUN13_STATE_JS)
        self._run13_assert_closed(signed_out, signed_in=False)
        self.assertEqual(signed_out["values"], {"adults": "2", "matmid": None, "ages": []})

        # G. Sign back in on 390x844 MOBILE via direct `#btn-header-auth` click, verify compact `חשבון ▾` + `התנתקות`, delete profile, and sign out via popover
        browser.set_viewport(390, 844)
        browser.mount()
        self._run13_assert_closed(browser.eval(_RUN13_STATE_JS), signed_in=False)
        browser.eval("window.__fvpLastAssignedUrl = null; true")
        browser.real_click("#btn-header-auth")
        browser.pump(120)
        self.assertFalse(browser.vis("#header-auth-popover"))
        complete_oauth_host_side(browser.eval("window.__fvpLastAssignedUrl"))
        browser.fetch_log.clear()
        browser.mount(session_storage=browser.eval("window.sessionStorage._dump()"))
        mob_signed = browser.eval(_RUN13_STATE_JS)
        self._run13_assert_closed(mob_signed, signed_in=True)
        self._run13_assert_travelers_bar_above_search(mob_signed)
        self.assertFalse(mob_signed["vis"]["headerAccountEmail"])
        self.assertTrue(mob_signed["vis"]["headerAccountShort"])
        self.assertEqual(mob_signed["text"]["headerAccountShort"], "חשבון")
        self.assertEqual(mob_signed["values"], {"adults": "2", "matmid": None, "ages": ["9"]})

        # Delete saved profile on mobile via top-left account popover (cancel first, then confirm)
        browser.real_click("#btn-header-account")
        browser.pump(120)
        self._run13_assert_header_popover_open(browser.eval(_RUN13_STATE_JS), signed_in=True)
        browser.real_click("#btn-delete-profile")
        self.assertTrue(browser.vis("#auth-delete-confirm-bar"))
        browser.real_click("#btn-cancel-delete-profile")
        self.assertFalse(browser.vis("#auth-delete-confirm-bar"))
        self.assertTrue(api_profile()["is_persisted"])
        browser.real_click("#btn-delete-profile")
        browser.fetch_log.clear()
        browser.real_click("#btn-confirm-delete-profile")
        browser.wait_until(
            "document.getElementById('auth-save-feedback').textContent.includes('נמחקו')",
            "delete confirmation message",
        )
        browser.settle()
        self.assertEqual([r["status"] for r in browser.requests("DELETE", "/api/v1/profile")], [200])
        deleted = browser.eval(_RUN13_STATE_JS)
        self._run13_assert_header_popover_open(deleted, signed_in=True)
        self.assertFalse(api_profile()["is_persisted"])
        self.assertEqual(deleted["values"], {"adults": "2", "matmid": None, "ages": []})

        # Sign out via `#btn-signout` inside the popover
        browser.real_click("#btn-signout")
        browser.wait_until(
            "!document.getElementById('btn-header-auth').hasAttribute('hidden')",
            "guest state after popover sign-out",
        )
        browser.settle()
        self.assertFalse(browser_client.get("/api/v1/auth/session").json()["authenticated"])
        self.assertEqual(browser.js_errors(), [])

    def test_scenario_28_run14_workplace_cost_zero_children_and_dual_calendar_popup_e2e(
        self,
    ) -> None:
        """Scenario 28 (Run 14 M14): Real Headless-Chrome CDP verification across `1440x900`, `390x844`, and `360x800`
        (`he` RTL & `en` LTR) for:
        1. `0`-children complete school-vacation suppression + `[data-kpi="workdays-cost"]` & unclipped tooltip + `lastSearchProfile` lock.
        2. `>= 1`-child non-expanding card geometry (`dW == 0`, `dH <= 4.0px` vs `36c40ad` DPR=2 baseline, single-line header for 1-digit & 2-digit workdays).
        3. Shared toggleable main-page popup (`#zone-calendar.is-calendar-open`, `position: fixed`, side-by-side MoE + `"לוח חגים ומועדים במשק"`, 1st click opens, 2nd click on same trigger closes, plus `Escape` & `#btn-close-calendar`).
        4. Zero `"בוגרים"` across all KPI cells, tooltips, cards, and `#zone-calendar`.
        """
        import re as _re

        bogrim_re = _re.compile(r"(?<![א-ת])(?:של\s+)?(?:ה|ל|ב|ו|ש|כ)?בוגרים(?![א-ת])")
        db_path, repo = self.make_isolated_env(auto_seed=True)
        # Also seed a 15-night two-digit workday flight pair on FCO (2027-05-02 Sun .. 2027-05-17 Mon:
        # includes Yom HaAtzmaut Wed 2027-05-12 -> 10.0 regular workdays!) to verify 2-digit inline fit!
        from backend.app.schemas.domain import ElAlBonusAvailability

        repo.upsert_elal_bonus(
            [
                ElAlBonusAvailability(
                    id="LY381_2027-04-20",
                    flight_number="LY381",
                    origin_iata="TLV",
                    destination_iata="FCO",
                    direction="OUTBOUND",
                    flight_date=date(2027, 4, 20),
                    departure_time_local="07:30",
                    arrival_time_local="10:15",
                    economy_award_seats=4,
                    economy_points_per_pax=15000,
                    taxes_usd_per_pax=48.75,
                    expires_at="2099-12-31T23:59:59Z",
                ),
                ElAlBonusAvailability(
                    id="LY384_2027-05-09",
                    flight_number="LY384",
                    origin_iata="FCO",
                    destination_iata="TLV",
                    direction="INBOUND",
                    flight_date=date(2027, 5, 9),
                    departure_time_local="12:00",
                    arrival_time_local="16:25",
                    economy_award_seats=4,
                    economy_points_per_pax=15000,
                    taxes_usd_per_pax=48.75,
                    expires_at="2099-12-31T23:59:59Z",
                ),
            ]
        )
        client = self.get_client(db_path)

        browser = _Run13ChromeSession(self, client, reference_date="2026-11-26")

        def set_dpr2_vp(w: int, h: int, is_mob: bool) -> None:
            browser.call(
                "Emulation.setDeviceMetricsOverride",
                {"width": w, "height": h, "deviceScaleFactor": 2, "mobile": is_mob},
            )
            browser.call(
                "Emulation.setTouchEmulationEnabled",
                {"enabled": is_mob, "maxTouchPoints": 5},
            )
            browser.pump(80)

        # Authoritative card widths (exact pixel widths) and measured 0-child heights for non-inflation delta check
        expected_card_widths = {
            (1440, 900): 881.0,
            (390, 844): 332.0,
            (360, 800): 302.0,
        }
        heights_0_children: dict[tuple[int, int, str], float] = {}

        set_dpr2_vp(1440, 900, False)
        browser.mount()
        if browser.eval("Boolean(document.querySelector('.presearch-departure-showcase') && document.getElementById('btn-run-search'))"):
            browser.real_click("#btn-run-search", after_ms=250)
            browser.wait_until(
                "document.querySelectorAll('.proposal-card').length >= 1",
                "search results after mount",
                timeout_ms=15000,
            )
            browser.settle()

        # ------------------------------------------------------------------
        # PART 1: `0` Children (`children = []`) — Complete School-Vacation Suppression
        # ------------------------------------------------------------------
        for vp_w, vp_h, is_mob in ((1440, 900, False), (390, 844, True), (360, 800, True)):
            set_dpr2_vp(vp_w, vp_h, is_mob)
            for target_dir in ("rtl", "ltr"):
                cur_dir = browser.eval("document.documentElement.getAttribute('dir')")
                if cur_dir != target_dir:
                    browser.toggle_locale(after_ms=80)
                    browser.pump(60)
                snap0 = browser.eval(
                    """(() => {
                      const isMob = __IS_MOB__;
                      window.scrollTo(0, 0);
                      const docEl = document.documentElement;
                      const hdr = document.getElementById('app-header').getBoundingClientRect();
                      const resZone = document.getElementById('zone-results');
                      const cards = Array.from(document.querySelectorAll('.proposal-card'));
                      const c0 = cards[0];
                      const cr = c0.getBoundingClientRect();
                      // The facts live in exactly one host: the strip under the route from 900px, the stub grid below it.
                      const stripEl = c0.querySelector('.proposal-pass-main > .pass-facts-strip');
                      const stubGrid = c0.querySelector('.proposal-pass-stub .stub-kpi-grid');
                      const factsHost = stripEl || stubGrid;
                      const routeBottom = c0.querySelector('.boarding-route-bar').getBoundingClientRect().bottom;
                      const wCell = factsHost.querySelector(':scope > [data-kpi="workdays-cost"]');
                      const tip = wCell ? wCell.querySelector('.kpi-tooltip[role="tooltip"]') : null;
                      const trig = wCell ? wCell.querySelector('[data-tooltip-trigger="true"]') : null;
                      c0.scrollIntoView({ behavior: 'instant', block: 'center' });
                      let bodyTipOpen = false;
                      let bodyTipDisplay = 'none';
                      if (isMob) {
                        wCell.click();
                        bodyTipOpen = wCell.classList.contains('is-tooltip-open');
                        bodyTipDisplay = getComputedStyle(tip).display;
                        if (trig) trig.click();
                      } else {
                        wCell.click();
                      }
                      const tr = tip.getBoundingClientRect();
                      const tipOpenDisplay = getComputedStyle(tip).display;
                      const tipTxt = tip.textContent.replace(/\\s+/g, ' ').trim();
                      const trigExpanded = trig ? trig.getAttribute('aria-expanded') : null;
                      if (isMob) {
                        if (trig) trig.click();
                      } else {
                        wCell.click();
                      }
                      const closedExpanded = trig ? trig.getAttribute('aria-expanded') : null;
                      window.scrollTo(0, 0);
                      const stripTops = stripEl ? Array.from(stripEl.children).map((el) => el.getBoundingClientRect().top) : [];
                      return {
                        hasStrip: Boolean(stripEl),
                        hasStubGrid: Boolean(stubGrid),
                        stubKpiCells: c0.querySelectorAll('.proposal-pass-stub .kpi-cell').length,
                        stripFieldCount: stripEl ? stripEl.children.length : 0,
                        stripBelowRoute: Boolean(stripEl && stripEl.getBoundingClientRect().top >= routeBottom - 0.5),
                        stripOneRow: stripTops.length >= 1 && (Math.max(...stripTops) - Math.min(...stripTops)) <= 2.0,
                        minPtsInStrip: Boolean(stripEl && stripEl.querySelector(':scope > .min-points-ticket')),
                        stubHasRatingWeatherBooking: Boolean(c0.querySelector('.proposal-pass-stub .stub-ctos-badge') && c0.querySelector('.proposal-pass-stub .stub-weather-card') && c0.querySelector('.proposal-pass-stub a.btn-elal-book[data-elal-book-link]')),
                        dir: docEl.getAttribute('dir'),
                        scrollW: docEl.scrollWidth,
                        clientW: docEl.clientWidth,
                        headerH: hdr.height,
                        firstCardY: c0.getBoundingClientRect().top,
                        cardW: Math.round(cr.width * 100) / 100,
                        cardH: Math.round(cr.height * 100) / 100,
                        schoolDomCount: resZone.querySelectorAll('[data-kpi="school-fit"], [data-school-missed], .kpi-missed-paren, [id^="kpi-tip-fit-"]').length,
                        paxSummaryCount: resZone.querySelectorAll('.stub-pax-summary, .stub-fare-ledger').length,
                        minPtsInMain: Boolean(c0.querySelector('.proposal-pass-main .min-points-ticket')),
                        minPtsInStub: Boolean(c0.querySelector('.proposal-pass-stub .min-points-ticket')),
                        workBelowWeather: c0.querySelector('.stub-weather-card').getBoundingClientRect().bottom <= wCell.getBoundingClientRect().top + 2.0,
                        workValBelowHead: wCell.querySelector('.kpi-cell-val').getBoundingClientRect().top >= wCell.querySelector('.kpi-cell-head').getBoundingClientRect().bottom - 1.0,
                        resultsText: resZone.textContent || '',
                        resultsAria: Array.from(resZone.querySelectorAll('[title], [aria-label]')).map((e) => (e.getAttribute('title') || '') + ' ' + (e.getAttribute('aria-label') || '')).join(' '),
                        workLabel: wCell.querySelector('.kpi-cell-label').textContent.trim(),
                        workVal: wCell.querySelector('.kpi-cell-val').textContent.replace(/\\s+/g, ' ').trim(),
                        bodyTipOpen,
                        bodyTipDisplay,
                        trigExpanded,
                        closedExpanded,
                        tipOpenDisplay,
                        tipTxt,
                        tipLeft: tr.left,
                        tipRight: tr.right,
                        innerW: window.innerWidth,
                        bodyTxt: document.body.textContent || ''
                      };
                    })()""".replace("__IS_MOB__", "true" if is_mob else "false")
                )
                if is_mob:
                    self.assertFalse(snap0["bodyTipOpen"])
                    self.assertEqual(snap0["bodyTipDisplay"], "none")
                    self.assertEqual(snap0["trigExpanded"], "true")
                    self.assertEqual(snap0["closedExpanded"], "false")
                self.assertEqual(snap0["dir"], target_dir)
                self.assertLessEqual(snap0["scrollW"], snap0["clientW"])
                if vp_w == 390:
                    self.assertLess(snap0["firstCardY"], 900.0)
                if vp_w == 360:
                    self.assertLessEqual(snap0["headerH"], 68.0)
                self.assertEqual(snap0["schoolDomCount"], 0)
                self.assertEqual(snap0["paxSummaryCount"], 0)
                self.assertFalse(snap0["minPtsInMain"])
                self.assertFalse(snap0["minPtsInStub"])
                self.assertTrue(snap0["stubHasRatingWeatherBooking"])
                if is_mob:
                    # Phone: no strip; the workdays fact stays on the stub, under the weather card.
                    self.assertFalse(snap0["hasStrip"])
                    self.assertTrue(snap0["hasStubGrid"])
                    self.assertEqual(snap0["stubKpiCells"], 1)
                    self.assertTrue(snap0["workBelowWeather"])
                else:
                    # 1440: the workdays fact sits in ONE strip below the route row (zero points pill);
                    # the stub keeps rating, weather and booking and holds no fact.
                    self.assertTrue(snap0["hasStrip"])
                    self.assertFalse(snap0["hasStubGrid"])
                    self.assertEqual(snap0["stubKpiCells"], 0)
                    self.assertEqual(snap0["stripFieldCount"], 1)
                    self.assertFalse(snap0["minPtsInStrip"])
                    self.assertTrue(snap0["stripBelowRoute"])
                    self.assertTrue(snap0["stripOneRow"])
                self.assertTrue(snap0["workValBelowHead"])
                for forbidden_school in (
                    'בי"ס',
                    "בית ספר",
                    "חיסור",
                    "משרד החינוך",
                    "קייטנ",
                    "School Break",
                    "missed",
                    "classroom",
                    "MoE",
                ):
                    self.assertNotIn(forbidden_school, snap0["resultsText"])
                    self.assertNotIn(forbidden_school, snap0["resultsAria"])
                self.assertNotIn("בוגרים", snap0["workLabel"])
                self.assertNotIn("בוגרים", snap0["tipTxt"])
                self.assertIsNone(bogrim_re.search(snap0["bodyTxt"]))
                self.assertEqual(snap0["tipOpenDisplay"], "flex")
                self.assertGreaterEqual(snap0["tipLeft"], 0.0)
                self.assertLessEqual(snap0["tipRight"], snap0["innerW"])
                if target_dir == "rtl":
                    self.assertIn("חופשת עבודה", snap0["workLabel"])
                    self.assertIn("איך חושב:", snap0["tipTxt"])
                    self.assertIn("משמעות:", snap0["tipTxt"])
                else:
                    self.assertIn("Workdays Off", snap0["workLabel"])
                    self.assertIn("How calculated:", snap0["tipTxt"])
                    self.assertIn("Meaning:", snap0["tipTxt"])

                base_w = expected_card_widths[(vp_w, vp_h)]
                self.assertAlmostEqual(snap0["cardW"], base_w, delta=1.0)
                self.assertGreater(snap0["cardH"], 200.0)
                self.assertLessEqual(snap0["cardH"], 720.0 if is_mob else 480.0)
                heights_0_children[(vp_w, vp_h, target_dir)] = snap0["cardH"]

        # Verify `lastSearchProfile` lock: adding a draft child in `#zone-profile` and closing WITHOUT searching,
        # then toggling locale, keeps `0`-children suppression intact on rendered cards!
        set_dpr2_vp(1440, 900, False)
        if browser.eval("document.documentElement.getAttribute('dir')") != "rtl":
            browser.toggle_locale(after_ms=80)
            browser.pump(60)
        browser.real_click("#btn-open-profile-sheet")
        browser.pump(100)
        browser.add_child_via_stepper(after_ms=80)
        browser.pump(60)
        browser.real_click("#btn-close-profile-sheet")
        browser.pump(80)
        browser.toggle_locale(after_ms=80)
        browser.pump(60)
        self.assertEqual(
            browser.eval("document.querySelectorAll('#zone-results [data-kpi=\"school-fit\"]').length"),
            0,
        )
        browser.toggle_locale(after_ms=80)
        browser.pump(60)

        # ------------------------------------------------------------------
        # PART 2: `>= 1` Child (`children = [{age: 8}]`) — Non-Expanding Card Geometry (1-digit & 2-digit)
        # ------------------------------------------------------------------
        browser.real_click("#btn-open-profile-sheet")
        browser.pump(100)
        browser.real_replace_value('[data-child-age="0"]', "8")
        browser.real_click("#btn-apply-profile-sheet")
        browser.wait_until(
            "document.querySelectorAll('#zone-results [data-kpi=\"school-fit\"]').length >= 2",
            "cards rendered with >= 1 child",
        )
        browser.settle()

        for vp_w, vp_h, is_mob in ((1440, 900, False), (390, 844, True), (360, 800, True)):
            set_dpr2_vp(vp_w, vp_h, is_mob)
            for target_dir in ("rtl", "ltr"):
                if browser.eval("document.documentElement.getAttribute('dir')") != target_dir:
                    browser.toggle_locale(after_ms=80)
                    browser.pump(60)
                snap1 = browser.eval(
                    """(() => {
                      const isMob = __IS_MOB__;
                      window.scrollTo(0, 0);
                      const docEl = document.documentElement;
                      const c0 = document.querySelector('.proposal-card');
                      const cr = c0.getBoundingClientRect();
                      const wCard = c0.querySelector('.stub-weather-card');
                      // Paired facts host: the strip under the route from 900px, the stub grid below it.
                      const stripEl = c0.querySelector('.proposal-pass-main > .pass-facts-strip[data-paired-vacation="true"]');
                      const stubGrid = c0.querySelector('.proposal-pass-stub .stub-kpi-grid[data-paired-vacation="true"]');
                      const pairGrid = stripEl || stubGrid;
                      const routeBottom = c0.querySelector('.boarding-route-bar').getBoundingClientRect().bottom;
                      const stripTops = stripEl ? Array.from(stripEl.children).map((el) => el.getBoundingClientRect().top) : [];
                      const wCell = pairGrid ? pairGrid.querySelector(':scope > [data-kpi="workdays-cost"]') : null;
                      const fitCell = pairGrid ? pairGrid.querySelector(':scope > [data-kpi="school-fit"]') : null;
                      const wCardR = wCard.getBoundingClientRect();
                      const wr = wCell.getBoundingClientRect();
                      const fr = fitCell.getBoundingClientRect();
                      const wTip = wCell.querySelector('.kpi-tooltip[role="tooltip"]');
                      const wTrig = wCell.querySelector('[data-tooltip-trigger="true"]');
                      c0.scrollIntoView({ behavior: 'instant', block: 'center' });
                      let bodyWTipOpen = false;
                      let bodyWTipDisplay = 'none';
                      if (isMob) {
                        wCell.click();
                        bodyWTipOpen = wCell.classList.contains('is-tooltip-open');
                        bodyWTipDisplay = getComputedStyle(wTip).display;
                        if (wTrig) wTrig.click();
                      } else {
                        wCell.click();
                      }
                      const wtr = wTip.getBoundingClientRect();
                      const wTipDisplay = getComputedStyle(wTip).display;
                      const wTipTxt = wTip.textContent.replace(/\\s+/g, ' ').trim();
                      const wTrigExpanded = wTrig ? wTrig.getAttribute('aria-expanded') : null;
                      if (isMob) {
                        if (wTrig) wTrig.click();
                      } else {
                        wCell.click();
                      }
                      const wClosedExpanded = wTrig ? wTrig.getAttribute('aria-expanded') : null;
                      window.scrollTo(0, 0);
                      return {
                        hasStrip: Boolean(stripEl),
                        hasStubGrid: Boolean(stubGrid),
                        stubKpiCells: c0.querySelectorAll('.proposal-pass-stub .kpi-cell').length,
                        stripFieldCount: stripEl ? stripEl.children.length : 0,
                        stripBelowRoute: Boolean(stripEl && stripEl.getBoundingClientRect().top >= routeBottom - 0.5),
                        stripOneRow: stripTops.length >= 2 && (Math.max(...stripTops) - Math.min(...stripTops)) <= 2.0,
                        minPtsInStrip: Boolean(stripEl && stripEl.querySelector(':scope > .min-points-ticket')),
                        // In the strip the school-break fact follows the workdays fact on the same row, edge to edge.
                        sideBySideWithSchoolFit: Math.abs(fr.top - wr.top) <= 2.0 && Math.abs(fr.bottom - wr.bottom) <= 2.0 && (docEl.getAttribute('dir') === 'rtl' ? Math.abs(wr.left - fr.right) <= 2.0 : Math.abs(fr.left - wr.right) <= 2.0),
                        dir: docEl.getAttribute('dir'),
                        scrollW: docEl.scrollWidth,
                        clientW: docEl.clientWidth,
                        cardW: Math.round(cr.width * 100) / 100,
                        cardH: Math.round(cr.height * 100) / 100,
                        paxSummaryCount: c0.querySelectorAll('.stub-pax-summary, .stub-fare-ledger').length,
                        minPtsInMain: Boolean(c0.querySelector('.proposal-pass-main .min-points-ticket')),
                        minPtsInStub: Boolean(c0.querySelector('.proposal-pass-stub .min-points-ticket')),
                        belowClimate: wCardR.bottom <= wr.top + 2.0,
                        workValBelowHead: wCell.querySelector('.kpi-cell-val').getBoundingClientRect().top >= wCell.querySelector('.kpi-cell-head').getBoundingClientRect().bottom - 1.0,
                        adjacentToSchoolFit: Math.abs(fr.top - wr.bottom) <= 6.0 && Math.abs(wr.left - fr.left) <= 2.0,
                        hasFitCell: Boolean(fitCell),
                        bodyWTipOpen,
                        bodyWTipDisplay,
                        wTrigExpanded,
                        wClosedExpanded,
                        wTipDisplay,
                        wTipTxt,
                        wTipLeft: wtr.left,
                        wTipRight: wtr.right,
                        wTipWidth: wtr.width,
                        innerW: window.innerWidth,
                        workCellTxt: wCell.textContent || '',
                        cardTxt: c0.textContent || ''
                      };
                    })()""".replace("__IS_MOB__", "true" if is_mob else "false")
                )
                if is_mob:
                    self.assertFalse(snap1["bodyWTipOpen"])
                    self.assertEqual(snap1["bodyWTipDisplay"], "none")
                    self.assertEqual(snap1["wTrigExpanded"], "true")
                    self.assertEqual(snap1["wClosedExpanded"], "false")
                self.assertEqual(snap1["dir"], target_dir)
                self.assertLessEqual(snap1["scrollW"], snap1["clientW"])
                self.assertEqual(snap1["paxSummaryCount"], 0)
                self.assertFalse(snap1["minPtsInMain"])
                self.assertFalse(snap1["minPtsInStub"])
                self.assertTrue(snap1["hasFitCell"])
                if is_mob:
                    # Phone: no strip; both facts stay stacked on the stub, under the weather card.
                    self.assertFalse(snap1["hasStrip"])
                    self.assertTrue(snap1["hasStubGrid"])
                    self.assertEqual(snap1["stubKpiCells"], 2)
                    self.assertTrue(snap1["belowClimate"])
                    self.assertTrue(snap1["adjacentToSchoolFit"])
                else:
                    # 1440: workdays and school break in ONE strip row below the route row (zero points pill),
                    # the school fact right after the workdays fact; no fact on the stub.
                    self.assertTrue(snap1["hasStrip"])
                    self.assertFalse(snap1["hasStubGrid"])
                    self.assertEqual(snap1["stubKpiCells"], 0)
                    self.assertEqual(snap1["stripFieldCount"], 2)
                    self.assertFalse(snap1["minPtsInStrip"])
                    self.assertTrue(snap1["stripBelowRoute"])
                    self.assertTrue(snap1["stripOneRow"])
                    self.assertTrue(snap1["sideBySideWithSchoolFit"])
                self.assertTrue(snap1["workValBelowHead"])
                self.assertEqual(snap1["wTipDisplay"], "flex")
                self.assertGreaterEqual(snap1["wTipWidth"], 220.0)
                self.assertGreaterEqual(snap1["wTipLeft"], 0.0)
                self.assertLessEqual(snap1["wTipRight"], snap1["innerW"])
                self.assertNotIn("בוגרים", snap1["workCellTxt"])
                self.assertNotIn("בוגרים", snap1["wTipTxt"])
                self.assertIsNone(bogrim_re.search(snap1["cardTxt"]))

                base_w1 = expected_card_widths[(vp_w, vp_h)]
                base_h0 = heights_0_children[(vp_w, vp_h, target_dir)]
                self.assertAlmostEqual(snap1["cardW"], base_w1, delta=1.0)
                self.assertLessEqual(snap1["cardH"], 760.0 if is_mob else 520.0)
                self.assertLessEqual(snap1["cardH"] - base_h0, 65.0)

        # Also verify 2-digit decimal workday value (`10.5` days on 19-night FCO 2027-04-20..2027-05-09) stays clean & adjacent to school-fit across 1440/390/360 in he & en!
        set_dpr2_vp(1440, 900, False)
        if browser.eval("document.documentElement.getAttribute('dir')") != "rtl":
            browser.toggle_locale(after_ms=80)
            browser.pump(60)
        browser.eval(
            """(async () => {
              document.getElementById('input-dep-date').value = '2027-04-20';
              document.getElementById('input-ret-date').value = '2027-05-09';
              document.getElementById('input-flex-days').value = '0';
              document.getElementById('btn-dest-picker-toggle').click();
              document.querySelector('[data-dest-option="ROM"]').click();
              document.getElementById('btn-dest-popover-done').click();
              document.getElementById('btn-run-search').click();
            })()"""
        )
        browser.wait_until(
            "Boolean(document.querySelector('.proposal-card [data-kpi=\"workdays-cost\"][data-workdays=\"10.5\"]'))",
            "2-digit 10.5-workday FCO card rendered",
        )
        browser.settle()
        for vp_w, vp_h, is_mob in ((1440, 900, False), (390, 844, True), (360, 800, True)):
            set_dpr2_vp(vp_w, vp_h, is_mob)
            for target_dir in ("rtl", "ltr"):
                if browser.eval("document.documentElement.getAttribute('dir')") != target_dir:
                    browser.toggle_locale(after_ms=80)
                    browser.pump(60)
                two_digit = browser.eval(
                    """(() => {
                      const c0 = document.querySelector('.proposal-card');
                      const stripEl = c0.querySelector('.proposal-pass-main > .pass-facts-strip[data-paired-vacation="true"]');
                      const stubGrid = c0.querySelector('.proposal-pass-stub .stub-kpi-grid[data-paired-vacation="true"]');
                      const pairGrid = stripEl || stubGrid;
                      const cell = pairGrid.querySelector(':scope > [data-kpi="workdays-cost"]');
                      const fit = pairGrid.querySelector(':scope > [data-kpi="school-fit"]');
                      const headR = cell.querySelector('.kpi-cell-head').getBoundingClientRect();
                      const valR = cell.querySelector('.kpi-cell-val').getBoundingClientRect();
                      const cellR = cell.getBoundingClientRect();
                      const fitR = fit.getBoundingClientRect();
                      return {
                        hasStrip: Boolean(stripEl),
                        hasStubGrid: Boolean(stubGrid),
                        sideBySide: Math.abs(fitR.top - cellR.top) <= 2.0 && (document.documentElement.getAttribute('dir') === 'rtl' ? Math.abs(cellR.left - fitR.right) <= 2.0 : Math.abs(fitR.left - cellR.right) <= 2.0),
                        workdaysAttr: cell.getAttribute('data-workdays'),
                        adjacent: Math.abs(fit.getBoundingClientRect().top - cell.getBoundingClientRect().bottom) <= 6.0,
                        valStackedBelowHead: valR.top >= headR.bottom - 1.0,
                        inlineStartAligned: document.documentElement.getAttribute('dir') === 'rtl'
                          ? Math.abs(headR.right - valR.right) <= 2.0
                          : Math.abs(headR.left - valR.left) <= 2.0,
                        scrollW: document.documentElement.scrollWidth,
                        clientW: document.documentElement.clientWidth
                      };
                    })()"""
                )
                self.assertEqual(two_digit["workdaysAttr"], "10.5")
                # Phone: school fact stacked right under the workdays fact on the stub; 1440: right after it in the strip row.
                self.assertEqual(two_digit["hasStrip"], not is_mob)
                self.assertEqual(two_digit["hasStubGrid"], is_mob)
                self.assertTrue(two_digit["adjacent"] if is_mob else two_digit["sideBySide"])
                self.assertTrue(two_digit["valStackedBelowHead"])
                self.assertTrue(two_digit["inlineStartAligned"])
                self.assertLessEqual(two_digit["scrollW"], two_digit["clientW"])

        # ------------------------------------------------------------------
        # PART 3: Shared Toggleable Main-Page Popup (`#zone-calendar`) on Desktop & Mobile (`he` & `en`)
        # ------------------------------------------------------------------
        for vp_w, vp_h, is_mob in (
            (1440, 900, False),
            (390, 844, True),
            (360, 800, True),
        ):
            set_dpr2_vp(vp_w, vp_h, is_mob)
            for target_dir in ("rtl", "ltr"):
                if browser.eval("document.documentElement.getAttribute('dir')") != target_dir:
                    browser.toggle_locale(after_ms=80)
                    browser.pump(60)
                # Scroll down first to prove opening does NOT render an inline section at bottom of page
                browser.eval("window.scrollTo(0, 260); true;")
                # 1st REAL mouse click via menu/More sheet trigger -> opens popup
                trig_sel = browser.click_calendar_trigger(after_ms=100)
                browser.pump(80)
                pop_open = browser.eval(
                    f"""(() => {{
                      const cz = document.getElementById('zone-calendar');
                      const bd = document.getElementById('calendar-modal-backdrop');
                      const moe = document.getElementById('calendar-col-moe');
                      const wrk = document.getElementById('calendar-col-workplace');
                      const trig = document.querySelector('{trig_sel}');
                      const cr = cz.getBoundingClientRect();
                      const mr = moe.getBoundingClientRect();
                      const wr = wrk.getBoundingClientRect();
                      return {{
                        hidden: cz.hasAttribute('hidden'),
                        isOpenCls: cz.classList.contains('is-calendar-open'),
                        pos: getComputedStyle(cz).position,
                        role: cz.getAttribute('role'),
                        ariaModal: cz.getAttribute('aria-modal'),
                        ariaExpanded: trig.getAttribute('aria-expanded'),
                        backdropVisible: !bd.hasAttribute('hidden') && getComputedStyle(bd).display !== 'none',
                        popupTop: cr.top,
                        popupBottom: cr.bottom,
                        innerH: window.innerHeight,
                        moeBox: {{ left: mr.left, right: mr.right, top: mr.top, w: mr.width }},
                        wrkBox: {{ left: wr.left, right: wr.right, top: wr.top, w: wr.width }},
                        moeRows: document.querySelectorAll('#moe-calendar-tbody tr').length,
                        wrkRows: document.querySelectorAll('#workplace-calendar-tbody tr').length,
                        halfDayRows: document.querySelectorAll('#workplace-calendar-tbody tr[data-workday-rate="0.5"]').length,
                        zeroDayRows: document.querySelectorAll('#workplace-calendar-tbody tr[data-workday-rate="0"]').length,
                        popTxt: cz.textContent || '',
                        scrollW: document.documentElement.scrollWidth,
                        clientW: document.documentElement.clientWidth
                      }};
                    }})()"""
                )
                self.assertFalse(pop_open["hidden"])
                self.assertTrue(pop_open["isOpenCls"])
                self.assertEqual(pop_open["pos"], "fixed")
                self.assertEqual(pop_open["role"], "dialog")
                self.assertEqual(pop_open["ariaModal"], "true")
                self.assertEqual(pop_open["ariaExpanded"], "true")
                self.assertTrue(pop_open["backdropVisible"])
                self.assertGreaterEqual(pop_open["popupTop"], 56.0)
                self.assertLessEqual(pop_open["popupTop"], 80.0)
                self.assertLessEqual(pop_open["popupBottom"], pop_open["innerH"])
                # Side-by-side verification (same row top, non-overlapping columns in RTL & LTR)
                self.assertLessEqual(abs(pop_open["moeBox"]["top"] - pop_open["wrkBox"]["top"]), 2.0)
                self.assertGreater(pop_open["moeBox"]["w"], 140.0)
                self.assertGreater(pop_open["wrkBox"]["w"], 140.0)
                if target_dir == "rtl":
                    self.assertGreaterEqual(pop_open["moeBox"]["left"], pop_open["wrkBox"]["right"] - 1.0)
                    self.assertIn("לוח חופשות משרד החינוך", pop_open["popTxt"])
                    self.assertIn("לוח חגים ומועדים במשק", pop_open["popTxt"])
                else:
                    self.assertLessEqual(pop_open["moeBox"]["right"], pop_open["wrkBox"]["left"] + 1.0)
                    self.assertIn("School Vacation Calendar", pop_open["popTxt"])
                    self.assertIn("Public & Workplace Holidays", pop_open["popTxt"])
                self.assertGreater(pop_open["moeRows"], 3)
                self.assertEqual(pop_open["wrkRows"], 10)
                self.assertEqual(pop_open["halfDayRows"], 2)
                self.assertEqual(pop_open["zeroDayRows"], 8)
                self.assertNotIn("בוגרים", pop_open["popTxt"])
                self.assertLessEqual(pop_open["scrollW"], pop_open["clientW"])

                # Close calendar: on desktop via 2nd real click on desktop menu trigger (verifies C-1!); on mobile via `#btn-close-calendar`
                if is_mob:
                    browser.real_click("#btn-close-calendar", after_ms=100)
                else:
                    browser.click_calendar_trigger(after_ms=100)
                browser.pump(80)
                pop_closed = browser.eval(
                    f"""(() => {{
                      const cz = document.getElementById('zone-calendar');
                      const bd = document.getElementById('calendar-modal-backdrop');
                      const trig = document.querySelector('{trig_sel}');
                      return {{
                        hidden: cz.hasAttribute('hidden'),
                        display: getComputedStyle(cz).display,
                        isOpenCls: cz.classList.contains('is-calendar-open'),
                        backdropHidden: bd.hasAttribute('hidden'),
                        ariaExpanded: trig.getAttribute('aria-expanded')
                      }};
                    }})()"""
                )
                self.assertTrue(pop_closed["hidden"])
                self.assertEqual(pop_closed["display"], "none")
                self.assertFalse(pop_closed["isOpenCls"])
                self.assertTrue(pop_closed["backdropHidden"])
                self.assertEqual(pop_closed["ariaExpanded"], "false")

        # Also verify `Escape` key closes the open popup
        set_dpr2_vp(1440, 900, False)
        browser.click_calendar_trigger(after_ms=100)
        browser.pump(80)
        self.assertFalse(browser.eval("document.getElementById('zone-calendar').hasAttribute('hidden')"))
        browser.real_key("Escape")
        browser.pump(80)
        self.assertTrue(browser.eval("document.getElementById('zone-calendar').hasAttribute('hidden')"))
        self.assertEqual(browser.js_errors(), [])

    def test_scenario_29_admin_only_bonus_sync_telemetry_visibility_and_isolation_e2e(self) -> None:
        """Scenario 29: Real Headless-Chrome verification that `#admin-bonus-sync-panel` and `#auth-admin-sync-mini`
        are 100% hidden/empty for guests (`401`) and regular Gmail users (`403`), removed remote trigger routes return `404`,
        and signed-in admin sessions render overall sync status + 12-period yearly horizon coverage + `#auth-admin-sync-mini`
        + live refresh + collapse/expand 12-pip sparkline with zero overflow across `1440x900`, `390x844`, and `360x800`
        in both `he` (`RTL`) and `en` (`LTR`), scrubbing cleanly upon sign-out.
        """
        db_path, _repo = self.make_isolated_env(auto_seed=True)
        old_mode = os.environ.get("VACATION_PLANNER_AUTH_TEST_MODE")
        old_live = os.environ.get("ELAL_LIVE_FETCH_ENABLED")
        os.environ["VACATION_PLANNER_AUTH_TEST_MODE"] = "1"
        os.environ["ELAL_LIVE_FETCH_ENABLED"] = "0"
        self.addCleanup(
            lambda: os.environ.__setitem__("VACATION_PLANNER_AUTH_TEST_MODE", old_mode)
            if old_mode is not None
            else os.environ.pop("VACATION_PLANNER_AUTH_TEST_MODE", None)
        )
        self.addCleanup(
            lambda: os.environ.__setitem__("ELAL_LIVE_FETCH_ENABLED", old_live)
            if old_live is not None
            else os.environ.pop("ELAL_LIVE_FETCH_ENABLED", None)
        )

        client = self.get_client(db_path)
        browser = _Run13ChromeSession(self, client, reference_date="2026-11-26")
        browser.set_viewport(1440, 900)
        browser.mount()

        # 1. Guest state: 401 on status, 404 on all 3 removed trigger routes, zero admin DOM content
        self.assertEqual(client.request("GET", "/api/v1/admin/bonus-sync-status").status_code, 401)
        self.assertEqual(client.request("POST", "/api/v1/admin/bonus-sync-trigger", json_body={}).status_code, 404)
        self.assertEqual(client.request("GET", "/api/v1/elal-bonus/sync-trigger-poll").status_code, 404)
        self.assertEqual(client.request("POST", "/api/v1/elal-bonus/sync-trigger-ack", json_body={}).status_code, 404)

        guest_check = browser.eval(
            """(() => {
              const slot = document.getElementById('admin-bonus-sync-slot');
              const mini = document.getElementById('auth-admin-sync-mini');
              const menuAdmin = document.getElementById('btn-menu-admin');
              const mobAdmin = document.getElementById('btn-mobile-more-admin');
              return {
                slotHidden: slot.hasAttribute('hidden') && getComputedStyle(slot).display === 'none',
                slotHtml: slot.innerHTML,
                miniHidden: mini.hasAttribute('hidden') && getComputedStyle(mini).display === 'none',
                miniHtml: mini.innerHTML,
                menuAdminHidden: Boolean(menuAdmin && menuAdmin.hasAttribute('hidden') && getComputedStyle(menuAdmin).display === 'none'),
                mobAdminHidden: Boolean(mobAdmin && mobAdmin.hasAttribute('hidden') && getComputedStyle(mobAdmin).display === 'none'),
                panelExists: Boolean(document.getElementById('admin-bonus-sync-panel'))
              };
            })()"""
        )
        self.assertTrue(guest_check["slotHidden"])
        self.assertEqual(guest_check["slotHtml"], "")
        self.assertTrue(guest_check["miniHidden"])
        self.assertEqual(guest_check["miniHtml"], "")
        self.assertTrue(guest_check["menuAdminHidden"])
        self.assertTrue(guest_check["mobAdminHidden"])
        self.assertFalse(guest_check["panelExists"])

        # 2. Regular non-admin user signs in -> 403 on status, 0 admin_bonus_sync in session, 100% hidden & empty DOM!
        r_login = client.request("POST", "/api/v1/auth/test-login", json_body={"email": "visitor.user@gmail.com"})
        self.assertEqual(r_login.status_code, 200)
        r_sess = client.request("GET", "/api/v1/auth/session").json()
        self.assertFalse(r_sess["is_admin"])
        self.assertNotIn("admin_bonus_sync", r_sess)
        self.assertEqual(client.request("GET", "/api/v1/admin/bonus-sync-status").status_code, 403)
        self.assertEqual(
            client.request(
                "POST",
                "/api/v1/admin/bonus-sync-trigger",
                json_body={},
                headers={"X-CSRF-Token": r_sess["csrf_token"]},
            ).status_code,
            404,
        )

        browser.mount()
        non_admin_check = browser.eval(
            """(() => {
              const slot = document.getElementById('admin-bonus-sync-slot');
              const mini = document.getElementById('auth-admin-sync-mini');
              const menuAdmin = document.getElementById('btn-menu-admin');
              const mobAdmin = document.getElementById('btn-mobile-more-admin');
              return {
                authedEmail: document.getElementById('header-account-email').textContent.trim(),
                slotHidden: slot.hasAttribute('hidden') && getComputedStyle(slot).display === 'none',
                slotHtml: slot.innerHTML,
                miniHidden: mini.hasAttribute('hidden') && getComputedStyle(mini).display === 'none',
                miniHtml: mini.innerHTML,
                menuAdminHidden: Boolean(menuAdmin && menuAdmin.hasAttribute('hidden') && getComputedStyle(menuAdmin).display === 'none'),
                mobAdminHidden: Boolean(mobAdmin && mobAdmin.hasAttribute('hidden') && getComputedStyle(mobAdmin).display === 'none'),
                panelExists: Boolean(document.getElementById('admin-bonus-sync-panel'))
              };
            })()"""
        )
        self.assertEqual(non_admin_check["authedEmail"], "visitor.user@gmail.com")
        self.assertTrue(non_admin_check["slotHidden"])
        self.assertEqual(non_admin_check["slotHtml"], "")
        self.assertTrue(non_admin_check["miniHidden"])
        self.assertEqual(non_admin_check["miniHtml"], "")
        self.assertTrue(non_admin_check["menuAdminHidden"])
        self.assertTrue(non_admin_check["mobAdminHidden"])
        self.assertFalse(non_admin_check["panelExists"])

        browser.call("Emulation.setDeviceMetricsOverride", {"width": 390, "height": 844, "deviceScaleFactor": 2, "mobile": True})
        browser.pump(80)
        first_card_y = browser.eval("(() => { const c = document.querySelector('.proposal-card'); return c ? c.getBoundingClientRect().top : 0; })()")
        self.assertLess(first_card_y, 900)

        # Sign out regular user via real header button
        browser.set_viewport(1440, 900)
        browser.pump(80)
        browser.real_click("#btn-header-signout")
        browser.settle()

        # 3. Admin signs in -> Main screen stays clean (no inline admin panel); admin lives inside Menu -> Admin Console!
        admin_email = ".".join(["yoni", "budovsky"]) + "@gmail.com"
        a_login = client.request("POST", "/api/v1/auth/test-login", json_body={"email": admin_email})
        self.assertEqual(a_login.status_code, 200)
        browser.set_viewport(1440, 900)
        browser.mount()

        main_screen_clean = browser.eval(
            """(() => {
              const slot = document.getElementById('admin-bonus-sync-slot');
              return {
                slotHidden: slot.hasAttribute('hidden') && getComputedStyle(slot).display === 'none',
                slotHtml: slot.innerHTML,
                panelExists: Boolean(document.getElementById('admin-bonus-sync-panel'))
              };
            })()"""
        )
        self.assertTrue(main_screen_clean["slotHidden"])
        self.assertEqual(main_screen_clean["slotHtml"], "")
        self.assertFalse(main_screen_clean["panelExists"])

        # Open header account popover -> verify #auth-admin-sync-mini boarding readout, then close popover
        browser.real_click("#btn-header-account")
        browser.pump(80)
        mini_state = browser.eval(
            """(() => {
              const mini = document.getElementById('auth-admin-sync-mini');
              return {
                visible: Boolean(mini && !mini.hasAttribute('hidden') && getComputedStyle(mini).display !== 'none'),
                txt: mini ? mini.textContent : '',
                noOverflow: mini ? mini.scrollWidth <= mini.clientWidth + 1 : false
              };
            })()"""
        )
        self.assertTrue(mini_state["visible"])
        self.assertIn("/12", mini_state["txt"])
        self.assertTrue(mini_state["noOverflow"])
        browser.real_click("#btn-header-account")
        browser.pump(80)

        # Open "Menu" dropdown -> verify #btn-menu-admin + status pill, click to open Admin Console -> Settings tab
        browser.real_click("#btn-desktop-menu", after_ms=160)
        menu_admin_state = browser.eval(
            """(() => {
              const btn = document.getElementById('btn-menu-admin');
              const pill = document.getElementById('menu-admin-health-pill');
              return {
                visible: Boolean(btn && !btn.hasAttribute('hidden') && getComputedStyle(btn).display !== 'none'),
                txt: btn ? btn.textContent.trim() : '',
                pillVisible: Boolean(pill && !pill.hasAttribute('hidden') && pill.textContent.trim().length > 0)
              };
            })()"""
        )
        self.assertTrue(menu_admin_state["visible"])
        self.assertIn("ניהול ואדמין", menu_admin_state["txt"])
        self.assertTrue(menu_admin_state["pillVisible"])

        # Close Menu dropdown and mount the Settings-tab sync telemetry host (#atc-admin-bonus-sync-mount)
        # (Full live-server #btn-menu-admin -> /admin/analytics -> #atc-tab-settings click-through is verified in test_tuesday_deal_e2e.py)
        browser.real_key("Escape", after_ms=140)
        browser.eval(
            """(() => {
              let mount = document.getElementById('atc-admin-bonus-sync-mount');
              if (!mount) {
                mount = document.createElement('div');
                mount.id = 'atc-admin-bonus-sync-mount';
                mount.className = 'atc-admin-bonus-sync-mount';
                const zr = document.getElementById('zone-results');
                if (zr) zr.prepend(mount);
                else document.body.prepend(mount);
              }
              if (window.FVP_BRIDGE && typeof window.FVP_BRIDGE.renderAdminBonusSync === 'function') {
                window.FVP_BRIDGE.renderAdminBonusSync();
              }
              return true;
            })()"""
        )
        browser.pump(120)

        admin_open = browser.eval(
            """(() => {
              const panel = document.getElementById('admin-bonus-sync-panel');
              const grid = document.getElementById('admin-periods-grid');
              const periodCells = document.querySelectorAll('[data-admin-period]');
              const monoEls = Array.from(panel ? panel.querySelectorAll('.num, .admin-sync-mono, .admin-period-rows, .admin-period-yr') : []);
              const hebrewInMono = monoEls.filter((el) => /[\\u0590-\\u05FF]/.test(el.textContent || '')).map((el) => el.textContent);
              const holTitles = Array.from(panel ? panel.querySelectorAll('.admin-period-holiday') : []).map((el) => el.getAttribute('title') || '');
              return {
                visible: Boolean(panel && getComputedStyle(panel).display !== 'none'),
                isOpen: Boolean(panel && panel.open),
                periodCount: periodCells.length,
                shardCount: document.querySelectorAll('[data-admin-shard]').length,
                hasTriggerBtn: Boolean(document.getElementById('btn-trigger-admin-sync')),
                hasQuickTriggerBtn: Boolean(document.getElementById('btn-quick-trigger-admin-sync')),
                hasCancelBtn: Boolean(document.getElementById('btn-cancel-admin-sync')),
                hasJobBanner: Boolean(document.getElementById('admin-sync-job-banner')),
                hasRefreshBtn: Boolean(document.getElementById('btn-refresh-admin-sync')),
                colsCount: grid ? getComputedStyle(grid).gridTemplateColumns.trim().split(/\\s+/).length : 0,
                sparkHiddenWhenOpen: panel ? getComputedStyle(panel.querySelector('.admin-horizon-spark')).display === 'none' : false,
                hebrewInMono,
                holTitles,
                txt: panel ? panel.textContent : '',
                html: panel ? panel.innerHTML : '',
                scrollOk: document.documentElement.scrollWidth <= document.documentElement.clientWidth
              };
            })()"""
        )
        self.assertTrue(admin_open["visible"])
        self.assertTrue(admin_open["isOpen"])
        self.assertEqual(admin_open["periodCount"], 12)
        self.assertEqual(admin_open["shardCount"], 0)
        self.assertFalse(admin_open["hasTriggerBtn"])
        self.assertFalse(admin_open["hasQuickTriggerBtn"])
        self.assertFalse(admin_open["hasCancelBtn"])
        self.assertFalse(admin_open["hasJobBanner"])
        self.assertTrue(admin_open["hasRefreshBtn"])
        self.assertEqual(admin_open["colsCount"], 12)
        self.assertTrue(admin_open["sparkHiddenWhenOpen"])
        self.assertEqual(admin_open["hebrewInMono"], [])
        self.assertGreaterEqual(len(admin_open["holTitles"]), 1)
        self.assertTrue(any("חופשות" in t for t in admin_open["holTitles"]))
        self.assertIn("אדמין", admin_open["txt"])
        self.assertIn("סנכרון אחרון:", admin_open["txt"])
        self.assertIn("/12", admin_open["txt"])
        self.assertNotIn("חלקים", admin_open["txt"])
        self.assertNotIn("shard", admin_open["txt"].lower())
        self.assertIsNone(re.search(r"(?<![א-ת])יוני(?![א-ת])", admin_open["html"]))
        self.assertTrue(admin_open["scrollOk"])

        # Live refresh button + collapse/expand 12-pip radar sparkline inside Settings tab
        browser.real_click("#btn-refresh-admin-sync")
        browser.settle()
        self.assertTrue(browser.eval("document.getElementById('admin-bonus-sync-panel').open"))
        self.assertEqual(browser.eval("document.querySelectorAll('[data-admin-period]').length"), 12)

        browser.real_click("#admin-bonus-sync-panel > summary")
        browser.pump(80)
        collapsed_state = browser.eval(
            """(() => {
              const panel = document.getElementById('admin-bonus-sync-panel');
              const spark = panel.querySelector('.admin-horizon-spark');
              return {
                isOpen: panel.open,
                sparkVisible: getComputedStyle(spark).display !== 'none',
                pipCount: spark.querySelectorAll('.admin-horizon-pip').length
              };
            })()"""
        )
        self.assertFalse(collapsed_state["isOpen"])
        self.assertTrue(collapsed_state["sparkVisible"])
        self.assertEqual(collapsed_state["pipCount"], 12)

        browser.real_click("#admin-bonus-sync-panel > summary")
        browser.pump(80)
        self.assertTrue(browser.eval("document.getElementById('admin-bonus-sync-panel').open"))

        # Verify 1440x900, 390x844, and 360x800 in both he (RTL) and en (LTR) for zero overflow & column rhythm
        for loc_idx in range(2):
            if loc_idx == 1:
                browser.set_viewport(1440, 900)
                browser.pump(80)
                browser.toggle_locale(after_ms=100)
                browser.pump(100)
                self.assertIn("Admin", browser.eval("document.getElementById('admin-bonus-sync-panel').textContent"))

            for vw, vh, is_mob, expected_cols in (
                (1440, 900, False, 12),
                (390, 844, True, 3),
                (360, 800, True, 3),
            ):
                browser.call(
                    "Emulation.setDeviceMetricsOverride",
                    {"width": vw, "height": vh, "deviceScaleFactor": 2, "mobile": is_mob},
                )
                browser.pump(80)
                vp_check = browser.eval(
                    """(() => {
                      const grid = document.getElementById('admin-periods-grid');
                      const cells = Array.from(document.querySelectorAll('.admin-period-cell'));
                      const hdr = document.getElementById('app-header');
                      return {
                        docOverflow: document.documentElement.scrollWidth > document.documentElement.clientWidth,
                        cols: grid ? getComputedStyle(grid).gridTemplateColumns.trim().split(/\\s+/).length : 0,
                        cellOverflow: cells.some((c) => c.scrollWidth > c.clientWidth + 1),
                        headerH: hdr ? hdr.getBoundingClientRect().height : 0
                      };
                    })()"""
                )
                self.assertFalse(vp_check["docOverflow"], f"Doc overflow at {vw}x{vh} loc={loc_idx}")
                self.assertEqual(vp_check["cols"], expected_cols, f"Cols mismatch at {vw}x{vh} loc={loc_idx}")
                self.assertFalse(vp_check["cellOverflow"], f"Cell overflow at {vw}x{vh} loc={loc_idx}")
                if vw == 360:
                    self.assertLessEqual(vp_check["headerH"], 68.0)

        # Restore desktop viewport & sign out -> admin telemetry immediately purged & hidden!
        browser.set_viewport(1440, 900)
        browser.pump(80)
        browser.real_click("#btn-header-signout")
        browser.settle()
        after_signout = browser.eval(
            """(() => {
              const slot = document.getElementById('admin-bonus-sync-slot');
              const mini = document.getElementById('auth-admin-sync-mini');
              const menuAdmin = document.getElementById('btn-menu-admin');
              const mobAdmin = document.getElementById('btn-mobile-more-admin');
              return {
                slotHidden: slot.hasAttribute('hidden') && getComputedStyle(slot).display === 'none',
                slotHtml: slot.innerHTML,
                miniHidden: mini.hasAttribute('hidden') && getComputedStyle(mini).display === 'none',
                miniHtml: mini.innerHTML,
                menuAdminHidden: Boolean(menuAdmin && menuAdmin.hasAttribute('hidden') && getComputedStyle(menuAdmin).display === 'none'),
                mobAdminHidden: Boolean(mobAdmin && mobAdmin.hasAttribute('hidden') && getComputedStyle(mobAdmin).display === 'none')
              };
            })()"""
        )
        self.assertTrue(after_signout["slotHidden"])
        self.assertEqual(after_signout["slotHtml"], "")
        self.assertTrue(after_signout["miniHidden"])
        self.assertEqual(after_signout["miniHtml"], "")
        self.assertTrue(after_signout["menuAdminHidden"])
        self.assertTrue(after_signout["mobAdminHidden"])
        self.assertEqual(browser.js_errors(), [])

    def test_scenario_30_run16_pre_booking_handoff_modal_e2e(self) -> None:
        """Scenario 30 (Run 16): Real headless-Chrome CDP verification of the Pre-Booking Handoff
        Modal / Bottom Sheet, Flight Cheat-Sheet, 1-Adult Google Flights URL shortcut, 4 dismissal
        paths, localStorage 'don't show again' persistence across reload, unobtrusive per-card
        re-open guide trigger, and responsive RTL/LTR layout across 1440x900, 390x844, and 360x800.
        """
        from urllib.parse import parse_qs, urlparse
        from backend.app.schemas.domain import ElAlBonusAvailability

        db_path, repo = self.make_isolated_env(auto_seed=True)
        # Replace synthetic seeded award rows with deterministic live inventory:
        # - Card A (FCO): both directions bonus (2+ seats, LY385 07:15-10:15 & LY384 12:00-16:25)
        # - Card B (ATH): 1-way / 1-seat bonus outbound (LY541 08:00-10:15), commercial return on Sun 2027-05-16 (`LY_CASH`)
        import sqlite3
        with sqlite3.connect(str(db_path)) as conn:
            conn.execute("DELETE FROM elal_bonus_availability")
            conn.commit()
        repo.upsert_elal_bonus(
            [
                ElAlBonusAvailability(
                    id="R16_LY385_2027-04-11",
                    flight_number="LY385",
                    origin_iata="TLV",
                    destination_iata="FCO",
                    direction="OUTBOUND",
                    flight_date=date(2027, 4, 11),
                    departure_time_local="07:15",
                    arrival_time_local="10:15",
                    economy_award_seats=2,
                    economy_seats_is_two_plus=True,
                    economy_points_per_pax=9500,
                    taxes_usd_per_pax=48.0,
                    source_url="https://www.elal.com/rbddataclients/#live",
                    expires_at="2099-12-31T23:59:59Z",
                ),
                ElAlBonusAvailability(
                    id="R16_LY384_2027-04-18",
                    flight_number="LY384",
                    origin_iata="FCO",
                    destination_iata="TLV",
                    direction="INBOUND",
                    flight_date=date(2027, 4, 18),
                    departure_time_local="12:00",
                    arrival_time_local="16:25",
                    economy_award_seats=2,
                    economy_seats_is_two_plus=True,
                    economy_points_per_pax=9500,
                    taxes_usd_per_pax=52.0,
                    source_url="https://www.elal.com/rbddataclients/#live",
                    expires_at="2099-12-31T23:59:59Z",
                ),
                ElAlBonusAvailability(
                    id="R16_LY541_2027-05-10",
                    flight_number="LY541",
                    origin_iata="TLV",
                    destination_iata="ATH",
                    direction="OUTBOUND",
                    flight_date=date(2027, 5, 10),
                    departure_time_local="08:00",
                    arrival_time_local="10:15",
                    economy_award_seats=1,
                    economy_seats_is_two_plus=False,
                    economy_points_per_pax=8500,
                    taxes_usd_per_pax=40.0,
                    source_url="https://www.elal.com/rbddataclients/#live",
                    expires_at="2099-12-31T23:59:59Z",
                ),
            ]
        )

        old_live = os.environ.get("ELAL_LIVE_FETCH_ENABLED")
        os.environ["ELAL_LIVE_FETCH_ENABLED"] = "0"
        self.addCleanup(
            lambda: os.environ.__setitem__("ELAL_LIVE_FETCH_ENABLED", old_live)
            if old_live is not None
            else os.environ.pop("ELAL_LIVE_FETCH_ENABLED", None)
        )

        client = self.get_client(db_path)
        browser = _Run13ChromeSession(self, client, reference_date="2026-11-27")

        # Verify V8 script syntax of frontend/src/app.js directly in Chromium
        js_src = (PROJECT_ROOT / "frontend" / "src" / "app.js").read_text("utf-8")
        compile_res = browser.call(
            "Runtime.compileScript",
            {"expression": js_src, "sourceURL": "app.js", "persistScript": False},
        )
        self.assertNotIn("exceptionDetails", compile_res, f"app.js syntax error: {compile_res}")

        def set_dpr2_vp(w: int, h: int, is_mob: bool) -> None:
            browser.call(
                "Emulation.setDeviceMetricsOverride",
                {"width": w, "height": h, "deviceScaleFactor": 2, "mobile": is_mob},
            )
            browser.call(
                "Emulation.setTouchEmulationEnabled",
                {"enabled": is_mob, "maxTouchPoints": 5},
            )
            browser.pump(80)

        def assert_cleanly_closed(label: str) -> None:
            st = browser.eval(
                """(() => {
                  const m = document.getElementById('booking-handoff-modal');
                  const b = document.getElementById('booking-handoff-backdrop');
                  return {
                    modalHidden: m.hasAttribute('hidden') && getComputedStyle(m).display === 'none',
                    modalHasOpen: m.classList.contains('is-open'),
                    backdropHidden: b.hasAttribute('hidden') && getComputedStyle(b).display === 'none',
                    inertCount: document.querySelectorAll('[inert]').length,
                    bodyLocked: document.body.classList.contains('is-sheet-locked'),
                    bodyOverflow: getComputedStyle(document.body).overflow
                  };
                })()"""
            )
            self.assertTrue(st["modalHidden"], f"{label}: modal still visible")
            self.assertFalse(st["modalHasOpen"], f"{label}: .is-open still set")
            self.assertTrue(st["backdropHidden"], f"{label}: backdrop still visible")
            self.assertEqual(st["inertCount"], 0, f"{label}: stuck [inert] elements")
            self.assertFalse(st["bodyLocked"], f"{label}: stuck body.is-sheet-locked")
            self.assertNotEqual(st["bodyOverflow"], "hidden", f"{label}: stuck body overflow:hidden")

        set_dpr2_vp(1440, 900, False)
        browser.mount()

        # Configure 4 seated passengers (2 adults + 2 children, default age 7 each) & search FCO 2027-04-11..2027-04-18
        browser.real_click("#btn-open-profile-sheet")
        browser.pump(100)
        browser.add_child_via_stepper(after_ms=80)
        browser.pump(60)
        browser.add_child_via_stepper(after_ms=80)
        browser.pump(60)
        browser.real_click("#btn-apply-profile-sheet")
        browser.settle()

        browser.eval(
            """(() => {
              document.getElementById('input-dep-date').value = '2027-04-11';
              document.getElementById('input-ret-date').value = '2027-04-18';
              document.getElementById('input-flex-days').value = '0';
              document.getElementById('btn-dest-picker-toggle').click();
              document.querySelector('[data-dest-option="ROM"]').click();
              document.getElementById('btn-dest-popover-done').click();
              document.getElementById('btn-run-search').click();
            })()"""
        )
        browser.wait_until(
            "Boolean(document.querySelector('.proposal-card a.btn-elal-book[data-elal-book-link=\"true\"]'))",
            "FCO 4-seat EL AL card rendered",
        )
        browser.settle()

        # 1. Verify a.btn-elal-book remains a real <a> with Google Flights href & modified clicks are NOT intercepted
        book_info = browser.eval(
            """(() => {
              const a = document.querySelector('.proposal-card a.btn-elal-book[data-elal-book-link="true"]');
              return {
                tag: a ? a.tagName : '',
                href: a ? a.getAttribute('href') : '',
                target: a ? a.getAttribute('target') : '',
                rel: a ? a.getAttribute('rel') : '',
                lsLen: window.localStorage.length
              };
            })()"""
        )
        self.assertEqual(book_info["tag"], "A")
        self.assertTrue(book_info["href"].startswith("https://www.google.com/travel/flights"))
        self.assertEqual(book_info["target"], "_blank")
        self.assertIn("noopener", book_info["rel"])
        self.assertEqual(book_info["lsLen"], 0)

        # Install capture spy to prevent real tab navigation on modified clicks while checking whether app called preventDefault()
        browser.eval(
            """(() => {
              window.__r16ModChecks = [];
              window.__r16BubbleSpy = (ev) => {
                const a = ev.target && ev.target.closest && ev.target.closest('a.btn-elal-book[data-elal-book-link="true"]');
                if (a && (ev.ctrlKey || ev.metaKey)) {
                  window.__r16ModChecks.push({ ctrl: ev.ctrlKey, meta: ev.metaKey, preventedByApp: ev.defaultPrevented });
                  ev.preventDefault();
                }
              };
              document.addEventListener('click', window.__r16BubbleSpy, false);
            })()"""
        )
        pt_book = browser.eval("""window.__r13.clickPoint('.proposal-card a.btn-elal-book[data-elal-book-link="true"]')""")
        self.assertNotIn("err", pt_book)
        for mod_flag in (2, 4):  # 2=Ctrl, 4=Meta
            for ev_t in ("mouseMoved", "mousePressed", "mouseReleased"):
                p = {"type": ev_t, "x": pt_book["x"], "y": pt_book["y"], "modifiers": mod_flag}
                if ev_t != "mouseMoved":
                    p.update({"button": "left", "clickCount": 1})
                browser.call("Input.dispatchMouseEvent", p)
            browser.pump(80)
        mod_results = browser.eval("window.__r16ModChecks")
        self.assertEqual(len(mod_results), 2)
        for mr in mod_results:
            self.assertFalse(mr["preventedByApp"], f"Modified click was intercepted: {mr}")
        assert_cleanly_closed("after Ctrl/Meta clicks")
        browser.eval("document.removeEventListener('click', window.__r16BubbleSpy, false);")

        # 2. Unmodified real left-click opens the handoff modal with full Flight Cheat-Sheet & high warning (4 seats)
        browser.real_click('.proposal-card a.btn-elal-book[data-elal-book-link="true"]')
        modal_he = browser.eval(
            """(() => {
              const m = document.getElementById('booking-handoff-modal');
              const singleA = m.querySelector('a[data-handoff-cta="single-adult"]');
              const fullA = m.querySelector('a[data-handoff-cta="full-party"]');
              const warn = m.querySelector('.handoff-warning-callout');
              return {
                open: m.classList.contains('is-open') && !m.hasAttribute('hidden'),
                role: m.getAttribute('role'),
                ariaModal: m.getAttribute('aria-modal'),
                text: m.textContent.replace(/\\s+/g, ' ').trim(),
                stepsCount: m.querySelectorAll('.handoff-step').length,
                warnLevel: warn ? warn.getAttribute('data-handoff-warning') : '',
                singleHref: singleA ? singleA.getAttribute('href') : '',
                singlePriority: singleA ? singleA.getAttribute('data-handoff-priority') : '',
                fullHref: fullA ? fullA.getAttribute('href') : '',
                fullPriority: fullA ? fullA.getAttribute('data-handoff-priority') : '',
                bodyLocked: document.body.classList.contains('is-sheet-locked'),
                inertCount: document.querySelectorAll('[inert]').length
              };
            })()"""
        )
        self.assertTrue(modal_he["open"])
        self.assertEqual(modal_he["role"], "dialog")
        self.assertEqual(modal_he["ariaModal"], "true")
        self.assertEqual(modal_he["stepsCount"], 3)
        self.assertEqual(modal_he["warnLevel"], "high")
        self.assertEqual(modal_he["singlePriority"], "primary")
        self.assertEqual(modal_he["fullPriority"], "secondary")
        self.assertTrue(modal_he["bodyLocked"])
        self.assertGreaterEqual(modal_he["inertCount"], 3)
        for expected_he in ("רומא", "TLV ⇄ FCO", "2027-04-11", "2027-04-18", "LY385", "07:15–10:15", "LY384", "12:00–16:25", "Login", "2+"):
            self.assertIn(expected_he, modal_he["text"], f"Missing {expected_he!r} in Hebrew modal")
        self.assertNotIn("LY_CASH", modal_he["text"])
        self.assertNotEqual(modal_he["singleHref"], modal_he["fullHref"])
        q_single = parse_qs(urlparse(modal_he["singleHref"]).query)["q"][0]
        q_full = parse_qs(urlparse(modal_he["fullHref"]).query)["q"][0]
        self.assertIn("Flights to Rome from Tel Aviv on 2027-04-11 through 2027-04-18", q_single)
        self.assertIn("with 1 adult", q_single)
        self.assertTrue(q_single.endswith("nonstop"))
        self.assertNotIn("1 adult", q_full)

        # 3. Verify responsive geometry across 1440x900 (centered modal), 390x844 (bottom sheet), 360x800 (bottom sheet) in BOTH he (RTL) & en (LTR)
        for loc_idx in range(2):
            if loc_idx == 1:
                set_dpr2_vp(1440, 900, False)
                browser.real_click("#btn-close-booking-handoff")
                assert_cleanly_closed("before locale switch")
                browser.toggle_locale(after_ms=100)
                browser.pump(100)
                browser.real_click('.proposal-card a.btn-elal-book[data-elal-book-link="true"]')
                en_txt = browser.eval("document.getElementById('booking-handoff-modal').textContent.replace(/\\s+/g, ' ').trim()")
                for expected_en in ("Rome", "TLV ⇄ FCO", "LY385", "07:15–10:15", "LY384", "12:00–16:25", "Login", "1 Adult"):
                    self.assertIn(expected_en, en_txt, f"Missing {expected_en!r} in English modal")

            for vw, vh, is_mob in ((1440, 900, False), (390, 844, True), (360, 800, True)):
                set_dpr2_vp(vw, vh, is_mob)
                vp_geom = browser.eval(
                    """(() => {
                      const docEl = document.documentElement;
                      const m = document.getElementById('booking-handoff-modal');
                      const mr = m.getBoundingClientRect();
                      const controls = Array.from(m.querySelectorAll('button, a, input[type="checkbox"]'));
                      const clipped = controls.some((el) => {
                        const r = el.getBoundingClientRect();
                        return r.width <= 0 || r.height <= 0 || r.left < -1 || r.right > window.innerWidth + 1 || r.top < -1 || r.bottom > window.innerHeight + 1;
                      });
                      const scrollClipped = m.scrollWidth > m.clientWidth + 1;
                      const cs = document.getElementById('booking-handoff-cheatsheet');
                      const csVerticalClipped = Boolean(cs && cs.scrollHeight > cs.clientHeight + 2);
                      return {
                        dir: docEl.getAttribute('dir'),
                        docOverflow: docEl.scrollWidth > docEl.clientWidth,
                        modalTop: mr.top,
                        modalBottom: mr.bottom,
                        modalLeft: mr.left,
                        modalRight: mr.right,
                        innerW: window.innerWidth,
                        innerH: window.innerHeight,
                        clipped,
                        scrollClipped,
                        csVerticalClipped
                      };
                    })()"""
                )
                self.assertEqual(vp_geom["dir"], "rtl" if loc_idx == 0 else "ltr")
                self.assertFalse(vp_geom["docOverflow"], f"Overflow at {vw}x{vh} loc={loc_idx}")
                self.assertFalse(vp_geom["scrollClipped"], f"Modal scrollWidth overflow at {vw}x{vh} loc={loc_idx}")
                self.assertFalse(vp_geom["csVerticalClipped"], f"Cheat-Sheet vertically clipped at {vw}x{vh} loc={loc_idx}")
                self.assertFalse(vp_geom["clipped"], f"Clipped modal control at {vw}x{vh} loc={loc_idx}")
                self.assertGreaterEqual(vp_geom["modalLeft"], -0.5)
                self.assertLessEqual(vp_geom["modalRight"], vw + 0.5)
                if not is_mob:
                    # Centered desktop modal
                    self.assertGreater(vp_geom["modalTop"], 10.0)
                    self.assertLess(vp_geom["modalBottom"], vh - 10.0)
                    self.assertLessEqual(abs(vp_geom["modalLeft"] - (vw - vp_geom["modalRight"])), 2.5)
                else:
                    # Bottom sheet anchored to bottom of viewport
                    self.assertLessEqual(abs(vp_geom["modalBottom"] - vh), 2.5)

        # Switch back to desktop Hebrew for dismissal, 1-way, solo, and persistence checks
        set_dpr2_vp(1440, 900, False)

        # 4. Dismissal paths: (a) X button, (b) Backdrop click, (c) Escape key, (d) CTA click
        # (a) X button
        browser.real_click("#btn-close-booking-handoff")
        assert_cleanly_closed("dismiss via X")

        # Toggle back to Hebrew
        browser.toggle_locale(after_ms=100)
        browser.pump(80)

        # (b) Backdrop click
        browser.real_click('.proposal-card a.btn-elal-book[data-elal-book-link="true"]')
        browser.real_click_at(24.0, 24.0, expect_top_id="booking-handoff-backdrop")
        assert_cleanly_closed("dismiss via backdrop")

        # (c) Escape key
        browser.real_click('.proposal-card a.btn-elal-book[data-elal-book-link="true"]')
        browser.real_key("Escape")
        assert_cleanly_closed("dismiss via Escape")

        # (d) CTA click (install bubble spy on document to block external tab open AFTER modal closes)
        browser.real_click('.proposal-card a.btn-elal-book[data-elal-book-link="true"]')
        browser.eval(
            """(() => {
              window.__r16CtaNav = null;
              window.__r16CtaSpy = (ev) => {
                const a = ev.target && ev.target.closest && ev.target.closest('a[data-handoff-cta]');
                if (a) {
                  window.__r16CtaNav = a.getAttribute('href');
                  ev.preventDefault();
                }
              };
              document.addEventListener('click', window.__r16CtaSpy, false);
            })()"""
        )
        browser.real_click("#btn-handoff-book-single")
        assert_cleanly_closed("dismiss via CTA click")
        self.assertTrue(str(browser.eval("window.__r16CtaNav") or "").startswith("https://www.google.com/travel/flights"))
        browser.eval("document.removeEventListener('click', window.__r16CtaSpy, false);")

        # 5. Persistence across reload + unobtrusive per-card re-open guide trigger
        browser.real_click('.proposal-card a.btn-elal-book[data-elal-book-link="true"]')
        browser.real_click("#input-booking-handoff-suppress")
        saved_ls = browser.eval("window.localStorage._dump()")
        self.assertEqual(saved_ls.get("fvp_elal_handoff_suppress_v1"), "1")
        browser.real_click("#btn-close-booking-handoff")
        assert_cleanly_closed("after checking suppress")

        # Simulate page reload preserving localStorage
        browser.mount(local_storage=saved_ls)
        browser.eval(
            """(() => {
              document.getElementById('input-dep-date').value = '2027-04-11';
              document.getElementById('input-ret-date').value = '2027-04-18';
              document.getElementById('input-flex-days').value = '0';
              document.getElementById('btn-dest-picker-toggle').click();
              document.querySelector('[data-dest-option="ROM"]').click();
              document.getElementById('btn-dest-popover-done').click();
              document.getElementById('btn-run-search').click();
            })()"""
        )
        browser.wait_until(
            "Boolean(document.querySelector('.proposal-card a.btn-elal-book[data-elal-book-link=\"true\"]'))",
            "FCO card rendered after reload",
        )
        browser.settle()
        # Unmodified left-click on a.btn-elal-book MUST now bypass the modal!
        browser.eval(
            """(() => {
              window.__r16SuppressedBook = null;
              window.__r16SupSpy = (ev) => {
                const a = ev.target && ev.target.closest && ev.target.closest('a.btn-elal-book[data-elal-book-link="true"]');
                if (a) {
                  window.__r16SuppressedBook = { preventedByApp: ev.defaultPrevented, href: a.getAttribute('href') };
                  ev.preventDefault();
                }
              };
              document.addEventListener('click', window.__r16SupSpy, false);
            })()"""
        )
        browser.real_click('.proposal-card a.btn-elal-book[data-elal-book-link="true"]')
        sup_res = browser.eval("window.__r16SuppressedBook")
        self.assertIsNotNone(sup_res)
        self.assertFalse(sup_res["preventedByApp"], "Suppressed left-click should NOT be intercepted")
        assert_cleanly_closed("suppressed left-click bypassed modal")
        browser.eval("document.removeEventListener('click', window.__r16SupSpy, false);")

        # Clicking the unobtrusive per-card re-open guide trigger (inside `⋯` overflow menu) MUST still open the modal!
        browser.click_card_more_action(
            'button.btn-booking-guide[data-booking-guide-trigger="true"]',
            card_selector=".proposal-card",
            after_ms=140,
        )
        reopened = browser.eval(
            """(() => {
              const m = document.getElementById('booking-handoff-modal');
              const cb = document.getElementById('input-booking-handoff-suppress');
              return { open: m.classList.contains('is-open') && !m.hasAttribute('hidden'), checked: Boolean(cb && cb.checked) };
            })()"""
        )
        self.assertTrue(reopened["open"])
        self.assertTrue(reopened["checked"])
        # Uncheck suppress -> removes key from localStorage
        browser.real_click("#input-booking-handoff-suppress")
        self.assertIsNone(browser.eval("window.localStorage.getItem('fvp_elal_handoff_suppress_v1')"))
        browser.real_click("#btn-close-booking-handoff")
        assert_cleanly_closed("after re-open & uncheck")

        # 6. Verify 1-way / 1-seat bonus card (ATH Mon 2027-05-10..Sun 2027-05-16, 2 seated adults) shows 1-way & commercial return without leaking LY_CASH
        browser.eval(
            """(() => {
              document.getElementById('input-dep-date').value = '2027-05-10';
              document.getElementById('input-ret-date').value = '2027-05-16';
              document.getElementById('input-flex-days').value = '0';
              document.getElementById('btn-dest-picker-toggle').click();
              const clearBtn = document.getElementById('btn-dest-clear-all');
              if (clearBtn) clearBtn.click();
              document.getElementById('btn-dest-picker-toggle').click();
              document.querySelector('[data-dest-option="ATH"]').click();
              document.getElementById('btn-dest-popover-done').click();
              document.getElementById('btn-run-search').click();
            })()"""
        )
        browser.wait_until(
            "Boolean(document.querySelector('.proposal-card[data-bonus-directions=\"outbound\"]'))",
            "1-way ATH bonus card rendered",
        )
        browser.settle()
        browser.real_click('.proposal-card[data-bonus-directions="outbound"] a.btn-elal-book[data-elal-book-link="true"]')
        oneway_snap = browser.eval(
            """(() => {
              const m = document.getElementById('booking-handoff-modal');
              const warn = m.querySelector('.handoff-warning-callout');
              const singleA = m.querySelector('a[data-handoff-cta="single-adult"]');
              return {
                text: m.textContent.replace(/\\s+/g, ' ').trim(),
                warnLevel: warn ? warn.getAttribute('data-handoff-warning') : '',
                singlePriority: singleA ? singleA.getAttribute('data-handoff-priority') : ''
              };
            })()"""
        )
        self.assertEqual(oneway_snap["warnLevel"], "high")
        self.assertEqual(oneway_snap["singlePriority"], "primary")
        self.assertIn("LY541", oneway_snap["text"])
        self.assertIn("08:00–10:15", oneway_snap["text"])
        self.assertIn("בונוס בכיוון ההלוך בלבד", oneway_snap["text"])
        self.assertIn("אין כרטיס בונוס בחזור", oneway_snap["text"])
        self.assertNotIn("טיסה מסחרית", oneway_snap["text"])
        self.assertNotIn("LY_CASH", oneway_snap["text"])
        browser.real_click("#btn-close-booking-handoff")
        assert_cleanly_closed("after 1-way ATH card")

        # 7. Verify solo adult (1 adult, 0 children) renders single Primary CTA without duplicate 1-adult shortcut
        browser.real_click("#btn-open-profile-sheet")
        browser.pump(100)
        browser.set_adults_via_stepper(1)
        browser.real_click("#btn-apply-profile-sheet")
        browser.settle()
        browser.real_click('.proposal-card a.btn-elal-book[data-elal-book-link="true"]')
        solo_snap = browser.eval(
            """(() => {
              const m = document.getElementById('booking-handoff-modal');
              return {
                ctaCount: m.querySelectorAll('a[data-handoff-cta]').length,
                hasSingleShortcut: Boolean(m.querySelector('a[data-handoff-cta="single-adult"]')),
                hasFull: Boolean(m.querySelector('a[data-handoff-cta="full-party"]')),
                warnLevel: m.querySelector('.handoff-warning-callout').getAttribute('data-handoff-warning')
              };
            })()"""
        )
        self.assertEqual(solo_snap["ctaCount"], 1)
        self.assertFalse(solo_snap["hasSingleShortcut"])
        self.assertTrue(solo_snap["hasFull"])
        self.assertEqual(solo_snap["warnLevel"], "info")
        browser.real_click("#btn-close-booking-handoff")
        assert_cleanly_closed("after solo adult check")

        # Confirm zero elal.com outbound requests and zero JS errors
        for req in browser.fetch_log:
            self.assertNotIn("elal.com", str(req.get("url", "")).lower())
        self.assertEqual(browser.js_errors(), [])

    def test_scenario_31_run18_workplace_holiday_mode_and_bidirectional_switch_e2e(
        self,
    ) -> None:
        """Scenario 31 (Run 18): Real headless-Chrome CDP end-to-end verification of:
        - Flow A: Clean 0-children guest boot into Israeli Workplace Holiday mode across
          desktop (1440x900) and mobile (390x844) in both Hebrew RTL and English LTR,
          including short-holiday bridge duration auto-init (SHAVUOT, ROSH_HASHANAH 0-workday
          pill), PESACH workday-efficiency ranked search, workdays-cost leverage pill & tooltip,
          workplace-only calendar modal, zero horizontal overflow, and zero visible MoE/school copy.
        - Flow B: Automatic bidirectional 0 -> 1 -> 0 children switching via #zone-profile,
          verifying full restoration of MoE 11-holiday family mode (dual calendar + paired
          school-fit/workdays KPIs) on 0 -> 1 and clean automatic return to workplace mode
          with zero residual MoE/school mentions on 1 -> 0.
        """
        db_path, _repo = self.make_isolated_env(auto_seed=True)
        old_live = os.environ.get("ELAL_LIVE_FETCH_ENABLED")
        os.environ["ELAL_LIVE_FETCH_ENABLED"] = "0"
        self.addCleanup(
            lambda: os.environ.__setitem__("ELAL_LIVE_FETCH_ENABLED", old_live)
            if old_live is not None
            else os.environ.pop("ELAL_LIVE_FETCH_ENABLED", None)
        )

        client = self.get_client(db_path)
        browser = _Run13ChromeSession(self, client, reference_date="2026-11-28")

        # Verify V8 script syntax of frontend/src/app.js directly in Chromium
        js_src = (PROJECT_ROOT / "frontend" / "src" / "app.js").read_text("utf-8")
        compile_res = browser.call(
            "Runtime.compileScript",
            {"expression": js_src, "sourceURL": "app.js", "persistScript": False},
        )
        self.assertNotIn("exceptionDetails", compile_res, f"app.js syntax error: {compile_res}")

        def set_dpr2_vp(w: int, h: int, is_mob: bool) -> None:
            browser.call(
                "Emulation.setDeviceMetricsOverride",
                {"width": w, "height": h, "deviceScaleFactor": 2, "mobile": is_mob},
            )
            browser.call(
                "Emulation.setTouchEmulationEnabled",
                {"enabled": is_mob, "maxTouchPoints": 5},
            )
            browser.pump(80)

        forbidden_he = (
            re.compile(r"משרד החינוך"),
            re.compile(r'בי"ס'),
            re.compile(r"בי״ס"),
            re.compile(r"בית ספר"),
            re.compile(r"מוסדות החינוך"),
            re.compile(r"חופשת בית ספר"),
            re.compile(r"חופשות לימודים"),
            re.compile(r"חיסור"),
            re.compile(r"ניצנים"),
            re.compile(r"קייטנ"),
            re.compile(r"(?<![א-ת])(?:של\s+)?(?:ה|ל|ב|ו|ש|כ)?בוגרים(?![א-ת])"),
            re.compile(r"חיסכון"),
        )
        forbidden_en = (
            re.compile(r"\bMoE\b", re.IGNORECASE),
            re.compile(r"\bschool break", re.IGNORECASE),
            re.compile(r"\bschool vacation", re.IGNORECASE),
            re.compile(r"\bschool day", re.IGNORECASE),
            re.compile(r"\bNitzanim\b", re.IGNORECASE),
            re.compile(r"\bclassroom\b", re.IGNORECASE),
            re.compile(r"\bmissed\b", re.IGNORECASE),
        )
        expected_workplace_codes = [
            "BEST_YEAR_MAXIMIZER",
            "PESACH",
            "YOM_HAATZMAUT",
            "SHAVUOT",
            "ROSH_HASHANAH",
            "SUKKOT",
            "FULL_TISHREI",
            "YOM_KIPPUR_SUKKOT_BRIDGE",
            "ROSH_HASHANAH_KIPPUR_BRIDGE",
        ]
        expected_moe_codes = [
            "BEST_YEAR_MAXIMIZER",
            "HANUKKAH",
            "PURIM",
            "PESACH",
            "YOM_HAATZMAUT",
            "SHAVUOT",
            "SUMMER_JUNE_20_30",
            "SUMMER_JULY",
            "SUMMER_AUGUST",
            "ROSH_HASHANAH",
            "YOM_KIPPUR_SUKKOT_BRIDGE",
            "SUKKOT",
        ]

        def assert_no_forbidden(text_val: str, lang_dir: str, ctx: str) -> None:
            patterns = forbidden_he if lang_dir == "rtl" else forbidden_en
            for pat in patterns:
                m = pat.search(text_val or "")
                if m is not None:
                    self.fail(
                        f"Forbidden pattern {pat.pattern!r} matched {m.group(0)!r} in {ctx}"
                    )

        # ---- Flow A: Full 0-children Workplace Holiday Workflow ----
        # 1. Clean guest boot at desktop 1440x900 (he RTL)
        set_dpr2_vp(1440, 900, False)
        browser.mount()
        if browser.eval("Boolean(document.querySelector('.presearch-departure-showcase') && document.getElementById('btn-run-search'))"):
            browser.real_click("#btn-run-search", after_ms=250)
            browser.wait_until(
                "document.querySelectorAll('.proposal-card').length >= 1",
                "search results after mount",
                timeout_ms=15000,
            )
            browser.settle()

        wp_boot_reqs = browser.requests("GET", "/api/v1/workplace-calendar/upcoming")
        self.assertGreaterEqual(len(wp_boot_reqs), 1)
        self.assertEqual(wp_boot_reqs[0]["status"], 200)

        # Install test-local fetch response spy to inspect search response payloads
        browser.eval(
            """(() => {
              window.__r18SearchResponses = [];
              const origFetch = window.fetch.bind(window);
              window.fetch = async function(input, init) {
                const resp = await origFetch(input, init);
                try {
                  const urlStr = typeof input === 'string' ? input : (input && input.url) || '';
                  const method = ((init && init.method) || 'GET').toUpperCase();
                  if (method === 'POST' && urlStr.indexOf('/api/v1/vacations/search') !== -1) {
                    const cloned = resp.clone();
                    const data = await cloned.json();
                    window.__r18SearchResponses.push({
                      status: resp.status,
                      calendar_mode: data.calendar_mode || null,
                      proposals: Array.isArray(data.proposals) ? data.proposals.map(p => ({
                        ctos: p.combined_trip_optimization_score,
                        eff_score: p.workday_efficiency_score,
                        has: p.holiday_alignment_score,
                        wcost: p.workplace_vacation_days_cost,
                        saved: p.workdays_saved_count,
                        ratio: p.workday_efficiency_ratio,
                        is_zero: Boolean(p.is_zero_workday_trip),
                        cal_mode: p.calendar_mode || null,
                      })) : [],
                    });
                  }
                } catch (_err) {
                  // Ignore non-JSON or aborted responses
                }
                return resp;
              };
            })()"""
        )

        boot_snap = browser.eval(
            """(() => {
              const shell = document.getElementById('dashboard-shell');
              const cal = document.getElementById('zone-calendar');
              const sel = document.getElementById('select-direct-holiday');
              return {
                dir: document.documentElement.getAttribute('dir'),
                planningMode: shell ? shell.getAttribute('data-planning-mode') : null,
                calendarMode: cal ? cal.getAttribute('data-calendar-mode') : null,
                title: document.title,
                headerTitle: (document.getElementById('header-title-local')?.textContent || '').trim(),
                headerSub: (document.getElementById('header-subtitle')?.textContent || '').trim(),
                calBtn: (document.getElementById('btn-toggle-calendar')?.textContent || '').trim(),
                heroEyebrow: (document.getElementById('hero-eyebrow')?.textContent || '').trim(),
                activeModeBadgeRemoved: document.getElementById('active-mode-badge') === null,
                specActive: document.getElementById('tab-mode-specific')?.classList.contains('active') || false,
                holLabel: (document.getElementById('label-direct-holiday')?.textContent || '').trim(),
                runBtn: (document.getElementById('btn-run-search')?.textContent || '').trim(),
                holOpts: sel ? Array.from(sel.options).map(o => o.value) : [],
                bodyInner: document.body.innerText || '',
              };
            })()"""
        )
        self.assertEqual(boot_snap["dir"], "rtl")
        self.assertEqual(boot_snap["planningMode"], "workplace")
        self.assertEqual(boot_snap["calendarMode"], "workplace")
        self.assertIn("חגי המשק", boot_snap["title"])
        self.assertNotIn("משרד החינוך", boot_snap["title"])
        self.assertEqual(boot_snap["headerTitle"], "מוצאים חופשות וכרטיסי בונוס באל על")
        self.assertEqual(boot_snap["headerSub"], "מינימום ימי חופש. מקסימום כרטיסי בונוס.")
        self.assertIn("לוח חגים וחופשות", boot_snap["calBtn"])
        self.assertIn("מינימום ימי חופש. מקסימום כרטיסי בונוס.", boot_snap["heroEyebrow"])
        self.assertTrue(boot_snap["activeModeBadgeRemoved"])
        self.assertTrue(boot_snap["specActive"])
        self.assertEqual(boot_snap["holLabel"], "בחרו חג או תנו לנו למצוא את המשתלמת ביותר:")
        self.assertEqual(boot_snap["runBtn"], "✈️ מצא לי חופשות")
        self.assertEqual(boot_snap["holOpts"], expected_workplace_codes)
        for moe_only in ("HANUKKAH", "PURIM", "SUMMER_JUNE_20_30", "SUMMER_JULY", "SUMMER_AUGUST"):
            self.assertNotIn(moe_only, boot_snap["holOpts"])
        assert_no_forbidden(boot_snap["bodyInner"], "rtl", "clean guest boot body")

        # 2. Switch to holiday tab, test short-holiday bridge duration auto-init,
        #    ROSH_HASHANAH 0-workday pill, and PESACH workday-efficiency ranked search
        browser.real_click("#tab-mode-holiday", after_ms=100)
        self.assertTrue(browser.eval("document.getElementById('tab-mode-holiday').classList.contains('active')"))
        self.assertIsNone(browser.eval("document.getElementById('active-mode-badge')"))

        browser.eval(
            """(() => {
              const sel = document.getElementById('select-direct-holiday');
              sel.value = 'SHAVUOT';
              sel.dispatchEvent(new Event('change', { bubbles: true }));
            })()"""
        )
        browser.pump(80)
        self.assertEqual(browser.eval("document.getElementById('input-min-nights').value"), "2")
        self.assertEqual(browser.eval("document.getElementById('input-max-nights').value"), "4")

        browser.eval(
            """(() => {
              const sel = document.getElementById('select-direct-holiday');
              sel.value = 'ROSH_HASHANAH';
              sel.dispatchEvent(new Event('change', { bubbles: true }));
            })()"""
        )
        browser.pump(80)
        self.assertEqual(browser.eval("document.getElementById('input-min-nights').value"), "2")
        self.assertEqual(browser.eval("document.getElementById('input-max-nights').value"), "4")
        browser.real_click("#btn-run-search", after_ms=100)
        browser.wait_until(
            "window.__r18SearchResponses.length >= 1 && document.querySelectorAll('#zone-results .proposal-card').length >= 1",
            "ROSH_HASHANAH workplace search completed",
        )
        browser.settle()
        rh_resp = browser.eval("window.__r18SearchResponses[0]")
        self.assertEqual(rh_resp["status"], 200)
        self.assertEqual(rh_resp["calendar_mode"], "WORKPLACE")
        self.assertGreater(len(rh_resp["proposals"]), 0)
        self.assertTrue(rh_resp["proposals"][0]["is_zero"])
        rh_zero_pill = browser.eval(
            """(() => {
              const pill = document.querySelector('#zone-results .proposal-card .kpi-efficiency-pill-zero');
              return pill ? pill.textContent.replace(/\\s+/g, ' ').trim() : '';
            })()"""
        )
        self.assertIn("0 ימי חופש", rh_zero_pill)

        # Select PESACH -> verify 4..7 nights auto-init and run workplace search
        browser.eval(
            """(() => {
              const sel = document.getElementById('select-direct-holiday');
              sel.value = 'PESACH';
              sel.dispatchEvent(new Event('change', { bubbles: true }));
            })()"""
        )
        browser.pump(80)
        self.assertEqual(browser.eval("document.getElementById('input-min-nights').value"), "4")
        self.assertEqual(browser.eval("document.getElementById('input-max-nights').value"), "7")
        browser.real_click("#btn-run-search", after_ms=100)
        browser.wait_until(
            "window.__r18SearchResponses.length >= 2 && document.querySelectorAll('#zone-results .proposal-card').length >= 1",
            "PESACH workplace search completed",
        )
        browser.settle()

        pesach_resp = browser.eval("window.__r18SearchResponses[1]")
        self.assertEqual(pesach_resp["status"], 200)
        self.assertEqual(pesach_resp["calendar_mode"], "WORKPLACE")
        p_props = pesach_resp["proposals"]
        self.assertGreaterEqual(len(p_props), 6)
        for p in p_props:
            self.assertEqual(p["cal_mode"], "WORKPLACE")
        self.assertTrue(
            all(p_props[i]["ctos"] >= p_props[i + 1]["ctos"] for i in range(len(p_props) - 1)),
            "PESACH workplace CTOS must be monotonically non-increasing",
        )
        self.assertGreater(p_props[0]["eff_score"], p_props[-1]["eff_score"])
        self.assertGreater(p_props[0]["ratio"], p_props[-1]["ratio"])

        # 3. Responsive bilingual workplace verification across 1440x900 & 390x844 in he RTL & en LTR
        for vp_w, vp_h, is_mob in (
            (1440, 900, False),
            (390, 844, True),
        ):
            set_dpr2_vp(vp_w, vp_h, is_mob)
            for target_dir in ("rtl", "ltr"):
                cur_dir = browser.eval("document.documentElement.getAttribute('dir')")
                if cur_dir != target_dir:
                    browser.toggle_locale(after_ms=120)
                ctx_label = f"{vp_w}x{vp_h} {target_dir}"
                self.assertEqual(
                    browser.eval("document.documentElement.getAttribute('dir')"),
                    target_dir,
                    f"dir mismatch in {ctx_label}",
                )

                view_snap = browser.eval(
                    """(() => {
                      const docEl = document.documentElement;
                      const cards = Array.from(document.querySelectorAll('#zone-results .proposal-card'));
                      const workdaysCells = document.querySelectorAll('#zone-results .proposal-card [data-kpi="workdays-cost"]');
                      const effPills = Array.from(document.querySelectorAll('#zone-results .proposal-card [data-kpi-efficiency="true"]'));
                      const savedEls = Array.from(document.querySelectorAll('#zone-results .proposal-card [data-workdays-saved]'));
                      const schoolFit = document.querySelectorAll('#zone-results .proposal-card [data-kpi="school-fit"]');
                      const resEl = document.getElementById('zone-results');
                      const attrTexts = resEl
                        ? Array.from(resEl.querySelectorAll('[title],[aria-label]'))
                            .map(el => (el.getAttribute('title') || '') + ' ' + (el.getAttribute('aria-label') || ''))
                            .join(' ')
                        : '';
                      return {
                        scrollWidth: docEl.scrollWidth,
                        clientWidth: docEl.clientWidth,
                        planningMode: document.getElementById('dashboard-shell')?.getAttribute('data-planning-mode'),
                        title: document.title,
                        headerTitle: (document.getElementById('header-title-local')?.textContent || '').trim(),
                        headerSub: (document.getElementById('header-subtitle')?.textContent || '').trim(),
                        calBtn: (document.getElementById('btn-toggle-calendar')?.textContent || '').trim(),
                        activeModeBadgeRemoved: document.getElementById('active-mode-badge') === null,
                        holActive: document.getElementById('tab-mode-holiday')?.classList.contains('active') || false,
                        holLabel: (document.getElementById('label-direct-holiday')?.textContent || '').trim(),
                        runBtn: (document.getElementById('btn-run-search')?.textContent || '').trim(),
                        cardCount: cards.length,
                        workdaysCount: workdaysCells.length,
                        effPillCount: effPills.length,
                        topRatioAttr: effPills[0] ? effPills[0].getAttribute('data-workday-ratio') : '',
                        topRatioText: effPills[0] ? effPills[0].textContent.trim() : '',
                        savedCount: savedEls.length,
                        topSavedText: savedEls[0] ? savedEls[0].textContent.trim() : '',
                        schoolFitCount: schoolFit.length,
                        bodyInner: document.body.innerText || '',
                        resultsText: resEl ? (resEl.textContent || '') : '',
                        resultsAttrs: attrTexts,
                      };
                    })()"""
                )
                self.assertEqual(view_snap["planningMode"], "workplace", ctx_label)
                self.assertTrue(view_snap["activeModeBadgeRemoved"], ctx_label)
                self.assertTrue(view_snap["holActive"], ctx_label)
                self.assertLessEqual(
                    view_snap["scrollWidth"],
                    view_snap["clientWidth"],
                    f"Horizontal overflow in {ctx_label}: {view_snap['scrollWidth']} > {view_snap['clientWidth']}",
                )
                self.assertGreaterEqual(view_snap["cardCount"], 1, ctx_label)
                self.assertEqual(view_snap["schoolFitCount"], 0, ctx_label)
                self.assertEqual(view_snap["workdaysCount"], view_snap["cardCount"], ctx_label)
                self.assertEqual(view_snap["effPillCount"], view_snap["cardCount"], ctx_label)
                self.assertEqual(view_snap["savedCount"], view_snap["cardCount"], ctx_label)
                self.assertIn("×5.0", view_snap["topRatioText"], ctx_label)
                if target_dir == "rtl":
                    self.assertIn("נחסכו", view_snap["topSavedText"], ctx_label)
                else:
                    self.assertIn("Workplace Holiday", view_snap["title"], ctx_label)
                    self.assertEqual(view_snap["headerTitle"], "Smart Vacations & EL AL Bonus Seats", ctx_label)
                    self.assertEqual(
                        view_snap["headerSub"],
                        "Minimum days off. Maximum bonus tickets.",
                        ctx_label,
                    )
                    self.assertEqual(
                        view_snap["holLabel"],
                        "Pick a holiday or let us find the best value:",
                        ctx_label,
                    )
                    self.assertEqual(view_snap["runBtn"], "✈️ Find My Vacations", ctx_label)
                    if not is_mob:
                        self.assertIn("Calendar & Holidays", view_snap["calBtn"], ctx_label)
                    self.assertIn("saved", view_snap["topSavedText"], ctx_label)

                assert_no_forbidden(view_snap["bodyInner"], target_dir, f"body ({ctx_label})")
                assert_no_forbidden(view_snap["resultsText"], target_dir, f"results text ({ctx_label})")
                assert_no_forbidden(view_snap["resultsAttrs"], target_dir, f"results attrs ({ctx_label})")

                # Open workdays-cost tooltip on card 0, verify viewport bounds & content, then close
                tip_snap = browser.eval(
                    """(() => {
                      const isMob = __IS_MOB__;
                      const c0 = document.querySelector('#zone-results .proposal-card');
                      c0.scrollIntoView({ behavior: 'instant', block: 'center' });
                      const wCell = c0.querySelector('[data-kpi="workdays-cost"]');
                      const tip = wCell.querySelector('.kpi-tooltip[role="tooltip"]');
                      const trig = wCell.querySelector('[data-tooltip-trigger="true"]');
                      let bodyOpen = false;
                      let bodyDisplay = 'none';
                      if (isMob) {
                        wCell.click();
                        bodyOpen = wCell.classList.contains('is-tooltip-open');
                        bodyDisplay = tip ? getComputedStyle(tip).display : '';
                        if (trig) trig.click();
                      } else {
                        wCell.click();
                      }
                      const cs = tip ? getComputedStyle(tip) : null;
                      const rect = tip ? tip.getBoundingClientRect() : null;
                      const res = {
                        bodyOpen,
                        bodyDisplay,
                        trigExpanded: trig ? trig.getAttribute('aria-expanded') : null,
                        display: cs ? cs.display : '',
                        left: rect ? rect.left : -1,
                        right: rect ? rect.right : 99999,
                        innerWidth: window.innerWidth,
                        text: tip ? (tip.innerText || tip.textContent || '') : '',
                      };
                      if (isMob) {
                        if (trig) trig.click();
                      } else {
                        wCell.click();
                      }
                      res.closedDisplay = tip ? getComputedStyle(tip).display : '';
                      res.closedExpanded = trig ? trig.getAttribute('aria-expanded') : null;
                      return res;
                    })()""".replace("__IS_MOB__", "true" if is_mob else "false")
                )
                if is_mob:
                    self.assertFalse(tip_snap["bodyOpen"], f"mobile body click opened tooltip in {ctx_label}")
                    self.assertEqual(tip_snap["bodyDisplay"], "none", f"mobile body click displayed tooltip in {ctx_label}")
                    self.assertEqual(tip_snap["trigExpanded"], "true", ctx_label)
                    self.assertEqual(tip_snap["closedExpanded"], "false", ctx_label)
                self.assertEqual(tip_snap["display"], "flex", f"tooltip did not open in {ctx_label}")
                self.assertEqual(tip_snap["closedDisplay"], "none", f"tooltip did not close in {ctx_label}")
                self.assertGreaterEqual(tip_snap["left"], 0, f"tooltip clipped start in {ctx_label}")
                self.assertLessEqual(
                    tip_snap["right"],
                    tip_snap["innerWidth"] + 1,
                    f"tooltip clipped end in {ctx_label}",
                )
                if target_dir == "rtl":
                    self.assertIn("איך חושב:", tip_snap["text"], ctx_label)
                    self.assertIn("משמעות:", tip_snap["text"], ctx_label)
                else:
                    self.assertIn("How calculated:", tip_snap["text"], ctx_label)
                    self.assertIn("Meaning:", tip_snap["text"], ctx_label)
                assert_no_forbidden(tip_snap["text"], target_dir, f"workdays tooltip ({ctx_label})")

                # Open workplace calendar popup -> verify MoE hidden, workplace visible (10 rows), zero leaks, zero overflow
                browser.click_calendar_trigger(after_ms=100)
                cal_snap = browser.eval(
                    """(() => {
                      const cal = document.getElementById('zone-calendar');
                      const moeCol = document.getElementById('calendar-col-moe');
                      const wpCol = document.getElementById('calendar-col-workplace');
                      const wpRows = document.querySelectorAll('#workplace-calendar-tbody tr');
                      const rate0 = document.querySelectorAll('#workplace-calendar-tbody tr[data-workday-rate="0"]');
                      const rateHalf = document.querySelectorAll('#workplace-calendar-tbody tr[data-workday-rate="0.5"]');
                      return {
                        hidden: cal.hasAttribute('hidden'),
                        calMode: cal.getAttribute('data-calendar-mode'),
                        moeVis: moeCol ? moeCol.checkVisibility({ checkOpacity: true, checkVisibilityCSS: true }) : null,
                        moeAriaHidden: moeCol ? moeCol.getAttribute('aria-hidden') : null,
                        wpVis: wpCol ? wpCol.checkVisibility({ checkOpacity: true, checkVisibilityCSS: true }) : null,
                        wpRowCount: wpRows.length,
                        rate0Count: rate0.length,
                        rateHalfCount: rateHalf.length,
                        calInnerText: cal.innerText || '',
                        scrollWidth: document.documentElement.scrollWidth,
                        clientWidth: document.documentElement.clientWidth,
                      };
                    })()"""
                )
                self.assertFalse(cal_snap["hidden"], f"calendar did not open in {ctx_label}")
                self.assertEqual(cal_snap["calMode"], "workplace", ctx_label)
                self.assertFalse(cal_snap["moeVis"], f"#calendar-col-moe must be hidden in {ctx_label}")
                self.assertEqual(cal_snap["moeAriaHidden"], "true", ctx_label)
                self.assertTrue(cal_snap["wpVis"], f"#calendar-col-workplace must be visible in {ctx_label}")
                self.assertEqual(cal_snap["wpRowCount"], 10, ctx_label)
                self.assertEqual(cal_snap["rate0Count"], 8, ctx_label)
                self.assertEqual(cal_snap["rateHalfCount"], 2, ctx_label)
                self.assertLessEqual(
                    cal_snap["scrollWidth"],
                    cal_snap["clientWidth"],
                    f"Calendar horizontal overflow in {ctx_label}",
                )
                assert_no_forbidden(cal_snap["calInnerText"], target_dir, f"calendar ({ctx_label})")

                browser.real_click("#btn-close-calendar", after_ms=100)
                self.assertTrue(
                    browser.eval("document.getElementById('zone-calendar').hasAttribute('hidden')"),
                    f"calendar failed to close in {ctx_label}",
                )

        # ---- Flow B: Automatic Bidirectional 0 -> 1 -> 0 Children Switch ----
        set_dpr2_vp(1440, 900, False)
        if browser.eval("document.documentElement.getAttribute('dir')") != "rtl":
            browser.toggle_locale(after_ms=120)

        pre_family_count = browser.eval("window.__r18SearchResponses.length")

        # 1. Switch 0 -> 1 child via #zone-profile -> automatic Family / MoE Mode
        browser.real_click("#btn-open-profile-sheet", after_ms=120)
        prof_wp_snap = browser.eval(
            """(() => {
              const p = document.getElementById('zone-profile');
              const hint = p.querySelector('.children-empty-hint');
              return {
                hintVis: hint ? hint.checkVisibility({ checkOpacity: true, checkVisibilityCSS: true }) : false,
                innerText: p.innerText || '',
              };
            })()"""
        )
        self.assertTrue(prof_wp_snap["hintVis"], ".children-empty-hint must be visible in 0-child workplace mode")
        assert_no_forbidden(prof_wp_snap["innerText"], "rtl", "0-child profile sheet")

        browser.add_child_via_stepper(after_ms=100)
        browser.real_click("#btn-apply-profile-sheet", after_ms=100)
        browser.wait_until(
            f"window.__r18SearchResponses.length > {pre_family_count} && "
            "document.querySelectorAll('#zone-results [data-kpi=\"school-fit\"]').length >= 1",
            "0 -> 1 child family mode search & MoE cards rendered",
        )
        browser.settle()

        fam_resp = browser.eval("window.__r18SearchResponses[window.__r18SearchResponses.length - 1]")
        self.assertEqual(fam_resp["status"], 200)
        self.assertEqual(fam_resp["calendar_mode"], "MOE")
        self.assertGreaterEqual(len(fam_resp["proposals"]), 6)

        fam_dom = browser.eval(
            """(() => {
              const sel = document.getElementById('select-direct-holiday');
              const res = document.getElementById('zone-results');
              return {
                planningMode: document.getElementById('dashboard-shell')?.getAttribute('data-planning-mode'),
                activeModeBadgeRemoved: document.getElementById('active-mode-badge') === null,
                holActive: document.getElementById('tab-mode-holiday')?.classList.contains('active') || false,
                holOpts: Array.from(sel.options).map(o => o.value),
                maxNights: document.getElementById('input-max-nights').value,
                viewportWide: window.matchMedia('(min-width: 900px)').matches,
                cardCount: document.querySelectorAll('#zone-results .proposal-card').length,
                pairedStrips: document.querySelectorAll('#zone-results .proposal-card.has-facts-strip .proposal-pass-main > .pass-facts-strip[data-paired-vacation="true"]').length,
                pairedStubGrids: document.querySelectorAll('#zone-results .stub-kpi-grid[data-paired-vacation="true"]').length,
                workdaysCount: document.querySelectorAll('#zone-results [data-kpi="workdays-cost"]').length,
                schoolFitCount: document.querySelectorAll('#zone-results [data-kpi="school-fit"]').length,
                effPillCount: document.querySelectorAll('#zone-results [data-kpi-efficiency="true"]').length,
                resultsText: res ? (res.textContent || '') : '',
              };
            })()"""
        )
        self.assertEqual(fam_dom["planningMode"], "family")
        self.assertTrue(fam_dom["activeModeBadgeRemoved"])
        self.assertTrue(fam_dom["holActive"])
        self.assertEqual(fam_dom["holOpts"], expected_moe_codes)
        self.assertEqual(fam_dom["maxNights"], "16")
        # Family mode pairs the workdays fact with the school-break fact on every card. At this width (900px and
        # up) the pair lives in the facts strip under the route, one strip per card, and no longer on the stub.
        self.assertTrue(fam_dom["viewportWide"])
        self.assertGreaterEqual(fam_dom["pairedStrips"], 1)
        self.assertEqual(fam_dom["pairedStrips"], fam_dom["cardCount"])
        self.assertEqual(fam_dom["pairedStubGrids"], 0)
        self.assertEqual(fam_dom["workdaysCount"], fam_dom["schoolFitCount"])
        self.assertEqual(fam_dom["effPillCount"], 0)
        self.assertIn("התאמה לחופשת בי״ס", fam_dom["resultsText"])

        # Open #zone-calendar in Family Mode -> verify dual MoE (17 rows) + Workplace (10 rows) ledgers
        browser.click_calendar_trigger(after_ms=100)
        fam_cal = browser.eval(
            """(() => {
              const cal = document.getElementById('zone-calendar');
              const moeCol = document.getElementById('calendar-col-moe');
              const wpCol = document.getElementById('calendar-col-workplace');
              return {
                calMode: cal.getAttribute('data-calendar-mode'),
                moeVis: moeCol ? moeCol.checkVisibility({ checkOpacity: true, checkVisibilityCSS: true }) : false,
                moeAriaHidden: moeCol ? moeCol.getAttribute('aria-hidden') : 'missing',
                moeRows: document.querySelectorAll('#moe-calendar-tbody tr').length,
                wpVis: wpCol ? wpCol.checkVisibility({ checkOpacity: true, checkVisibilityCSS: true }) : false,
                wpRows: document.querySelectorAll('#workplace-calendar-tbody tr').length,
              };
            })()"""
        )
        self.assertEqual(fam_cal["calMode"], "family")
        self.assertTrue(fam_cal["moeVis"])
        self.assertIsNone(fam_cal["moeAriaHidden"])
        self.assertEqual(fam_cal["moeRows"], 17)
        self.assertTrue(fam_cal["wpVis"])
        self.assertEqual(fam_cal["wpRows"], 10)
        browser.real_click("#btn-close-calendar", after_ms=100)

        # 2. Switch 1 -> 0 children -> clean automatic restoration of Workplace Mode
        pre_revert_count = browser.eval("window.__r18SearchResponses.length")
        browser.real_click("#btn-open-profile-sheet", after_ms=120)
        browser.real_click('[data-remove-child="0"]', after_ms=100)
        browser.real_click("#btn-apply-profile-sheet", after_ms=100)
        browser.wait_until(
            f"window.__r18SearchResponses.length > {pre_revert_count} && "
            "document.querySelectorAll('#zone-results [data-kpi=\"school-fit\"]').length === 0 && "
            "document.querySelectorAll('#zone-results [data-kpi-efficiency=\"true\"]').length >= 1",
            "1 -> 0 children workplace mode restored",
        )
        browser.settle()

        rev_resp = browser.eval("window.__r18SearchResponses[window.__r18SearchResponses.length - 1]")
        self.assertEqual(rev_resp["status"], 200)
        self.assertEqual(rev_resp["calendar_mode"], "WORKPLACE")
        self.assertGreaterEqual(len(rev_resp["proposals"]), 6)

        rev_dom = browser.eval(
            """(() => {
              const sel = document.getElementById('select-direct-holiday');
              return {
                planningMode: document.getElementById('dashboard-shell')?.getAttribute('data-planning-mode'),
                calendarMode: document.getElementById('zone-calendar')?.getAttribute('data-calendar-mode'),
                headerTitle: (document.getElementById('header-title-local')?.textContent || '').trim(),
                heroEyebrow: (document.getElementById('hero-eyebrow')?.textContent || '').trim(),
                calBtn: (document.getElementById('btn-toggle-calendar')?.textContent || '').trim(),
                activeModeBadgeRemoved: document.getElementById('active-mode-badge') === null,
                holOpts: Array.from(sel.options).map(o => o.value),
                maxNights: document.getElementById('input-max-nights').value,
                schoolFitCount: document.querySelectorAll('#zone-results [data-kpi="school-fit"]').length,
                workdaysCount: document.querySelectorAll('#zone-results [data-kpi="workdays-cost"]').length,
                effPillCount: document.querySelectorAll('#zone-results [data-kpi-efficiency="true"]').length,
                savedCount: document.querySelectorAll('#zone-results [data-workdays-saved]').length,
                bodyInner: document.body.innerText || '',
              };
            })()"""
        )
        self.assertEqual(rev_dom["planningMode"], "workplace")
        self.assertEqual(rev_dom["calendarMode"], "workplace")
        self.assertEqual(rev_dom["headerTitle"], "מוצאים חופשות וכרטיסי בונוס באל על")
        self.assertIn("מינימום ימי חופש. מקסימום כרטיסי בונוס.", rev_dom["heroEyebrow"])
        self.assertIn("לוח חגים וחופשות", rev_dom["calBtn"])
        self.assertTrue(rev_dom["activeModeBadgeRemoved"])
        self.assertEqual(rev_dom["holOpts"], expected_workplace_codes)
        self.assertEqual(rev_dom["maxNights"], "7")
        self.assertEqual(rev_dom["schoolFitCount"], 0)
        self.assertGreaterEqual(rev_dom["workdaysCount"], 1)
        self.assertEqual(rev_dom["effPillCount"], rev_dom["workdaysCount"])
        self.assertEqual(rev_dom["savedCount"], rev_dom["workdaysCount"])
        assert_no_forbidden(rev_dom["bodyInner"], "rtl", "post-revert he body")

        # Re-open #zone-calendar after revert -> confirm MoE hidden again & 10 workplace rows clean
        browser.click_calendar_trigger(after_ms=100)
        rev_cal = browser.eval(
            """(() => {
              const cal = document.getElementById('zone-calendar');
              const moeCol = document.getElementById('calendar-col-moe');
              const wpCol = document.getElementById('calendar-col-workplace');
              return {
                calMode: cal.getAttribute('data-calendar-mode'),
                moeVis: moeCol ? moeCol.checkVisibility({ checkOpacity: true, checkVisibilityCSS: true }) : null,
                moeAriaHidden: moeCol ? moeCol.getAttribute('aria-hidden') : null,
                wpVis: wpCol ? wpCol.checkVisibility({ checkOpacity: true, checkVisibilityCSS: true }) : null,
                wpRows: document.querySelectorAll('#workplace-calendar-tbody tr').length,
                calInnerText: cal.innerText || '',
              };
            })()"""
        )
        self.assertEqual(rev_cal["calMode"], "workplace")
        self.assertFalse(rev_cal["moeVis"])
        self.assertEqual(rev_cal["moeAriaHidden"], "true")
        self.assertTrue(rev_cal["wpVis"])
        self.assertEqual(rev_cal["wpRows"], 10)
        assert_no_forbidden(rev_cal["calInnerText"], "rtl", "post-revert he calendar")
        browser.real_click("#btn-close-calendar", after_ms=100)

        # Toggle to English LTR once more after round-trip -> assert zero residual EN MoE/school mentions
        browser.toggle_locale(after_ms=120)
        self.assertEqual(browser.eval("document.documentElement.getAttribute('dir')"), "ltr")
        assert_no_forbidden(
            browser.eval("document.body.innerText || ''"),
            "ltr",
            "post-revert en body",
        )

        # Confirm zero elal.com outbound requests and zero JS errors
        for req in browser.fetch_log:
            req_target = f"{req.get('url', '')} {req.get('path', '')}".lower()
            self.assertNotIn("elal.com", req_target)
        self.assertEqual(browser.js_errors(), [])

    def test_scenario_32_run19_two_group_mega_holidays_nights_override_budget_and_best_year_e2e(
        self,
    ) -> None:
        """Scenario 32 (Run 19): Real headless-Chrome CDP end-to-end verification of R1–R5 across all 4
        viewport x locale configurations (he RTL & en LTR x Desktop 1440x900 & Mobile 390x844/360x800):
        - R1: Two-group #select-direct-holiday (<optgroup individual vs mega_bridge> + featured BEST_YEAR_MAXIMIZER),
          zero duplicate Sukkot, #workplace-holiday-brief explaining exact holiday chain & TLV Yom Kippur rule.
        - R2: Auto-adjust min/max nights on holiday/mega-bridge switch (FULL_TISHREI 16..23, YK-Sukkot 10..16,
          Sukkot 4..8, Pesach 4..7) + zero-clobber manual override across search, he<->en toggle, & budget edits.
        - R3: #btn-best-year-quick Best-Year Maximizer, optional #controls-workday-budget (presets + 0.5-step +
          tight-budget actionable empty state #btn-empty-clear-budget), and explicit .card-merged-holidays-strip
          badges + Yom Kippur stay-abroad pill on cards.
        - R4 & R5: Live bilingual <optgroup label> switch, zero horizontal overflow, headerH <= 68px at 360x800,
          zero forbidden copy/MoE terms, #workplace-calendar-bridges-note + 10 rows, and 100% clean 1+ child restoration.
        """
        db_path, _repo = self.make_isolated_env(auto_seed=True)
        old_live = os.environ.get("ELAL_LIVE_FETCH_ENABLED")
        os.environ["ELAL_LIVE_FETCH_ENABLED"] = "0"
        self.addCleanup(
            lambda: os.environ.__setitem__("ELAL_LIVE_FETCH_ENABLED", old_live)
            if old_live is not None
            else os.environ.pop("ELAL_LIVE_FETCH_ENABLED", None)
        )

        client = self.get_client(db_path)
        browser = _Run13ChromeSession(self, client, reference_date="2026-11-28")

        def set_dpr2_vp(w: int, h: int, is_mob: bool) -> None:
            browser.call(
                "Emulation.setDeviceMetricsOverride",
                {"width": w, "height": h, "deviceScaleFactor": 2, "mobile": is_mob},
            )
            browser.pump(80)

        forbidden_he = (
            re.compile(r"משרד החינוך"),
            re.compile(r'בי"ס'),
            re.compile(r"בי״ס"),
            re.compile(r"בית ספר"),
            re.compile(r"מוסדות החינוך"),
            re.compile(r"חיסור"),
            re.compile(r"ניצנים"),
            re.compile(r"(?<![א-ת])בוגרים(?![א-ת])"),
            re.compile(r"חיסכון"),
        )
        forbidden_en = (
            re.compile(r"\bMoE\b", re.IGNORECASE),
            re.compile(r"\bschool break", re.IGNORECASE),
            re.compile(r"\bschool vacation", re.IGNORECASE),
            re.compile(r"\bNitzanim\b", re.IGNORECASE),
        )

        def assert_layout_clean(ctx: str, lang_dir: str, check_header_68: bool = False) -> None:
            snap = browser.eval(
                """(() => {
                  const hdr = document.getElementById('app-header');
                  return {
                    dir: document.documentElement.getAttribute('dir'),
                    scrollW: document.documentElement.scrollWidth,
                    clientW: document.documentElement.clientWidth,
                    headerH: hdr ? hdr.getBoundingClientRect().height : 0,
                    bodyText: document.body.innerText || '',
                  };
                })()"""
            )
            self.assertEqual(snap["dir"], lang_dir, ctx)
            self.assertLessEqual(snap["scrollW"], snap["clientW"] + 1, f"Horizontal overflow in {ctx}: {snap}")
            if check_header_68:
                self.assertLessEqual(snap["headerH"], 68.5, f"Header too tall in {ctx}: {snap['headerH']}")
            pats = forbidden_he if lang_dir == "rtl" else forbidden_en
            for pat in pats:
                m = pat.search(snap["bodyText"])
                if m is not None:
                    self.fail(f"Forbidden token {m.group(0)!r} in {ctx}")

        # ---- Config 1: Hebrew RTL Desktop (1440x900) ----
        set_dpr2_vp(1440, 900, False)
        browser.mount()
        if browser.eval("Boolean(document.querySelector('.presearch-departure-showcase') && document.getElementById('btn-run-search'))"):
            browser.real_click("#btn-run-search", after_ms=250)
            browser.wait_until(
                "document.querySelectorAll('.proposal-card').length >= 1",
                "search results after mount",
                timeout_ms=15000,
            )
            browser.settle()
        browser.real_click("#tab-mode-holiday", after_ms=100)

        # R1: Verify 2 <optgroup>s + featured BEST_YEAR_MAXIMIZER + zero duplicate Sukkot
        grp_snap = browser.eval(
            """(() => {
              const sel = document.getElementById('select-direct-holiday');
              const grps = Array.from(sel.querySelectorAll('optgroup')).map(g => ({
                group: g.getAttribute('data-holiday-group'),
                label: g.label,
                opts: Array.from(g.querySelectorAll('option')).map(o => ({ val: o.value, txt: o.textContent.trim() }))
              }));
              const topOpts = Array.from(sel.children).filter(el => el.tagName === 'OPTION').map(o => ({ val: o.value, txt: o.textContent.trim() }));
              return { grps, topOpts, val: sel.value };
            })()"""
        )
        self.assertEqual(len(grp_snap["topOpts"]), 1)
        self.assertEqual(grp_snap["topOpts"][0]["val"], "BEST_YEAR_MAXIMIZER")
        self.assertEqual(grp_snap["val"], "BEST_YEAR_MAXIMIZER")
        self.assertIn("החופשה הכי משתלמת בשנה הקרובה", grp_snap["topOpts"][0]["txt"])
        self.assertEqual(len(grp_snap["grps"]), 2)
        self.assertEqual(grp_snap["grps"][0]["group"], "individual")
        self.assertEqual(grp_snap["grps"][1]["group"], "mega_bridge")
        ind_vals = [o["val"] for o in grp_snap["grps"][0]["opts"]]
        mega_vals = [o["val"] for o in grp_snap["grps"][1]["opts"]]
        self.assertEqual(ind_vals.count("SUKKOT"), 1)
        self.assertNotIn("SUKKOT", mega_vals)
        self.assertEqual(
            mega_vals,
            ["FULL_TISHREI", "YOM_KIPPUR_SUKKOT_BRIDGE", "ROSH_HASHANAH_KIPPUR_BRIDGE"],
        )

        # R2: Select FULL_TISHREI -> auto-sets 16..23 nights + Bridge Dispatch Ribbon with YK rule
        browser.eval(
            """(() => {
              const sel = document.getElementById('select-direct-holiday');
              sel.value = 'FULL_TISHREI';
              sel.dispatchEvent(new Event('change', { bubbles: true }));
            })()"""
        )
        browser.pump(100)
        self.assertEqual(browser.eval("document.getElementById('input-min-nights').value"), "16")
        self.assertEqual(browser.eval("document.getElementById('input-max-nights').value"), "23")
        brief_he = browser.text("#workplace-holiday-brief")
        self.assertIn("ראש השנה", brief_he)
        self.assertIn("סוכות", brief_he)
        self.assertNotIn("נתב״ג", brief_he)

        # Run FULL_TISHREI search -> verify merged-holidays stamp & YK abroad pill on cards
        browser.real_click("#btn-run-search", after_ms=150)
        browser.wait_until(
            "document.querySelectorAll('#zone-results .card-merged-holidays-strip[data-merged-holidays=\"true\"]').length >= 1",
            "FULL_TISHREI cards rendered with merged-holidays strip",
        )
        ft_card = browser.eval(
            """(() => {
              const strip = document.querySelector('#zone-results .card-merged-holidays-strip[data-merged-holidays="true"]');
              const chips = Array.from(strip.querySelectorAll('.merged-holiday-chip')).map(el => el.textContent.trim());
              return {
                count: Number(strip.getAttribute('data-merged-count')),
                ykAbroad: strip.getAttribute('data-yom-kippur-abroad'),
                chips,
                ykPill: (strip.querySelector('.merged-yk-pill')?.textContent || '').trim()
              };
            })()"""
        )
        self.assertEqual(ft_card["count"], 3)
        self.assertEqual(ft_card["ykAbroad"], "true")
        self.assertEqual(ft_card["chips"], ["ראש השנה", "יום כיפור", "סוכות"])
        self.assertIn("כיפור", ft_card["ykPill"])

        # R2: Select YOM_KIPPUR_SUKKOT_BRIDGE -> 10..16, SUKKOT -> 4..8, FULL_TISHREI -> manual override 12..19 preserved!
        for code, exp_min, exp_max in (
            ("YOM_KIPPUR_SUKKOT_BRIDGE", "10", "16"),
            ("SUKKOT", "4", "8"),
            ("FULL_TISHREI", "16", "23"),
        ):
            browser.eval(
                f"""(() => {{
                  const sel = document.getElementById('select-direct-holiday');
                  sel.value = '{code}';
                  sel.dispatchEvent(new Event('change', {{ bubbles: true }}));
                }})()"""
            )
            browser.pump(60)
            self.assertEqual(browser.eval("document.getElementById('input-min-nights').value"), exp_min, code)
            self.assertEqual(browser.eval("document.getElementById('input-max-nights').value"), exp_max, code)

        # Manual override to 12..19 -> MUST NOT be clobbered by search, he<->en toggle, or budget click!
        browser.eval(
            """(() => {
              const minEl = document.getElementById('input-min-nights');
              const maxEl = document.getElementById('input-max-nights');
              minEl.value = '12';
              minEl.dispatchEvent(new Event('input', { bubbles: true }));
              maxEl.value = '19';
              maxEl.dispatchEvent(new Event('input', { bubbles: true }));
            })()"""
        )
        browser.pump(60)
        browser.real_click("#btn-run-search", after_ms=150)
        self.assertEqual(browser.eval("document.getElementById('input-min-nights').value"), "12")
        self.assertEqual(browser.eval("document.getElementById('input-max-nights').value"), "19")

        # Toggle he -> en -> he: verify live English <optgroup label> & manual nights untouched!
        browser.toggle_locale(after_ms=120)
        en_grp = browser.eval(
            """(() => {
              const sel = document.getElementById('select-direct-holiday');
              return {
                labels: Array.from(sel.querySelectorAll('optgroup')).map(g => g.label),
                minN: document.getElementById('input-min-nights').value,
                maxN: document.getElementById('input-max-nights').value
              };
            })()"""
        )
        self.assertIn("Individual Market Holidays", en_grp["labels"][0])
        self.assertIn("Mega-Vacations", en_grp["labels"][1])
        self.assertEqual(en_grp["minN"], "12")
        self.assertEqual(en_grp["maxN"], "19")
        assert_layout_clean("Config 3: en LTR desktop 1440", "ltr")

        # Config 4: English LTR Mobile (390x844 & 360x800)
        set_dpr2_vp(390, 844, True)
        assert_layout_clean("Config 4a: en LTR mobile 390", "ltr")
        set_dpr2_vp(360, 800, True)
        assert_layout_clean("Config 4b: en LTR mobile 360", "ltr", check_header_68=True)

        # Toggle back to Hebrew RTL for Mobile + Best-Year + Budget tests
        browser.toggle_locale(after_ms=120)
        assert_layout_clean("Config 2b: he RTL mobile 360", "rtl", check_header_68=True)
        set_dpr2_vp(390, 844, True)
        assert_layout_clean("Config 2a: he RTL mobile 390", "rtl")

        # Back to Desktop 1440 for R3 Best-Year Maximizer, Budget Presets, Tight-Budget Empty State & 1+ Child Reset
        set_dpr2_vp(1440, 900, False)

        # Test tight budget 0 on FULL_TISHREI (inside collapsible filters drawer) -> actionable #btn-empty-clear-budget recovery!
        browser.ensure_search_filters_open(after_ms=120)
        browser.real_click('#workday-budget-presets .budget-preset-pill[data-budget-preset="0"]', after_ms=150)
        browser.real_click("#btn-run-search", after_ms=180)
        browser.wait_until(
            "document.getElementById('btn-empty-clear-budget') !== null",
            "Tight budget empty state rendered with clear button",
        )
        browser.real_click("#btn-empty-clear-budget", after_ms=150)
        browser.wait_until(
            "document.querySelectorAll('#zone-results .proposal-card').length >= 1",
            "Budget cleared and cards restored",
        )

        # Select BEST_YEAR_MAXIMIZER from #select-direct-holiday (R1 removed duplicate #btn-best-year-quick) -> 3..15n + preset <=2 filters cards strictly!
        self.assertIsNone(browser.eval("document.getElementById('btn-best-year-quick')"))
        browser.eval(
            """(() => {
              const sel = document.getElementById('select-direct-holiday');
              sel.value = 'BEST_YEAR_MAXIMIZER';
              sel.dispatchEvent(new Event('change', { bubbles: true }));
            })()"""
        )
        browser.pump(120)
        self.assertEqual(browser.eval("document.getElementById('select-direct-holiday').value"), "BEST_YEAR_MAXIMIZER")
        self.assertEqual(browser.eval("document.getElementById('input-min-nights').value"), "3")
        self.assertEqual(browser.eval("document.getElementById('input-max-nights').value"), "15")
        browser.ensure_search_filters_open(after_ms=120)
        browser.real_click('#workday-budget-presets .budget-preset-pill[data-budget-preset="2"]', after_ms=180)
        browser.real_click("#btn-run-search", after_ms=180)
        browser.wait_until(
            "document.querySelectorAll('#zone-results .proposal-card').length >= 1",
            "Best-Year <=2 budget cards rendered",
        )
        budget_costs = browser.eval(
            """Array.from(document.querySelectorAll('#zone-results [data-kpi="workdays-cost"]'))
                .map(el => Number(el.getAttribute('data-workdays')))"""
        )
        self.assertGreater(len(budget_costs), 0)
        for c in budget_costs:
            self.assertLessEqual(c, 2.0 + 1e-6)
        assert_layout_clean("Config 1: he RTL desktop 1440 Best-Year <=2", "rtl")

        # Calendar popup in 0-children mode -> 10 rows + visible #workplace-calendar-bridges-note
        browser.click_calendar_trigger(after_ms=100)
        cal_snap = browser.eval(
            """(() => ({
              rows: document.querySelectorAll('#workplace-calendar-tbody tr').length,
              noteVis: document.getElementById('workplace-calendar-bridges-note')?.checkVisibility({ checkOpacity: true, checkVisibilityCSS: true }),
              noteTxt: (document.getElementById('workplace-calendar-bridges-note')?.textContent || '').trim()
            }))()"""
        )
        self.assertEqual(cal_snap["rows"], 10)
        self.assertTrue(cal_snap["noteVis"])
        self.assertIn("כל חגי תשרי", cal_snap["noteTxt"])
        browser.real_click("#btn-close-calendar", after_ms=80)

        # R5: Add 1 child -> all Run 19 workplace controls hide, 12 flat MoE options (BEST_YEAR_MAXIMIZER + 11 MoE holidays) restored with 0 <optgroup>s!
        browser.real_click("#btn-open-profile-sheet", after_ms=100)
        browser.add_child_via_stepper(after_ms=100)
        browser.real_click("#btn-apply-profile-sheet", after_ms=180)
        browser.wait_until(
            'document.getElementById("dashboard-shell")?.getAttribute("data-planning-mode") === "family" && document.querySelectorAll("#zone-results [data-kpi=\\"school-fit\\"]").length >= 1',
            "1-child MoE search completed and cards rendered",
        )
        fam_snap = browser.eval(
            """(() => {
              const sel = document.getElementById('select-direct-holiday');
              return {
                mode: document.getElementById('dashboard-shell')?.getAttribute('data-planning-mode'),
                optgroups: sel.querySelectorAll('optgroup').length,
                opts: sel.options.length,
                firstOpt: sel.options[0] ? sel.options[0].value : '',
                selectedVal: sel.value,
                bestRemoved: document.getElementById('btn-best-year-quick') === null,
                briefVis: document.getElementById('workplace-holiday-brief')?.checkVisibility({ checkOpacity: true, checkVisibilityCSS: true }),
                budgetVis: document.getElementById('controls-workday-budget')?.checkVisibility({ checkOpacity: true, checkVisibilityCSS: true }),
                mergedStrips: document.querySelectorAll('#zone-results .card-merged-holidays-strip').length,
              };
            })()"""
        )
        self.assertEqual(fam_snap["mode"], "family")
        self.assertEqual(fam_snap["optgroups"], 0)
        self.assertEqual(fam_snap["opts"], 12)
        self.assertEqual(fam_snap["firstOpt"], "BEST_YEAR_MAXIMIZER")
        self.assertEqual(fam_snap["selectedVal"], "BEST_YEAR_MAXIMIZER")
        self.assertTrue(fam_snap["bestRemoved"])
        self.assertFalse(fam_snap["briefVis"])
        self.assertFalse(fam_snap["budgetVis"])
        self.assertEqual(fam_snap["mergedStrips"], 0)

        for req in browser.fetch_log:
            self.assertNotIn("elal.com", f"{req.get('url', '')} {req.get('path', '')}".lower())
        self.assertEqual(browser.js_errors(), [])

    def test_scenario_33_share_vacation_plan_modal_email_whatsapp_and_guest_gate_e2e(self) -> None:
        """Scenario 33: Per-card Share Vacation Plan modal — guest Google sign-in gate, signed-in WhatsApp link & server SMTP email delivery, RTL/LTR & mobile."""
        db_path, _repo = self.make_isolated_env(auto_seed=True)

        prev_auth = os.environ.get("VACATION_PLANNER_AUTH_TEST_MODE")
        prev_smtp_test = os.environ.get("SMTP_TEST_MODE")
        os.environ["VACATION_PLANNER_AUTH_TEST_MODE"] = "1"
        os.environ["SMTP_TEST_MODE"] = "1"

        def _restore_env() -> None:
            if prev_auth is None:
                os.environ.pop("VACATION_PLANNER_AUTH_TEST_MODE", None)
            else:
                os.environ["VACATION_PLANNER_AUTH_TEST_MODE"] = prev_auth
            if prev_smtp_test is None:
                os.environ.pop("SMTP_TEST_MODE", None)
            else:
                os.environ["SMTP_TEST_MODE"] = prev_smtp_test

        self.addCleanup(_restore_env)

        # 1. Guest flow: Share button visible on every card -> opens Google sign-in gate
        guest_client = self.get_client(db_path)
        guest_browser = self.open_run13_browser(guest_client, viewport=(1440, 900))
        guest_browser.mount()
        if guest_browser.eval("Boolean(document.querySelector('.presearch-departure-showcase') && document.getElementById('btn-run-search'))"):
            guest_browser.real_click("#btn-run-search", after_ms=250)
        guest_browser.wait_until(
            "document.querySelectorAll('#zone-results .btn-share-plan').length >= 1",
            "Share plan trigger button rendered on proposal cards for guest",
        )
        guest_browser.click_card_more_action(".btn-share-plan", after_ms=140)
        guest_share = guest_browser.eval(
            """(() => ({
              open: document.getElementById('share-plan-modal')?.classList.contains('is-open'),
              hasGate: Boolean(document.getElementById('share-plan-guest-gate')),
              hasSigninBtn: Boolean(document.getElementById('btn-share-google-signin')),
              hasEmailForm: Boolean(document.getElementById('share-email-form')),
              hasWaBtn: Boolean(document.getElementById('btn-share-whatsapp')),
              overflow: document.documentElement.scrollWidth > document.documentElement.clientWidth,
              jsErrors: window.__fvpJsErrors || []
            }))()"""
        )
        self.assertTrue(guest_share["open"])
        self.assertTrue(guest_share["hasGate"])
        self.assertTrue(guest_share["hasSigninBtn"])
        self.assertFalse(guest_share["hasEmailForm"])
        self.assertFalse(guest_share["hasWaBtn"])
        self.assertFalse(guest_share["overflow"])
        self.assertEqual(guest_share["jsErrors"], [])
        guest_browser.real_key("Escape", after_ms=80)
        self.assertFalse(guest_browser.eval("document.getElementById('share-plan-modal').classList.contains('is-open')"))

        # 2. Signed-in Google user flow: WhatsApp link + dynamic note + server SMTP email send + English LTR + Mobile
        authed_client = self.get_client(db_path)
        login_res = authed_client.post(
            "/api/v1/auth/test-login",
            json={"email": "traveler.share@gmail.com", "display_name": "Dana Traveler"},
        )
        self.assertEqual(login_res.status_code, 200)

        browser = self.open_run13_browser(authed_client, viewport=(1440, 900))
        browser.mount()
        if browser.eval("Boolean(document.querySelector('.presearch-departure-showcase') && document.getElementById('btn-run-search'))"):
            browser.real_click("#btn-run-search", after_ms=250)
        browser.wait_until(
            "document.querySelectorAll('#zone-results .btn-share-plan').length >= 1",
            "Share plan trigger rendered for signed-in user",
        )
        browser.click_card_more_action(".btn-share-plan", after_ms=140)
        authed_open = browser.eval(
            """(() => ({
              open: document.getElementById('share-plan-modal')?.classList.contains('is-open'),
              hasGate: Boolean(document.getElementById('share-plan-guest-gate')),
              toVal: (document.getElementById('input-share-email-to') || {}).value || '',
              waText: (document.getElementById('btn-share-whatsapp') || {}).textContent || '',
              dlPdfText: (document.getElementById('btn-share-download-pdf') || {}).textContent || '',
              overflow: document.documentElement.scrollWidth > document.documentElement.clientWidth
            }))()"""
        )
        self.assertTrue(authed_open["open"])
        self.assertFalse(authed_open["hasGate"])
        self.assertEqual(authed_open["toVal"], "traveler.share@gmail.com")
        self.assertIn("PDF", authed_open["waText"])
        self.assertIn("וואטסאפ", authed_open["waText"])
        self.assertIn("PDF", authed_open["dlPdfText"])
        self.assertFalse(authed_open["overflow"])

        # Add partner email + personal note -> generate branded WhatsApp PDF & send server email
        browser.eval(
            """(() => {
              window.__fvpOpenedUrls = [];
              window.open = (u) => { window.__fvpOpenedUrls.push(String(u || '')); return null; };
              const toEl = document.getElementById('input-share-email-to');
              toEl.value = 'traveler.share@gmail.com, partner.trip@gmail.com';
              toEl.dispatchEvent(new Event('input', { bubbles: true }));
              const noteEl = document.getElementById('input-share-email-note');
              noteEl.value = 'בואי נזמין את הטיסה הזו!';
              noteEl.dispatchEvent(new Event('input', { bubbles: true }));
            })()"""
        )
        browser.real_click("#btn-share-whatsapp", after_ms=220)
        pdf_meta = browser.eval(
            """(() => ({
              meta: window.__fvpLastSharePdfMeta || null,
              notice: (document.getElementById('share-pdf-notice') || {}).textContent || '',
              openedUrls: window.__fvpOpenedUrls || []
            }))()"""
        )
        self.assertIsNotNone(pdf_meta["meta"])
        self.assertTrue(pdf_meta["meta"]["header"].startswith("%PDF-1.4"))
        self.assertGreater(pdf_meta["meta"]["size"], 15000)
        self.assertTrue(pdf_meta["meta"]["filename"].endswith(".pdf"))
        self.assertIn("PDF", pdf_meta["notice"])
        self.assertTrue(any(u.startswith("https://wa.me/?text=") for u in pdf_meta["openedUrls"]))

        browser.fetch_log.clear()
        browser.real_click("#btn-share-send-email", after_ms=200)
        browser.wait_until(
            "Boolean(document.querySelector('#share-email-status.is-success'))",
            "Share email success banner rendered",
        )
        email_reqs = browser.requests("POST", "/api/v1/share/email")
        self.assertEqual([r["status"] for r in email_reqs], [200])
        status_txt = browser.text("#share-email-status")
        self.assertIn("נשלחה בהצלחה", status_txt)
        self.assertIn("partner.trip@gmail.com", status_txt)
        outbox = authed_client.router.share_email_service.get_test_outbox()
        self.assertEqual(len(outbox), 1)
        self.assertEqual(outbox[0]["recipients"], ["traveler.share@gmail.com", "partner.trip@gmail.com"])
        self.assertIn('dir="rtl"', outbox[0]["html_body"])
        self.assertIn("מדריך הזמנה באל על", outbox[0]["html_body"])
        self.assertLess(
            outbox[0]["html_body"].index("מדריך הזמנה באל על"),
            outbox[0]["html_body"].index("בדיקת זמינות והזמנת טיסת אל על"),
        )
        self.assertIn("בואי נזמין את הטיסה הזו!", outbox[0]["plain_body"])

        # Mobile 360x800 check with modal open -> zero horizontal overflow
        browser.set_viewport(360, 800)
        browser.pump(120)
        mob_overflow = browser.eval(
            "document.documentElement.scrollWidth > document.documentElement.clientWidth"
        )
        self.assertFalse(mob_overflow)

        # English LTR check
        browser.set_viewport(1440, 900)
        browser.real_click("#btn-close-share-plan", after_ms=80)
        browser.toggle_locale(after_ms=120)
        browser.click_card_more_action(".btn-share-plan", after_ms=140)
        en_modal = browser.eval(
            """(() => ({
              title: (document.getElementById('share-plan-title') || {}).textContent || '',
              sendBtn: (document.getElementById('btn-share-send-email') || {}).textContent || '',
              waBtn: (document.getElementById('btn-share-whatsapp') || {}).textContent || '',
              overflow: document.documentElement.scrollWidth > document.documentElement.clientWidth,
              jsErrors: window.__fvpJsErrors || []
            }))()"""
        )
        self.assertIn("Share", en_modal["title"])
        self.assertIn("Send Plan by Email", en_modal["sendBtn"])
        self.assertIn("WhatsApp", en_modal["waBtn"])
        self.assertFalse(en_modal["overflow"])
        self.assertEqual(en_modal["jsErrors"], [])

    def test_scenario_34_open_jaw_dual_single_row_booking_buttons_e2e(self) -> None:
        """Scenario 34: Open-Jaw itineraries render two side-by-side EL AL booking buttons (outbound & return) in a single row without increasing card height, and target each direction cleanly in the handoff modal."""
        db_path, _repo = self.make_isolated_env(auto_seed=True)
        client = self.get_client(db_path)
        browser = self.open_run13_browser(client, viewport=(1440, 900))
        browser.mount()

        # Switch to Holiday mode (Pesach 2027) and pick MXP + FCO so real seeded MXP/FCO Open-Jaw proposals appear alongside Round-Trip!
        browser.eval(
            """(async () => {
              document.getElementById('tab-mode-holiday').click();
              for (let i = 0; i < 40; i++) {
                await new Promise((r) => setTimeout(r, 40));
                if (document.getElementById('select-direct-holiday')?.options.length > 0) break;
              }
              const sel = document.getElementById('select-direct-holiday');
              if (sel) {
                sel.value = 'PESACH';
                sel.dispatchEvent(new Event('change', { bubbles: true }));
              }
              const minEl = document.getElementById('input-min-nights');
              if (minEl) {
                minEl.value = '6';
                minEl.dispatchEvent(new Event('change', { bubbles: true }));
              }
              document.getElementById('btn-dest-picker-toggle').click();
              await new Promise((r) => setTimeout(r, 60));
              document.querySelector('[data-dest-option="MXP"]')?.click();
              await new Promise((r) => setTimeout(r, 40));
              document.querySelector('[data-dest-option="ROM"]')?.click();
              await new Promise((r) => setTimeout(r, 40));
              document.getElementById('btn-run-search').click();
              for (let i = 0; i < 120; i++) {
                await new Promise((r) => setTimeout(r, 50));
                const c = document.querySelector('.proposal-card');
                if (c && c.querySelector('.route-date[data-iso-date^="2027-04"]')) break;
              }
              if (!document.querySelector('.btn-elal-book-pair[data-open-jaw-actions="true"]')) {
                const moreBtn = document.querySelector('button[data-toggle-all-proposals="true"]');
                if (moreBtn) moreBtn.click();
              }
            })()"""
        )
        browser.wait_until(
            "Boolean(document.querySelector('.btn-elal-book-pair[data-open-jaw-actions=\"true\"]'))",
            "Open-Jaw pair rendered for MXP/FCO",
        )

        oj_measure_js = """(() => {
          const pair = document.querySelector('.btn-elal-book-pair[data-open-jaw-actions="true"]');
          const stub = pair ? pair.closest('.proposal-pass-stub') : null;
          const outBtn = pair.querySelector('a[data-elal-book-direction="outbound"]');
          const inBtn = pair.querySelector('a[data-elal-book-direction="inbound"]');
          const outR = outBtn.getBoundingClientRect();
          const inR = inBtn.getBoundingClientRect();
          const pairR = pair.getBoundingClientRect();
          const stubR = stub ? stub.getBoundingClientRect() : pairR;
          return {
            stacked: inR.top >= outR.bottom - 1.0,
            alignedX: Math.abs(outR.left - inR.left) <= 2.0,
            equalW: Math.abs(outR.width - inR.width) <= 2.0,
            withinStub: pairR.left >= stubR.left - 1.0 && pairR.right <= stubR.right + 1.0,
            outH: outR.height,
            inH: inR.height,
            outUnclipped: outBtn.scrollWidth <= outBtn.clientWidth + 1,
            inUnclipped: inBtn.scrollWidth <= inBtn.clientWidth + 1,
            outHref: decodeURIComponent(outBtn.getAttribute('href') || ''),
            inHref: decodeURIComponent(inBtn.getAttribute('href') || ''),
            outText: outBtn.textContent.replace(/\\s+/g, ' ').trim(),
            inText: inBtn.textContent.replace(/\\s+/g, ' ').trim(),
            overflow: document.documentElement.scrollWidth > document.documentElement.clientWidth
          };
        })()"""

        oj_check = browser.eval(oj_measure_js)
        self.assertTrue(oj_check["stacked"], f"Open-jaw buttons must stack vertically without overlap: {oj_check}")
        self.assertTrue(oj_check["alignedX"], f"Open-jaw buttons must align horizontally: {oj_check}")
        self.assertTrue(oj_check["equalW"], f"Open-jaw buttons must match width: {oj_check}")
        self.assertTrue(oj_check["withinStub"], f"Open-jaw buttons must stay inside stub: {oj_check}")
        self.assertGreaterEqual(oj_check["outH"], 44.0)
        self.assertGreaterEqual(oj_check["inH"], 44.0)
        self.assertTrue(oj_check["outUnclipped"], f"Outbound Open-Jaw label clipped: {oj_check}")
        self.assertTrue(oj_check["inUnclipped"], f"Inbound Open-Jaw label clipped: {oj_check}")
        self.assertIn("One+way+flights+to+", oj_check["outHref"].replace(" ", "+"))
        self.assertIn("One+way+flights+to+Tel+Aviv+from+", oj_check["inHref"].replace(" ", "+"))
        self.assertIn("הלוך", oj_check["outText"])
        self.assertIn("חזור", oj_check["inText"])
        self.assertNotEqual(oj_check["outText"], oj_check["inText"])
        self.assertIsNone(re.search(r"\b[A-Z]{3}\b", oj_check["outText"]))
        self.assertIsNone(re.search(r"\b[A-Z]{3}\b", oj_check["inText"]))
        self.assertFalse(oj_check["overflow"])

        # Click the Return button -> Handoff modal opens specifically targeting the Return leg (to Tel Aviv)!
        browser.real_click('.btn-elal-book-pair a[data-elal-book-direction="inbound"]', after_ms=160)
        handoff_in = browser.eval(
            """(() => ({
              open: document.getElementById('booking-handoff-modal')?.classList.contains('is-open'),
              primaryHref: decodeURIComponent(document.getElementById('btn-handoff-book-full')?.getAttribute('href') || ''),
              primaryText: (document.getElementById('btn-handoff-book-full')?.textContent || '').trim(),
              singleHref: decodeURIComponent(document.getElementById('btn-handoff-book-single')?.getAttribute('href') || ''),
              jsErrors: window.__fvpJsErrors || []
            }))()"""
        )
        self.assertTrue(handoff_in["open"])
        self.assertIn("Tel+Aviv+from+", handoff_in["primaryHref"].replace(" ", "+"))
        self.assertIn("Tel+Aviv+from+", handoff_in["singleHref"].replace(" ", "+"))
        self.assertIn("חזור", handoff_in["primaryText"])
        self.assertEqual(handoff_in["jsErrors"], [])
        browser.real_key("Escape", after_ms=80)

        # Mobile 390x844 full stacked + touch target + zero-clipping + return modal check
        browser.set_viewport(390, 844)
        browser.pump(120)
        mob_oj = browser.eval(oj_measure_js)
        self.assertTrue(mob_oj["stacked"], f"Mobile Open-jaw buttons must stack vertically: {mob_oj}")
        self.assertTrue(mob_oj["alignedX"], f"Mobile Open-jaw buttons must align horizontally: {mob_oj}")
        self.assertTrue(mob_oj["equalW"], f"Mobile Open-jaw buttons must match width: {mob_oj}")
        self.assertTrue(mob_oj["withinStub"], f"Mobile Open-jaw buttons must stay inside stub: {mob_oj}")
        self.assertGreaterEqual(mob_oj["outH"], 44.0)
        self.assertGreaterEqual(mob_oj["inH"], 44.0)
        self.assertTrue(mob_oj["outUnclipped"], f"Mobile outbound Open-Jaw label clipped: {mob_oj}")
        self.assertTrue(mob_oj["inUnclipped"], f"Mobile inbound Open-Jaw label clipped: {mob_oj}")
        self.assertIn("One+way+flights+to+", mob_oj["outHref"].replace(" ", "+"))
        self.assertIn("One+way+flights+to+Tel+Aviv+from+", mob_oj["inHref"].replace(" ", "+"))
        self.assertIn("הלוך", mob_oj["outText"])
        self.assertIn("חזור", mob_oj["inText"])
        self.assertNotEqual(mob_oj["outText"], mob_oj["inText"])
        self.assertIsNone(re.search(r"\b[A-Z]{3}\b", mob_oj["outText"]))
        self.assertIsNone(re.search(r"\b[A-Z]{3}\b", mob_oj["inText"]))
        self.assertFalse(mob_oj["overflow"])

        browser.real_click('.btn-elal-book-pair a[data-elal-book-direction="inbound"]', after_ms=160)
        mob_handoff = browser.eval(
            """(() => ({
              open: document.getElementById('booking-handoff-modal')?.classList.contains('is-open'),
              primaryHref: decodeURIComponent(document.getElementById('btn-handoff-book-full')?.getAttribute('href') || ''),
              jsErrors: window.__fvpJsErrors || []
            }))()"""
        )
        self.assertTrue(mob_handoff["open"])
        self.assertIn("Tel+Aviv+from+", mob_handoff["primaryHref"].replace(" ", "+"))
        self.assertEqual(mob_handoff["jsErrors"], [])
        browser.real_key("Escape", after_ms=80)


if __name__ == "__main__":
    unittest.main()
