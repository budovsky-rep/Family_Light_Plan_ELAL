"""El Al Tuesday 50% Points Deal Service (Asia/Jerusalem Clock + Multi-Cabin Parser).

Pure Python 3.13 stdlib (zero third-party runtime dependencies).
Handles:
- Authoritative Israel (`Asia/Jerusalem`) weekday/midnight boundary calculation (IST UTC+2 & IDT UTC+3)
- Genuine HTML/text parsing of El Al's `weekly_points` promotion page
- Strict WAAP/block-page detection (Reblaze/Link11 `247` / `492`, Akamai)
- Strict per-cabin isolation across Economy, Premium, and Business (with hard-stop on First / unsupported cabins)
- Dynamic city-to-catalog & frontend dropdown code mapping (`LON`, `PAR`, `ROM`, `NYC`, `TYO`, etc.)
"""

from __future__ import annotations

import hashlib
import html
import re
from datetime import date, datetime, timedelta, timezone
from typing import Any, Optional
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo

from backend.app.providers.elal_rbd_client import METRO_IATA_EXPANSION
from backend.app.storage_cache.repository import SQLiteRepository
from backend.app.storage_cache.seed_data import DESTINATION_CATALOG

ISRAEL_TZ = ZoneInfo("Asia/Jerusalem")
DEFAULT_TUESDAY_DEAL_URL = (
    "https://www.elal.com/heb/frequentflyer/deals/weeklypoints/weekly_points"
)
VALID_INGESTION_METHODS = frozenset(
    {"browser_extension", "browser_paste", "browser_dom", "manual_api"}
)
WEEKDAY_NAMES = (
    "MONDAY",
    "TUESDAY",
    "WEDNESDAY",
    "THURSDAY",
    "FRIDAY",
    "SATURDAY",
    "SUNDAY",
)

# Dropdown `<select id="select-destination">` in `frontend/index.html` uses metro codes for these 5 cities
_AIRPORT_TO_UI_METRO: dict[str, str] = {
    "LHR": "LON",
    "LTN": "LON",
    "CDG": "PAR",
    "FCO": "ROM",
    "JFK": "NYC",
    "EWR": "NYC",
    "NRT": "TYO",
}

_METRO_DISPLAY_NAMES: dict[str, tuple[str, str]] = {
    "LON": ("לונדון", "London"),
    "PAR": ("פריז", "Paris"),
    "ROM": ("רומא", "Rome"),
    "NYC": ("ניו יורק", "New York"),
    "TYO": ("טוקיו", "Tokyo"),
}

# Common Hebrew/English spelling variants -> UI search_code (all grounded in DESTINATION_CATALOG)
_CITY_ALIASES: dict[str, str] = {
    "לונדון": "LON",
    "לונדון היתרו": "LON",
    "לונדון לוטון": "LON",
    "london": "LON",
    "פריז": "PAR",
    "פאריס": "PAR",
    "פאריז": "PAR",
    "paris": "PAR",
    "רומא": "ROM",
    "rome": "ROM",
    "ניו יורק": "NYC",
    "ניו-יורק": "NYC",
    "new york": "NYC",
    "טוקיו": "TYO",
    "tokyo": "TYO",
    "ורשה": "WAW",
    "וארשה": "WAW",
    "warsaw": "WAW",
    "טירנה": "TIA",
    "טיראנה": "TIA",
    "tirana": "TIA",
    "סופיה": "SOF",
    "sofia": "SOF",
    "זלצבורג": "SZG",
    "salzburg": "SZG",
    "פרנקפורט": "FRA",
    "frankfurt": "FRA",
    "אמסטרדם": "AMS",
    "amsterdam": "AMS",
    "בוקרשט": "OTP",
    "bucharest": "OTP",
    "ליסבון": "LIS",
    "lisbon": "LIS",
    "מדריד": "MAD",
    "madrid": "MAD",
    "וינה": "VIE",
    "vienna": "VIE",
    "מילאנו": "MXP",
    "מילאן": "MXP",
    "milan": "MXP",
    "ונציה": "VCE",
    "venice": "VCE",
    "ורונה": "VRN",
    "verona": "VRN",
    "נאפולי": "NAP",
    "נפולי": "NAP",
    "naples": "NAP",
    "אתונה": "ATH",
    "athens": "ATH",
    "רודוס": "RHO",
    "rhodes": "RHO",
    "כרתים": "HER",
    "הרקליון": "HER",
    "crete": "HER",
    "heraklion": "HER",
    "סלוניקי": "SKG",
    "thessaloniki": "SKG",
    "קורפו": "CFU",
    "corfu": "CFU",
    "קפלוניה": "EFL",
    "kefalonia": "EFL",
    "לפקדה": "PVK",
    "פרבזה": "PVK",
    "lefkada": "PVK",
    "מיקונוס": "JMK",
    "mykonos": "JMK",
    "סנטוריני": "JTR",
    "santorini": "JTR",
    "לרנקה": "LCA",
    "larnaca": "LCA",
    "פאפוס": "PFO",
    "paphos": "PFO",
    "טביליסי": "TBS",
    "tbilisi": "TBS",
    "באטומי": "BUS",
    "בטומי": "BUS",
    "batumi": "BUS",
    "טיווט": "TIV",
    "מונטנגרו": "TIV",
    "tivat": "TIV",
    "דוברובניק": "DBV",
    "dubrovnik": "DBV",
    "זאגרב": "ZAG",
    "זגרב": "ZAG",
    "zagreb": "ZAG",
    "לובליאנה": "LJU",
    "ליובליאנה": "LJU",
    "ljubljana": "LJU",
    "בלגרד": "BEG",
    "belgrade": "BEG",
    "קישינב": "RMO",
    "קישינייב": "RMO",
    "chisinau": "RMO",
    "ליון": "LYS",
    "lyon": "LYS",
    "ניס": "NCE",
    "nice": "NCE",
    "ציריך": "ZRH",
    "צוריך": "ZRH",
    "zurich": "ZRH",
    "זנבה": "GVA",
    "גנבה": "GVA",
    "geneva": "GVA",
    "באזל": "BSL",
    "בזל": "BSL",
    "basel": "BSL",
    "ברצלונה": "BCN",
    "barcelona": "BCN",
    "פורטו": "OPO",
    "porto": "OPO",
    "מינכן": "MUC",
    "munich": "MUC",
    "ברלין": "BER",
    "berlin": "BER",
    "פראג": "PRG",
    "פרג": "PRG",
    "prague": "PRG",
    "בודפשט": "BUD",
    "budapest": "BUD",
    "קרקוב": "KRK",
    "krakow": "KRK",
    "דובאי": "DXB",
    "dubai": "DXB",
    "סיישל": "SEZ",
    "איי סיישל": "SEZ",
    "seychelles": "SEZ",
    "בוסטון": "BOS",
    "boston": "BOS",
    "מיאמי": "MIA",
    "miami": "MIA",
    "פורט לודרדייל": "FLL",
    "fort lauderdale": "FLL",
    "לוס אנגלס": "LAX",
    "los angeles": "LAX",
    "בנגקוק": "BKK",
    "bangkok": "BKK",
    "פוקט": "HKT",
    "phuket": "HKT",
    "בואנוס איירס": "EZE",
    "buenos aires": "EZE",
    "קליארי": "CAG",
    "סרדיניה": "CAG",
    "cagliari": "CAG",
    "sardinia": "CAG",
    "קופנהגן": "CPH",
    "copenhagen": "CPH",
    "לאס וגאס": "LAS",
    "las vegas": "LAS",
    "מרקש": "RAK",
    "מראכש": "RAK",
    "marrakech": "RAK",
    "marrakesh": "RAK",
    "מרסיי": "MRS",
    "מארסיי": "MRS",
    "marseille": "MRS",
    "מוסקבה": "DME",
    "moscow": "DME",
    "סן פרנסיסקו": "SFO",
    "san francisco": "SFO",
    "סיאול": "ICN",
    "seoul": "ICN",
    "ורנה": "VAR",
    "חולות הזהב": "VAR",
    "varna": "VAR",
}

_WAF_SIGNATURES = (
    "window.rbzns",
    "winsocks()",
    "kramericaindustries",
    "status_code:492",
    "status_code: 492",
    "access denied",
    "you don't have permission to access",
    "reference #",
    "x-l11-trace",
    "request_id:",
)

_BIDI_AND_ZW_RE = re.compile(r"[\u200b-\u200f\u202a-\u202e\u2066-\u2069\ufeff]")
_PAREN_RE = re.compile(r"\([^)]*\)")
_APOSTROPHE_RE = re.compile(r"['׳״\"`’‘]")
_SCRIPT_STYLE_RE = re.compile(
    r"<(?:script|style|noscript|svg)\b[^>]*>.*?</(?:script|style|noscript|svg)>",
    re.IGNORECASE | re.DOTALL,
)
_HTML_COMMENT_RE = re.compile(r"<!--.*?-->", re.DOTALL)
_BLOCK_TAG_RE = re.compile(
    r"</?(?:p|div|li|ul|ol|tr|td|th|table|br|hr|h[1-6]|section|article|header|footer|main|aside|nav|blockquote)\b[^>]*>",
    re.IGNORECASE,
)
_ANY_TAG_RE = re.compile(r"<[^>]+>")

_DEAL_DATE_PATTERNS = (
    re.compile(
        r"תקף\s+לרכישה(?:\s+היום)?\s*[:：]?\s*(\d{1,2})\.(\d{1,2})\.(\d{2,4})"
    ),
    re.compile(
        r"(?:תקף\s+(?:היום|ליום|לתאריך)|valid\s+(?:for\s+purchase\s+)?today)\s*[:：]?\s*(\d{1,2})\.(\d{1,2})\.(\d{2,4})",
        re.IGNORECASE,
    ),
    re.compile(
        r"(?:תקף|תוקף|valid|date|deal_date)[^\n\r]{0,25}?(\d{4})-(\d{2})-(\d{2})",
        re.IGNORECASE,
    ),
)
_DISCOUNT_PCT_RE = re.compile(r"(\d{1,2})\s*%")
CANONICAL_TUESDAY_CABINS: tuple[str, ...] = ("ECONOMY", "PREMIUM", "BUSINESS")
_CABIN_FIELD_BY_CODE: dict[str, str] = {
    "ECONOMY": "economy_destinations",
    "PREMIUM": "premium_destinations",
    "BUSINESS": "business_destinations",
}

_PERIOD_RANGE_RE = re.compile(
    r"(?<!\d)(\d{1,2})\.(\d{1,2})\.(\d{2,4})\s*[-–—]\s*(\d{1,2})\.(\d{1,2})\.(\d{2,4})(?!\d)"
)
_CABIN_MARKER_RE = re.compile(
    r"(?P<PREMIUM>(?:מחלקת\s+)?(?:תיירים\s+)?פרימיום\s*[:：]|\bPremium(?:\s+Economy)?(?:\s+Class)?\s*[:：])"
    r"|(?P<ECONOMY>(?:מחלקת\s+)?תיירים\s*[:：]|\bEconomy(?:\s+Class)?\s*[:：])"
    r"|(?P<BUSINESS>(?:מחלקת\s+)?עסקים\s*[:：]|\bBusiness(?:\s+Class)?\s*[:：])"
    r"|(?P<UNSUPPORTED_STOP>(?:מחלקת\s+)?ראשונה\s*[:：]|\bFirst(?:\s+Class)?\s*[:：])",
    re.IGNORECASE,
)
_SUPPORTED_CABIN_LABEL_RE = re.compile(
    r"(?:מחלקת\s+)?(?:(?:תיירים\s+)?פרימיום|תיירים|עסקים)\s*[:：]"
    r"|\b(?:Premium(?:\s+Economy)?(?:\s+Class)?|Economy(?:\s+Class)?|Business(?:\s+Class)?)\s*[:：]",
    re.IGNORECASE,
)
_HE_MONTHS_PATTERN = (
    r"(?:ינואר|פברואר|מרץ|מרס|אפריל|מאי|יוני|יולי|אוגוסט|ספטמבר|אוקטובר|נובמבר|דצמבר)"
)
_EN_MONTHS_PATTERN = (
    r"(?:January|February|March|April|May|June|July|August|September|October|November|December)"
)
_STOP_DISCLAIMER_RE = re.compile(
    r"(?:בכפוף\s+לתנאי|ט\.ל\.ח|תנאי\s+המבצע|לתקנון|תקנון\s+המבצע|להזמנת\s+כרטיס|הזמינו\s+עכשיו|לתשומת\s+לב|כל\s+הזכויות|^\s*\*|\*\s*המבצע|\*\s*תקף"
    r"|הצג\s+הכ[ו]?ל|הצג\s+עוד|\bshow\s+all\b|\bview\s+all\b"
    r"|מיון\s+לפי|מיין\s+לפי|סנן\s+לפי|סינון\s+לפי|\bsort\s+by\b|\bfilter\s+by\b"
    r"|פופולא?ריות|\bpopularity\b"
    r"|(?:מחלקת\s+)?(?:(?:תיירים\s+)?פרימיום|תיירים|עסקים)\s*[-–—]\s*(?:"
    + _HE_MONTHS_PATTERN
    + r"|20\d{2})"
    r"|\b(?:Premium(?:\s+Economy)?|Economy|Business)(?:\s+Class)?\s*[-–—]\s*(?:"
    + _EN_MONTHS_PATTERN
    + r"|20\d{2})\b)",
    re.IGNORECASE,
)
_NON_DEST_UI_TOKEN_RE = re.compile(
    r"^(?:(?:מחלקת\s+)?(?:(?:תיירים\s+)?פרימיום|תיירים|עסקים|ראשונה)"
    r"|(?:Premium(?:\s+Economy)?|Economy|Business|First)(?:\s+Class)?"
    r"|הצג\s+הכ[ו]?ל|הצג\s+עוד|הכ[ו]?ל|כל\s+היעדים|show\s+all|view\s+all|all\s+destinations"
    r"|מיון\s+לפי|מיין\s+לפי|סנן\s+לפי|סינון(?:\s+לפי)?|sort\s+by|filter\s+by"
    r"|פופולא?ריות|popularity|מחיר(?:\s+(?:מהנמוך|מהגבוה))?|לפרטים\s+נוספים|קרא\s+עוד|להזמנה)$",
    re.IGNORECASE,
)
_YEAR_IN_TOKEN_RE = re.compile(r"(?<!\d)20\d{2}(?!\d)")
_CITY_SPLIT_RE = re.compile(r"[,،•|;]+")


def is_non_destination_ui_token(text: str) -> bool:
    """Return True when a scraped token is clearly an El Al UI filter/sort/card label, not a city."""
    cleaned = _BIDI_AND_ZW_RE.sub("", str(text or "")).strip()
    cleaned = re.sub(r"^[\s\-–—•·*]+|[\s\-–—•·*.:;]+$", "", cleaned).strip()
    if not cleaned:
        return True
    if _NON_DEST_UI_TOKEN_RE.fullmatch(cleaned):
        return True
    if _YEAR_IN_TOKEN_RE.search(cleaned):
        return True
    if _STOP_DISCLAIMER_RE.search(cleaned):
        return True
    return False


class TuesdayDealError(Exception):
    """Structured domain error for Tuesday deal sync/parsing failures."""

    def __init__(
        self,
        error_code: str,
        detail: str,
        *,
        status_code: int = 422,
    ) -> None:
        super().__init__(detail)
        self.error_code = error_code
        self.detail = detail
        self.status_code = status_code


def _normalize_city_key(text: str) -> str:
    cleaned = _BIDI_AND_ZW_RE.sub("", str(text or ""))
    cleaned = _PAREN_RE.sub(" ", cleaned)
    cleaned = _APOSTROPHE_RE.sub("", cleaned)
    cleaned = cleaned.replace("-", " ").replace("–", " ").replace("—", " ")
    cleaned = re.sub(r"[.\u05f3\u05f4:!?]+", " ", cleaned)
    cleaned = re.sub(r"\s+", " ", cleaned).strip().lower()
    return cleaned


def _strip_parenthetical(text: str) -> str:
    return re.sub(r"\s+", " ", _PAREN_RE.sub("", str(text or ""))).strip()


def _build_city_lookup_index() -> tuple[dict[str, dict[str, Any]], dict[str, dict[str, Any]]]:
    """Build deterministic city lookup maps directly from DESTINATION_CATALOG + METRO_IATA_EXPANSION."""
    by_code: dict[str, dict[str, Any]] = {}
    by_key: dict[str, dict[str, Any]] = {}

    for iata, info in DESTINATION_CATALOG.items():
        iata_u = str(iata).strip().upper()
        search_code = _AIRPORT_TO_UI_METRO.get(iata_u, iata_u)
        airport_iatas = list(METRO_IATA_EXPANSION.get(search_code, [iata_u]))
        if iata_u not in airport_iatas:
            airport_iatas.append(iata_u)

        if search_code in _METRO_DISPLAY_NAMES:
            base_he, base_en = _METRO_DISPLAY_NAMES[search_code]
        else:
            raw_he = _strip_parenthetical(str(info.get("city_he") or iata_u))
            raw_en = _strip_parenthetical(str(info.get("city_en") or iata_u))
            # Split slash-delimited dual labels (e.g. "לפקדה / פרבזה") cleanly for primary display
            base_he = raw_he.strip()
            base_en = raw_en.strip()

        entry = {
            "city_he": base_he,
            "city_en": base_en,
            "search_code": search_code,
            "airport_iatas": airport_iatas,
            "matched": True,
        }
        by_code.setdefault(search_code, entry)
        by_code.setdefault(iata_u, entry)

        candidates = [
            iata_u,
            search_code,
            base_he,
            base_en,
            str(info.get("city_he") or ""),
            str(info.get("city_en") or ""),
        ]
        for cand in list(candidates):
            for sep in ("/", "—"):
                if sep in cand:
                    candidates.extend(part.strip() for part in cand.split(sep))

        for cand in candidates:
            k = _normalize_city_key(cand)
            if k and k not in by_key:
                by_key[k] = entry

    for alias, code in _CITY_ALIASES.items():
        if code in by_code:
            k = _normalize_city_key(alias)
            if k:
                by_key[k] = by_code[code]

    return by_code, by_key


_DEST_BY_CODE, _DEST_BY_KEY = _build_city_lookup_index()


def resolve_tuesday_destination(raw_name: str) -> dict[str, Any]:
    """Map a scraped Hebrew/English city name or IATA code to catalog + UI search_code."""
    cleaned = _BIDI_AND_ZW_RE.sub("", str(raw_name or "")).strip()
    cleaned = re.sub(r"^[\s\-–—•·*]+|[\s\-–—•·*.:;]+$", "", cleaned)
    key = _normalize_city_key(cleaned)

    hit = _DEST_BY_KEY.get(key)
    if hit is None and len(cleaned) == 3 and cleaned.isascii():
        hit = _DEST_BY_CODE.get(cleaned.upper())
    if hit is not None:
        return {
            "city_he": hit["city_he"],
            "city_en": hit["city_en"],
            "search_code": hit["search_code"],
            "airport_iatas": list(hit["airport_iatas"]),
            "matched": True,
        }

    return {
        "city_he": cleaned,
        "city_en": cleaned,
        "search_code": None,
        "airport_iatas": [],
        "matched": False,
    }


def get_israel_clock_state(as_of: Optional[str] = None) -> dict[str, Any]:
    """Compute authoritative Israel (`Asia/Jerusalem`) weekday & next Tuesday state.

    Supports:
    - `None` / empty string -> current UTC instant converted to `Asia/Jerusalem`
    - `YYYY-MM-DD` -> interpreted in `Asia/Jerusalem` (12:00 local)
    - ISO-8601 datetime (`2026-11-23T22:30:00Z`, `2026-11-24T00:30:00+02:00`, etc.)
      accurately accounting for both IST (UTC+2) and IDT (UTC+3) midnight transitions.
    """
    if as_of is None or str(as_of).strip() == "":
        dt_il = datetime.now(timezone.utc).astimezone(ISRAEL_TZ)
    else:
        raw = str(as_of).strip()
        if re.fullmatch(r"\d{4}-\d{2}-\d{2}", raw):
            try:
                d_val = date.fromisoformat(raw)
            except ValueError as exc:
                raise ValueError(f"Invalid as_of date: {raw!r}") from exc
            dt_il = datetime(d_val.year, d_val.month, d_val.day, 12, 0, 0, tzinfo=ISRAEL_TZ)
        else:
            iso_norm = raw[:-1] + "+00:00" if raw.endswith(("Z", "z")) else raw
            try:
                parsed_dt = datetime.fromisoformat(iso_norm)
            except ValueError as exc:
                raise ValueError(f"Invalid as_of datetime: {raw!r}") from exc
            if parsed_dt.tzinfo is not None:
                dt_il = parsed_dt.astimezone(ISRAEL_TZ)
            else:
                dt_il = parsed_dt.replace(tzinfo=ISRAEL_TZ)

    weekday = dt_il.weekday()  # 0=Mon, 1=Tue, ..., 6=Sun
    is_tuesday = weekday == 1
    days_until_next_tue = 7 if is_tuesday else (1 - weekday) % 7
    next_tue = dt_il.date() + timedelta(days=days_until_next_tue)

    return {
        "timezone": "Asia/Jerusalem",
        "israel_now_iso": dt_il.replace(microsecond=0).isoformat(),
        "israel_date": dt_il.date().isoformat(),
        "israel_weekday": weekday,
        "israel_weekday_name": WEEKDAY_NAMES[weekday],
        "is_tuesday": is_tuesday,
        "next_tuesday_date": next_tue.isoformat(),
    }


def _parse_dmy_date(day_s: str, month_s: str, year_s: str) -> date:
    day_i = int(day_s)
    month_i = int(month_s)
    year_i = int(year_s)
    if len(year_s) == 2:
        year_i += 2000
    if not (2020 <= year_i <= 2040):
        raise ValueError(f"Year out of valid range: {year_i}")
    return date(year_i, month_i, day_i)


def _format_period_label(start_d: date, end_d: date) -> str:
    return f"{start_d.strftime('%d.%m.%y')}-{end_d.strftime('%d.%m.%y')}"


def _detect_waf_block(raw_content: str) -> bool:
    low = raw_content.lower()
    if any(sig in low for sig in _WAF_SIGNATURES):
        # Confirm it doesn't actually contain legitimate deal periods after HTML/entity cleanup
        cleaned_text = "\n".join(html_to_clean_lines(raw_content))
        if not (
            _PERIOD_RANGE_RE.search(cleaned_text)
            and _SUPPORTED_CABIN_LABEL_RE.search(cleaned_text)
        ):
            return True
    return False


def html_to_clean_lines(raw_content: str) -> list[str]:
    """Convert raw HTML or plain text into clean, line-broken UTF-8 lines."""
    text = str(raw_content or "")
    text = _HTML_COMMENT_RE.sub("", text)
    text = _SCRIPT_STYLE_RE.sub("\n", text)
    text = _BLOCK_TAG_RE.sub("\n", text)
    text = _ANY_TAG_RE.sub(" ", text)
    text = html.unescape(text)
    text = text.replace("\r\n", "\n").replace("\r", "\n").replace("\u00a0", " ")
    text = _BIDI_AND_ZW_RE.sub("", text)

    lines: list[str] = []
    for line in text.split("\n"):
        cleaned = re.sub(r"[ \t]+", " ", line).strip()
        if cleaned:
            lines.append(cleaned)
    return lines


def _extract_deal_date(
    lines: list[str],
    deal_date_override: Optional[str] = None,
) -> str:
    if deal_date_override is not None and str(deal_date_override).strip():
        raw_ov = str(deal_date_override).strip()
        if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", raw_ov):
            raise TuesdayDealError(
                "INVALID_PAYLOAD",
                f"deal_date must be YYYY-MM-DD, got {raw_ov!r}",
            )
        try:
            return date.fromisoformat(raw_ov).isoformat()
        except ValueError as exc:
            raise TuesdayDealError(
                "INVALID_PAYLOAD",
                f"Invalid deal_date: {raw_ov!r}",
            ) from exc

    full_text = "\n".join(lines)
    for idx, pat in enumerate(_DEAL_DATE_PATTERNS):
        m = pat.search(full_text)
        if not m:
            continue
        try:
            if idx < 2:
                return _parse_dmy_date(m.group(1), m.group(2), m.group(3)).isoformat()
            return date(int(m.group(1)), int(m.group(2)), int(m.group(3))).isoformat()
        except ValueError:
            continue

    return get_israel_clock_state()["israel_date"]


def _extract_header_metadata(lines: list[str]) -> tuple[int, str, str]:
    """Extract discount_pct, headline_he, and subtitle_he from lines before the first period."""
    preamble: list[str] = []
    for ln in lines:
        m = _PERIOD_RANGE_RE.search(ln)
        if m:
            before = ln[: m.start()].strip()
            if before:
                preamble.append(before)
            break
        preamble.append(ln)

    preamble_text = "\n".join(preamble)
    discount_pct = 50
    for m in _DISCOUNT_PCT_RE.finditer(preamble_text):
        val = int(m.group(1))
        if 1 <= val <= 100:
            discount_pct = val
            break

    headline_he = ""
    subtitle_he = ""
    for ln in preamble:
        if re.fullmatch(r"[<>←→\s]*50%\s*הנחה\s+על\s+הנקודות[<>←→\s]*", ln):
            continue
        if re.fullmatch(r"תקופות\s+המראה\s*[:：]?", ln):
            continue
        if not headline_he and ("FLY CARD" in ln.upper() or "הנחה" in ln or "!" in ln):
            headline_he = ln[:180]
        elif headline_he and not subtitle_he and ("בונוס" in ln or "תקף" in ln or "הנחה" in ln or "הזמנ" in ln):
            subtitle_he = ln[:260]
        elif not subtitle_he and ("תקף" in ln or "בונוס" in ln):
            subtitle_he = ln[:260]

    return discount_pct, headline_he, subtitle_he


def _destination_dedup_key(dest: dict[str, Any]) -> str:
    if dest.get("search_code"):
        return f"code:{dest['search_code']}"
    return f"raw:{_normalize_city_key(str(dest.get('city_he') or ''))}"


def _merge_destination_lists(
    existing: list[dict[str, Any]],
    incoming: list[dict[str, Any]],
) -> None:
    existing_keys = {_destination_dedup_key(d) for d in existing}
    for d in incoming:
        dk = _destination_dedup_key(d)
        if dk not in existing_keys:
            existing.append(d)
            existing_keys.add(dk)


def _compute_deal_cabin_metrics(deal: Optional[dict[str, Any]]) -> dict[str, Any]:
    """Compute unique destination counts per cabin, union total, and canonical available_cabins."""
    if not isinstance(deal, dict):
        return {
            "economy_destinations_count": 0,
            "premium_destinations_count": 0,
            "business_destinations_count": 0,
            "total_destinations_count": 0,
            "available_cabins": [],
        }

    periods = deal.get("periods")
    if not isinstance(periods, list):
        periods = []

    unique_by_cabin: dict[str, set[str]] = {c: set() for c in CANONICAL_TUESDAY_CABINS}
    unique_total: set[str] = set()

    for period in periods:
        if not isinstance(period, dict):
            continue
        for cabin in CANONICAL_TUESDAY_CABINS:
            field = _CABIN_FIELD_BY_CODE[cabin]
            dests = period.get(field)
            if not isinstance(dests, list) or not dests:
                continue
            for d in dests:
                if not isinstance(d, dict):
                    continue
                key = str(
                    d.get("search_code") or d.get("city_he") or d.get("city_en") or ""
                ).strip().casefold()
                if key:
                    unique_by_cabin[cabin].add(key)
                    unique_total.add(key)

    return {
        "economy_destinations_count": len(unique_by_cabin["ECONOMY"]),
        "premium_destinations_count": len(unique_by_cabin["PREMIUM"]),
        "business_destinations_count": len(unique_by_cabin["BUSINESS"]),
        "total_destinations_count": len(unique_total),
        "available_cabins": [
            c for c in CANONICAL_TUESDAY_CABINS if len(unique_by_cabin[c]) > 0
        ],
    }


def _extract_cabin_cities_from_slice(
    slice_lines: list[str],
) -> dict[str, list[dict[str, Any]]]:
    """Strictly extract Economy, Premium, and Business destinations from a period's text slice.

    Supports multiline blocks, flattened single-line paste, HTML-derived lines,
    non-Economy-only slices, URL active-cabin resets, and hard-stop on unsupported cabins
    (`ראשונה:` / `First:`) with zero cross-cabin leakage.
    """
    raw_chunks: dict[str, list[str]] = {c: [] for c in CANONICAL_TUESDAY_CABINS}
    active_cabin: Optional[str] = None

    for line in slice_lines:
        disc_m = _STOP_DISCLAIMER_RE.search(line)
        if disc_m is not None:
            effective_line = line[: disc_m.start()]
            hit_disclaimer = True
        else:
            effective_line = line
            hit_disclaimer = False

        markers = list(_CABIN_MARKER_RE.finditer(effective_line))
        if not markers:
            if active_cabin is not None:
                low_eff = effective_line.lower()
                stripped = effective_line.strip()
                if (
                    "http://" in low_eff
                    or "https://" in low_eff
                    or len(effective_line) > 140
                    or (stripped and is_non_destination_ui_token(stripped))
                ):
                    active_cabin = None
                elif stripped:
                    raw_chunks[active_cabin].append(stripped)
        else:
            prefix = effective_line[: markers[0].start()].strip()
            if active_cabin is not None and prefix:
                low_pref = prefix.lower()
                if not (
                    "http://" in low_pref
                    or "https://" in low_pref
                    or len(prefix) > 140
                ):
                    raw_chunks[active_cabin].append(prefix)

            for idx, m in enumerate(markers):
                group = m.lastgroup
                seg_end = (
                    markers[idx + 1].start()
                    if idx + 1 < len(markers)
                    else len(effective_line)
                )
                segment = effective_line[m.end() : seg_end].strip()
                if group == "UNSUPPORTED_STOP" or group not in raw_chunks:
                    active_cabin = None
                    continue
                low_seg = segment.lower()
                if "http://" in low_seg or "https://" in low_seg:
                    active_cabin = None
                    continue
                active_cabin = group
                if segment:
                    raw_chunks[group].append(segment)

        if hit_disclaimer:
            active_cabin = None

    destinations_by_cabin: dict[str, list[dict[str, Any]]] = {}

    for cabin in CANONICAL_TUESDAY_CABINS:
        destinations: list[dict[str, Any]] = []
        seen_keys: set[str] = set()

        def _append_resolved(resolved_item: dict[str, Any]) -> None:
            dedup_key = _destination_dedup_key(resolved_item)
            if dedup_key in seen_keys:
                return
            seen_keys.add(dedup_key)
            destinations.append(resolved_item)

        for chunk in raw_chunks[cabin]:
            for token in _CITY_SPLIT_RE.split(chunk):
                clean_tok = re.sub(r"^[\s\-–—•·*]+|[\s\-–—•·*.:;]+$", "", token).strip()
                if not clean_tok or len(clean_tok) < 2:
                    continue
                if re.fullmatch(r"[\d.\-/]+", clean_tok):
                    continue
                resolved = resolve_tuesday_destination(clean_tok)
                if not resolved["matched"] and is_non_destination_ui_token(clean_tok):
                    continue
                if not resolved["matched"] and "/" in clean_tok:
                    sub_resolved_list: list[dict[str, Any]] = []
                    for sub_tok in clean_tok.split("/"):
                        sub_clean = re.sub(
                            r"^[\s\-–—•·*]+|[\s\-–—•·*.:;]+$", "", sub_tok
                        ).strip()
                        if not sub_clean or len(sub_clean) < 2:
                            continue
                        if re.fullmatch(r"[\d.\-/]+", sub_clean):
                            continue
                        sub_res = resolve_tuesday_destination(sub_clean)
                        if not sub_res["matched"] and is_non_destination_ui_token(sub_clean):
                            continue
                        sub_resolved_list.append(sub_res)
                    if any(sr["matched"] for sr in sub_resolved_list):
                        for sr in sub_resolved_list:
                            _append_resolved(sr)
                        continue
                _append_resolved(resolved)

        destinations_by_cabin[cabin] = destinations

    return destinations_by_cabin


def _validate_source_url(source_url: Optional[str]) -> str:
    if not source_url or not str(source_url).strip():
        return DEFAULT_TUESDAY_DEAL_URL
    cand = str(source_url).strip()
    parsed = urlsplit(cand)
    host = (parsed.hostname or "").lower()
    if parsed.scheme == "https" and (
        host == "elal.com" or host.endswith(".elal.com")
    ):
        return cand[:400]
    return DEFAULT_TUESDAY_DEAL_URL


def _validate_ingestion_method(method: Optional[str]) -> str:
    cand = str(method or "browser_extension").strip().lower()
    if cand not in VALID_INGESTION_METHODS:
        raise TuesdayDealError(
            "INVALID_PAYLOAD",
            f"Unsupported ingestion_method: {cand!r}",
        )
    return cand


def _normalize_structured_periods(raw_periods: Any) -> list[dict[str, Any]]:
    if not isinstance(raw_periods, list) or not raw_periods:
        raise TuesdayDealError(
            "INVALID_PAYLOAD",
            "periods must be a non-empty list",
        )
    normalized: list[dict[str, Any]] = []
    by_range: dict[tuple[str, str], dict[str, Any]] = {}

    for item in raw_periods:
        if not isinstance(item, dict):
            raise TuesdayDealError("INVALID_PAYLOAD", "Each period must be a JSON object")
        start_s = str(item.get("start_date") or "").strip()
        end_s = str(item.get("end_date") or "").strip()
        if not (
            re.fullmatch(r"\d{4}-\d{2}-\d{2}", start_s)
            and re.fullmatch(r"\d{4}-\d{2}-\d{2}", end_s)
        ):
            raise TuesdayDealError(
                "INVALID_PAYLOAD",
                f"Invalid period dates: start_date={start_s!r}, end_date={end_s!r}",
            )
        try:
            start_d = date.fromisoformat(start_s)
            end_d = date.fromisoformat(end_s)
        except ValueError as exc:
            raise TuesdayDealError(
                "INVALID_PAYLOAD",
                f"Invalid calendar date in period: {start_s}..{end_s}",
            ) from exc
        if end_d < start_d:
            raise TuesdayDealError(
                "INVALID_PAYLOAD",
                f"Period end_date ({end_s}) must be >= start_date ({start_s})",
            )

        dests_by_cabin: dict[str, list[dict[str, Any]]] = {
            c: [] for c in CANONICAL_TUESDAY_CABINS
        }
        has_any_cabin_list = False
        for cabin in CANONICAL_TUESDAY_CABINS:
            field = _CABIN_FIELD_BY_CODE[cabin]
            raw_dests = item.get(field)
            if raw_dests is None:
                continue
            if not isinstance(raw_dests, list):
                raise TuesdayDealError(
                    "INVALID_PAYLOAD",
                    f"Period {field} must be a list",
                )
            has_any_cabin_list = True
            seen: set[str] = set()
            for d_item in raw_dests:
                if isinstance(d_item, str):
                    resolved = resolve_tuesday_destination(d_item)
                elif isinstance(d_item, dict):
                    cand_name = (
                        d_item.get("city_he")
                        or d_item.get("city_en")
                        or d_item.get("search_code")
                        or d_item.get("name")
                        or ""
                    )
                    resolved = resolve_tuesday_destination(str(cand_name))
                else:
                    continue
                if not resolved["city_he"]:
                    continue
                if not resolved["matched"] and is_non_destination_ui_token(resolved["city_he"]):
                    continue
                dedup_key = _destination_dedup_key(resolved)
                if dedup_key in seen:
                    continue
                seen.add(dedup_key)
                dests_by_cabin[cabin].append(resolved)

        if not has_any_cabin_list:
            raise TuesdayDealError(
                "INVALID_PAYLOAD",
                "Each period must provide at least one cabin destination list "
                "(economy_destinations, premium_destinations, or business_destinations).",
            )

        if not any(dests_by_cabin[c] for c in CANONICAL_TUESDAY_CABINS):
            continue

        rng_key = (start_s, end_s)
        if rng_key in by_range:
            existing_period = by_range[rng_key]
            for cabin in CANONICAL_TUESDAY_CABINS:
                field = _CABIN_FIELD_BY_CODE[cabin]
                _merge_destination_lists(existing_period[field], dests_by_cabin[cabin])
        else:
            period_obj = {
                "start_date": start_s,
                "end_date": end_s,
                "label": str(item.get("label") or _format_period_label(start_d, end_d)).strip(),
                "economy_destinations": dests_by_cabin["ECONOMY"],
                "premium_destinations": dests_by_cabin["PREMIUM"],
                "business_destinations": dests_by_cabin["BUSINESS"],
            }
            by_range[rng_key] = period_obj
            normalized.append(period_obj)

    if not normalized:
        raise TuesdayDealError(
            "NO_DEAL_FOUND",
            "No valid departure periods with supported cabin destinations were provided.",
        )
    return normalized


def parse_tuesday_deal_content(
    *,
    raw_text: Optional[str] = None,
    raw_html: Optional[str] = None,
    periods: Optional[list[dict[str, Any]]] = None,
    deal_date: Optional[str] = None,
    discount_pct: Optional[int] = None,
    headline_he: Optional[str] = None,
    subtitle_he: Optional[str] = None,
    source_url: Optional[str] = None,
    ingestion_method: Optional[str] = "browser_extension",
) -> dict[str, Any]:
    """Parse raw El Al Tuesday page text/HTML (or validate structured periods) into a clean deal record."""
    norm_method = _validate_ingestion_method(ingestion_method)
    norm_url = _validate_source_url(source_url)

    content_src = ""
    if raw_html is not None and str(raw_html).strip():
        content_src = str(raw_html)
    elif raw_text is not None and str(raw_text).strip():
        content_src = str(raw_text)

    if content_src:
        if len(content_src.encode("utf-8")) > 110 * 1024:
            raise TuesdayDealError(
                "INVALID_PAYLOAD",
                "Submitted content exceeds maximum allowed size (110 KB).",
            )
        if _detect_waf_block(content_src):
            raise TuesdayDealError(
                "WAF_BLOCKED",
                "El Al returned a WAF/bot-protection block page instead of Tuesday deal content.",
            )

        lines = html_to_clean_lines(content_src)
        if not lines:
            raise TuesdayDealError("NO_DEAL_FOUND", "Submitted content is empty after cleanup.")

        extracted_deal_date = _extract_deal_date(lines, deal_date_override=deal_date)
        ext_discount, ext_headline, ext_subtitle = _extract_header_metadata(lines)
        final_discount = int(discount_pct) if discount_pct is not None else ext_discount
        if not (1 <= final_discount <= 100):
            raise TuesdayDealError(
                "INVALID_PAYLOAD",
                f"discount_pct must be between 1 and 100, got {final_discount}",
            )

        # Locate every departure date range across the full text (works for both multi-line and flattened single-line copy-paste).
        # Record EVERY regex match boundary (including invalid/reversed ranges) so the preceding valid period's
        # slice ALWAYS terminates at the next date-range header and never bleeds across periods.
        full_text = "\n".join(lines)
        period_matches: list[tuple[int, int, Optional[date], Optional[date], bool]] = []
        for m in _PERIOD_RANGE_RE.finditer(full_text):
            start_d: Optional[date] = None
            end_d: Optional[date] = None
            is_valid = False
            try:
                start_d = _parse_dmy_date(m.group(1), m.group(2), m.group(3))
                end_d = _parse_dmy_date(m.group(4), m.group(5), m.group(6))
                is_valid = end_d >= start_d
            except ValueError:
                is_valid = False
            period_matches.append((m.start(), m.end(), start_d, end_d, is_valid))

        parsed_periods: list[dict[str, Any]] = []
        seen_ranges: dict[tuple[str, str], dict[str, Any]] = {}
        for anchor_pos, (_m_start, m_end, start_d, end_d, is_valid) in enumerate(period_matches):
            if not is_valid or start_d is None or end_d is None:
                continue
            next_start = (
                period_matches[anchor_pos + 1][0]
                if anchor_pos + 1 < len(period_matches)
                else len(full_text)
            )
            slice_text = full_text[m_end:next_start]
            slice_lines = [ln.strip() for ln in slice_text.split("\n") if ln.strip()]

            cab_dests = _extract_cabin_cities_from_slice(slice_lines)
            if not any(cab_dests[c] for c in CANONICAL_TUESDAY_CABINS):
                continue

            rng_key = (start_d.isoformat(), end_d.isoformat())
            if rng_key in seen_ranges:
                existing_period = seen_ranges[rng_key]
                for cabin in CANONICAL_TUESDAY_CABINS:
                    field = _CABIN_FIELD_BY_CODE[cabin]
                    _merge_destination_lists(existing_period[field], cab_dests[cabin])
            else:
                p_obj = {
                    "start_date": start_d.isoformat(),
                    "end_date": end_d.isoformat(),
                    "label": _format_period_label(start_d, end_d),
                    "economy_destinations": cab_dests["ECONOMY"],
                    "premium_destinations": cab_dests["PREMIUM"],
                    "business_destinations": cab_dests["BUSINESS"],
                }
                seen_ranges[rng_key] = p_obj
                parsed_periods.append(p_obj)

        if not parsed_periods:
            raise TuesdayDealError(
                "NO_DEAL_FOUND",
                "No departure periods with supported cabin destinations were found in the submitted page content.",
            )

        available_cabins = [
            cabin
            for cabin in CANONICAL_TUESDAY_CABINS
            if any(bool(p[_CABIN_FIELD_BY_CODE[cabin]]) for p in parsed_periods)
        ]
        sha256_hex = hashlib.sha256("\n".join(lines).encode("utf-8")).hexdigest()
        return {
            "deal_date": extracted_deal_date,
            "discount_pct": final_discount,
            "headline_he": str(headline_he).strip() if headline_he else ext_headline,
            "subtitle_he": str(subtitle_he).strip() if subtitle_he else ext_subtitle,
            "periods": parsed_periods,
            "available_cabins": available_cabins,
            "source_url": norm_url,
            "ingestion_method": norm_method,
            "raw_text_sha256": sha256_hex,
        }

    if periods is not None:
        extracted_deal_date = _extract_deal_date([], deal_date_override=deal_date)
        final_discount = int(discount_pct) if discount_pct is not None else 50
        if not (1 <= final_discount <= 100):
            raise TuesdayDealError(
                "INVALID_PAYLOAD",
                f"discount_pct must be between 1 and 100, got {final_discount}",
            )
        norm_periods = _normalize_structured_periods(periods)
        available_cabins = [
            cabin
            for cabin in CANONICAL_TUESDAY_CABINS
            if any(bool(p[_CABIN_FIELD_BY_CODE[cabin]]) for p in norm_periods)
        ]
        return {
            "deal_date": extracted_deal_date,
            "discount_pct": final_discount,
            "headline_he": str(headline_he or "").strip(),
            "subtitle_he": str(subtitle_he or "").strip(),
            "periods": norm_periods,
            "available_cabins": available_cabins,
            "source_url": norm_url,
            "ingestion_method": norm_method,
            "raw_text_sha256": None,
        }

    raise TuesdayDealError(
        "INVALID_PAYLOAD",
        "Request must provide raw_text, raw_html, or structured periods.",
    )


def _sanitize_saved_deal(deal: Optional[dict[str, Any]]) -> Optional[dict[str, Any]]:
    """Strip any legacy unmatched El Al UI filter/sort tokens from already-persisted deals."""
    if not isinstance(deal, dict):
        return deal
    periods = deal.get("periods")
    if not isinstance(periods, list):
        return deal

    cleaned_periods: list[dict[str, Any]] = []
    for period in periods:
        if not isinstance(period, dict):
            continue
        p_copy = dict(period)
        for cabin in CANONICAL_TUESDAY_CABINS:
            field = _CABIN_FIELD_BY_CODE[cabin]
            dests = p_copy.get(field)
            if not isinstance(dests, list):
                p_copy[field] = []
                continue
            p_copy[field] = [
                d
                for d in dests
                if isinstance(d, dict)
                and (
                    bool(d.get("matched"))
                    or not is_non_destination_ui_token(
                        str(d.get("city_he") or d.get("city_en") or "")
                    )
                )
            ]
        cleaned_periods.append(p_copy)

    out = dict(deal)
    out["periods"] = cleaned_periods
    out["available_cabins"] = [
        cabin
        for cabin in CANONICAL_TUESDAY_CABINS
        if any(bool(p.get(_CABIN_FIELD_BY_CODE[cabin])) for p in cleaned_periods)
    ]
    return out


class TuesdayDealService:
    """Orchestrates Israel-clock Tuesday deal reads and browser-scanned sync upserts."""

    def __init__(self, repository: SQLiteRepository) -> None:
        self.repository = repository

    def get_tuesday_deal_status(self, as_of: Optional[str] = None) -> dict[str, Any]:
        clock = get_israel_clock_state(as_of=as_of)
        feature_enabled = self.repository.get_elal_tuesday_deal_feature_enabled()
        latest = self.repository.get_latest_elal_tuesday_deal()
        latest_deal_date = latest["deal_date"] if latest is not None else None

        today_deal: Optional[dict[str, Any]] = None
        if clock["is_tuesday"]:
            today_deal = _sanitize_saved_deal(
                self.repository.get_elal_tuesday_deal(clock["israel_date"])
            )

        has_deal_for_today = today_deal is not None
        should_show_banner = bool(feature_enabled and clock["is_tuesday"] and has_deal_for_today)
        active_deal = today_deal if feature_enabled else None
        metrics = _compute_deal_cabin_metrics(active_deal)

        return {
            **clock,
            "feature_enabled": feature_enabled,
            "should_show_banner": should_show_banner,
            "deal_url": DEFAULT_TUESDAY_DEAL_URL,
            "has_deal_for_today": has_deal_for_today,
            "latest_deal_date": latest_deal_date,
            "deal": active_deal,
            **metrics,
        }

    def get_feature_toggle_state(self, as_of: Optional[str] = None) -> dict[str, Any]:
        status = self.get_tuesday_deal_status(as_of=as_of)
        return {
            "status": "ok",
            "feature_enabled": status["feature_enabled"],
            "should_show_banner": status["should_show_banner"],
            "is_tuesday": status["is_tuesday"],
            "israel_date": status["israel_date"],
            "next_tuesday_date": status["next_tuesday_date"],
            "has_deal_for_today": status["has_deal_for_today"],
            "latest_deal_date": status["latest_deal_date"],
        }

    def set_feature_enabled(self, enabled: bool, as_of: Optional[str] = None) -> dict[str, Any]:
        if not isinstance(enabled, bool):
            raise TuesdayDealError("INVALID_PAYLOAD", "enabled must be a boolean.")
        self.repository.set_elal_tuesday_deal_feature_enabled(enabled)
        return self.get_feature_toggle_state(as_of=as_of)

    def sync_tuesday_deal(self, payload: dict[str, Any]) -> dict[str, Any]:
        if not isinstance(payload, dict):
            raise TuesdayDealError("INVALID_PAYLOAD", "Request body must be a JSON object.")

        discount_raw = payload.get("discount_pct")
        discount_val: Optional[int] = None
        if discount_raw is not None:
            if isinstance(discount_raw, bool) or not isinstance(discount_raw, int):
                raise TuesdayDealError("INVALID_PAYLOAD", "discount_pct must be an integer.")
            discount_val = discount_raw

        parsed = parse_tuesday_deal_content(
            raw_text=payload.get("raw_text"),
            raw_html=payload.get("raw_html"),
            periods=payload.get("periods"),
            deal_date=payload.get("deal_date"),
            discount_pct=discount_val,
            headline_he=payload.get("headline_he"),
            subtitle_he=payload.get("subtitle_he"),
            source_url=payload.get("source_url"),
            ingestion_method=payload.get("ingestion_method") or "browser_extension",
        )
        saved = self.repository.upsert_elal_tuesday_deal(parsed)
        metrics = _compute_deal_cabin_metrics(saved)
        return {
            "status": "ok",
            "deal": saved,
            "periods_count": len(saved.get("periods", [])),
            **metrics,
        }
