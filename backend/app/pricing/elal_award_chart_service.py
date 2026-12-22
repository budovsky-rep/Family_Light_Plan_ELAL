"""Official EL AL Matmid Award Chart Pricing & Quarterly Expiry Service.

Pure Python 3 standard-library implementation under `backend/app/pricing/` (designed
to accommodate future airline partners alongside `ELAL_MATMID`).

Responsibilities:
- Parse and validate official EL AL `getClubAirRates` payloads (including EL AL's
  `"currier"` misspelling with fallback to `"carrier"`).
- Load the latest persisted quarterly snapshot from `SQLiteRepository` with
  automatic fallback to the bundled official seed (`elal_award_chart_seed.json`).
- Price individual award legs and full itineraries (round-trip, one-way,
  Open-Jaw, cross-season Winter `11-01..03-24` / Summer `03-25..10-31`,
  regular Matmid vs. `FLY CARD -20%`, and active Tuesday 50% stacking on top of
  `FLY CARD`). Never fabricate prices for missing destinations or 0-point cabins.
- Compute quarterly validity & admin alert status (`OK`, `WARNING` when
  `0 <= days_until_expiry <= 3`, `EXPIRED` when `today > sale_end_day` in
  `Asia/Jerusalem` local time).
- Send at most one quarterly expiry reminder email per expired `sale_end_day`
  via `ShareEmailService.send_raw_email` + atomic SQLite deduplication.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, date, datetime, timezone
import hashlib
import html
import json
import os
from pathlib import Path
import re
import threading
from typing import Any, Literal, Optional
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo

from backend.app.feedback_service import FeedbackService
from backend.app.providers.elal_rbd_client import METRO_IATA_EXPANSION
from backend.app.share_email_service import (
    ShareEmailError,
    ShareEmailService,
    _CONTROL_RE,
    _EMAIL_RE,
)

ELAL_AWARD_CHART_SOURCE = "OFFICIAL_ELAL_CLUB_RATES"
DEFAULT_AWARD_CHART_API_URL = "https://www.elal.com/api/bonusCal/getClubAirRates"
AWARD_CHART_SYNC_PAGE_URL = "https://www.elal.com/heb/frequentflyer/awardtickets"
VALID_AWARD_CHART_INGESTION_METHODS = frozenset(
    {"browser_extension", "manual_api", "bundled_seed"}
)
VALID_CARRIERS = frozenset({"ELAL", "SUNDOR"})
VALID_CABINS: tuple[str, ...] = ("ECONOMY", "PREMIUM", "BUSINESS")
EXPIRY_WARNING_DAYS = 3
MIN_VALID_DESTINATIONS = 10
ISRAEL_TZ = ZoneInfo("Asia/Jerusalem")
SEED_CHART_PATH = Path(__file__).resolve().parent / "elal_award_chart_seed.json"

_IATA_RE = re.compile(r"^[A-Z]{3}$")
_ISO_DATE_PREFIX_RE = re.compile(r"^(\d{4}-\d{2}-\d{2})(?:$|T|\s)")

_CABIN_TO_TUESDAY_FIELD: dict[str, str] = {
    "ECONOMY": "economy_destinations",
    "PREMIUM": "premium_destinations",
    "BUSINESS": "business_destinations",
}

_PRICE_FIELD_MAP: tuple[tuple[str, str], ...] = (
    ("winter_economy_matmid", "winterEconomyMatmid"),
    ("winter_economy_flycard", "winterEconomyFlyCard"),
    ("winter_premium_matmid", "winterPremiumMatmid"),
    ("winter_premium_flycard", "winterPremiumFlyCard"),
    ("winter_business_matmid", "winterBusinessMatmid"),
    ("winter_business_flycard", "winterBusinessFlyCard"),
    ("summer_economy_matmid", "summerEconomyMatmid"),
    ("summer_economy_flycard", "summerEconomyFlyCard"),
    ("summer_premium_matmid", "summerPremiumMatmid"),
    ("summer_premium_flycard", "summerPremiumFlyCard"),
    ("summer_business_matmid", "summerBusinessMatmid"),
    ("summer_business_flycard", "summerBusinessFlyCard"),
)


class ElAlAwardChartError(Exception):
    """Structured error raised for invalid/upstream EL AL award chart payloads."""

    def __init__(
        self,
        error_code: str,
        message: str,
        *,
        status_code: int = 400,
    ) -> None:
        super().__init__(message)
        self.error_code = str(error_code)
        self.message = str(message)
        self.detail = self.message
        self.status_code = int(status_code)


def _now_utc_iso() -> str:
    return datetime.now(UTC).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def _resolve_israel_date(as_of: Optional[str | date | datetime] = None) -> date:
    """Resolve an authoritative `Asia/Jerusalem` local date from `as_of` or current UTC time."""
    if as_of is None or (isinstance(as_of, str) and not as_of.strip()):
        return datetime.now(timezone.utc).astimezone(ISRAEL_TZ).date()
    if isinstance(as_of, datetime):
        if as_of.tzinfo is not None:
            return as_of.astimezone(ISRAEL_TZ).date()
        return as_of.replace(tzinfo=ISRAEL_TZ).date()
    if isinstance(as_of, date):
        return as_of

    raw = str(as_of).strip()
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", raw):
        try:
            return date.fromisoformat(raw)
        except ValueError as exc:
            raise ValueError(f"Invalid as_of date: {raw!r}") from exc

    iso_norm = raw[:-1] + "+00:00" if raw.endswith(("Z", "z")) else raw
    try:
        parsed_dt = datetime.fromisoformat(iso_norm)
    except ValueError as exc:
        raise ValueError(f"Invalid as_of datetime: {raw!r}") from exc
    if parsed_dt.tzinfo is not None:
        return parsed_dt.astimezone(ISRAEL_TZ).date()
    return parsed_dt.replace(tzinfo=ISRAEL_TZ).date()


def _coerce_flight_date(val: date | datetime | str) -> date:
    if isinstance(val, datetime):
        return val.date()
    if isinstance(val, date):
        return val
    raw = str(val or "").strip()
    m = _ISO_DATE_PREFIX_RE.match(raw)
    if not m:
        raise ValueError(f"Invalid flight date: {val!r}")
    return date.fromisoformat(m.group(1))


def _normalize_iso_day(raw_value: Any, field_name: str) -> date:
    raw = str(raw_value or "").strip()
    m = _ISO_DATE_PREFIX_RE.match(raw)
    if not m:
        raise ElAlAwardChartError(
            "INVALID_PAYLOAD",
            f"Invalid {field_name} date value: {raw_value!r}",
        )
    try:
        return date.fromisoformat(m.group(1))
    except ValueError as exc:
        raise ElAlAwardChartError(
            "INVALID_PAYLOAD",
            f"Invalid calendar date in {field_name}: {raw_value!r}",
        ) from exc


def _validate_source_url(source_url: Optional[str]) -> str:
    if not source_url or not str(source_url).strip():
        return DEFAULT_AWARD_CHART_API_URL
    cand = str(source_url).strip()
    parsed = urlsplit(cand)
    host = (parsed.hostname or "").lower()
    if parsed.scheme == "https" and (host == "elal.com" or host.endswith(".elal.com")):
        return cand[:400]
    return DEFAULT_AWARD_CHART_API_URL


def _validate_ingestion_method(method: Optional[str]) -> str:
    cand = str(method or "browser_extension").strip().lower()
    if cand not in VALID_AWARD_CHART_INGESTION_METHODS:
        raise ElAlAwardChartError(
            "INVALID_PAYLOAD",
            f"Unsupported ingestion_method: {cand!r}",
        )
    return cand


def _format_dmy(iso_day: str) -> str:
    try:
        d = date.fromisoformat(str(iso_day)[:10])
        return d.strftime("%d.%m.%Y")
    except ValueError:
        return str(iso_day)


def resolve_season(flight_date: date | datetime | str) -> Literal["WINTER", "SUMMER"]:
    """Resolve EL AL official award chart season for a flight date.

    - WINTER: Nov 1 (`11-01`) through Mar 24 (`03-24`) inclusive.
    - SUMMER: Mar 25 (`03-25`) through Oct 31 (`10-31`) inclusive.
    """
    d = _coerce_flight_date(flight_date)
    md = (d.month, d.day)
    if md >= (11, 1) or md <= (3, 24):
        return "WINTER"
    return "SUMMER"


def parse_club_air_rates_payload(
    payload: dict[str, Any],
    *,
    source_url: Optional[str] = None,
    ingestion_method: str = "browser_extension",
    as_of_date: Optional[date] = None,
) -> dict[str, Any]:
    """Parse and validate an official EL AL `getClubAirRates` payload (raw or wrapped).

    Accepts:
    - Raw `getClubAirRates` response: `{"errorCode": 0, "currentPrices": [...]}`
    - Wrapper objects: `{"clubAirRates": {...}}` or `{"payload": {...}}`

    Handles EL AL's `"currier"` misspelling (with fallback to `"carrier"`), enforces
    strict non-negative integer pricing across all 12 season/cabin/tier fields, and
    requires at least 10 valid destination records to guard against empty/WAF payloads.
    """
    if not isinstance(payload, dict):
        raise ElAlAwardChartError(
            "INVALID_PAYLOAD",
            "Award chart payload must be a JSON object.",
        )

    norm_method = _validate_ingestion_method(ingestion_method)
    effective_source_url = source_url
    if not effective_source_url:
        effective_source_url = payload.get("source_url") or payload.get("sourceUrl")
    norm_url = _validate_source_url(
        str(effective_source_url) if effective_source_url is not None else None
    )

    inner: Any = payload
    if isinstance(payload.get("clubAirRates"), dict):
        inner = payload["clubAirRates"]
    elif isinstance(payload.get("payload"), dict):
        inner = payload["payload"]

    if not isinstance(inner, dict):
        raise ElAlAwardChartError(
            "INVALID_PAYLOAD",
            "Unwrapped award chart payload must be a JSON object.",
        )

    if "errorCode" in inner and inner["errorCode"] is not None:
        err_code = inner["errorCode"]
        if isinstance(err_code, bool) or not isinstance(err_code, int):
            raise ElAlAwardChartError(
                "UPSTREAM_ERROR",
                f"EL AL getClubAirRates returned non-integer errorCode: {err_code!r}",
            )
        if err_code != 0:
            raise ElAlAwardChartError(
                "UPSTREAM_ERROR",
                f"EL AL getClubAirRates returned non-zero errorCode={err_code}.",
            )

    current_prices = inner.get("currentPrices")
    if not isinstance(current_prices, list) or not current_prices:
        raise ElAlAwardChartError(
            "INVALID_PAYLOAD",
            "Award chart payload must contain a non-empty currentPrices list.",
        )

    parsed_groups: list[tuple[date, date, dict[str, Any]]] = []
    for idx, grp in enumerate(current_prices):
        if not isinstance(grp, dict):
            raise ElAlAwardChartError(
                "INVALID_PAYLOAD",
                f"currentPrices[{idx}] must be a JSON object.",
            )
        start_d = _normalize_iso_day(
            grp.get("saleStartDay") or grp.get("sale_start_day"),
            f"currentPrices[{idx}].saleStartDay",
        )
        end_d = _normalize_iso_day(
            grp.get("saleEndDay") or grp.get("sale_end_day"),
            f"currentPrices[{idx}].saleEndDay",
        )
        if end_d < start_d:
            raise ElAlAwardChartError(
                "INVALID_PAYLOAD",
                f"saleEndDay ({end_d.isoformat()}) must be >= saleStartDay ({start_d.isoformat()}).",
            )
        parsed_groups.append((start_d, end_d, grp))

    ref_date = _resolve_israel_date(as_of_date) if as_of_date is not None else _resolve_israel_date()
    covering = [g for g in parsed_groups if g[0] <= ref_date <= g[1]]
    if covering:
        covering.sort(key=lambda g: (g[0], g[1]), reverse=True)
        sale_start_d, sale_end_d, selected_group = covering[0]
    else:
        parsed_groups.sort(key=lambda g: (g[0], g[1]), reverse=True)
        sale_start_d, sale_end_d, selected_group = parsed_groups[0]

    raw_records = selected_group.get("records")
    if not isinstance(raw_records, list) or not raw_records:
        raise ElAlAwardChartError(
            "INVALID_PAYLOAD",
            "Selected currentPrices group must contain a non-empty records list.",
        )

    parsed_records: dict[str, dict[str, Any]] = {}
    for idx, rec in enumerate(raw_records):
        if not isinstance(rec, dict):
            raise ElAlAwardChartError(
                "INVALID_PAYLOAD",
                f"records[{idx}] must be a JSON object.",
            )
        raw_iata = rec.get("destination") if rec.get("destination") is not None else rec.get("iata")
        iata = str(raw_iata or "").strip().upper()
        if not _IATA_RE.fullmatch(iata):
            raise ElAlAwardChartError(
                "INVALID_PAYLOAD",
                f"records[{idx}] has invalid 3-letter IATA destination: {raw_iata!r}",
            )

        # EL AL's API intentionally misspells "carrier" as "currier"; check "currier" first.
        raw_carrier = rec.get("currier")
        if raw_carrier is None or not str(raw_carrier).strip():
            raw_carrier = rec.get("carrier")
        carrier = str(raw_carrier).strip().upper() if raw_carrier is not None and str(raw_carrier).strip() else "ELAL"
        if carrier not in VALID_CARRIERS:
            raise ElAlAwardChartError(
                "INVALID_PAYLOAD",
                f"records[{idx}] ({iata}) has unsupported carrier: {carrier!r}",
            )

        src_prices = rec.get("prices")
        if not isinstance(src_prices, dict):
            raise ElAlAwardChartError(
                "INVALID_PAYLOAD",
                f"records[{idx}] ({iata}) is missing prices object.",
            )

        norm_prices: dict[str, int] = {}
        for snake_key, camel_key in _PRICE_FIELD_MAP:
            if camel_key in src_prices:
                raw_val = src_prices[camel_key]
            elif snake_key in src_prices:
                raw_val = src_prices[snake_key]
            else:
                raise ElAlAwardChartError(
                    "INVALID_PAYLOAD",
                    f"records[{idx}] ({iata}) is missing required price field {camel_key!r}.",
                )
            if isinstance(raw_val, bool) or not isinstance(raw_val, int) or raw_val < 0:
                raise ElAlAwardChartError(
                    "INVALID_PAYLOAD",
                    f"records[{idx}] ({iata}).prices.{camel_key} must be a non-negative int, got {raw_val!r}",
                )
            norm_prices[snake_key] = raw_val

        parsed_records[iata] = {
            "iata": iata,
            "carrier": carrier,
            "prices": norm_prices,
        }

    if len(parsed_records) < MIN_VALID_DESTINATIONS:
        raise ElAlAwardChartError(
            "INVALID_PAYLOAD",
            f"Award chart payload must contain at least {MIN_VALID_DESTINATIONS} valid destinations, got {len(parsed_records)}.",
        )

    sorted_records = {k: parsed_records[k] for k in sorted(parsed_records)}
    sale_start_iso = sale_start_d.isoformat()
    sale_end_iso = sale_end_d.isoformat()
    records_json = json.dumps(
        sorted_records,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
    )
    canonical_for_hash = json.dumps(
        {
            "sale_start_day": sale_start_iso,
            "sale_end_day": sale_end_iso,
            "records": sorted_records,
        },
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
    )
    payload_sha256 = hashlib.sha256(canonical_for_hash.encode("utf-8")).hexdigest()

    return {
        "schema_version": 1,
        "source": ELAL_AWARD_CHART_SOURCE,
        "source_url": norm_url,
        "ingestion_method": norm_method,
        "sale_start_day": sale_start_iso,
        "sale_end_day": sale_end_iso,
        "destinations_count": len(sorted_records),
        "records": sorted_records,
        "records_json": records_json,
        "payload_sha256": payload_sha256,
        "synced_at": _now_utc_iso(),
    }


@dataclass(frozen=True)
class LegPointsQuote:
    """Official one-way award quote for a single EL AL / Sun d'Or leg."""

    iata: str
    carrier: str
    season: Literal["WINTER", "SUMMER"]
    cabin: str
    regular_points: int
    flycard_points: int
    tuesday_deal_applied: bool = False
    tuesday_flycard_points: Optional[int] = None

    def active_points(self, *, has_flycard: bool) -> int:
        if has_flycard and self.tuesday_deal_applied and self.tuesday_flycard_points is not None:
            return self.tuesday_flycard_points
        if has_flycard:
            return self.flycard_points
        return self.regular_points

    def to_dict(self) -> dict[str, Any]:
        return {
            "iata": self.iata,
            "carrier": self.carrier,
            "season": self.season,
            "regular_points": self.regular_points,
            "flycard_points": self.flycard_points,
            "tuesday_deal_applied": self.tuesday_deal_applied,
            "tuesday_flycard_points": self.tuesday_flycard_points,
        }


def is_tuesday_discount_active_for_leg(
    tuesday_deal: Optional[dict[str, Any]],
    dest_iata: str,
    flight_date: date | datetime | str,
    cabin: str,
) -> bool:
    """Return True iff `tuesday_deal` covers `(dest_iata, flight_date, cabin)`.

    Matches airport codes against:
    1. `entry.get("airport_iatas")` (canonical field from `tuesday_deal_service.py`)
       and fallback `entry.get("iata_codes")`
    2. `entry.get("search_code")`
    3. `METRO_IATA_EXPANSION.get(search_code, ())` (e.g. `LON -> LHR/LTN`, `PAR -> CDG`,
       `ROM -> FCO`, `NYC -> JFK/EWR`, `TYO -> NRT`).
    """
    if not isinstance(tuesday_deal, dict):
        return False
    periods = tuesday_deal.get("periods")
    if not isinstance(periods, list) or not periods:
        return False

    dest_u = str(dest_iata or "").strip().upper()
    if not dest_u:
        return False

    cabin_u = str(cabin or "").strip().upper()
    cabin_field = _CABIN_TO_TUESDAY_FIELD.get(cabin_u)
    if not cabin_field:
        return False

    try:
        flight_iso = _coerce_flight_date(flight_date).isoformat()
    except ValueError:
        return False

    for period in periods:
        if not isinstance(period, dict):
            continue
        start_s = str(period.get("start_date") or "").strip()[:10]
        end_s = str(period.get("end_date") or "").strip()[:10]
        if not (len(start_s) == 10 and len(end_s) == 10):
            continue
        if not (start_s <= flight_iso <= end_s):
            continue

        entries = period.get(cabin_field)
        if not isinstance(entries, list) or not entries:
            continue

        for entry in entries:
            candidates: set[str] = set()
            if isinstance(entry, str):
                code = entry.strip().upper()
                if code:
                    candidates.add(code)
                    for exp in METRO_IATA_EXPANSION.get(code, ()):
                        candidates.add(str(exp).strip().upper())
            elif isinstance(entry, dict):
                raw_airports = entry.get("airport_iatas")
                if not raw_airports:
                    raw_airports = entry.get("iata_codes")
                if isinstance(raw_airports, (list, tuple, set)):
                    for code in raw_airports:
                        cu = str(code or "").strip().upper()
                        if cu:
                            candidates.add(cu)
                # Also check iata_codes if airport_iatas was present but partial
                extra_iatas = entry.get("iata_codes")
                if isinstance(extra_iatas, (list, tuple, set)):
                    for code in extra_iatas:
                        cu = str(code or "").strip().upper()
                        if cu:
                            candidates.add(cu)

                search_code = str(entry.get("search_code") or "").strip().upper()
                if search_code:
                    candidates.add(search_code)
                    for exp in METRO_IATA_EXPANSION.get(search_code, ()):
                        candidates.add(str(exp).strip().upper())

                direct_iata = str(entry.get("iata") or "").strip().upper()
                if direct_iata:
                    candidates.add(direct_iata)

            if dest_u in candidates:
                return True

    return False


def compute_active_one_way_min_points(
    pricing: Optional[dict[str, Any]],
) -> Optional[int]:
    """Compute the minimum active single-leg points from a `price_itinerary` result."""
    if not isinstance(pricing, dict):
        return None
    cached = pricing.get("active_one_way_min_points")
    if isinstance(cached, int) and not isinstance(cached, bool) and cached > 0:
        return cached

    tier = str(pricing.get("active_rate_tier") or "MATMID").strip().upper()
    leg_vals: list[int] = []
    for leg_key in ("outbound_leg", "inbound_leg"):
        leg = pricing.get(leg_key)
        if not isinstance(leg, dict):
            continue
        if tier == "FLYCARD_TUESDAY_50" and leg.get("tuesday_deal_applied") and leg.get("tuesday_flycard_points"):
            leg_vals.append(int(leg["tuesday_flycard_points"]))
        elif tier in ("FLYCARD", "FLYCARD_TUESDAY_50") and leg.get("flycard_points"):
            leg_vals.append(int(leg["flycard_points"]))
        elif leg.get("regular_points"):
            leg_vals.append(int(leg["regular_points"]))
    return min(leg_vals) if leg_vals else None


def _is_valid_email(addr: str) -> bool:
    norm = str(addr or "").strip().lower()
    return bool(norm and len(norm) <= 254 and _EMAIL_RE.match(norm) and not _CONTROL_RE.search(norm))


class ElAlAwardChartService:
    """Official EL AL award pricing, chart snapshot resolution, and expiry alert service."""

    def __init__(
        self,
        repository: Optional[Any] = None,
        *,
        share_email_service: Optional[ShareEmailService] = None,
        seed_path: Optional[Path | str] = None,
    ) -> None:
        self.repository = repository
        self.share_email_service = share_email_service
        self.seed_path = Path(seed_path) if seed_path is not None else SEED_CHART_PATH
        self._lock = threading.Lock()
        self._seed_cache: Optional[dict[str, Any]] = None
        self._in_memory_expiry_notifications: dict[str, dict[str, Any]] = {}

    def _load_seed_chart(self) -> dict[str, Any]:
        with self._lock:
            if self._seed_cache is not None:
                return self._seed_cache
            raw = json.loads(self.seed_path.read_text(encoding="utf-8"))
            records = raw.get("records") or {}
            chart = {
                "schema_version": int(raw.get("schema_version") or 1),
                "source": str(raw.get("source") or ELAL_AWARD_CHART_SOURCE),
                "source_url": str(raw.get("source_url") or DEFAULT_AWARD_CHART_API_URL),
                "ingestion_method": "bundled_seed",
                "sale_start_day": str(raw["sale_start_day"])[:10],
                "sale_end_day": str(raw["sale_end_day"])[:10],
                "destinations_count": len(records),
                "records": records,
                "synced_at": str(raw.get("fetched_at") or _now_utc_iso()),
                "payload_sha256": None,
            }
            self._seed_cache = chart
            return chart

    def get_active_chart(self) -> dict[str, Any]:
        """Return latest persisted SQLite chart snapshot if available, else bundled seed."""
        if self.repository is not None and hasattr(self.repository, "get_latest_elal_award_chart_snapshot"):
            snap = self.repository.get_latest_elal_award_chart_snapshot()
            if isinstance(snap, dict):
                records = snap.get("records")
                if not isinstance(records, dict) and snap.get("records_json"):
                    try:
                        records = json.loads(str(snap["records_json"]))
                    except (ValueError, TypeError):
                        records = None
                if isinstance(records, dict) and records:
                    return {
                        "schema_version": 1,
                        "source": ELAL_AWARD_CHART_SOURCE,
                        "source_url": str(snap.get("source_url") or DEFAULT_AWARD_CHART_API_URL),
                        "ingestion_method": str(snap.get("ingestion_method") or "browser_extension"),
                        "sale_start_day": str(snap["sale_start_day"])[:10],
                        "sale_end_day": str(snap["sale_end_day"])[:10],
                        "destinations_count": int(snap.get("destinations_count") or len(records)),
                        "records": records,
                        "synced_at": str(snap.get("synced_at") or snap.get("updated_at") or ""),
                        "payload_sha256": snap.get("payload_sha256"),
                    }
        return self._load_seed_chart()

    def sync_award_chart(
        self,
        payload: dict[str, Any],
        *,
        source_url: Optional[str] = None,
        ingestion_method: str = "browser_extension",
        as_of_date: Optional[date] = None,
    ) -> dict[str, Any]:
        """Validate, persist (when repository supports it), and return updated chart status."""
        snapshot = parse_club_air_rates_payload(
            payload,
            source_url=source_url,
            ingestion_method=ingestion_method,
            as_of_date=as_of_date,
        )
        if self.repository is not None and hasattr(self.repository, "upsert_elal_award_chart_snapshot"):
            self.repository.upsert_elal_award_chart_snapshot(snapshot)
            return self.get_chart_status(as_of=as_of_date)
        return self._build_status_from_chart(snapshot, as_of=as_of_date, include_admin_fields=False)

    def _price_leg_with_chart(
        self,
        chart: dict[str, Any],
        dest_iata: str,
        flight_date: date | datetime | str,
        cabin: str,
        *,
        tuesday_discount_active: bool = False,
    ) -> Optional[LegPointsQuote]:
        dest_u = str(dest_iata or "").strip().upper()
        cabin_u = str(cabin or "").strip().upper()
        if not dest_u or cabin_u not in VALID_CABINS:
            return None

        rec = (chart.get("records") or {}).get(dest_u)
        if not isinstance(rec, dict):
            return None

        try:
            season = resolve_season(flight_date)
        except ValueError:
            return None

        prices = rec.get("prices")
        if not isinstance(prices, dict):
            return None

        season_l = season.lower()
        cabin_l = cabin_u.lower()
        reg_pts = prices.get(f"{season_l}_{cabin_l}_matmid")
        fc_pts = prices.get(f"{season_l}_{cabin_l}_flycard")

        if (
            isinstance(reg_pts, bool)
            or isinstance(fc_pts, bool)
            or not isinstance(reg_pts, int)
            or not isinstance(fc_pts, int)
            or reg_pts <= 0
            or fc_pts <= 0
        ):
            return None

        tuesday_pts: Optional[int] = (
            int(round(fc_pts / 2)) if tuesday_discount_active else None
        )
        carrier = str(rec.get("carrier") or "ELAL").strip().upper()
        return LegPointsQuote(
            iata=dest_u,
            carrier=carrier,
            season=season,
            cabin=cabin_u,
            regular_points=reg_pts,
            flycard_points=fc_pts,
            tuesday_deal_applied=bool(tuesday_discount_active),
            tuesday_flycard_points=tuesday_pts,
        )

    def price_leg(
        self,
        dest_iata: str,
        flight_date: date | datetime | str,
        cabin: str,
        *,
        tuesday_discount_active: bool = False,
    ) -> Optional[LegPointsQuote]:
        """Price a single one-way EL AL / Sun d'Or award leg, or return `None` if unavailable."""
        chart = self.get_active_chart()
        return self._price_leg_with_chart(
            chart,
            dest_iata,
            flight_date,
            cabin,
            tuesday_discount_active=tuesday_discount_active,
        )

    def price_itinerary(
        self,
        *,
        dest_iata: str,
        return_origin_iata: Optional[str],
        dep_date: Optional[date | datetime | str],
        ret_date: Optional[date | datetime | str],
        cabin: str,
        bonus_direction_coverage: str,
        has_flycard: bool,
        tuesday_deal: Optional[dict[str, Any]] = None,
    ) -> Optional[dict[str, Any]]:
        """Price a single bonus ticket (round-trip, one-way, Open-Jaw, mixed-season).

        Returns `None` whenever coverage is `NONE`, required dates are missing,
        any required leg destination is absent from the official chart, or the
        requested cabin is `0` points in the chart.
        """
        cov = str(bonus_direction_coverage or "").strip().upper()
        if cov not in ("BOTH_DIRECTIONS", "OUTBOUND_ONLY", "INBOUND_ONLY"):
            return None

        cabin_u = str(cabin or "").strip().upper()
        if cabin_u not in VALID_CABINS:
            return None

        chart = self.get_active_chart()
        outbound_quote: Optional[LegPointsQuote] = None
        inbound_quote: Optional[LegPointsQuote] = None
        in_iata = str(return_origin_iata or dest_iata or "").strip().upper()
        out_iata = str(dest_iata or "").strip().upper()
        # EL AL Tuesday 50% Deal is redeemable on round-trip bookings ONLY (never one-way).
        tuesday_eligible_coverage = cov == "BOTH_DIRECTIONS"

        if cov in ("BOTH_DIRECTIONS", "OUTBOUND_ONLY"):
            if dep_date is None:
                return None
            out_tue = (
                is_tuesday_discount_active_for_leg(
                    tuesday_deal, out_iata, dep_date, cabin_u
                )
                if tuesday_eligible_coverage
                else False
            )
            outbound_quote = self._price_leg_with_chart(
                chart,
                out_iata,
                dep_date,
                cabin_u,
                tuesday_discount_active=out_tue,
            )
            if outbound_quote is None:
                return None

        if cov in ("BOTH_DIRECTIONS", "INBOUND_ONLY"):
            if ret_date is None:
                return None
            in_tue = (
                is_tuesday_discount_active_for_leg(
                    tuesday_deal, in_iata, ret_date, cabin_u
                )
                if tuesday_eligible_coverage
                else False
            )
            inbound_quote = self._price_leg_with_chart(
                chart,
                in_iata,
                ret_date,
                cabin_u,
                tuesday_discount_active=in_tue,
            )
            if inbound_quote is None:
                return None

        priced_legs = [q for q in (outbound_quote, inbound_quote) if q is not None]
        if not priced_legs:
            return None

        basis = "ROUND_TRIP" if cov == "BOTH_DIRECTIONS" else "ONE_WAY"
        regular_points = sum(leg.regular_points for leg in priced_legs)
        flycard_points = sum(leg.flycard_points for leg in priced_legs)
        tuesday_deal_applied = any(leg.tuesday_deal_applied for leg in priced_legs)
        if tuesday_deal_applied:
            tuesday_flycard_points: Optional[int] = sum(
                (
                    leg.tuesday_flycard_points
                    if leg.tuesday_deal_applied and leg.tuesday_flycard_points is not None
                    else leg.flycard_points
                )
                for leg in priced_legs
            )
        else:
            tuesday_flycard_points = None

        use_fc = bool(has_flycard)
        if use_fc and tuesday_deal_applied and tuesday_flycard_points is not None:
            active_rate_tier = "FLYCARD_TUESDAY_50"
            active_points = tuesday_flycard_points
            flycard_savings_points = regular_points - tuesday_flycard_points
        elif use_fc:
            active_rate_tier = "FLYCARD"
            active_points = flycard_points
            flycard_savings_points = regular_points - flycard_points
        else:
            active_rate_tier = "MATMID"
            active_points = regular_points
            flycard_savings_points = regular_points - flycard_points

        active_one_way_min_points = min(
            leg.active_points(has_flycard=use_fc) for leg in priced_legs
        )

        seasons = {leg.season for leg in priced_legs}
        if len(seasons) == 1:
            season_summary = next(iter(seasons))
        else:
            season_summary = "MIXED"

        return {
            "source": str(chart.get("source") or ELAL_AWARD_CHART_SOURCE),
            "chart_valid_from": str(chart["sale_start_day"]),
            "chart_valid_until": str(chart["sale_end_day"]),
            "basis": basis,
            "cabin": cabin_u,
            "active_rate_tier": active_rate_tier,
            "active_points": active_points,
            "active_one_way_min_points": active_one_way_min_points,
            "regular_points": regular_points,
            "flycard_points": flycard_points,
            "flycard_savings_points": flycard_savings_points,
            "flycard_discount_pct": 20,
            "tuesday_deal_applied": tuesday_deal_applied,
            "tuesday_flycard_points": tuesday_flycard_points,
            "season_summary": season_summary,
            "outbound_leg": outbound_quote.to_dict() if outbound_quote is not None else None,
            "inbound_leg": inbound_quote.to_dict() if inbound_quote is not None else None,
            "includes_baggage_and_seat": True,
            "excludes_taxes": True,
        }

    def _get_expiry_notification_record(self, sale_end_day: str) -> Optional[dict[str, Any]]:
        if self.repository is not None and hasattr(self.repository, "get_award_chart_expiry_notification"):
            return self.repository.get_award_chart_expiry_notification(sale_end_day)
        with self._lock:
            rec = self._in_memory_expiry_notifications.get(sale_end_day)
            return dict(rec) if rec is not None else None

    def _claim_expiry_notification(self, sale_end_day: str, recipient_email_sha256: str) -> bool:
        if self.repository is not None and hasattr(self.repository, "claim_award_chart_expiry_notification"):
            return bool(
                self.repository.claim_award_chart_expiry_notification(
                    sale_end_day, recipient_email_sha256
                )
            )
        with self._lock:
            if sale_end_day in self._in_memory_expiry_notifications:
                return False
            self._in_memory_expiry_notifications[sale_end_day] = {
                "sale_end_day": sale_end_day,
                "delivery_status": "PENDING",
                "recipient_email_sha256": recipient_email_sha256,
                "error_code": None,
                "sent_at": _now_utc_iso(),
                "updated_at": _now_utc_iso(),
            }
            return True

    def _finalize_expiry_notification(
        self,
        sale_end_day: str,
        delivery_status: str,
        error_code: Optional[str] = None,
    ) -> None:
        if self.repository is not None and hasattr(self.repository, "finalize_award_chart_expiry_notification"):
            self.repository.finalize_award_chart_expiry_notification(
                sale_end_day, delivery_status, error_code
            )
            return
        with self._lock:
            rec = self._in_memory_expiry_notifications.get(sale_end_day)
            if rec is not None:
                rec["delivery_status"] = delivery_status
                rec["error_code"] = error_code
                rec["updated_at"] = _now_utc_iso()

    def _build_status_from_chart(
        self,
        chart: dict[str, Any],
        *,
        as_of: Optional[str | date | datetime] = None,
        include_admin_fields: bool = False,
    ) -> dict[str, Any]:
        today_il = _resolve_israel_date(as_of)
        sale_start_day = str(chart["sale_start_day"])[:10]
        sale_end_day = str(chart["sale_end_day"])[:10]
        sale_end_d = date.fromisoformat(sale_end_day)

        days_until_expiry = (sale_end_d - today_il).days
        is_expired = today_il > sale_end_d
        is_expiring_soon = 0 <= days_until_expiry <= EXPIRY_WARNING_DAYS
        if is_expired:
            alert_level = "EXPIRED"
        elif is_expiring_soon:
            alert_level = "WARNING"
        else:
            alert_level = "OK"

        status: dict[str, Any] = {
            "sale_start_day": sale_start_day,
            "sale_end_day": sale_end_day,
            "destinations_count": int(chart.get("destinations_count") or len(chart.get("records") or {})),
            "synced_at": str(chart.get("synced_at") or ""),
            "source": str(chart.get("source") or ELAL_AWARD_CHART_SOURCE),
            "source_url": str(chart.get("source_url") or DEFAULT_AWARD_CHART_API_URL),
            "ingestion_method": str(chart.get("ingestion_method") or "bundled_seed"),
            "as_of_date": today_il.isoformat(),
            "days_until_expiry": days_until_expiry,
            "is_expiring_soon": is_expiring_soon,
            "is_expired": is_expired,
            "alert_level": alert_level,
            "sync_page_url": AWARD_CHART_SYNC_PAGE_URL,
        }

        if include_admin_fields:
            notif = self._get_expiry_notification_record(sale_end_day)
            notif_status = str(notif.get("delivery_status")) if isinstance(notif, dict) and notif.get("delivery_status") else None
            sent_at = (
                str(notif.get("sent_at"))
                if isinstance(notif, dict) and notif_status in ("SENT", "TEST_OUTBOX") and notif.get("sent_at")
                else None
            )
            status["expiry_reminder_sent_at"] = sent_at
            status["expiry_reminder_status"] = notif_status

        return status

    def get_chart_status(
        self,
        *,
        as_of: Optional[str | date | datetime] = None,
        include_admin_fields: bool = False,
    ) -> dict[str, Any]:
        """Compute active award chart validity & expiry alert status."""
        chart = self.get_active_chart()
        return self._build_status_from_chart(
            chart,
            as_of=as_of,
            include_admin_fields=include_admin_fields,
        )

    @staticmethod
    def resolve_admin_expiry_recipient() -> str:
        """Resolve server-controlled admin email recipient for quarterly expiry reminders.

        Order:
        1. `AWARD_CHART_ADMIN_EMAIL` (if valid email)
        2. First raw email (containing `@`, skipping SHA-256 hex hashes) in
           `VACATION_PLANNER_ADMIN_EMAILS`
        3. `FeedbackService.get_recipient_email()` (`FEEDBACK_RECIPIENT_EMAIL` or
           default `support@bonusflights.co.il`).
        """
        explicit = str(os.environ.get("AWARD_CHART_ADMIN_EMAIL", "")).strip().lower()
        if _is_valid_email(explicit):
            return explicit

        admin_list_raw = str(os.environ.get("VACATION_PLANNER_ADMIN_EMAILS", "")).strip()
        if admin_list_raw:
            for part in re.split(r"[,;\s]+", admin_list_raw):
                cand = part.strip().lower()
                if "@" not in cand:
                    continue
                if _is_valid_email(cand):
                    return cand

        return FeedbackService.get_recipient_email()

    @staticmethod
    def compose_expiry_reminder_email(
        *,
        sale_start_day: str,
        sale_end_day: str,
        destinations_count: int,
        sync_page_url: str = AWARD_CHART_SYNC_PAGE_URL,
    ) -> tuple[str, str, str]:
        """Compose bilingual HE/EN plain-text and HTML quarterly expiry reminder email."""
        start_dmy = _format_dmy(sale_start_day)
        end_dmy = _format_dmy(sale_end_day)
        subject = (
            f"⚠️ תזכורת רבעונית: מחירון הנקודות של אל על פג תוקף ({end_dmy}) — BonusFlights"
        )

        plain_body = (
            f"שלום,\n\n"
            f"מחירון כרטיסי הבונוס הרשמי של אל על השמור ב-BonusFlights פג תוקף.\n"
            f"• תקופת תוקף שהסתיימה: {start_dmy} – {end_dmy} ({sale_start_day} .. {sale_end_day})\n"
            f"• מספר יעדים במחירון הנוכחי: {destinations_count}\n\n"
            f"לסנכרון מחירון הרבעון החדש (2 צעדים קצרים):\n"
            f"1. פתחו בדפדפן Chrome (עם התוסף של BonusFlights) את עמוד המחירון הרשמי של אל על:\n"
            f"   {sync_page_url}\n"
            f"2. לחצו על הכפתור \"🔄 סנכרן מחירון נקודות אל על ל-BonusFlights\" בבועת התוסף.\n\n"
            f"---\n"
            f"Quarterly Reminder (EN):\n"
            f"The official EL AL Matmid award chart stored in BonusFlights expired on {sale_end_day} "
            f"(window: {sale_start_day} to {sale_end_day}, {destinations_count} destinations).\n"
            f"Open {sync_page_url} in Chrome with the BonusFlights extension and click "
            f"\"Sync EL AL award chart to BonusFlights\" to refresh the new quarter.\n"
        )

        safe_url = html.escape(sync_page_url, quote=True)
        safe_start_dmy = html.escape(start_dmy)
        safe_end_dmy = html.escape(end_dmy)
        safe_start_iso = html.escape(sale_start_day)
        safe_end_iso = html.escape(sale_end_day)

        html_body = f"""<!DOCTYPE html>
<html lang="he" dir="rtl">
<head><meta charset="utf-8" /></head>
<body style="font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Arial, sans-serif; color: #1f2937; background: #f8fafc; padding: 24px; margin: 0;">
  <div style="max-width: 600px; margin: 0 auto; background: #ffffff; border: 1px solid #e2e8f0; border-radius: 12px; padding: 24px;" dir="rtl">
    <h2 style="margin-top: 0; color: #b91c1c; font-size: 20px;">⚠️ תזכורת רבעונית: מחירון הנקודות של אל על פג תוקף ({safe_end_dmy})</h2>
    <p style="line-height: 1.6;">מחירון כרטיסי הבונוס הרשמי של אל על השמור ב-<strong>BonusFlights</strong> פג תוקף ויש לסנכרן את מחירון הרבעון החדש.</p>
    <ul style="line-height: 1.7; padding-right: 20px;">
      <li><strong>תקופת תוקף שהסתיימה:</strong> {safe_start_dmy} – {safe_end_dmy} (<span dir="ltr">{safe_start_iso} .. {safe_end_iso}</span>)</li>
      <li><strong>יעדים במחירון הנוכחי:</strong> {int(destinations_count)}</li>
    </ul>
    <p style="margin: 20px 0;">
      <a href="{safe_url}" style="display: inline-block; background: #1e3a8a; color: #ffffff; text-decoration: none; padding: 12px 20px; border-radius: 8px; font-weight: 600;">
        פתח את עמוד מחירון הבונוס של אל על ↗
      </a>
    </p>
    <div style="background: #f1f5f9; border-radius: 8px; padding: 14px 16px; line-height: 1.65;">
      <strong>איך מסנכרנים ב-2 צעדים עם תוסף הכרום:</strong>
      <ol style="margin: 8px 0 0; padding-right: 20px;">
        <li>פתחו את <a href="{safe_url}">{safe_url}</a> בדפדפן Chrome עם תוסף <strong>BonusFlights</strong> פעיל.</li>
        <li>לחצו על <strong>&quot;🔄 סנכרן מחירון נקודות אל על ל-BonusFlights&quot;</strong> בבועת הסנכרון הצפה.</li>
      </ol>
    </div>
    <hr style="border: none; border-top: 1px solid #e2e8f0; margin: 22px 0;" />
    <div dir="ltr" style="font-size: 13px; color: #475569; line-height: 1.55;">
      <strong>Quarterly Reminder (EN):</strong> The stored EL AL Matmid award chart expired on <strong>{safe_end_iso}</strong>
      ({int(destinations_count)} destinations, window {safe_start_iso}–{safe_end_iso}).
      Open <a href="{safe_url}">{safe_url}</a> in Chrome with the BonusFlights extension and click the sync button to refresh the quarterly rates.
    </div>
  </div>
</body>
</html>"""
        return subject, plain_body, html_body

    def maybe_send_expiry_reminder(
        self,
        *,
        as_of: Optional[str | date | datetime] = None,
        share_email_service: Optional[ShareEmailService] = None,
        request_headers: Optional[dict[str, str]] = None,
    ) -> dict[str, Any]:
        """Send at most one admin email reminder when `today > sale_end_day` (Israel local date).

        Safe no-op whenever:
        - The chart is not yet expired (`today <= sale_end_day`).
        - Server SMTP is not configured (and `SMTP_TEST_MODE=1` is not active); never
          records a `SENT` row when SMTP is unconfigured.
        - A reminder for this `sale_end_day` was already claimed/sent in SQLite.
        Never raises to callers.
        """
        try:
            status = self.get_chart_status(as_of=as_of, include_admin_fields=False)
        except Exception as exc:
            return {"sent": False, "reason": "STATUS_ERROR", "error_code": type(exc).__name__}

        sale_end_day = str(status["sale_end_day"])
        if not status["is_expired"]:
            return {
                "sent": False,
                "reason": "NOT_EXPIRED",
                "sale_end_day": sale_end_day,
            }

        email_svc = share_email_service or self.share_email_service
        if email_svc is None:
            email_svc = ShareEmailService()

        try:
            if not email_svc.is_configured(request_headers):
                return {
                    "sent": False,
                    "reason": "SMTP_NOT_CONFIGURED",
                    "sale_end_day": sale_end_day,
                }
        except Exception as exc:
            return {
                "sent": False,
                "reason": "SMTP_NOT_CONFIGURED",
                "error_code": type(exc).__name__,
                "sale_end_day": sale_end_day,
            }

        recipient = self.resolve_admin_expiry_recipient()
        recipient_sha256 = hashlib.sha256(recipient.encode("utf-8")).hexdigest()

        try:
            claimed = self._claim_expiry_notification(sale_end_day, recipient_sha256)
        except Exception as exc:
            return {
                "sent": False,
                "reason": "CLAIM_ERROR",
                "error_code": type(exc).__name__,
                "sale_end_day": sale_end_day,
            }

        if not claimed:
            return {
                "sent": False,
                "reason": "ALREADY_SENT",
                "sale_end_day": sale_end_day,
            }

        subject, plain_body, html_body = self.compose_expiry_reminder_email(
            sale_start_day=str(status["sale_start_day"]),
            sale_end_day=sale_end_day,
            destinations_count=int(status["destinations_count"]),
            sync_page_url=str(status["sync_page_url"]),
        )

        try:
            res = email_svc.send_raw_email(
                recipients=[recipient],
                subject=subject,
                plain_body=plain_body,
                html_body=html_body,
                request_headers=request_headers,
                outbox_meta={
                    "kind": "award_chart_expiry_reminder",
                    "sale_end_day": sale_end_day,
                },
            )
            delivery_status = (
                "TEST_OUTBOX" if res.get("delivery_mode") == "test_outbox" else "SENT"
            )
            self._finalize_expiry_notification(sale_end_day, delivery_status, None)
            return {
                "sent": True,
                "delivery_status": delivery_status,
                "sale_end_day": sale_end_day,
                "subject": subject,
            }
        except ShareEmailError as exc:
            self._finalize_expiry_notification(sale_end_day, "FAILED_SMTP", exc.error_code)
            return {
                "sent": False,
                "reason": "FAILED_SMTP",
                "error_code": exc.error_code,
                "sale_end_day": sale_end_day,
            }
        except Exception as exc:
            self._finalize_expiry_notification(
                sale_end_day, "FAILED_SMTP", type(exc).__name__
            )
            return {
                "sent": False,
                "reason": "FAILED_SMTP",
                "error_code": type(exc).__name__,
                "sale_end_day": sale_end_day,
            }
