"""Saved Favorite Vacations (`Shortlist`), Live Availability Overlay & Zero-PII Partner Sharing (`M6c` Part A).

Provides:
- Snapshot-first `saved_proposals` CRUD with deterministic `proposal_fingerprint` upserts
  and zero cascading FK dependency on `vacation_option_proposals` (survives live sync sweeps).
- Live availability overlay recheck against `elal_bonus_availability` without mutating
  stored snapshots.
- Revocable, expiring, zero-PII partner share links (`proposal_share_links`) using
  SHA-256 token digests only.
- Multi-proposal shortlist summary emails reusing `ShareEmailService`.
"""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
import hashlib
import json
import re
import secrets
from typing import Any, Optional
import uuid

from backend.app.analytics_service import AnalyticsService
from backend.app.share_email_service import (
    ShareEmailService,
    _clean_multiline,
    _clean_single_line,
)
from backend.app.storage_cache.repository import SQLiteRepository
from backend.app.storage_cache.seed_data import DESTINATION_CATALOG


def _utc_now() -> datetime:
    return datetime.now(UTC).replace(microsecond=0)


def _now_iso() -> str:
    return _utc_now().isoformat().replace("+00:00", "Z")


def _sha256_hex(raw: str) -> str:
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


_MAX_ACTIVE_FAVORITES = 50
_MAX_SNAPSHOT_BYTES = 32 * 1024
_ISO_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_VALID_CABINS = frozenset({"ECONOMY", "PREMIUM", "BUSINESS"})
_VALID_COVERAGES = frozenset({"BOTH_DIRECTIONS", "OUTBOUND_ONLY", "INBOUND_ONLY", "NONE"})


class ShortlistError(Exception):
    """Structured HTTP-mapped error raised by `ShortlistService`."""

    def __init__(
        self,
        status_code: int,
        detail: str,
        *,
        error_code: str = "shortlist_error",
        extra: Optional[dict[str, Any]] = None,
    ) -> None:
        super().__init__(detail)
        self.status_code = int(status_code)
        self.detail = str(detail)
        self.error_code = str(error_code)
        self.extra = dict(extra or {})


def _extract_snapshot_fields(raw_snap: dict[str, Any]) -> dict[str, Any]:
    """Extract normalized denormalized columns + fingerprint from a proposal snapshot."""
    if not isinstance(raw_snap, dict):
        raise ShortlistError(422, "proposal_snapshot must be a JSON object.", error_code="invalid_snapshot")

    it = raw_snap.get("itinerary") if isinstance(raw_snap.get("itinerary"), dict) else {}
    out_legs = it.get("outbound_legs") if isinstance(it.get("outbound_legs"), list) else []
    in_legs = it.get("inbound_legs") if isinstance(it.get("inbound_legs"), list) else []
    first_out = out_legs[0] if out_legs and isinstance(out_legs[0], dict) else {}
    first_in = in_legs[0] if in_legs and isinstance(in_legs[0], dict) else {}

    origin_iata = _clean_single_line(
        raw_snap.get("origin_iata") or it.get("origin_iata") or first_out.get("origin_iata") or "TLV", 8
    ).upper()
    dest_iata = _clean_single_line(
        raw_snap.get("destination_iata")
        or it.get("destination_iata")
        or first_out.get("destination_iata")
        or "",
        8,
    ).upper()
    dep_date = _clean_single_line(
        raw_snap.get("departure_date")
        or it.get("departure_date")
        or first_out.get("departure_date")
        or "",
        16,
    )[:10]
    ret_date = _clean_single_line(
        raw_snap.get("return_date")
        or it.get("return_date")
        or first_in.get("departure_date")
        or "",
        16,
    )[:10]

    if not dest_iata or not _ISO_DATE_RE.match(dep_date) or not _ISO_DATE_RE.match(ret_date):
        raise ShortlistError(
            422,
            "proposal_snapshot must include destination_iata, departure_date (YYYY-MM-DD), and return_date (YYYY-MM-DD).",
            error_code="invalid_snapshot",
        )

    cat_entry = DESTINATION_CATALOG.get(dest_iata) or {}
    city_he = _clean_single_line(
        raw_snap.get("destination_city_he")
        or raw_snap.get("destination_name_he")
        or it.get("destination_city_he")
        or cat_entry.get("city_he")
        or dest_iata,
        80,
    )
    city_en = _clean_single_line(
        raw_snap.get("destination_city_en")
        or raw_snap.get("destination_name_en")
        or it.get("destination_city_en")
        or cat_entry.get("city")
        or dest_iata,
        80,
    )

    try:
        dep_d = date.fromisoformat(dep_date)
        ret_d = date.fromisoformat(ret_date)
        computed_nights = max(1, (ret_d - dep_d).days)
    except ValueError as exc:
        raise ShortlistError(422, "Invalid departure_date or return_date.", error_code="invalid_snapshot") from exc

    raw_nights = raw_snap.get("trip_nights") or it.get("trip_nights") or computed_nights
    try:
        trip_nights = max(1, min(60, int(raw_nights)))
    except (TypeError, ValueError):
        trip_nights = computed_nights

    holidays = raw_snap.get("associated_holiday_codes") or []
    holiday_code = _clean_single_line(
        raw_snap.get("holiday_code") or (holidays[0] if isinstance(holidays, list) and holidays else ""),
        64,
    ).upper() or None

    out_flt = _clean_single_line(
        raw_snap.get("outbound_flight_number") or first_out.get("flight_number") or "", 24
    ).upper() or None
    in_flt = _clean_single_line(
        raw_snap.get("inbound_flight_number") or first_in.get("flight_number") or "", 24
    ).upper() or None

    cabin = _clean_single_line(
        raw_snap.get("primary_cabin") or it.get("primary_cabin") or "ECONOMY", 16
    ).upper()
    if cabin not in _VALID_CABINS:
        cabin = "ECONOMY"

    cov = _clean_single_line(
        raw_snap.get("bonus_direction_coverage") or it.get("bonus_direction_coverage") or "BOTH_DIRECTIONS",
        24,
    ).upper()
    if cov not in _VALID_COVERAGES:
        cov = "NONE"

    strategy = _clean_single_line(
        raw_snap.get("fulfillment_strategy") or it.get("fulfillment_strategy") or "PURE_BONUS_ALL_PASSENGERS",
        48,
    ).upper()

    try:
        pax_cnt = max(1, min(12, int(raw_snap.get("seated_passengers_count") or it.get("seated_passengers_count") or 2)))
    except (TypeError, ValueError):
        pax_cnt = 2

    try:
        total_pts = max(0, int(raw_snap.get("total_matmid_points") or it.get("total_matmid_points") or 0))
    except (TypeError, ValueError):
        total_pts = 0

    raw_min_pts = (
        raw_snap.get("min_points_per_ticket")
        or it.get("min_points_per_ticket")
        or it.get("min_round_trip_points_per_pax")
    )
    if raw_min_pts is None and total_pts > 0:
        min_pts = int(round(total_pts / max(1, pax_cnt)))
    else:
        try:
            min_pts = max(0, int(raw_min_pts or 0))
        except (TypeError, ValueError):
            min_pts = 0

    raw_wd = raw_snap.get("workdays_off_required")
    if raw_wd is None and isinstance(raw_snap.get("workplace_metrics"), dict):
        raw_wd = raw_snap["workplace_metrics"].get("workdays_off_required")
    workdays_off: Optional[float] = None
    if raw_wd is not None and raw_wd != "":
        try:
            workdays_off = round(max(0.0, float(raw_wd)), 2)
        except (TypeError, ValueError):
            workdays_off = None

    try:
        ctos = float(raw_snap.get("combined_trip_optimization_score") or 0.0)
        ctos = max(0.0, min(100.0, round(ctos, 2)))
    except (TypeError, ValueError):
        ctos = 0.0

    fp_raw = f"{origin_iata}|{dest_iata}|{dep_date}|{ret_date}|{out_flt or ''}|{in_flt or ''}|{cabin}|{strategy}"
    fingerprint = _sha256_hex(fp_raw)

    return {
        "proposal_fingerprint": fingerprint,
        "origin_iata": origin_iata,
        "destination_iata": dest_iata,
        "destination_city_he": city_he,
        "destination_city_en": city_en,
        "departure_date": dep_date,
        "return_date": ret_date,
        "trip_nights": trip_nights,
        "holiday_code": holiday_code,
        "outbound_flight_number": out_flt,
        "inbound_flight_number": in_flt,
        "primary_cabin": cabin,
        "bonus_direction_coverage": cov,
        "seated_passengers_count": pax_cnt,
        "min_points_per_ticket": min_pts,
        "total_matmid_points": total_pts,
        "workdays_off_required": workdays_off,
        "combined_trip_optimization_score": ctos,
    }


def _strip_pii_for_partner_card(item: dict[str, Any]) -> dict[str, Any]:
    """Create a strictly zero-PII partner card projection (no user_id, email, wallets, or child records)."""
    snap = item.get("proposal_snapshot") if isinstance(item.get("proposal_snapshot"), dict) else {}
    it = snap.get("itinerary") if isinstance(snap.get("itinerary"), dict) else {}
    weather = snap.get("weather_metrics") if isinstance(snap.get("weather_metrics"), dict) else {}
    return {
        "id": str(item.get("id") or ""),
        "origin_iata": item.get("origin_iata") or "TLV",
        "destination_iata": item.get("destination_iata") or "",
        "destination_city_he": item.get("destination_city_he") or "",
        "destination_city_en": item.get("destination_city_en") or "",
        "departure_date": item.get("departure_date") or "",
        "return_date": item.get("return_date") or "",
        "trip_nights": int(item.get("trip_nights") or 1),
        "holiday_code": item.get("holiday_code"),
        "outbound_flight_number": item.get("outbound_flight_number"),
        "inbound_flight_number": item.get("inbound_flight_number"),
        "primary_cabin": item.get("primary_cabin") or "ECONOMY",
        "bonus_direction_coverage": item.get("bonus_direction_coverage") or "NONE",
        "min_points_per_ticket": int(item.get("min_points_per_ticket") or 0),
        "workdays_off_required": item.get("workdays_off_required"),
        "combined_trip_optimization_score": float(item.get("combined_trip_optimization_score") or 0.0),
        "live_availability_status": item.get("live_availability_status") or "UNKNOWN",
        "user_note": item.get("user_note") or "",
        "booking_deep_link_url": it.get("booking_deep_link_url") or snap.get("booking_deep_link_url") or "",
        "avg_temp_c": weather.get("avg_temp_c"),
        "weather_summary_he": weather.get("summary_he") or "",
        "weather_summary_en": weather.get("summary_en") or "",
        "explanation_summary_he": snap.get("explanation_summary_he") or "",
    }


class ShortlistService:
    """Manages user-scoped saved favorite vacations, live rechecks, partner links, and email summaries."""

    def __init__(
        self,
        repository: SQLiteRepository,
        share_email_service: ShareEmailService,
        analytics_service: Optional[AnalyticsService] = None,
    ) -> None:
        self.repository = repository
        self.share_email_service = share_email_service
        self.analytics_service = analytics_service

    @staticmethod
    def _row_to_item(row: Any) -> dict[str, Any]:
        try:
            snap = json.loads(str(row["proposal_snapshot_json"] or "{}"))
        except Exception:
            snap = {}
        return {
            "id": str(row["id"]),
            "proposal_fingerprint": str(row["proposal_fingerprint"]),
            "source_proposal_id": row["source_proposal_id"],
            "origin_iata": str(row["origin_iata"]),
            "destination_iata": str(row["destination_iata"]),
            "destination_city_he": str(row["destination_city_he"]),
            "destination_city_en": str(row["destination_city_en"]),
            "departure_date": str(row["departure_date"]),
            "return_date": str(row["return_date"]),
            "trip_nights": int(row["trip_nights"]),
            "holiday_code": row["holiday_code"],
            "outbound_flight_number": row["outbound_flight_number"],
            "inbound_flight_number": row["inbound_flight_number"],
            "primary_cabin": str(row["primary_cabin"]),
            "bonus_direction_coverage": str(row["bonus_direction_coverage"]),
            "seated_passengers_count": int(row["seated_passengers_count"]),
            "min_points_per_ticket": int(row["min_points_per_ticket"]),
            "total_matmid_points": int(row["total_matmid_points"]),
            "workdays_off_required": row["workdays_off_required"],
            "combined_trip_optimization_score": float(row["combined_trip_optimization_score"]),
            "user_note": str(row["user_note"] or ""),
            "live_availability_status": str(row["live_availability_status"] or "UNKNOWN"),
            "live_outbound_seats": row["live_outbound_seats"],
            "live_inbound_seats": row["live_inbound_seats"],
            "last_rechecked_at": row["last_rechecked_at"],
            "is_archived": bool(row["is_archived"]),
            "created_at": str(row["created_at"]),
            "updated_at": str(row["updated_at"]),
            "proposal_snapshot": snap,
        }

    def _recheck_row_live_availability(self, conn: Any, row: Any) -> tuple[str, Optional[int], Optional[int], str]:
        """Compute live availability overlay from `elal_bonus_availability` without mutating snapshot."""
        now_iso = _now_iso()
        today_str = now_iso[:10]
        dep_date = str(row["departure_date"] or "")
        ret_date = str(row["return_date"] or "")
        if dep_date and dep_date < today_str:
            return "DATE_PASSED", 0, 0, now_iso

        cabin = str(row["primary_cabin"] or "ECONOMY").upper()
        seat_col = {
            "ECONOMY": "economy_award_seats",
            "PREMIUM": "premium_award_seats",
            "BUSINESS": "business_award_seats",
        }.get(cabin, "economy_award_seats")

        origin = str(row["origin_iata"] or "TLV").upper()
        dest = str(row["destination_iata"] or "").upper()
        out_flt = str(row["outbound_flight_number"] or "").upper()
        in_flt = str(row["inbound_flight_number"] or "").upper()

        # Check whether synced live window covers the route
        sync_row = conn.execute(
            """
            SELECT MAX(flight_date) AS max_d, COUNT(*) AS cnt
            FROM elal_bonus_availability
            WHERE source_url LIKE '%#live%'
              AND expires_at >= ?
              AND ((direction = 'OUTBOUND' AND destination_iata = ?) OR (direction = 'INBOUND' AND origin_iata = ?))
            """,
            (now_iso, dest, dest),
        ).fetchone()
        has_synced_route = bool(sync_row and int(sync_row["cnt"] or 0) > 0)

        def _query_leg(direction: str, f_date: str, flt_num: str) -> Optional[int]:
            if direction == "OUTBOUND":
                o_code, d_code = origin, dest
            else:
                o_code, d_code = dest, origin
            if flt_num:
                r = conn.execute(
                    f"""
                    SELECT MAX({seat_col}) AS s
                    FROM elal_bonus_availability
                    WHERE direction = ? AND origin_iata = ? AND destination_iata = ?
                      AND flight_date = ? AND UPPER(flight_number) = ?
                      AND expires_at >= ? AND source_url LIKE '%#live%'
                    """,
                    (direction, o_code, d_code, f_date, flt_num, now_iso),
                ).fetchone()
                if r is not None and r["s"] is not None:
                    return int(r["s"])
            r2 = conn.execute(
                f"""
                SELECT MAX({seat_col}) AS s
                FROM elal_bonus_availability
                WHERE direction = ? AND origin_iata = ? AND destination_iata = ?
                  AND flight_date = ? AND expires_at >= ? AND source_url LIKE '%#live%'
                """,
                (direction, o_code, d_code, f_date, now_iso),
            ).fetchone()
            if r2 is not None and r2["s"] is not None:
                return int(r2["s"])
            return None

        out_seats = _query_leg("OUTBOUND", dep_date, out_flt)
        in_seats = _query_leg("INBOUND", ret_date, in_flt)

        if out_seats is None and in_seats is None:
            status = "SOLD_OUT" if has_synced_route else "UNKNOWN"
            return status, (0 if has_synced_route else None), (0 if has_synced_route else None), now_iso

        o_val = int(out_seats or 0)
        i_val = int(in_seats or 0)
        pax_req = min(2, max(1, int(row["seated_passengers_count"] or 2)))

        if o_val == 0 and i_val == 0:
            status = "SOLD_OUT"
        elif o_val >= pax_req and i_val >= pax_req:
            status = "AVAILABLE"
        else:
            status = "LOW_SEATS"
        return status, o_val, i_val, now_iso

    def list_favorites(
        self,
        *,
        user_id: str,
        include_archived: bool = False,
        recheck: bool = False,
    ) -> dict[str, Any]:
        with self.repository.connection() as conn:
            if include_archived:
                rows = conn.execute(
                    """
                    SELECT * FROM saved_proposals
                    WHERE user_id = ?
                    ORDER BY is_archived ASC, updated_at DESC
                    """,
                    (user_id,),
                ).fetchall()
            else:
                rows = conn.execute(
                    """
                    SELECT * FROM saved_proposals
                    WHERE user_id = ? AND is_archived = 0
                    ORDER BY updated_at DESC
                    """,
                    (user_id,),
                ).fetchall()

            items: list[dict[str, Any]] = []
            for r in rows:
                item = self._row_to_item(r)
                if recheck:
                    st, o_s, i_s, ts = self._recheck_row_live_availability(conn, r)
                    conn.execute(
                        """
                        UPDATE saved_proposals
                        SET live_availability_status = ?,
                            live_outbound_seats = ?,
                            live_inbound_seats = ?,
                            last_rechecked_at = ?
                        WHERE id = ? AND user_id = ?
                        """,
                        (st, o_s, i_s, ts, item["id"], user_id),
                    )
                    item["live_availability_status"] = st
                    item["live_outbound_seats"] = o_s
                    item["live_inbound_seats"] = i_s
                    item["last_rechecked_at"] = ts
                items.append(item)

            now_iso = _now_iso()
            link_rows = conn.execute(
                """
                SELECT id, title, personal_note, saved_proposal_ids_json, locale,
                       view_count, last_viewed_at, expires_at, created_at
                FROM proposal_share_links
                WHERE user_id = ? AND revoked_at IS NULL AND expires_at >= ?
                ORDER BY created_at DESC
                LIMIT 20
                """,
                (user_id, now_iso),
            ).fetchall()

        active_links = [
            {
                "id": str(lr["id"]),
                "title": str(lr["title"] or ""),
                "personal_note": str(lr["personal_note"] or ""),
                "saved_proposal_ids": json.loads(str(lr["saved_proposal_ids_json"] or "[]")),
                "locale": str(lr["locale"] or "he"),
                "view_count": int(lr["view_count"] or 0),
                "last_viewed_at": lr["last_viewed_at"],
                "expires_at": str(lr["expires_at"]),
                "created_at": str(lr["created_at"]),
            }
            for lr in link_rows
        ]
        return {
            "items": items,
            "count": len(items),
            "max_active": _MAX_ACTIVE_FAVORITES,
            "active_share_links": active_links,
        }

    def save_favorite(
        self,
        *,
        user_id: str,
        body: Any,
        request_headers: Optional[dict[str, str]] = None,
        remote_addr: Optional[str] = None,
    ) -> tuple[int, dict[str, Any]]:
        if not isinstance(body, dict):
            raise ShortlistError(422, "Request body must be a JSON object.")
        raw_snap = body.get("proposal_snapshot")
        if raw_snap is None and isinstance(body.get("proposal"), dict):
            raw_snap = body.get("proposal")
        if not isinstance(raw_snap, dict):
            raise ShortlistError(422, "proposal_snapshot object is required.", error_code="invalid_snapshot")

        snap_json = json.dumps(raw_snap, ensure_ascii=False, separators=(",", ":"))
        if len(snap_json.encode("utf-8")) > _MAX_SNAPSHOT_BYTES:
            raise ShortlistError(
                413,
                "proposal_snapshot exceeds maximum size of 32 KB.",
                error_code="snapshot_too_large",
            )

        user_note = _clean_multiline(body.get("user_note") or "", 300)
        source_pid = _clean_single_line(
            body.get("source_proposal_id") or raw_snap.get("id") or "", 128
        ) or None
        fields = _extract_snapshot_fields(raw_snap)
        now_iso = _now_iso()

        created_new = False
        with self.repository.connection() as conn:
            existing = conn.execute(
                """
                SELECT * FROM saved_proposals
                WHERE user_id = ? AND proposal_fingerprint = ?
                """,
                (user_id, fields["proposal_fingerprint"]),
            ).fetchone()

            if existing is not None:
                fav_id = str(existing["id"])
                note_to_save = user_note if "user_note" in body else str(existing["user_note"] or "")
                conn.execute(
                    """
                    UPDATE saved_proposals
                    SET user_note = ?,
                        is_archived = 0,
                        proposal_snapshot_json = ?,
                        updated_at = ?
                    WHERE id = ? AND user_id = ?
                    """,
                    (note_to_save, snap_json, now_iso, fav_id, user_id),
                )
            else:
                cnt_row = conn.execute(
                    "SELECT COUNT(*) AS cnt FROM saved_proposals WHERE user_id = ? AND is_archived = 0",
                    (user_id,),
                ).fetchone()
                if int(cnt_row["cnt"] or 0) >= _MAX_ACTIVE_FAVORITES:
                    raise ShortlistError(
                        409,
                        f"Maximum of {_MAX_ACTIVE_FAVORITES} active saved vacations reached.",
                        error_code="shortlist_limit_reached",
                    )
                fav_id = str(uuid.uuid4())
                created_new = True
                conn.execute(
                    """
                    INSERT INTO saved_proposals (
                        id, user_id, proposal_fingerprint, source_proposal_id,
                        origin_iata, destination_iata, destination_city_he, destination_city_en,
                        departure_date, return_date, trip_nights, holiday_code,
                        outbound_flight_number, inbound_flight_number, primary_cabin,
                        bonus_direction_coverage, seated_passengers_count, min_points_per_ticket,
                        total_matmid_points, workdays_off_required, combined_trip_optimization_score,
                        user_note, proposal_snapshot_json, live_availability_status,
                        created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'UNKNOWN', ?, ?)
                    """,
                    (
                        fav_id,
                        user_id,
                        fields["proposal_fingerprint"],
                        source_pid,
                        fields["origin_iata"],
                        fields["destination_iata"],
                        fields["destination_city_he"],
                        fields["destination_city_en"],
                        fields["departure_date"],
                        fields["return_date"],
                        fields["trip_nights"],
                        fields["holiday_code"],
                        fields["outbound_flight_number"],
                        fields["inbound_flight_number"],
                        fields["primary_cabin"],
                        fields["bonus_direction_coverage"],
                        fields["seated_passengers_count"],
                        fields["min_points_per_ticket"],
                        fields["total_matmid_points"],
                        fields["workdays_off_required"],
                        fields["combined_trip_optimization_score"],
                        user_note,
                        snap_json,
                        now_iso,
                        now_iso,
                    ),
                )

            saved_row = conn.execute(
                "SELECT * FROM saved_proposals WHERE id = ? AND user_id = ?",
                (fav_id, user_id),
            ).fetchone()
            st, o_s, i_s, ts = self._recheck_row_live_availability(conn, saved_row)
            conn.execute(
                """
                UPDATE saved_proposals
                SET live_availability_status = ?,
                    live_outbound_seats = ?,
                    live_inbound_seats = ?,
                    last_rechecked_at = ?
                WHERE id = ? AND user_id = ?
                """,
                (st, o_s, i_s, ts, fav_id, user_id),
            )
            final_row = conn.execute(
                "SELECT * FROM saved_proposals WHERE id = ? AND user_id = ?",
                (fav_id, user_id),
            ).fetchone()

        item = self._row_to_item(final_row)
        if created_new and self.analytics_service is not None:
            self.analytics_service.record_event(
                event_type="proposal_saved",
                remote_addr=remote_addr,
                request_headers=request_headers,
                user_id=user_id,
                is_authenticated=True,
                destination_iata=item["destination_iata"],
                travel_month=item["departure_date"][:7],
                holiday_code=item["holiday_code"],
                proposal_id=item["source_proposal_id"] or item["id"],
            )
        return (201 if created_new else 200), item

    def update_favorite(self, *, user_id: str, fav_id: str, body: Any) -> dict[str, Any]:
        if not isinstance(body, dict):
            raise ShortlistError(422, "Request body must be a JSON object.")
        updates: list[str] = []
        params: list[Any] = []
        if "user_note" in body:
            if body["user_note"] is not None and not isinstance(body["user_note"], str):
                raise ShortlistError(422, "user_note must be a string.")
            updates.append("user_note = ?")
            params.append(_clean_multiline(body["user_note"] or "", 300))
        if "is_archived" in body:
            if not isinstance(body["is_archived"], bool):
                raise ShortlistError(422, "is_archived must be a boolean.")
            updates.append("is_archived = ?")
            params.append(1 if body["is_archived"] else 0)
        if not updates:
            raise ShortlistError(422, "At least one updatable field (user_note, is_archived) is required.")

        updates.append("updated_at = ?")
        params.append(_now_iso())
        params.extend([fav_id, user_id])

        with self.repository.connection() as conn:
            cur = conn.execute(
                f"UPDATE saved_proposals SET {', '.join(updates)} WHERE id = ? AND user_id = ?",
                params,
            )
            if int(cur.rowcount or 0) == 0:
                raise ShortlistError(404, "Saved vacation not found.", error_code="not_found")
            row = conn.execute(
                "SELECT * FROM saved_proposals WHERE id = ? AND user_id = ?",
                (fav_id, user_id),
            ).fetchone()
        return self._row_to_item(row)

    def delete_favorite(self, *, user_id: str, fav_id: str) -> dict[str, Any]:
        with self.repository.connection() as conn:
            cur = conn.execute(
                "DELETE FROM saved_proposals WHERE id = ? AND user_id = ?",
                (fav_id, user_id),
            )
            if int(cur.rowcount or 0) == 0:
                raise ShortlistError(404, "Saved vacation not found.", error_code="not_found")
        return {"deleted": True, "id": fav_id}

    def _load_owned_favorites_ordered(self, user_id: str, ids: Any) -> list[dict[str, Any]]:
        if not isinstance(ids, list) or not (1 <= len(ids) <= 5):
            raise ShortlistError(
                422,
                "saved_proposal_ids must be a list of 1 to 5 saved vacation IDs.",
                error_code="invalid_proposal_ids",
            )
        clean_ids: list[str] = []
        seen: set[str] = set()
        for raw_id in ids:
            sid = str(raw_id or "").strip()
            if not sid:
                continue
            if sid not in seen:
                seen.add(sid)
                clean_ids.append(sid)
        if not (1 <= len(clean_ids) <= 5):
            raise ShortlistError(422, "Provide between 1 and 5 distinct saved_proposal_ids.")

        ph = ",".join("?" for _ in clean_ids)
        with self.repository.connection() as conn:
            rows = conn.execute(
                f"SELECT * FROM saved_proposals WHERE user_id = ? AND id IN ({ph})",
                [user_id, *clean_ids],
            ).fetchall()
        by_id = {str(r["id"]): self._row_to_item(r) for r in rows}
        if len(by_id) != len(clean_ids):
            raise ShortlistError(
                404,
                "One or more requested saved vacations were not found.",
                error_code="not_found",
            )
        return [by_id[sid] for sid in clean_ids]

    def create_share_link(
        self,
        *,
        user_id: str,
        body: Any,
        base_url: str = "https://breezyflights.com",
        request_headers: Optional[dict[str, str]] = None,
        remote_addr: Optional[str] = None,
    ) -> dict[str, Any]:
        if not isinstance(body, dict):
            raise ShortlistError(422, "Request body must be a JSON object.")
        items = self._load_owned_favorites_ordered(user_id, body.get("saved_proposal_ids"))
        title = _clean_single_line(body.get("title") or "", 120)
        personal_note = _clean_multiline(body.get("personal_note") or "", 300)
        locale = "en" if str(body.get("locale") or "he").strip().lower() == "en" else "he"
        try:
            exp_days = max(1, min(90, int(body.get("expires_in_days") or 30)))
        except (TypeError, ValueError):
            exp_days = 30

        partner_cards = [_strip_pii_for_partner_card(it) for it in items]
        raw_token = secrets.token_urlsafe(32)
        token_hash = _sha256_hex(raw_token)
        link_id = str(uuid.uuid4())
        now_dt = _utc_now()
        now_iso = now_dt.isoformat().replace("+00:00", "Z")
        expires_at = (now_dt + timedelta(days=exp_days)).isoformat().replace("+00:00", "Z")
        saved_ids = [it["id"] for it in items]

        with self.repository.connection() as conn:
            conn.execute(
                """
                INSERT INTO proposal_share_links (
                    id, user_id, share_token_sha256, title, personal_note,
                    saved_proposal_ids_json, snapshot_payload_json, locale,
                    view_count, expires_at, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 0, ?, ?)
                """,
                (
                    link_id,
                    user_id,
                    token_hash,
                    title,
                    personal_note,
                    json.dumps(saved_ids, ensure_ascii=False),
                    json.dumps(partner_cards, ensure_ascii=False),
                    locale,
                    expires_at,
                    now_iso,
                ),
            )

        if self.analytics_service is not None:
            self.analytics_service.record_event(
                event_type="proposal_shared",
                remote_addr=remote_addr,
                request_headers=request_headers,
                user_id=user_id,
                is_authenticated=True,
                locale=locale,
                metadata={"channel": "link", "items_count": len(items)},
            )

        clean_base = base_url.rstrip("/")
        return {
            "id": link_id,
            "share_url": f"{clean_base}/share/{raw_token}",
            "token": raw_token,
            "title": title,
            "personal_note": personal_note,
            "locale": locale,
            "items_count": len(items),
            "expires_at": expires_at,
            "created_at": now_iso,
        }

    def revoke_share_link(self, *, user_id: str, link_id: str) -> dict[str, Any]:
        now_iso = _now_iso()
        with self.repository.connection() as conn:
            cur = conn.execute(
                """
                UPDATE proposal_share_links
                SET revoked_at = ?
                WHERE id = ? AND user_id = ? AND revoked_at IS NULL
                """,
                (now_iso, link_id, user_id),
            )
            if int(cur.rowcount or 0) == 0:
                raise ShortlistError(404, "Share link not found.", error_code="not_found")
        return {"revoked": True, "id": link_id, "revoked_at": now_iso}

    def get_public_share_link_by_token(self, raw_token: str) -> dict[str, Any]:
        """Resolve a partner share link with uniform 404 on unknown/revoked/expired and zero owner PII."""
        tok = str(raw_token or "").strip()
        if not tok or len(tok) > 128:
            raise ShortlistError(404, "Share link not found or expired.", error_code="share_link_unavailable")
        token_hash = _sha256_hex(tok)
        now_iso = _now_iso()

        with self.repository.connection() as conn:
            row = conn.execute(
                """
                SELECT id, title, personal_note, snapshot_payload_json, locale,
                       view_count, expires_at, revoked_at, created_at
                FROM proposal_share_links
                WHERE share_token_sha256 = ?
                """,
                (token_hash,),
            ).fetchone()
            if row is None or row["revoked_at"] is not None or str(row["expires_at"]) < now_iso:
                raise ShortlistError(
                    404,
                    "Share link not found or expired.",
                    error_code="share_link_unavailable",
                )
            conn.execute(
                """
                UPDATE proposal_share_links
                SET view_count = view_count + 1, last_viewed_at = ?
                WHERE id = ?
                """,
                (now_iso, str(row["id"])),
            )

        try:
            items = json.loads(str(row["snapshot_payload_json"] or "[]"))
        except Exception:
            items = []

        return {
            "title": str(row["title"] or ""),
            "personal_note": str(row["personal_note"] or ""),
            "locale": str(row["locale"] or "he"),
            "created_at": str(row["created_at"]),
            "expires_at": str(row["expires_at"]),
            "items": items,
        }

    def email_summary(
        self,
        *,
        session: dict[str, Any],
        body: Any,
        base_url: str = "https://breezyflights.com",
        request_headers: Optional[dict[str, str]] = None,
        remote_addr: Optional[str] = None,
    ) -> dict[str, Any]:
        if not isinstance(body, dict):
            raise ShortlistError(422, "Request body must be a JSON object.")
        user_id = str(session["user_id"])
        items = self._load_owned_favorites_ordered(user_id, body.get("saved_proposal_ids"))
        locale = "en" if str(body.get("locale") or "he").strip().lower() == "en" else "he"
        personal_note = _clean_multiline(body.get("personal_note") or "", 300)
        include_share_link = bool(body.get("include_share_link", True))

        share_url = ""
        if include_share_link:
            link_res = self.create_share_link(
                user_id=user_id,
                body={
                    "saved_proposal_ids": [it["id"] for it in items],
                    "title": body.get("title") or ("רשימת חופשות להשוואה" if locale == "he" else "Saved Vacations"),
                    "personal_note": personal_note,
                    "locale": locale,
                },
                base_url=base_url,
                request_headers=request_headers,
                remote_addr=remote_addr,
            )
            share_url = link_res["share_url"]

        res = self.share_email_service.send_shortlist_summary_email(
            session=session,
            items=items,
            recipients=body.get("recipients"),
            personal_note=personal_note,
            share_url=share_url,
            locale=locale,
            app_url=base_url,
            request_headers=request_headers,
        )
        if self.analytics_service is not None:
            self.analytics_service.record_event(
                event_type="proposal_emailed",
                remote_addr=remote_addr,
                request_headers=request_headers,
                user_id=user_id,
                is_authenticated=True,
                locale=locale,
                metadata={"channel": "email", "items_count": len(items)},
            )
        return res
