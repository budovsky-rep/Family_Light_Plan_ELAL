"""Golden Hour & Riviera Blue Bilingual Email & Confirmation Page Renderer.

Pure Python 3.13 stdlib only (zero third-party runtime dependencies).
Renders responsive 600px/375px table-based HTML + plain-text emails ("Light Golden Hour
Letter" — Option A) for all 5 broadcast campaigns and 3 automated onboarding drip steps
in Hebrew (RTL) and English (LTR), plus standalone public confirmation pages for RFC 8058
unsubscribe and 1-click opt-in.

Design tokens strictly follow the bonusflights "Golden Hour & Riviera Blue" palette:
- Top accent bar: 3px #0B6EB5 -> #FFD166 on clean #FFFFFF card over #FBF4E6 -> #F2F7FC canvas
- Wordmark: lowercase `bonus` (#092747) + `flights` (#8A5408, WCAG AA+ 6.26:1 on #FFFFFF)
- Quiet category label: #0B6EB5 / #8A5408 (WCAG AA+, no heavy pill)
- Canvas: #F2F7FC / #FBF4E6, Card: #FFFFFF, Border: #D4E0EC
- Boarding Pass stub: #FFFDF8 -> #F7F1E4 with dashed #DAC9A7 divider
- Emerald badge: #0A7060 on #E4F7F3
- Brass/Gold badge: #8A5408 on #FEF5DF
- Primary CTA: #0B6EB5 (AA+)
"""

from __future__ import annotations

from datetime import date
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

_HE_WEEKDAY_SHORT: dict[int, str] = {
    0: "ב׳",
    1: "ג׳",
    2: "ד׳",
    3: "ה׳",
    4: "ו׳",
    5: "ש׳",
    6: "א׳",
}

_EN_WEEKDAY_SHORT: dict[int, str] = {
    0: "Mon",
    1: "Tue",
    2: "Wed",
    3: "Thu",
    4: "Fri",
    5: "Sat",
    6: "Sun",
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

_WORDMARK_FONT_STACK = (
    "'Plus Jakarta Sans', 'Rubik', -apple-system, BlinkMacSystemFont, "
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
        wd = date(year, month, day).weekday()
    except ValueError:
        return raw
    if locale == "en":
        wd_en = _EN_WEEKDAY_SHORT.get(wd, "")
        base_en = f"{_EN_MONTH_SHORT.get(month, str(month))} {day}, {year}"
        return f"{wd_en}, {base_en}" if wd_en else base_en
    wd_he = _HE_WEEKDAY_SHORT.get(wd, "")
    base_he = f"{day} ב{_HE_MONTH_SHORT.get(month, str(month))} {year}"
    return f"{wd_he}, {base_he}" if wd_he else base_he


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
    if dep and ret:
        params["flex"] = "0"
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


def _campaign_kicker(
    campaign_type: str,
    locale: str,
    payload: Optional[dict[str, Any]] = None,
) -> str:
    """Return a quiet, emoji-free category label for the Light Golden Hour brand bar."""
    is_en = locale == "en"
    if campaign_type == "tuesday_deal":
        has_spotlight = isinstance(payload, dict) and bool(payload.get("spotlight"))
        if has_spotlight:
            deal = payload.get("deal") if isinstance(payload.get("deal"), dict) else {}
            discount_pct = int(deal.get("discount_pct") or payload.get("discount_pct") or 50)
            return (
                f"Tuesday Deal · {discount_pct}% Points"
                if is_en
                else f"מבצע יום שלישי · {discount_pct}% נקודות"
            )
        return "Tuesday Deal · Today Only" if is_en else "מבצע יום שלישי · להיום בלבד"

    mapping: dict[str, tuple[str, str]] = {
        "heatmap_hot_drop": ("מפת הביקושים · התפנה עכשיו", "Demand Map · Just Opened"),
        "holiday_radar": ("תכנון חגים וגשרים", "Holiday Bridges"),
        "weekend_escape": ("סופ״ש קרוב באירופה", "Quick European Weekend"),
        "opt_in_invite": ("הזמנה לעדכוני bonusflights", "bonusflights Updates"),
        "onboarding_step_1": ("ברוכים הבאים ל-bonusflights", "Welcome to bonusflights"),
        "onboarding_step_2": ("התראות על מושבי בונוס", "Bonus Seat Alerts"),
        "onboarding_step_3": ("תכנון גשרים וחופשות", "Bridge-Days Playbook"),
    }
    he_lbl, en_lbl = mapping.get(
        campaign_type, ("עדכון מ-bonusflights", "bonusflights Update")
    )
    return en_lbl if is_en else he_lbl


def _campaign_kicker_color(campaign_type: str) -> str:
    """Return WCAG AA+ quiet category color on #FFFFFF (#8A5408 6.26:1 or #0B6EB5 5.37:1)."""
    if campaign_type in ("tuesday_deal", "opt_in_invite", "holiday_radar", "onboarding_step_3"):
        return "#8A5408"
    return "#0B6EB5"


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
        shadow = "0 6px 16px -4px rgba(11,110,181,0.34)"
        pad = "14px 28px"
        cls = "bf-cta-primary"
        a_cls = "bf-cta-primary-link"
    else:
        bg = "#EDF3F8"
        fg = "#0F253D"
        border = "1px solid #B6C9DC"
        shadow = "0 2px 6px rgba(12,46,84,0.06)"
        pad = "11px 22px"
        cls = "bf-cta-secondary"
        a_cls = "bf-cta-secondary-link"
    return (
        f'<table role="presentation" cellpadding="0" cellspacing="0" border="0" '
        f'style="margin:12px auto 0 auto;">'
        f"<tr>"
        f'<td align="center" class="{cls}" style="border-radius:12px;background-color:{bg};'
        f'border:{border};box-shadow:{shadow};">'
        f'<a href="{safe_url}" target="_blank" class="{a_cls}" '
        f'style="display:inline-block;padding:{pad};font-family:{_FONT_STACK};'
        f"font-size:15px;font-weight:800;line-height:1.2;color:{fg};"
        f'text-decoration:none;border-radius:12px;">{safe_label}</a>'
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
    """Render a studio-grade Golden Hour & Riviera Blue Boarding Pass card."""
    is_en = locale == "en"
    align = "left" if is_en else "right"
    opp_align = "right" if is_en else "left"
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
        else ("לילה אחד" if nights == 1 else f"{nights} לילות")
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
        seats_html = "2+ seats both ways" if is_en else '<span dir="ltr" style="unicode-bidi:isolate;">2+</span> מושבים הלוך וחזור'
    elif min_seats == 1:
        seats_html = "1+ bonus seat" if is_en else "מושב בונוס זמין"
    else:
        seats_html = "Bonus seats open" if is_en else "מושבי בונוס פתוחים"

    pts_orig = int(trip.get("points_per_ticket") or 0)
    pts_disc = int(trip.get("discounted_points_per_ticket") or 0)
    disc_pct = int(trip.get("discount_pct") or 0)
    is_flycard_rate = str(trip.get("points_tier") or "").upper() == "FLYCARD"

    if disc_pct > 0 and pts_disc > 0 and pts_orig > pts_disc:
        pts_display = (
            f'<span class="bf-muted" style="text-decoration:line-through;color:#4D667F;font-size:14px;font-weight:500;">'
            f'{_esc(_format_points(pts_orig))}</span>&nbsp;&nbsp;'
            f'<span class="bf-ink" style="color:#0F253D;font-size:24px;font-weight:800;letter-spacing:-0.02em;">'
            f'{_esc(_format_points(pts_disc))}</span> '
            f'<span class="bf-pill-gold" style="display:inline-block;padding:2px 8px;border-radius:999px;'
            f'background-color:#FEF5DF;border:1px solid #EFC675;color:#8A5408;'
            f'font-size:11px;font-weight:800;vertical-align:middle;">-{disc_pct}%</span>'
        )
        pts_caption = (
            (f"FLY CARD points round-trip · {cabin_lbl}" if is_flycard_rate else f"points round-trip · {cabin_lbl}")
            if is_en
            else (f"נקודות FLY CARD הלוך-חזור · {cabin_lbl}" if is_flycard_rate else f"נקודות הלוך-חזור · {cabin_lbl}")
        )
    elif pts_orig > 0:
        pts_display = (
            f'<span class="bf-ink" style="color:#0F253D;font-size:24px;font-weight:800;letter-spacing:-0.02em;">'
            f'{_esc(_format_points(pts_orig))}</span>'
        )
        pts_caption = (
            (f"FLY CARD points round-trip · {cabin_lbl}" if is_flycard_rate else f"Matmid points round-trip · {cabin_lbl}")
            if is_en
            else (f"נקודות FLY CARD הלוך-חזור · {cabin_lbl}" if is_flycard_rate else f"נקודות מתמיד הלוך-חזור · {cabin_lbl}")
        )
    else:
        pts_display = (
            f'<span class="bf-ink" style="color:#0F253D;font-size:18px;font-weight:800;">'
            f'{_esc("Classic Award" if is_en else "כרטיס בונוס זמין")}</span>'
        )
        pts_caption = cabin_lbl

    badge_html = ""
    if badge_text:
        badge_html = (
            f'<div style="margin:0 0 10px 0;">'
            f'<span class="bf-pill-gold" style="display:inline-block;padding:4px 11px;border-radius:999px;'
            f"background-color:#FEF5DF;border:1px solid #EFC675;color:#8A5408;"
            f'font-size:12px;font-weight:800;">✦ {_esc(badge_text)}</span>'
            f"</div>"
        )

    pills: list[str] = []
    if workdays_lbl:
        pills.append(
            f'<span class="bf-pill-emerald" style="display:inline-block;padding:4px 10px;border-radius:999px;'
            f"background-color:#E4F7F3;border:1px solid #75DEC9;color:#0A7060;"
            f'font-size:12px;font-weight:700;margin:4px 0 0 6px;">{_esc(workdays_lbl)}</span>'
        )
    pills.append(
        f'<span class="bf-pill-azure" style="display:inline-block;padding:4px 10px;border-radius:999px;'
        f"background-color:#E3F2FD;border:1px solid #8BC4F2;color:#0B6EB5;"
        f'font-size:12px;font-weight:700;margin:4px 0 0 6px;">✓ {seats_html}</span>'
    )
    pills_html = f'<div style="margin-top:8px;">{"".join(pills)}</div>'

    flights_meta_html = ""
    if flights_line:
        flights_meta_html = (
            f'<div class="bf-muted bf-divider-top" style="margin-top:10px;padding-top:10px;border-top:1px solid #EDF3F8;font-size:12px;color:#4D667F;">'
            f'{_esc("EL AL flights:" if is_en else "טיסות אל על:")} '
            f'<span dir="ltr" class="bf-ink" style="unicode-bidi:isolate;font-weight:700;color:#0F253D;">'
            f"{_esc(flights_line)}</span>"
            f" &middot; {_esc(cabin_lbl)}"
            f"</div>"
        )

    city_gap_pad = "padding-right:10px;" if is_en else "padding-left:10px;"
    return (
        f'<table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0" '
        f'dir="{dir_attr}" class="bf-card" style="margin:10px 0 18px 0;background-color:#FFFFFF;'
        f'border:1px solid #D4E0EC;border-top:3px solid #0B6EB5;border-radius:16px;'
        f'overflow:hidden;box-shadow:0 10px 26px -6px rgba(12,46,84,0.09);">'
        # Top white boarding-pass body
        f"<tr>"
        f'<td class="bf-card-pad bf-card-body" style="padding:18px 22px 15px 22px;background-color:#FFFFFF;text-align:{align};">'
        f"{badge_html}"
        # City + visual aviation route strip
        f'<table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0">'
        f"<tr>"
        f'<td style="text-align:{align};vertical-align:middle;{city_gap_pad}">'
        f'<div class="bf-ink" style="font-size:21px;font-weight:800;color:#0F253D;line-height:1.2;">{_esc(city)}</div>'
        f"</td>"
        f'<td style="text-align:{opp_align};vertical-align:middle;">'
        f'<span dir="ltr" class="bf-route-pill" style="display:inline-block;padding:4px 10px;border-radius:999px;'
        f'background-color:#F2F7FC;border:1px solid #D4E0EC;font-size:12px;font-weight:800;'
        f'color:#092747;letter-spacing:0.03em;white-space:nowrap;">'
        f'TLV&nbsp;<span style="color:#0B6EB5;">┄ ✈ ┄</span>&nbsp;{_esc(dest_iata)}'
        f"</span>"
        f"</td>"
        f"</tr>"
        f"</table>"
        f'<div class="bf-sub" style="margin-top:8px;font-size:14px;color:#354E68;font-weight:700;">'
        f'{_esc(dep_fmt)} {"&rarr;" if is_en else "&larr;"} {_esc(ret_fmt)} &nbsp;&middot;&nbsp; <span style="color:#0B6EB5;">{_esc(nights_str)}</span>'
        f"</div>"
        f"{pills_html}"
        f"{flights_meta_html}"
        f"</td>"
        f"</tr>"
        # Dashed perforation divider + solid cream-gold Boarding Pass stub (solid color for Gmail iOS Dark Mode)
        f"<tr>"
        f'<td class="bf-card-pad bf-stub" style="padding:15px 22px 18px 22px;background-color:#F7F1E4;'
        f'border-top:2px dashed #DAC9A7;text-align:center;">'
        f'<div style="line-height:1.2;margin-bottom:4px;">{pts_display}</div>'
        f'<div class="bf-muted" style="font-size:12px;color:#4D667F;font-weight:700;margin-bottom:4px;">'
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
    accent_side = "border-left" if is_en else "border-right"
    label_pad = "padding:10px 10px 10px 12px;" if is_en else "padding:10px 12px 10px 10px;"
    cities_pad = "padding:10px 14px 10px 8px;" if is_en else "padding:10px 8px 10px 14px;"
    title = (
        "All Participating Tuesday Deal Destinations"
        if is_en
        else "כל יעדי המבצע לפי תקופות ומחלקות"
    )
    # (accent_bar_color, label_text_color, row_tint_bg)
    cabin_styles = {
        "ECONOMY": ("#0B6EB5", "#0B6EB5", "#F8FBFE"),
        "PREMIUM": ("#0C8A76", "#0A7060", "#F6FCFA"),
        "BUSINESS": ("#B57410", "#8A5408", "#FFFDF7"),
    }
    cards_html: list[str] = []
    for period in periods:
        if not isinstance(period, dict):
            continue
        p_label = str(period.get("label") or period.get("label_he") or "").strip()
        if not p_label:
            s_d = str(period.get("start_date") or "")
            e_d = str(period.get("end_date") or "")
            p_label = f"{s_d} - {e_d}"

        cabin_rows: list[str] = []
        valid_cabins: list[tuple[str, list[str]]] = []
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
                valid_cabins.append((cab_code, names))

        if not valid_cabins:
            continue

        for row_idx, (cab_code, names) in enumerate(valid_cabins):
            cab_lbl = _cabin_label(cab_code, locale)
            c_bar, c_fg, c_bg = cabin_styles.get(cab_code, ("#0B6EB5", "#0F253D", "#FFFFFF"))
            row_border = "border-top:1px solid #E5EEF6;" if row_idx > 0 else ""
            cnt = len(names)
            cnt_lbl = (
                f"{cnt} dest"
                if is_en
                else ("יעד אחד" if cnt == 1 else f"{cnt} יעדים")
            )
            cities_html = ' <span style="color:#94A3B8;font-weight:400;">&middot;</span> '.join(
                f'<span style="white-space:nowrap;">{_esc(nm)}</span>' for nm in names
            )
            cab_cls = (
                "bf-accent-gold"
                if cab_code == "BUSINESS"
                else ("bf-accent-emerald" if cab_code == "PREMIUM" else "bf-accent-azure")
            )
            cabin_rows.append(
                f"<tr>"
                f'<td width="84" valign="top" class="bf-cabin-cell" style="{label_pad}{row_border}'
                f'background-color:{c_bg};{accent_side}:3px solid {c_bar};text-align:{align};">'
                f'<div class="{cab_cls}" style="font-size:13px;font-weight:800;color:{c_fg};line-height:1.25;">{_esc(cab_lbl)}</div>'
                f'<div class="bf-muted" style="margin-top:2px;font-size:11px;font-weight:600;color:#4D667F;">{_esc(cnt_lbl)}</div>'
                f"</td>"
                f'<td valign="middle" class="bf-cities-cell bf-ink" style="{cities_pad}{row_border}'
                f'background-color:#FFFFFF;text-align:{align};font-size:13.5px;'
                f'font-weight:600;color:#0F253D;line-height:1.7;">'
                f"{cities_html}"
                f"</td>"
                f"</tr>"
            )

        cards_html.append(
            f'<table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0" '
            f'class="bf-card" style="margin:0 0 12px 0;background-color:#FFFFFF;border:1px solid #D4E0EC;'
            f'border-radius:12px;overflow:hidden;">'
            f"<tr>"
            f'<td colspan="2" class="bf-period-hdr" style="padding:9px 14px;background-color:#FFFBF2;border-bottom:1px solid #EFE4CC;'
            f'text-align:{align};font-size:13px;font-weight:800;color:#8A5408;">'
            f'<span style="color:#B57410;">✦</span>&nbsp;<span dir="ltr" style="unicode-bidi:isolate;">{_esc(p_label)}</span>'
            f"</td>"
            f"</tr>"
            f'{"".join(cabin_rows)}'
            f"</table>"
        )
    if not cards_html:
        return ""
    return (
        f'<div class="bf-ink" style="margin:20px 0 10px 0;font-size:15px;font-weight:800;color:#0F253D;text-align:{align};">'
        f"{_esc(title)}</div>"
        f'{"".join(cards_html)}'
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
    """Render editorial step cards with numbered Riviera badges for onboarding sequences."""
    is_en = locale == "en"
    align = "left" if is_en else "right"
    badge_pad = "padding:0 12px 0 0;" if is_en else "padding:0 0 0 12px;"
    cards: list[str] = []
    for idx, (head, body) in enumerate(bullets, start=1):
        clean_head = head
        for prefix in (f"{idx}. ", f"{idx}."):
            if clean_head.startswith(prefix):
                clean_head = clean_head[len(prefix):].strip()
        cards.append(
            f'<table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0" '
            f'style="margin:0 0 10px 0;background-color:#FFFFFF;border:1px solid #D4E0EC;border-radius:12px;">'
            f'<tr><td style="padding:13px 15px;text-align:{align};">'
            f'<table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0">'
            f"<tr>"
            f'<td width="34" valign="top" style="{badge_pad}">'
            f'<div style="width:28px;height:28px;line-height:28px;border-radius:999px;'
            f'background-color:#E3F2FD;border:1px solid #8BC4F2;color:#0B6EB5;'
            f'font-size:13px;font-weight:800;text-align:center;">{idx}</div>'
            f"</td>"
            f'<td valign="top" style="text-align:{align};">'
            f'<div style="font-size:14px;font-weight:800;color:#0F253D;line-height:1.35;">{_esc(clean_head)}</div>'
            f'<div style="margin-top:3px;font-size:13px;line-height:1.55;color:#354E68;">{_esc(body)}</div>'
            f"</td>"
            f"</tr>"
            f"</table>"
            f"</td></tr>"
            f"</table>"
        )
    return (
        f'<div style="margin:14px 0 10px 0;font-size:15px;font-weight:800;color:#0F253D;text-align:{align};">'
        f"{_esc(title)}</div>"
        f'{"".join(cards)}'
    )


def _render_optin_showcase_html(
    *,
    locale: str,
    optin_cta_url: str,
    site_cta_url: str,
) -> str:
    """Render a compact, airy Golden Hour Opt-In showcase (~800-920px total email height at 600px):
    - 3 hairline-separated value rows with 3px side accents (no heavy boxy padding)
    - Compact Boarding Pass sneak-peek flowing through a dashed #DAC9A7 perforation
      into the warm cream-gold invitation stub with one clear primary CTA
    """
    is_en = locale == "en"
    align = "left" if is_en else "right"
    opp_align = "right" if is_en else "left"
    dir_attr = "ltr" if is_en else "rtl"
    accent_side = "border-left" if is_en else "border-right"
    row_pad = "padding:9px 12px 9px 12px;"
    city_gap_pad = "padding-right:10px;" if is_en else "padding-left:10px;"

    if is_en:
        pillars_heading = "What you'll receive"
        pillars = [
            (
                "#B57410", "#8A5408",
                "Tuesday 50% Points Deals",
                "Every participating route sorted by period and cabin, plus one open trip today.",
            ),
            (
                "#0B6EB5", "#0B6EB5",
                "High-Demand Routes Opening Up",
                "Our Demand Map spots when sought-after routes open bonus seats for a realistic trip length.",
            ),
            (
                "#0C8A76", "#0A7060",
                "Holiday Bridges & Quick Weekends",
                "Balanced dates around Israeli holidays and short weekends that stretch every day off.",
            ),
        ]
        sample_kicker = "EXAMPLE CARD IN YOUR INBOX"
        sample_city = "Rome"
        sample_route = "TLV ┄ ✈ ┄ FCO"
        sample_dates_html = "5 nights &middot; Economy &middot; 2+ seats open"
        sample_pill_1 = "1.5 workdays off"
        sample_pill_2 = "50% off points · Tuesday"
        stub_title = "Get the seats worth opening — first"
        primary_lbl = "Join bonusflights updates (1 click) →"
        trust_line = "Max 2 emails/week  ·  Pick topics or opt out anytime  ·  Zero spam"
        secondary_lbl = "Or go straight to searching on bonusflights →"
    else:
        pillars_heading = "מה מגיע אליכם במייל"
        pillars = [
            (
                "#B57410", "#8A5408",
                "מבצעי יום שלישי · 50% נקודות",
                "כל יעדי המבצע לפי תקופות ומחלקות, לצד דוגמה זמינה להזמנה באותו רגע.",
            ),
            (
                "#0B6EB5", "#0B6EB5",
                "יעדים מבוקשים שנפתחו בהם מושבי בונוס",
                "מפת הביקושים מזהה כשנפתחים מושבי בונוס ביעד מבוקש — באורך חופשה מתאים למרחק.",
            ),
            (
                "#0C8A76", "#0A7060",
                "חגים, גשרים וסופ״שים קרובים",
                "חלונות חופשה שמנצלים מינימום ימי עבודה לפני שהמושבים האחרונים נסגרים.",
            ),
        ]
        sample_kicker = "כך נראה כרטיס במייל"
        sample_city = "רומא"
        sample_route = "TLV ┄ ✈ ┄ FCO"
        sample_dates_html = '5 לילות &middot; תיירים &middot; <span dir="ltr" style="unicode-bidi:isolate;">2+</span> מושבים פנויים'
        sample_pill_1 = "1.5 ימי חופש מהעבודה"
        sample_pill_2 = "50% נקודות · מבצע שלישי"
        stub_title = "רוצים לשמוע ראשונים כשהמושבים הטובים נפתחים?"
        primary_lbl = "מצטרפים לעדכונים בלחיצה אחת ←"
        trust_line = "עד 2 מיילים בשבוע  ·  בחירת נושאים או הסרה בלחיצה  ·  ללא ספאם"
        secondary_lbl = "או להמשיך לחפש באתר bonusflights ←"

    pillar_rows: list[str] = []
    for idx, (bar_col, title_col, p_title, p_body) in enumerate(pillars):
        divider = "border-top:1px solid #EDF3F8;" if idx > 0 else ""
        p_cls = "bf-accent-gold" if idx == 0 else ("bf-accent-azure" if idx == 1 else "bf-accent-emerald")
        pillar_rows.append(
            f"<tr>"
            f'<td class="bf-card-body bf-divider-top" style="{row_pad}{divider}{accent_side}:3px solid {bar_col};text-align:{align};background-color:#FFFFFF;">'
            f'<div class="{p_cls}" style="font-size:13.5px;font-weight:800;color:{title_col};line-height:1.3;">{_esc(p_title)}</div>'
            f'<div class="bf-sub" style="margin-top:2px;font-size:13px;line-height:1.45;color:#354E68;">{_esc(p_body)}</div>'
            f"</td>"
            f"</tr>"
        )

    pillars_card = (
        f'<div class="bf-muted" style="margin:0 0 6px 0;font-size:11.5px;font-weight:800;color:#4D667F;'
        f'letter-spacing:0.02em;text-align:{align};">{_esc(pillars_heading)}</div>'
        f'<table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0" '
        f'dir="{dir_attr}" class="bf-card" style="margin:0 0 14px 0;background-color:#FFFFFF;'
        f'border:1px solid #D4E0EC;border-radius:12px;overflow:hidden;">'
        f'{"".join(pillar_rows)}'
        f"</table>"
    )

    # Compact Boarding Pass Sneak-Peek + Perforated Cream-Gold Invitation Stub
    boarding_invite_card = (
        f'<table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0" '
        f'dir="{dir_attr}" class="bf-card" style="margin:0;background-color:#FFFFFF;'
        f'border:1px solid #D4E0EC;border-top:3px solid #0B6EB5;border-radius:14px;overflow:hidden;'
        f'box-shadow:0 8px 22px -6px rgba(12,46,84,0.09);">'
        f"<tr>"
        f'<td class="bf-card-pad bf-card-body" style="padding:12px 18px 12px 18px;background-color:#FFFFFF;text-align:{align};">'
        f'<div style="margin-bottom:6px;font-size:11px;font-weight:800;color:#0B6EB5;letter-spacing:0.02em;">'
        f'✦ {_esc(sample_kicker)}</div>'
        f'<table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0">'
        f"<tr>"
        f'<td style="text-align:{align};vertical-align:middle;{city_gap_pad}">'
        f'<div class="bf-ink" style="font-size:18px;font-weight:800;color:#0F253D;line-height:1.2;">{_esc(sample_city)}</div>'
        f'<div class="bf-sub" style="margin-top:3px;font-size:12.5px;color:#354E68;font-weight:600;">{sample_dates_html}</div>'
        f"</td>"
        f'<td style="text-align:{opp_align};vertical-align:middle;">'
        f'<span dir="ltr" class="bf-route-pill" style="display:inline-block;padding:4px 10px;border-radius:999px;'
        f'background-color:#F2F7FC;border:1px solid #D4E0EC;font-size:11.5px;font-weight:800;'
        f'color:#092747;white-space:nowrap;">{_esc(sample_route)}</span>'
        f"</td>"
        f"</tr>"
        f"</table>"
        f'<div style="margin-top:8px;">'
        f'<span class="bf-pill-emerald" style="display:inline-block;padding:3px 9px;border-radius:999px;'
        f'background-color:#E4F7F3;border:1px solid #75DEC9;color:#0A7060;'
        f'font-size:11.5px;font-weight:800;margin:3px 0 0 6px;">{_esc(sample_pill_1)}</span>'
        f'<span class="bf-pill-gold" style="display:inline-block;padding:3px 9px;border-radius:999px;'
        f'background-color:#FEF5DF;border:1px solid #EFC675;color:#8A5408;'
        f'font-size:11.5px;font-weight:800;margin-top:3px;">{_esc(sample_pill_2)}</span>'
        f"</div>"
        f"</td>"
        f"</tr>"
        # Perforated solid Cream-Gold Invitation Stub (solid color for Gmail iOS Dark Mode)
        f"<tr>"
        f'<td class="bf-card-pad bf-stub" style="padding:14px 18px 16px 18px;background-color:#F7F1E4;'
        f'border-top:2px dashed #DAC9A7;text-align:center;">'
        f'<div class="bf-ink" style="font-size:15px;font-weight:800;color:#0F253D;line-height:1.3;margin-bottom:2px;">'
        f"{_esc(stub_title)}</div>"
        f"{_render_cta_button_html(url=optin_cta_url, label=primary_lbl, primary=True)}"
        f'<div class="bf-muted" style="margin-top:10px;font-size:12px;font-weight:600;color:#4D667F;line-height:1.5;">'
        f"{_esc(trust_line)}</div>"
        f'<div style="margin-top:7px;">'
        f'<a href="{_esc(_safe_http_url(site_cta_url))}" target="_blank" '
        f'style="color:#0B6EB5;font-size:12.5px;font-weight:700;text-decoration:none;">'
        f"{_esc(secondary_lbl)}</a>"
        f"</div>"
        f"</td>"
        f"</tr>"
        f"</table>"
    )

    return pillars_card + boarding_invite_card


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
        (f"Hi {first_name}," if first_name else "")
        if is_en
        else (f"היי {first_name}," if first_name else "")
    )
    greeting_html = (
        f'<p style="margin:0 0 6px 0;font-size:15px;line-height:1.45;font-weight:700;color:#0F253D;text-align:{align};">'
        f"{_esc(greeting)}</p>"
        if greeting
        else ""
    )

    body_html_parts: list[str] = []
    plain_lines: list[str] = [
        "bonusflights",
        "=" * 40,
        subject,
        "",
    ]
    if greeting:
        plain_lines.append(greeting)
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
            f"Browse all Tuesday {discount_pct}% deals"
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
                ("Demand Map · Hot Route" if heat_tier == "HOT" else "Demand Map · High Demand")
                if is_en
                else ("מפת הביקושים · יעד מבוקש" if heat_tier == "HOT" else "מפת הביקושים · ביקוש גבוה")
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
            "Open the live Demand Map"
            if is_en
            else "לפתיחת מפת הביקושים המלאה"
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
                f"European Weekend · #{idx}"
                if is_en
                else f"סופ״ש באירופה · #{idx}"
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
            else "לכל סופי השבוע הפנויים"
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
                ("High-Demand Routes:", "When sought-after routes open Classic Award seats for a distance-matched trip length."),
                ("Holidays & Quick Weekends:", "Curated bridge windows and short-haul weekends — capped at 2 emails per week, zero spam."),
            ]
            primary_lbl = "Yes, opt me in (1 click)"
            secondary_lbl = "Open bonusflights"
        else:
            bullets = [
                ("מבצע יום שלישי (50% נקודות):", "כל היעדים שמשתתפים באותו שבוע + דיל אחד זמין שאפשר לבדוק מיד."),
                ("מפת הביקושים:", "כשמתפנים מושבי בונוס ביעד מבוקש — עם דוגמת חופשה שתואמת למרחק הטיסה."),
                ("חגים, גשרים וסופ״שים:", "עד 2 מיילים ממוקדים בשבוע, בלי ספאם ועם הסרה בלחיצה אחת."),
            ]
            primary_lbl = "כן, צרפו אותי לעדכונים בלחיצה אחת"
            secondary_lbl = "כניסה לאתר bonusflights"

        body_html_parts.append(
            _render_optin_showcase_html(
                locale=norm_locale,
                optin_cta_url=optin_cta_url,
                site_cta_url=site_cta_url,
            )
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
                ("Set your target window once:", "Pick 1–5 destinations, cabins, and dates in Bonus Seat Alerts."),
                ("Get notified when seats open:", "We check every sync and surface matches immediately in your account."),
            ]
            panel_title = "Let Bonus Seat Alerts watch the route for you:"
            cta_lbl = "Create your first bonus seat alert"
        else:
            bullets = [
                ("בלי לרענן כל יום:", "מושבי בונוס נפתחים ונעלמים לאורך השבוע בזמנים לא צפויים."),
                ("מגדירים פעם אחת:", "בוחרים 1 עד 5 יעדים, טווח תאריכים ומחלקה מועדפת בהתראות על מושבי בונוס."),
                ("מתעדכנים כשנפתח מקום:", "המערכת בודקת בכל סנכרון ומציגה התאמות בזמן אמת בחשבון שלכם."),
            ]
            panel_title = "איך ההתראות על מושבי בונוס עובדות בשבילכם:"
            cta_lbl = "להגדרת ההתראה הראשונה על מושבי בונוס"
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
        hunter_note = "Your Bonus Seat Alerts won't be affected."
        disclaimer = (
            "bonusflights is an independent vacation planner and is not affiliated with, "
            "endorsed by, or operated by EL AL Israel Airlines."
        )
    else:
        unsub_label = "הסרה מדיוור שיווקי בלחיצה אחת"
        prefs_label = "ניהול נושאי דיוור"
        hunter_note = "התראות מושבי הבונוס שלך לא ייפגעו."
        disclaimer = (
            "bonusflights הוא מתכנן חופשות עצמאי ואינו קשור, ממומן או מופעל על-ידי חברת אל על."
        )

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
            f'<p class="bf-sub" style="margin:0;font-size:15px;line-height:1.65;color:#354E68;text-align:{align};">'
            f"{_esc_multiline_html(intro)}</p>"
        )

    preheader_html = (
        f'<div style="display:none;max-height:0;overflow:hidden;mso-hide:all;'
        f'font-size:1px;line-height:1px;color:#F2F7FC;opacity:0;">'
        f"{_esc(preview_text or subject)}</div>"
    )

    kicker_label = _campaign_kicker(c_type, norm_locale, payload)
    kicker_color = _campaign_kicker_color(c_type)
    emblem_pad = "padding:0 10px 0 0;" if is_en else "padding:0 0 0 10px;"
    emblem_url = f"{clean_base}/icon-192.png"
    wordmark_url = f"{clean_base}/email-wordmark.png"
    header_bg_url = (
        f"{clean_base}/email-header-bg-ltr.png"
        if is_en
        else f"{clean_base}/email-header-bg.png"
    )
    fb_url = "https://www.facebook.com/profile.php?id=61598063930318"
    ig_url = "https://www.instagram.com/bonusflights_il/"
    fb_lbl = "Facebook" if is_en else "פייסבוק"
    ig_lbl = "Instagram" if is_en else "אינסטגרם"

    html_body = f"""<!DOCTYPE html>
<html lang="{norm_locale}" dir="{dir_attr}">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0" />
  <meta name="color-scheme" content="light dark" />
  <meta name="supported-color-schemes" content="light dark" />
  <title>{_esc(subject)}</title>
  <link rel="preconnect" href="https://fonts.googleapis.com" />
  <link href="https://fonts.googleapis.com/css2?family=Plus+Jakarta+Sans:wght@700;800&family=Rubik:wght@400;500;600;700;800&display=swap" rel="stylesheet" />
  <style type="text/css">
    :root {{ color-scheme: light dark; supported-color-schemes: light dark; }}
    @media only screen and (max-width: 480px) {{
      .bf-outer-pad {{ padding: 12px 8px !important; }}
      .bf-pad {{ padding-left: 16px !important; padding-right: 16px !important; }}
      .bf-card-pad {{ padding-left: 14px !important; padding-right: 14px !important; }}
    }}
    @media (prefers-color-scheme: dark) {{
      body, .bf-canvas {{ background-color: #0B1520 !important; }}
      .bf-shell, .bf-surface {{ background-color: #122133 !important; border-color: #243B55 !important; }}
      .bf-card, .bf-card-body, .bf-cities-cell {{ background-color: #16283D !important; border-color: #294361 !important; }}
      .bf-cabin-cell {{ background-color: #122235 !important; border-top-color: #294361 !important; }}
      .bf-period-hdr {{ background-color: #1C2E44 !important; border-bottom-color: #294361 !important; color: #FFD166 !important; }}
      .bf-stub {{ background-color: #1B3048 !important; border-top-color: #6B5733 !important; }}
      .bf-footer {{ background-color: #0E1B2A !important; border-top-color: #243B55 !important; }}
      .bf-h1, .bf-ink {{ color: #F1F5F9 !important; }}
      .bf-sub {{ color: #C5D6E8 !important; }}
      .bf-muted {{ color: #9BB4CE !important; }}
      .bf-divider-top {{ border-top-color: #263F5B !important; }}
      .bf-kicker {{ color: #FFD166 !important; }}
      .bf-accent-gold {{ color: #FFD166 !important; }}
      .bf-accent-azure {{ color: #5EB8F7 !important; }}
      .bf-accent-emerald {{ color: #5CE0C6 !important; }}
      .bf-footer-social {{ color: #C5D6E8 !important; }}
      .bf-footer-link {{ color: #5EB8F7 !important; }}
      .bf-footer-note {{ color: #5CE0C6 !important; }}
      .bf-route-pill {{ background-color: #0F2033 !important; border-color: #2C4868 !important; color: #E2EEF9 !important; }}
      .bf-pill-gold {{ background-color: #2F2614 !important; border-color: #7D5E23 !important; color: #FFD166 !important; }}
      .bf-pill-emerald {{ background-color: #10322D !important; border-color: #1E6E61 !important; color: #75DEC9 !important; }}
      .bf-pill-azure {{ background-color: #112A45 !important; border-color: #255D94 !important; color: #8BC4F2 !important; }}
      .bf-cta-primary {{ background-color: #0B6EB5 !important; border-color: #1982CC !important; }}
      .bf-cta-primary-link {{ color: #FFFFFF !important; }}
      .bf-cta-secondary {{ background-color: #182A40 !important; border-color: #2E4A6B !important; }}
      .bf-cta-secondary-link {{ color: #E2EEF9 !important; }}
    }}
  </style>
</head>
<body class="bf-canvas" style="margin:0;padding:0;background-color:#F2F7FC;font-family:{_FONT_STACK};direction:{dir_attr};text-align:{align};-webkit-text-size-adjust:100%;">
  {preheader_html}
  <table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0" class="bf-canvas" style="width:100%;background-color:#F2F7FC;">
    <tr>
      <td align="center" class="bf-outer-pad" style="padding:18px 10px;">
        <!--[if (gte mso 9)|(IE)]><table role="presentation" width="600" align="center" cellpadding="0" cellspacing="0" border="0"><tr><td><![endif]-->
        <table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0" dir="{dir_attr}" class="bf-shell" style="width:100%;max-width:600px;background-color:#FFFFFF;border:1px solid #D4E0EC;border-radius:16px;overflow:hidden;box-shadow:0 10px 26px -6px rgba(12,46,84,0.10);">
          <!-- Section 1: Dark-Mode-Immune Riviera Blue Header (PNG Emblem + PNG Wordmark over Palm-Shadow BG) -->
          <tr>
            <td class="bf-pad" background="{_esc(header_bg_url)}" style="padding:16px 24px 15px 24px;background-color:#092747;background-image:url('{_esc(header_bg_url)}');background-size:cover;background-position:center;background-repeat:no-repeat;border-bottom:2.5px solid #FFD166;text-align:{align};">
              <table role="presentation" cellpadding="0" cellspacing="0" border="0" dir="{dir_attr}">
                <tr>
                  <td valign="middle" style="{emblem_pad}">
                    <img src="{_esc(emblem_url)}" width="34" height="34" alt="" style="display:block;width:34px;height:34px;border-radius:8px;border:0;outline:none;" />
                  </td>
                  <td valign="middle">
                    <img src="{_esc(wordmark_url)}" width="132" height="34" alt="bonusflights" style="display:block;width:132px;height:34px;border:0;outline:none;font-family:{_WORDMARK_FONT_STACK};font-size:20px;font-weight:800;color:#FFFFFF;" />
                  </td>
                </tr>
              </table>
            </td>
          </tr>
          <!-- Section 2: Clean Editorial Typography (Quiet Category + H1 + Intro) -->
          <tr>
            <td class="bf-pad bf-surface" style="padding:18px 24px 10px 24px;background-color:#FFFFFF;text-align:{align};">
              <div class="bf-kicker" style="margin:0 0 5px 0;font-family:{_FONT_STACK};font-size:12px;font-weight:700;line-height:1.35;color:{kicker_color};text-align:{align};">{_esc(kicker_label)}</div>
              <h1 class="bf-h1" style="margin:0 0 8px 0;font-size:22px;line-height:1.3;font-weight:800;color:#0F253D;letter-spacing:-0.015em;text-align:{align};">{_esc(subject)}</h1>
              {greeting_html}
              {intro_html}
            </td>
          </tr>
          <!-- Section 3: Main Content Surface -->
          <tr>
            <td class="bf-pad bf-surface" style="padding:8px 24px 20px 24px;background-color:#FFFFFF;text-align:{align};">
              {"".join(body_html_parts)}
            </td>
          </tr>
          <!-- Section 4: Official bonusflights Footer (Prefs, Unsubscribe, Socials, Disclaimer) -->
          <tr>
            <td class="bf-pad bf-footer" style="padding:16px 24px 18px 24px;background-color:#EDF3F8;border-top:1px solid #D4E0EC;text-align:{align};">
              <div class="bf-sub" style="font-size:12px;line-height:1.65;color:#354E68;">
                <a href="{_esc(safe_unsub_url)}" target="_blank" class="bf-footer-link" style="color:#0B6EB5;font-weight:700;text-decoration:underline;">{_esc(unsub_label)}</a>
                &nbsp;&middot;&nbsp;
                <a href="{_esc(prefs_url)}" target="_blank" class="bf-footer-link" style="color:#0B6EB5;font-weight:600;text-decoration:underline;">{_esc(prefs_label)}</a>
                &nbsp;&middot;&nbsp;
                <a href="{fb_url}" target="_blank" class="bf-footer-social" style="color:#354E68;font-weight:600;text-decoration:none;">{_esc(fb_lbl)}</a>
                &nbsp;&middot;&nbsp;
                <a href="{ig_url}" target="_blank" class="bf-footer-social" style="color:#354E68;font-weight:600;text-decoration:none;">{_esc(ig_lbl)}</a>
              </div>
              <div class="bf-footer-note" style="margin-top:6px;font-size:12px;line-height:1.5;color:#0A7060;font-weight:700;">✓ {_esc(hunter_note)}</div>
              <div class="bf-muted" style="margin-top:8px;font-size:11px;line-height:1.5;color:#4D667F;">{_esc(disclaimer)}</div>
            </td>
          </tr>
        </table>
        <!--[if (gte mso 9)|(IE)]></td></tr></table><![endif]-->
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
            "Your Bonus Seat Alerts were NOT changed and remain active."
            if is_en
            else "התראות מושבי הבונוס שלך לא נפגעו וממשיכות לפעול כרגיל."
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
        "Unsubscribe from all marketing emails with one click, or pick only the topics you want. Your Bonus Seat Alerts won't be affected."
        if is_en
        else "אפשר להסיר את עצמך מכל הדיוור השיווקי בלחיצה אחת, או לבחור רק את הנושאים שמעניינים אותך. התראות מושבי הבונוס שלך לא ייפגעו."
    )
    t_tue = bool(topics.get("tuesday_deals", True))
    t_hot = bool(topics.get("hot_drops", True))
    t_hol = bool(topics.get("holidays_weekends", True))

    tue_lbl = "Tuesday 50% points deals" if is_en else "מבצעי יום שלישי (50% נקודות)"
    hot_lbl = "Hot drops from the Demand Map" if is_en else "יעדים מבוקשים שהתפנו (מפת הביקושים)"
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
    hot_lbl = "Hot drops from the Demand Map" if is_en else "יעדים מבוקשים שהתפנו (מפת הביקושים)"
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
