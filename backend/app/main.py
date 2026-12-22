"""Application Entrypoint, HTTP Server & In-Process TestClient (`F29`, `F31`, `F32`).

Provides:
1. `VacationPlannerTestClient`: In-process HTTP-like client supporting `.get()`,
   `.post()`, and `.put()` for fast hermetic E2E testing without external
   dependencies.
2. `create_http_server(host, port, db_path)`: Multi-threaded HTTP server
   (`ThreadingHTTPServer`) serving both `/api/v1/*` REST endpoints and static
   PWA/Web UI assets from `frontend/` with strict path-traversal protection.
3. CLI entrypoint: `python3 -m backend.app.main --host 0.0.0.0 --port 8000`
"""

from __future__ import annotations

import argparse
from dataclasses import dataclass, field
import hashlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import mimetypes
import os
from pathlib import Path
import re
from typing import Any, Optional
import urllib.parse

from backend.app.api.v1.endpoints import VacationPlannerAPIRouter
from backend.app.auth_service import redact_pii


PROJECT_ROOT = Path(__file__).resolve().parents[2]
FRONTEND_DIR = (PROJECT_ROOT / "frontend").resolve()

MAX_BEACON_BODY_BYTES = 2048
MAX_JSON_BODY_BYTES = 128 * 1024
MAX_FEEDBACK_BODY_BYTES = 2 * 1024 * 1024  # 2 MiB for optional client-compressed feedback screenshot
MAX_SYNC_BODY_BYTES = 4 * 1024 * 1024  # 4 MiB for full 60-destination 14-day bonus/Tuesday sync payloads

_LARGE_SYNC_BODY_PATHS = frozenset(
    {
        "/api/v1/elal-bonus/sync",
        "/api/v1/elal-tuesday-deal/sync",
        "/api/v1/elal-award-chart/sync",
    }
)


def _max_request_body_bytes(req_path: str) -> int:
    norm_path = req_path.rstrip("/") or "/"
    if norm_path == "/api/v1/analytics/events":
        return MAX_BEACON_BODY_BYTES
    if norm_path == "/api/v1/feedback":
        return MAX_FEEDBACK_BODY_BYTES
    if norm_path in _LARGE_SYNC_BODY_PATHS:
        return MAX_SYNC_BODY_BYTES
    return MAX_JSON_BODY_BYTES


class _PayloadTooLargeError(Exception):
    """Raised when Content-Length exceeds the route's hard body limit."""


_ADMIN_FORBIDDEN_HTML = """<!DOCTYPE html>
<html lang="he" dir="rtl">
<head><meta charset="utf-8" /><meta name="viewport" content="width=device-width, initial-scale=1" />
<title>אזור ניהול פרטי | BonusFlights</title></head>
<body style="margin:0;padding:24px;background:#F2F5F9;font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,Arial,sans-serif;direction:rtl;text-align:right;color:#0B1F3A;">
  <div style="max-width:460px;margin:64px auto;background:#FFFFFF;border:1px solid #CBD5E1;border-radius:16px;padding:26px;text-align:center;">
    <div style="font-size:32px;margin-bottom:8px;">🔒</div>
    <h1 style="margin:0 0 10px 0;font-size:20px;">אזור ניהול פרטי</h1>
    <p style="margin:0 0 18px 0;color:#475569;font-size:15px;">החשבון המחובר אינו מורשה לצפות בנתוני הניהול.</p>
    <a href="/" style="display:inline-block;padding:10px 20px;background:#1452A6;color:#FFFFFF;text-decoration:none;border-radius:10px;font-weight:700;">חזרה למתכנן החופשות</a>
  </div>
</body>
</html>"""


def _handle_spa_or_static_get(
    router: VacationPlannerAPIRouter,
    raw_path: str,
    request_headers: Optional[dict[str, str]] = None,
    remote_addr: Optional[str] = None,
) -> tuple[int, dict[str, Any], str | bytes]:
    """Serve SPA routes (`/admin/analytics`, `/`) with access control (page_visit is recorded client-side via beacon)."""
    parsed = urllib.parse.urlsplit(raw_path)
    norm_path = parsed.path.rstrip("/") or "/"
    private_html_hdrs: dict[str, Any] = {
        "Content-Type": "text/html; charset=utf-8",
        "Cache-Control": "no-store, private",
        "Vary": "Cookie",
    }

    if norm_path == "/admin/analytics":
        session = router.auth_service.resolve_session(request_headers)
        if session is None:
            return (
                302,
                {
                    "Location": "/api/v1/auth/google/login?return_to=%2Fadmin%2Fanalytics",
                    "Cache-Control": "no-store, private",
                    "Vary": "Cookie",
                    "Content-Type": "text/html; charset=utf-8",
                },
                "",
            )
        if not router.auth_service.is_admin_session(session):
            return 403, private_html_hdrs, _ADMIN_FORBIDDEN_HTML
        status, _, body = serve_static_asset("/index.html")
        return status, private_html_hdrs, body

    if norm_path in ("/privacy", "/about"):
        return serve_static_asset("/privacy.html")

    if norm_path == "/security.txt":
        return serve_static_asset("/.well-known/security.txt")

    return serve_static_asset(raw_path)


_MIME_OVERRIDES: dict[str, str] = {
    ".html": "text/html; charset=utf-8",
    ".txt": "text/plain; charset=utf-8",
    ".xml": "application/xml; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".js": "application/javascript; charset=utf-8",
    ".mjs": "application/javascript; charset=utf-8",
    ".json": "application/json; charset=utf-8",
    ".webmanifest": "application/manifest+json; charset=utf-8",
    ".svg": "image/svg+xml",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".png": "image/png",
    ".webp": "image/webp",
    ".ts": "text/plain; charset=utf-8",
    ".tsx": "text/plain; charset=utf-8",
}


_ASSET_HASH_CACHE: dict[str, tuple[int, int, str]] = {}
_INDEX_SRC_ASSET_RE = re.compile(
    r"""(?P<attr>\b(?:src|href)=["'])(?P<path>/src/[A-Za-z0-9_./-]+\.(?:js|css))(?P<quote>["'])"""
)


def _get_frontend_asset_hash(rel_web_path: str) -> str:
    """Return a short content SHA-256 for a local `/src/*` asset, cached by (mtime_ns, size)."""
    clean = str(rel_web_path or "").lstrip("/")
    if not clean or ".." in clean:
        return ""
    try:
        resolved = (FRONTEND_DIR / clean).resolve()
        resolved.relative_to(FRONTEND_DIR)
        st = resolved.stat()
    except Exception:
        return ""
    cached = _ASSET_HASH_CACHE.get(clean)
    if cached is not None and cached[0] == st.st_mtime_ns and cached[1] == st.st_size:
        return cached[2]
    try:
        digest = hashlib.sha256(resolved.read_bytes()).hexdigest()[:10]
    except Exception:
        return ""
    if len(_ASSET_HASH_CACHE) >= 32:
        _ASSET_HASH_CACHE.clear()
    _ASSET_HASH_CACHE[clean] = (st.st_mtime_ns, st.st_size, digest)
    return digest


def _stamp_index_html_assets(html_text: str) -> str:
    """Append content-hash `?v=<sha>` to local `/src/*.js` and `/src/*.css` tags in index.html."""
    def _repl(match: re.Match[str]) -> str:
        asset_path = match.group("path")
        h = _get_frontend_asset_hash(asset_path)
        if not h:
            return match.group(0)
        return f"{match.group('attr')}{asset_path}?v={h}{match.group('quote')}"

    return _INDEX_SRC_ASSET_RE.sub(_repl, html_text)


def serve_static_asset(raw_path: str) -> tuple[int, dict[str, str], str | bytes]:
    """Resolve and return a static frontend asset with strict path-traversal rejection."""
    parsed = urllib.parse.urlsplit(raw_path)
    unquoted = urllib.parse.unquote(parsed.path)

    # Reject any raw or URL-decoded path traversal tokens immediately
    if ".." in parsed.path or ".." in unquoted or "\x00" in unquoted:
        return (
            403,
            {"Content-Type": "application/json; charset=utf-8"},
            json.dumps({"error": "Path traversal forbidden"}),
        )

    clean_path = unquoted.strip("/")
    if clean_path in ("", "index.html"):
        candidate = FRONTEND_DIR / "index.html"
    elif clean_path == "manifest.webmanifest":
        candidate = FRONTEND_DIR / "public" / "manifest.webmanifest"
    elif clean_path == "sw.js":
        candidate = FRONTEND_DIR / "public" / "sw.js"
    else:
        candidate = FRONTEND_DIR / clean_path
        if not candidate.exists():
            alt = FRONTEND_DIR / "public" / clean_path
            if alt.exists():
                candidate = alt

    try:
        resolved = candidate.resolve()
        resolved.relative_to(FRONTEND_DIR)
    except Exception:
        return (
            403,
            {"Content-Type": "application/json; charset=utf-8"},
            json.dumps({"error": "Forbidden path outside frontend directory"}),
        )

    if not resolved.exists() or not resolved.is_file():
        return (
            404,
            {"Content-Type": "application/json; charset=utf-8"},
            json.dumps({"error": f"Static asset not found: /{clean_path}"}),
        )

    ext = resolved.suffix.lower()
    content_type = _MIME_OVERRIDES.get(ext) or (
        mimetypes.guess_type(str(resolved))[0] or "application/octet-stream"
    )
    is_index_html = clean_path in ("", "index.html")
    is_src_bundle = clean_path.startswith("src/") and ext in (".js", ".mjs", ".css")
    has_version_qs = bool(parsed.query and "v=" in parsed.query)
    if is_index_html:
        cache_control = "no-store, no-cache, must-revalidate"
    elif is_src_bundle and has_version_qs:
        cache_control = "public, max-age=31536000, immutable"
    elif is_src_bundle:
        cache_control = "no-store, no-cache, must-revalidate"
    else:
        cache_control = "no-cache"
    headers = {
        "Content-Type": content_type,
        "Cache-Control": cache_control,
    }
    raw_bytes = resolved.read_bytes()
    try:
        decoded = raw_bytes.decode("utf-8")
        if is_index_html:
            decoded = _stamp_index_html_assets(decoded)
        return 200, headers, decoded
    except UnicodeDecodeError:
        return 200, headers, raw_bytes


@dataclass
class TestResponse:
    """HTTP-like response object returned by `VacationPlannerTestClient`."""

    status_code: int
    headers: dict[str, str]
    text: str
    content: bytes
    set_cookies: list[str] = field(default_factory=list)

    def json(self) -> Any:
        return json.loads(self.text)


class VacationPlannerTestClient:
    """In-process test client for `/api/v1/*` and static frontend routes with browser-like cookie jar."""

    def __init__(
        self,
        db_path: Optional[str | Path] = None,
        token_exchanger: Optional[Any] = None,
    ) -> None:
        resolved_db = db_path or os.environ.get("VACATION_PLANNER_DB_PATH")
        self.router = VacationPlannerAPIRouter(
            db_path=resolved_db, token_exchanger=token_exchanger
        )
        self.cookies: dict[str, str] = {}
        self.default_headers: dict[str, str] = {}

    def _ingest_headers(
        self, raw_headers: dict[str, Any]
    ) -> tuple[dict[str, str], list[str]]:
        flat: dict[str, str] = {}
        cookie_lines: list[str] = []
        for k, v in (raw_headers or {}).items():
            if k.lower() == "set-cookie":
                if isinstance(v, (list, tuple)):
                    cookie_lines.extend(str(item) for item in v)
                else:
                    cookie_lines.append(str(v))
            elif isinstance(v, (list, tuple)):
                flat[str(k)] = ", ".join(str(item) for item in v)
            else:
                flat[str(k)] = str(v)

        for sc_line in cookie_lines:
            segments = [seg.strip() for seg in sc_line.split(";") if seg.strip()]
            if not segments or "=" not in segments[0]:
                continue
            c_name, c_val = segments[0].split("=", 1)
            c_name = c_name.strip()
            c_val = c_val.strip()
            attrs: dict[str, str] = {}
            for attr_seg in segments[1:]:
                if "=" in attr_seg:
                    ak, av = attr_seg.split("=", 1)
                    attrs[ak.strip().lower()] = av.strip()
                else:
                    attrs[attr_seg.lower()] = "true"
            max_age_str = attrs.get("max-age")
            should_delete = c_val == ""
            if max_age_str is not None:
                try:
                    if int(max_age_str) <= 0:
                        should_delete = True
                except ValueError:
                    pass
            if should_delete:
                self.cookies.pop(c_name, None)
            elif c_name:
                self.cookies[c_name] = c_val

        if cookie_lines:
            flat["Set-Cookie"] = ", ".join(cookie_lines)
        return flat, cookie_lines

    def request(
        self,
        method: str,
        path: str,
        params: Optional[dict[str, Any]] = None,
        json_body: Optional[dict[str, Any]] = None,
        headers: Optional[dict[str, str]] = None,
        remote_addr: str = "127.0.0.1",
        form_body: Optional[dict[str, str]] = None,
    ) -> TestResponse:
        parsed = urllib.parse.urlsplit(path)
        req_headers: dict[str, str] = dict(self.default_headers)
        if headers:
            req_headers.update({str(k): str(v) for k, v in headers.items()})
        lower_keys = {k.lower() for k in req_headers}
        if self.cookies and "cookie" not in lower_keys:
            req_headers["Cookie"] = "; ".join(
                f"{k}={v}" for k, v in self.cookies.items()
            )

        if parsed.path.startswith("/api/"):
            if json_body is not None:
                max_bytes = _max_request_body_bytes(parsed.path)
                encoded_sz = len(json.dumps(json_body, ensure_ascii=False).encode("utf-8"))
                if encoded_sz > max_bytes:
                    return TestResponse(
                        status_code=413,
                        headers={"Content-Type": "application/json; charset=utf-8", "Cache-Control": "no-store, private"},
                        text=json.dumps({"error": "Payload too large"}),
                        content=json.dumps({"error": "Payload too large"}).encode("utf-8"),
                    )
            q_params = (
                {str(k): str(v) for k, v in params.items()} if params else None
            )
            status, resp_headers, body_text = self.router.dispatch(
                method=method,
                raw_path=path,
                query_params=q_params,
                json_body=json_body,
                request_headers=req_headers,
                remote_addr=remote_addr,
                raw_form_body=form_body,
            )
            flat_headers, set_cookies = self._ingest_headers(resp_headers)
            return TestResponse(
                status_code=status,
                headers=flat_headers,
                text=body_text,
                content=body_text.encode("utf-8"),
                set_cookies=set_cookies,
            )

        status, resp_headers, body = _handle_spa_or_static_get(
            self.router, path, request_headers=req_headers, remote_addr=remote_addr
        )
        flat_headers, set_cookies = self._ingest_headers(resp_headers)
        if isinstance(body, bytes):
            text_val = body.decode("utf-8", errors="replace")
            content_bytes = body
        else:
            text_val = body
            content_bytes = body.encode("utf-8")
        return TestResponse(
            status_code=status,
            headers=flat_headers,
            text=text_val,
            content=content_bytes,
            set_cookies=set_cookies,
        )

    def get(
        self,
        path: str,
        params: Optional[dict[str, Any]] = None,
        headers: Optional[dict[str, str]] = None,
        remote_addr: str = "127.0.0.1",
    ) -> TestResponse:
        return self.request("GET", path, params=params, headers=headers, remote_addr=remote_addr)

    def post(
        self,
        path: str,
        json: Optional[dict[str, Any]] = None,
        params: Optional[dict[str, Any]] = None,
        headers: Optional[dict[str, str]] = None,
        remote_addr: str = "127.0.0.1",
        form_body: Optional[dict[str, str]] = None,
    ) -> TestResponse:
        return self.request(
            "POST",
            path,
            params=params,
            json_body=json,
            headers=headers,
            remote_addr=remote_addr,
            form_body=form_body,
        )

    def put(
        self,
        path: str,
        json: Optional[dict[str, Any]] = None,
        params: Optional[dict[str, Any]] = None,
        headers: Optional[dict[str, str]] = None,
        remote_addr: str = "127.0.0.1",
    ) -> TestResponse:
        return self.request(
            "PUT", path, params=params, json_body=json, headers=headers, remote_addr=remote_addr
        )

    def patch(
        self,
        path: str,
        json: Optional[dict[str, Any]] = None,
        params: Optional[dict[str, Any]] = None,
        headers: Optional[dict[str, str]] = None,
        remote_addr: str = "127.0.0.1",
    ) -> TestResponse:
        return self.request(
            "PATCH", path, params=params, json_body=json, headers=headers, remote_addr=remote_addr
        )

    def delete(
        self,
        path: str,
        json: Optional[dict[str, Any]] = None,
        params: Optional[dict[str, Any]] = None,
        headers: Optional[dict[str, str]] = None,
        remote_addr: str = "127.0.0.1",
    ) -> TestResponse:
        return self.request(
            "DELETE", path, params=params, json_body=json, headers=headers, remote_addr=remote_addr
        )


def create_http_server(
    host: str = "127.0.0.1",
    port: int = 8000,
    db_path: Optional[str | Path] = None,
    token_exchanger: Optional[Any] = None,
) -> ThreadingHTTPServer:
    """Create a configured `ThreadingHTTPServer` instance."""
    resolved_db = db_path or os.environ.get("VACATION_PLANNER_DB_PATH")
    router = VacationPlannerAPIRouter(
        db_path=resolved_db, token_exchanger=token_exchanger
    )

    class VacationPlannerRequestHandler(BaseHTTPRequestHandler):
        def version_string(self) -> str:
            return "BonusFlights"

        def _send_response(
            self,
            status: int,
            headers: dict[str, Any],
            body: str | bytes,
            *,
            send_body: bool = True,
        ) -> None:
            payload_bytes = (
                body.encode("utf-8") if isinstance(body, str) else body
            )
            req_path = urllib.parse.urlsplit(self.path).path.rstrip("/") or "/"
            hdrs_in = self._normalized_headers()
            lower_hdr_map = {str(k).lower(): str(v) for k, v in headers.items()}
            lower_hdr_keys = set(lower_hdr_map.keys())
            cache_ctrl_val = lower_hdr_map.get("cache-control", "").lower()
            has_cookie_hdr = bool(self.headers.get("Cookie", "").strip())
            is_private = (
                req_path.startswith("/api/v1/auth")
                or req_path.startswith("/api/v1/profile")
                or req_path.startswith("/api/v1/admin")
                or req_path.startswith("/api/v1/analytics")
                or req_path.startswith("/api/v1/favorites")
                or req_path.startswith("/api/v1/alerts")
                or req_path.startswith("/api/v1/mailing")
                or req_path.startswith("/api/v1/share")
                or req_path.startswith("/admin")
                or "private" in cache_ctrl_val
                or (req_path.startswith("/api/") and has_cookie_hdr)
            )
            is_mailing_token_route = req_path.startswith("/api/v1/mailing")

            self.send_response(status)
            for k, v in headers.items():
                if isinstance(v, (list, tuple)):
                    for item in v:
                        self.send_header(str(k), str(item))
                else:
                    self.send_header(str(k), str(v))

            if "x-content-type-options" not in lower_hdr_keys:
                self.send_header("X-Content-Type-Options", "nosniff")
            if "x-frame-options" not in lower_hdr_keys:
                self.send_header("X-Frame-Options", "SAMEORIGIN")
            if "referrer-policy" not in lower_hdr_keys:
                self.send_header(
                    "Referrer-Policy",
                    "no-referrer" if is_mailing_token_route else "strict-origin-when-cross-origin",
                )
            if is_mailing_token_route and "x-robots-tag" not in lower_hdr_keys:
                self.send_header("X-Robots-Tag", "noindex, nofollow")
            if "permissions-policy" not in lower_hdr_keys:
                self.send_header(
                    "Permissions-Policy", "camera=(), microphone=(), geolocation=()"
                )
            if (
                "strict-transport-security" not in lower_hdr_keys
                and router.auth_service.is_https_request(hdrs_in)
            ):
                self.send_header(
                    "Strict-Transport-Security",
                    "max-age=31536000; includeSubDomains",
                )

            if is_private:
                if "cache-control" not in lower_hdr_keys:
                    self.send_header("Cache-Control", "no-store, private")
                if "vary" not in lower_hdr_keys:
                    self.send_header("Vary", "Cookie")
            elif req_path.startswith("/api/"):
                self.send_header("Access-Control-Allow-Origin", "*")
                self.send_header(
                    "Access-Control-Allow-Methods",
                    "GET, POST, PUT, PATCH, DELETE, OPTIONS",
                )
                self.send_header(
                    "Access-Control-Allow-Headers",
                    "Content-Type, Authorization, X-CSRF-Token, X-Analytics-Ignore, X-Search-Trigger",
                )
            self.send_header("Content-Length", str(len(payload_bytes)))
            self.end_headers()
            if send_body and payload_bytes:
                self.wfile.write(payload_bytes)

        def _read_body_bytes(self) -> bytes:
            req_path = urllib.parse.urlsplit(self.path).path.rstrip("/") or "/"
            max_bytes = _max_request_body_bytes(req_path)
            length_str = self.headers.get("Content-Length", "0")
            try:
                length = int(length_str)
            except ValueError:
                length = 0
            if length > max_bytes:
                raise _PayloadTooLargeError(f"Request body exceeds limit ({max_bytes} bytes)")
            if length <= 0:
                return b""
            return self.rfile.read(length)

        def _read_json_or_form_body(self) -> tuple[Optional[dict[str, Any]], Optional[dict[str, str]]]:
            raw_bytes = self._read_body_bytes()
            if not raw_bytes:
                return {}, None
            raw = raw_bytes.decode("utf-8")
            if not raw.strip():
                return {}, None
            ctype = str(self.headers.get("Content-Type", "")).lower()
            if "application/x-www-form-urlencoded" in ctype:
                parsed_form = dict(urllib.parse.parse_qsl(raw, keep_blank_values=True))
                return None, parsed_form
            req_path = urllib.parse.urlsplit(self.path).path
            if (
                req_path.startswith("/api/v1/mailing/unsubscribe/")
                or req_path.startswith("/api/v1/alerts/unsubscribe/")
                or req_path.startswith("/api/v1/mailing/opt-in/")
            ) and "application/json" not in ctype:
                if raw.lstrip().startswith("{"):
                    try:
                        parsed_json = json.loads(raw)
                        if isinstance(parsed_json, dict):
                            return parsed_json, None
                    except Exception:
                        pass
                parsed_form = dict(urllib.parse.parse_qsl(raw, keep_blank_values=True))
                return None, parsed_form
            return json.loads(raw), None

        def _read_json_body(self) -> Optional[dict[str, Any]]:
            json_body, _ = self._read_json_or_form_body()
            return json_body

        def _normalized_headers(self) -> dict[str, str]:
            return {str(k).lower(): str(v) for k, v in self.headers.items()}

        def _client_remote_addr(self) -> str:
            try:
                return str(self.client_address[0])
            except Exception:
                return "127.0.0.1"

        def do_OPTIONS(self) -> None:  # noqa: N802
            self._send_response(204, {}, b"")

        def _dispatch_get_or_head(self, *, send_body: bool) -> None:
            if self.path.startswith("/api/"):
                status, headers, body = router.dispatch(
                    "GET",
                    self.path,
                    request_headers=self._normalized_headers(),
                    remote_addr=self._client_remote_addr(),
                )
            else:
                status, headers, body = _handle_spa_or_static_get(
                    router,
                    self.path,
                    request_headers=self._normalized_headers(),
                    remote_addr=self._client_remote_addr(),
                )
            self._send_response(status, headers, body, send_body=send_body)

        def do_GET(self) -> None:  # noqa: N802
            self._dispatch_get_or_head(send_body=True)

        def do_HEAD(self) -> None:  # noqa: N802
            self._dispatch_get_or_head(send_body=False)

        def do_POST(self) -> None:  # noqa: N802
            try:
                json_body, form_body = self._read_json_or_form_body()
            except _PayloadTooLargeError as exc:
                self._send_response(
                    413,
                    {"Content-Type": "application/json; charset=utf-8", "Cache-Control": "no-store, private"},
                    json.dumps({"error": str(exc)}),
                )
                return
            except Exception as exc:
                self._send_response(
                    400,
                    {"Content-Type": "application/json; charset=utf-8"},
                    json.dumps({"error": f"Invalid JSON body: {redact_pii(str(exc))}"}),
                )
                return
            status, headers, body = router.dispatch(
                "POST",
                self.path,
                json_body=json_body,
                request_headers=self._normalized_headers(),
                remote_addr=self._client_remote_addr(),
                raw_form_body=form_body,
            )
            self._send_response(status, headers, body)

        def do_PUT(self) -> None:  # noqa: N802
            try:
                json_body = self._read_json_body()
            except _PayloadTooLargeError as exc:
                self._send_response(
                    413,
                    {"Content-Type": "application/json; charset=utf-8", "Cache-Control": "no-store, private"},
                    json.dumps({"error": str(exc)}),
                )
                return
            except Exception as exc:
                self._send_response(
                    400,
                    {"Content-Type": "application/json; charset=utf-8"},
                    json.dumps({"error": f"Invalid JSON body: {redact_pii(str(exc))}"}),
                )
                return
            status, headers, body = router.dispatch(
                "PUT",
                self.path,
                json_body=json_body,
                request_headers=self._normalized_headers(),
                remote_addr=self._client_remote_addr(),
            )
            self._send_response(status, headers, body)

        def do_PATCH(self) -> None:  # noqa: N802
            try:
                json_body = self._read_json_body()
            except _PayloadTooLargeError as exc:
                self._send_response(
                    413,
                    {"Content-Type": "application/json; charset=utf-8", "Cache-Control": "no-store, private"},
                    json.dumps({"error": str(exc)}),
                )
                return
            except Exception as exc:
                self._send_response(
                    400,
                    {"Content-Type": "application/json; charset=utf-8"},
                    json.dumps({"error": f"Invalid JSON body: {redact_pii(str(exc))}"}),
                )
                return
            status, headers, body = router.dispatch(
                "PATCH",
                self.path,
                json_body=json_body,
                request_headers=self._normalized_headers(),
                remote_addr=self._client_remote_addr(),
            )
            self._send_response(status, headers, body)

        def do_DELETE(self) -> None:  # noqa: N802
            try:
                json_body = self._read_json_body()
            except _PayloadTooLargeError as exc:
                self._send_response(
                    413,
                    {"Content-Type": "application/json; charset=utf-8", "Cache-Control": "no-store, private"},
                    json.dumps({"error": str(exc)}),
                )
                return
            except Exception as exc:
                self._send_response(
                    400,
                    {"Content-Type": "application/json; charset=utf-8"},
                    json.dumps({"error": f"Invalid JSON body: {redact_pii(str(exc))}"}),
                )
                return
            status, headers, body = router.dispatch(
                "DELETE",
                self.path,
                json_body=json_body,
                request_headers=self._normalized_headers(),
                remote_addr=self._client_remote_addr(),
            )
            self._send_response(status, headers, body)

        def log_message(self, format: str, *args: Any) -> None:
            # Keep server stdout/stderr clean during automated runs
            return

    server = ThreadingHTTPServer((host, port), VacationPlannerRequestHandler)
    setattr(server, "router", router)
    return server


def run_server(
    host: str = "127.0.0.1",
    port: int = 8000,
    db_path: Optional[str | Path] = None,
) -> None:
    """Start the HTTP server and block until interrupted."""
    server = create_http_server(host=host, port=port, db_path=db_path)
    srv_router = getattr(server, "router", None)
    if srv_router is not None and hasattr(srv_router, "alert_worker"):
        srv_router.alert_worker.start()
    if srv_router is not None and hasattr(srv_router, "onboarding_worker"):
        srv_router.onboarding_worker.start()
    print(
        f"Family Vacation Planner server listening on http://{host}:{port}",
        flush=True,
    )
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        if srv_router is not None and hasattr(srv_router, "onboarding_worker"):
            srv_router.onboarding_worker.stop()
        if srv_router is not None and hasattr(srv_router, "alert_worker"):
            srv_router.alert_worker.stop()
        server.server_close()


def main(argv: Optional[list[str]] = None) -> int:
    default_host = os.environ.get("HOST", "0.0.0.0")
    default_port = int(os.environ.get("PORT", "8000"))
    parser = argparse.ArgumentParser(
        description="Family Vacation Planner Web & API Server"
    )
    parser.add_argument("--host", default=default_host, help="Bind host address")
    parser.add_argument(
        "--port", type=int, default=default_port, help="Bind TCP port"
    )
    parser.add_argument(
        "--db-path", default=None, help="Optional SQLite database file path"
    )
    args = parser.parse_args(argv)
    run_server(host=args.host, port=args.port, db_path=args.db_path)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
