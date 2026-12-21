"""Golden Hour & Riviera Blue Bilingual Email & Confirmation Page Renderer.

Pure Python 3.13 stdlib only (zero third-party runtime dependencies).
Renders responsive 600px table-based HTML + plain-text emails for all 5 broadcast
campaigns and 3 automated onboarding drip steps in Hebrew (RTL) and English (LTR),
plus standalone public confirmation pages for RFC 8058 unsubscribe and 1-click opt-in.

Design tokens strictly follow the bonusflights "Golden Hour & Riviera Blue" palette:
- Header gradient: #092747 -> #0E4270 with #FFD166 bottom accent
- Wordmark: lowercase `bonus` (#FFFFFF) + `flights` (#FFD166)
- Canvas: #F2F7FC, Card: #FFFFFF, Border: #D4E0EC
- Boarding Pass stub: #FFFDF8 -> #F7F1E4 with dashed #DAC9A7 divider
- Emerald badge: #0A7060 on #E4F7F3
- Brass/Gold badge: #8A5408 on #FEF5DF
- Primary CTA: #0B6EB5 (AA+)
"""

from __future__ import annotations

import html
import urllib.parse
from typing import Any, Optional


# ---------------------------------------------------------------------------
# Rigid UTM Attribution Matrix (SPEC §3.5 / §4.1)
# ---------------------------------------------------------------------------

CAMPAIGN_UTM_MEDIUM: dict[str, str] = {
    "tuesday_deal": "email_tuesday",
    "heatmap_hot_drop": "email_heatmap",
    "holiday_radar": "email_holiday",
    "weekend_escape": "email_weekend",
    "opt_in_invite": "email_optin",
    "onboarding_step_1": "email_onboarding",
    "onboarding_step_2": "email_onboarding",
    "onboarding_step_3": "email_onboarding",
}

_HE_MONTH_SHORT: dict[int, str] = {
    1: "ינו׳",
    2: "פבר׳",
    3: "מרץ",
    4: "אפר׳",
    5: "מאי",
    6: "יונ׳",
    7: "יול׳",
    8: "אוג׳",
    9: "ספט׳",
    10: "אוק׳",
    11: "נוב׳",
    12: "דצמ׳",
}

_EN_MONTH_SHORT: dict[int, str] = {
    1: "Jan",
    2: "Feb",
    3: "Mar",
    4: "Apr",
    5: "May",
    6: "Jun",
    7: "Jul",
    8: "Aug",
    9: "Sep",
    10: "Oct",
    11: "Nov",
    12: "Dec",
}

_CABIN_LABELS: dict[str, tuple[str, str]] = {
    "ECONOMY": ("תיירים", "Economy"),
    "PREMIUM": ("פרימיום", "Premium"),
    "BUSINESS": ("עסקים", "Business"),
}

_FONT_STACK = (
    "'Rubik', 'Plus Jakarta Sans', -apple-system, BlinkMacSystemFont, "
    "'Segoe UI', Roboto, Arial, sans-serif"
)


def _esc(val: Any) -> str:
    """Strict HTML/attribute escaping for every interpolated text or URL."""
    return html.escape(str(val or ""), quote=True)


def _esc_multiline_html(val: Any) -> str:
    """Escape text strictly BEFORE converting line breaks to `<br/>`."""
    normalized = str(val or "").replace("\r\n", "\n").replace("\r", "\n")
    return _esc(normalized).replace("\n", "<br/>")


def _safe_base_url(base_url: str) -> str:
    raw = str(base_url or "https://bonusflights.co.il").strip().rstrip("/")
    parsed = urllib.parse.urlsplit(raw)
    if parsed.scheme.lower() not in ("http", "https") or not parsed.netloc:
        return "https://bonusflights.co.il"
    return raw


def _safe_http_url(url: str, fallback: str = "https://bonusflights.co.il/") -> str:
    raw = str(url or "").strip()
    if not raw:
        return fallback
    parsed = urllib.parse.urlsplit(raw)
    if parsed.scheme.lower() not in ("http", "https") or not parsed.netloc:
        return fallback
    return raw


def _format_short_date(iso_date: str, locale: str) -> str:
    raw = str(iso_date or "").strip()[:10]
    if len(raw) != 10 or raw[4] != "-" or raw[7] != "-":
        return raw
    try:
        year = int(raw[0:4])
        month = int(raw[5:7])
        day = int(raw[8:10])
    except ValueError:
        return raw
    if locale == "en":
        return f"{_EN_MONTH_SHORT.get(month, str(month))} {day}, {year}"
    return f"{day} ב{_HE_MONTH_SHORT.get(month, str(month))} {year}"


def _format_points(points: Any) -> str:
    try:
        val = int(points)
    except (TypeError, ValueError):
        return ""
    if val <= 0:
        return ""
    return f"{val:,}"


def _cabin_label(cabin: str, locale: str) -> str:
    norm = str(cabin or "ECONOMY").strip().upper()
    pair = _CABIN_LABELS.get(norm, ("תיירים", "Economy"))
    return pair[1] if locale == "en" else pair[0]


def build_email_utm_url(
    base_url: str,
    path_or_params: str | dict[str, Any] = "/",
    *,
    utm_medium: str,
    utm_campaign: str,
    utm_content: str,
) -> str:
    """Build a canonical email CTA URL enforcing `utm_source=email` and exact campaign UTM params.

    Supports:
    - `path_or_params` as a full `http(s)://...` URL (e.g. a signed opt-in endpoint)
    - `path_or_params` as a relative path with optional query string (e.g. `/?view=heatmap`)
    - `path_or_params` as a dict of query parameters applied to `{base_url}/`
    """
    clean_base = _safe_base_url(base_url)
    extra_params: list[tuple[str, str]] = []

    if isinstance(path_or_params, dict):
        target = f"{clean_base}/"
        for k, v in path_or_params.items():
            if v is None or str(v).strip() == "":
                continue
            extra_params.append((str(k), str(v)))
    else:
        raw_p = str(path_or_params or "/").strip()
        parsed_raw = urllib.parse.urlsplit(raw_p)
        if parsed_raw.scheme:
            if parsed_raw.scheme.lower() in ("http", "https") and parsed_raw.netloc:
                target = raw_p
            else:
                target = f"{clean_base}/"
        elif raw_p.startswith("//"):
            target = f"{clean_base}/"
        else:
            if not raw_p.startswith("/"):
                raw_p = "/" + raw_p
            target = f"{clean_base}{raw_p}"

    parts = urllib.parse.urlsplit(target)
    existing = urllib.parse.parse_qsl(parts.query, keep_blank_values=False)

    ordered_params: list[tuple[str, str]] = []
    utm_keys = {"utm_source", "utm_medium", "utm_campaign", "utm_content"}
    seen_non_utm: set[str] = set()

    for k, v in existing + extra_params:
        if k in utm_keys:
            continue
        if k not in seen_non_utm:
            seen_non_utm.add(k)
            ordered_params.append((k, v))

    ordered_params.append(("utm_source", "email"))
    ordered_params.append(("utm_medium", str(utm_medium or "email_newsletter").strip()))
    ordered_params.append(("utm_campaign", str(utm_campaign or "newsletter").strip()))
    ordered_params.append(("utm_content", str(utm_content or "cta").strip()))

    path = parts.path or "/"
    query = urllib.parse.urlencode(ordered_params)
    return urllib.parse.urlunsplit((parts.scheme, parts.netloc, path, query, ""))


def build_trip_deep_link_url(
    base_url: str,
    trip: dict[str, Any],
    *,
    utm_medium: str,
    utm_campaign: str,
    utm_content: str,
) -> str:
    """Build a deep-link trip search URL `/?dest=...&dep=...&ret=...&cabin=...&utm_source=email...`."""
    ui_code = str(
        trip.get("ui_dest_code") or trip.get("dest_iata") or ""
    ).strip().upper()
    dep = str(trip.get("dep_date") or "").strip()[:10]
    ret = str(trip.get("ret_date") or "").strip()[:10]
    cabin = str(trip.get("cabin") or "ECONOMY").strip().upper()
    if cabin not in ("ECONOMY", "PREMIUM", "BUSINESS"):
        cabin = "ECONOMY"

    params: dict[str, str] = {}
    if ui_code:
        params["dest"] = ui_code
    if dep:
        params["dep"] = dep
    if ret:
        params["ret"] = ret
    params["cabin"] = cabin

    return build_email_utm_url(
        base_url,
        params,
        utm_medium=utm_medium,
        utm_campaign=utm_campaign,
        utm_content=utm_content,
    )


# ---------------------------------------------------------------------------
# Reusable Golden Hour & Riviera Blue HTML Email Components
# ---------------------------------------------------------------------------


def _render_cta_button_html(
    *,
    url: str,
    label: str,
    primary: bool = True,
) -> str:
    safe_url = _esc(_safe_http_url(url))
    safe_label = _esc(label)
    if primary:
        bg = "#0B6EB5"
        fg = "#FFFFFF"
        border = "1px solid #095794"
    else:
        bg = "#EDF3F8"
        fg = "#0F253D"
        border = "1px solid #B6C9DC"
    return (
        f'<table role="presentation" cellpadding="0" cellspacing="0" border="0" '
        f'style="margin:12px auto 0 auto;">'
        f"<tr>"
        f'<td align="center" style="border-radius:10px;background-color:{bg};border:{border};">'
        f'<a href="{safe_url}" target="_blank" '
        f'style="display:inline-block;padding:12px 24px;font-family:{_FONT_STACK};'
        f"font-size:15px;font-weight:700;line-height:1.2;color:{fg};"
        f'text-decoration:none;border-radius:10px;">{safe_label}</a>'
        f"</td>"
        f"</tr>"
        f"</table>"
    )


def _render_boarding_pass_card_html(
    *,
    trip: dict[str, Any],
    locale: str,
    cta_url: str,
    cta_label: str,
    badge_text: str = "",
) -> str:
    """Render a Golden Hour & Riviera Blue Boarding Pass card for an ideal trip."""
    is_en = locale == "en"
    align = "left" if is_en else "right"
    dir_attr = "ltr" if is_en else "rtl"

    city = str(
        trip.get("city_en" if is_en else "city_he")
        or trip.get("dest_iata")
        or ""
    )
    dest_iata = str(trip.get("dest_iata") or trip.get("ui_dest_code") or "").upper()
    dep_fmt = _format_short_date(str(trip.get("dep_date") or ""), locale)
    ret_fmt = _format_short_date(str(trip.get("ret_date") or ""), locale)
    nights = int(trip.get("nights") or 0)
    nights_str = (
        f"{nights} nights"
        if is_en
        else (f"לילה אחד" if nights == 1 else f"{nights} לילות")
    )
    cabin_lbl = _cabin_label(str(trip.get("cabin") or "ECONOMY"), locale)
    workdays_lbl = str(
        trip.get("workdays_label_en" if is_en else "workdays_label_he") or ""
    )
    out_fl = str(trip.get("outbound_flight") or "").strip()
    in_fl = str(trip.get("inbound_flight") or "").strip()
    flights_line = f"{out_fl} / {in_fl}" if (out_fl and in_fl) else (out_fl or in_fl)

    out_seats = int(trip.get("outbound_seats") or 0)
    in_seats = int(trip.get("inbound_seats") or 0)
    min_seats = min(out_seats, in_seats) if (out_seats and in_seats) else max(out_seats, in_seats)
    if min_seats >= 2:
        seats_str = "2+ seats both ways" if is_en else "2+ מושבים הלוך וחזור"
    elif min_seats == 1:
        seats_str = "1+ bonus seat" if is_en else "מושב בונוס זמין"
    else:
        seats_str = "Bonus seats open" if is_en else "מושבי בונוס פתוחים"

    pts_orig = int(trip.get("points_per_ticket") or 0)
    pts_disc = int(trip.get("discounted_points_per_ticket") or 0)
    disc_pct = int(trip.get("discount_pct") or 0)

    if disc_pct > 0 and pts_disc > 0 and pts_orig > pts_disc:
        pts_display = (
            f'<span style="text-decoration:line-through;color:#4D667F;font-size:13px;font-weight:500;">'
            f'{_esc(_format_points(pts_orig))}</span> '
            f'<span style="color:#0F253D;font-size:18px;font-weight:800;">'
            f'{_esc(_format_points(pts_disc))}</span>'
        )
        pts_caption = (
            f"points RT ({disc_pct}% off)"
            if is_en
            else f"נקודות הלוך-חזור ({disc_pct}% הנחה)"
        )
    elif pts_orig > 0:
        pts_display = (
            f'<span style="color:#0F253D;font-size:18px;font-weight:800;">'
            f'{_esc(_format_points(pts_orig))}</span>'
        )
        pts_caption = "Matmid points RT" if is_en else "נקודות מתמיד הלוך-חזור"
    else:
        pts_display = (
            f'<span style="color:#0F253D;font-size:16px;font-weight:800;">'
            f'{_esc("Classic Award" if is_en else "כרטיס בונוס")}</span>'
        )
        pts_caption = cabin_lbl

    badge_html = ""
    if badge_text:
        badge_html = (
            f'<div style="margin:0 0 8px 0;">'
            f'<span style="display:inline-block;padding:4px 10px;border-radius:999px;'
            f"background-color:#FEF5DF;border:1px solid #EFC675;color:#8A5408;"
            f'font-size:12px;font-weight:700;">{_esc(badge_text)}</span>'
            f"</div>"
        )

    workdays_badge_html = ""
    if workdays_lbl:
        workdays_badge_html = (
            f'<span style="display:inline-block;padding:4px 10px;border-radius:999px;'
            f"background-color:#E4F7F3;border:1px solid #75DEC9;color:#0A7060;"
            f'font-size:12px;font-weight:700;margin-top:6px;">{_esc(workdays_lbl)}</span>'
        )

    flights_meta_html = ""
    if flights_line:
        flights_meta_html = (
            f'<div style="margin-top:6px;font-size:12px;color:#4D667F;">'
            f'{_esc("Flights:" if is_en else "טיסות:")} '
            f'<span dir="ltr" style="unicode-bidi:isolate;font-weight:600;color:#354E68;">'
            f"{_esc(flights_line)}</span>"
            f" &middot; {_esc(cabin_lbl)} &middot; {_esc(seats_str)}"
            f"</div>"
        )

    return (
        f'<table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0" '
        f'dir="{dir_attr}" style="margin:14px 0 18px 0;background-color:#FFFFFF;'
        f'border:1px solid #D4E0EC;border-radius:14px;overflow:hidden;">'
        # Top white boarding-pass body
        f"<tr>"
        f'<td style="padding:18px 20px 14px 20px;background-color:#FFFFFF;text-align:{align};">'
        f"{badge_html}"
        f'<div style="font-size:20px;font-weight:800;color:#0F253D;line-height:1.25;">'
        f"{_esc(city)} "
        f'<span dir="ltr" style="unicode-bidi:isolate;font-size:13px;font-weight:700;color:#0B6EB5;">'
        f"TLV &harr; {_esc(dest_iata)}</span>"
        f"</div>"
        f'<div style="margin-top:6px;font-size:14px;color:#354E68;font-weight:600;">'
        f"{_esc(dep_fmt)} &rarr; {_esc(ret_fmt)} &middot; {_esc(nights_str)}"
        f"</div>"
        f"{workdays_badge_html}"
        f"{flights_meta_html}"
        f"</td>"
        f"</tr>"
        # Dashed perforation divider + warm cream-gold Boarding Pass stub
        f"<tr>"
        f'<td style="padding:14px 20px 18px 20px;background-color:#FFFDF8;'
        f"background-image:linear-gradient(180deg,#FFFDF8 0%,#F7F1E4 100%);"
        f'border-top:2px dashed #DAC9A7;text-align:center;">'
        f'<div style="font-size:14px;color:#354E68;margin-bottom:2px;">{pts_display}</div>'
        f'<div style="font-size:12px;color:#4D667F;font-weight:600;margin-bottom:4px;">'
        f"{_esc(pts_caption)}</div>"
        f"{_render_cta_button_html(url=cta_url, label=cta_label, primary=True)}"
        f"</td>"
        f"</tr>"
        f"</table>"
    )


def _render_boarding_pass_plain(
    *,
    trip: dict[str, Any],
    locale: str,
    cta_url: str,
    badge_text: str = "",
) -> list[str]:
    is_en = locale == "en"
    city = str(
        trip.get("city_en" if is_en else "city_he")
        or trip.get("dest_iata")
        or ""
    )
    dest_iata = str(trip.get("dest_iata") or trip.get("ui_dest_code") or "").upper()
    dep_fmt = _format_short_date(str(trip.get("dep_date") or ""), locale)
    ret_fmt = _format_short_date(str(trip.get("ret_date") or ""), locale)
    nights = int(trip.get("nights") or 0)
    cabin_lbl = _cabin_label(str(trip.get("cabin") or "ECONOMY"), locale)
    workdays_lbl = str(
        trip.get("workdays_label_en" if is_en else "workdays_label_he") or ""
    )
    pts_orig = int(trip.get("points_per_ticket") or 0)
    pts_disc = int(trip.get("discounted_points_per_ticket") or 0)
    disc_pct = int(trip.get("discount_pct") or 0)

    lines: list[str] = []
    if badge_text:
        lines.append(f"[{badge_text}]")
    if is_en:
        lines.append(f"* {city} (TLV <-> {dest_iata}): {dep_fmt} -> {ret_fmt} ({nights} nights · {cabin_lbl})")
        if workdays_lbl:
            lines.append(f"  Workdays: {workdays_lbl}")
        if disc_pct > 0 and pts_disc > 0:
            lines.append(
                f"  Points: {_format_points(pts_disc)} pts RT ({disc_pct}% off, normally {_format_points(pts_orig)})"
            )
        elif pts_orig > 0:
            lines.append(f"  Points: {_format_points(pts_orig)} Matmid pts RT")
        lines.append(f"  Check this trip: {cta_url}")
    else:
        lines.append(f"* {city} (TLV <-> {dest_iata}): {dep_fmt} עד {ret_fmt} ({nights} לילות · {cabin_lbl})")
        if workdays_lbl:
            lines.append(f"  ימי חופש: {workdays_lbl}")
        if disc_pct > 0 and pts_disc > 0:
            lines.append(
                f"  נקודות: {_format_points(pts_disc)} נקודות הלוך-חזור ({disc_pct}% הנחה במקום {_format_points(pts_orig)})"
            )
        elif pts_orig > 0:
            lines.append(f"  נקודות: {_format_points(pts_orig)} נקודות מתמיד הלוך-חזור")
        lines.append(f"  לבדיקת הטיסה באתר: {cta_url}")
    return lines


def _render_tuesday_periods_table_html(
    *,
    periods: list[dict[str, Any]],
    locale: str,
) -> str:
    if not periods:
        return ""
    is_en = locale == "en"
    align = "left" if is_en else "right"
    title = (
        "All Participating Tuesday Deal Destinations"
        if is_en
        else "כל יעדי המבצע לפי תקופות ומחלקות"
    )
    rows_html: list[str] = []
    for period in periods:
        if not isinstance(period, dict):
            continue
        p_label = str(period.get("label") or period.get("label_he") or "").strip()
        if not p_label:
            s_d = str(period.get("start_date") or "")
            e_d = str(period.get("end_date") or "")
            p_label = f"{s_d} - {e_d}"

        cabin_lines: list[str] = []
        for cab_code, field_name in (
            ("ECONOMY", "economy_destinations"),
            ("PREMIUM", "premium_destinations"),
            ("BUSINESS", "business_destinations"),
        ):
            dests = period.get(field_name) or []
            if not dests:
                continue
            names: list[str] = []
            for d in dests:
                if isinstance(d, dict):
                    nm = str(
                        d.get("city_en" if is_en else "city_he")
                        or d.get("city_he")
                        or d.get("search_code")
                        or ""
                    ).strip()
                    if nm:
                        names.append(nm)
                elif isinstance(d, str) and d.strip():
                    names.append(d.strip())
            if names:
                cab_lbl = _cabin_label(cab_code, locale)
                cabin_lines.append(
                    f'<div style="margin-top:4px;font-size:13px;color:#354E68;line-height:1.5;">'
                    f'<strong style="color:#0F253D;">{_esc(cab_lbl)}:</strong> '
                    f"{_esc(', '.join(names))}"
                    f"</div>"
                )
        if not cabin_lines:
            continue
        rows_html.append(
            f"<tr>"
            f'<td style="padding:12px 14px;border-bottom:1px solid #D4E0EC;text-align:{align};">'
            f'<div style="font-size:13px;font-weight:800;color:#8A5408;">'
            f'<span dir="ltr" style="unicode-bidi:isolate;">{_esc(p_label)}</span>'
            f"</div>"
            f'{"".join(cabin_lines)}'
            f"</td>"
            f"</tr>"
        )
    if not rows_html:
        return ""
    return (
        f'<div style="margin:18px 0 8px 0;font-size:15px;font-weight:800;color:#0F253D;text-align:{align};">'
        f"{_esc(title)}</div>"
        f'<table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0" '
        f'style="width:100%;background-color:#FFFFFF;border:1px solid #D4E0EC;border-radius:12px;overflow:hidden;">'
        f'{"".join(rows_html)}'
        f"</table>"
    )


def _render_tuesday_periods_plain(
    *,
    periods: list[dict[str, Any]],
    locale: str,
) -> list[str]:
    if not periods:
        return []
    is_en = locale == "en"
    lines: list[str] = [
        "",
        "All participating Tuesday Deal destinations:"
        if is_en
        else "כל יעדי המבצע לפי תקופות ומחלקות:",
    ]
    for period in periods:
        if not isinstance(period, dict):
            continue
        p_label = str(
            period.get("label")
            or period.get("label_he")
            or f"{period.get('start_date', '')}-{period.get('end_date', '')}"
        )
        lines.append(f"- {p_label}")
        for cab_code, field_name in (
            ("ECONOMY", "economy_destinations"),
            ("PREMIUM", "premium_destinations"),
            ("BUSINESS", "business_destinations"),
        ):
            dests = period.get(field_name) or []
            if not dests:
                continue
            names = [
                str(d.get("city_en" if is_en else "city_he") or d.get("city_he") or "")
                for d in dests
                if isinstance(d, dict)
            ]
            names = [n for n in names if n]
            if names:
                lines.append(f"  {_cabin_label(cab_code, locale)}: {', '.join(names)}")
    return lines


def _render_bullet_panel_html(
    *,
    title: str,
    bullets: list[tuple[str, str]],
    locale: str,
) -> str:
    is_en = locale == "en"
    align = "left" if is_en else "right"
    items_html = "".join(
        f'<tr><td style="padding:6px 0;font-size:14px;line-height:1.55;color:#354E68;text-align:{align};">'
        f'<strong style="color:#0F253D;">{_esc(head)}</strong> {_esc(body)}'
        f"</td></tr>"
        for head, body in bullets
    )
    return (
        f'<table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0" '
        f'style="margin:14px 0 18px 0;background-color:#EDF3F8;border:1px solid #D4E0EC;border-radius:12px;">'
        f"<tr><td style=\"padding:16px 18px;text-align:{align};\">"
        f'<div style="font-size:15px;font-weight:800;color:#0F253D;margin-bottom:8px;">{_esc(title)}</div>'
        f'<table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0">{items_html}</table>'
        f"</td></tr>"
        f"</table>"
    )


# ---------------------------------------------------------------------------
# Main Campaign Email Renderer (All 5 Broadcasts + 3 Onboarding Steps)
# ---------------------------------------------------------------------------


def render_campaign_email(
    *,
    campaign_type: str,
    locale: str,
    subject: str,
    preview_text: str,
    intro: str,
    payload: dict[str, Any],
    base_url: str,
    unsubscribe_url: str,
    opt_in_url: str = "",
    recipient_first_name: str = "",
) -> tuple[str, str]:
    """Render `(plain_text, html_body)` for any broadcast campaign or onboarding drip step.

    Guarantees:
    - Strict `html.escape(..., quote=True)` on all dynamic text & URLs.
    - Rigid UTM separation via `build_email_utm_url` (`utm_source=email` + family `utm_medium`).
    - Golden Hour & Riviera Blue palette with zero forbidden colors or banned copy.
    """
    c_type = str(campaign_type or "").strip()
    norm_locale = "en" if str(locale or "he").strip().lower() == "en" else "he"
    is_en = norm_locale == "en"
    dir_attr = "ltr" if is_en else "rtl"
    align = "left" if is_en else "right"

    clean_base = _safe_base_url(base_url)
    utm_medium = str(
        payload.get("utm_medium")
        or CAMPAIGN_UTM_MEDIUM.get(c_type, "email_newsletter")
    ).strip()
    utm_campaign = str(
        payload.get("utm_campaign") or c_type or "newsletter"
    ).strip()

    first_name = str(recipient_first_name or "").strip()[:60]
    greeting = (
        (f"Hi {first_name}," if first_name else "Hi there,")
        if is_en
        else (f"היי {first_name}," if first_name else "היי,")
    )

    body_html_parts: list[str] = []
    plain_lines: list[str] = [
        "bonusflights",
        "=" * 40,
        subject,
        "",
        greeting,
    ]
    if intro:
        plain_lines.append(intro)
        plain_lines.append("")

    # Campaign-specific body rendering
    if c_type == "tuesday_deal":
        spotlight = payload.get("spotlight")
        deal = payload.get("deal") or {}
        discount_pct = int(deal.get("discount_pct") or payload.get("discount_pct") or 50)
        if isinstance(spotlight, dict) and spotlight.get("dest_iata"):
            ui_code = str(spotlight.get("ui_dest_code") or spotlight.get("dest_iata")).upper()
            trip_url = build_trip_deep_link_url(
                clean_base,
                spotlight,
                utm_medium=utm_medium,
                utm_campaign=utm_campaign,
                utm_content=f"spotlight_{ui_code}",
            )
            badge = (
                f"Today's Hot Pick · {discount_pct}% Off Points"
                if is_en
                else f"הדיל החם של היום · {discount_pct}% הנחה על נקודות"
            )
            cta_lbl = (
                f"View {spotlight.get('city_en') or ui_code} on bonusflights"
                if is_en
                else f"לצפייה בדיל ל{spotlight.get('city_he') or ui_code}"
            )
            body_html_parts.append(
                _render_boarding_pass_card_html(
                    trip=spotlight,
                    locale=norm_locale,
                    cta_url=trip_url,
                    cta_label=cta_lbl,
                    badge_text=badge,
                )
            )
            plain_lines.extend(
                _render_boarding_pass_plain(
                    trip=spotlight,
                    locale=norm_locale,
                    cta_url=trip_url,
                    badge_text=badge,
                )
            )

        periods = deal.get("periods") or []
        body_html_parts.append(
            _render_tuesday_periods_table_html(periods=periods, locale=norm_locale)
        )
        plain_lines.extend(_render_tuesday_periods_plain(periods=periods, locale=norm_locale))

        all_url = build_email_utm_url(
            clean_base,
            "/",
            utm_medium=utm_medium,
            utm_campaign=utm_campaign,
            utm_content="all_tuesday_deals",
        )
        all_lbl = (
            "Browse all Tuesday 50% deals"
            if is_en
            else "לכל יעדי מבצע יום שלישי באתר"
        )
        body_html_parts.append(
            f'<div style="margin-top:16px;text-align:center;">'
            f"{_render_cta_button_html(url=all_url, label=all_lbl, primary=not bool(spotlight))}"
            f"</div>"
        )
        plain_lines.append("")
        plain_lines.append(f"{all_lbl}: {all_url}")

    elif c_type == "heatmap_hot_drop":
        spotlight = payload.get("spotlight")
        heat_tier = str(payload.get("heat_tier") or "HOT").upper()
        if isinstance(spotlight, dict) and spotlight.get("dest_iata"):
            ui_code = str(spotlight.get("ui_dest_code") or spotlight.get("dest_iata")).upper()
            trip_url = build_trip_deep_link_url(
                clean_base,
                spotlight,
                utm_medium=utm_medium,
                utm_campaign=utm_campaign,
                utm_content=f"ideal_trip_{ui_code}",
            )
            badge = (
                f"Demand Radar · {heat_tier} Destination"
                if is_en
                else ("רדאר מפת החום · יעד לוהט" if heat_tier == "HOT" else "רדאר מפת החום · ביקוש גבוה")
            )
            cta_lbl = (
                f"Inspect {spotlight.get('city_en') or ui_code} bonus seats"
                if is_en
                else f"לבדיקת מושבי הבונוס ל{spotlight.get('city_he') or ui_code}"
            )
            body_html_parts.append(
                _render_boarding_pass_card_html(
                    trip=spotlight,
                    locale=norm_locale,
                    cta_url=trip_url,
                    cta_label=cta_lbl,
                    badge_text=badge,
                )
            )
            plain_lines.extend(
                _render_boarding_pass_plain(
                    trip=spotlight,
                    locale=norm_locale,
                    cta_url=trip_url,
                    badge_text=badge,
                )
            )

        heatmap_url = build_email_utm_url(
            clean_base,
            "/?view=heatmap",
            utm_medium=utm_medium,
            utm_campaign=utm_campaign,
            utm_content="open_heatmap",
        )
        hm_lbl = (
            "Open the live Demand Heatmap"
            if is_en
            else "לפתיחת מפת החום המלאה"
        )
        body_html_parts.append(
            f'<div style="margin-top:10px;text-align:center;">'
            f"{_render_cta_button_html(url=heatmap_url, label=hm_lbl, primary=not bool(spotlight))}"
            f"</div>"
        )
        plain_lines.append("")
        plain_lines.append(f"{hm_lbl}: {heatmap_url}")

    elif c_type == "holiday_radar":
        picks = payload.get("picks") or []
        holiday_name = str(
            payload.get("holiday_en" if is_en else "holiday_he")
            or payload.get("holiday_code")
            or ("Upcoming Holiday" if is_en else "החג הקרוב")
        )
        for idx, pick in enumerate(picks[:3], start=1):
            if not isinstance(pick, dict) or not pick.get("dest_iata"):
                continue
            ui_code = str(pick.get("ui_dest_code") or pick.get("dest_iata")).upper()
            trip_url = build_trip_deep_link_url(
                clean_base,
                pick,
                utm_medium=utm_medium,
                utm_campaign=utm_campaign,
                utm_content=f"holiday_pick_{idx}_{ui_code}",
            )
            badge = (
                f"{holiday_name} · Pick #{idx}"
                if is_en
                else f"{holiday_name} · אפשרות #{idx}"
            )
            cta_lbl = (
                f"Open {pick.get('city_en') or ui_code} dates"
                if is_en
                else f"לבדיקת תאריכים ל{pick.get('city_he') or ui_code}"
            )
            body_html_parts.append(
                _render_boarding_pass_card_html(
                    trip=pick,
                    locale=norm_locale,
                    cta_url=trip_url,
                    cta_label=cta_lbl,
                    badge_text=badge,
                )
            )
            plain_lines.extend(
                _render_boarding_pass_plain(
                    trip=pick,
                    locale=norm_locale,
                    cta_url=trip_url,
                    badge_text=badge,
                )
            )

        if not picks:
            fallback_hol = str(payload.get("holiday_code") or "BEST_YEAR_MAXIMIZER").strip().upper()
            hol_url = build_email_utm_url(
                clean_base,
                {"holiday": fallback_hol},
                utm_medium=utm_medium,
                utm_campaign=utm_campaign,
                utm_content="holiday_pick_1_ANY",
            )
            hol_lbl = (
                f"Search {holiday_name} bonus windows"
                if is_en
                else f"לחיפוש חלונות בונוס ל{holiday_name}"
            )
            body_html_parts.append(
                f'<div style="margin-top:12px;text-align:center;">'
                f"{_render_cta_button_html(url=hol_url, label=hol_lbl, primary=True)}"
                f"</div>"
            )
            plain_lines.append(f"{hol_lbl}: {hol_url}")

    elif c_type == "weekend_escape":
        picks = payload.get("picks") or []
        for idx, pick in enumerate(picks[:3], start=1):
            if not isinstance(pick, dict) or not pick.get("dest_iata"):
                continue
            ui_code = str(pick.get("ui_dest_code") or pick.get("dest_iata")).upper()
            trip_url = build_trip_deep_link_url(
                clean_base,
                pick,
                utm_medium=utm_medium,
                utm_campaign=utm_campaign,
                utm_content=f"weekend_pick_{ui_code}",
            )
            badge = (
                f"Short-Haul Weekend · #{idx}"
                if is_en
                else f"סופ״ש קצר-טיסה · #{idx}"
            )
            cta_lbl = (
                f"Check {pick.get('city_en') or ui_code} weekend"
                if is_en
                else f"לבדיקת סופ״ש ב{pick.get('city_he') or ui_code}"
            )
            body_html_parts.append(
                _render_boarding_pass_card_html(
                    trip=pick,
                    locale=norm_locale,
                    cta_url=trip_url,
                    cta_label=cta_lbl,
                    badge_text=badge,
                )
            )
            plain_lines.extend(
                _render_boarding_pass_plain(
                    trip=pick,
                    locale=norm_locale,
                    cta_url=trip_url,
                    badge_text=badge,
                )
            )

        browse_url = build_email_utm_url(
            clean_base,
            "/?holiday=WEEKEND_GETAWAY",
            utm_medium=utm_medium,
            utm_campaign=utm_campaign,
            utm_content="browse_weekends",
        )
        browse_lbl = (
            "Browse all weekend getaways"
            if is_en
            else "לכל סופי השבוע הפנויים בבונוס"
        )
        body_html_parts.append(
            f'<div style="margin-top:10px;text-align:center;">'
            f"{_render_cta_button_html(url=browse_url, label=browse_lbl, primary=not bool(picks))}"
            f"</div>"
        )
        plain_lines.append("")
        plain_lines.append(f"{browse_lbl}: {browse_url}")

    elif c_type == "opt_in_invite":
        raw_optin = _safe_http_url(
            opt_in_url,
            f"{clean_base}/api/v1/mailing/opt-in/preview",
        )
        optin_cta_url = build_email_utm_url(
            clean_base,
            raw_optin,
            utm_medium=utm_medium,
            utm_campaign=utm_campaign,
            utm_content="cta_optin_oneclick",
        )
        site_cta_url = build_email_utm_url(
            clean_base,
            "/",
            utm_medium=utm_medium,
            utm_campaign=utm_campaign,
            utm_content="cta_open_site",
        )
        if is_en:
            bullets = [
                ("Tuesday 50% Points Deals:", "All participating destinations plus one available spotlight trip you can check right away."),
                ("Demand Heatmap Hot Drops:", "When sought-after routes open Classic Award seats for a distance-matched trip length."),
                ("Holidays & Quick Weekends:", "Curated bridge windows and short-haul weekends — capped at 2 emails per week, zero spam."),
            ]
            panel_title = "What you'll receive if you opt in:"
            primary_lbl = "Yes, opt me in (1 click)"
            secondary_lbl = "Open bonusflights"
        else:
            bullets = [
                ("מבצע יום שלישי (50% נקודות):", "כל היעדים שמשתתפים באותו שבוע + דיל אחד זמין שאפשר לבדוק מיד."),
                ("רדאר מפת החום:", "כשמתפנים מושבי בונוס ביעד מבוקש — עם דוגמת חופשה שתואמת למרחק הטיסה."),
                ("חגים, גשרים וסופ״שים:", "עד 2 מיילים ממוקדים בשבוע, בלי ספאם ועם הסרה בלחיצה אחת."),
            ]
            panel_title = "מה תקבלו אם תבחרו להצטרף:"
            primary_lbl = "כן, אשמח להצטרף לעדכונים בלחיצה אחת"
            secondary_lbl = "כניסה לאתר bonusflights"

        body_html_parts.append(
            _render_bullet_panel_html(title=panel_title, bullets=bullets, locale=norm_locale)
        )
        body_html_parts.append(
            f'<div style="margin:14px 0 8px 0;text-align:center;">'
            f"{_render_cta_button_html(url=optin_cta_url, label=primary_lbl, primary=True)}"
            f'<div style="margin-top:10px;">'
            f'<a href="{_esc(site_cta_url)}" target="_blank" '
            f'style="color:#0B6EB5;font-size:13px;font-weight:700;text-decoration:underline;">'
            f"{_esc(secondary_lbl)}</a></div>"
            f"</div>"
        )
        for head, body in bullets:
            plain_lines.append(f"- {head} {body}")
        plain_lines.append("")
        plain_lines.append(f"{primary_lbl}: {optin_cta_url}")
        plain_lines.append(f"{secondary_lbl}: {site_cta_url}")

    elif c_type == "onboarding_step_1":
        first_search_url = build_email_utm_url(
            clean_base,
            "/",
            utm_medium=utm_medium,
            utm_campaign=utm_campaign,
            utm_content="cta_first_search",
        )
        if is_en:
            bullets = [
                ("1. Pick a destination or holiday:", "Explore upcoming Israeli holiday windows or any custom date range."),
                ("2. See real Classic Award seats:", "Compare Matmid points alongside exact workdays needed — starting free."),
                ("3. Check on EL AL in one click:", "Jump straight to the exact flight numbers and dates."),
            ]
            panel_title = "How to find open bonus seats in 30 seconds:"
            cta_lbl = "Run your first bonus search"
        else:
            bullets = [
                ("1. בוחרים יעד או חג:", "אפשר לחפש לפי חגי ישראל, סופ״שים או תאריכים חופשיים — ומתחילים בחינם."),
                ("2. רואים זמינות בונוס אמיתית:", "עלות נקודות מתמיד לצד חישוב מדויק של ימי חופש מהעבודה."),
                ("3. עוברים לבדיקה באל על:", "מקבלים מספרי טיסה מדויקים וקישור מהיר לבדיקה והזמנה."),
            ]
            panel_title = "איך מוצאים כרטיסי בונוס פנויים ב-30 שניות:"
            cta_lbl = "לחיפוש הבונוס הראשון שלך"
        body_html_parts.append(
            _render_bullet_panel_html(title=panel_title, bullets=bullets, locale=norm_locale)
        )
        body_html_parts.append(
            f'<div style="margin-top:10px;text-align:center;">'
            f"{_render_cta_button_html(url=first_search_url, label=cta_lbl, primary=True)}"
            f"</div>"
        )
        for head, body in bullets:
            plain_lines.append(f"- {head} {body}")
        plain_lines.append("")
        plain_lines.append(f"{cta_lbl}: {first_search_url}")

    elif c_type == "onboarding_step_2":
        hunter_url = build_email_utm_url(
            clean_base,
            "/?view=hunter",
            utm_medium=utm_medium,
            utm_campaign=utm_campaign,
            utm_content="cta_create_alert",
        )
        if is_en:
            bullets = [
                ("Stop refreshing manually:", "Award seats open and disappear throughout the week."),
                ("Set your target window once:", "Pick 1–5 destinations, cabins, and dates in Bonus Hunter."),
                ("Get notified when seats open:", "We check every sync and surface matches immediately in your account."),
            ]
            panel_title = "Let Bonus Hunter watch the route for you:"
            cta_lbl = "Create your first Bonus Hunter alert"
        else:
            bullets = [
                ("בלי לרענן כל יום:", "מושבי בונוס נפתחים ונעלמים לאורך השבוע בזמנים לא צפויים."),
                ("מגדירים פעם אחת:", "בוחרים 1 עד 5 יעדים, טווח תאריכים ומחלקה מועדפת בצייד הבונוסים."),
                ("מתעדכנים כשנפתח מקום:", "המערכת בודקת בכל סנכרון ומציגה התאמות בזמן אמת בחשבון שלך."),
            ]
            panel_title = "איך צייד הבונוסים עובד בשבילך:"
            cta_lbl = "להגדרת התראת צייד הבונוסים הראשונה"
        body_html_parts.append(
            _render_bullet_panel_html(title=panel_title, bullets=bullets, locale=norm_locale)
        )
        body_html_parts.append(
            f'<div style="margin-top:10px;text-align:center;">'
            f"{_render_cta_button_html(url=hunter_url, label=cta_lbl, primary=True)}"
            f"</div>"
        )
        for head, body in bullets:
            plain_lines.append(f"- {head} {body}")
        plain_lines.append("")
        plain_lines.append(f"{cta_lbl}: {hunter_url}")

    elif c_type == "onboarding_step_3":
        bridges_url = build_email_utm_url(
            clean_base,
            "/?holiday=BEST_YEAR_MAXIMIZER",
            utm_medium=utm_medium,
            utm_campaign=utm_campaign,
            utm_content="cta_bridges",
        )
        if is_en:
            bullets = [
                ("Stack weekends + Israeli holidays:", "Turn 3 workdays into a full week abroad."),
                ("Smart distance-matched timing:", "Short hops for quick bridges, longer spans for long-haul."),
                ("Real bonus seats first:", "Spot the highest-efficiency dates while award seats are still open."),
            ]
            panel_title = "Maximize every vacation day this year:"
            cta_lbl = "Explore best bridge windows"
        else:
            bullets = [
                ("משלבים סופ״ש עם חגים:", "הופכים 3 ימי חופש מהעבודה לשבוע מלא בחו״ל."),
                ("מתכננים חכם לפי מרחק:", "קפיצות קצרות בגשרים קצרים וחופשות ארוכות ליעדים רחוקים."),
                ("מתמקדים בזמינות בונוס:", "רואים מיד באילו גשרים עדיין נשארו כרטיסי בונוס פנויים."),
            ]
            panel_title = "הטריק של הגשרים בשנה הקרובה:"
            cta_lbl = "לצפייה בגשרים הכי משתלמים השנה"
        body_html_parts.append(
            _render_bullet_panel_html(title=panel_title, bullets=bullets, locale=norm_locale)
        )
        body_html_parts.append(
            f'<div style="margin-top:10px;text-align:center;">'
            f"{_render_cta_button_html(url=bridges_url, label=cta_lbl, primary=True)}"
            f"</div>"
        )
        for head, body in bullets:
            plain_lines.append(f"- {head} {body}")
        plain_lines.append("")
        plain_lines.append(f"{cta_lbl}: {bridges_url}")

    else:
        open_url = build_email_utm_url(
            clean_base,
            "/",
            utm_medium=utm_medium,
            utm_campaign=utm_campaign,
            utm_content="cta_open_site",
        )
        lbl = "Open bonusflights" if is_en else "כניסה ל-bonusflights"
        body_html_parts.append(
            f'<div style="margin-top:12px;text-align:center;">'
            f"{_render_cta_button_html(url=open_url, label=lbl, primary=True)}"
            f"</div>"
        )
        plain_lines.append(f"{lbl}: {open_url}")

    # Footer links & legal copy
    safe_unsub_url = _safe_http_url(unsubscribe_url, f"{clean_base}/api/v1/mailing/unsubscribe/preview")
    prefs_url = safe_unsub_url

    if is_en:
        unsub_label = "Unsubscribe from marketing emails in 1 click"
        prefs_label = "Manage email topics"
        hunter_note = "Your Bonus Hunter alerts won't be affected."
        disclaimer = (
            "bonusflights is an independent vacation planner and is not affiliated with, "
            "endorsed by, or operated by EL AL Israel Airlines."
        )
        header_sub = "Minimum days off. Maximum bonus tickets."
    else:
        unsub_label = "הסרה מדיוור שיווקי בלחיצה אחת"
        prefs_label = "ניהול נושאי דיוור"
        hunter_note = "התראות צייד הבונוסים שלך לא ייפגעו."
        disclaimer = (
            "bonusflights הוא מתכנן חופשות עצמאי ואינו קשור, ממומן או מופעל על-ידי חברת אל על."
        )
        header_sub = "מינימום ימי חופש. מקסימום כרטיסי בונוס."

    plain_lines.extend(
        [
            "",
            "-" * 40,
            f"{unsub_label} ({hunter_note}): {safe_unsub_url}",
            f"{prefs_label}: {prefs_url}",
            disclaimer,
        ]
    )
    plain_text = "\n".join(plain_lines)

    intro_html = ""
    if intro:
        intro_html = (
            f'<p style="margin:0 0 16px 0;font-size:15px;line-height:1.65;color:#354E68;text-align:{align};">'
            f"{_esc_multiline_html(intro)}</p>"
        )

    preheader_html = (
        f'<div style="display:none;max-height:0;overflow:hidden;mso-hide:all;'
        f'font-size:1px;line-height:1px;color:#F2F7FC;opacity:0;">'
        f"{_esc(preview_text or subject)}</div>"
    )

    html_body = f"""<!DOCTYPE html>
<html lang="{norm_locale}" dir="{dir_attr}">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0" />
  <title>{_esc(subject)}</title>
</head>
<body style="margin:0;padding:0;background-color:#F2F7FC;font-family:{_FONT_STACK};direction:{dir_attr};text-align:{align};-webkit-text-size-adjust:100%;">
  {preheader_html}
  <table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0" style="width:100%;background-color:#F2F7FC;padding:20px 12px;">
    <tr>
      <td align="center">
        <table role="presentation" width="600" cellpadding="0" cellspacing="0" border="0" dir="{dir_attr}" style="width:100%;max-width:600px;background-color:#FFFFFF;border:1px solid #D4E0EC;border-radius:16px;overflow:hidden;">
          <!-- Golden Hour & Riviera Blue Header -->
          <tr>
            <td style="background-color:#092747;background-image:linear-gradient(135deg,#092747 0%,#0E4270 100%);padding:20px 24px 18px 24px;border-bottom:3px solid #FFD166;text-align:{align};">
              <div dir="ltr" style="display:inline-block;font-family:{_FONT_STACK};font-size:24px;font-weight:800;letter-spacing:-0.03em;line-height:1.1;color:#FFFFFF;">bonus<span style="color:#FFD166;">flights</span></div>
              <div style="margin-top:6px;font-size:13px;color:#D6EFF8;font-weight:500;">{_esc(header_sub)}</div>
            </td>
          </tr>
          <!-- Main Body -->
          <tr>
            <td style="padding:24px 24px 20px 24px;background-color:#FFFFFF;text-align:{align};">
              <h1 style="margin:0 0 12px 0;font-size:21px;line-height:1.35;font-weight:800;color:#0F253D;text-align:{align};">{_esc(subject)}</h1>
              <p style="margin:0 0 10px 0;font-size:15px;line-height:1.5;font-weight:600;color:#0F253D;text-align:{align};">{_esc(greeting)}</p>
              {intro_html}
              {"".join(body_html_parts)}
            </td>
          </tr>
          <!-- Legal & Unsubscribe Footer -->
          <tr>
            <td style="padding:16px 24px 20px 24px;background-color:#EDF3F8;border-top:1px solid #D4E0EC;text-align:{align};">
              <div style="font-size:12px;line-height:1.6;color:#354E68;">
                <a href="{_esc(safe_unsub_url)}" target="_blank" style="color:#0B6EB5;font-weight:700;text-decoration:underline;">{_esc(unsub_label)}</a>
                &nbsp;&middot;&nbsp;
                <a href="{_esc(prefs_url)}" target="_blank" style="color:#0B6EB5;font-weight:600;text-decoration:underline;">{_esc(prefs_label)}</a>
              </div>
              <div style="margin-top:6px;font-size:12px;line-height:1.5;color:#0A7060;font-weight:600;">{_esc(hunter_note)}</div>
              <div style="margin-top:8px;font-size:11px;line-height:1.5;color:#4D667F;">{_esc(disclaimer)}</div>
            </td>
          </tr>
        </table>
      </td>
    </tr>
  </table>
</body>
</html>"""

    return plain_text, html_body


# ---------------------------------------------------------------------------
# Standalone Public Confirmation Pages (GET Confirm + POST Done)
# ---------------------------------------------------------------------------


def _render_standalone_shell(
    *,
    locale: str,
    title: str,
    body_html: str,
) -> str:
    norm_locale = "en" if str(locale or "he").strip().lower() == "en" else "he"
    is_en = norm_locale == "en"
    dir_attr = "ltr" if is_en else "rtl"
    align = "left" if is_en else "right"
    disclaimer = (
        "bonusflights is an independent vacation planner and is not affiliated with EL AL Israel Airlines."
        if is_en
        else "bonusflights הוא מתכנן חופשות עצמאי ואינו קשור או מופעל על-ידי אל על."
    )
    return f"""<!DOCTYPE html>
<html lang="{norm_locale}" dir="{dir_attr}">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0" />
  <meta name="robots" content="noindex, nofollow" />
  <title>{_esc(title)} · bonusflights</title>
</head>
<body style="margin:0;padding:28px 16px;background-color:#F2F7FC;background-image:linear-gradient(180deg,#FBF4E6 0%,#F2F7FC 240px,#F6F9FC 100%);background-repeat:no-repeat;min-height:100vh;font-family:{_FONT_STACK};direction:{dir_attr};text-align:{align};color:#0F253D;">
  <div style="max-width:540px;margin:0 auto;background-color:#FFFFFF;border:1px solid #D4E0EC;border-radius:16px;overflow:hidden;box-shadow:0 10px 26px -6px rgba(12,46,84,0.10);">
    <div style="background-color:#092747;background-image:linear-gradient(135deg,#092747 0%,#0E4270 100%);padding:18px 24px;border-bottom:3px solid #FFD166;">
      <div dir="ltr" style="display:inline-block;font-size:22px;font-weight:800;letter-spacing:-0.03em;color:#FFFFFF;">bonus<span style="color:#FFD166;">flights</span></div>
    </div>
    <div style="padding:24px;">
      {body_html}
    </div>
    <div style="padding:14px 24px;background-color:#EDF3F8;border-top:1px solid #D4E0EC;font-size:12px;color:#4D667F;">
      {_esc(disclaimer)}
    </div>
  </div>
</body>
</html>"""


def render_unsubscribe_page_html(
    *,
    locale: str,
    token: str,
    mode: str,
    topics: dict[str, bool],
    onboarding_opt_out: bool,
    marketing_opt_in: bool,
    message: str = "",
) -> str:
    """Render styled Golden Hour & Riviera Blue unsubscribe & topic-preferences HTML page."""
    norm_locale = "en" if str(locale or "he").strip().lower() == "en" else "he"
    is_en = norm_locale == "en"
    norm_mode = str(mode or "confirm").strip().lower()
    safe_token = urllib.parse.quote(str(token or ""), safe="")
    action_url = f"/api/v1/mailing/unsubscribe/{safe_token}"

    if norm_mode == "invalid":
        title = "Invalid Unsubscribe Link" if is_en else "קישור ההסרה אינו תקף"
        heading = title
        desc = (
            message
            or (
                "This unsubscribe link is invalid or no longer active. You can always update email preferences from your account menu on bonusflights."
                if is_en
                else "קישור ההסרה אינו תקף או שאינו פעיל עוד. ניתן תמיד לעדכן העדפות מתפריט החשבון באתר."
            )
        )
        body_html = (
            f'<h1 style="margin:0 0 10px 0;font-size:20px;color:#991B1B;">{_esc(heading)}</h1>'
            f'<p style="margin:0 0 18px 0;font-size:15px;line-height:1.6;color:#354E68;">{_esc(desc)}</p>'
            f'<a href="/" style="display:inline-block;padding:11px 20px;background-color:#0B6EB5;color:#FFFFFF;border-radius:10px;text-decoration:none;font-weight:700;font-size:14px;">'
            f'{_esc("Back to bonusflights" if is_en else "חזרה ל-bonusflights")}</a>'
        )
        return _render_standalone_shell(locale=norm_locale, title=title, body_html=body_html)

    if norm_mode == "done":
        title = "Email Preferences Updated" if is_en else "העדפות הדיוור עודכנו"
        desc = (
            message
            or (
                "You have been unsubscribed from bonusflights marketing emails."
                if is_en
                else "הוסרת בהצלחה מרשימת הדיוור השיווקי של bonusflights."
            )
        )
        hunter_note = (
            "Your Bonus Hunter alerts were NOT changed and remain active."
            if is_en
            else "התראות צייד הבונוסים שלך לא נפגעו וממשיכות לפעול כרגיל."
        )
        body_html = (
            f'<div style="display:inline-block;padding:4px 10px;border-radius:999px;background-color:#E4F7F3;border:1px solid #75DEC9;color:#0A7060;font-size:12px;font-weight:700;margin-bottom:10px;">'
            f'{_esc("Saved" if is_en else "נשמר בהצלחה")}</div>'
            f'<h1 style="margin:0 0 10px 0;font-size:20px;color:#0F253D;">{_esc(title)}</h1>'
            f'<p style="margin:0 0 10px 0;font-size:15px;line-height:1.6;color:#354E68;">{_esc(desc)}</p>'
            f'<p style="margin:0 0 20px 0;font-size:14px;line-height:1.5;color:#0A7060;font-weight:700;">{_esc(hunter_note)}</p>'
            f'<a href="/" style="display:inline-block;padding:11px 20px;background-color:#0B6EB5;color:#FFFFFF;border-radius:10px;text-decoration:none;font-weight:700;font-size:14px;">'
            f'{_esc("Back to bonusflights" if is_en else "חזרה ל-bonusflights")}</a>'
        )
        return _render_standalone_shell(locale=norm_locale, title=title, body_html=body_html)

    # Default: GET confirm & topic management page (strictly read-only until POST)
    title = "Manage Email Preferences" if is_en else "הסרה וניהול העדפות דיוור"
    intro = (
        "Unsubscribe from all marketing emails with one click, or pick only the topics you want. Your Bonus Hunter alerts won't be affected."
        if is_en
        else "אפשר להסיר את עצמך מכל הדיוור השיווקי בלחיצה אחת, או לבחור רק את הנושאים שמעניינים אותך. התראות צייד הבונוסים שלך לא ייפגעו."
    )
    t_tue = bool(topics.get("tuesday_deals", True))
    t_hot = bool(topics.get("hot_drops", True))
    t_hol = bool(topics.get("holidays_weekends", True))

    tue_lbl = "Tuesday 50% points deals" if is_en else "מבצעי יום שלישי (50% נקודות)"
    hot_lbl = "Hot drops from the Demand Heatmap" if is_en else "יעדים חמים שהתפנו (מפת החום)"
    hol_lbl = "Holidays, bridges & quick weekends" if is_en else "חגים, גשרים וסופ״שים ספונטניים"
    onb_lbl = "Mute welcome onboarding tips" if is_en else "הפסקת מיילי היכרות (Onboarding)"
    unsub_btn = "Unsubscribe from all marketing emails" if is_en else "הסרה מכל הדיוור השיווקי"
    save_btn = "Save topic preferences" if is_en else "שמור בחירת נושאים"
    status_pill = (
        ("Currently subscribed" if marketing_opt_in else "Currently unsubscribed")
        if is_en
        else ("סטטוס נוכחי: רשום לדיוור" if marketing_opt_in else "סטטוס נוכחי: לא רשום לדיוור")
    )

    body_html = (
        f'<div style="display:inline-block;padding:4px 10px;border-radius:999px;background-color:#FEF5DF;border:1px solid #EFC675;color:#8A5408;font-size:12px;font-weight:700;margin-bottom:10px;">'
        f"{_esc(status_pill)}</div>"
        f'<h1 style="margin:0 0 10px 0;font-size:20px;color:#0F253D;">{_esc(title)}</h1>'
        f'<p style="margin:0 0 18px 0;font-size:14px;line-height:1.6;color:#354E68;">{_esc(intro)}</p>'
        f'<form method="POST" action="{_esc(action_url)}" style="margin:0 0 20px 0;">'
        f'<input type="hidden" name="action" value="unsubscribe_all" />'
        f'<button type="submit" style="width:100%;padding:12px 18px;background-color:#991B1B;color:#FFFFFF;border:none;border-radius:10px;font-size:15px;font-weight:700;cursor:pointer;">'
        f"{_esc(unsub_btn)}</button>"
        f"</form>"
        f'<form method="POST" action="{_esc(action_url)}" style="padding:16px;background-color:#EDF3F8;border:1px solid #D4E0EC;border-radius:12px;">'
        f'<input type="hidden" name="action" value="update_topics" />'
        f'<div style="font-size:14px;font-weight:800;color:#0F253D;margin-bottom:10px;">'
        f'{_esc("Or choose specific topics:" if is_en else "או בחרו רק את הנושאים הרלוונטיים:")}</div>'
        f'<label style="display:block;margin-bottom:8px;font-size:14px;color:#0F253D;">'
        f'<input type="checkbox" name="tuesday_deals" value="1" {"checked" if t_tue else ""} /> {_esc(tue_lbl)}</label>'
        f'<label style="display:block;margin-bottom:8px;font-size:14px;color:#0F253D;">'
        f'<input type="checkbox" name="hot_drops" value="1" {"checked" if t_hot else ""} /> {_esc(hot_lbl)}</label>'
        f'<label style="display:block;margin-bottom:8px;font-size:14px;color:#0F253D;">'
        f'<input type="checkbox" name="holidays_weekends" value="1" {"checked" if t_hol else ""} /> {_esc(hol_lbl)}</label>'
        f'<label style="display:block;margin-bottom:14px;font-size:13px;color:#4D667F;">'
        f'<input type="checkbox" name="onboarding_opt_out" value="1" {"checked" if onboarding_opt_out else ""} /> {_esc(onb_lbl)}</label>'
        f'<button type="submit" style="padding:10px 18px;background-color:#0B6EB5;color:#FFFFFF;border:none;border-radius:10px;font-size:14px;font-weight:700;cursor:pointer;">'
        f"{_esc(save_btn)}</button>"
        f"</form>"
    )
    return _render_standalone_shell(locale=norm_locale, title=title, body_html=body_html)


def render_optin_page_html(
    *,
    locale: str,
    token: str,
    mode: str,
    already_opted_in: bool = False,
    message: str = "",
) -> str:
    """Render styled Golden Hour & Riviera Blue 1-click Opt-In confirmation/done page."""
    norm_locale = "en" if str(locale or "he").strip().lower() == "en" else "he"
    is_en = norm_locale == "en"
    norm_mode = str(mode or "confirm").strip().lower()
    safe_token = urllib.parse.quote(str(token or ""), safe="")
    action_url = f"/api/v1/mailing/opt-in/{safe_token}"

    if norm_mode == "invalid":
        title = "Invalid Opt-In Link" if is_en else "קישור ההצטרפות אינו תקף"
        desc = (
            message
            or (
                "This opt-in link is invalid or expired. You can enable updates anytime from your bonusflights account menu."
                if is_en
                else "קישור ההצטרפות אינו תקף או שפג תוקפו. ניתן להצטרף בכל עת מתפריט החשבון באתר."
            )
        )
        body_html = (
            f'<h1 style="margin:0 0 10px 0;font-size:20px;color:#991B1B;">{_esc(title)}</h1>'
            f'<p style="margin:0 0 18px 0;font-size:15px;line-height:1.6;color:#354E68;">{_esc(desc)}</p>'
            f'<a href="/" style="display:inline-block;padding:11px 20px;background-color:#0B6EB5;color:#FFFFFF;border-radius:10px;text-decoration:none;font-weight:700;font-size:14px;">'
            f'{_esc("Open bonusflights" if is_en else "כניסה ל-bonusflights")}</a>'
        )
        return _render_standalone_shell(locale=norm_locale, title=title, body_html=body_html)

    if norm_mode == "done":
        title = "You're Subscribed!" if is_en else "הצטרפת בהצלחה לעדכונים!"
        desc = (
            message
            or (
                "You'll now receive Tuesday 50% points deals and hot bonus-seat drops (up to 2 emails/week). You can unsubscribe in 1 click anytime."
                if is_en
                else "מעכשיו נשלח לך את יעדי מבצע יום שלישי והתראות על יעדים חמים שהתפנו (עד 2 מיילים בשבוע). אפשר להסיר בכל רגע בלחיצה אחת."
            )
        )
        body_html = (
            f'<div style="display:inline-block;padding:4px 10px;border-radius:999px;background-color:#E4F7F3;border:1px solid #75DEC9;color:#0A7060;font-size:12px;font-weight:700;margin-bottom:10px;">'
            f'{_esc("Confirmed" if is_en else "אושר")}</div>'
            f'<h1 style="margin:0 0 10px 0;font-size:20px;color:#0F253D;">{_esc(title)}</h1>'
            f'<p style="margin:0 0 20px 0;font-size:15px;line-height:1.6;color:#354E68;">{_esc(desc)}</p>'
            f'<a href="/" style="display:inline-block;padding:11px 20px;background-color:#0B6EB5;color:#FFFFFF;border-radius:10px;text-decoration:none;font-weight:700;font-size:14px;">'
            f'{_esc("Explore bonus flights" if is_en else "לחיפוש כרטיסי בונוס באתר")}</a>'
        )
        return _render_standalone_shell(locale=norm_locale, title=title, body_html=body_html)

    # GET confirm page (read-only until POST)
    title = (
        "Confirm Email Updates"
        if is_en
        else "אישור הצטרפות לעדכוני מבצעים ויעדים חמים"
    )
    intro = (
        (
            "You are already subscribed to bonusflights updates. You can confirm or customize your topics below."
            if already_opted_in
            else "Click below to confirm receiving Tuesday 50% points deals, hot demand drops, and holiday bonus picks (max 2 emails/week, 1-click unsubscribe anytime)."
        )
        if is_en
        else (
            "אתם כבר רשומים לעדכוני bonusflights. ניתן לאשר או לעדכן נושאים כאן למטה."
            if already_opted_in
            else "לחיצה אחת לאישור קבלת מבצעי יום שלישי (50% נקודות), יעדים חמים שהתפנו ורדאר חגים (עד 2 מיילים בשבוע, הסרה בלחיצה אחת בכל עת)."
        )
    )
    tue_lbl = "Tuesday 50% points deals" if is_en else "מבצעי יום שלישי (50% נקודות)"
    hot_lbl = "Hot drops from the Demand Heatmap" if is_en else "יעדים חמים שהתפנו (מפת החום)"
    hol_lbl = "Holidays, bridges & quick weekends" if is_en else "חגים, גשרים וסופ״שים ספונטניים"
    btn_lbl = "Confirm & subscribe" if is_en else "אישור והצטרפות לעדכונים"

    body_html = (
        f'<h1 style="margin:0 0 10px 0;font-size:20px;color:#0F253D;">{_esc(title)}</h1>'
        f'<p style="margin:0 0 18px 0;font-size:14px;line-height:1.6;color:#354E68;">{_esc(intro)}</p>'
        f'<form method="POST" action="{_esc(action_url)}" style="padding:16px;background-color:#FFFBF2;border:1px solid #EFC675;border-radius:12px;">'
        f'<label style="display:block;margin-bottom:8px;font-size:14px;color:#0F253D;">'
        f'<input type="checkbox" name="tuesday_deals" value="1" checked /> {_esc(tue_lbl)}</label>'
        f'<label style="display:block;margin-bottom:8px;font-size:14px;color:#0F253D;">'
        f'<input type="checkbox" name="hot_drops" value="1" checked /> {_esc(hot_lbl)}</label>'
        f'<label style="display:block;margin-bottom:16px;font-size:14px;color:#0F253D;">'
        f'<input type="checkbox" name="holidays_weekends" value="1" checked /> {_esc(hol_lbl)}</label>'
        f'<button type="submit" style="width:100%;padding:12px 18px;background-color:#0B6EB5;color:#FFFFFF;border:none;border-radius:10px;font-size:15px;font-weight:700;cursor:pointer;">'
        f"{_esc(btn_lbl)}</button>"
        f"</form>"
    )
    return _render_standalone_shell(locale=norm_locale, title=title, body_html=body_html)
